import json

from mcq_engine.engine import INFO
from mcq_engine.normalize import answer_key, clean, strip_option_label
from mcq_engine.protocol import handle_line
from mcq_engine.validate import validate_batch, validate_one

REQ = {"protocol_version": "1", "request_id": "req-0000001", "job_id": "job-0000001"}


def good(**over):
    q = {"question_text": "x + 3 = 7 হলে x এর মান কত?", "options": ["2", "3", "4", "5"], "correct_option": "C", "explanation": "x = 7 - 3 = 4",
         "subject": "Math", "topic": "Algebra", "difficulty": "easy", "language": "bn", "requires_image": False, "confidence": 0.9,
         "source_page": 2, "source_file": "p.pdf", "answer_verified": True}
    q.update(over)
    return q


def call(questions):
    return handle_line(INFO, json.dumps({**REQ, "operation": "validate_mcqs", "input": {"params": {"questions": questions}}}))


def test_valid_question_is_standardised():
    r = validate_one(good())
    assert r["validation_status"] == "valid" and r["correct_option"] == "C"
    assert r["options"] == {"A": "2", "B": "3", "C": "4", "D": "5"}
    assert r["source"] == {"file_name": "p.pdf", "page_number": 2, "region": None}
    assert r["image_requirement_note"] is None and len(r["content_key"]) == 64


def test_bengali_math_and_unicode_preserved_exactly():
    q = "√(x² + 9) = 5 হলে x = ? ½ + ⅓ ≠ π"
    r = validate_one(good(question_text=q, options=["±4", "4", "−4", "০"]))
    assert r["question_text"] == q and r["options"]["A"] == "±4" and r["options"]["C"] == "−4" and r["options"]["D"] == "০"


def test_nfc_and_whitespace_only():
    assert clean("  a\u0301   b \r\n\r\n\r\n c ") == "\u00e1 b\n\nc"
    assert clean("ক\u200dষ") == "ক\u200dষ"            # ZWJ is kept (Bengali conjuncts need it)
    assert clean("a\u200bb") == "ab"


def test_copied_option_labels_removed_and_reported():
    r = validate_one(good(options=["(A) 2", "B) 3", "C. 4", "ঘ) 5"]))
    assert [r["options"][k] for k in "ABCD"] == ["2", "3", "4", "5"]
    assert len(r["normalizations"]) == 4 and r["validation_status"] == "valid"
    assert strip_option_label("A) ")[1] is None          # nothing left after the label: untouched
    assert strip_option_label("3.5 metres") == ("3.5 metres", None)


def test_answer_reference_forms():
    assert answer_key("b") == "B" and answer_key("(C)") == "C" and answer_key("Option D") == "D" and answer_key("খ") == "B" and answer_key(0) == "A"
    assert answer_key("E") is None and answer_key("") is None and answer_key(True) is None and answer_key(9) is None


def test_missing_answer_is_flagged_never_guessed():
    r = validate_one(good(correct_option=None))
    assert r["correct_option"] is None and r["validation_status"] == "needs_review"
    assert any(i["code"] == "missing_answer" for i in r["validation_issues"])


def test_invalid_answer_reference_is_error():
    r = validate_one(good(correct_option="Z"))
    assert r["validation_status"] == "invalid" and r["correct_option"] is None


def test_answer_given_as_option_text_is_matched_with_a_warning():
    r = validate_one(good(options=["x = 2", "x = 3", "x = 4", "x = 5"], correct_option="x = 4"))
    assert r["correct_option"] == "C" and any(i["code"] == "answer_matched_by_text" for i in r["validation_issues"])
    r2 = validate_one(good(options=["x = 4", "x = 4", "5", "6"], correct_option="x = 4"))   # two options equal the text: ambiguous
    assert r2["correct_option"] is None


def test_numeric_answer_that_is_also_a_label_is_never_guessed():
    # "4" is option number 4 (D) AND the text of option C -> ambiguous, left for the teacher
    r = validate_one(good(correct_option="4"))
    assert r["correct_option"] is None and any(i["code"] == "ambiguous_answer_reference" for i in r["validation_issues"])
    assert r["validation_status"] == "needs_review"
    assert validate_one(good(correct_option="1"))["correct_option"] == "A"      # no option reads "1": plainly a label
    r = validate_one(good(correct_option="2"))                                   # label B vs text of option A
    assert r["correct_option"] is None and r["validation_status"] == "needs_review"


def test_incomplete_and_extra_options():
    r = validate_one(good(options=["1", "2", "3"], correct_option="A"))
    assert r["validation_status"] == "invalid" and any(i["code"] == "missing_option_d" for i in r["validation_issues"])
    r = validate_one(good(options=["1", "2", "3", "4", "5"]))
    assert r["extra_options"] == ["5"] and r["validation_status"] == "invalid"


