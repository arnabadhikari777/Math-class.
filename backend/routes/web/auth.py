# -*- coding: utf-8 -*-
"""Login, logout, registration, OTP verification and password reset (students + teacher)."""

import hashlib
import sqlite3
from datetime import datetime

from flask import flash, redirect, render_template, request, session, url_for

from backend.config import EMAIL_RE, EMAIL_SENDER_NAME, RESET_COOLDOWN_SECONDS, RESET_EMAIL_PER_HOUR, SITE_NAME
from backend.core import app
from backend.db.connection import get_db
from backend.middleware.auth import revoke_current_session, start_session
from backend.middleware.rate_limit import _bucket_ok, rate_limit
from backend.security import events, throttle
from backend.security.passwords import dummy_verify, hash_password, needs_rehash, verify_password
from backend.services.activity_service import log_activity
from backend.services.email_service import _send_email_async
from backend.services.otp_service import create_and_send_otp, verify_otp_code
from backend.services import consent
from backend.services.teacher_auth_service import check_teacher_credentials, credential_fingerprint
from backend.utils.validators import normalize_mobile, validate_password_strength
from backend.utils.timeutil import now_ist_iso
from backend.utils.usernames import assign_username, check_custom
from backend.utils.timeutil import now_ist_iso


REGISTRATION_HOLD_MINUTES = 30      # how long a half-finished registration is protected from being overwritten by another browser


def _minutes_since(iso_value):
    """Minutes between a stored timestamp and now. Works for zone-aware (IST) and legacy zone-less values; None if unreadable."""
    from backend.utils.timeutil import now_ist
    try:
        then = datetime.fromisoformat(str(iso_value))
    except (TypeError, ValueError):
        return None
    now = now_ist()
    if then.tzinfo is None:
        now = now.replace(tzinfo=None)
    return (now - then).total_seconds() / 60.0


def _pending_hold_minutes_left(registered_at):
    """Minutes (rounded up) still left in the protection window of a half-finished registration, 0 when it has ended."""
    minutes = _minutes_since(registered_at)
    if minutes is None or minutes < 0:
        return 0
    left = int(REGISTRATION_HOLD_MINUTES - minutes) + 1
    return left if 0 < left <= REGISTRATION_HOLD_MINUTES else 0


@app.route("/register", methods=["GET", "POST"])
@rate_limit("register", 10, 3600)
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        class_name_raw = request.form.get("class_name", "").strip()
        roll = request.form.get("roll", "").strip()
        email = request.form.get("email", "").strip().lower()
        mobile = normalize_mobile(request.form.get("mobile", ""))
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        if not name or not class_name_raw or not email or not password:
            flash("Please fill all required fields.", "error")
            return redirect(url_for("register"))
        if request.form.get("accept_terms") != "1":
            flash("Please accept the Terms and Conditions to register.", "error")
            return redirect(url_for("register"))
        from backend.services import teacher_identity
        name_err = teacher_identity.student_name_error(name)
        if name_err:
            flash(name_err, "error")
            return redirect(url_for("register"))
        from backend.utils.classes import require_class
        try:
            class_name = require_class(class_name_raw, allow_empty=False)
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("register"))
        if not EMAIL_RE.match(email):
            flash("Please enter a valid email address.", "error")
            return redirect(url_for("register"))
        if not mobile or len(mobile) < 10:
            flash("A valid 10-digit mobile number is mandatory.", "error")
            return redirect(url_for("register"))
        if password != confirm_password:
            flash("Passwords do not match.", "error")
            return redirect(url_for("register"))
        pw_err = validate_password_strength(password)
        if pw_err:
            flash(pw_err, "error")
            return redirect(url_for("register"))
        username, uname_err = check_custom(request.form.get("username", ""))
        if uname_err:
            flash(uname_err, "error")
            return redirect(url_for("register"))
        with get_db() as conn:
            existing = conn.execute("SELECT * FROM students WHERE email=?", (email,)).fetchone()
            if existing and existing["is_verified"] == 1:
                flash("An account with this email already exists. Please log in.", "error")
                return redirect(url_for("login"))
            if existing and existing["is_verified"] == 0 and session.get("pending_email") != email:
                # Somebody ELSE is half-way through registering this address. Letting a stranger overwrite the pending
                # password / name would let them take the account once the real owner types the e-mailed OTP.
                held = _pending_hold_minutes_left(existing["registered_at"])
                if held:
                    events.log_event("registration_overwrite_blocked", "notice", "pending registration for %s" % email)
                    flash("A registration for this email is already waiting for verification. Please verify it with the OTP "
                          "that was e-mailed, use 'Log in' to get a new OTP, or try again in about %d minute(s)." % held, "error")
                    return redirect(url_for("register"))
            password_hash = hash_password(password)
            try:
                if existing and existing["is_verified"] == 0:
                    conn.execute(
                        """UPDATE students SET name=?, class_name=?, roll=?, mobile=?, password_hash=?, registered_at=?
                           WHERE email=?""",
                        (name, class_name, roll, mobile, password_hash, now_ist_iso(), email)
                    )
                else:
                    cur = conn.execute(
                        """INSERT INTO students
                           (name, class_name, roll, email, mobile, password_hash, is_verified, registered_at)
                           VALUES (?,?,?,?,?,?,0,?)""",
                        (name, class_name, roll, email, mobile, password_hash, now_ist_iso())
                    )
                    student_id = cur.lastrowid
                if existing:
                    student_id = existing["id"]
                if username:     # the student chose it: never swap in a different one
                    conn.execute("UPDATE students SET username=? WHERE id=?", (username, student_id))
                else:
                    assign_username(conn, student_id, name)    # no-op when it already has one
                consent.record(conn, student_id, "terms", True)    # version + time of acceptance
                conn.commit()
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                flash("That username is already taken. Please choose another." if "username" in str(exc).lower()
                      else "Could not create the account. Please try again.", "error")
                return redirect(url_for("register"))
        session["pending_email"] = email
        ok, msg, _ = create_and_send_otp(email, purpose="registration")
        flash(msg, "success" if ok else "error")
        return redirect(url_for("verify_otp"))
    return render_template("auth/register.html")


