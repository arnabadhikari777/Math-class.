"""The HQM question contract: ONE strict validator and ONE normalizer for every provider.

``parse_model_text`` is the only way a provider's text becomes a question. Whatever the provider is, its answer is

  1. cleaned of provider noise that is not part of the answer (reasoning ``<think>`` blocks, a markdown fence, prose around a single
     JSON object);
  2. parsed as real JSON (invalid JSON is never repaired or guessed);
  3. normalised (the ``null`` placeholders that strict-schema providers must emit for optional fields are dropped);
  4. validated against the contract (exactly four different options A-D, exactly one proposed answer, no extra fields,
     size limits, no "all/none of the above").

Anything else raises ``ValueError``; the caller counts it as bad output and never saves it. Nothing provider-specific can pass
this module, so the frontend and the database only ever see one shape.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Dict, Optional

LETTERS = ("A", "B", "C", "D")

_BAD_OPTION = re.compile(r"^\s*(all of the above|none of the above|both [a-d] and [a-d]|a and b|b and c)\s*\.?\s*$", re.I)
_NORM = re.compile(r"[\W_]+", re.U)
_THINK = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.S | re.I)
_MAX_TEXT = 200_000


_MATH_KEEP = set("{}+-*/^=<>%\u221a\u2220\u00b0")


def _norm(s: str) -> str:
    """Comparison key for 'the same text': letters, digits, Bengali vowel signs (combining marks) and the characters that carry
    meaning in mathematics (+ - * / ^ = < > % sqrt angle degree and a decimal point between digits) are kept. Stripping those
    made -3 equal 3, 1/2 equal 12 and x^2-4 equal x^2+4, so valid hard questions were rejected as duplicates."""
    s = unicodedata.normalize("NFKC", s).lower()
    out = []
    for i, ch in enumerate(s):
        if ch.isalnum() or unicodedata.category(ch)[0] == "M" or ch in _MATH_KEEP:
            out.append(ch)
        elif ch == "." and 0 < i < len(s) - 1 and s[i - 1].isdigit() and s[i + 1].isdigit():
            out.append(ch)
    return "".join(out)


def validate_check(c: Any) -> Optional[dict]:
    if c is None:
        return None
    if not isinstance(c, dict):
        raise ValueError("check must be an object or null")
    kind = c.get("kind")
    if kind == "value":
        if set(c) != {"kind", "expression"} or not isinstance(c["expression"], str) or not (1 <= len(c["expression"]) <= 200):
            raise ValueError("invalid value check")
        return {"kind": "value", "expression": c["expression"].strip()}
    if kind == "equation":
        extra = set(c) - {"kind", "equation", "variable"}
        eq = c.get("equation")
        if extra or not isinstance(eq, str) or not (3 <= len(eq) <= 200) or eq.count("=") != 1:
            raise ValueError("invalid equation check")
        out = {"kind": "equation", "equation": eq.strip()}
        v = c.get("variable")
        if v is not None:
            if not (isinstance(v, str) and re.fullmatch(r"[a-z]", v)):
                raise ValueError("invalid variable")
            out["variable"] = v
        return out
    raise ValueError("unknown check kind")


def validate_question(obj: Any) -> Dict[str, Any]:
    """Strict check of the model's JSON. Raises ValueError with a short reason; returns the cleaned question."""
    if not isinstance(obj, dict):
        raise ValueError("not an object")
    need = {"question_text", "options", "correct_option"}
    if not need <= set(obj) or set(obj) - (need | {"check", "explanation"}):
        raise ValueError("wrong set of keys")
    text = obj["question_text"]
    if not isinstance(text, str) or not (8 <= len(text.strip()) <= 1500):
        raise ValueError("question_text has a bad length")
    opts = obj["options"]
    if not isinstance(opts, dict) or set(opts) != set(LETTERS):
        raise ValueError("options must be exactly A, B, C, D")
    clean = {}
    for k in LETTERS:
        v = opts[k]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = str(v)
        if not isinstance(v, str) or not (1 <= len(v.strip()) <= 400):
            raise ValueError(f"option {k} is empty or too long")
        if _BAD_OPTION.match(v):
            raise ValueError("'all/none of the above' options are not allowed")
        clean[k] = v.strip()
    keys = [_norm(v) or v for v in clean.values()]
    if len(set(keys)) != 4:
        raise ValueError("options must all be different")
    if not isinstance(obj["correct_option"], str) or obj["correct_option"] not in LETTERS:
        raise ValueError("correct_option must be A, B, C or D")
    expl = obj.get("explanation", "")
    if not isinstance(expl, str) or len(expl) > 2000:
        raise ValueError("explanation is invalid")
    return {"question_text": text.strip(), "options": clean, "correct_option": obj["correct_option"],
            "explanation": expl.strip(), "check": validate_check(obj.get("check"))}


# ----------------------------------------------------------------------------------------------------------- normalization

def _first_json_object(t: str) -> Optional[str]:
    """The first balanced top-level {...} in ``t`` (string- and escape-aware), or None. The result is still parsed strictly."""
    start = t.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, min(len(t), start + _MAX_TEXT)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return t[start:i + 1]
        start = t.find("{", start + 1)
    return None


def clean_text(text: str) -> str:
    t = _THINK.sub("", text[:_MAX_TEXT]).strip()
    if t.startswith("```"):  # tolerate a fenced answer even though JSON output is requested
        t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t).strip()
    return t


def normalize_question_object(obj: Any) -> Any:
    """Provider-format differences that carry no meaning: a strict JSON schema forces every optional field to be present as
    ``null`` (e.g. ``check.equation`` on a value check). Those nulls are removed; any real extra value is still rejected later."""
    if isinstance(obj, dict) and isinstance(obj.get("check"), dict):
        obj = {**obj, "check": {k: v for k, v in obj["check"].items() if v is not None}}
    return obj


# A model sometimes writes "\frac" with ONE backslash inside JSON. "\f", "\t", "\r", "\b" are valid JSON escapes, so the
# text would silently turn into control characters; double the backslash in front of known LaTeX commands.
_LATEX = re.compile(r"(?<!\\)((?:\\\\)*)\\(?=(?:frac|dfrac|sqrt|times|div|theta|tan|text|triangle|to|therefore|angle|alpha|approx|beta|because|"
                    r"bar|begin|binom|circ|cdot|cos|cot|cosec|cup|cap|right|rho|left|le|leq|ge|geq|neq|pi|pm|parallel|perp|phi|"
                    r"gamma|sin|sec|sum|int|lim|log|ln|infty|in|Delta|end|equiv|overline|vec|hat|mathrm|subset|notin)(?![a-z]))")


def parse_model_text(text: str) -> Dict[str, Any]:
    t = _LATEX.sub(r"\1\\\\", clean_text(text))
    try:
        obj = json.loads(t)
    except ValueError:
        sub = _first_json_object(t)
        if sub is None:
            raise
        obj = json.loads(sub)  # still strict: invalid JSON is never accepted
    return validate_question(normalize_question_object(obj))
