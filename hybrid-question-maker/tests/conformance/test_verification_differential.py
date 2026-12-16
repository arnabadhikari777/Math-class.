"""Differential test: the Rust and the C++ answer-verification engines must agree on the SAME input.

They are independent implementations (f64 vs long double, chars vs bytes), so any disagreement in verdict, method or matching
options is a bug in one of them, and any reply that is not valid UTF-8 is a bug in the engine that wrote it (a Phase 2.1 audit found
exactly that in the C++ engine: a non-ASCII character in an option was cut after its first byte).

Seeds are fixed, so a failure is reproducible. For a much longer run:  HQM_FUZZ_CASES=20000 pytest tests/conformance/test_verification_differential.py
Both engines must be built first (deployment/build-engines.sh).
"""
import json
import os
import random
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CASES = int(os.environ.get("HQM_FUZZ_CASES", "700"))
SPECS = {"rust": (ROOT / "engines/rust/answer-verification", ["./target/release/hqm-answer-verification-rust"]),
         "cpp": (ROOT / "engines/cpp/answer-verification", ["./build/hqm_answer_verification_cpp"])}


class Engine:
    def __init__(self, name):
        cwd, cmd = SPECS[name]
        if not (cwd / cmd[0]).exists():
            pytest.skip(f"{name} engine is not built")
        self.p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        self.n = 0

    def verify(self, params):
        self.n += 1
        req = {"protocol_version": "2", "request_id": f"req-{self.n:07d}", "task_id": f"task-{self.n:07d}", "operation": "answer.verify", "params": params}
        self.p.stdin.write((json.dumps(req) + "\n").encode())
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        assert line, "the engine stopped answering"
        try:
            return json.loads(line.decode("utf-8"))
        except UnicodeDecodeError:
            pytest.fail(f"INVALID UTF-8 on the wire for {json.dumps(params, ensure_ascii=False)[:200]}: {line[:160]!r}")

    def close(self):
        self.p.kill()
        self.p.wait()


def num():
    k = rnd.random()
    if k < .45: return str(rnd.randint(0, 200))
    if k < .6: return str(rnd.randint(-50, 50))
    if k < .75: return f"{rnd.randint(0, 99)}.{rnd.randint(0, 99)}"
    if k < .82: return f"{rnd.randint(1, 9)},{rnd.randint(100, 999)}"
    if k < .88: return str(rnd.choice([0, 1, 10, 100, 1000000, 99999999999, 10**15, 10**19]))
    if k < .93: return rnd.choice(["0.1", "0.2", "0.3", ".5", "5.", "1e3", "-0", "007"])
    return rnd.choice(["१२", "٣", "２４", "½", "¾", "twelve", "∞", "NaN", ""])  # non-ASCII digits and words
OPS = ["+", "-", "*", "/", "x", "×", "÷", "plus", "minus", "times", "divided by", "^", "%"]
def text_q():
    a, b = num(), num(); op = rnd.choice(OPS)
    return rnd.choice([f"What is {a} {op} {b}?", f"Calculate {a} {op} {b}.", f"{a} {op} {b} = ?", f"Find the value of {a} {op} {b}", f"A box has {a} pens. {b} more are added. How many pens are there?", f"What is {a}% of {b}?", f"What is the square root of {a}?", f"Solve: {a} {op} {b} {rnd.choice(['+','-'])} {num()}"])
def expr():
    parts = [num().replace(",", "")]
    for _ in range(rnd.randint(0, 4)):
        parts += [rnd.choice(["+", "-", "*", "/", "^"]), rnd.choice([num().replace(",", ""), f"({num().replace(',', '')}+{num().replace(',', '')})", f"sqrt({rnd.randint(0,99)})", "pi", f"abs({rnd.randint(-9,9)})"])]
    return " ".join(parts)
def check():
    k = rnd.random()
    if k < .35: return None
    if k < .7: return {"kind": "value", "expression": expr()}
    v = rnd.choice(list("xyzn")); lhs = rnd.choice([f"{rnd.randint(1,9)}*{v}+{rnd.randint(0,20)}", f"{v}^2", f"{v}/{rnd.randint(1,9)}", f"{rnd.randint(1,5)}*({v}-{rnd.randint(0,5)})", f"{v}*{v}-{rnd.randint(0,30)}"])
    return {"kind": "equation", "equation": f"{lhs}={rnd.randint(-20, 100)}", "variable": v}
def opts(): return {k: rnd.choice([num(), num(), str(rnd.randint(0, 99))]) for k in "ABCD"}


from fractions import Fraction
def fmt_variants(v: Fraction):
    """The same value written the way real MCQs write it."""
    isint = v.denominator == 1
    out = []
    if isint:
        n = int(v); out += [str(n), f"{n:,}", f"₹{n}", f"{n} cm", f"{n} kg", f"{n}°", f"Rs. {n}", f"{n}.0", f"{n}.00", f" {n} ", f"{n} m²", f"{n}%"]
        if n < 0: out += [str(n).replace("-", "−"), f"({abs(n)})"]
    else:
        f = float(v); out += [f"{f:.2f}".rstrip("0"), f"{v.numerator}/{v.denominator}", f"{f:.3g}", f"{f:.6f}".rstrip("0")]
        if abs(v) < 1: out.append(f"{f:.3f}")
    return out
