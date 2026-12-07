"""Validation and standardisation of one AI-generated MCQ. Pure functions: no network, no database, no AI calls.

Rules of the house:
  * never "fix" questionable content silently: a problem becomes an issue (severity error | warning | info);
  * normalisation is limited to whitespace/Unicode composition and removing an option label the model copied;
  * status: invalid (any error) > needs_review (any warning) > valid.  An answer the engine could not trace is NEVER guessed.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .normalize import KEYS, answer_key, clean, content_key, fold, strip_option_label

MAX_QUESTION = 4000
MAX_OPTION = 1000
MAX_EXPLANATION = 4000
IMAGE_NOTE = "Image Required"
DIFFICULTIES = ("easy", "medium", "hard", "unknown")
LANGUAGES = ("bn", "en", "mixed", "unknown")
LOW_CONFIDENCE = 0.6
_NEVER_WAIVED = {"missing_answer", "ambiguous_answer_reference", "answer_points_to_empty_option"}

# wording that normally means "look at the picture"; only ever used to RAISE a warning, never to set the flag
_IMAGE_HINT = re.compile(
    r"(?i)\b(figure|fig\.|diagram|graph|chart|shown (?:above|below)|given (?:figure|diagram|graph)|in the (?:figure|diagram|graph)|"
    r"as shown|picture|histogram|ogive|number line|triangle abc|circle with centre)\b|চিত্র|ছবি|লেখচিত্র|রেখাচিত্র|নিচের চিত্রে|উপরের চিত্রে")
_UNCERTAIN = re.compile(r"\[\s*(?:\?+|unclear|illegible|অস্পষ্ট)\s*\]|\ufffd|\?{3,}")
_BN = re.compile(r"[\u0980-\u09FF]")
_LATIN = re.compile(r"[A-Za-z]")


def detect_language(text: str) -> str:
    bn, la = len(_BN.findall(text)), len(_LATIN.findall(text))
    if bn + la < 3:
        return "unknown"
    ratio = bn / (bn + la)
    return "bn" if ratio > 0.8 else "en" if ratio < 0.1 else "mixed"


class Issue(dict):
    def __init__(self, severity: str, code: str, message: str):
        super().__init__(severity=severity, code=code, message=message)


def _options(raw: Any, issues: List[Issue], norm: List[str]):
    """-> ({A..D: text}, extra_options[])  Accepts [str x n], {A:..}, [{key,text}], [{label,text}]."""
    items: List[str] = []
    if isinstance(raw, dict):
        for k in KEYS:
            items.append(raw.get(k) if k in raw else raw.get(k.lower(), ""))
        extra = [raw[k] for k in raw if str(k).upper() not in KEYS]
        items += [str(e) for e in extra]
    elif isinstance(raw, list):
        for e in raw:
            if isinstance(e, dict):
                items.append(e.get("text", e.get("value", "")))
            else:
                items.append(e)
    elif raw is None:
        items = []
    else:
        issues.append(Issue("error", "options_not_a_list", "options must be a list of four option texts"))
    texts: List[str] = []
    for i, t in enumerate(items):
        c = clean(t)
        c2, label = strip_option_label(c)
        if label:
            norm.append(f"option_label_removed:{i + 1}")
        texts.append(c2)
    opts = {k: (texts[i] if i < len(texts) else "") for i, k in enumerate(KEYS)}
    extras = texts[4:]
    return opts, extras


def validate_one(raw: Any, index: int = 0) -> Dict[str, Any]:
    issues: List[Issue] = []
    norm: List[str] = []
    if not isinstance(raw, dict):
        return {"index": index, "validation_status": "invalid", "validation_issues": [Issue("error", "not_an_object", "question entry is not an object")],
                "question_text": "", "options": {k: "" for k in KEYS}, "correct_option": None}

    qtext = clean(raw.get("question_text", raw.get("text")))
    if not qtext:
        issues.append(Issue("error", "missing_question_text", "The question text is empty"))
    elif len(qtext) < 5:
        issues.append(Issue("error", "question_too_short", "The question text is too short to be meaningful"))
    elif len(qtext) > MAX_QUESTION:
        issues.append(Issue("error", "question_too_long", f"The question text is longer than {MAX_QUESTION} characters"))

    opts, extras = _options(raw.get("options"), issues, norm)
    filled = [k for k in KEYS if opts[k]]
    for k in KEYS:
        if not opts[k]:
            issues.append(Issue("error", f"missing_option_{k.lower()}", f"Option {k} is empty or missing"))
        elif len(opts[k]) > MAX_OPTION:
            issues.append(Issue("error", f"option_{k.lower()}_too_long", f"Option {k} is longer than {MAX_OPTION} characters"))
    if extras:
        issues.append(Issue("error", "too_many_options", "More than four options were produced; Math Class tests need exactly four"))
    seen: Dict[str, str] = {}
    for k in filled:
        f = fold(opts[k])
        if f in seen:
            issues.append(Issue("warning", "duplicate_options", f"Options {seen[f]} and {k} are the same"))
        seen[f] = k

    # ---- correct answer ------------------------------------------------------------------------
    ans_raw = raw.get("correct_option", raw.get("answer"))
    correct = answer_key(ans_raw)
    ans_text = fold(str(ans_raw)) if ans_raw is not None else ""
    by_text = [k for k in filled if ans_text and fold(opts[k]) == ans_text]
    if ans_raw is None or (isinstance(ans_raw, str) and not ans_raw.strip()):
        issues.append(Issue("warning", "missing_answer", "No correct answer was identified; the teacher must choose one"))
    elif correct is not None and by_text and by_text != [correct] and isinstance(ans_raw, str) and ans_raw.strip()[:1] in "1234১২৩৪":
        # "4" can mean "option number 4" or "the option whose text is 4": numeric answers are common in maths, so never guess
        issues.append(Issue("warning", "ambiguous_answer_reference", f"The answer '{ans_raw}' could mean option {correct} or the option with that text ({', '.join(by_text)}); please choose"))
        correct = None
    elif correct is None:
        if len(by_text) == 1:
            correct = by_text[0]
            issues.append(Issue("warning", "answer_matched_by_text", f"The answer was given as text and matched option {correct}; please confirm"))
        else:
            issues.append(Issue("error", "invalid_answer_reference", "The correct answer does not point to option A, B, C or D"))
    if correct is not None and not opts[correct]:
        issues.append(Issue("error", "answer_points_to_empty_option", f"The correct answer is {correct}, but that option is empty"))

    # ---- meta ----------------------------------------------------------------------------------
    explanation = clean(raw.get("explanation", raw.get("solution")))
    if len(explanation) > MAX_EXPLANATION:
        issues.append(Issue("warning", "explanation_too_long", f"The explanation is longer than {MAX_EXPLANATION} characters"))
    difficulty = str(raw.get("difficulty") or "unknown").strip().lower()
    if difficulty not in DIFFICULTIES:
        issues.append(Issue("info", "unknown_difficulty", f"Unrecognised difficulty '{difficulty}'"))
        difficulty = "unknown"
    all_text = " ".join([qtext] + [opts[k] for k in KEYS])
    lang = str(raw.get("language") or "").strip().lower()
    detected = detect_language(all_text)
    if lang not in LANGUAGES:
        lang = detected
    elif detected != "unknown" and lang != detected and "mixed" not in (lang, detected):
        issues.append(Issue("warning", "language_mismatch", f"Declared language '{lang}' differs from the script found in the text ('{detected}')"))

    # ---- images ----------------------------------------------------------------------------------
    requires_image = raw.get("requires_image") is True
    if requires_image is False and _IMAGE_HINT.search(all_text):
        issues.append(Issue("warning", "possible_missing_image_flag", "The wording refers to a figure or graph but the question is not marked as needing an image"))
    if requires_image:
        issues.append(Issue("info", "image_required", IMAGE_NOTE))
    teacher_image = raw.get("teacher_image") if isinstance(raw.get("teacher_image"), dict) else None
    figure_refs = [r for r in (raw.get("source_figure_refs") or []) if isinstance(r, dict)][:20]

    # ---- uncertainty ----------------------------------------------------------------------------
    if _UNCERTAIN.search(all_text):
        issues.append(Issue("warning", "uncertain_source_text", "Part of the text is marked unclear or contains broken characters"))
    flags = [clean(f) for f in (raw.get("flags") or []) if isinstance(f, str) and clean(f)][:20]
    conf = raw.get("confidence")
    conf = float(conf) if isinstance(conf, (int, float)) and not isinstance(conf, bool) and 0 <= conf <= 1 else None
    if conf is not None and conf < LOW_CONFIDENCE:
        issues.append(Issue("warning", "low_confidence", f"Extraction/generation confidence is low ({conf:.2f})"))
    if "ocr_source" in flags:
        issues.append(Issue("warning", "ocr_source", "The text was read from an image by OCR: check numbers, symbols (degree, root, fractions) and Bengali letters"))
    if raw.get("needs_review") is True and "ocr_source" not in flags:
        issues.append(Issue("warning", "marked_uncertain", "An earlier stage marked this question for review"))
    verified = raw.get("answer_verified") is True
    if not verified:
        issues.append(Issue("info", "answer_not_verified", "The correct answer has not been independently verified"))

    # ---- source reference ----------------------------------------------------------------------
    src_in = raw.get("source") if isinstance(raw.get("source"), dict) else {}
    page = src_in.get("page_number", raw.get("source_page"))
    page = page if isinstance(page, int) and not isinstance(page, bool) and page >= 1 else None
    source = {"file_name": clean(src_in.get("file_name", raw.get("source_file"))) or None, "page_number": page,
              "region": src_in.get("region") if isinstance(src_in.get("region"), dict) else None}
    if page is None:
        issues.append(Issue("info", "missing_source_page", "No source page number is recorded"))

    # The teacher's explicit approval settles WARNINGS (doubtful OCR, low confidence ...) but never errors, and never a missing or
    # ambiguous answer: those must be fixed, not waved through.
    reviewed = raw.get("teacher_reviewed") is True
    if reviewed:
        for i in issues:
            if i["severity"] == "warning" and i["code"] not in _NEVER_WAIVED:
                i["severity"], i["message"] = "info", f"{i['message']} (accepted by the teacher)"
    status = "invalid" if any(i["severity"] == "error" for i in issues) else "needs_review" if any(i["severity"] == "warning" for i in issues) else "valid"
    opts_list = [opts[k] for k in KEYS]
    return {
        "index": index,
        "question_text": qtext,
        "options": opts,
        "extra_options": extras,
        "correct_option": correct,
        "explanation": explanation,
        "subject": clean(raw.get("subject")) or None,
        "topic": clean(raw.get("topic")) or None,
        "difficulty": difficulty,
        "language": lang,
        "requires_image": requires_image,
        "image_requirement_note": IMAGE_NOTE if requires_image else None,
        "teacher_image": teacher_image,
        "source_figure_refs": figure_refs,
        "source": source,
        "confidence": conf,
        "flags": flags,
        "answer_verified": verified,
        "teacher_reviewed": reviewed,
        "normalizations": norm,
        "validation_status": status,
        "validation_issues": [dict(i) for i in issues],
        "content_key": content_key(qtext, opts_list),
    }


def validate_batch(items: List[Any]) -> Dict[str, Any]:
    out = [validate_one(q, i) for i, q in enumerate(items)]
    first: Dict[str, int] = {}
    dups = 0
    for q in out:
        if q.get("content_key") is None or not q.get("question_text"):
            continue
        k = q["content_key"]
        if k in first:
            dups += 1
            q["duplicate_of_index"] = first[k]
            q["validation_issues"].append(dict(Issue("warning", "duplicate_in_batch", f"Same question and options as question #{first[k] + 1} in this job")))
            if q["validation_status"] == "valid":
                q["validation_status"] = "needs_review"
        else:
            first[k] = q["index"]
    summary = {"total": len(out), "valid": 0, "needs_review": 0, "invalid": 0, "duplicates": dups, "requires_image": sum(1 for q in out if q.get("requires_image"))}
    for q in out:
        summary[q["validation_status"]] += 1
    return {"questions": out, "summary": summary}
