"""Terms, Privacy and the student's own consent choices."""
from flask import abort, flash, redirect, render_template, request, session, url_for

from backend.core import app
from backend.db.connection import get_db
from backend.middleware.auth import student_login_required
from backend.services import consent


@app.route("/terms", endpoint="terms_page")
def terms_page():
    return render_template("public/policy.html", page="terms", version=consent.VERSION)


@app.route("/privacy", endpoint="privacy_page")
def privacy_page():
    return render_template("public/policy.html", page="privacy", version=consent.VERSION)


@app.route("/settings/consent", methods=["POST"])
@student_login_required
def student_consent_save():
    if session.get("impersonating"):
        abort(403)                       # a teacher can never consent for a student
    sid = session["student_id"]
    with get_db() as conn:
        terms = request.form.get("terms") == "1"
        for kind in consent.KINDS:
            want = terms and request.form.get(kind) == "1"
            if want != consent.active(conn, sid, kind):
                consent.record(conn, sid, kind, want)
        conn.commit()
    flash("আপনার সম্মতির পছন্দ সংরক্ষণ করা হয়েছে।", "success")
    return redirect(url_for("student_settings") + "#consent")


@app.context_processor
def _consent_state():
    def consent_state():
        with get_db() as conn:
            return {k: consent.active(conn, session.get("student_id"), k) for k in consent.KINDS}
    return {"consent_state": consent_state}
