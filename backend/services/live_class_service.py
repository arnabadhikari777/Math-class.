# -*- coding: utf-8 -*-
"""Live class rules: validation, IST timing, duplicate-safe creation and student access."""
import logging
import re
import sqlite3
from datetime import datetime, timedelta

from backend import config
from backend.db.connection import get_db
from backend.services import google_meet
from backend.utils.classes import normalize_class
from backend.utils.timeutil import IST, now_ist, now_ist_iso, parse

log = logging.getLogger(__name__)

DEFAULT_DURATION = 60
STALE_CREATING_SECONDS = 120   # longer than the Google timeouts above


class LiveClassError(Exception):
    pass


def clean_form(form):
    """Validated fields from the teacher form. Date and time are India Standard Time."""
    def text(key, limit):
        return (form.get(key) or "").strip()[:limit]

    title = text("title", 120)
    if not title:
        raise LiveClassError("Enter a class title.")
    class_name = normalize_class(form.get("class_name", ""), allow_empty=True)
    if class_name is None:
        raise LiveClassError("Select a valid class.")
    try:
        start = datetime.strptime("%s %s" % (text("date", 10), text("time", 5)), "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    except ValueError:
        raise LiveClassError("Enter a valid date and start time.")
    try:
        duration = int(text("duration", 4) or DEFAULT_DURATION)
    except ValueError:
        duration = 0
    if not 15 <= duration <= 240:
        raise LiveClassError("Duration must be from 15 to 240 minutes.")
    end = start + timedelta(minutes=duration)
    if end <= now_ist():
        raise LiveClassError("This time is already over. Choose a later time.")
    if start > now_ist() + timedelta(days=365):
        raise LiveClassError("Choose a date within the next year.")
    return {"title": title, "class_name": class_name, "subject": text("subject", 80),
            "chapter": text("chapter", 120), "description": text("description", 1000),
            "start_at": start.isoformat(timespec="seconds"), "end_at": end.isoformat(timespec="seconds"),
            "duration_minutes": duration}


def view(row, now=None):
    """Row -> dict with the derived phase and join window."""
    now = now or now_ist()
    item = dict(row)
    start, end = parse(item["start_at"]), parse(item["end_at"])
    opens = start - timedelta(minutes=config.LIVE_CLASS_JOIN_EARLY_MINUTES)
    if item["status"] == "cancelled":
        phase = "cancelled"
    elif item["status"] == "completed" or now >= end:
        phase = "completed"
    elif now >= start:
        phase = "live"
    else:
        phase = "upcoming"
    usable = bool(item["is_mock"]) == config.GOOGLE_MEET_MOCK
    item.update(
        phase=phase,
        can_join=usable and phase in ("upcoming", "live") and now >= opens,
        opens_in=max(0, int((opens - now).total_seconds())) if phase == "upcoming" and now < opens else 0,
        ends_in=max(0, int((end - now).total_seconds())) if phase == "live" else 0,
        date_label=start.strftime("%a, %d %b %Y"), time_label=start.strftime("%I:%M %p").lstrip("0"),
        date_value=start.strftime("%Y-%m-%d"), time_value=start.strftime("%H:%M"),
    )
    return item


def sync_completed():
    """Persist 'completed' for classes whose time is over (runs when a live class page is opened)."""
    now = now_ist()
    with get_db() as conn:
        done = [r["id"] for r in conn.execute("SELECT id, end_at FROM live_classes WHERE status='scheduled'")
                if parse(r["end_at"]) <= now]
        conn.executemany("UPDATE live_classes SET status='completed', updated_at=? WHERE id=? AND status='scheduled'",
                         [(now_ist_iso(), i) for i in done])


def get(class_id):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM live_classes WHERE id=? AND status!='creating'", (class_id,)).fetchone()
    return view(row) if row else None


def teacher_groups():
    sync_completed()
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM live_classes WHERE status!='creating' ORDER BY start_at").fetchall()
    groups = {"live": [], "upcoming": [], "completed": [], "cancelled": []}
    for row in rows:
        item = view(row)
        groups[item["phase"]].append(item)
    groups["completed"] = groups["completed"][::-1][:50]
    groups["cancelled"] = groups["cancelled"][::-1][:50]
    return groups


def _visible_to(item_class, student_class):
    if not item_class:
        return True
    return item_class == (normalize_class(student_class) or "")


def student_class_of(student_id):
    """Current class from the database (not the session) for a verified, active student; else None."""
    with get_db() as conn:
        row = conn.execute("SELECT class_name FROM students WHERE id=? AND is_verified=1 AND is_blocked=0 "
                           "AND is_archived=0", (student_id,)).fetchone()
    return None if row is None else (row["class_name"] or "")


def for_student(student_id):
    """Live and upcoming classes (soonest first), then recently cancelled ones."""
    student_class = student_class_of(student_id)
    if student_class is None:
        return []
    sync_completed()
    since = (now_ist() - timedelta(days=1)).isoformat(timespec="seconds")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM live_classes WHERE status IN ('scheduled','cancelled') AND end_at>=? ORDER BY start_at",
            (since,)).fetchall()
    items = [view(r) for r in rows if _visible_to(r["class_name"], student_class)]
    return ([i for i in items if i["phase"] in ("live", "upcoming")]
            + [i for i in items if i["phase"] == "cancelled"])


