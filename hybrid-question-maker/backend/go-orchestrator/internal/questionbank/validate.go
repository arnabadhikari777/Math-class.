package questionbank

import (
	"fmt"
	"math"
	"regexp"
	"sort"
	"strings"
)

// Go port of validate_one() of the previous mcq-engine. Pure function: no network, no database, no AI. It is used ONLY for
// the teacher's own edits and manually added questions (the Math Class Question Bank page). The old extraction/review
// pipeline that also used it is gone.
//
// Rules of the house (unchanged): a problem becomes an issue (error | warning | info), questionable content is never
// "fixed" silently, and status is invalid (any error) > needs_review (any warning) > valid.

const (
	maxQuestion    = 4000
	maxOption      = 1000
	maxExplanation = 4000
	lowConfidence  = 0.6
)

var (
	difficulties   = []string{"easy", "medium", "hard", "unknown"}
	languages      = []string{"bn", "en", "mixed", "unknown"}
	origins        = []string{"extracted", "converted", "generated", "manual"}
	answerSources  = []string{"source_inline", "source_key", "ai", "teacher", "none"}
	matchStatuses  = []string{"matched", "not_matched", "mismatch", "none"}
	verifyMethods  = []string{"sympy_equation", "sympy_arithmetic", "llm_independent_solve", "none"}
	neverWaived    = map[string]bool{"missing_answer": true, "ambiguous_answer_reference": true, "answer_points_to_empty_option": true, "answer_mismatch": true, "source_answer_not_matched": true}
	imageHint      = regexp.MustCompile(`(?i)\b(figure|fig\.|diagram|graph|chart|shown (?:above|below)|given (?:figure|diagram|graph)|in the (?:figure|diagram|graph)|as shown|picture|histogram|ogive|number line|triangle abc|circle with centre)\b|চিত্র|ছবি|লেখচিত্র|রেখাচিত্র|নিচের চিত্রে|উপরের চিত্রে`)
	uncertain      = regexp.MustCompile(`\[\s*(?:\?+|unclear|illegible|অস্পষ্ট)\s*\]|\x{fffd}|\?{3,}`)
	bnRe           = regexp.MustCompile(`[\x{0980}-\x{09FF}]`)
	latinRe        = regexp.MustCompile(`[A-Za-z]`)
	answerDigitSet = "1234১২৩৪"
)

func in(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

func detectLanguage(text string) string {
	bn, la := len(bnRe.FindAllString(text, -1)), len(latinRe.FindAllString(text, -1))
	if bn+la < 3 {
		return "unknown"
	}
	ratio := float64(bn) / float64(bn+la)
	switch {
	case ratio > 0.8:
		return "bn"
	case ratio < 0.1:
		return "en"
	}
	return "mixed"
}

type issue struct{ Severity, Code, Message string }

func (i issue) m() map[string]any {
	return map[string]any{"severity": i.Severity, "code": i.Code, "message": i.Message}
}

type rec map[string]any

func (r rec) get(k string, def any) any {
	if v, ok := r[k]; ok {
		return v
	}
	return def
}

// truthy mimics Python truthiness for JSON values.
func truthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case float64:
		return t != 0
	case []any:
		return len(t) > 0
	case map[string]any:
		return len(t) > 0
	}
	return true
}

func isTrue(v any) bool { b, ok := v.(bool); return ok && b }

func isInt(v any) (int, bool) {
	f, ok := v.(float64)
	if !ok || f != math.Trunc(f) {
		return 0, false
	}
	return int(f), true
}

func unit(v any) (float64, bool) {
	f, ok := v.(float64)
	return f, ok && f >= 0 && f <= 1
}

func nonEmptyOrNil(s string) any {
	if s == "" {
		return nil
	}
	return s
}

func orStr(v any, def string) string {
	if truthy(v) {
		return pyStr(v)
	}
	return def
}

