"""Answer model, origin and duplicate review in the MCQ validator."""
from mcq_engine.validate import validate_batch, validate_one


def q(**over):
    base = {"question_text": "Solve 2x + 3 = 11. x = ?", "options": ["2", "3", "4", "5"], "correct_option": "C", "subject": "Mathematics", "topic": "Linear equations",
            "difficulty": "easy", "language": "en", "requires_image": False, "confidence": 0.9, "source_page": 1, "source_file": "p.pdf"}
    base.update(over)
    return base


def codes(r):
    return {i["code"]: i["severity"] for i in r["validation_issues"]}


def test_source_answer_matched_is_valid_and_not_blamed_as_unverified():
    r = validate_one(q(answer_source="source_key", source_answer_found=True, source_answer="C", answer_match_status="matched", answer_verified=False))
    assert r["validation_status"] == "valid" and r["answer_status"] == "source_matched" and r["source_answer_found"] is True and r["answer_verified"] is False
    assert "answer_not_verified" not in codes(r)                         # the old blanket badge is gone


def test_independently_verified_needs_a_method():
    ok = validate_one(q(answer_source="source_inline", source_answer_found=True, answer_match_status="matched", answer_verified=True, verification_method="sympy_equation", verification_confidence=0.95))
    assert ok["answer_status"] == "independently_verified" and ok["answer_verified"] is True
    fake = validate_one(q(answer_source="ai", answer_verified=True, verification_method="none"))
    assert fake["answer_verified"] is False                             # "verified" without any method is never accepted


def test_ai_only_answer_is_uncertain_and_needs_review_but_teacher_may_accept():
    r = validate_one(q(answer_source="ai", answer_match_status="none"))
    assert r["answer_status"] == "verification_uncertain" and r["validation_status"] == "needs_review" and codes(r)["verification_uncertain"] == "warning"
    assert validate_one(q(answer_source="ai", teacher_reviewed=True))["validation_status"] == "valid"


def test_mismatch_is_never_waived_by_approval():
    r = validate_one(q(answer_source="source_inline", source_answer_found=True, answer_match_status="mismatch", verification_method="sympy_equation", teacher_reviewed=True))
    assert r["answer_status"] == "answer_mismatch" and r["validation_status"] == "needs_review" and codes(r)["answer_mismatch"] == "warning"


def test_teacher_confirmed_answer_clears_mismatch_and_uncertainty():
    r = validate_one(q(answer_source="teacher", answer_match_status="mismatch", source_answer_found=True))
    assert r["answer_status"] == "teacher_confirmed" and r["validation_status"] == "valid"


def test_no_answer_is_never_ready_and_cannot_be_approved_by_a_flag():
    r = validate_one(q(correct_option=None, answer_source="none", teacher_reviewed=True))
    assert r["answer_status"] == "no_source_answer" and r["validation_status"] == "needs_review" and codes(r)["missing_answer"] == "warning"


def test_source_answer_found_but_not_mapped_is_never_waived():
    r = validate_one(q(correct_option=None, source_answer_found=True, source_answer="x = 9", answer_source="source_inline", answer_match_status="not_matched", teacher_reviewed=True))
    assert r["answer_status"] == "source_not_matched" and r["validation_status"] == "needs_review" and "source_answer_not_matched" in codes(r)


def test_legacy_record_without_answer_fields_is_not_called_unverified():
    r = validate_one(q())
    assert r["answer_source"] == "unknown" and r["answer_status"] == "answer_set" and r["validation_status"] == "valid"


def test_origin_is_preserved_never_overwritten():
    for kind in ("extracted", "converted", "generated", "manual"):
        assert validate_one(q(source_kind=kind))["origin"] == kind
    assert validate_one(q(source_kind="nonsense"))["origin"] is None
    assert validate_one(q(origin="converted", source_kind="extracted"))["origin"] == "converted"


def test_basic_reading_ocr_suspicion_and_image_review_are_reported():
    r = validate_one(q(flags=["basic_reading", "suspicious_ocr:degree_sign", "needs_image_review"], requires_image=True))
    c = codes(r)
    assert c["basic_reading"] == "warning" and c["suspicious_ocr"] == "warning" and c["image_required"] == "info" and r["validation_status"] == "needs_review"


def test_more_than_four_options_is_an_error_and_extras_are_kept():
    r = validate_one(q(options=["1", "2", "3", "4", "5", "6"]))
    assert r["validation_status"] == "invalid" and r["extra_options"] == ["5", "6"] and codes(r)["too_many_options"] == "error"
    assert [r["options"][k] for k in "ABCD"] == ["1", "2", "3", "4"]


def test_missing_and_duplicate_options():
    assert "missing_option_c" in codes(validate_one(q(options=["1", "2", "", "4"])))
    assert codes(validate_one(q(options=["1", "1", "3", "4"])))["duplicate_options"] == "warning"


def test_bengali_labels_and_numerals_are_normalised_not_translated():
    r = validate_one(q(question_text="২x + ৩ = ১১ হলে x = ?", options=["ক) ২", "খ) ৩", "গ) ৪", "ঘ) ৫"], correct_option="গ", language="bn"))
    assert r["options"] == {"A": "২", "B": "৩", "C": "৪", "D": "৫"} and r["correct_option"] == "C" and r["question_text"].startswith("২x")


def test_reordered_options_and_similar_wording_are_flagged_for_review_not_deleted():
    a = q()
    b = q(options=["5", "4", "3", "2"], correct_option="B")
    c = q(question_text="Solve 2x + 3 = 11. x = ?!", options=["1", "9", "8", "7"], correct_option="A")
    out = validate_batch([a, b, c])
    qs = out["questions"]
    assert qs[1]["possible_duplicate_of_index"] == 0 and qs[1]["validation_status"] == "needs_review"
    assert qs[2]["possible_duplicate_of_index"] == 0
    assert out["summary"]["possible_duplicates"] == 2 and len(qs) == 3          # all three are kept
    assert validate_batch([a, dict(a)])["questions"][1]["duplicate_of_index"] == 0


def test_keys_for_cross_job_matching_are_stable():
    r1, r2 = validate_one(q()), validate_one(q(options=["5", "4", "3", "2"]))
    assert r1["text_key"] == r2["text_key"] and r1["option_set_key"] == r2["option_set_key"] and r1["content_key"] != r2["content_key"]
