# -*- coding: utf-8 -*-
"""Teacher: admit / edit / verify / block / delete students, history, CSV export."""

import csv
import io
from datetime import datetime
from backend.security.passwords import hash_password

from flask import Response, abort, flash, redirect, render_template, request, session, url_for

from backend.core import app
from backend.utils.timeutil import now_ist_iso
from backend.db.connection import get_db
from backend.middleware.auth import teacher_login_required
from backend.services.activity_service import log_activity
from backend.utils.helpers import csv_safe, safe_back
from backend.utils.validators import normalize_mobile, validate_password_strength
from backend.utils.usernames import assign_username
from backend.middleware.rate_limit import rate_limit
from backend.services import image_store
from backend.services import profile_service as ps
from backend.utils.timeutil import now_ist_iso


@app.route("/teacher/students")
@teacher_login_required
def students_list():
    q = request.args.get("q", "").strip()
    class_filter = request.args.get("class", "").strip()
    status = request.args.get("status", "all")
    with get_db() as conn:
        sql = "SELECT * FROM students WHERE is_archived=? AND email!='system:teacher-chat'"
        params = [1 if status == "archived" else 0]
        if q:
            # %, _ and backslash typed by the teacher are searched literally (they used to act as wildcards)
            sql += (" AND (name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\' OR mobile LIKE ? ESCAPE '\\'"
                    " OR roll LIKE ? ESCAPE '\\' OR username LIKE ? ESCAPE '\\')")
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            params.extend([like, like, like, like, like])
        if class_filter:
            sql += " AND class_name=?"
            params.append(class_filter)
        if status == "verified":
            sql += " AND is_verified=1 AND is_blocked=0"
        elif status == "pending":
            sql += " AND is_verified=0"
        elif status == "blocked":
            sql += " AND is_blocked=1"
        sql += " ORDER BY class_name, name"
        students = conn.execute(sql, params).fetchall()
        classes = [r[0] for r in conn.execute("SELECT DISTINCT class_name FROM students WHERE email!='system:teacher-chat' ORDER BY class_name").fetchall()]
    return render_template(
        "teacher/students_list.html", students=students, q=q, class_filter=class_filter,
        status=status, classes=classes
    )


@app.route("/teacher/students/admit", methods=["GET", "POST"])
@teacher_login_required
def admit_student():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        class_name_raw = request.form.get("class_name", "").strip()
        roll = request.form.get("roll", "").strip()
        email = request.form.get("email", "").strip().lower()
        mobile = normalize_mobile(request.form.get("mobile", ""))
        password = request.form.get("password", "") or "student123"
        if not name or not class_name_raw or not email:
            flash("Name, class and email are required.", "error")
            return redirect(url_for("admit_student"))
        from backend.utils.classes import require_class
        try:
            class_name = require_class(class_name_raw, allow_empty=False)
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("admit_student"))
        if not mobile or len(mobile) < 10:
            flash("Valid 10-digit mobile is mandatory.", "error")
            return redirect(url_for("admit_student"))
        pw_err = validate_password_strength(password)
        if pw_err:
            flash(pw_err, "error")
            return redirect(url_for("admit_student"))
        with get_db() as conn:
            existing = conn.execute("SELECT id FROM students WHERE email=?", (email,)).fetchone()
            if existing:
                flash("Email already registered.", "error")
                return redirect(url_for("admit_student"))
            cur = conn.execute(
                """INSERT INTO students
                   (name, class_name, roll, email, mobile, password_hash,
                    is_verified, registered_at, admitted_by_teacher)
                   VALUES (?,?,?,?,?,?,1,?,1)""",
                (name, class_name, roll, email, mobile,
                 hash_password(password), now_ist_iso())
            )
            assign_username(conn, cur.lastrowid, name)
            conn.commit()
        log_activity("teacher", "admit_student", f"{name} <{email}>")
        flash(f"Student {name} admitted and verified. Default password: {password}", "success")
        return redirect(url_for("students_list"))
    return render_template("teacher/admit_student.html")


def _audit_teacher(conn, action, student_id, detail=""):
    ip_addr = request.headers.get("X-Forwarded-For", request.remote_addr)
    ps.audit(conn, "teacher", session.get("teacher_name") or "teacher", action, student_id, detail,
             (ip_addr or "")[:64])