def valid_case():
    kind = rnd.random()
    a, b = rnd.randint(-30, 120), rnd.randint(1, 60)
    if kind < .55:
        op = rnd.choice(["+", "-", "*", "/"]); sym = {"*": rnd.choice(["x", "×", "*", "times", "multiplied by"]), "/": rnd.choice(["/", "÷", "divided by"]), "+": rnd.choice(["+", "plus"]), "-": rnd.choice(["-", "−", "minus"])}[op]
        true = {"+": Fraction(a + b), "-": Fraction(a - b), "*": Fraction(a * b), "/": Fraction(a, b)}[op]
        q = rnd.choice([f"What is {a} {sym} {b}?", f"Calculate {a} {sym} {b}", f"{a} {sym} {b} = ?", f"Find the value of {a} {sym} {b}."])
        check = {"kind": "value", "expression": f"({a})" + {"*": "*", "/": "/", "+": "+", "-": "-"}[op] + f"{b}"} if rnd.random() < .5 else None
    elif kind < .7:
        pct = rnd.choice([5, 10, 12, 15, 20, 25, 50, 75]); base = rnd.randint(1, 40) * 20
        true = Fraction(pct * base, 100); q = f"What is {pct}% of {base}?"; check = None
    elif kind < .85:
        x = rnd.randint(-12, 30); m = rnd.randint(1, 9); c0 = rnd.randint(-20, 40); true = Fraction(x)
        q = f"Solve for x: {m}x + {c0} = {m*x + c0}".replace("+ -", "- "); check = {"kind": "equation", "equation": f"{m}*x+({c0})={m*x+c0}", "variable": "x"}
    else:
        n = rnd.randint(2, 20); true = Fraction(n * n); q = f"What is the square of {n}?"; check = {"kind": "value", "expression": f"{n}^2"} if rnd.random() < .6 else None
    def txt(v): return str(int(v)) if v.denominator == 1 else f"{float(v):.6f}".rstrip("0").rstrip(".")
    STYLES = [txt, lambda v: f"{int(v):,}" if v.denominator == 1 else txt(v), lambda v: "₹" + txt(v), lambda v: txt(v) + " cm", lambda v: txt(v) + "°", lambda v: txt(v) + "%",
              lambda v: txt(v).replace("-", "−"), lambda v: (txt(v) + ".0") if v.denominator == 1 else txt(v), lambda v: f"{v.numerator}/{v.denominator}" if v.denominator != 1 else txt(v), lambda v: f" {txt(v)} "]
    mixed = rnd.random() < .15
    one = rnd.choice(STYLES); pick = (lambda v: rnd.choice(fmt_variants(v))) if mixed else one
    correct = pick(true)
    wrong = set()
    while len(wrong) < 3:
        w = true + Fraction(rnd.choice([-10, -2, -1, 1, 2, 10, 100])) * (1 if true.denominator == 1 else Fraction(1, 2))
        if w != true: wrong.add(pick(w))
    letters = list("ABCD"); rnd.shuffle(letters)
    opts = {letters[0]: correct, **{letters[i + 1]: w for i, w in enumerate(sorted(wrong))}}
    if rnd.random() < .12: opts[letters[1]] = pick(true)  # two options with the same value
    p = {"contract": "answer-verify/1", "question_text": q, "options": opts, "proposed_answer": rnd.choice(["ABCD"[rnd.randint(0,3)], letters[0], letters[0]])}
    if check: p["check"] = check
    return p



def core(x):
    if not x.get("ok"):
        return ("ERR", x["error"]["code"], None, ())
    d = x["data"]
    return (d["verdict"], d["method"], d.get("computed"), tuple(d["matching_options"]))


def same(x, y):
    if x == y:
        return True
    if x[0] == "ERR" or y[0] == "ERR" or x[:2] != y[:2] or x[3] != y[3]:
        return False
    try:  # f64 vs long double: the printed value may differ in its last digit for results beyond ~1e15 (verdicts use a 1e-13 relative tolerance)
        return abs(float(x[2]) - float(y[2])) <= 1e-9 + 1e-12 * abs(float(x[2]))
    except (TypeError, ValueError):
        return x[2] == y[2]


@pytest.fixture(scope="module")
def engines():
    r, c = Engine("rust"), Engine("cpp")
    yield r, c
    r.close()
    c.close()


@pytest.mark.parametrize("seed", [101, 202, 303])
def test_rust_and_cpp_agree_and_always_answer_in_valid_utf8(engines, seed):
    global rnd
    rust, cpp = engines
    rnd = random.Random(seed)
    seen, problems = {}, []
    for _ in range(CASES):
        if rnd.random() < .75:
            p = valid_case()
        else:
            p = {"contract": "answer-verify/1", "question_text": text_q(), "options": opts(), "proposed_answer": rnd.choice("ABCD")}
            c = check()
            if c is not None:
                p["check"] = c
        a, b = core(rust.verify(p)), core(cpp.verify(p))
        seen[a[0]] = seen.get(a[0], 0) + 1
        if not same(a, b):
            problems.append((p, a, b))
    assert not problems, f"{len(problems)} disagreement(s); first: {json.dumps(problems[0][0], ensure_ascii=False)[:300]} rust={problems[0][1]} cpp={problems[0][2]}"
    assert seen.get("confirmed", 0) > CASES * 0.15 and seen.get("contradicted", 0) > CASES * 0.15, f"the generator must really exercise the verifier: {seen}"


def test_a_non_ascii_character_in_an_option_is_reported_whole_by_both_engines(engines):
    for ch in ["\u0967", "\u00be", "\uff12", "\U0001F600", "\u00b0", "\u03c0", "\u221a"]:
        p = {"contract": "answer-verify/1", "question_text": "What is 6 x 9?", "options": {"A": "45", "B": "54", "C": ch + "50", "D": "64"}, "proposed_answer": "B"}
        for eng in engines:
            r = eng.verify(p)["data"]
            assert r["verdict"] == "not_checkable" and f"unsupported character '{ch}'" in r["evidence"][0], (ch, r)