func parseOptions(raw any, issues *[]issue, norms *[]string) (map[string]string, []string) {
	var items []any
	switch t := raw.(type) {
	case map[string]any:
		for _, k := range keys {
			if v, ok := t[k]; ok {
				items = append(items, v)
			} else if v, ok := t[strings.ToLower(k)]; ok {
				items = append(items, v)
			} else {
				items = append(items, "")
			}
		}
		var extra []string
		for k := range t {
			up := strings.ToUpper(k)
			if up != "A" && up != "B" && up != "C" && up != "D" {
				extra = append(extra, k)
			}
		}
		sort.Strings(extra)
		for _, k := range extra {
			items = append(items, pyStr(t[k]))
		}
	case []any:
		for _, e := range t {
			if d, ok := e.(map[string]any); ok {
				if v, ok := d["text"]; ok {
					items = append(items, v)
				} else if v, ok := d["value"]; ok {
					items = append(items, v)
				} else {
					items = append(items, "")
				}
			} else {
				items = append(items, e)
			}
		}
	case nil:
	default:
		*issues = append(*issues, issue{"error", "options_not_a_list", "options must be a list of four option texts"})
	}
	var texts []string
	for i, it := range items {
		c, label := stripOptionLabel(clean(it))
		if label != "" {
			*norms = append(*norms, fmt.Sprintf("option_label_removed:%d", i+1))
		}
		texts = append(texts, c)
	}
	opts := map[string]string{}
	for i, k := range keys {
		if i < len(texts) {
			opts[k] = texts[i]
		} else {
			opts[k] = ""
		}
	}
	var extras []string
	if len(texts) > 4 {
		extras = texts[4:]
	}
	return opts, extras
}