@app.route("/teacher/students/<int:student_id>/edit", methods=["GET", "POST"])
@teacher_login_required
def edit_student(student_id):
    with get_db() as conn:
        student = conn.execute("SELECT * FROM students WHERE id=?", (student_id,)).fetchone()
        if not student:
            abort(404)
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            class_name_raw = request.form.get("class_name", "").strip()
            roll = request.form.get("roll", "").strip()
            notes_internal = request.form.get("notes_internal", "").strip()
            if not name:
                flash("Name is required.", "error")
                return redirect(url_for("edit_student", student_id=student_id))
            if not class_name_raw:
                flash("Class is required.", "error")
                return redirect(url_for("edit_student", student_id=student_id))
            from backend.utils.classes import require_class
            try:
                class_name = require_class(class_name_raw, allow_empty=False)
                mobile = ps.clean_mobile(request.form.get("mobile"))
                bio = ps.clean_bio(request.form.get("bio"))
            except (ValueError, ps.ProfileError) as e:
                flash(str(e), "error")
                return redirect(url_for("edit_student", student_id=student_id))
            conn.execute(
                """UPDATE students SET name=?, class_name=?, roll=?, mobile=?, bio=?, notes_internal=?,
                          profile_updated_at=? WHERE id=?""",
                (name, class_name, roll or None, mobile, bio, notes_internal or None, ps._now(), student_id)
            )
            conn.commit()
            log_activity("teacher", "edit_student", f"id={student_id} name={name}")
            flash(f"Student details updated: {name}", "success")
            return redirect(url_for("students_list"))
    return render_template("teacher/edit_student.html", student=student)


@app.route("/teacher/students/<int:student_id>/profile-permission", methods=["POST"])
@teacher_login_required
def set_profile_permission(student_id):
    """Switch a student's own profile editing (mobile, bio, picture) on or off. Enforced by the student routes."""
    enabled = request.form.get("enabled") == "1"
    with get_db() as conn:
        if not ps.set_editing_enabled(conn, student_id, enabled):
            abort(404)
        _audit_teacher(conn, "profile_editing_enabled" if enabled else "profile_editing_disabled", student_id)
        conn.commit()
    flash("Profile editing %s for this student." % ("enabled" if enabled else "disabled"), "success")
    return redirect(safe_back("students_list"))


@app.route("/teacher/students/<int:student_id>/avatar", methods=["POST"])
@teacher_login_required
@rate_limit("teacher_avatar", 30, 3600)
def teacher_set_avatar(student_id):
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM students WHERE id=?", (student_id,)).fetchone():
            abort(404)
    f = request.files.get("avatar")
    if not f or not f.filename:
        flash("Please choose a picture first.", "error")
        return redirect(url_for("edit_student", student_id=student_id))
    try:
        ps.save_avatar(student_id, f.filename, f.read(ps.MAX_AVATAR_BYTES + 1))
    except (image_store.ImageStoreError, ps.ProfileError) as e:
        flash(str(e), "error")
        return redirect(url_for("edit_student", student_id=student_id))
    with get_db() as conn:
        _audit_teacher(conn, "profile_picture_changed", student_id)
        conn.commit()
    flash("Profile picture updated.", "success")
    return redirect(url_for("edit_student", student_id=student_id))


@app.route("/teacher/students/<int:student_id>/avatar/remove", methods=["POST"])
@teacher_login_required
def teacher_remove_avatar(student_id):
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM students WHERE id=?", (student_id,)).fetchone():
            abort(404)
    ps.remove_avatar(student_id)
    with get_db() as conn:
        _audit_teacher(conn, "profile_picture_removed", student_id)
        conn.commit()
    flash("Profile picture removed.", "success")
    return redirect(url_for("edit_student", student_id=student_id))


