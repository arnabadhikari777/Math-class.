"""Rule-based MCQ extraction for text that already contains numbered questions with labelled options.

Used by the offline "local" provider as a free, deterministic fallback when every AI key is exhausted. It copies the
question and option text verbatim, never invents options or answers, and says it is rule based (low confidence, flag).

Contract (one MCQ contract for the whole project: see validation.MCQ_OPTION_COUNT):
  * a question owns ONLY the option lines that follow it and precede the next numbered question;
  * a numbered question WITHOUT options is never merged with the question after it: it is reported as "optionless";
  * Roman numerals ((i) (ii) (iii) ...) are statement numbers, never option labels (statement-type questions are normal in
    Bangladeshi papers: "(i) x>0 (ii) y>0 ... ক. i ও ii খ. ii ও iii");
  * labels A-D / a-d / ক খ গ ঘ are options; a fifth/sixth label (E, F, ঙ, চ) is kept as an EXTRA option so the validator
    can report it - it is never glued onto option D and never dropped silently.
"""
from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Tuple

PAGE_MARK = re.compile(r"^\s*\[\[PAGE\s+id=(\d+)\b[^\]]*\]\]\s*$")
ANY_MARK = re.compile(r"^\s*\[\[[A-Z-]+\b[^\]]*\]\]\s*$")
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_Q_START = re.compile(r"^\s*(?:(?:Q|Question|প্রশ্ন)\s*\.?\s*)?([0-9০-৯]{1,3})\s*[\.\)\-:।]\s*(\S.*)$", re.I)
_LABELS = "A-Fa-f"
_BN_LABELS = "কখগঘঙচ"
_OPT_LINE = re.compile(rf"^\s*[\(\[]?\s*([{_LABELS}]|[{_BN_LABELS}])\s*[\)\]\.:]\s*(\S.*)$")
_OPT_INLINE = re.compile(rf"[\(\[]\s*([{_LABELS}]|[{_BN_LABELS}])\s*[\)\]]\s*")
_ANS = re.compile(r"^\s*(?:Ans(?:wer)?|Correct(?: answer)?|উত্তর|সঠিক উত্তর)\s*[:\-–]\s*[\(\[]?\s*([A-Da-d]|[কখগঘ])\s*[\)\]]?(?![A-Za-z\u0980-\u09FF])", re.I)
_KEY = {"a": "A", "b": "B", "c": "C", "d": "D", "e": "E", "f": "F", "ক": "A", "খ": "B", "গ": "C", "ঘ": "D", "ঙ": "E", "চ": "F"}
_ORDER = "ABCDEF"
_FIG_WORDS = re.compile(r"(?i)\b(figure|fig\.|diagram|graph|chart|shown (?:above|below)|in the (?:figure|diagram|graph)|as shown|histogram|ogive)\b|চিত্র|লেখচিত্র|রেখাচিত্র")


def to_int(num: str) -> Optional[int]:
    try:
        return int(num.translate(_BN_DIGITS))
    except ValueError:
        return None


class ParseResult(NamedTuple):
    questions: List[Dict]      # complete MCQs (>= 2 options)
    optionless: List[Dict]     # numbered questions that have NO options (need an AI provider to become MCQs)


def _split_inline(line: str) -> Optional[List[Tuple[str, str]]]:
    """'(a) 1 (b) 2 (c) 3 (d) 4' -> [('A','1'),...] when at least two labels sit on one line."""
    marks = list(_OPT_INLINE.finditer(line))
    if len(marks) < 2:
        return None
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(line)
        text = line[m.end():end].strip()
        if text:
            out.append((_KEY[m.group(1).lower()], text))
    return out or None


def _ordered_options(opts: Dict[str, str]) -> List[str]:
    """Options in label order. Gaps up to the last present label stay as empty strings so a missing C is reported as
    missing (and D stays D) instead of D sliding into C's place."""
    if not opts:
        return []
    last = max(_ORDER.index(k) for k in opts)
    return [opts.get(k, "") for k in _ORDER[: last + 1]]


