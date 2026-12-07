package service

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"sync"

	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
)

const (
	engPDF   = "pdf-extraction"
	engImage = "image-processing"
	engOCR   = "ocr-engine"
	engAI    = "ai-engine"
)

func fileRef(path, media string) *contract.Input {
	return &contract.Input{Refs: []contract.Ref{{ID: "in", Kind: "file", Path: path, MediaType: media}}}
}

func with(in *contract.Input, params map[string]any) *contract.Input { in.Params = params; return in }

func jerrWithStep(e *contract.Error, step string) *contract.Error {
	c := *e
	d := map[string]any{"step": step}
	for k, v := range e.Details {
		d[k] = v
	}
	c.Details = d
	return &c
}

// pipeline decides the execution order for the job's input and runs it (pipelines A, B, C, then D when asked).
func (r *run) pipeline(ctx context.Context) (*contract.Error, error) {
	id := r.job.JobID
	content := &StructuredContent{SchemaVersion: 1, JobID: id, Pipeline: r.opts.Pipeline, Warnings: []string{}, Stats: map[string]int{}}
	contentRel := workspaceRel(id, "structured_content.json")

	if r.opts.Pipeline == PipelineAI { // pipeline D on its own: text or an earlier job's structured content
		if r.opts.Text != "" {
			content.Files = []ContentFile{{Index: 0, Name: "text", Kind: "text", PageCount: 1}}
			content.Pages = []ContentPage{{FileName: "text", PageNumber: 1, Text: r.opts.Text, TextSource: "input"}}
		} else { // reuse an earlier job's content: copy it into this job's own folder so this job has its own result
			src, err := r.s.ws.Abs(r.contentPath)
			if err != nil {
				return nil, err
			}
			b, err := os.ReadFile(src)
			if err != nil {
				return &contract.Error{Code: "content_unavailable", Message: "The source content is no longer available"}, nil
			}
			var prev StructuredContent
			if err := json.Unmarshal(b, &prev); err != nil {
				return &contract.Error{Code: "content_unavailable", Message: "The source content is unreadable"}, nil
			}
			prev.SourceJobID, prev.JobID, prev.Pipeline, prev.AI = prev.JobID, id, PipelineAI, nil
			content = &prev
		}
	} else {
		var firstErr *contract.Error
		for idx, fi := range r.job.Files {
			var jerr *contract.Error
			if fi.Kind == "pdf" {
				jerr = r.processPDF(ctx, idx, fi, content)
			} else {
				jerr = r.processImageFile(ctx, idx, fi, content)
			}
			if ctx.Err() != nil {
				return nil, nil
			}
			if jerr != nil {
				content.Warnings = append(content.Warnings, fmt.Sprintf("%s: %s", fi.Name, jerr.Message))
				if firstErr == nil {
					firstErr = jerr
				}
			}
		}
		if len(content.Pages) == 0 && firstErr != nil {
			return firstErr, nil
		}
	}
	finishStats(content)
	{
		abs, err := r.s.ws.Abs(contentRel)
		if err != nil {
			return nil, err
		}
		size, err := writeJSONAtomic(abs, content)
		if err != nil {
			return nil, err
		}
		r.mu.Lock()
		r.outRefs = append(r.outRefs, jobs.OutRef{ID: "structured-content", Kind: "json", MediaType: "application/json", SizeBytes: size, Path: contentRel})
		r.mu.Unlock()
	}

	var aiErr *contract.Error
	if r.opts.AI != nil {
		aiErr = r.aiStage(ctx, contentRel, content)
		if ctx.Err() != nil {
			return nil, nil
		}
		abs, _ := r.s.ws.Abs(contentRel) // rewrite the file so it also carries the AI result
		_, _ = writeJSONAtomic(abs, content)
	}
	if r.opts.MCQ != nil {
		aiErr = r.mcqStage(ctx, contentRel, content)
		if ctx.Err() != nil {
			return nil, nil
		}
		abs, _ := r.s.ws.Abs(contentRel)
		_, _ = writeJSONAtomic(abs, content)
	}
	r.saveResult(contentRel, content)
	return aiErr, nil
}

