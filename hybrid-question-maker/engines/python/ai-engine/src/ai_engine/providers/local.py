"""Offline rule-based provider ("local"): needs no key, no network, no model download.

It is deliberately limited and says so in every result (`capability: limited`). It handles simple linear/polynomial
equations and arithmetic with sympy and uses heuristics for question understanding. Real LLM providers handle the rest.
"""
from __future__ import annotations

import random
import re
from typing import Any, Dict

from .. import mathcheck
from ..mcqparse import parse_mcqs
from .base import Provider

_BN_RANGE = re.compile(r"[\u0980-\u09FF]")
_LATIN = re.compile(r"[A-Za-z]")
_OPT = re.compile(r"(?:^|\n)\s*\(?([A-Da-d]|[১-৪]|[কখগঘ])[\).]\s*(.+)")
TOPICS = [("geometry", r"triangle|circle|angle|area|perimeter|radius|ত্রিভুজ|বৃত্ত|কোণ|ক্ষেত্রফল|পরিসীমা|ব্যাসার্ধ"),
          ("algebra", r"equation|solve|polynomial|factor|সমীকরণ|সমাধান|উৎপাদক|বীজগণিত"),
          ("arithmetic", r"\bsum\b|\badd\b|\bproduct\b|যোগ|বিয়োগ|গুণ|ভাগ|যোগফল"),
          ("statistics", r"mean|median|mode|probability|গড়|মধ্যক|সম্ভাবনা"),
          ("trigonometry", r"\bsin\b|\bcos\b|\btan\b|সাইন|কোসাইন")]


def detect_language(text: str) -> str:
    bn, en = len(_BN_RANGE.findall(text)), len(_LATIN.findall(text))
    if bn + en < 3:
        return "unknown"
    share = bn / (bn + en)
    return "bn" if share > 0.85 else ("en" if share < 0.15 else "mixed")


class LocalProvider(Provider):
    name = "local"
    kind = "native"

    def is_configured(self) -> bool:
        return True

    # -------- tasks (same JSON shapes as the LLM tasks, validated by the same schemas) --------
    def run(self, op: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return getattr(self, "_" + op)(payload)

    def _understand(self, p):
        text = p.get("text", "")
        opts = [m.group(2).strip() for m in _OPT.finditer(text)]
        topic = next((name for name, rx in TOPICS if re.search(rx, text, re.I)), "unknown")
        has_math = bool(re.search(r"\d", mathcheck.normalise(text))) and bool(re.search(r"[+\-*/=^]", mathcheck.normalise(text)))
        qtype = "mcq" if len(opts) >= 2 else ("true_false" if re.search(r"true or false|সত্য.*মিথ্যা", text, re.I) else ("numerical" if has_math else "short_answer"))
        flags = ["local_heuristics_only"]
        if re.search(r"figure|diagram|চিত্র|ছবি", text, re.I):
            flags.append("mentions_figure")
        return {"question_type": qtype, "language": detect_language(text), "topic": topic, "subtopic": None, "difficulty": "unknown",
                "has_math": has_math, "has_diagram": "mentions_figure" in flags, "options": opts, "given": [], "asked": None,
                "normalized_text": " ".join(text.split()), "confidence": 0.4, "flags": flags}

    def _solve(self, text: str):
        for eq in mathcheck.find_equations(text):
            try:
                r = mathcheck.solve_equation(eq)
            except Exception:
                r = None
            if r and r["solutions"]:
                return eq, r
        return None, None

    def _reason(self, p):
        text = p.get("text", "")
        eq, r = self._solve(text)
        if r:
            sols = ", ".join(f"{r['symbol']} = {s}" for s in r["solutions"])
            return {"steps": [f"Equation found: {eq}", f"Rearranged: {r['latex_free_steps'][0]}", f"Solution: {sols}"], "final_answer": ", ".join(r["solutions"]),
                    "answer_format": "value", "method": "sympy.solve", "confidence": 0.9, "assumptions": ["single variable equation read from the text"]}
        val = mathcheck.evaluate_arithmetic(text)
        if val is not None:
            return {"steps": [f"Evaluated the arithmetic expression exactly: {val}"], "final_answer": val, "answer_format": "value", "method": "sympy.evaluate", "confidence": 0.85, "assumptions": []}
        return {"steps": ["The local provider could not find a solvable equation or arithmetic expression."], "final_answer": None, "answer_format": None,
                "method": "none", "confidence": 0.0, "assumptions": []}

    def _verify(self, p):
        text, proposed = p.get("text", ""), str(p.get("answer", ""))
        r = self._reason({"text": text})
        if r["final_answer"] is None:
            return {"verdict": "uncertain", "expected_answer": None, "explanation": "The local provider could not independently solve this question.", "confidence": 0.0, "issues": []}
        sols = [s for s in r["final_answer"].split(", ")]
        agrees = any(mathcheck.same_value(proposed, s) for s in sols)
        return {"verdict": "correct" if agrees else "incorrect", "expected_answer": r["final_answer"], "confidence": 0.9, "issues": [] if agrees else ["proposed answer differs from the symbolic solution"],
                "explanation": f"Symbolic solution: {r['final_answer']}; proposed answer: {proposed}."}

    def _extract_mcqs(self, p):
        """Verbatim extraction of questions that already have labelled options. Invents nothing: no answers, no options."""
        return {"questions": parse_mcqs(p.get("text", "")), "notes": ["rule-based extraction: only questions that already have labelled options are found"]}

    def _generate(self, p):
        rng = random.Random(p.get("seed", 0))
        lang = p.get("language", "en")
        out = []
        for i in range(int(p.get("count", 5))):
            kind = i % 3
            if kind == 0:
                a, x, b = rng.randint(2, 9), rng.randint(1, 15), rng.randint(1, 20)
                c = a * x + b
                text = f"Solve the equation {a}x + {b} = {c}." if lang == "en" else f"সমীকরণটি সমাধান করো: {a}x + {b} = {c}।"
                out.append({"text": text, "type": "numerical", "answer": str(x), "solution_steps": [f"{a}x = {c} - {b} = {c - b}", f"x = {c - b} / {a} = {x}"], "difficulty": "easy", "topic": "algebra", "language": lang})
            elif kind == 1:
                m, n = rng.randint(11, 99), rng.randint(11, 99)
                text = f"What is {m} + {n}?" if lang == "en" else f"{m} + {n} এর মান কত?"
                out.append({"text": text, "type": "numerical", "answer": str(m + n), "solution_steps": [f"{m} + {n} = {m + n}"], "difficulty": "easy", "topic": "arithmetic", "language": lang})
            else:
                w, h = rng.randint(3, 20), rng.randint(3, 20)
                text = f"Find the area of a rectangle with length {w} cm and width {h} cm." if lang == "en" else f"দৈর্ঘ্য {w} সেমি এবং প্রস্থ {h} সেমি হলে আয়তক্ষেত্রের ক্ষেত্রফল কত?"
                out.append({"text": text, "type": "numerical", "answer": str(w * h), "solution_steps": [f"{w} x {h} = {w * h}"], "difficulty": "easy", "topic": "geometry", "language": lang})
        return {"questions": out}
