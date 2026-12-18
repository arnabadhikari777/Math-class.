# -*- coding: utf-8 -*-
"""Indian Standard Time (Asia/Kolkata) across Unpredictable Class: storage strategy, conversion, day boundaries, server-zone independence,
the pages the teacher reads, and a guard that stops new zone-less timestamps from being written."""
import os
import re
import subprocess
import sys
import unittest
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from appcase import AppCase, ROOT  # noqa: E402

sys.path.insert(0, ROOT)
from backend.utils import timeutil as tu  # noqa: E402


class TimeUtil(unittest.TestCase):
    def test_utc_to_ist_conversion_and_format(self):
        self.assertEqual(tu.fmt_ist("2026-12-11T11:00:00+00:00"), "11 Dec 2026, 11:00 AM".replace("11:00 AM", "04:30 PM"))
        self.assertEqual(tu.fmt_ist("2026-12-11T11:00:00Z".replace("Z", "+00:00")), "11 Dec 2026, 04:30 PM")
        self.assertEqual(tu.fmt_ist("2026-12-11T04:30:00-07:00"), "11 Dec 2026, 05:00 PM")   # another zone: same instant
        self.assertEqual(tu.fmt_ist("2026-12-11T16:30:00+05:30"), "11 Dec 2026, 04:30 PM")   # already IST: not shifted twice
        self.assertEqual(tu.fmt_ist("2026-12-11T16:30:00+05:30", with_time=False), "11 Dec 2026")
        self.assertEqual(tu.fmt_ist(None), ""); self.assertEqual(tu.fmt_ist("garbage"), "")

    def test_new_timestamps_are_aware_ist(self):
        s = tu.now_ist_iso()
        self.assertTrue(s.endswith("+05:30"), s)
        dt = datetime.fromisoformat(s)
        self.assertEqual(dt.utcoffset(), timedelta(hours=5, minutes=30))
        self.assertLess(abs((datetime.now(timezone.utc) - dt).total_seconds()), 5)   # the same instant as UTC now

    def test_ist_to_utc_and_midnight_boundary(self):
        s, e = tu.ist_day_bounds_utc("2026-12-11")
        self.assertEqual(s, datetime(2026, 12, 10, 18, 30, tzinfo=timezone.utc))
        self.assertEqual(e, datetime(2026, 12, 11, 18, 30, tzinfo=timezone.utc))
        before = datetime(2026, 12, 10, 18, 29, 59, tzinfo=timezone.utc)
        at = datetime(2026, 12, 10, 18, 30, tzinfo=timezone.utc)
        self.assertFalse(s <= before < e); self.assertTrue(s <= at < e)
        self.assertEqual(tu.fmt_ist(before.isoformat()), "10 Dec 2026, 11:59 PM")
        self.assertEqual(tu.fmt_ist(at.isoformat()), "11 Dec 2026, 12:00 AM")
        # a record made at 01:30 IST on 11 Dec has UTC date 10 Dec but belongs to the Indian day 11 Dec
        late = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)
        self.assertTrue(s <= late < e)
        self.assertEqual(tu.ist_date_string(late.astimezone(tu.IST)), "2026-12-11")

    def test_legacy_zoneless_values_are_never_guessed_unless_configured(self):
        old = "2026-12-11T10:00:00.123456"
        self.assertEqual(tu.fmt_ist(old), "11 Dec 2026, 10:00 AM")           # default: shown as stored, nothing invented
        os.environ["MATHCLASS_LEGACY_NAIVE_TZ"] = "UTC"
        try:
            self.assertEqual(tu.fmt_ist(old), "11 Dec 2026, 03:30 PM")       # the owner says the server was on UTC: display-only conversion
            self.assertEqual(tu.fmt_ist("2026-12-11T10:00:00+00:00"), "11 Dec 2026, 03:30 PM")
        finally:
            del os.environ["MATHCLASS_LEGACY_NAIVE_TZ"]

    def test_aware_arithmetic_handles_naive_and_aware_rows(self):
        a = tu.parse_aware("2020-01-01T00:00:00")              # legacy row
        b = tu.parse_aware("2020-01-01T05:30:00+05:30")        # new row
        self.assertIsNotNone(a.tzinfo); self.assertIsNotNone(b.tzinfo)
        self.assertGreater(tu.now_ist() - a, timedelta(days=365))   # no "can't subtract naive and aware"
        self.assertEqual(b, datetime(2020, 1, 1, 0, 0, tzinfo=timezone.utc))
        self.assertIsNone(tu.parse_aware(None)); self.assertIsNone(tu.parse_aware("x"))


class ServerTimezoneIndependence(unittest.TestCase):
    def test_same_results_whatever_the_server_zone_is(self):
        code = ("import sys; sys.path.insert(0, %r)\n"
                "from datetime import datetime, timezone\n"
                "from backend.utils import timeutil as tu\n"
                "n = datetime.fromisoformat(tu.now_ist_iso())\n"
                "print('OFFSET', n.utcoffset().total_seconds(), abs((datetime.now(timezone.utc) - n).total_seconds()) < 5)\n"
                "print('FMT', tu.fmt_ist('2026-12-11T11:00:00+00:00'))\n"
                "print('BOUNDS', *tu.ist_day_bounds_utc('2026-12-11'))\n"
                "print('DATE', tu.ist_date_string(datetime(2026,12,10,20,0,tzinfo=timezone.utc).astimezone(tu.IST)))\n") % ROOT
        seen = set()
        for tz in ("UTC", "America/Los_Angeles", "Asia/Tokyo", "Pacific/Kiritimati", "Europe/London", "Asia/Kolkata"):
            env = dict(os.environ, TZ=tz)
            out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            seen.add(out.stdout)
        self.assertEqual(len(seen), 1, seen)
        text = seen.pop()
        self.assertIn("OFFSET 19800.0 True", text); self.assertIn("11 Dec 2026, 04:30 PM", text); self.assertIn("DATE 2026-12-11", text)