func workspaceRel(jobID, name string) string { return "jobs/" + jobID + "/" + name }

func finishStats(c *StructuredContent) {
	sort.SliceStable(c.Pages, func(i, j int) bool {
		if c.Pages[i].FileIndex != c.Pages[j].FileIndex {
			return c.Pages[i].FileIndex < c.Pages[j].FileIndex
		}
		return c.Pages[i].PageNumber < c.Pages[j].PageNumber
	})
	st := map[string]int{"pages": len(c.Pages), "pdf_text_pages": 0, "ocr_pages": 0, "needs_review_pages": 0, "failed_pages": 0}
	for _, p := range c.Pages {
		switch p.TextSource {
		case "pdf_text":
			st["pdf_text_pages"]++
		case "ocr":
			st["ocr_pages"]++
		}
		if p.NeedsReview {
			st["needs_review_pages"]++
		}
		if p.Error != nil {
			st["failed_pages"]++
		}
	}
	c.Stats = st
}

func (r *run) saveResult(contentRel string, c *StructuredContent) {
	var review []int
	var failed []int
	for _, p := range c.Pages {
		if p.NeedsReview {
			review = append(review, p.PageNumber)
		}
		if p.Error != nil {
			failed = append(failed, p.PageNumber)
		}
	}
	summary := map[string]any{"pages": c.Stats["pages"], "pdf_text_pages": c.Stats["pdf_text_pages"], "ocr_pages": c.Stats["ocr_pages"],
		"needs_review_pages": review, "failed_pages": failed, "partial": len(failed) > 0, "result_ref": "structured-content"}
	if r.mcqSummary != nil {
		summary["mcq"] = r.mcqSummary
	}
	if c.AI != nil {
		summary["ai"] = map[string]any{"operation": c.AI.Operation, "validated": c.AI.Validated, "failed": c.AI.Error != nil}
	}
	r.mu.Lock()
	refs := append([]jobs.OutRef(nil), r.outRefs...)
	warns := append(append([]string(nil), c.Warnings...), r.warnings...)
	r.mu.Unlock()
	if len(warns) > 60 {
		warns = warns[:60]
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10_000_000_000)
	defer cancel()
	_ = r.s.store.Update(ctx, r.job.JobID, jobs.Update{OutputRefs: &refs, Result: summary, ResultPath: &contentRel, Warnings: &warns})
	// Do not paint a failed job as Stage "done" / 100%. Keep the last recorded stage so the UI
	// shows where processing stopped; the status transition to Failed is done by the caller.
	r.mu.Lock()
	failedStep := false
	lastStage := "done"
	for _, st := range r.steps {
		if st.Status == "failed" {
			failedStep = true
			lastStage = st.Name
		}
	}
	if !failedStep {
		r.persistLocked("done")
		r.percent = 100
		prog := jobs.Progress{Percent: 100, Stage: "done", Steps: append([]jobs.Step(nil), r.steps...)}
		r.mu.Unlock()
		_ = r.s.store.Update(ctx, r.job.JobID, jobs.Update{Progress: &prog})
	} else {
		prog := jobs.Progress{Percent: r.percent, Stage: lastStage, Steps: append([]jobs.Step(nil), r.steps...)}
		r.mu.Unlock()
		_ = r.s.store.Update(ctx, r.job.JobID, jobs.Update{Progress: &prog})
	}
}

// ---- Pipelines A/B: PDF -------------------------------------------------------------------------

type pdfText struct {
	Document struct {
		PageCount int `json:"page_count"`
	} `json:"document"`
	Pages []struct {
		PageNumber     int    `json:"page_number"`
		Text           string `json:"text"`
		Classification string `json:"classification"`
		NeedsOCR       bool   `json:"needs_ocr"`
	} `json:"pages"`
	TextInline bool   `json:"text_inline"`
	TextRef    string `json:"text_ref"`
}

