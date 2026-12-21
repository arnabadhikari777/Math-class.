# -*- coding: utf-8 -*-
"""Legacy image-library URLs + shared image helpers (code name: qbank).

The old "My Questions" screens (list / create / edit / delete / "Import from My Questions") were removed:
questions are now created manually or imported from Hybrid Question Maker inside the Question Workspace of a
draft test.  The database tables (bank_questions, bank_images, bank_categories) are NOT touched; Hybrid import
still uses bank_questions as its duplicate-safe staging table (see services/question_library.py).

URL prefix: /teacher/bank   (kept so old bookmarks and forms keep working)
    /                            redirects to the Image Library
    /images                      redirects to the Image Library (Test Workspace area)
    /categories/..., /images/upload, /images/<id>/delete   legacy image-library actions

Shared pieces that other pages rely on and that must stay here:
  * the ``cdn_thumb`` template filter and the ``qimg()`` helper (question_image_url)
  * images live on Cloudinary; the database only stores url / public_id / metadata
  * a library image that any bank question or test question uses cannot be deleted
  * CSRF is enforced globally by backend/middleware/security.py; here we only add the teacher check.
"""
from functools import wraps

from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   session, url_for)

from backend.services import cloudinary_client as cdn
from backend.services import settings_service
from backend.services import image_service
from backend.db import get_db

from backend.utils.timeutil import now_ist_iso
bp = Blueprint("qbank", __name__, url_prefix="/teacher/bank")

MAX_FILES_PER_UPLOAD = 10


def teacher_page(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("is_teacher"):
            flash("Teacher login is required.", "error")
            return redirect(url_for("teacher_login"))
        if session.get("impersonating"):
            abort(403)  # a teacher "viewing as a student" must not manage the bank
        return f(*args, **kwargs)
    return wrapper


@bp.app_template_filter("cdn_thumb")
def _cdn_thumb(url, width=320):
    try:                                   # "Data saver" (student setting): smaller pictures, same page
        sid = session.get("student_id")
        if sid and not session.get("is_teacher") and settings_service.for_student(sid)["data_saver"]:
            width = min(int(width), 400)
    except Exception:
        pass
    return cdn.thumb_url(url, width)


def question_image_url(question_id):
    """Jinja global ``qimg(id)``: image URL of a test question, or None. Lets the result pages
    show the picture without changing the SQL in the route files. Never raises."""
    try:
        with get_db() as conn:
            row = conn.execute("SELECT image_url FROM questions WHERE id=?", (question_id,)).fetchone()
        return row[0] if row and row[0] else None
    except Exception:
        return None


def _int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _now():
    return now_ist_iso()


# ------------------------------------------------------------------ helpers
def _categories(conn):
    return conn.execute(
        """SELECT c.id, c.name, COUNT(i.id) AS image_count
           FROM bank_categories c LEFT JOIN bank_images i ON i.category_id = c.id
           GROUP BY c.id ORDER BY c.name COLLATE NOCASE""").fetchall()


# --------------------------------------------------------------- image library
@bp.route("/")
@teacher_page
def home():
    return redirect(url_for("studio.library"))


@bp.route("/images")
@teacher_page
def images():
    """The Image Library has ONE screen now (Test Workspace area -> Image Library).
    This old address stays so bookmarks and the upload/delete forms keep working."""
    cat = _int(request.args.get("category"))
    return redirect(url_for("studio.library", category=cat) if cat else url_for("studio.library"))


@bp.route("/categories/create", methods=["POST"])
@teacher_page
def category_create():
    name = " ".join(request.form.get("name", "").split())[:60]
    if not name:
        flash("Enter a category name.", "error")
        return redirect(url_for("qbank.images"))
    with get_db() as conn:
        if conn.execute("SELECT 1 FROM bank_categories WHERE name=? COLLATE NOCASE", (name,)).fetchone():
            flash("A category with this name already exists.", "error")
            return redirect(url_for("qbank.images"))
        cid = conn.execute("INSERT INTO bank_categories (name, created_at) VALUES (?,?)", (name, _now())).lastrowid
        conn.commit()
    flash("Category created: %s" % name, "success")
    return redirect(url_for("qbank.images", category=cid))


@bp.route("/categories/<int:cid>/delete", methods=["POST"])
@teacher_page
def category_delete(cid):
    with get_db() as conn:
        cat = conn.execute("SELECT * FROM bank_categories WHERE id=?", (cid,)).fetchone()
        if cat is None:
            abort(404)
        n = conn.execute("SELECT COUNT(*) FROM bank_images WHERE category_id=?", (cid,)).fetchone()[0]
        if n:
            flash("This category contains %d image(s). Delete the images or move them to another category first; the category was not deleted." % n, "error")
            return redirect(url_for("qbank.images", category=cid))
        conn.execute("DELETE FROM bank_categories WHERE id=?", (cid,))
        conn.commit()
    flash("Category deleted.", "success")
    return redirect(url_for("qbank.images"))


@bp.route("/images/upload", methods=["POST"])
@teacher_page
def image_upload():
    cid = _int(request.form.get("category_id"))
    with get_db() as conn:
        cat = conn.execute("SELECT * FROM bank_categories WHERE id=?", (cid,)).fetchone() if cid else None
    if cat is None:
        flash("Select a category first (or create a new one if none exists).", "error")
        return redirect(url_for("qbank.images"))
    files = [f for f in request.files.getlist("images") if f and f.filename]
    if not files:
        flash("No images selected.", "error")
        return redirect(url_for("qbank.images", category=cid))
    if len(files) > MAX_FILES_PER_UPLOAD:
        flash("You can upload up to %d images at a time." % MAX_FILES_PER_UPLOAD, "error")
        return redirect(url_for("qbank.images", category=cid))
    done, errors = 0, []
    for f in files:
        data = f.read(cdn.max_bytes() + 1)
        try:
            image_service.upload_and_register(f.filename, data, cat)
            done += 1
        except image_service.ImageError as exc:
            errors.append(str(exc))
            if not cdn.is_configured():
                break
    if done:
        flash("%d image(s) uploaded." % done, "success")
    for e in errors:
        flash(e, "error")
    return redirect(url_for("qbank.images", category=cid))


@bp.route("/images/<int:image_id>/delete", methods=["POST"])
@teacher_page
def image_delete(image_id):
    with get_db() as conn:
        img = conn.execute("SELECT * FROM bank_images WHERE id=?", (image_id,)).fetchone()
    if img is None:
        abort(404)
    state, message = image_service.safe_delete(image_id)
    flash(message, "success" if state == "deleted" else "error")
    return redirect(url_for("qbank.images", category=img["category_id"]))
