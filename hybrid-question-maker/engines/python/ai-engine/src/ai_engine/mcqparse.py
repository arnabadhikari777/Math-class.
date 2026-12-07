"""Rule-based MCQ extraction for text that already contains numbered questions with labelled options.

Used by the offline "local" provider as a free, deterministic fallback when every AI key is exhausted. It copies the
question and option text verbatim, never invents options or answers, and says it is rule based (low confidence, flag).
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

PAGE_MARK = re.compile(r"^\s*\[\[PAGE\s+id=(\d+)\b[^\]]*\]\]\s*$")
ANY_MARK = re.compile(r"^\s*\[\[[A-Z-]+\b[^\]]*\]\]\s*$")
_Q_START = re.compile(r"^\s*(?:(?:Q|Question|প্রশ্ন)\s*\.?\s*)?([0-9১-৯][0-9০-৯]{0,2})\s*[\.\)\-:।]\s*(\S.*)$", re.I)
_OPT_LINE = re.compile(r"^\s*[\(\[]?\s*([A-Da-d]|[কখগঘ])\s*[\)\]\.:]\s*(\S.*)$")
_OPT_INLINE = re.compile(r"[\(\[]\s*([A-Da-d]|[কখগঘ])\s*[\)\]]\s*")
_ANS = re.compile(r"^\s*(?:Ans(?:wer)?|Correct(?: answer)?|উত্তর|সঠিক উত্তর)\s*[:\-–]\s*[\(\[]?\s*([A-Da-d]|[কখগঘ])\s*[\)\]]?\b", re.I)
_KEY = {"a": "A", "b": "B", "c": "C", "d": "D", "ক": "A", "খ": "B", "গ": "C", "ঘ": "D"}
_FIG_WORDS = re.compile(r"(?i)\b(figure|fig\.|diagram|graph|chart|shown (?:above|below)|in the (?:figure|diagram|graph)|as shown|histogram|ogive)\b|চিত্র|লেখচিত্র|রেখাচিত্র")


def _split_inline(line: str) -> Optional[List[tuple]]:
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


def parse_mcqs(text: str) -> List[Dict]:
    questions: List[Dict] = []
    cur: Optional[Dict] = None
    page_id: Optional[int] = None
    last_opt: Optional[str] = None

    def flush():
        nonlocal cur
        if cur and len(cur["options"]) >= 2 and cur["question_text"].strip():
            cur["options"] = [cur["options"].get(k, "") for k in "ABCD"] if all(k in "ABCD" for k in cur["options"]) else list(cur["options"].values())
            questions.append(cur)
        cur = None

    for raw in (text or "").splitlines():
        pm = PAGE_MARK.match(raw)
        if pm:
            page_id = int(pm.group(1))
            continue
        if ANY_MARK.match(raw) or not raw.strip():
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
        if qm and (cur is None or cur["options"]):
            flush()
            cur = {"question_text": qm.group(2).strip(), "options": {}, "correct_option": None, "answer_in_source": False,
                   "source_page_id": page_id, "source_kind": "extracted"}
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
    return questions