func (r *run) processPDF(ctx context.Context, idx int, fi jobs.FileInfo, c *StructuredContent) *contract.Error {
	id, fn := r.job.JobID, idx+1
	params := map[string]any{"output_dir": fmt.Sprintf("jobs/%s/f%d/pdf", id, fn)}
	if len(r.opts.Pages) > 0 {
		params["pages"] = r.opts.Pages
	}
	st := r.addStep(jobs.Step{Name: fmt.Sprintf("extract_text:%s", fi.Name), Engine: engPDF, Operation: "extract_text"})
	resp, jerr, _ := r.call(st, orchestrator.Spec{Engine: engPDF, Operation: "extract_text", Input: with(fileRef(fi.Path, "application/pdf"), params)})
	if jerr != nil {
		return jerrWithStep(jerr, "extract_text")
	}
	paths := r.collect(fmt.Sprintf("f%d-", fn), 0, resp.OutputRefs)
	var pt pdfText
	if err := decode(resp.Data, &pt); err != nil {
		return &contract.Error{Code: "invalid_engine_response", Message: "pdf-extraction returned unreadable data", Details: map[string]any{"step": "extract_text"}}
	}
	texts := map[int]string{}
	for _, p := range pt.Pages {
		texts[p.PageNumber] = p.Text
	}
	if !pt.TextInline && paths[pt.TextRef] != "" { // large documents: text lives in the referenced file
		if abs, err := r.s.ws.Abs(paths[pt.TextRef]); err == nil {
			if b, err := os.ReadFile(abs); err == nil {
				var full struct {
					Pages []struct {
						PageNumber int    `json:"page_number"`
						Text       string `json:"text"`
					} `json:"pages"`
				}
				if json.Unmarshal(b, &full) == nil {
					for _, p := range full.Pages {
						texts[p.PageNumber] = p.Text
					}
				}
			}
		}
	}
	c.Files = append(c.Files, ContentFile{Index: idx, Name: fi.Name, Kind: "pdf", PageCount: pt.Document.PageCount})
	pages := map[int]*ContentPage{}
	var ocrSet []int
	for _, p := range pt.Pages {
		cp := &ContentPage{FileIndex: idx, FileName: fi.Name, PageNumber: p.PageNumber, Text: texts[p.PageNumber], TextSource: "pdf_text", Classification: p.Classification}
		pages[p.PageNumber] = cp
		if p.NeedsOCR {
			switch {
			case r.opts.Pipeline == PipelineScannedPDF || r.opts.OCR:
				ocrSet = append(ocrSet, p.PageNumber)
			default:
				cp.NeedsReview, cp.ReviewReasons = true, []string{"needs_ocr_not_run"}
				if p.Classification == "garbled_text_layer" {
					cp.ReviewReasons = append(cp.ReviewReasons, "garbled_text_layer")
				} else {
					cp.Text, cp.TextSource = "", "none"
				}
			}
		}
	}
	if r.opts.Pipeline == PipelineScannedPDF { // Pipeline B forces OCR for every selected page
		ocrSet = ocrSet[:0]
		for _, p := range pt.Pages {
			ocrSet = append(ocrSet, p.PageNumber)
		}
	}
	if len(ocrSet) > 0 {
		r.ocrPDFPages(ctx, idx, fi, ocrSet, pages)
	}
	// Pages that keep their own text layer have no OCR step, so their embedded pictures would go unnoticed: record
	// them (ids and size only) so a question that depends on a diagram can be flagged "Image Required".
	inOCR := map[int]bool{}
	for _, n := range ocrSet {
		inOCR[n] = true
	}
	var textLayer []int
	for _, p := range pt.Pages {
		if !inOCR[p.PageNumber] && pages[p.PageNumber].TextSource == "pdf_text" {
			textLayer = append(textLayer, p.PageNumber)
		}
	}
	r.attachPDFImages(ctx, idx+1, fi, textLayer, pages)
	for _, p := range pt.Pages {
		c.Pages = append(c.Pages, *pages[p.PageNumber])
	}
	return nil
}

