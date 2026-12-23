# -*- coding: utf-8 -*-
"""The teacher's public chat identity: display name, picture and name style.

Name and picture live in the reserved teacher row (the same columns students use, so the existing
Cloudinary storage and orphan scan cover them). ``verified`` is never read from any input: only the
reserved row is verified (see chat_service._student).
"""
import unicodedata

from backend.db.connection import get_db
from backend.services import image_service, image_store, teacher_chat

DEFAULT_NAME = "Owner of the App"
DEFAULT_FONT = "classic"
# key -> label. The CSS for each key is in static/css/teacher-identity.css; nothing else is ever accepted.
FONTS = {"classic": "Classic", "elegant": "Elegant serif", "rounded": "Rounded",
         "signature": "Signature", "modern": "Modern"}
NAME_MIN, NAME_MAX = 2, 40
MAX_AVATAR_BYTES = 5 * 1024 * 1024
AVATAR_KINDS = {"jpeg", "png", "webp"}
AVATAR_CATEGORY = "chat-owner"
# Characters that could be used to draw a fake badge next to a name.
BADGE_LOOKALIKES = "\u2611\u2705\u2713\u2714\U0001F5F8\U0001F5F9"


class IdentityError(Exception):
    pass


def strip_badge_chars(name):
    return "".join(c for c in (name or "") if c not in BADGE_LOOKALIKES).strip() or "Student"


def clean_name(raw):
    name = " ".join(unicodedata.normalize("NFC", raw or "").split())
    if not NAME_MIN <= len(name) <= NAME_MAX:
        raise IdentityError("The display name must be %d to %d characters." % (NAME_MIN, NAME_MAX))
    for c in name:
        # ZWNJ / ZWJ are needed to write Bengali; every other control / direction-override character is refused.
        if (unicodedata.category(c).startswith("C") and c not in "\u200c\u200d") or c in "<>" or c in BADGE_LOOKALIKES:
            raise IdentityError("The display name contains a character that is not allowed.")
    if not any(c.isalnum() for c in name):
        raise IdentityError("The display name needs at least one letter or number.")
    return name


def _fold(name):
    return "".join(c for c in unicodedata.normalize("NFKC", name or "").casefold()
                   if unicodedata.category(c)[0] in "LMN")


def student_name_error(name):
    """Message when a STUDENT may not use this name (it would imitate the teacher), else None."""
    if any(c in BADGE_LOOKALIKES for c in name or ""):
        return "Names cannot contain check-mark symbols."
    reserved = {_fold(DEFAULT_NAME), _fold(current()["name"])}
    if _fold(name) in reserved:
        return "This name is reserved. Please use your own name."
    return None


def current():
    """What students see now. Read-only: works before the teacher has ever opened chat."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT s.name, s.profile_image_url, t.name_font FROM students s "
            "LEFT JOIN teacher_chat_identity t ON t.student_id=s.id WHERE s.email=?",
            (teacher_chat.chat.TEACHER_KEY,)).fetchone()
    if row is None:
        return {"name": DEFAULT_NAME, "avatar": None, "name_font": DEFAULT_FONT}
    url = row["profile_image_url"]
    return {"name": row["name"], "avatar": image_store.thumb(url, 192) if url else None,
            "name_font": row["name_font"] if row["name_font"] in FONTS else DEFAULT_FONT}


def save(name, font, filename=None, data=None, remove_picture=False):
    """Validate everything, upload, write in one transaction, and only then drop the old picture."""
    name = clean_name(name)
    if font not in FONTS:
        raise IdentityError("Please choose one of the listed name styles.")
    new = None
    if data is not None:
        try:
            image_store.validate(filename, data, limit=MAX_AVATAR_BYTES, kinds=AVATAR_KINDS)
            new = image_store.upload(filename, data, AVATAR_CATEGORY, limit=MAX_AVATAR_BYTES, kinds=AVATAR_KINDS)
        except image_store.ImageStoreError as exc:
            raise IdentityError(str(exc))
    old_id = None
    try:
        sid = teacher_chat.teacher_id()
        with get_db() as conn:
            old_id = conn.execute("SELECT profile_image_public_id FROM students WHERE id=?", (sid,)).fetchone()[0]
            conn.execute("UPDATE students SET name=? WHERE id=?", (name, sid))
            if new or remove_picture:
                conn.execute("UPDATE students SET profile_image_url=?, profile_image_public_id=? WHERE id=?",
                             (new["url"] if new else None, new["public_id"] if new else None, sid))
            conn.execute(
                "INSERT INTO teacher_chat_identity (student_id, name_font) VALUES (?,?) "
                "ON CONFLICT(student_id) DO UPDATE SET name_font=excluded.name_font, updated_at=CURRENT_TIMESTAMP",
                (sid, font))
            conn.commit()
    except Exception:
        if new:
            image_service.discard_orphan(new["public_id"], "teacher chat picture was not saved")
        raise
    if old_id and (new or remove_picture):
        image_service.discard_orphan(old_id, "teacher chat picture replaced or removed")
