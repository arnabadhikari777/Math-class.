import pytest

from gemini_engine import usage
from gemini_engine.localize import localize
from gemini_engine.validation import validate_question


def q(text, opts, check=None):
    return validate_question({"question_text": text, "options": dict(zip("ABCD", opts)), "correct_option": "A", "check": check})


def test_bengali_digits_become_ascii_everywhere():
    out = localize(q("১২ এবং ৭ এর গুণফল কত?", ["৮৪", "৭৪", "৯৪", "৮২"], {"kind": "value", "expression": "১২*৭"}), {"subject": "গণিত"}, {})
    assert out["question_text"] == "12 এবং 7 এর গুণফল কত?"
    assert out["options"]["A"] == "84"
    assert out["check"]["expression"] == "12*7"
    assert out["explanation"] == ""


def test_english_question_is_rejected():
    with pytest.raises(ValueError):
        localize(q("What is the product of 12 and 7?", ["84", "74", "94", "82"]), {"subject": "Math"}, {})


def test_english_options_are_rejected():
    with pytest.raises(ValueError):
        localize(q("ফ্রান্সের রাজধানী কোনটি?", ["Paris", "Rome", "Berlin", "Madrid"]), {"subject": "Geography"}, {})


def test_formulas_and_units_are_allowed():
    localize(q("সাধারণ লবণের সংকেত কোনটি?", ["NaCl", "KCl", "H2O", "CO2"]), {"subject": "রসায়ন"}, {})
    localize(q("বর্গক্ষেত্রের কর্ণ কত?", ["sqrt(32) cm", "8 cm", "4 cm", "16 cm"]), {"subject": "Math"}, {})


def test_english_subject_keeps_english_options():
    localize(q("'happy' শব্দের বিপরীত শব্দ কোনটি?", ["unhappy", "joyful", "glad", "cheerful"]), {"subject": "English"}, {})


def test_grouped_numbers_and_assignments_become_checkable():
    out = localize(q("সমীকরণ x + 5 = 12 হলে x কত?", ["x = 7", "x = 8", "x = 9", "x = 6"], {"kind": "equation", "equation": "x+5=12"}), {"subject": "Math"}, {})
    assert out["options"]["A"] == "7"
    out = localize(q("500 এর দ্বিগুণ কত?", ["1,000", "1,500", "500", "250"]), {"subject": "Math"}, {})
    assert out["options"]["A"] == "1000"


def test_token_usage_is_read_from_both_response_shapes():
    assert usage.extract({"usageMetadata": {"promptTokenCount": 5, "totalTokenCount": 9}}) == {"input": 5, "total": 9}
    assert usage.extract({"usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}}) == {"input": 3, "output": 2, "total": 5}
    assert usage.extract({"error": {}}) is None


def test_usage_log_line_only_ever_holds_integers_and_names(capsys):
    usage.log("gemini", "m", "ok", {"usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": "secret text"}, "candidates": "secret text"})
    err = capsys.readouterr().err
    assert "secret" not in err and '"input": 5' in err


@pytest.mark.parametrize("opts", [["3", "-3", "2", "-2"], ["1/2", "12", "-1/2", "2"], ["2.5", "25", "0.25", "5"], ["x^2-4", "x^2+4", "x^2", "4"]])
def test_signs_fractions_and_decimals_are_not_duplicates(opts):
    localize(q("মানটি নির্ণয় করো", opts), {"subject": "গণিত"}, {})


def test_really_equal_options_are_still_rejected():
    with pytest.raises(ValueError):
        q("মানটি নির্ণয় করো", ["3 ", " 3", "2", "4"])


@pytest.mark.parametrize("raw,fixed", [("2x^2-5x-3=0", "2*x^2-5*x-3=0"), ("(x+3)(x-2)=0", "(x+3)*(x-2)=0"), ("2sqrt(3)+x(x+1)", "2*sqrt(3)+x*(x+1)"),
                                      ("sqrt(50)-abs(-3)", "sqrt(50)-abs(-3)"), ("3(4+5)", "3*(4+5)"), ("12*7", "12*7")])
def test_implicit_multiplication_is_made_explicit_without_touching_functions(raw, fixed):
    from gemini_engine.localize import implicit_multiplication
    assert implicit_multiplication(raw) == fixed
