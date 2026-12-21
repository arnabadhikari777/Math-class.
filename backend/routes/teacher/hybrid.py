# -*- coding: utf-8 -*-
"""Hybrid Question Maker inside the Teacher area.  URL prefix: /teacher/hybrid

    /launch                  same-tab redirect to Hybrid Question Maker with a signed, 60-second, single-use token (no second login)
    /bank                    "Hybrid Question Bank": browse, search, edit, delete, attach images, pick questions, add them to a test.
                             The same picker (templates/teacher/partials/hybrid_question_picker.html) is embedded in the Question
                             Workspace of every draft test, so the teacher never has to leave the draft to import Hybrid questions.
    /launch-token  (POST)    a fresh launch token for the bank page (it signs in to the Hybrid API from the browser)
    /images        (GET)     the teacher's Image Library (existing bank_images) for "Image Required" questions
    /images/upload (POST)    uploads through the EXISTING image service (Cloudinary + bank_images), not a second system
    /import/<test_id> (POST) copies the selected Hybrid questions into My Questions (duplicate-protected) and then into the chosen
                             DRAFT test with the existing question_library.import_into_test(): same tables, same duplicate rules,
                             same Draft/Publish rules, same take-test code.

Unpredictable Class holds no MongoDB connection and no AI key: the questions live in Hybrid's database; this module only receives
the questions the teacher picked and re-validates every field before writing.  Teacher session + the site-wide CSRF check
protect every route.
"""
import logging
from functools import wraps
from urllib.parse import quote

from flask import (Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for)

from backend import config
from backend.db import get_db
from backend.services import cloudinary_client as cdn
from backend.services import image_service
from backend.services import publish_service
from backend.services import question_library as qlib
from backend.services.hybrid_sso import make_launch_token
from backend.utils.question_hash import content_hash

log = logging.getLogger(__name__)
bp = Blueprint("hybrid", __name__, url_prefix="/teacher/hybrid")

MAX_IMPORT_AT_ONCE = 200
MAX_TEXT = 4000
MAX_OPTION = 1000
IMAGE_LIST_LIMIT = 400
NOT_CONFIGURED = "Hybrid Question Maker is not set up yet (see the HYBRID_* settings in .env)."


