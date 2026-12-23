"""Bengali output rules, applied to every provider's answer AFTER the strict JSON validator.

* Bengali digits are converted to 0-9: the Rust and C++ verifiers read only ASCII digits, so ``১২`` would make a
  calculation uncheckable.
* Answers that are not written in Bengali are rejected (the manager counts them as bad output and asks again).
* No explanation is kept.
* A few purely cosmetic number spellings that the verifiers cannot read ("1,000", "x = 5") are normalised.

``AI_OUTPUT_LANGUAGE=any`` switches the language rule off (digits are still normalised). Default: ``bn``.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Mapping

_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_BENGALI = re.compile(r"[\u0980-\u09FF]")
_ENGLISH_WORD = re.compile(r"[A-Za-z]*[a-z]{4,}[A-Za-z]*")
_MATH_WORDS = {"sqrt", "asin", "acos", "atan", "sinh", "cosh", "tanh", "cosec", "coth", "sech"}
_GROUPED = re.compile(r"^-?\d{1,3}(,\d{2,3})*,\d{3}(\.\d+)?(\s+[^\d\s,()]+)?$")
_ASSIGNED = re.compile(r"^[a-z]\s*=\s*(-?[\d./]+)$")


def ascii_digits(s: str) -> str:
    return unicodedata.normalize("NFC", s).translate(_DIGITS)


_MATH = re.compile(r"\$[^$]*\$")


def _english_words(s: str) -> list:
    return [w for w in _ENGLISH_WORD.findall(_MATH.sub(" ", s)) if w.lower() not in _MATH_WORDS]


_IMPLICIT = (
    (re.compile(r"(\d)\s*(?=[A-Za-z(])"), r"\1*"),                       # 2x, 3(x+1), 2sqrt(3)
    (re.compile(r"\)\s*(?=[\dA-Za-z(])"), r")*"),                       # (x+1)(x-2), (x+1)x
    (re.compile(r"(?<![A-Za-z])([a-z])\s*(?=\()"), r"\1*"),             # x(x+1)  (not sqrt( or abs( )
)


def implicit_multiplication(expr: str) -> str:
    """The verifiers want 2*x, not 2x (they say "implicit multiplication is not supported" and the question became uncheckable)."""
    for rx, rep in _IMPLICIT:
        expr = rx.sub(rep, expr)
    return expr


def _clean_option(s: str) -> str:
    s = ascii_digits(s)
    if _GROUPED.match(s):
        s = s.replace(",", "")
    return s


def localize(question: Dict[str, Any], context: Mapping[str, Any], env: Mapping[str, str]) -> Dict[str, Any]:
    """Returns the normalised question, or raises ValueError when it is not acceptable Bengali output."""
    out = dict(question)
    out["question_text"] = ascii_digits(question["question_text"])
    out["options"] = {k: _clean_option(v) for k, v in question["options"].items()}
    check = question.get("check")
    if check:
        check = {k: (implicit_multiplication(ascii_digits(v)) if k in ("expression", "equation") else ascii_digits(v)) for k, v in check.items()}
        if check.get("kind") == "equation":
            opts = {k: _ASSIGNED.sub(r"\1", v) for k, v in out["options"].items()}
            if len(set(opts.values())) == 4:
                out["options"] = opts
        out["check"] = check
    if len(set(out["options"].values())) != 4:
        raise ValueError("options must all be different")
    if (env.get("AI_OUTPUT_LANGUAGE") or "bn").strip().lower() == "any":
        return out
    out["explanation"] = ""
    text = out["question_text"]
    if not _BENGALI.search(text):
        raise ValueError("question is not written in Bengali")
    subject = str(context.get("subject") or "").lower()
    if "english" in subject or "ইংরেজি" in subject:   # the English material under test must stay English
        return out
    if len(_english_words(text)) > len([w for w in text.split() if _BENGALI.search(w)]):
        raise ValueError("question is mostly English")
    for letter, value in out["options"].items():
        if not _BENGALI.search(value) and _english_words(value):
            raise ValueError(f"option {letter} is not written in Bengali")
    return out
