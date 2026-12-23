from gemini_engine import generate as gen
from gemini_engine.localize import localize
from gemini_engine.validation import parse_model_text

RAW = r'{"question_text":"$\frac{1}{2} \times \theta$ এর মান কত?","options":{"A":"$\frac{1}{2}$","B":"$\sqrt{2}$","C":"3","D":"4"},"correct_option":"A","check":null}'


def test_single_backslash_latex_survives_and_is_bengali():
    q = localize(parse_model_text(RAW), {}, {})
    assert q["options"]["A"] == r"$\frac{1}{2}$" and r"\times \theta" in q["question_text"]


def test_review_replaces_draft_and_keeps_it_when_review_fails(monkeypatch):
    calls = []

    def fake(params, deadline_ms=None, env=None, sleep=None, post=None):
        calls.append(params["instruction"]["user"])
        if len(calls) == 2:
            return {"question": "reviewed"}
        if len(calls) == 4:
            raise gen.GenError("quota_exhausted", "x")
        return {"question": {"question_text": "q", "options": {}}}

    monkeypatch.setattr(gen, "generate", fake)
    p = {"instruction": {"system": "s", "user": "u"}}
    assert gen.generate_reviewed(p, None, {})["question"] == "reviewed" and "DRAFT" in calls[1]
    assert gen.generate_reviewed(p, None, {})["question"]["question_text"] == "q"