def teacher_page(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("is_teacher"):
            flash("Teacher login is required.", "error")
            return redirect(url_for("teacher_login"))
        if session.get("impersonating"):
            abort(403)
        return f(*args, **kwargs)
    return wrapper


def teacher_json(f):
    """Same rule as teacher_page, but answers JSON (these routes are called by JavaScript)."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("is_teacher") or session.get("impersonating"):
            return jsonify({"ok": False, "error": "Teacher login is required."}), 401
        resp = f(*args, **kwargs)
        return resp
    return wrapper


def _no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


# --------------------------------------------------------------------------- sign-in
@bp.route("/launch")
@teacher_page
def launch():
    if not config.HYBRID_ENABLED:
        flash(NOT_CONFIGURED, "error")
        return redirect(url_for("teacher_dashboard"))
    # The token travels in the URL FRAGMENT (#...): browsers never send it to any server, so it cannot end up in access logs
    # or Referer headers. Hybrid reads it with JavaScript, removes it from the address bar and exchanges it for a session.
    back = url_for("hybrid.bank", _external=True)
    target = "%s/#launch=%s&back=%s" % (config.HYBRID_FRONTEND_URL, make_launch_token(), quote(back, safe=""))
    return _no_store(redirect(target))


@bp.route("/launch-token", methods=["POST"])
@teacher_json
def launch_token():
    if not config.HYBRID_ENABLED:
        return jsonify({"ok": False, "error": NOT_CONFIGURED}), 503
    return _no_store(jsonify({"ok": True, "token": make_launch_token(), "api_url": config.HYBRID_API_URL}))


# --------------------------------------------------------------------------- the bank page
def _draft_tests(conn):
    rows = conn.execute("SELECT id, title, class_name, subject, status FROM tests ORDER BY id DESC LIMIT 200").fetchall()
    return [r for r in rows if publish_service.is_editable(r)]


def picker_context(conn, with_tests=False):
    """Everything the shared Hybrid picker partial needs (used by the bank page AND the Question Workspace)."""
    return {
        "enabled": config.HYBRID_ENABLED, "api_url": config.HYBRID_API_URL, "frontend_url": config.HYBRID_FRONTEND_URL,
        "tests": _draft_tests(conn) if (with_tests and config.HYBRID_ENABLED) else [],
        "categories": conn.execute("SELECT id, name FROM bank_categories ORDER BY name").fetchall(),
        "cloudinary_ready": cdn.is_configured(),
    }


@bp.route("/bank")
@teacher_page
def bank():
    with get_db() as conn:
        hybrid = picker_context(conn, with_tests=True)
    return render_template("teacher/hybrid/bank.html", hybrid=hybrid, fixed_test=None)


# --------------------------------------------------------------------------- image library (existing system)
@bp.route("/images")
@teacher_json
def images():
    cat = request.args.get("category", type=int)
    sql = ("SELECT i.id, i.url, i.category_id, c.name AS category_name FROM bank_images i "
           "JOIN bank_categories c ON c.id = i.category_id")
    args = []
    if cat:
        sql += " WHERE i.category_id=?"
        args.append(cat)
    with get_db() as conn:
        rows = conn.execute(sql + " ORDER BY i.id DESC LIMIT ?", (*args, IMAGE_LIST_LIMIT)).fetchall()
    return _no_store(jsonify({"ok": True, "images": [
        {"id": r["id"], "url": r["url"], "thumb": cdn.thumb_url(r["url"], 240), "category_id": r["category_id"], "category": r["category_name"]}
        for r in rows]}))


@bp.route("/images/upload", methods=["POST"])
@teacher_json
def image_upload():
    """Teacher uploads the missing picture for an "Image Required" question - through the same image service the
    Image Library uses (validation, Cloudinary, bank_images row, orphan clean-up)."""
    cat_name = (request.form.get("category_name") or "").strip()[:60]
    cid = request.form.get("category_id", type=int)
    f = request.files.get("image")
    if f is None or not f.filename:
        return jsonify({"ok": False, "error": "Choose an image first."}), 400
    with get_db() as conn:
        row = conn.execute("SELECT * FROM bank_categories WHERE id=?", (cid,)).fetchone() if cid else None
    if row is not None:
        category = {"id": row["id"], "name": row["name"]}
    elif cat_name:
        category = {"id": None, "name": cat_name}
    else:
        return jsonify({"ok": False, "error": "Select an image category (or type a new category name)."}), 400
    data = f.read(cdn.max_bytes() + 1)
    try:
        info = image_service.upload_and_register(f.filename, data, category)
    except image_service.ImageError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "image": {"id": info["id"], "url": info["url"], "thumb": cdn.thumb_url(info["url"], 240),
                                           "category_id": info["category_id"], "category": info["category_name"]}})


# --------------------------------------------------------------------------- import into a test
def _clean(q):
    """Validate ONE question received from the browser. -> (data dict, None) or (None, reason). Nothing is trusted."""
    if not isinstance(q, dict):
        return None, "The question is not valid."
    text = q.get("question_text")
    opts = q.get("options")
    if not isinstance(text, str) or not isinstance(opts, dict):
        return None, "The question is incomplete."
    text = text.strip()
    if not text and not isinstance(q.get("image"), dict):
        return None, "The question has no text."
    if len(text) > MAX_TEXT:
        return None, "The question text is too long."
    out = {"question_text": text}
    for k in "ABCD":
        v = opts.get(k)
        if not isinstance(v, str) or not v.strip():
            return None, "Option %s is empty." % k
        if len(v.strip()) > MAX_OPTION:
            return None, "Option %s is too long." % k
        out["option_" + k.lower()] = v.strip()
    ans = q.get("correct_option")
    if not isinstance(ans, str) or ans.strip().upper() not in ("A", "B", "C", "D"):
        return None, "The correct answer is not set."
    out["correct_option"] = ans.strip().upper()
    img = q.get("image")
    out["image_id"] = None
    if isinstance(img, dict):
        iid = img.get("id")
        if isinstance(iid, bool) or not isinstance(iid, int) or iid < 1:
            return None, "The attached image is not valid."
        out["image_id"] = iid
    if q.get("requires_image") is True and out["image_id"] is None:
        return None, "Image Required: attach the image first."
    return out, None


@bp.route("/import/<int:test_id>", methods=["POST"])
@teacher_json
def import_to_test(test_id):
    body = request.get_json(silent=True)
    items = body.get("questions") if isinstance(body, dict) else None
    if not isinstance(items, list) or not items:
        return jsonify({"ok": False, "error": "No questions were sent."}), 400
    if len(items) > MAX_IMPORT_AT_ONCE:
        return jsonify({"ok": False, "error": "You can add up to %d questions at a time." % MAX_IMPORT_AT_ONCE}), 400
    marks = body.get("marks", 1)
    marks = marks if isinstance(marks, int) and not isinstance(marks, bool) and 1 <= marks <= 100 else 1
    with get_db() as conn:
        test = conn.execute("SELECT * FROM tests WHERE id=?", (test_id,)).fetchone()
        if test is None:
            return jsonify({"ok": False, "error": "The test was not found."}), 404
        if not publish_service.is_editable(test):
            return jsonify({"ok": False, "error": qlib.PUBLISHED_MESSAGE}), 409
        results, bank_ids, order = [], [], []
        now = qlib._now()
        conn.execute("BEGIN IMMEDIATE")
        try:
            for q in items:
                hid = q.get("id") if isinstance(q, dict) and isinstance(q.get("id"), str) else None
                data, why = _clean(q)
                if data is None:
                    results.append({"id": hid, "status": "rejected", "reason": why})
                    continue
                if data["image_id"] and conn.execute("SELECT 1 FROM bank_images WHERE id=?", (data["image_id"],)).fetchone() is None:
                    results.append({"id": hid, "status": "rejected", "reason": "The attached image is not in the Image Library."})
                    continue
                h = content_hash(data["question_text"], data["option_a"], data["option_b"], data["option_c"], data["option_d"],
                                 data["correct_option"], data["image_id"])
                bank_id = qlib.find_bank_duplicate(conn, h)
                if bank_id is None:   # same duplicate rule as My Questions
                    bank_id = conn.execute(
                        """INSERT INTO bank_questions (question_text, image_id, option_a, option_b, option_c, option_d,
                           correct_option, created_at, updated_at, content_hash) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (data["question_text"], data["image_id"], data["option_a"], data["option_b"], data["option_c"],
                         data["option_d"], data["correct_option"], now, now, h)).lastrowid
                if bank_id in bank_ids:
                    results.append({"id": hid, "status": "skipped", "reason": "Selected twice (duplicate)."})
                    continue
                bank_ids.append(bank_id)
                order.append((hid, bank_id))
            res = qlib.import_into_test(conn, test, bank_ids, marks, {}) if bank_ids else {"added": 0, "skipped": []}
            conn.commit()
        except Exception:
            conn.rollback()
            log.exception("hybrid import failed")
            return jsonify({"ok": False, "error": "The questions could not be added. Nothing was changed."}), 500
    skipped = {s["id"]: s["reason"] for s in res["skipped"]}
    for hid, bank_id in order:
        if bank_id in skipped:
            results.append({"id": hid, "status": "skipped", "reason": skipped[bank_id]})
        else:
            results.append({"id": hid, "status": "added"})
    return jsonify({"ok": True, "added": res["added"], "skipped": len([r for r in results if r["status"] == "skipped"]),
                    "rejected": len([r for r in results if r["status"] == "rejected"]), "results": results,
                    "test": {"id": test["id"], "title": test["title"]}})