// ValidateOne validates and standardises one question object. The result has the same keys as the old engine's output.
func ValidateOne(rawAny any, index int) map[string]any {
	raw, ok := rawAny.(map[string]any)
	if !ok {
		return map[string]any{"index": index, "validation_status": "invalid",
			"validation_issues": []any{issue{"error", "not_an_object", "question entry is not an object"}.m()},
			"question_text":     "", "options": map[string]any{"A": "", "B": "", "C": "", "D": ""}, "correct_option": nil}
	}
	r := rec(raw)
	var issues []issue
	var norms []string

	qtext := clean(r.get("question_text", r.get("text", nil)))
	switch n := runeLen(qtext); {
	case qtext == "":
		issues = append(issues, issue{"error", "missing_question_text", "The question text is empty"})
	case n < 5:
		issues = append(issues, issue{"error", "question_too_short", "The question text is too short to be meaningful"})
	case n > maxQuestion:
		issues = append(issues, issue{"error", "question_too_long", fmt.Sprintf("The question text is longer than %d characters", maxQuestion)})
	}

	opts, extras := parseOptions(r["options"], &issues, &norms)
	var filled []string
	for _, k := range keys {
		if opts[k] != "" {
			filled = append(filled, k)
		}
	}
	for _, k := range keys {
		lk := strings.ToLower(k)
		if opts[k] == "" {
			issues = append(issues, issue{"error", "missing_option_" + lk, fmt.Sprintf("Option %s is empty or missing", k)})
		} else if runeLen(opts[k]) > maxOption {
			issues = append(issues, issue{"error", fmt.Sprintf("option_%s_too_long", lk), fmt.Sprintf("Option %s is longer than %d characters", k, maxOption)})
		}
	}
	if len(extras) > 0 {
		issues = append(issues, issue{"error", "too_many_options", "More than four options were produced; Math Class tests need exactly four"})
	}
	seen := map[string]string{}
	for _, k := range filled {
		f := fold(opts[k])
		if prev, dup := seen[f]; dup {
			issues = append(issues, issue{"warning", "duplicate_options", fmt.Sprintf("Options %s and %s are the same", prev, k)})
		}
		seen[f] = k
	}

	// ---- correct answer ----
	ansRaw, hasAns := r["correct_option"]
	if !hasAns {
		ansRaw = r["answer"]
	}
	correct := answerKey(ansRaw)
	ansText := ""
	if ansRaw != nil {
		ansText = fold(pyStr(ansRaw))
	}
	var byText []string
	for _, k := range filled {
		if ansText != "" && fold(opts[k]) == ansText {
			byText = append(byText, k)
		}
	}
	ansStr, ansIsStr := ansRaw.(string)
	switch {
	case ansRaw == nil || (ansIsStr && strings.TrimSpace(ansStr) == ""):
		issues = append(issues, issue{"warning", "missing_answer", "No correct answer was identified; the teacher must choose one"})
	case correct != "" && len(byText) > 0 && !(len(byText) == 1 && byText[0] == correct) && ansIsStr && strings.ContainsRune(answerDigitSet, firstRune(strings.TrimSpace(ansStr))):
		issues = append(issues, issue{"warning", "ambiguous_answer_reference", fmt.Sprintf("The answer '%s' could mean option %s or the option with that text (%s); please choose", ansStr, correct, strings.Join(byText, ", "))})
		correct = ""
	case correct == "":
		if len(byText) == 1 {
			correct = byText[0]
			issues = append(issues, issue{"warning", "answer_matched_by_text", fmt.Sprintf("The answer was given as text and matched option %s; please confirm", correct)})
		} else {
			issues = append(issues, issue{"error", "invalid_answer_reference", "The correct answer does not point to option A, B, C or D"})
		}
	}
	if correct != "" && opts[correct] == "" {
		issues = append(issues, issue{"error", "answer_points_to_empty_option", fmt.Sprintf("The correct answer is %s, but that option is empty", correct)})
	}

	// ---- meta ----
	explanation := clean(r.get("explanation", r.get("solution", nil)))
	if runeLen(explanation) > maxExplanation {
		issues = append(issues, issue{"warning", "explanation_too_long", fmt.Sprintf("The explanation is longer than %d characters", maxExplanation)})
	}
	difficulty := strings.ToLower(strings.TrimSpace(orStr(r["difficulty"], "unknown")))
	if !in(difficulties, difficulty) {
		issues = append(issues, issue{"info", "unknown_difficulty", fmt.Sprintf("Unrecognised difficulty '%s'", difficulty)})
		difficulty = "unknown"
	}
	allText := strings.Join([]string{qtext, opts["A"], opts["B"], opts["C"], opts["D"]}, " ")
	lang := strings.ToLower(strings.TrimSpace(orStr(r["language"], "")))
	detected := detectLanguage(allText)
	if !in(languages, lang) {
		lang = detected
	} else if detected != "unknown" && lang != detected && lang != "mixed" && detected != "mixed" {
		issues = append(issues, issue{"warning", "language_mismatch", fmt.Sprintf("Declared language '%s' differs from the script found in the text ('%s')", lang, detected)})
	}

	// ---- images ----
	requiresImage := isTrue(r["requires_image"])
	if !requiresImage && imageHint.MatchString(allText) {
		issues = append(issues, issue{"warning", "possible_missing_image_flag", "The wording refers to a figure or graph but the question is not marked as needing an image"})
	}
	if requiresImage {
		issues = append(issues, issue{"info", "image_required", ImageNote})
	}
	var teacherImage any
	if d, ok := r["teacher_image"].(map[string]any); ok {
		teacherImage = d
	}
	figureRefs := []any{}
	if l, ok := r["source_figure_refs"].([]any); ok {
		for _, e := range l {
			if d, ok := e.(map[string]any); ok && len(figureRefs) < 20 {
				figureRefs = append(figureRefs, d)
			}
		}
	}

	// ---- uncertainty ----
	if uncertain.MatchString(allText) {
		issues = append(issues, issue{"warning", "uncertain_source_text", "Part of the text is marked unclear or contains broken characters"})
	}
	rawFlags := []string{}
	flags := []any{}
	if l, ok := r["flags"].([]any); ok {
		for _, f := range l {
			if s, ok := f.(string); ok {
				rawFlags = append(rawFlags, s)
				if c := clean(s); c != "" && len(flags) < 20 {
					flags = append(flags, c)
				}
			}
		}
	}
	var conf any
	if f, ok := unit(r["confidence"]); ok {
		conf = f
		if f < lowConfidence {
			issues = append(issues, issue{"warning", "low_confidence", fmt.Sprintf("Extraction/generation confidence is low (%.2f)", f)})
		}
	}
	hasFlag := func(name string) bool {
		for _, f := range flags {
			if f == name {
				return true
			}
		}
		return false
	}
	if hasFlag("ocr_source") {
		issues = append(issues, issue{"warning", "ocr_source", "The text was read from an image by OCR: check numbers, symbols (degree, root, fractions) and Bengali letters"})
	}
	if isTrue(r["needs_review"]) && !hasFlag("ocr_source") {
		issues = append(issues, issue{"warning", "marked_uncertain", "An earlier stage marked this question for review"})
	}

	// ---- the answer record ----
	aSrc := strings.ToLower(strings.TrimSpace(orStr(r["answer_source"], "")))
	if !in(answerSources, aSrc) {
		if correct == "" {
			aSrc = "none"
		} else {
			aSrc = "unknown"
		}
	}
	srcFound := isTrue(r["source_answer_found"]) || aSrc == "source_inline" || aSrc == "source_key"
	var srcAnswer any
	if srcFound {
		srcAnswer = nonEmptyOrNil(clean(r["source_answer"]))
	}
	match := strings.ToLower(strings.TrimSpace(orStr(r["answer_match_status"], "")))
	if !in(matchStatuses, match) {
		switch {
		case !srcFound:
			match = "none"
		case correct != "":
			match = "matched"
		default:
			match = "not_matched"
		}
	}
	method := strings.ToLower(strings.TrimSpace(orStr(r["verification_method"], "none")))
	if !in(verifyMethods, method) {
		method = "none"
	}
	verified := isTrue(r["answer_verified"]) && method != "none" && aSrc != "teacher"
	var vconf any
	if f, ok := unit(r["verification_confidence"]); ok {
		vconf = f
	}
	vissues := []any{}
	if l, ok := r["verification_issues"].([]any); ok {
		for _, e := range l {
			if s, ok := e.(string); ok && clean(s) != "" && len(vissues) < 20 {
				vissues = append(vissues, clean(s))
			}
		}
	}
	var statusKey string
	switch {
	case aSrc == "teacher":
		if !srcFound {
			match = "none"
		}
		statusKey = "teacher_confirmed"
	case correct == "":
		if srcFound {
			statusKey = "source_not_matched"
			issues = append(issues, issue{"warning", "source_answer_not_matched", "The answer printed in the source could not be matched to one of the options; please choose the correct option"})
		} else {
			statusKey = "no_source_answer"
		}
	case match == "mismatch":
		statusKey = "answer_mismatch"
		issues = append(issues, issue{"warning", "answer_mismatch", "An independent check gives a different answer than the one in use; please check which is right"})
	case verified:
		statusKey = "independently_verified"
	case srcFound && match == "matched":
		statusKey = "source_matched"
		issues = append(issues, issue{"info", "answer_from_source", "The answer comes from the source document and matches an option"})
	case aSrc == "ai":
		statusKey = "verification_uncertain"
		issues = append(issues, issue{"warning", "verification_uncertain", "The answer was worked out by the AI and could not be independently verified; please check it"})
	default:
		statusKey = "answer_set"
	}
	if in(rawFlags, "basic_reading") {
		issues = append(issues, issue{"warning", "basic_reading", "Basic text reading was used (advanced AI was unavailable): the answer, topic and difficulty were not worked out"})
	}
	for _, f := range rawFlags {
		if strings.HasPrefix(f, "suspicious_ocr:") {
			issues = append(issues, issue{"warning", "suspicious_ocr", fmt.Sprintf("OCR may have misread a symbol (%s); compare with the original page", strings.ReplaceAll(strings.SplitN(f, ":", 2)[1], "_", " "))})
			break
		}
	}
	if in(rawFlags, "needs_image_review") {
		issues = append(issues, issue{"info", "needs_image_review", "The figure was not seen by the AI: attach the image and check the question against it"})
	}
	origin := strings.ToLower(strings.TrimSpace(orStr(r["origin"], orStr(r["source_kind"], ""))))
	var originV any
	if in(origins, origin) {
		originV = origin
	}

	// ---- source reference ----
	srcIn, _ := r["source"].(map[string]any)
	if srcIn == nil {
		srcIn = map[string]any{}
	}
	pageV, hasPage := srcIn["page_number"]
	if !hasPage {
		pageV = r["source_page"]
	}
	var page any
	if p, ok := isInt(pageV); ok && p >= 1 {
		page = p
	}
	fileV, hasFile := srcIn["file_name"]
	if !hasFile {
		fileV = r["source_file"]
	}
	var region any
	if d, ok := srcIn["region"].(map[string]any); ok {
		region = d
	}
	source := map[string]any{"file_name": nonEmptyOrNil(clean(fileV)), "page_number": page, "region": region}
	if page == nil {
		issues = append(issues, issue{"info", "missing_source_page", "No source page number is recorded"})
	}

	reviewed := isTrue(r["teacher_reviewed"])
	if reviewed {
		for i := range issues {
			if issues[i].Severity == "warning" && !neverWaived[issues[i].Code] {
				issues[i].Severity, issues[i].Message = "info", issues[i].Message+" (accepted by the teacher)"
			}
		}
	}
	status := "valid"
	for _, i := range issues {
		if i.Severity == "error" {
			status = "invalid"
			break
		}
	}
	if status == "valid" {
		for _, i := range issues {
			if i.Severity == "warning" {
				status = "needs_review"
				break
			}
		}
	}
	optsList := []string{opts["A"], opts["B"], opts["C"], opts["D"]}
	optsAny := map[string]any{"A": opts["A"], "B": opts["B"], "C": opts["C"], "D": opts["D"]}
	extraAny := []any{}
	for _, e := range extras {
		extraAny = append(extraAny, e)
	}
	issuesAny := []any{}
	for _, i := range issues {
		issuesAny = append(issuesAny, i.m())
	}
	normsAny := []any{}
	for _, n := range norms {
		normsAny = append(normsAny, n)
	}
	var correctV any
	if correct != "" {
		correctV = correct
	}
	var imgNote any
	if requiresImage {
		imgNote = ImageNote
	}
	numOrNil := func(v any) any {
		if f, ok := v.(float64); ok {
			return f
		}
		return nil
	}
	intOrNil := func(v any) any {
		if i, ok := isInt(v); ok {
			return i
		}
		return nil
	}
	out := map[string]any{
		"index": index, "question_text": qtext, "options": optsAny, "extra_options": extraAny, "correct_option": correctV,
		"explanation": explanation, "subject": nonEmptyOrNil(clean(r["subject"])), "topic": nonEmptyOrNil(clean(r["topic"])),
		"difficulty": difficulty, "language": lang, "requires_image": requiresImage, "image_requirement_note": imgNote,
		"teacher_image": teacherImage, "source_figure_refs": figureRefs, "source": source, "confidence": conf, "flags": flags,
		"answer_verified": verified, "source_answer": srcAnswer, "source_answer_found": srcFound, "answer_source": aSrc,
		"answer_match_status": match, "verification_method": method, "verification_confidence": vconf, "verification_issues": vissues,
		"answer_status": statusKey, "origin": originV, "ai_provider": nonEmptyOrNil(clean(r["ai_provider"])), "ai_model": nonEmptyOrNil(clean(r["ai_model"])),
		"ai_level": nonEmptyOrNil(clean(r["ai_level"])), "original_text": nonEmptyOrNil(clean(r["original_text"])),
		"source_solution": nonEmptyOrNil(clean(r["source_solution"])), "extraction_method": nonEmptyOrNil(clean(r["extraction_method"])),
		"metadata_source": nonEmptyOrNil(clean(r["metadata_source"])), "ocr_confidence": numOrNil(r["ocr_confidence"]),
		"source_number": intOrNil(r["source_number"]), "chunk_index": intOrNil(r["chunk_index"]), "teacher_reviewed": reviewed,
		"normalizations": normsAny, "validation_status": status, "validation_issues": issuesAny,
		"content_key": contentKey(qtext, optsList), "text_key": textKey(qtext), "option_set_key": optionSetKey(qtext, optsList),
	}
	return out
}

func firstRune(s string) rune {
	for _, r := range s {
		return r
	}
	return 0
}
