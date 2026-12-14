# -*- coding: utf-8 -*-
"""Teacher: Storage & images health (/teacher/media).

One page to see what is stored, retry deletions that failed earlier, and find / remove Cloudinary images that no
database row refers to (orphans). Nothing is deleted without a click, and only images older than 24 hours."""
from flask import flash, redirect, render_template, request, url_for

from backend.core import app
from backend.db.connection import get_db
from backend.middleware.auth import teacher_login_required
from backend.middleware.rate_limit import rate_limit
from backend.services import image_service, image_store
from backend.services.activity_service import log_activity

_last = {"orphans": None, "truncated": False}


def _counts(conn):
    one = lambda sql: conn.execute(sql).fetchone()[0]
    return {
        "Profile pictures": one("SELECT COUNT(*) FROM students WHERE profile_image_public_id IS NOT NULL"),
        "Doubt pictures": one("SELECT COUNT(*) FROM doubts WHERE image_public_id IS NOT NULL"),
        "Chat pictures": one("SELECT COUNT(*) FROM chat_messages WHERE attachment_public_id IS NOT NULL"),
        "Chat documents (private)": one("SELECT COUNT(*) FROM chat_messages WHERE attachment_file IS NOT NULL"),
        "Image library (questions)": one("SELECT COUNT(*) FROM bank_images WHERE status='active'"),
    }


@app.route("/teacher/media")
@teacher_login_required
def teacher_media():
    with get_db() as conn:
        counts = _counts(conn)
        queue = conn.execute("SELECT status, COUNT(*) n FROM deletion_queue GROUP BY status").fetchall()
        failing = conn.execute("SELECT kind, ref, attempts, last_error FROM deletion_queue WHERE status!='done' "
                               "ORDER BY id DESC LIMIT 20").fetchall()
    return render_template("teacher/media.html", counts=counts, queue={r["status"]: r["n"] for r in queue}, failing=failing,
                           orphans=_last["orphans"], truncated=_last["truncated"], configured=image_store.config_problem() is None)


@app.route("/teacher/media/retry", methods=["POST"])
@teacher_login_required
@rate_limit("media_retry", 10, 3600)
def teacher_media_retry():
    stats = image_service.reconcile()
    log_activity("teacher", "media_retry_deletions", str(stats))
    flash("Retried pending deletions: %(done)d done, %(failed)d failed for good, %(pending)d still waiting." % stats, "success")
    return redirect(url_for("teacher_media"))


@app.route("/teacher/media/orphans/scan", methods=["POST"])
@teacher_login_required
@rate_limit("media_scan", 10, 3600)
def teacher_media_scan():
    try:
        found, truncated = image_service.find_orphans()
    except image_store.ImageStoreError as exc:
        flash(str(exc), "error")
        return redirect(url_for("teacher_media"))
    _last["orphans"], _last["truncated"] = found, truncated
    flash("%d orphaned image(s) found." % len(found), "success")
    return redirect(url_for("teacher_media"))


@app.route("/teacher/media/orphans/delete", methods=["POST"])
@teacher_login_required
@rate_limit("media_orphan_delete", 5, 3600)
def teacher_media_delete_orphans():
    """Re-scans first (the list on screen may be old) and deletes only what is STILL an orphan."""
    try:
        found, _ = image_service.find_orphans()
    except image_store.ImageStoreError as exc:
        flash(str(exc), "error")
        return redirect(url_for("teacher_media"))
    n = image_service.delete_orphans(found)
    _last["orphans"] = None
    log_activity("teacher", "media_delete_orphans", "count=%d" % n)
    flash("%d orphaned image(s) removed (any that could not be removed now are queued for retry)." % n, "success")
    return redirect(url_for("teacher_media"))


AUDIT_LABELS = {
    "student_password_reset": "Password reset by teacher",
    "student_password_changed": "Password changed by the student",
    "student_logout_everywhere": "Student logged out everywhere",
    "profile_editing_enabled": "Profile editing turned ON",
    "profile_editing_disabled": "Profile editing turned OFF",
    "profile_picture_changed": "Profile picture set by teacher",
    "profile_picture_removed": "Profile picture removed by teacher",
}


@app.route("/teacher/audit-log")
@teacher_login_required
def teacher_audit_log():
    """Read-only list of security-relevant events (newest first). Passwords are never stored in it."""
    student = request.args.get("student", type=int)
    sql = ("SELECT a.*, s.name AS student_name FROM audit_log a LEFT JOIN students s ON s.id=a.target_student_id")
    args = []
    if student:
        sql += " WHERE a.target_student_id=?"
        args.append(student)
    with get_db() as conn:
        rows = conn.execute(sql + " ORDER BY a.id DESC LIMIT 200", args).fetchall()
    return render_template("teacher/audit_log.html", rows=rows, labels=AUDIT_LABELS, student=student)