// attachPDFImages lists the pictures embedded in text-layer PDF pages (pdf-extraction.extract_images). The picture files stay in
// the work directory for the teacher; only ids and geometry are kept on the page. Failure never fails the job.
func (r *run) attachPDFImages(ctx context.Context, fn int, fi jobs.FileInfo, set []int, pages map[int]*ContentPage) {
	if len(set) == 0 {
		return
	}
	st := r.addStep(jobs.Step{Name: fmt.Sprintf("extract_images:%s", fi.Name), Engine: engPDF, Operation: "extract_images"})
	resp, jerr, cancelled := r.call(st, orchestrator.Spec{Engine: engPDF, Operation: "extract_images", Input: with(fileRef(fi.Path, "application/pdf"),
		map[string]any{"pages": set, "min_size": 48, "max_images": 40, "output_dir": fmt.Sprintf("jobs/%s/f%d/images", r.job.JobID, fn)})})
	if cancelled {
		return
	}
	if jerr != nil {
		r.warn("%s: listing embedded images failed (%s); figure detection for text pages relies on the question wording only", fi.Name, jerr.Code)
		return
	}
	r.collect(fmt.Sprintf("f%d-", fn), 0, resp.OutputRefs)
	var out struct {
		Images []struct {
			PageNumber int         `json:"page_number"`
			RefID      string      `json:"ref_id"`
			Width      int         `json:"width"`
			Height     int         `json:"height"`
			BBoxes     [][]float64 `json:"bboxes"`
		} `json:"images"`
	}
	if decode(resp.Data, &out) != nil {
		return
	}
	figs := map[int][]map[string]any{}
	for _, im := range out.Images {
		cp := pages[im.PageNumber]
		if cp == nil {
			continue
		}
		id := fmt.Sprintf("f%d-%s", fn, im.RefID)
		cp.FigureCrops = append(cp.FigureCrops, id[:min(64, len(id))])
		f := map[string]any{"source": "pdf_embedded_image", "width": im.Width, "height": im.Height}
		if len(im.BBoxes) > 0 {
			f["bbox"] = im.BBoxes[0]
		}
		figs[im.PageNumber] = append(figs[im.PageNumber], f)
	}
	for n, list := range figs {
		b, _ := json.Marshal(list)
		pages[n].Figures = b
	}
}

func (r *run) ocrPDFPages(ctx context.Context, idx int, fi jobs.FileInfo, set []int, pages map[int]*ContentPage) {
	id, fn := r.job.JobID, idx+1
	st := r.addStep(jobs.Step{Name: fmt.Sprintf("render_pages:%s", fi.Name), Engine: engPDF, Operation: "extract_pages"})
	resp, jerr, _ := r.call(st, orchestrator.Spec{Engine: engPDF, Operation: "extract_pages", Input: with(fileRef(fi.Path, "application/pdf"),
		map[string]any{"pages": set, "dpi": r.opts.DPI, "output_dir": fmt.Sprintf("jobs/%s/f%d/render", id, fn)})})
	if jerr != nil {
		for _, n := range set {
			pages[n].Error = &PageError{Step: "extract_pages", Code: jerr.Code, Message: jerr.Message}
			pages[n].NeedsReview = true
		}
		r.warn("%s: rendering pages for OCR failed (%s)", fi.Name, jerr.Code)
		return
	}
	paths := r.collect(fmt.Sprintf("f%d-", fn), 0, resp.OutputRefs)
	var rp struct {
		Pages []struct {
			PageNumber int    `json:"page_number"`
			RefID      string `json:"ref_id"`
		} `json:"pages"`
	}
	_ = decode(resp.Data, &rp)
	type job struct {
		page int
		path string
	}
	var todo []job
	for _, p := range rp.Pages {
		if path := paths[p.RefID]; path != "" {
			todo = append(todo, job{p.PageNumber, path})
			if cp := pages[p.PageNumber]; cp != nil {
				cp.ImageRef = fmt.Sprintf("f%d-%s", fn, p.RefID)
			}
		}
	}
	ps := r.addStep(jobs.Step{Name: fmt.Sprintf("ocr_pages:%s", fi.Name), Engine: engOCR, Operation: "recognize_text", Total: len(todo)})
	r.updateStep(ps, func(s *jobs.Step) { s.Status, s.StartedAt = "running", jobs.Now() })
	var wg sync.WaitGroup
	sem := make(chan struct{}, r.s.cfg.PageWorkers)
	var mu sync.Mutex
	failed := 0
	for _, t := range todo {
		t := t
		wg.Add(1)
		sem <- struct{}{}
		go func() {
			defer wg.Done()
			defer func() { <-sem }()
			cp := *pages[t.page]
			r.processPageImage(ctx, fn, t.page, t.path, r.opts.DPI, &cp)
			mu.Lock()
			*pages[t.page] = cp
			if cp.Error != nil {
				failed++
			}
			mu.Unlock()
			r.updateStep(ps, func(s *jobs.Step) { s.Done++ })
		}()
	}
	wg.Wait()
	r.updateStep(ps, func(s *jobs.Step) {
		s.Status, s.FinishedAt = "succeeded", jobs.Now()
		if failed > 0 {
			s.Status = "failed"
			s.Error = &contract.Error{Code: "partial_failure", Message: fmt.Sprintf("%d of %d page(s) failed", failed, len(todo))}
		}
	})
}