def test_options_as_dict_and_objects():
    assert validate_one(good(options={"A": "1", "B": "2", "C": "3", "D": "4"}))["options"]["D"] == "4"
    assert validate_one(good(options=[{"key": "A", "text": "1"}, {"text": "2"}, {"text": "3"}, {"text": "4"}]))["options"]["B"] == "2"


def test_duplicate_options_warn():
    r = validate_one(good(options=["4", " 4 ", "5", "6"], correct_option="C"))
    assert any(i["code"] == "duplicate_options" for i in r["validation_issues"]) and r["validation_status"] == "needs_review"


def test_image_flag_and_note():
    r = validate_one(good(question_text="চিত্রে ABC ত্রিভুজে ∠A = ?", requires_image=True))
    assert r["requires_image"] is True and r["image_requirement_note"] == "Image Required"


def test_unflagged_figure_wording_raises_warning_but_does_not_set_flag():
    r = validate_one(good(question_text="In the figure shown, find angle ABC.", language="en"))
    assert r["requires_image"] is False and any(i["code"] == "possible_missing_image_flag" for i in r["validation_issues"])


def test_uncertain_text_low_confidence_and_earlier_flag():
    assert validate_one(good(question_text="Find the value of [unclear] + 3 now"))["validation_status"] == "needs_review"
    assert validate_one(good(confidence=0.3))["validation_status"] == "needs_review"
    assert validate_one(good(needs_review=True))["validation_status"] == "needs_review"


def test_language_mismatch_warns():
    r = validate_one(good(question_text="What is the value of x when x plus three is seven?", options=["2", "3", "4", "5"], language="bn"))
    assert any(i["code"] == "language_mismatch" for i in r["validation_issues"])


def test_teacher_image_and_figure_refs_pass_through():
    r = validate_one(good(requires_image=True, teacher_image={"id": 7, "url": "https://x/y.png"}, source_figure_refs=[{"ref_id": "fig-1", "page": 2}, "junk"]))
    assert r["teacher_image"]["id"] == 7 and r["source_figure_refs"] == [{"ref_id": "fig-1", "page": 2}]


def test_batch_duplicate_detection_and_summary():
    out = validate_batch([good(), good(question_text="x + 3 = 7 হলে  x এর মান কত"), good(question_text="অন্য প্রশ্ন কী হবে এখানে?"), "junk", {}])
    s = out["summary"]
    assert s["total"] == 5 and s["duplicates"] == 1 and out["questions"][1]["duplicate_of_index"] == 0
    assert s["invalid"] == 2 and s["valid"] == 2 or s["valid"] + s["needs_review"] == 2


def test_protocol_ops_and_errors():
    assert call([good()])["data"]["summary"]["valid"] == 1
    assert call("nope")["error"]["code"] == "invalid_params"
    assert call([{}] * 301)["error"]["code"] == "input_too_large"
    r = handle_line(INFO, json.dumps({**REQ, "operation": "validate_mcqs", "input": {}}))
    assert r["error"]["code"] == "invalid_request"
    assert handle_line(INFO, json.dumps({**REQ, "operation": "describe"}))["data"]["operations"] == ["describe", "ping", "validate_mcqs"]


def test_teacher_approval_settles_warnings_but_not_errors_or_missing_answers():
    shaky = good(confidence=0.2, question_text="Find the value of [unclear] + 3 now")
    assert validate_one(shaky)["validation_status"] == "needs_review"
    ok = validate_one({**shaky, "teacher_reviewed": True})
    assert ok["validation_status"] == "valid" and ok["teacher_reviewed"] is True
    assert any("accepted by the teacher" in i["message"] for i in ok["validation_issues"])
    assert validate_one(good(correct_option=None, teacher_reviewed=True))["validation_status"] == "needs_review"    # an answer is still required
    assert validate_one(good(options=["1", "2", "3"], teacher_reviewed=True))["validation_status"] == "invalid"       # errors are never waived
    assert validate_one(good(correct_option="4", teacher_reviewed=True))["correct_option"] is None                    # ambiguity is not guessed away


def test_ocr_sourced_questions_need_the_teachers_approval():
    r = validate_one(good(flags=["ocr_source"], needs_review=True))
    assert r["validation_status"] == "needs_review"
    assert [i["code"] for i in r["validation_issues"] if i["severity"] == "warning"] == ["ocr_source"]       # one clear reason, not two
    ok = validate_one(good(flags=["ocr_source"], needs_review=True, teacher_reviewed=True))
    assert ok["validation_status"] == "valid"
