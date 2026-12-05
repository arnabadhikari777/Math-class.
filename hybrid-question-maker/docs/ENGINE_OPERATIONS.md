# Engine operations (Phase 2)

All paths are relative to the work directory (`HYBRID_WORK_DIR`). Every request carries `input.refs` (file refs) and `input.params`.
Results are in `data`; produced files are in `output_refs` (with `sha256`). `output_dir` (param) defaults to `jobs/<job_id>/<engine>`.

## pdf-extraction (Python, PyMuPDF)
| Operation | Params | Result |
|---|---|---|
| `extract_text` | `pages` (list, 1-based, or `"all"`) | `document{page_count,metadata,toc}`, `pages[]` (`page_number,width,height,rotation,char_count,word_count,image_count,classification,needs_ocr,suspect_char_ratio,text?`), `scanned_pages[]`, `text_ref`. Full structure with block/line/span **bounding boxes, fonts and sizes** goes to `text.json` (streamed page by page, so large PDFs are not held in memory) |
| `extract_pages` | `pages`, `dpi` 72-400 (200), `only_needs_ocr`, `grayscale` | renders pages to `pages/page-NNNN.png` for the image/OCR engines |
| `extract_images` | `pages`, `min_size` (32), `max_images` (500) | embedded images saved once per xref with page, size, format and placement boxes |
Page classification: `text_layer_ok`, `blank`, `image_only`, `vector_graphics_only`, `low_text_full_page_image`, `garbled_text_layer`. A page needs OCR when it has (almost) no text but images or vector drawings,
or when its text layer contains many characters outside Latin/Bengali/maths ranges (typical for shaped Bengali text and legacy fonts - verified with the `text_bn.pdf` fixture).
Limits: `PDF_MAX_BYTES` (100 MB), `PDF_MAX_PAGES` (1000). Encrypted PDFs are refused (`pdf_encrypted`). **No OCR happens here.**

## image-processing (C++, OpenCV)
| Operation | Params | Result |
|---|---|---|
| `preprocess_image` | `profile` ocr/conservative/binary, `denoise`, `deskew`, `enhance_contrast`, `binarize`, `binarize_method` adaptive/otsu, `rotate_deg` (multiple of 90), `max_skew_deg` (15), `min_long_side` (1000), `max_long_side` (4000), `find_text_regions` | `processed/<name>-pre.png`; `applied_steps`, `skipped_steps`, `transform{scale,rotate_deg,deskew_deg}`, `quality{blank,sharpness,rotated_90_suspected,...}`, `text_regions[]`, `figure_regions[]` |
| `crop_regions` | `regions[{id,x,y,width,height}]` (max 500), `padding` | one PNG per region under `crops/` (clipped to the image; invalid/outside regions are rejected) |
| `detect_diagrams` | - | `regions[{x,y,width,height,kind: diagram|photo,score}]` |
Defaults are conservative so maths symbols survive: gray-scale, light denoise (h=5), deskew only when the projection-profile evidence is clear, CLAHE contrast; binarisation is opt-in.
The source image is never modified (outputs are new files; writing over the source is refused). A 90-degree rotation is only *reported* (`rotated_90_suspected`) because its direction cannot be guessed;
the OCR engine's `auto_orient` (Tesseract OSD) corrects it. Diagram detection is heuristic (connected line art much larger than text characters, plus halftone blocks); small figures can be missed.

## ocr-engine (C++, Tesseract + Leptonica)
| Operation | Params | Result |
|---|---|---|
| `recognize_text` | `languages` (`ben+eng` default, up to 4), `psm` (3), `dpi`, `min_confidence` (70), `auto_orient`, `regions[{id,x,y,width,height}]`, `page_number` | `text`, `lines[]` (`bbox`, `confidence`, `uncertain`, `words[]` with the same fields), `mean_confidence`, `uncertain_words/lines`, `orientation`, per-region results; full result also written to `ocr.json` |
| `recognize_math` | as above (+ `whole_image`) | `expressions[]` with `text`, `latex:null`, `status` **approximate / uncertain / unsupported**, `reason`, `confidence`, `needs_review:true`, `source{image,bbox,crop_ref_id}`; uncertain/unsupported expressions keep a cropped source image (`math/`) |
Mathematics: Tesseract has no equation model installed here (`equ.traineddata` is not present), so `recognize_math` returns a text approximation only; fractions, roots, sums, integrals and stacked layouts are labelled
`unsupported`, odd symbols or low confidence `uncertain`, and **nothing is ever reported as verified**. Measured example: `x^2 + 5x + 6 = 0` was read as `x42 +5x +6=0` (confidence 46) and flagged `uncertain`.
Language data is discovered in `TESSDATA_PREFIX`, `HQM_TESSDATA_DIR` and the usual system folders; a missing language gives `language_data_missing` listing what is installed (`docs/INSTALL.md`).

## ai-engine (Python)
| Operation | Params | Result |
|---|---|---|
| `understand_question` | `text` or a structured-content ref (`pages[].text`; `page_numbers`) | `question_type, language, topic, difficulty, has_math, has_diagram, options, confidence, flags` |
| `generate_questions` | `count` 1-20, `language` bn/en, `difficulty`, `question_type`, `topic`, optional source text, `seed` (local) | `questions[{text,type,answer,solution_steps,...,answer_verified}]` (LLM answers are *not* verified: a warning says so) |
| `reason_math` | text | `steps[]`, `final_answer`, `confidence`, plus an independent `symbolic_check` (sympy); a disagreement lowers confidence to <= 0.3 and warns |
| `verify_answer` | text + `answer` | `verdict` correct/incorrect/uncertain, `expected_answer`, `checks[]`; the sympy check overrides/qualifies the LLM verdict |
| `list_models` | `provider`, `check_live` | per-provider `configured`, `is_default`, models with `default` and (live) `available`; keys are never returned |
Common params: `provider`, `model` (must be in the provider's configured list), `fallback` (bool), `temperature` 0-1.
Providers (`src/ai_engine/providers/`, selected by configuration, no code change): `local` (offline rule-based + sympy, limited, needs nothing), `openai` / `compat` (OpenAI-compatible Chat Completions: OpenAI, OpenRouter, Ollama, vLLM ...),
`anthropic` (Messages API), `gemini` (generateContent). Keys only from environment variables; they travel in headers and are never logged, returned, or stored. Model output is parsed (fences/chatter tolerated),
validated against a schema, repaired with one re-prompt, otherwise `invalid_ai_response` (retryable). Transient failures (429/5xx/timeouts) are retried with backoff and may fall back to `AI_FALLBACK_PROVIDERS`.
Document text is wrapped in `<document>` tags and the system prompt tells the model to treat it as data (prompt-injection mitigation, not a guarantee). sympy only parses text that passes a strict character/identifier allow-list.
