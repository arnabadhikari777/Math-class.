# Phase 2 – Indian Standard Time (Asia/Kolkata, UTC+05:30)

## Root cause of the inconsistencies

* **Math Class:** about **fifty** places wrote `datetime.now().isoformat()` – the *server's own clock with no time zone* (UTC on PythonAnywhere). Only two features (doubts, login activity) had been moved to IST. Most pages printed the stored text with `[:16].replace('T',' ')`, i.e. a UTC clock presented as Indian time (5 h 30 min behind). The exam timers used the same naive clock; browser scripts formatted dates in the *browser's* zone.
* **HQM:** Phase 1.1 had no teacher-facing dates beyond the status page.

## Strategy (one rule, both applications)

1. **Store instants in UTC / with an explicit offset.** HQM: Go `time.Time` in UTC, stored by MongoDB as UTC dates. Math Class: new rows get `now_ist_iso()` = an *aware* ISO string such as `2026-12-11T16:30:00+05:30`.
2. **Convert to Asia/Kolkata only to display** (`timeutil.FormatIST` in Go, `Intl.DateTimeFormat` in the browser, `fmt_ist` / `|ist` in Math Class). Format: `11 Dec 2026, 04:30 PM IST`.
3. **Never depend on the server zone** (`time.Local` / the OS zone is never used; verified under six different `TZ` values), **never add 5h30m by hand**, never mix naive and aware values in arithmetic.
4. **Day filters use Indian calendar days.** The Indian day `2026-12-11` is the UTC interval `[2026-12-10T18:30Z, 2026-12-11T18:30Z)`; `created_to` is inclusive of the whole day.
5. **Historical rows are never rewritten** (see below).

## HQM implementation

`internal/timeutil` (`FormatIST`, `ToIST`, `DayBoundsUTC`, `RangeBoundsUTC`, `ISTDate`), used by the search/set filters (`created_from`/`created_to`), the default set title (it contains the creation time in IST), and `GET /api/v1/meta/time`, which shows how the server reads the clock. The browser module `frontend/js/time.js` formats every date (set creation, question creation, test start/submission, job and category times).

## Math Class implementation (the only Math Class changes of Phase 2)

* `backend/utils/timeutil.py`: documented strategy, `now_ist_iso()`, `as_aware()/parse_aware()` (a legacy zone-less value is read through the server's zone so duration maths is exact), `ist_date_string()`, `ist_day_bounds_utc()`.
* All writers of teacher-visible/audit timestamps now use `now_ist_iso()`: activity log, notifications, announcements, contact messages and replies, notes, tests, results, student records, attendance (`marked_at` and "today"), question library/studio/bank, image library, publishing, cleanup cut-offs.
* **Exam timers** (`exam_service._now()` / `_parse()`) compute on aware datetimes, so a running exam started before the deployment (zone-less deadline) and one started after (aware deadline) are both handled; `ai/context.py` and the streak calculation use the Indian date.
* 15 templates show times through `|ist`; the notification bell, notification centre, chat and Hybrid Bank history scripts format in `Asia/Kolkata` (chat reads its zone-less UTC strings as UTC).
* **Deliberately unchanged**: in-session timers that compare naive with naive (OTP expiry, exam-ready TTL, impersonation timer, revoked-session expiry, chat rate limits) – changing only one side would break them. A regression test lists these files explicitly and fails if any other code starts writing `datetime.now().isoformat()` again.
* Math Class authentication, exam rules, SSO, the Image Library and every route are unchanged; `tests/verify_math_class_unchanged.py` lists exactly which 44 Math Class files differ from the original upload (all IST-related).

## Historical data – safe plan, nothing migrated

Old rows have no zone and their true zone cannot be established, so **no row is rewritten**. By default they are shown exactly as stored (as before). If you know the server that wrote them ran on UTC, set the Math Class environment variable `MATHCLASS_LEGACY_NAIVE_TZ=UTC`: the **display** then converts those old values to IST (still no data change; remove the variable to go back). Mixed old/new rows sort correctly because an IST wall clock is never earlier than the UTC wall clock of the same instant.

## Tests (all executed)

Go: UTC→IST, IST→UTC, midnight boundary (18:29:59Z vs 18:30:00Z), range filters, inclusive end date, bad dates, creation/update timestamps stored and read back as the same instant, search across the boundary (memory + MongoDB), the same results under six server zones (`UTC, America/Los_Angeles, Asia/Tokyo, Pacific/Kiritimati, Europe/London, Asia/Kolkata`).
Browser: `formatIST` at the boundary and for several input zones.
Math Class (`tests/test_ist_timezone.py`, 13 tests): conversion, aware writers, legacy handling with/without `MATHCLASS_LEGACY_NAIVE_TZ`, six server zones, exam clock with old and new rows, teacher activity page showing `11 Dec 2026, 04:30 PM` for a `11:00 UTC` row, regression guards.

## How to verify after deployment

`GET https://<api>/api/v1/meta/time` returns `utc`, `ist`, `ist_display` and `ist_date`; the `ist_display` must be 5 h 30 min ahead of `utc`. In the browser: *System → Time zone* shows "Now: …IST". Create a question set and compare its "Created" time with your phone's clock.
