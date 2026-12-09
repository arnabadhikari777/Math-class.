"""Answer handling for extracted MCQs: what the SOURCE says, which option that is, and whether anything INDEPENDENT agrees.

Three different facts, three different fields (they used to be collapsed into one "answer not verified" badge):

  source_answer / source_answer_found / answer_source   WHERE the answer came from
        answer_source: source_inline (printed next to the question) | source_key (answer-key section of the PDF)
                       | ai (the model worked it out; the document does not say) | none
  answer_match_status                                    did the source answer map onto exactly one option?
        matched | not_matched | mismatch (an independent check disagrees) | none (no source answer)
  answer_verified / verification_method / verification_confidence / verification_issues
        INDEPENDENT verification only. The model's own answer is never "verified" by itself.

Nothing here guesses: a check that cannot decide says so (verification_method "none", issue "verification_not_possible").
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple

from . import mathcheck
from .mcqparse import _KEY as _LABEL_KEY, to_int

KEYS = ("A", "B", "C", "D")
_FOLD_DROP = re.compile(r"[\s\.,;:!\?\"'`\u2018\u2019\u201c\u201d]+")


def _fold(text: str) -> str:
    return _FOLD_DROP.sub(" ", mathcheck.normalise(str(text or "")).casefold()).strip()


def letter_of(value: Any) -> Optional[str]:
    """'b', '(B)', 'ক', 'Option C', 'উত্তর: খ' -> 'A'..'D'; None when it is not a plain option label."""
    if value is None or isinstance(value, bool):
        return None
    s = str(value).strip()
    m = re.fullmatch(r"(?i)(?:option|ans(?:wer)?|উত্তর)?\s*[:\-]?\s*[\(\[]?\s*([A-Da-d]|[কখগঘ])\s*[\)\]]?\s*\.?", s)
    if not m:
        return None
    return _LABEL_KEY.get(m.group(1).lower()) if m.group(1).lower() in _LABEL_KEY else None


def map_source_answer(source_answer: Any, options: List[str]) -> Tuple[Optional[str], str]:
    """-> (option letter or None, reason). reason: label | text | numeric | ambiguous | no_match | empty."""
    if source_answer is None or not str(source_answer).strip():
        return None, "empty"
    lab = letter_of(source_answer)
    opts = [str(o or "") for o in options[:4]]
    if lab is not None:
        return (lab, "label") if opts[KEYS.index(lab)].strip() else (None, "no_match")
    f = _fold(source_answer)
    by_text = [KEYS[i] for i, o in enumerate(opts) if o.strip() and _fold(o) == f]
    if len(by_text) == 1:
        return by_text[0], "text"
    if len(by_text) > 1:
        return None, "ambiguous"
    x = _pure_number(str(source_answer))
    if x is not None:
        by_num = [KEYS[i] for i, o in enumerate(opts) if (_pure_number(o) is not None and _pure_number(o) == x)]
        if len(by_num) == 1:
            return by_num[0], "numeric"
        if len(by_num) > 1:
            return None, "ambiguous"
    return None, "no_match"


_NUM = r"[-+]?\d+(?:\.\d+)?(?:\s*/\s*\d+)?"
_PURE = re.compile(rf"^\s*(?:[A-Za-z]\s*=\s*)?({_NUM})\s*$")


def _pure_number(text: str) -> Optional[Fraction]:
    """The value of an option that is JUST a number ("4", "-3", "1/2", "0.5", "x = 4", Bengali digits); anything else -> None."""
    m = _PURE.match(mathcheck.normalise(str(text)).replace(",", ""))
    if not m:
        return None
    try:
        return Fraction(m.group(1).replace(" ", ""))
    except (ValueError, ZeroDivisionError):
        return None


# ---- deterministic (SymPy) independent check -------------------------------------------------------------------
_SOLVE_WORDS = re.compile(r"(?i)\b(solve|find|value\s+of|what\s+is|evaluate|calculate|simplify|root|solution)\b|সমাধান|মান|নির্ণয়|কত")
_COMPOUND_WORDS = re.compile(r"(?i)\b(sum|product|difference|ratio|average|mean|square|cube|double|twice|half|percent)\b|%|যোগফল|গুণফল|বিয়োগফল|অনুপাত|গড়|বর্গ|ঘন|দ্বিগুণ|অর্ধেক|শতকরা")


def verify_deterministic(question_text: str, options: List[str]) -> Optional[Dict[str, Any]]:
    """Solve the question with SymPy when it is a plain "solve this equation" / "evaluate this arithmetic" question and every
    option is a plain number. Returns None when the question is outside what can be checked safely (never a guess).

    -> {"method", "expected_option" (None when no/several options match), "matching_options", "value", "confidence"}"""
    vals = [_pure_number(o) for o in options[:4]]
    if len(vals) < 4 or any(v is None for v in vals):
        return None
    text = question_text or ""
    # equation route: exactly one equation, one unknown, a question that ASKS for that unknown
    # find_equations may run on into the words after the equation ("x + 3 = 7 then x"): cut at the first word of 2+ letters
    eqs = [re.split(r"\s+[A-Za-z\u0980-\u09FF]{2,}\b", e, 1)[0].strip() for e in mathcheck.find_equations(text)]
    if len(eqs) == 1 and "=" in eqs[0]:
        try:
            r = mathcheck.solve_equation(eqs[0])
        except Exception:
            r = None
        if r and r["solutions"]:
            rest = text.replace(eqs[0], " ")
            sym = r["symbol"]
            asks = _SOLVE_WORDS.search(rest) or re.search(rf"\b{re.escape(sym)}\s*=\s*(?:\?|কত)", rest)   # "If x + 3 = 7 then x = ?"
            if (asks and not _COMPOUND_WORDS.search(rest) and not re.search(rf"\d\s*{re.escape(sym)}\b|\b{re.escape(sym)}\s*[\^²³]", mathcheck.normalise(rest))
                    and not re.search(r"[0-9]", mathcheck.normalise(rest))):
                sols = [mathcheck.parse_number(s) for s in r["solutions"]]
                sols = [s for s in sols if s is not None]
                if sols:
                    return _compare("sympy_equation", vals, sols, r["solutions"])
    # arithmetic route
    val = None
    try:
        val = mathcheck.evaluate_arithmetic(text)
    except Exception:
        val = None
    if val is not None:
        expr_m = re.search(r"((?:[0-9.]+|\([0-9+\-*/^(). ]+\))(?:\s*[+\-*/^×÷]\s*(?:[0-9.]+|\([0-9+\-*/^(). ]+\)))+)", mathcheck.normalise(text))
        rest = mathcheck.normalise(text).replace(expr_m.group(1), " ") if expr_m else text
        bare = re.fullmatch(r"[\s=?।.:]*", rest) is not None      # "12 + 15 = ?" : nothing but the expression
        if (_SOLVE_WORDS.search(rest) or bare) and not _COMPOUND_WORDS.search(rest) and not re.search(r"[0-9]", rest):
            num = mathcheck.parse_number(val)
            if num is not None:
                return _compare("sympy_arithmetic", vals, [num], [val])
    return None


def _compare(method: str, vals: List[Fraction], targets: List[Fraction], shown: List[str]) -> Dict[str, Any]:
    match = [KEYS[i] for i, v in enumerate(vals) if any(abs(float(v) - float(t)) <= 1e-9 * max(1.0, abs(float(t))) for t in targets)]
    return {"method": method, "expected_option": match[0] if len(match) == 1 else None, "matching_options": match, "value": ", ".join(shown), "confidence": 0.95}


# ---- the per-question answer record ---------------------------------------------------------------------------
def apply_answers(q: Dict[str, Any], key_answers: Optional[Dict[int, str]] = None, ambiguous_numbers: Optional[set] = None) -> Dict[str, Any]:
    """Fill the answer fields of one extracted question (mutates and returns q). Pure: no network, no model call.

    Reads from q: options (list), correct_option (the model's pick), answer_in_source, source_answer, source_number.
    """
    opts = [str(o or "") for o in (q.get("options") or [])]
    issues: List[str] = []
    ai_pick = letter_of(q.get("correct_option"))
    inline_text = q.get("source_answer") if isinstance(q.get("source_answer"), str) and q.get("source_answer").strip() else None
    no = q.get("source_number") if isinstance(q.get("source_number"), int) else None
    key_letter = (key_answers or {}).get(no) if no is not None else None
    if key_letter is None and no is not None and ambiguous_numbers and no in ambiguous_numbers:
        issues.append("answer_key_number_ambiguous")

    source_answer: Optional[str] = None
    answer_source = "none"
    chosen: Optional[str] = None
    match_status = "none"

    if q.get("answer_in_source") is True and (inline_text or ai_pick):
        source_answer = inline_text or ai_pick
        answer_source = "source_inline"
        mapped, why = map_source_answer(source_answer, opts)
        if mapped is None and ai_pick and not inline_text:
            mapped, why = ai_pick, "label"      # the model only gave a letter: that IS the source's letter
        if mapped is not None and ai_pick and mapped != ai_pick and inline_text:
            issues.append("source_answer_maps_to_different_option")   # the model's letter disagrees with the printed answer: the printed answer wins
        chosen = mapped
        match_status = "matched" if mapped else "not_matched"
    if key_letter is not None:
        if chosen is not None and chosen != key_letter:
            issues.append("source_answer_conflict_inline_vs_key")
        if chosen is None:
            source_answer, answer_source = key_letter, "source_key"
            mapped, _why = map_source_answer(key_letter, opts)
            chosen, match_status = mapped, ("matched" if mapped else "not_matched")
        elif answer_source == "source_inline":
            pass
    if chosen is None and answer_source == "none" and ai_pick:
        chosen, answer_source = ai_pick, "ai"
    if answer_source in ("source_inline", "source_key") and chosen is None:
        issues.append("source_answer_not_mapped_to_option")

    q["source_answer"] = source_answer if answer_source in ("source_inline", "source_key") else None
    q["source_answer_found"] = answer_source in ("source_inline", "source_key")
    q["answer_source"] = answer_source
    q["correct_option"] = chosen

    # independent check (free, deterministic). Verified only when it agrees; a disagreement is a MISMATCH, never silently resolved.
    method, conf, verified = "none", None, False
    det = verify_deterministic(q.get("question_text", ""), opts) if chosen else None
    if det is not None:
        if det["expected_option"] is None:
            issues.append("computed_value_matches_no_single_option" if not det["matching_options"] else "computed_value_matches_several_options")
        elif det["expected_option"] == chosen:
            method, conf, verified = det["method"], det["confidence"], True
        else:
            match_status = "mismatch"
            method, conf = det["method"], det["confidence"]
            issues.append(f"independent_check_says_{det['expected_option']}")
    elif chosen:
        issues.append("verification_not_possible")
    q["answer_match_status"] = match_status
    q["answer_verified"] = verified
    q["verification_method"] = method
    q["verification_confidence"] = conf
    q["verification_issues"] = issues
    return q


def merge_llm_solve(q: Dict[str, Any], chosen_by_model: Optional[str], confidence: Optional[float]) -> None:
    """Fold an independent model solve (the model did NOT see the proposed answer) into the record.

    Agreement with a SOURCE answer counts as verification (document + independent solve). Agreement with the model's own earlier
    answer does not: the same model agreeing with itself is not independent."""
    cur = q.get("correct_option")
    if chosen_by_model is None or cur is None:
        q.setdefault("verification_issues", []).append("independent_solve_inconclusive")
        return
    if chosen_by_model == cur:
        if q.get("source_answer_found") and q.get("answer_match_status") != "mismatch":
            q["answer_verified"] = True
            q["verification_method"] = "llm_independent_solve"
            q["verification_confidence"] = round(min(0.85, (confidence or 0.5)), 2)
        else:
            q.setdefault("verification_issues", []).append("only_the_ai_agrees_with_itself")
    else:
        q["answer_match_status"] = "mismatch"
        q["answer_verified"] = False
        q["verification_method"] = "llm_independent_solve"
        q["verification_confidence"] = round(min(0.85, (confidence or 0.5)), 2)
        q.setdefault("verification_issues", []).append(f"independent_solve_says_{chosen_by_model}")
