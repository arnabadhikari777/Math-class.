"""Safe symbolic checking with sympy. Untrusted text (OCR / PDF) is NEVER passed to eval-style parsing unfiltered."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import List, Optional

import sympy as sp
from sympy.parsing.sympy_parser import convert_xor, implicit_multiplication_application, parse_expr, standard_transformations

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_NORMALISE = {"×": "*", "÷": "/", "−": "-", "–": "-", "—": "-", "²": "^2", "³": "^3", "√": "sqrt", "π": "pi", "·": "*", "＝": "=", "।": "."}
_ALLOWED_NAMES = {"sqrt", "sin", "cos", "tan", "log", "ln", "pi", "exp", "abs"}
_SAFE_CHARS = re.compile(r"^[A-Za-z0-9+\-*/^().,= ]+$")
_TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor)
MAX_LEN = 200


def normalise(text: str) -> str:
    t = (text or "").translate(_BN_DIGITS)
    for a, b in _NORMALISE.items():
        t = t.replace(a, b)
    return t


def _check_names(expr: str) -> None:
    for name in re.findall(r"[A-Za-z_]+", expr):
        if name not in _ALLOWED_NAMES and len(name) != 1:
            raise ValueError("unsupported identifier")


def safe_parse(expr: str):
    expr = expr.strip()
    if not expr or len(expr) > MAX_LEN or not _SAFE_CHARS.match(expr):
        raise ValueError("expression not accepted")
    _check_names(expr)
    expr = expr.replace("ln(", "log(")
    local = {"sqrt": sp.sqrt, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "log": sp.log, "pi": sp.pi, "exp": sp.exp, "abs": sp.Abs,
             **{c: sp.Symbol(c) for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in ("E", "I", "N", "O", "S", "Q")}}
    # global_dict holds only the constructors the transformations emit; no builtins, no sympy star-import
    allowed = {n: getattr(sp, n) for n in ("Integer", "Float", "Rational", "Symbol", "Mul", "Pow", "Add", "Function", "Eq")}
    allowed["__builtins__"] = {}
    return parse_expr(expr, local_dict=local, global_dict=allowed, transformations=_TRANSFORMS, evaluate=True)


_EQ = re.compile(r"([A-Za-z0-9+\-*/^(). ]{1,80}=[A-Za-z0-9+\-*/^(). ]{1,80})")


def find_equations(text: str) -> List[str]:
    t = normalise(text)
    found = []
    for m in _EQ.finditer(t):
        eq = m.group(1).strip()
        if eq.count("=") == 1 and re.search(r"[A-Za-z]", eq.split("=")[0] + eq.split("=")[1]) and any(c.isdigit() for c in eq):
            # drop leading words such as "Solve" that precede the real equation
            eq = re.sub(r"^(?:[A-Za-z]{2,}\s+)+", "", eq)
            found.append(eq)
    return found


def solve_equation(eq: str) -> Optional[dict]:
    left, right = eq.split("=")
    lhs, rhs = safe_parse(left), safe_parse(right)
    symbols = sorted((lhs - rhs).free_symbols, key=lambda s: s.name)
    if len(symbols) != 1:
        return None
    sym = symbols[0]
    sols = sp.solve(sp.Eq(lhs, rhs), sym)
    return {"symbol": sym.name, "solutions": [str(sp.nsimplify(s)) for s in sols], "latex_free_steps": [f"{sp.simplify(lhs - rhs)} = 0"]}


def evaluate_arithmetic(text: str) -> Optional[str]:
    t = normalise(text)
    m = re.search(r"((?:[0-9.]+|\([0-9+\-*/^(). ]+\))(?:\s*[+\-*/^]\s*(?:[0-9.]+|\([0-9+\-*/^(). ]+\)))+)", t)
    if not m:
        return None
    val = safe_parse(m.group(1))
    if val.free_symbols:
        return None
    return str(sp.nsimplify(val))


def parse_number(text: str) -> Optional[Fraction]:
    t = normalise(str(text)).strip().replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?(?:\s*/\s*\d+)?", t)
    if not m:
        return None
    try:
        return Fraction(m.group(0).replace(" ", ""))
    except (ValueError, ZeroDivisionError):
        return None


def same_value(a: str, b: str, tol: float = 1e-9) -> Optional[bool]:
    x, y = parse_number(a), parse_number(b)
    if x is None or y is None:
        return None
    return abs(float(x) - float(y)) <= tol * max(1.0, abs(float(y)))
