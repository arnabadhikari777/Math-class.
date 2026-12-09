"""Pure text/structure helpers. Nothing here changes the meaning of a question: it only trims, unifies Unicode
composition (NFC) and collapses whitespace. Mathematical symbols, Bengali and English text are left untouched."""
from __future__ import annotations

import hashlib
import re
import unicodedata

KEYS = ("A", "B", "C", "D")
# "(A) 12", "A) 12", "A. 12", "a: 12", "(ক) 12", "ক) 12" - a label the model copied from the source paper.
_LABEL = re.compile(r"^\s*[\(\[]?\s*([A-Da-d]|[কখগঘ]|[১২৩৪]|[1-4])\s*[\)\]\.:]\s+(?=\S)")
_BN_TO_KEY = {"ক": "A", "খ": "B", "গ": "C", "ঘ": "D", "১": "A", "২": "B", "৩": "C", "৪": "D", "1": "A", "2": "B", "3": "C", "4": "D"}
_ZW = re.compile("[\u200b\u2060\ufeff]")  # zero-width space / word joiner / BOM (ZWJ and ZWNJ are kept: Bengali needs them)


def clean(text) -> str:
    """NFC, no stray zero-width marks, single spaces inside a line, blank lines collapsed. Never touches symbols."""
    if text is None:
        return ""
    s = unicodedata.normalize("NFC", str(text))
    s = _ZW.sub("", s).replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(ln.split()) for ln in s.split("\n")]
    out, blank = [], False
    for ln in lines:
        if ln:
            out.append(ln)
            blank = False
        elif not blank and out:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def strip_option_label(text: str):
    """-> (text without a copied label, label found or None). Only strips when real text remains after the label."""
    m = _LABEL.match(text or "")
    if not m:
        return text, None
    rest = text[m.end():].strip()
    return (rest, m.group(1)) if rest else (text, None)


def answer_key(value):
    """'a', '(B)', 'ক', 'Option C', 2 ... -> 'A'..'D', or None when it cannot be mapped safely."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return KEYS[value] if 0 <= value < 4 else None
    s = clean(value)
    if not s:
        return None
    m = re.fullmatch(r"(?i)\s*(?:option|ans(?:wer)?|উত্তর)?\s*[:\-]?\s*[\(\[]?\s*([A-D]|[কখগঘ]|[১২৩৪]|[1-4])\s*[\)\]]?\s*\.?", s)
    if not m:
        return None
    tok = m.group(1)
    return tok.upper() if tok.upper() in KEYS else _BN_TO_KEY.get(tok)


def fold(text: str) -> str:
    """Comparison form for duplicate detection only (never stored as content)."""
    s = unicodedata.normalize("NFKC", clean(text)).casefold()
    return re.sub(r"[\s\.,;:!\?\"'`\u2018\u2019\u201c\u201d]+", " ", s).strip()


def content_key(question: str, options: list) -> str:
    parts = [fold(question)] + [fold(o) for o in options]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def text_key(question: str) -> str:
    """Hash of the question wording alone (options ignored): finds "same question, different options" across jobs and PDFs."""
    return hashlib.sha256(fold(question).encode("utf-8")).hexdigest()


def option_set_key(question: str, options: list) -> str:
    """Like content_key but independent of the ORDER of the options: the same question with shuffled options has the same key."""
    parts = [fold(question)] + sorted(fold(o) for o in options)
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