@app.route("/verify-otp", methods=["GET", "POST"])
@rate_limit("verify_otp", 10, 600)
def verify_otp():
    email = session.get("pending_email")
    if not email:
        flash("Please complete registration first.", "error")
        return redirect(url_for("register"))
    if request.method == "POST":
        entered_code = request.form.get("otp_code", "")
        ok, msg = verify_otp_code(email, entered_code, purpose="registration")
        if ok:
            with get_db() as conn:
                conn.execute("UPDATE students SET is_verified=1 WHERE email=?", (email,))
                conn.commit()
            session.pop("pending_email", None)
            flash("Account verified! You can now log in.", "success")
            return redirect(url_for("login"))
        flash(msg, "error")
        return redirect(url_for("verify_otp"))
    return render_template("auth/verify_otp.html", email=email)


@app.route("/resend-otp", methods=["POST"])
@rate_limit("resend_otp", 5, 3600)
def resend_otp():
    email = session.get("pending_email")
    if not email:
        return redirect(url_for("register"))
    ok, msg, _ = create_and_send_otp(email, purpose="registration")
    flash(msg, "success" if ok else "error")
    return redirect(url_for("verify_otp"))


# Forgot password (email OTP only)
RESET_GENERIC_MSG = ("If an account exists for this email, an OTP has been sent. "
                     "Check your inbox and spam folder.")


def _request_password_reset(email):
    """Rate-limit per email (counted even for unknown emails, so limits and
    messages look identical for everyone), then send an OTP only when a
    verified, unblocked account exists. Returns (allowed, message)."""
    h = hashlib.sha256(email.encode("utf-8")).hexdigest()[:32]
    if not _bucket_ok(f"forgot_cd:{h}", 1, RESET_COOLDOWN_SECONDS):
        return False, f"Please wait {RESET_COOLDOWN_SECONDS} seconds before requesting another OTP."
    if not _bucket_ok(f"forgot_hr:{h}", RESET_EMAIL_PER_HOUR, 3600):
        return False, "Too many OTP requests for this email. Please try again after an hour."
    with get_db() as conn:
        student = conn.execute(
            "SELECT is_verified, is_blocked FROM students WHERE email=?", (email,)
        ).fetchone()
    events.log_event("password_reset_requested", "info", "reset OTP requested for %s" % email)
    if student and student["is_verified"] == 1 and not student["is_blocked"]:
        create_and_send_otp(email, purpose="password_reset", background=True, cooldown=False)
    return True, RESET_GENERIC_MSG


