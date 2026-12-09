"""Extract JSON from model text and validate it against a small JSON-Schema subset (no extra dependency)."""
from __future__ import annotations

import json
import re
from typing import Any, List, Optional

_FENCE = re.compile(r"^```[a-zA-Z0-9]*\s*|\s*```$")


def extract_json(text: str) -> Any:
    """Parse the first JSON object/array in a model answer (tolerates code fences and chatter around it)."""
    t = _FENCE.sub("", (text or "").strip()).strip()
    try:
        return json.loads(t)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for m in re.finditer(r"[\{\[]", t):
        try:
            obj, _ = decoder.raw_decode(t[m.start():])
            return obj
        except ValueError:
            continue
    raise ValueError("no JSON value found in the answer")


_TYPES = {"string": str, "boolean": bool, "object": dict, "array": list}


def validate(value: Any, schema: dict, path: str = "$") -> List[str]:
    """Return a list of human-readable problems (empty list = valid)."""
    problems: List[str] = []
    t = schema.get("type")
    types = t if isinstance(t, list) else ([t] if t else [])
    if types:
        ok = False
        for ty in types:
            if ty == "null" and value is None:
                ok = True
            elif ty == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
                ok = True
            elif ty == "integer" and isinstance(value, int) and not isinstance(value, bool):
                ok = True
            elif ty in _TYPES and isinstance(value, _TYPES[ty]) and not (ty != "boolean" and isinstance(value, bool)):
                ok = True
        if not ok:
            return [f"{path}: expected {'/'.join(types)}"]
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path}: must be one of {schema['enum']}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            problems.append(f"{path}: too short")
        if len(value) > schema.get("maxLength", 1_000_000):
            problems.append(f"{path}: too long")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            problems.append(f"{path}: below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            problems.append(f"{path}: above maximum")
    if isinstance(value, dict):
        for req in schema.get("required", []):
            if req not in value:
                problems.append(f"{path}.{req}: missing")
        for k, sub in schema.get("properties", {}).items():
            if k in value:
                problems += validate(value[k], sub, f"{path}.{k}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            problems.append(f"{path}: too few items")
        if len(value) > schema.get("maxItems", 10_000):
            problems.append(f"{path}: too many items")
        item = schema.get("items")
        if item:
            for i, v in enumerate(value[:200]):
                problems += validate(v, item, f"{path}[{i}]")
    return problems


# THE MCQ contract (one definition; mcq-engine's KEYS, the Go validator and the frontend are checked against it by
# shared/conformance/test_mcq_contract.py): exactly four primary options A-D, exactly one correct option when an answer is known.
MCQ_OPTION_COUNT = 4
MCQ_OPTION_KEYS = ("A", "B", "C", "D")

S = {"type": "string"}
NS = {"type": ["string", "null"]}
CONF = {"type": "number", "minimum": 0, "maximum": 1}
DIFF = {"enum": ["easy", "medium", "hard", "unknown"]}
QTYPE = {"enum": ["mcq", "short_answer", "numerical", "true_false", "proof", "unknown"]}

UNDERSTAND_SCHEMA = {"type": "object", "required": ["question_type", "language", "topic", "has_math", "has_diagram", "confidence"],
                     "properties": {"question_type": QTYPE, "language": {"enum": ["bn", "en", "mixed", "unknown"]}, "topic": S, "subtopic": NS,
                                    "difficulty": DIFF, "has_math": {"type": "boolean"}, "has_diagram": {"type": "boolean"},
                                    "options": {"type": "array", "items": S, "maxItems": MCQ_OPTION_COUNT}, "extra_options": {"type": "array", "items": S, "maxItems": 6}, "given": {"type": "array", "items": S, "maxItems": 30},
                                    "asked": NS, "normalized_text": NS, "confidence": CONF, "flags": {"type": "array", "items": S, "maxItems": 20}}}
QUESTION_ITEM = {"type": "object", "required": ["text", "type", "answer"],
                 "properties": {"text": {"type": "string", "minLength": 5, "maxLength": 4000}, "type": QTYPE, "options": {"type": "array", "items": S, "maxItems": 10},
                                "answer": S, "solution_steps": {"type": "array", "items": S, "maxItems": 30}, "difficulty": DIFF, "topic": S, "language": {"enum": ["bn", "en"]}}}
GENERATE_SCHEMA = {"type": "object", "required": ["questions"], "properties": {"questions": {"type": "array", "minItems": 1, "maxItems": 20, "items": QUESTION_ITEM}}}
REASON_SCHEMA = {"type": "object", "required": ["steps", "final_answer", "confidence"],
                 "properties": {"steps": {"type": "array", "minItems": 1, "maxItems": 40, "items": S}, "final_answer": {"type": ["string", "null"]}, "answer_format": NS,
                                "method": NS, "confidence": CONF, "assumptions": {"type": "array", "items": S, "maxItems": 10}}}
VERIFY_SCHEMA = {"type": "object", "required": ["verdict", "explanation", "confidence"],
                 "properties": {"verdict": {"enum": ["correct", "incorrect", "uncertain"]}, "expected_answer": {"type": ["string", "null"]}, "explanation": S, "confidence": CONF,
                                "issues": {"type": "array", "items": S, "maxItems": 20}}}

ANSWER_KEY = {"type": ["string", "null"], "enum": ["A", "B", "C", "D", None]}
_MCQ_COMMON = {
    "question_text": {"type": "string", "minLength": 1, "maxLength": 4000},
    "correct_option": {"type": ["string", "null"]}, "explanation": {"type": ["string", "null"], "maxLength": 4000},
    "subject": NS, "topic": NS, "difficulty": {"type": ["string", "null"]}, "language": {"type": ["string", "null"]},
    "requires_image": {"type": "boolean"}, "source_page_id": {"type": ["integer", "null"]}, "source_number": {"type": ["integer", "null"]},
    "source_kind": {"enum": ["extracted", "converted", "generated"]}, "answer_in_source": {"type": "boolean"},
    "source_answer": NS, "source_solution": {"type": ["string", "null"], "maxLength": 4000},
    "confidence": {"type": ["number", "null"], "minimum": 0, "maximum": 1}, "flags": {"type": "array", "items": S, "maxItems": 20},
    "figure_ids": {"type": "array", "items": S, "maxItems": 10},
}
# What the ANSWER must satisfy when it comes back (tolerant on the option count on purpose: a question with 3 or 5 options is KEPT and
# reported by the MCQ validator, it must not make the whole chunk fail and trigger a paid repair call).
MCQ_ITEM = {"type": "object", "required": ["question_text", "options"],
            "properties": {**_MCQ_COMMON, "options": {"type": "array", "items": {"type": "string", "maxLength": 1000}, "minItems": 2, "maxItems": 8}}}
EXTRACT_SCHEMA = {"type": "object", "required": ["questions"],
                  "properties": {"questions": {"type": "array", "maxItems": 40, "items": MCQ_ITEM}, "notes": {"type": "array", "items": S, "maxItems": 20},
                                 "capability_limits": {"type": "array", "items": {"type": "object"}, "maxItems": 10}}}
# What the PROVIDER is asked to produce (structured output): the strict contract, exactly four options.
MCQ_WIRE_ITEM = {"type": "object",
                 "required": ["question_text", "options", "correct_option", "subject", "topic", "difficulty", "requires_image", "source_kind", "answer_in_source"],
                 "properties": {**_MCQ_COMMON, "options": {"type": "array", "items": {"type": "string"}, "minItems": MCQ_OPTION_COUNT, "maxItems": MCQ_OPTION_COUNT},
                                "difficulty": {"enum": ["easy", "medium", "hard", "unknown"]}, "correct_option": ANSWER_KEY}}
EXTRACT_WIRE_SCHEMA = {"type": "object", "required": ["questions"],
                       "properties": {"questions": {"type": "array", "items": MCQ_WIRE_ITEM}, "notes": {"type": "array", "items": S}}}


def item_contract_problems(q: dict) -> List[str]:
    """Machine codes for what is wrong with ONE extracted question against the MCQ contract (empty = fine)."""
    out: List[str] = []
    opts = q.get("options")
    if not isinstance(opts, list):
        return ["options_missing"]
    n = len(opts)
    if n != MCQ_OPTION_COUNT:
        out.append(f"options_count:{n}")
    filled = [str(o).strip() for o in opts if str(o).strip()]
    if len(filled) < min(n, MCQ_OPTION_COUNT):
        out.append("options_empty")
    folded = [" ".join(o.split()).casefold() for o in filled]
    if len(set(folded)) != len(folded):
        out.append("options_duplicate")
    return out


SOLVE_SCHEMA = {"type": "object", "required": ["chosen_option", "confidence"],
                "properties": {"chosen_option": {"type": ["string", "null"], "enum": ["A", "B", "C", "D", None]}, "confidence": CONF}}