class ExamClockIsAware(AppCase):
    def test_exam_time_helpers_mix_old_and_new_rows_safely(self):
        from backend.services import exam_service as ex
        now = ex._now()
        self.assertIsNotNone(now.tzinfo)
        self.assertEqual(now.utcoffset(), timedelta(hours=5, minutes=30))
        legacy = ex._parse("2020-01-01T10:00:00")            # written by the old code (server clock, no zone)
        fresh = ex._parse((now + timedelta(minutes=30)).isoformat())
        self.assertTrue(now > legacy)                         # no TypeError: both aware
        self.assertTrue(now < fresh)
        self.assertIsNone(ex._parse(None)); self.assertIsNone(ex._parse("nope"))
        # a deadline stored by the new code survives a round trip through the database format
        dl = (now + timedelta(minutes=45)).isoformat()
        self.assertEqual(ex._parse(dl), now + timedelta(minutes=45))


class TeacherPagesShowIST(AppCase):
    def test_activity_page_shows_indian_time_for_new_rows_and_old_rows_as_stored(self):
        import sqlite3
        c = sqlite3.connect(self.db)
        c.execute("INSERT INTO activity_log (actor, action, detail, created_at) VALUES ('teacher','ist-test','aware utc', '2026-12-11T11:00:00+00:00')")
        c.execute("INSERT INTO activity_log (actor, action, detail, created_at) VALUES ('teacher','ist-test','legacy', '2026-12-10T09:15:00.500000')")
        c.commit(); c.close()
        r = self.teacher().get("/teacher/activity")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("11 Dec 2026, 04:30 PM", html)        # 11:00 UTC is 16:30 IST
        self.assertIn("10 Dec 2026, 09:15 AM", html)        # old row: shown as stored (zone unknown)
        self.assertNotIn("2026-12-11 11:00", html)          # the raw text is gone

    def test_new_activity_rows_are_written_in_aware_ist(self):
        from backend.services.activity_service import log_activity
        with self.app.test_request_context("/"):
            log_activity("teacher", "ist-write-test", "x")
        rows = self.q("SELECT created_at FROM activity_log WHERE action='ist-write-test'")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["created_at"].endswith("+05:30"), rows[0]["created_at"])

    def test_new_notifications_are_written_in_aware_ist(self):
        from backend.services import notification_service as ns
        with self.app.test_request_context("/"):
            ns.create_notification("IST title", "msg", "info")
        rows = self.q("SELECT created_at FROM notifications WHERE title='IST title'")
        self.assertTrue(rows and rows[0]["created_at"].endswith("+05:30"), rows)


class NoNewZonelessTimestamps(unittest.TestCase):
    """Regression guard for the root cause: `datetime.now().isoformat()` writes the SERVER's clock without a zone."""
    # in-session timers that compare naive with naive on purpose, and internal (non-displayed) bookkeeping
    ALLOWED = {
        "backend/routes/web/student.py",          # exam-ready TTL kept in the session
        "backend/services/otp_service.py",        # OTP expiry (naive both ways)
        "backend/routes/teacher/students.py",     # only the session-only impersonation timer (checked below)
        "backend/db/migrations.py", "backend/db/m008_exam_system.py", "backend/db/m018_doubts.py",   # historical migrations
        "backend/middleware/auth.py",             # revoked-session expiry (naive both ways)
        "backend/routes/api/ai_api.py", "backend/services/chat_service.py",   # chat clocks (UTC / naive, rate-limit windows)
    }

    def test_no_new_code_writes_server_clock_timestamps(self):
        bad = []
        for base, _, files in os.walk(os.path.join(ROOT, "backend")):
            for f in files:
                if not f.endswith(".py"):
                    continue
                p = os.path.join(base, f)
                rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
                for n, line in enumerate(open(p, encoding="utf-8"), 1):
                    if "datetime.now().isoformat()" in line and rel not in self.ALLOWED:
                        bad.append(f"{rel}:{n}")
        self.assertEqual(bad, [], "use backend.utils.timeutil.now_ist_iso() instead of the zone-less server clock")

    def test_templates_do_not_print_raw_timestamps(self):
        pat = re.compile(r"\[:(16|19)\]\.replace\('T'|_at\[:10\]")
        bad = []
        for base, _, files in os.walk(os.path.join(ROOT, "templates")):
            for f in files:
                p = os.path.join(base, f)
                for n, line in enumerate(open(p, encoding="utf-8"), 1):
                    if pat.search(line):
                        bad.append(f"{os.path.relpath(p, ROOT)}:{n}")
        self.assertEqual(bad, [], "show stored timestamps with the |ist filter")

    def test_impersonation_timer_stays_on_one_clock(self):
        src = open(os.path.join(ROOT, "backend/routes/teacher/students.py"), encoding="utf-8").read()
        self.assertIn('session["impersonation_started"] = datetime.now().isoformat()', src)
        svc = open(os.path.join(ROOT, "backend/services/impersonation_service.py"), encoding="utf-8").read()
        self.assertIn("datetime.now() - datetime.fromisoformat(started_iso)", svc)


if __name__ == "__main__":
    unittest.main()
