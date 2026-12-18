"""Difficulty 1-10 answer verification through the real C++ verifier, fed the way the generation engine now feeds it
(Bengali digits already converted by gemini_engine.localize). Skipped, never 'passed', when no C++ compiler exists.
The Rust engine and the Go merge of both verdicts are NOT exercised here (no Rust/Go toolchain in the author's environment):
run `cargo test` and `go test ./...` for those."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engines/python/gemini-engine/src"))
from gemini_engine.localize import localize  # noqa: E402
from gemini_engine.validation import validate_question  # noqa: E402

CPP = ROOT / "engines/cpp/answer-verification"


@pytest.fixture
def binary():
    cxx = shutil.which("g++") or shutil.which("c++") or shutil.which("clang++")
    if not cxx:
        pytest.skip("no C++ compiler")
    import tempfile
    out = Path(tempfile.mkdtemp()) / "verify"
    subprocess.run([cxx, "-std=c++17", "-O1", f"-I{CPP / 'include'}", str(CPP / "src/main.cpp"), "-o", str(out)], check=True)
    return out


def Q(text, opts, correct, check):
    return {"question_text": text, "options": dict(zip("ABCD", opts)), "correct_option": correct, "check": check}


def run(binary, raw, subject="গণিত"):
    q = localize(validate_question(raw), {"subject": subject}, {})
    params = {"contract": "answer-verify/1", "question_text": q["question_text"], "options": q["options"], "proposed_answer": q["correct_option"], "check": q["check"]}
    line = json.dumps({"protocol_version": "2", "request_id": "req-0000001", "task_id": "task-0000001", "operation": "answer.verify", "params": params})
    return json.loads(subprocess.run([str(binary)], input=line + "\n", capture_output=True, text=True).stdout.splitlines()[0])["data"]["verdict"]


V = lambda e: {"kind": "value", "expression": e}   # noqa: E731
E = lambda e: {"kind": "equation", "equation": e}  # noqa: E731

CORRECT = [
    (1, Q("৮ + ৭ = কত?", ["১৫", "১৬", "১৪", "১৩"], "A", V("৮+৭"))),
    (2, Q("১২ × ৭ = কত?", ["৭৪", "৮৪", "৯৪", "৮২"], "B", V("১২*৭"))),
    (3, Q("3/4 + 1/4 = কত?", ["1", "3/4", "1/2", "2"], "A", V("3/4+1/4"))),
    (4, Q("৫০০ টাকার ১৫% কত টাকা?", ["৭৫ টাকা", "৬৫ টাকা", "৮৫ টাকা", "৭০ টাকা"], "A", V("500*15/100"))),
    (5, Q("x + ৫ = ১২ হলে x এর মান কত?", ["x = ৭", "x = ৮", "x = ৬", "x = ৯"], "A", E("x+5=12"))),
    (6, Q("আয়তক্ষেত্রের দৈর্ঘ্য ১২ সেমি, প্রস্থ ৫ সেমি। কর্ণ কত?", ["১৩ সেমি", "১৪ সেমি", "১২ সেমি", "১৫ সেমি"], "A", V("sqrt(12^2+5^2)"))),
    (7, Q("২৫০০ টাকায় ৮% হারে ২ বছরের সরল সুদ কত?", ["৪০০ টাকা", "৩৫০ টাকা", "৪৫০ টাকা", "৩০০ টাকা"], "A", V("2500*8*2/100"))),
    (8, Q("2x^2 - 5x - 3 = 0 সমীকরণের ধনাত্মক মূল কত?", ["3", "1/3", "-1/3", "5"], "A", E("2x^2-5x-3=0"))),
    (8, Q("১,০০০ টাকার ১০% হারে ২ বছরের চক্রবৃদ্ধি মুনাফা কত?", ["২১০", "২০০", "২২০", "১,০০০"], "A", V("1000*(1.1^2-1)"))),
    (9, Q("(x+3)(x-2) = 0 হলে x এর ঋণাত্মক মান কত?", ["x = -3", "x = 4", "x = 3", "x = -2"], "A", E("(x+3)(x-2)=0"))),
    (9, Q("1/2 + 1/3 + 1/6 + 1/12 এর মান কত?", ["13/12", "1", "5/6", "7/6"], "A", V("1/2+1/3+1/6+1/12"))),
    (10, Q("sqrt(50) - sqrt(18) = কত?", ["2*sqrt(2)", "sqrt(2)", "4", "3*sqrt(2)"], "A", V("sqrt(50)-sqrt(18)"))),
    (10, Q("x^3 - 6x^2 + 11x - 6 = 0 সমীকরণের বৃহত্তম মূল কত?", ["3", "4", "5", "6"], "A", E("x^3-6*x^2+11*x-6=0"))),
]


@pytest.mark.parametrize("difficulty,raw", CORRECT)
def test_correct_answer_is_confirmed_at_every_difficulty(binary, difficulty, raw):
    assert run(binary, raw) == "confirmed"


@pytest.mark.parametrize("difficulty,raw", [(d, {**q, "correct_option": "B" if q["correct_option"] == "A" else "A"}) for d, q in CORRECT])
def test_wrong_answer_is_never_confirmed(binary, difficulty, raw):
    assert run(binary, raw) != "confirmed"


def test_two_options_that_both_satisfy_the_equation_are_not_confirmed(binary):
    ambiguous = Q("(x+3)(x-2) = 0 হলে x এর ঋণাত্মক মান কত?", ["x = -3", "x = 2", "x = 3", "x = -2"], "A", E("(x+3)(x-2)=0"))
    assert run(binary, ambiguous) == "contradicted"   # -3 and 2 are both roots: the engine must not guess which one is meant
