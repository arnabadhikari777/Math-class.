# -*- coding: utf-8 -*-
"""One timezone strategy for the whole site: Asia/Kolkata (IST).

* NEW timestamps are written as timezone-aware ISO strings ("2026-11-14T10:30:00+05:30") by ``now_ist_iso()``.
  (Root cause of the old inconsistencies: about fifty places called ``datetime.now()``, i.e. the SERVER's clock with no zone -
  UTC on PythonAnywhere - while the pages printed the text as if it were Indian time, so those pages were 5 h 30 min behind.)
* OLD rows were written with the server's local clock and no zone. Their real zone cannot be
  established, so they are never rewritten in the database. By default they are shown exactly as stored.
  If the owner knows what the server's zone was, ``MATHCLASS_LEGACY_NAIVE_TZ`` (for example ``UTC``) makes the DISPLAY
  convert those old values to IST - still without touching a single row.
* ``fmt_ist`` converts aware values to IST for display.
* Durations and deadlines are computed on AWARE datetimes only (``parse_aware``/``as_aware``), never by mixing naive and aware.
"""
import os
from datetime import datetime, timezone, timedelta

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # pragma: no cover - tzdata missing: fixed offset is identical for India
    IST = timezone(timedelta(hours=5, minutes=30), "IST")


def now_ist():
    return datetime.now(IST)


def now_ist_iso():
    return now_ist().isoformat(timespec="seconds")


def parse(value):
    try:
        return datetime.fromisoformat(str(value).strip().replace(" ", "T", 1)) if value else None
    except (TypeError, ValueError):
        return None


def to_ist(value):
    """Aware -> IST datetime. Naive (legacy) -> as stored, unless MATHCLASS_LEGACY_NAIVE_TZ says what zone it was written in."""
    dt = parse(value)
    if dt is None:
        return None
    if dt.tzinfo:
        return dt.astimezone(IST)
    tz = legacy_tz()
    return dt.replace(tzinfo=tz).astimezone(IST) if tz else dt


def fmt_ist(value, with_time=True):
    dt = to_ist(value)
    if dt is None:
        return ""
    return dt.strftime("%d %b %Y, %I:%M %p") if with_time else dt.strftime("%d %b %Y")


def split_date_time(value):
    """(date, time) strings for the teacher login table."""
    dt = to_ist(value)
    if dt is None:
        return "", ""
    return dt.strftime("%d %b %Y"), dt.strftime("%I:%M %p")


def legacy_tz():
    """The zone in which OLD zone-less rows were written, or None when unknown (then they are shown as stored)."""
    name = (os.environ.get("MATHCLASS_LEGACY_NAIVE_TZ") or "").strip()
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except Exception:  # pragma: no cover - unknown zone name or no tzdata
        return timezone.utc if name.upper() == "UTC" else None


def as_aware(dt):
    """Naive datetime (written by the server's own clock) -> aware, using the server's zone, so that subtraction is exact."""
    return dt if dt is None or dt.tzinfo else dt.astimezone()


def parse_aware(value):
    return as_aware(parse(value))


def ist_date_string(now=None):
    """Today's date in India as YYYY-MM-DD (never the server's date)."""
    return (now or now_ist()).strftime("%Y-%m-%d")


def ist_day_bounds_utc(day):
    """UTC instants [start, end) of the Indian calendar day ``day`` (YYYY-MM-DD or date)."""
    from datetime import date as _date
    d = day if isinstance(day, _date) else datetime.strptime(str(day), "%Y-%m-%d").date()
    start = datetime(d.year, d.month, d.day, tzinfo=IST)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)