// ---- Pipeline C: image ------------------------------------------------------------------------------

func (r *run) processImageFile(ctx context.Context, idx int, fi jobs.FileInfo, c *StructuredContent) *contract.Error {
	fn := idx + 1
	c.Files = append(c.Files, ContentFile{Index: idx, Name: fi.Name, Kind: "image", PageCount: 1})
	cp := ContentPage{FileIndex: idx, FileName: fi.Name, PageNumber: 1, TextSource: "ocr"}
	ps := r.addStep(jobs.Step{Name: fmt.Sprintf("image_ocr:%s", fi.Name), Engine: engOCR, Operation: "recognize_text", Total: 1})
	r.updateStep(ps, func(s *jobs.Step) { s.Status, s.StartedAt = "running", jobs.Now() })
	r.processPageImage(ctx, fn, 1, fi.Path, 0, &cp)
	r.updateStep(ps, func(s *jobs.Step) {
		s.Done, s.Status, s.FinishedAt = 1, "succeeded", jobs.Now()
		if cp.Error != nil {
			s.Status = "failed"
			s.Error = &contract.Error{Code: cp.Error.Code, Message: cp.Error.Message}
		}
	})
	c.Pages = append(c.Pages, cp)
	if cp.Error != nil {
		return &contract.Error{Code: cp.Error.Code, Message: cp.Error.Message, Details: map[string]any{"step": cp.Error.Step}}
	}
	return nil
}

type preResult struct {
	Quality struct {
		Blank bool `json:"blank"`
	} `json:"quality"`
	Transform struct {
		Scale float64 `json:"scale"`
	} `json:"transform"`
	FigureRegions []map[string]any `json:"figure_regions"`
}

type ocrResult struct {
	Text           string          `json:"text"`
	MeanConfidence float64         `json:"mean_confidence"`
	WordCount      int             `json:"word_count"`
	UncertainWords int             `json:"uncertain_words"`
	Lines          json.RawMessage `json:"lines"`
	Language       string          `json:"language"`
}