def parse_mcqs_ex(text: str) -> ParseResult:
    questions: List[Dict] = []
    optionless: List[Dict] = []
    cur: Optional[Dict] = None
    page_id: Optional[int] = None
    last_opt: Optional[str] = None
    prev_no: Optional[int] = None

    def flush():
        nonlocal cur
        if cur is None:
            return
        if len(cur["options"]) >= 2 and cur["question_text"].strip():
            cur["options"] = _ordered_options(cur["options"])
            questions.append(cur)
        elif not cur["options"] and cur["question_text"].strip():
            optionless.append({"source_number": cur["source_number"], "source_page_id": cur["source_page_id"], "question_text": cur["question_text"].strip()})
        cur = None

    for raw in (text or "").splitlines():
        pm = PAGE_MARK.match(raw)
        if pm:
            page_id = int(pm.group(1))
            continue
        if ANY_MARK.match(raw) or not raw.strip():
            continue
        if is_key_heading(raw):
            flush()                      # the answer-key section starts: nothing after it belongs to a question
            break
        if cur is not None and is_key_row(raw) and len(_KEY_ENTRY.findall(raw)) >= 3:
            continue
        am = _ANS.match(raw)
        if am and cur:
            cur["correct_option"] = _KEY[am.group(1).lower()]
            cur["answer_in_source"] = True
            continue
        inline = _split_inline(raw)
        if inline and cur:
            for k, t in inline:
                cur["options"][k] = t
                last_opt = k
            continue
        om = _OPT_LINE.match(raw)
        if om and cur:
            last_opt = _KEY[om.group(1).lower()]
            cur["options"][last_opt] = om.group(2).strip()
            continue
        qm = _Q_START.match(raw)
        if qm:
            no = to_int(qm.group(1))
            consecutive = prev_no is not None and no == prev_no + 1
            if cur is None or cur["options"] or consecutive:
                flush()
                cur = {"question_text": qm.group(2).strip(), "options": {}, "correct_option": None, "answer_in_source": False,
                       "source_page_id": page_id, "source_kind": "extracted", "source_number": no}
                prev_no = no
                last_opt = None
                continue
        if cur is not None:
            if cur["options"] and last_opt:
                cur["options"][last_opt] += " " + raw.strip()
            elif not cur["options"]:
                cur["question_text"] += "\n" + raw.strip()
    flush()
    for q in questions:
        q["requires_image"] = bool(_FIG_WORDS.search(q["question_text"]))
        q.update({"explanation": "", "subject": None, "topic": None, "difficulty": "unknown", "language": None,
                  "confidence": 0.5, "flags": ["rule_based_extraction"], "figure_ids": []})
        q["answer_source_text"] = None
    return ParseResult(questions, optionless)


def parse_mcqs(text: str) -> List[Dict]:
    return parse_mcqs_ex(text).questions


# ---- answer keys ---------------------------------------------------------------------------------------------------
# "1. b", "১-খ", "12) (c)", "3: D", "4 ঘ" ... one entry; several entries may share a line ("1-ক 2-খ 3-গ").
_ENTRY = r"[0-9০-৯]{1,3}\s*[\.\):\-–]?\s*[\(\[]?\s*(?:[A-Da-d]|[কখগঘ])\s*[\)\]]?"
_KEY_ENTRY = re.compile(r"([0-9০-৯]{1,3})\s*[\.\):\-–]?\s*[\(\[]?\s*([A-Da-d]|[কখগঘ])\s*[\)\]]?")
# a key row is NOTHING but entries (and an optional "Ans:" prefix): option lines like "(a) 5 (b) 6 (c) 7 (d) 8" can never match
_KEY_ROW = re.compile(rf"^\s*(?:(?:ans(?:wers?)?|উত্তর)\s*[:\-–]?\s*)?(?:{_ENTRY}\s*[,;|/]?\s*)+$", re.I)
_KEY_HEADING = re.compile(r"^\W*(?:answer\s*key|answer\s*sheet|answers?|ans|উত্তরমালা|উত্তর\s*পত্র|সঠিক\s*উত্তর(?:সমূহ)?|উত্তর)\W*$", re.I)


def is_key_heading(line: str) -> bool:
    return bool(_KEY_HEADING.match(line or ""))


def is_key_row(line: str) -> bool:
    return bool(_KEY_ROW.match(line or "")) and len(_KEY_ENTRY.findall(line)) >= 1


def parse_answer_key(text: str) -> Dict[str, object]:
    """Find an answer-key section in plain text.

    Returns {"answers": {number: 'A'..'D'}, "conflicts": [numbers that appear twice with different letters], "entries": n}.
    A row only counts when it sits under an answer-key heading OR holds at least three entries; the row must consist of
    entries only, so a lone "1. a" or an options line inside a question is never taken for an answer.
    """
    answers: Dict[int, str] = {}
    conflicts: set = set()
    entries = 0
    in_key = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or PAGE_MARK.match(line) or ANY_MARK.match(line):
            continue
        if is_key_heading(line):
            in_key = True
            continue
        if not is_key_row(line):
            if in_key and len(line) > 80:
                in_key = False        # long prose after the key: the key section is over
            continue
        found = _KEY_ENTRY.findall(line)
        if not (in_key or len(found) >= 3):
            continue
        for num, letter in found:
            n, k = to_int(num), _KEY[letter.lower()]
            if n is None:
                continue
            entries += 1
            if n in answers and answers[n] != k:
                conflicts.add(n)
            answers.setdefault(n, k)
    return {"answers": {n: k for n, k in answers.items() if n not in conflicts}, "conflicts": sorted(conflicts), "entries": entries}