@app.route("/teacher/students/<int:student_id>/reset-password", methods=["POST"])
@teacher_login_required
@rate_limit("teacher_pw_reset", 30, 3600)
def teacher_reset_student_password(student_id):
    """Teacher-authorised password reset: no OTP, strong password required, hash only, every device logged out,
    event written to audit_log (the password itself is never stored or logged in clear text)."""
    new_pw = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")
    if new_pw != confirm:
        flash("The two passwords do not match.", "error")
        return redirect(url_for("edit_student", student_id=student_id))
    problem = validate_password_strength(new_pw)
    if problem:
        flash(problem, "error")
        return redirect(url_for("edit_student", student_id=student_id))
    with get_db() as conn:
        row = conn.execute("SELECT id, name FROM students WHERE id=?", (student_id,)).fetchone()
        if not row:
            abort(404)
        conn.execute(
            "UPDATE students SET password_hash=?, session_version=COALESCE(session_version,0)+1 WHERE id=?",
            (hash_password(new_pw), student_id))
        _audit_teacher(conn, "student_password_reset", student_id, "reset by teacher, no OTP; sessions invalidated")
        conn.commit()
    log_activity("teacher", "reset_student_password", f"id={student_id}")
    flash("Password changed. The student has been logged out on every device.", "success")
    return redirect(url_for("edit_student", student_id=student_id))


@app.route("/teacher/students/<int:student_id>/verify", methods=["POST"])
@teacher_login_required
def verify_student(student_id):
    with get_db() as conn:
        conn.execute("UPDATE students SET is_verified=1, admitted_by_teacher=1 WHERE id=?", (student_id,))
        conn.commit()
        s = conn.execute("SELECT name FROM students WHERE id=?", (student_id,)).fetchone()
    log_activity("teacher", "verify_student", f"id={student_id} {s['name'] if s else ''}")
    flash("Student verified without OTP.", "success")
    return redirect(safe_back("students_list"))


def student_impact(conn, student_id):
    """Everything a permanent delete of this student would erase (shown before confirming)."""
    one = lambda sql: conn.execute(sql, (student_id,)).fetchone()[0]
    return {
        "exam attempts": one("SELECT COUNT(*) FROM exam_attempts WHERE student_id=?"),
        "results": one("SELECT COUNT(*) FROM results WHERE student_id=?"),
        "answers": one("SELECT COUNT(*) FROM answers WHERE attempt_id IN (SELECT id FROM exam_attempts WHERE student_id=?)"),
        "attendance records": one("SELECT COUNT(*) FROM attendance WHERE student_id=?"),
        "AI conversations": one("SELECT COUNT(*) FROM ai_conversations WHERE student_id=?"),
        "AI messages": one("SELECT COUNT(*) FROM ai_messages WHERE conversation_id IN (SELECT id FROM ai_conversations WHERE student_id=?)"),
        "chat messages (both sides of their chats)": conn.execute(
            "SELECT COUNT(*) FROM chat_messages WHERE conversation_id IN (SELECT id FROM chat_conversations "
            "WHERE user_low=? OR user_high=?)", (student_id, student_id)).fetchone()[0],
        "doubts": one("SELECT COUNT(*) FROM doubts WHERE student_id=?"),
        "login history rows": one("SELECT COUNT(*) FROM login_history WHERE student_id=?"),
    }


def student_media(conn, student_id):
    """Everything this student uploaded that lives OUTSIDE the database: Cloudinary pictures (profile photo, doubt
    pictures, pictures they sent in chat) and private chat documents. Read BEFORE the rows are deleted."""
    q = lambda sql: [r[0] for r in conn.execute(sql, (student_id,)) if r[0]]
    cloud = (q("SELECT profile_image_public_id FROM students WHERE id=?") +
             q("SELECT image_public_id FROM doubts WHERE student_id=?") +
             q("SELECT attachment_public_id FROM chat_messages WHERE sender_id=?"))
    files = q("SELECT attachment_file FROM chat_messages WHERE sender_id=?")
    return {"cloudinary": sorted(set(cloud)), "chat_files": sorted(set(files))}


def discard_student_media(media):
    """After the delete is committed: remove the pictures/files, or queue them for retry (never left orphaned)."""
    from backend.services import chat_files, image_service
    for public_id in media["cloudinary"]:
        image_service.discard_orphan(public_id, "student deleted permanently")
    if media["chat_files"]:
        with get_db() as conn:
            for stored in media["chat_files"]:
                chat_files.discard(conn, stored, "student deleted permanently")
            conn.commit()