// processPageImage runs image processing -> OCR (-> math, figure crops) for one page image. Failures are recorded
// on the page, never panics: one bad page must not lose the others.
func (r *run) processPageImage(ctx context.Context, fn, page int, imgPath string, dpi int, cp *ContentPage) {
	id := r.job.JobID
	base := fmt.Sprintf("jobs/%s/f%d/p%04d", id, fn, page)
	prefix := fmt.Sprintf("f%d-p%04d-", fn, page)
	ocrInput := imgPath
	scale := 1.0
	var pre preResult
	preStep := r.addStep(jobs.Step{Name: fmt.Sprintf("preprocess:p%d", page), Engine: engImage, Operation: "preprocess_image", Page: page})
	resp, jerr, cancelled := r.call(preStep, orchestrator.Spec{Engine: engImage, Operation: "preprocess_image", Input: with(fileRef(imgPath, "image/png"),
		map[string]any{"output_dir": base + "/img", "profile": "ocr"})})
	if cancelled {
		return
	}
	if jerr != nil {
		cp.ReviewReasons = append(cp.ReviewReasons, "preprocessing_failed")
		r.warn("page %d: image preprocessing failed (%s); OCR ran on the original image", page, jerr.Code)
	} else {
		paths := r.collect(prefix, page, resp.OutputRefs)
		_ = decode(resp.Data, &pre)
		if p := paths["processed"]; p != "" {
			ocrInput = p
			if pre.Transform.Scale > 0 {
				scale = pre.Transform.Scale
			}
		}
		if pre.Quality.Blank {
			cp.Text, cp.TextSource, cp.Classification = "", "none", "blank"
			return
		}
	}
	cp.TextSource = "ocr"
	params := map[string]any{"languages": r.opts.Languages, "psm": 3, "min_confidence": r.opts.MinConfidence, "page_number": page,
		"auto_orient": r.opts.AutoOrient, "output_dir": base + "/ocr"}
	if dpi > 0 {
		params["dpi"] = int(float64(dpi)*scale + 0.5)
	}
	ocrStep := r.addStep(jobs.Step{Name: fmt.Sprintf("ocr:p%d", page), Engine: engOCR, Operation: "recognize_text", Page: page})
	resp, jerr, cancelled = r.call(ocrStep, orchestrator.Spec{Engine: engOCR, Operation: "recognize_text", Input: with(fileRef(ocrInput, "image/png"), params)})
	if cancelled {
		return
	}
	if jerr != nil {
		cp.Error = &PageError{Step: "recognize_text", Code: jerr.Code, Message: jerr.Message}
		cp.NeedsReview, cp.Text, cp.TextSource = true, "", "none"
		r.warn("page %d: OCR failed (%s)", page, jerr.Code)
		return
	}
	r.collect(prefix, page, resp.OutputRefs)
	var o ocrResult
	if err := decode(resp.Data, &o); err != nil {
		cp.Error = &PageError{Step: "recognize_text", Code: "invalid_engine_response", Message: "ocr-engine returned unreadable data"}
		cp.NeedsReview = true
		return
	}
	conf := o.MeanConfidence
	cp.Text, cp.Confidence, cp.Lines, cp.Language, cp.UncertainWords = o.Text, &conf, o.Lines, o.Language, o.UncertainWords
	if o.WordCount > 0 && conf < r.opts.MinConfidence {
		cp.NeedsReview, cp.ReviewReasons = true, append(cp.ReviewReasons, "low_ocr_confidence")
	}
	if o.WordCount > 0 && float64(o.UncertainWords)/float64(o.WordCount) > 0.25 {
		cp.NeedsReview, cp.ReviewReasons = true, append(cp.ReviewReasons, "many_uncertain_words")
	}
	if o.WordCount == 0 {
		cp.NeedsReview, cp.ReviewReasons = true, append(cp.ReviewReasons, "no_text_recognised")
	}
	if len(cp.ReviewReasons) > 0 && !cp.NeedsReview {
		cp.NeedsReview = true // e.g. preprocessing_failed
	}

	if r.opts.Math {
		ms := r.addStep(jobs.Step{Name: fmt.Sprintf("math:p%d", page), Engine: engOCR, Operation: "recognize_math", Page: page})
		mresp, mjerr, mc := r.call(ms, orchestrator.Spec{Engine: engOCR, Operation: "recognize_math", Input: with(fileRef(ocrInput, "image/png"),
			map[string]any{"languages": "eng", "output_dir": base + "/math", "min_confidence": r.opts.MinConfidence})})
		if mc {
			return
		}
		if mjerr != nil {
			r.warn("page %d: math recognition failed (%s)", page, mjerr.Code)
		} else {
			r.collect(prefix, page, mresp.OutputRefs)
			var m struct {
				Expressions json.RawMessage `json:"expressions"`
				Summary     struct {
					Total       int `json:"total"`
					Approximate int `json:"approximate"`
				} `json:"summary"`
			}
			if decode(mresp.Data, &m) == nil {
				cp.Math = m.Expressions
				if m.Summary.Total > 0 { // never presented as verified: every expression stays for review
					cp.NeedsReview, cp.ReviewReasons = true, append(cp.ReviewReasons, "math_unverified")
				}
			}
		}
	}
	if len(pre.FigureRegions) > 0 {
		if len(pre.FigureRegions) > 10 {
			pre.FigureRegions = pre.FigureRegions[:10]
		}
		b, _ := json.Marshal(pre.FigureRegions)
		cp.Figures = b
		cs := r.addStep(jobs.Step{Name: fmt.Sprintf("crop_figures:p%d", page), Engine: engImage, Operation: "crop_regions", Page: page})
		cresp, cjerr, cc := r.call(cs, orchestrator.Spec{Engine: engImage, Operation: "crop_regions", Input: with(fileRef(ocrInput, "image/png"),
			map[string]any{"regions": pre.FigureRegions, "padding": 8, "output_dir": base + "/figures"})})
		if cc {
			return
		}
		if cjerr == nil {
			r.collect(prefix, page, cresp.OutputRefs)
			for _, ref := range cresp.OutputRefs {
				cp.FigureCrops = append(cp.FigureCrops, (prefix + ref.ID)[:min(64, len(prefix+ref.ID))])
			}
		}
	}
}

