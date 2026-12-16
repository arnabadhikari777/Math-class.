# -*- coding: utf-8 -*-
"""Teacher: test results, a student's answer sheet, result PDF."""

from werkzeug.utils import secure_filename

from datetime import datetime

from flask import Response, abort, flash, redirect, render_template, request, url_for

from backend.core import app
from backend.db.connection import get_db
from backend.middleware.auth import teacher_login_required
from backend.services import exam_service
from backend.services.activity_service import log_activity
from backend.services.pdf_service import PdfFontError, build_student_result_pdf
from backend.utils.helpers import percentage


from backend.utils.timeutil import now_ist, now_ist_iso

@app.route("/teacher/tests/<int:test_id>/results")
@teacher_login_required
def test_results_view(test_id):

    with get_db() as conn:
        test = conn.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
        if test is None:
            abort(404)
        results = conn.execute(
            """SELECT results.*, students.name, students.class_name, students.roll, students.mobile
               FROM results JOIN students ON students.id = results.student_id
               WHERE results.test_id=? ORDER BY results.score DESC""",
            (test_id,)
        ).fetchall()
    pass_pct = app.config.get("PASS_PERCENTAGE", 40)
    pcts = [percentage(r["score"], r["total_marks"]) for r in results]
    stats = {
        "count": len(results),
        "avg": round(sum(pcts) / len(pcts), 1) if pcts else 0,
        "high": max(pcts) if pcts else 0, "low": min(pcts) if pcts else 0,
        "passed": sum(1 for x in pcts if x >= pass_pct), "pass_pct": pass_pct,
    }
    return render_template("teacher/test_results_view.html", test=test, results=results, stats=stats)


@app.route("/teacher/tests/<int:test_id>/results/release", methods=["POST"])
@teacher_login_required
def release_results(test_id):
    """Result publication for tests set to 'I release the results': release (students see marks) or hide again.
    Sends NO notification by itself - the teacher decides separately."""
    action = request.form.get("action", "release")
    with get_db() as conn:
        test = conn.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
        if test is None:
            abort(404)
        if (test["result_release"] or "immediate") != "manual":
            flash("This test shows results immediately; there is nothing to release.", "error")
        elif action == "hide":
            conn.execute("UPDATE tests SET results_released_at=NULL WHERE id=?", (test_id,))
            conn.commit()
            log_activity("teacher", "hide_results", f"id={test_id}")
            flash("Results are hidden from students again.", "success")
        else:
            conn.execute("UPDATE tests SET results_released_at=COALESCE(results_released_at, ?) WHERE id=?",
                         (now_ist_iso(), test_id))
            conn.commit()
            log_activity("teacher", "release_results", f"id={test_id}")
            flash("Results released. Students can now see their marks.", "success")
    return redirect(url_for("test_results_view", test_id=test_id))


@app.route("/teacher/tests/<int:test_id>/result/<int:result_id>")
@teacher_login_required
def teacher_student_result(test_id, result_id):
    with get_db() as conn:
        test = conn.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
        result = conn.execute("SELECT * FROM results WHERE id=? AND test_id=?", (result_id, test_id)).fetchone()
        if test is None or result is None:
            abort(404)
        student = conn.execute("SELECT * FROM students WHERE id=?", (result["student_id"],)).fetchone()
        answers = conn.execute(
            """SELECT a.* FROM answers a WHERE a.result_id=? ORDER BY a.position, a.id""",
            (result_id,)
        ).fetchall()
    pct = percentage(result["score"], result["total_marks"])
    bd = exam_service.breakdown_from_answers(answers) if answers else None
    return render_template(
        "teacher/teacher_student_result.html",
        test=test, student=student, result=result, answers=answers, pct=pct, bd=bd
    )


@app.route("/teacher/tests/<int:test_id>/result/<int:result_id>/pdf")
@teacher_login_required
def download_student_result_pdf(test_id, result_id):
    with get_db() as conn:
        test = conn.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
        result = conn.execute("SELECT * FROM results WHERE id=? AND test_id=?", (result_id, test_id)).fetchone()
        if test is None or result is None:
            abort(404)
        student = conn.execute("SELECT * FROM students WHERE id=?", (result["student_id"],)).fetchone()
        answers = conn.execute(
            """SELECT a.* FROM answers a WHERE a.result_id=? ORDER BY a.position, a.id""",
            (result_id,)
        ).fetchall()
    try:
        pdf_bytes = build_student_result_pdf(test, student, result, answers)
    except PdfFontError as exc:
        app.logger.error("answer-sheet PDF: %s", exc)
        flash(str(exc), "error")
        return redirect(url_for("teacher_student_result", test_id=test_id, result_id=result_id))
    if not pdf_bytes:
        flash("PDF generation is not available on this server.", "error")
        return redirect(url_for("teacher_student_result", test_id=test_id, result_id=result_id))
    safe_name = secure_filename(f"{student['name']}_{test['title']}_answers.pdf") or "student_answers.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'}
    )