@app.route("/forgot-password", methods=["GET", "POST"])
@rate_limit("forgot_ip", 10, 3600)
def forgot_password():
    if session.get("student_id") and not session.get("is_teacher"):
        return redirect(url_for("student_dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not EMAIL_RE.match(email):
            flash("Please enter a valid email address.", "error")
            return redirect(url_for("forgot_password"))
        ok, msg = _request_password_reset(email)
        flash(msg, "success" if ok else "error")
        session["reset_email"] = email
        return redirect(url_for("reset_password"))
    return render_template("auth/forgot_password.html", email=session.get("reset_email", ""))


@app.route("/forgot-password/resend", methods=["POST"])
@rate_limit("forgot_ip", 10, 3600)
def forgot_password_resend():
    email = (session.get("reset_email") or request.form.get("email", "")).strip().lower()
    if not EMAIL_RE.match(email):
        return redirect(url_for("forgot_password"))
    ok, msg = _request_password_reset(email)
    flash(msg, "success" if ok else "error")
    session["reset_email"] = email
    return redirect(url_for("reset_password"))


@app.route("/reset-password", methods=["GET", "POST"])
@rate_limit("reset_pw", 15, 600)
def reset_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        otp = request.form.get("otp_code", "").strip()
        new_pw = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not EMAIL_RE.match(email) or not otp or not new_pw:
            flash("Please fill all fields.", "error")
            return redirect(url_for("reset_password"))
        # Check the password first so a typo never burns a valid OTP
        if new_pw != confirm:
            flash("Passwords do not match.", "error")
            return redirect(url_for("reset_password"))
        pw_err = validate_password_strength(new_pw)
        if pw_err:
            flash(pw_err, "error")
            return redirect(url_for("reset_password"))

        ok, msg = verify_otp_code(email, otp, purpose="password_reset", generic=True)
        if not ok:
            events.log_event("password_reset_otp_failed", "notice", "wrong or expired reset OTP")
            throttle.hit("sec_strike:%s" % events.client_ip())
            flash(msg, "error")
            return redirect(url_for("reset_password"))

        with get_db() as conn:
            student = conn.execute(
                "SELECT id, name FROM students WHERE email=? AND is_verified=1 AND is_blocked=0",
                (email,)
            ).fetchone()
            if student is None:
                flash("Invalid or expired OTP. Please request a new one.", "error")
                return redirect(url_for("reset_password"))
            conn.execute(
                """UPDATE students SET password_hash=?,
                       session_version=COALESCE(session_version,0)+1
                   WHERE id=?""",
                (hash_password(new_pw), student["id"])
            )
            conn.execute(
                "UPDATE otp_codes SET is_used=1 WHERE email=? AND purpose='password_reset'",
                (email,)
            )
            conn.commit()
        session.pop("reset_email", None)
        throttle.clear_account_failures("student", email)           # a successful reset is also the safe way out of a lockout
        with get_db() as conn:
            uname = conn.execute("SELECT username FROM students WHERE id=?", (student["id"],)).fetchone()
        if uname and uname[0]:
            throttle.clear_account_failures("student", uname[0])
        events.log_event("password_reset_completed", "notice", "student id=%s reset the password with an e-mail OTP" % student["id"])
        log_activity("student", "password_reset", f"{student['name']} (id={student['id']})")
        _send_email_async(
            email, f"Your password was changed - {SITE_NAME}",
            f"Hello {student['name']},\n\nThe password of your {SITE_NAME} account was just "
            f"changed using an email OTP, and you were logged out from all devices.\n\n"
            f"If this was not you, contact Sir immediately.\n\nBest regards,\n{EMAIL_SENDER_NAME}\n"
        )
        flash("Password changed successfully. You were logged out from all devices — "
              "please log in with your new password.", "success")
        return redirect(url_for("login"))
    return render_template("auth/reset_password.html", email=session.get("reset_email", ""))


@app.route("/login", methods=["GET", "POST"])
@rate_limit("login", 10, 600)
def login():
    # Already logged in → go to dashboard (persistent session)
    if session.get("student_id") and not session.get("is_teacher"):
        return redirect(url_for("student_dashboard"))
    if request.method == "POST":
        ident = (request.form.get("identifier") or request.form.get("email") or "").strip()[:254]
        password = request.form.get("password", "")[:1024]
        ip_addr = events.client_ip()
        acct_key = ident.lstrip("@").strip().lower()
        locked, wait, why = throttle.lockout_status("student", acct_key, ip_addr)
        if locked:
            events.log_event("login_locked", "warning", "login refused while locked (%s), identifier=%s" % (why, ident[:60]))
            flash("Too many failed login attempts. Please wait about %d minute(s), or use 'Forgot password' to reset it."
                  % max(1, (wait + 59) // 60), "error")
            return redirect(url_for("login"))
        with get_db() as conn:
            if "@" in ident.lstrip("@"):     # an email address (usernames never contain "@")
                student = conn.execute("SELECT * FROM students WHERE email=?", (ident.lower(),)).fetchone()
            else:                # a username; a leading "@" typed by habit is ignored, nothing is stored with it
                uname = ident.lstrip("@").strip()
                student = (conn.execute("SELECT * FROM students WHERE username=? COLLATE NOCASE", (uname,)).fetchone()
                           if uname else None)
        if student is None:
            dummy_verify(password)           # same work as a real check: response time never reveals whether the account exists
            good = False
        else:
            good = verify_password(student["password_hash"], password)
        if not good:
            throttle.record_login_failure("student", acct_key, ip_addr)
            left = throttle.cfg()["login_fail_account"] - throttle.failures_for_account("student", acct_key)
            events.log_event("login_failed", "notice", "wrong credentials, identifier=%s" % ident[:60])
            if left <= 0:
                events.log_event("account_locked", "warning", "temporary lockout after repeated failures, identifier=%s" % ident[:60])
            flash("Incorrect email, username or password.", "error")
            return redirect(url_for("login"))
        throttle.clear_account_failures("student", acct_key)
        email = student["email"]
        if student["is_blocked"]:
            flash("Your account has been blocked. Contact Sir.", "error")
            return redirect(url_for("login"))
        if student["is_archived"]:
            flash("This account is archived. Contact Sir to have it restored.", "error")
            return redirect(url_for("login"))
        if student["is_verified"] == 0:
            session["pending_email"] = email
            ok, msg, _ = create_and_send_otp(email, purpose="registration")
            flash(
                "Account not verified. " + msg,
                "success" if ok else "error"
            )
            return redirect(url_for("verify_otp"))

        # Fresh session on every login (prevents session fixation): nothing from the
        # anonymous / previous session - including any teacher flag - survives.
        start_session(remember=_remember())
        session["student_id"] = student["id"]
        session["student_name"] = student["name"]
        session["student_class"] = student["class_name"]
        try:                                   # profile picture in the header survives logout/login
            if "profile_image_url" in student.keys() and student["profile_image_url"]:
                session["student_avatar"] = student["profile_image_url"]
        except (AttributeError, IndexError):
            pass
        session["sv"] = student["session_version"] or 0
        with get_db() as conn:
            _check_suspicious_login(conn, student["id"], ip_addr)
            if needs_rehash(student["password_hash"]):        # old scrypt hash -> Argon2id, only after a CORRECT password
                conn.execute("UPDATE students SET password_hash=? WHERE id=?", (hash_password(password), student["id"]))
            conn.execute(
                "INSERT INTO login_history (student_id, login_time, ip_address, via_teacher) VALUES (?,?,?,0)",
                (student["id"], now_ist_iso(), ip_addr)
            )
            conn.commit()
        flash(f"Welcome back, {student['name']}!", "success")
        return redirect(url_for("student_dashboard"))
    return render_template("auth/login.html")


def _check_suspicious_login(conn, student_id, ip_addr):
    """Flags a login that looks like a stolen password: an address this student never used before while the account
    already has history, or three different addresses within ten minutes. Only records an event; never blocks."""
    try:
        rows = conn.execute("SELECT ip_address, login_time FROM login_history WHERE student_id=? AND via_teacher=0 "
                            "ORDER BY id DESC LIMIT 30", (student_id,)).fetchall()
        known = {r["ip_address"] for r in rows}
        if rows and ip_addr not in known:
            events.log_event("login_new_ip", "notice", "student id=%s signed in from an address not seen in the last %d logins"
                             % (student_id, len(rows)))
        recent = set()
        for r in rows[:6]:
            age = _minutes_since(r["login_time"])
            if age is not None and 0 <= age <= 10:
                recent.add(r["ip_address"])
        recent.add(ip_addr)
        if len(recent) >= 3:
            events.log_event("suspicious_login", "warning", "student id=%s signed in from %d different addresses within 10 minutes"
                             % (student_id, len(recent)))
    except Exception:
        pass


def _remember():
    """'Keep me signed in' checkbox. An old login page without the checkbox keeps the previous behaviour (stay signed in)."""
    if request.form.get("remember_form") != "1":
        return True
    return request.form.get("remember") == "1"


@app.route("/logout", methods=["GET", "POST"])
def logout():
    """POST-only state change (CSRF-protected). A GET (old bookmark / link prefetch) changes nothing."""
    if request.method != "POST":
        return redirect(url_for("student_dashboard") if session.get("student_id") else url_for("index"))
    if session.get("impersonating"):
        return end_impersonation_response()
    revoke_current_session()
    session.clear()
    flash("Logged out successfully.", "success")
    return redirect(url_for("index"))


def end_impersonation_response():
    """Teacher leaves 'view as student': audit row closed, session rebuilt from scratch as teacher."""
    from backend.services import impersonation_service
    impersonation_service.end(session.get("impersonation_log_id"), "exit")
    revoke_current_session()                      # the read-only student view can never be replayed
    start_session(remember=True)
    session["is_teacher"] = True
    session["tsv"] = credential_fingerprint()
    flash("Returned to teacher session.", "success")
    return redirect(url_for("teacher_dashboard"))


@app.route("/teacher/login", methods=["GET", "POST"])
@rate_limit("teacher_login", 5, 600)
def teacher_login():
    if session.get("is_teacher") and not session.get("student_id"):
        return redirect(url_for("teacher_dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "")[:120]
        password = request.form.get("password", "")[:1024]
        ip_addr = events.client_ip()
        acct = "%s|%s" % (username.strip().lower(), (credential_fingerprint() or "")[:8])   # new credentials = fresh counter
        locked, wait, why = throttle.lockout_status("teacher", acct, ip_addr)
        if locked:
            events.log_event("teacher_login_locked", "warning", "teacher login refused while locked (%s)" % why)
            flash("Too many failed attempts. Please wait about %d minute(s) and try again." % max(1, (wait + 59) // 60), "error")
            return redirect(url_for("teacher_login"))
        if check_teacher_credentials(username, password):
            before = throttle.failures_for_account("teacher", acct)
            throttle.clear_account_failures("teacher", acct)
            known = _known_teacher_ips()
            start_session(remember=_remember())
            session["is_teacher"] = True
            session["tsv"] = credential_fingerprint()
            if before >= max(3, throttle.cfg()["teacher_fail"] - 2):
                events.log_event("teacher_login_after_failures", "critical",
                                 "teacher signed in after %d failed attempts (possible brute force that succeeded)" % before)
            elif known and ip_addr not in known:
                events.log_event("teacher_login_new_ip", "warning", "teacher signed in from an address not used before")
            else:
                events.log_event("teacher_login", "info", "teacher signed in")
            log_activity("teacher", "login", "Teacher logged in")
            flash("Welcome, Sir!", "success")
            return redirect(url_for("teacher_dashboard"))
        throttle.record_login_failure("teacher", acct, ip_addr)
        events.log_event("teacher_login_failed", "warning", "wrong teacher credentials")
        flash("Invalid credentials.", "error")
        return redirect(url_for("teacher_login"))
    return render_template("auth/teacher_login.html")


def _known_teacher_ips():
    try:
        with get_db() as conn:
            return {r[0] for r in conn.execute("SELECT DISTINCT ip FROM security_events WHERE kind IN "
                                               "('teacher_login','teacher_login_new_ip') LIMIT 50").fetchall()}
    except Exception:
        return set()


@app.route("/teacher/logout", methods=["GET", "POST"])
def teacher_logout():
    if request.method != "POST":
        return redirect(url_for("teacher_dashboard") if session.get("is_teacher") else url_for("index"))
    revoke_current_session()
    session.clear()
    return redirect(url_for("index"))
