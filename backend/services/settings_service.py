# -*- coding: utf-8 -*-
"""Student settings: one validated place for every preference a student can change.

Only keys listed in SCHEMA are accepted, each with a fixed type / allowed values, so the browser can never store
anything else. Missing keys fall back to DEFAULTS (a student with no row simply has the defaults).
Chat privacy (public/private) keeps living in chat_profiles - it is shown on the same page but not duplicated here.
"""
import json
import re
from datetime import datetime

from flask import g, has_request_context
from backend.utils.timeutil import now_ist

BOOL = "bool"
SCHEMA = {
    "theme": ("enum", ("system", "light", "dark")),
    "font_size": ("enum", ("normal", "large")),
    "ai_language": ("enum", ("bn", "en")),
    "ai_style": ("enum", ("short", "normal", "detailed")),
    "ai_default_choice": ("text", 40),
    "ai_remember_chats": (BOOL, None),
    "notif_chat": (BOOL, None),
    "notif_doubt": (BOOL, None),
    "notif_push": (BOOL, None),
    "data_saver": (BOOL, None),
    "chat_show_last_seen": (BOOL, None),
    "chat_show_photo": (BOOL, None),
    "ai_chat_memory": (BOOL, None),
    "chat_ai_auto_reply": (BOOL, None),
}
DEFAULTS = {
    "theme": "system", "font_size": "normal", "ai_language": "bn", "ai_style": "normal", "ai_default_choice": "",
    "ai_remember_chats": True, "notif_chat": True, "notif_doubt": True, "notif_push": True, "data_saver": False,
    "chat_show_last_seen": True, "chat_show_photo": True,
    "ai_chat_memory": False, "chat_ai_auto_reply": False,
}
# which keys each settings-page form owns (a checkbox that is not ticked simply is not sent, so the section
# decides which keys it is allowed to set to False)
SECTIONS = {
    "notifications": ("notif_chat", "notif_doubt", "notif_push"),
    "ai": ("ai_default_choice", "ai_style", "ai_remember_chats"),
    "language": ("ai_language",),
    "appearance": ("theme", "font_size"),
    "storage": ("data_saver",),
    "privacy": ("chat_show_last_seen", "chat_show_photo"),
    "autoreply": ("ai_chat_memory", "chat_ai_auto_reply"),
}
_ID = re.compile(r"^[A-Za-z0-9_-]*$")


class SettingsError(ValueError):
    pass


def _check(key, value):
    if key not in SCHEMA:
        raise SettingsError("Unknown setting.")
    kind, extra = SCHEMA[key]
    if kind == BOOL:
        if isinstance(value, bool):
            return value
        if str(value).lower() in ("1", "true", "on", "yes"):
            return True
        if str(value).lower() in ("0", "false", "off", "no", ""):
            return False
        raise SettingsError("Invalid value.")
    if kind == "enum":
        if value not in extra:
            raise SettingsError("Invalid value for %s." % key.replace("_", " "))
        return value
    value = str(value or "")
    if len(value) > extra or not _ID.match(value):
        raise SettingsError("Invalid value.")
    return value


def clean(changes):
    return {k: _check(k, v) for k, v in changes.items()}


def get(conn, sid):
    row = conn.execute("SELECT data FROM student_settings WHERE student_id=?", (sid,)).fetchone()
    out = dict(DEFAULTS)
    if row:
        try:
            saved = json.loads(row["data"] or "{}")
        except ValueError:
            saved = {}
        for k, v in (saved.items() if isinstance(saved, dict) else ()):
            if k in SCHEMA:
                try:
                    out[k] = _check(k, v)
                except SettingsError:
                    pass
    return out


def update(conn, sid, changes):
    """Validate, merge into the saved JSON and store. Raises SettingsError; saves nothing on any bad value."""
    changes = clean(changes)
    current = get(conn, sid)
    current.update(changes)
    if not current["ai_chat_memory"]:        # withdrawing consent also switches automatic replies off
        current["chat_ai_auto_reply"] = False
    conn.execute(
        "INSERT INTO student_settings (student_id, data, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(student_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
        (sid, json.dumps(current, ensure_ascii=False, sort_keys=True), now_ist().isoformat(timespec="seconds")))
    if has_request_context():
        g.pop("_student_settings", None)
    return current


def saved_keys(conn, sid):
    """Which settings the student has explicitly saved (a missing key means "never chosen", not "chose the default")."""
    row = conn.execute("SELECT data FROM student_settings WHERE student_id=?", (sid,)).fetchone()
    try:
        saved = json.loads(row["data"]) if row else {}
    except ValueError:
        saved = {}
    return {k for k in saved if k in SCHEMA} if isinstance(saved, dict) else set()


def for_student(sid):
    """Settings of one student for the current request (cached on ``g``). Never raises; defaults on any error."""
    from backend.db.connection import get_db
    if has_request_context():
        cached = g.get("_student_settings")
        if cached is not None and cached[0] == sid:
            return cached[1]
    try:
        with get_db() as conn:
            data = get(conn, sid)
            data["_saved"] = saved_keys(conn, sid)
    except Exception:
        data = dict(DEFAULTS)
        data["_saved"] = set()
    if has_request_context():
        g._student_settings = (sid, data)
    return data