// ---- Pipeline D: AI ------------------------------------------------------------------------------------

func (r *run) aiStage(ctx context.Context, contentRel string, c *StructuredContent) *contract.Error {
	ai := &AIResult{Operation: r.opts.AI.Operation}
	c.AI = ai
	ref := contract.Ref{ID: "content", Kind: "file", Path: contentRel, MediaType: "application/json"}
	pass := func(src map[string]any) map[string]any {
		out := map[string]any{}
		for _, k := range []string{"provider", "model", "fallback", "temperature"} {
			if v, ok := src[k]; ok {
				out[k] = v
			}
		}
		return out
	}
	run1 := func(op string, params map[string]any) (json.RawMessage, *contract.Error) {
		if len(r.opts.Pages) > 0 {
			params["page_numbers"] = r.opts.Pages
		}
		st := r.addStep(jobs.Step{Name: "ai:" + op, Engine: engAI, Operation: op})
		resp, jerr, cancelled := r.call(st, orchestrator.Spec{Engine: engAI, Operation: op, Input: &contract.Input{Refs: []contract.Ref{ref}, Params: params}})
		if cancelled {
			return nil, &contract.Error{Code: "cancelled", Message: "cancelled"}
		}
		if jerr != nil {
			return nil, jerrWithStep(jerr, "ai:"+op)
		}
		if err := ValidateAI(op, resp.Data); err != nil {
			e := &contract.Error{Code: "invalid_ai_result", Message: err.Error(), Details: map[string]any{"step": "ai:" + op}}
			r.updateStep(st, func(s *jobs.Step) { s.Status, s.Error = "failed", e })
			return nil, e
		}
		return resp.Data, nil
	}
	und, jerr := run1("understand_question", pass(r.opts.AI.Params))
	if jerr != nil {
		ai.Error = &PageError{Step: "understand_question", Code: jerr.Code, Message: jerr.Message}
		return jerr
	}
	ai.Understanding = und
	if r.opts.AI.Operation == "understand_question" {
		ai.Result, ai.Validated = und, true
		return nil
	}
	params := map[string]any{}
	for k, v := range r.opts.AI.Params {
		params[k] = v
	}
	res, jerr := run1(r.opts.AI.Operation, params)
	if jerr != nil {
		ai.Error = &PageError{Step: r.opts.AI.Operation, Code: jerr.Code, Message: jerr.Message}
		return jerr
	}
	ai.Result, ai.Validated = res, true
	return nil
}