def for_student_join(class_id, student_id):
    student_class = student_class_of(student_id)
    item = get(class_id)
    if student_class is None or item is None or not _visible_to(item["class_name"], student_class):
        return None
    return item


def create(data, request_key):
    """Returns (class_id, created). A row becomes visible only after Google has made the space."""
    if not re.match(r"^[A-Za-z0-9_-]{16,64}$", request_key or ""):
        raise LiveClassError("The form expired. Reload the page and try again.")
    stale = (now_ist() - timedelta(seconds=STALE_CREATING_SECONDS)).isoformat(timespec="seconds")
    now = now_ist_iso()
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM live_classes WHERE status='creating' AND created_at<?", (stale,))
        same = conn.execute(
            "SELECT id, status FROM live_classes WHERE request_key=? OR "
            "(title=? AND class_name=? AND start_at=? AND status!='cancelled')",
            (request_key, data["title"], data["class_name"], data["start_at"])).fetchone()
        if same is not None:
            if same["status"] == "creating":
                raise LiveClassError("This class is already being created. Wait a moment and check the list.")
            return same["id"], False
        class_id = conn.execute(
            "INSERT INTO live_classes (request_key, teacher_id, teacher_name, class_name, subject, chapter, title, "
            "description, start_at, end_at, duration_minutes, status, is_mock, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,'creating',?,?,?)",
            (request_key, config.HYBRID_TEACHER_ID, config.LIVE_CLASS_TEACHER_NAME, data["class_name"],
             data["subject"], data["chapter"], data["title"], data["description"], data["start_at"],
             data["end_at"], data["duration_minutes"], int(config.GOOGLE_MEET_MOCK), now, now)).lastrowid
    try:
        space = google_meet.create_space()
        with get_db() as conn:
            conn.execute("UPDATE live_classes SET space_name=?, meeting_uri=?, meeting_code=?, status='scheduled', "
                         "updated_at=? WHERE id=?", (space["name"], space.get("meetingUri", ""),
                                                      space.get("meetingCode", ""), now_ist_iso(), class_id))
    except (google_meet.MeetError, sqlite3.Error, KeyError):
        with get_db() as conn:
            conn.execute("DELETE FROM live_classes WHERE id=? AND status='creating'", (class_id,))
        raise
    return class_id, True


def update(class_id, data):
    item = get(class_id)
    if item is None or item["phase"] not in ("upcoming", "live"):
        raise LiveClassError("Only an upcoming or running class can be changed.")
    with get_db() as conn:
        conn.execute(
            "UPDATE live_classes SET class_name=?, subject=?, chapter=?, title=?, description=?, start_at=?, "
            "end_at=?, duration_minutes=?, updated_at=? WHERE id=? AND status='scheduled'",
            (data["class_name"], data["subject"], data["chapter"], data["title"], data["description"],
             data["start_at"], data["end_at"], data["duration_minutes"], now_ist_iso(), class_id))


def _try(action, name):
    """Best effort Google call. Returns the problem text, or ''."""
    try:
        action(name)
    except google_meet.MeetError as exc:
        return "" if exc.code == "no_conference" else exc.message
    return ""


def cancel(class_id):
    """Marks the class cancelled, then ends any call and locks the space. Returns a warning or ''."""
    item = get(class_id)
    if item is None or item["phase"] not in ("upcoming", "live"):
        raise LiveClassError("Only an upcoming or running class can be cancelled.")
    with get_db() as conn:
        conn.execute("UPDATE live_classes SET status='cancelled', cancelled_at=?, updated_at=? WHERE id=?",
                     (now_ist_iso(), now_ist_iso(), class_id))
    problems = [_try(google_meet.end_active_conference, item["space_name"]),
                _try(google_meet.restrict_space, item["space_name"])]
    return next((p for p in problems if p), "")


def end(class_id):
    """Teacher ends the class (or a call that is still running after the class time). Returns a warning or ''."""
    item = get(class_id)
    if item is None or item["phase"] not in ("live", "completed"):
        raise LiveClassError("This class has not started.")
    with get_db() as conn:
        conn.execute("UPDATE live_classes SET status='completed', ended_at=COALESCE(ended_at, ?), updated_at=? "
                     "WHERE id=? AND status!='cancelled'", (now_ist_iso(), now_ist_iso(), class_id))
    return _try(google_meet.end_active_conference, item["space_name"])