def purge_student(conn, student_id):
    """Explicit ordered permanent delete (the foreign keys are RESTRICT, so nothing cascades by accident)."""
    att = "SELECT id FROM exam_attempts WHERE student_id=?"
    conn.execute(f"DELETE FROM answers WHERE attempt_id IN ({att}) OR result_id IN (SELECT id FROM results WHERE student_id=?)",
                 (student_id, student_id))
    conn.execute(f"DELETE FROM attempt_questions WHERE attempt_id IN ({att})", (student_id,))
    conn.execute("DELETE FROM results WHERE student_id=?", (student_id,))
    conn.execute("DELETE FROM exam_attempts WHERE student_id=?", (student_id,))
    conn.execute("DELETE FROM ai_messages WHERE conversation_id IN (SELECT id FROM ai_conversations WHERE student_id=?)", (student_id,))
    conn.execute("DELETE FROM ai_conversations WHERE student_id=?", (student_id,))
    # personal bell entries, and other students' chat alerts that carry this student's name (no foreign key)
    links = ["/chat/%d" % r[0] for r in conn.execute(
        "SELECT id FROM chat_conversations WHERE user_low=? OR user_high=?", (student_id, student_id))]
    for link in links:
        conn.execute("DELETE FROM push_outbox WHERE url=?", (link,))
        conn.execute("DELETE FROM notifications WHERE link=? AND student_id IS NOT NULL", (link,))
    conn.execute("DELETE FROM notifications WHERE student_id=?", (student_id,))
    conn.execute("DELETE FROM push_outbox WHERE student_id=?", (student_id,))
    conn.execute("DELETE FROM attendance_duplicates_archive WHERE student_id=?", (student_id,))
    for table in ("attendance", "login_history", "notification_reads", "push_subscriptions"):
        conn.execute(f"DELETE FROM {table} WHERE student_id=?", (student_id,))
    conn.execute("DELETE FROM students WHERE id=?", (student_id,))


@app.route("/teacher/students/<int:student_id>/archive", methods=["POST"])
@teacher_login_required
def archive_student(student_id):
    """Archive = hide + lock the account. All results, attempts, attendance and AI history stay."""
    with get_db() as conn:
        s = conn.execute("SELECT name, email FROM students WHERE id=?", (student_id,)).fetchone()
        if not s:
            flash("Student not found.", "error")
            return redirect(url_for("students_list"))
        conn.execute(
            """UPDATE students SET is_archived=1, archived_at=?, archive_reason=?,
                      session_version=COALESCE(session_version,0)+1 WHERE id=?""",
            (now_ist_iso(), (request.form.get("reason") or "")[:200] or None, student_id))
        conn.execute("DELETE FROM push_subscriptions WHERE student_id=?", (student_id,))
        conn.commit()
    log_activity("teacher", "archive_student", f"{s['name']} <{s['email']}> id={student_id}")
    flash(f"{s['name']} archived. History is kept; restore any time from the Archived filter.", "success")
    return redirect(url_for("students_list"))


@app.route("/teacher/students/<int:student_id>/restore", methods=["POST"])
@teacher_login_required
def restore_student(student_id):
    with get_db() as conn:
        s = conn.execute("SELECT name FROM students WHERE id=?", (student_id,)).fetchone()
        if s:
            conn.execute("UPDATE students SET is_archived=0, archived_at=NULL, archive_reason=NULL WHERE id=?",
                         (student_id,))
            conn.commit()
            log_activity("teacher", "restore_student", f"id={student_id} {s['name']}")
            flash(f"{s['name']} restored.", "success")
    return redirect(url_for("students_list"))


