# -*- coding: utf-8 -*-
"""Student profile editing rules (one place, used by the student AND the teacher routes).

Students may change only: mobile number, bio, profile picture - and only while the teacher has editing switched on.
A student can never change a name. The teacher can change everything. Every check lives here on the server;
hiding a button in the page is never the protection.
"""
import re
from datetime import datetime

from backend.db.connection import get_db
from backend.services import image_service, image_store
from backend.utils.timeutil import now_ist

BIO_MAX = 300
MAX_AVATAR_BYTES = 10 * 1024 * 1024
AVATAR_KINDS = {"jpeg", "png", "webp"}
AVATAR_CATEGORY = "avatars"

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ProfileError(Exception):
    """A message that is safe to show to the person who made the request."""


def _now():
    return now_ist().isoformat(sep=" ", timespec="seconds")


# ------------------------------------------------------------------ field validation
def clean_bio(raw):
    text = _CONTROL.sub("", str(raw or "")).replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) > BIO_MAX:
        raise ProfileError("Bio is too long (max %d characters)." % BIO_MAX)
    return text or None


def clean_mobile(raw):
    """Empty -> None. Otherwise exactly 10 digits (spaces, +91, dashes are tolerated and removed)."""
    raw = str(raw or "").strip()
    if not raw:
        return None
    if re.search(r"[A-Za-z]", raw):
        raise ProfileError("Mobile number can contain digits only.")
    digits = "".join(c for c in raw if c.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ProfileError("Enter a valid 10-digit mobile number.")
    return digits


# ------------------------------------------------------------------ permission
def editing_enabled(conn, student_id):
    row = conn.execute("SELECT profile_edit_enabled FROM students WHERE id=?", (student_id,)).fetchone()
    return bool(row) and (row["profile_edit_enabled"] is None or int(row["profile_edit_enabled"]) == 1)


def set_editing_enabled(conn, student_id, enabled):
    cur = conn.execute("UPDATE students SET profile_edit_enabled=? WHERE id=?", (1 if enabled else 0, student_id))
    return cur.rowcount == 1


# ------------------------------------------------------------------ audit
def audit(conn, actor_type, actor_label, action, target_student_id, detail="", ip=None):
    """Never put a password or hash in ``detail``."""
    conn.execute(
        "INSERT INTO audit_log (actor_type, actor_label, action, target_student_id, detail, ip_address, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (actor_type, actor_label or "", action, target_student_id, (detail or "")[:500], ip, _now()))


# ------------------------------------------------------------------ text fields
def update_student_fields(conn, student_id, mobile, bio):
    """Used by the student route (after the permission check) and by the teacher route."""
    conn.execute("UPDATE students SET mobile=?, bio=?, profile_updated_at=? WHERE id=?",
                 (mobile, bio, _now(), student_id))


# ------------------------------------------------------------------ picture
def save_avatar(student_id, filename, data):
    """Validate -> Cloudinary -> save row -> only then remove the previous picture. Returns the new URL.

    A failure at any step leaves the old picture untouched and never leaves an orphan on Cloudinary."""
    image_store.validate(filename, data, limit=MAX_AVATAR_BYTES, kinds=AVATAR_KINDS)
    img = image_store.upload(filename, data, AVATAR_CATEGORY, limit=MAX_AVATAR_BYTES, kinds=AVATAR_KINDS)
    try:
        with get_db() as conn:
            old = conn.execute("SELECT profile_image_public_id AS p FROM students WHERE id=?",
                               (student_id,)).fetchone()
            conn.execute("UPDATE students SET profile_image_url=?, profile_image_public_id=?, profile_updated_at=? "
                         "WHERE id=?", (img["url"], img["public_id"], _now(), student_id))
            conn.commit()
    except Exception:
        image_service.discard_orphan(img["public_id"], "avatar saved to Cloudinary but database update failed")
        raise ProfileError("The picture could not be saved. Please try again.")
    if old and old["p"] and old["p"] != img["public_id"]:
        image_service.discard_orphan(old["p"], "replaced profile picture")      # deletes, or queues for retry
    return img["url"]


def remove_avatar(student_id):
    with get_db() as conn:
        old = conn.execute("SELECT profile_image_public_id AS p FROM students WHERE id=?", (student_id,)).fetchone()
        conn.execute("UPDATE students SET profile_image_url=NULL, profile_image_public_id=NULL, profile_updated_at=? "
                     "WHERE id=?", (_now(), student_id))
        conn.commit()
    if old and old["p"]:
        image_service.discard_orphan(old["p"], "profile picture removed")