// ValidateAI checks the shape of an AI engine result before it is accepted as a job result.
func ValidateAI(op string, data json.RawMessage) error {
	var m map[string]any
	if err := json.Unmarshal(data, &m); err != nil {
		return fmt.Errorf("AI result is not a JSON object")
	}
	str := func(k string) bool { s, ok := m[k].(string); return ok && s != "" }
	conf := func() bool { f, ok := m["confidence"].(float64); return ok && f >= 0 && f <= 1 }
	switch op {
	case "understand_question":
		if !str("question_type") || !str("language") || !str("topic") || !conf() {
			return fmt.Errorf("AI understanding result is incomplete")
		}
	case "generate_questions":
		qs, ok := m["questions"].([]any)
		if !ok || len(qs) == 0 {
			return fmt.Errorf("AI returned no questions")
		}
		for _, q := range qs {
			qm, _ := q.(map[string]any)
			if t, _ := qm["text"].(string); t == "" {
				return fmt.Errorf("a generated question has no text")
			}
			if a, _ := qm["answer"].(string); a == "" {
				return fmt.Errorf("a generated question has no answer")
			}
		}
	case "reason_math":
		steps, ok := m["steps"].([]any)
		if _, has := m["final_answer"]; !ok || len(steps) == 0 || !has || !conf() {
			return fmt.Errorf("AI reasoning result is incomplete")
		}
	case "verify_answer":
		v, _ := m["verdict"].(string)
		if (v != "correct" && v != "incorrect" && v != "uncertain") || !str("explanation") || !conf() {
			return fmt.Errorf("AI verification result is incomplete")
		}
	default:
		return fmt.Errorf("unknown AI operation")
	}
	return nil
}

// ---- single engine operation job ---------------------------------------------------------------------

func (r *run) single(ctx context.Context, spec orchestrator.Spec) (*contract.Error, error) {
	st := r.addStep(jobs.Step{Name: spec.Operation, Engine: spec.Engine, Operation: spec.Operation})
	resp, jerr, cancelled := r.call(st, spec)
	if cancelled || ctx.Err() != nil {
		return nil, nil
	}
	if jerr != nil {
		return jerr, nil
	}
	r.collect("", 0, resp.OutputRefs)
	var result map[string]any
	if len(resp.Data) > 0 {
		if len(resp.Data) > 256<<10 {
			rel := workspaceRel(r.job.JobID, "result.json")
			if abs, err := r.s.ws.Abs(rel); err == nil {
				if err := os.MkdirAll(filepath.Dir(abs), 0o700); err == nil && os.WriteFile(abs, resp.Data, 0o600) == nil {
					r.mu.Lock()
					r.outRefs = append(r.outRefs, jobs.OutRef{ID: "result", Kind: "json", MediaType: "application/json", SizeBytes: int64(len(resp.Data)), Path: rel})
					r.mu.Unlock()
					result = map[string]any{"result_ref": "result", "note": "result too large to inline"}
				}
			}
		} else if err := json.Unmarshal(resp.Data, &result); err != nil {
			var any1 any
			_ = json.Unmarshal(resp.Data, &any1)
			result = map[string]any{"value": any1}
		}
	}
	r.mu.Lock()
	refs := append([]jobs.OutRef(nil), r.outRefs...)
	var warns []string
	if resp.Metadata != nil {
		warns = resp.Metadata.Warnings
	}
	r.mu.Unlock()
	if result == nil {
		result = map[string]any{}
	}
	bg, cancel := context.WithTimeout(context.Background(), 10_000_000_000)
	defer cancel()
	_ = r.s.store.Update(bg, r.job.JobID, jobs.Update{OutputRefs: &refs, Result: result, Warnings: &warns})
	r.mu.Lock()
	r.percent = 100
	prog := jobs.Progress{Percent: 100, Stage: "done", Steps: append([]jobs.Step(nil), r.steps...)}
	r.mu.Unlock()
	_ = r.s.store.Update(bg, r.job.JobID, jobs.Update{Progress: &prog})
	return nil, nil
}