@app.route("/teacher/students/<int:student_id>/delete", methods=["GET", "POST"])
@teacher_login_required
def delete_student(student_id):
    """PERMANENT delete: only for an archived student, after showing the impact and typing the email."""
    with get_db() as conn:
        s = conn.execute("SELECT * FROM students WHERE id=?", (student_id,)).fetchone()
        if not s:
            flash("Student not found.", "error")
            return redirect(url_for("students_list"))
        if not s["is_archived"]:
            flash("Archive the student first. Only an archived student can be deleted permanently.", "error")
            return redirect(url_for("students_list"))
        impact = student_impact(conn, student_id)
        if request.method == "GET":
            return render_template("teacher/confirm_delete.html", kind="student", name=s["email"], impact=impact,
                                   action=url_for("delete_student", student_id=student_id),
                                   back=url_for("students_list"), archive=None)
        if request.form.get("confirm_name", "").strip().lower() != s["email"].lower():
            flash("The email you typed does not match - nothing was deleted.", "error")
            return redirect(url_for("delete_student", student_id=student_id))
        media = student_media(conn, student_id)
        try:
            purge_student(conn, student_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        discard_student_media(media)
        log_activity("teacher", "delete_student_permanent", f"id={student_id} impact={impact}")
    flash(f"Student {s['name']} permanently deleted.", "success")
    return redirect(url_for("students_list"))


@app.route("/teacher/students/<int:student_id>/block", methods=["POST"])
@teacher_login_required
def block_student(student_id):
    with get_db() as conn:
        row = conn.execute("SELECT is_blocked, name FROM students WHERE id=?", (student_id,)).fetchone()
        if row:
            new_val = 0 if row["is_blocked"] else 1
            conn.execute("UPDATE students SET is_blocked=? WHERE id=?", (new_val, student_id))
            conn.commit()
            log_activity("teacher", "block_toggle", f"{row['name']} -> {new_val}")
            flash("Student blocked." if new_val else "Student unblocked.", "success")
    return redirect(safe_back("students_list"))


@app.route("/teacher/students/<int:student_id>/login-as", methods=["POST"])
@teacher_login_required
def login_as_student(student_id):
    from backend.services import impersonation_service
    with get_db() as conn:
        student = conn.execute("SELECT * FROM students WHERE id=? AND is_verified=1 AND is_archived=0",
                               (student_id,)).fetchone()
    if not student:
        flash("Student not found, archived, or not verified.", "error")
        return redirect(url_for("students_list"))
    if student["is_blocked"]:
        flash("Cannot login as a blocked student.", "error")
        return redirect(url_for("students_list"))
    from backend.security import events
    ip_addr = events.client_ip()          # after ProxyFix; never the raw (spoofable) X-Forwarded-For header
    log_id = impersonation_service.start(student["id"], ip_addr)
    # Brand-new session (no fixation): it is a STUDENT session that merely remembers it is a teacher view.
    # is_teacher is deliberately NOT set, so teacher pages / APIs reject it.
    # start_session gives it its own revocable id (jti) and age/browser stamps; it ends with the browser (no remember).
    from backend.middleware.auth import start_session
    start_session(remember=False)
    events.log_event("impersonation_started", "notice", "teacher opened a read-only view as student id=%s" % student["id"], actor_name="teacher")
    session["student_id"] = student["id"]
    session["student_name"] = student["name"]
    session["student_class"] = student["class_name"]
    session["sv"] = student["session_version"] or 0
    session["impersonating"] = True
    session["impersonation_log_id"] = log_id
    session["impersonation_started"] = datetime.now().isoformat()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO login_history (student_id, login_time, ip_address, via_teacher) VALUES (?,?,?,1)",
            (student["id"], now_ist_iso(), ip_addr)
        )
        conn.commit()
    log_activity("teacher", "impersonate", f"{student['name']} (id={student_id}) log={log_id}")
    flash(f"You are viewing as {student['name']} (read-only). Use 'Exit to Teacher' to go back.", "success")
    return redirect(url_for("student_dashboard"))


@app.route("/teacher/student/<int:student_id>/history")
@teacher_login_required
def student_history(student_id):
    with get_db() as conn:
        student = conn.execute("SELECT * FROM students WHERE id=?", (student_id,)).fetchone()
        if not student:
            abort(404)
        history = conn.execute(
            "SELECT * FROM login_history WHERE student_id=? ORDER BY login_time DESC", (student_id,)
        ).fetchall()
        results = conn.execute(
            """SELECT results.*, tests.title AS test_title FROM results
               JOIN tests ON tests.id = results.test_id
               WHERE results.student_id=? ORDER BY results.submitted_at DESC""",
            (student_id,)
        ).fetchall()
    return render_template("teacher/student_history.html", student=student, history=history, results=results)


@app.route("/teacher/students/export")
@teacher_login_required
def export_students():
    with get_db() as conn:
        rows = conn.execute(
            """SELECT id, name, class_name, roll, email, mobile, is_verified, is_blocked, registered_at
               FROM students WHERE email!='system:teacher-chat' ORDER BY class_name, name"""
        ).fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id", "name", "class", "roll", "email", "mobile", "verified", "blocked", "registered_at"])
    for r in rows:
        writer.writerow([csv_safe(v) for v in (r["id"], r["name"], r["class_name"], r["roll"], r["email"],
                                               r["mobile"], r["is_verified"], r["is_blocked"], r["registered_at"])])
    log_activity("teacher", "export_students", f"count={len(rows)}")
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=students_export.csv"}
    )
