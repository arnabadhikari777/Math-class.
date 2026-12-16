#!/usr/bin/env python3
"""Proves that Math Class was changed ONLY where Phase 2 says so: every file OUTSIDE hybrid-question-maker/ is compared byte-for-byte with the
original upload. Only the deliberate, documented differences are allowed (see docs/PHASE2_IST_TIMEZONE.md: the Indian Standard Time fix).

usage: python3 tests/verify_math_class_unchanged.py <original.zip> [project_root]
exit 0 = unchanged except for the allowed changes below; exit 1 = anything else differs.
"""
import hashlib
import sys
import zipfile
from pathlib import Path

# The ONLY allowed differences (all HQM deployment files that live at the repository root):
ALLOWED_CHANGED = {"render.yaml"}  # the one authoritative Render configuration (Phase 1)
# Phase 2: the Indian Standard Time fix. Nothing else in Math Class is touched (exam rules, authentication, SSO, Image Library: unchanged).
PHASE2_IST_FILES = [
    "backend/ai/context.py",
    "backend/routes/api/teacher_api.py",
    "backend/routes/teacher/cleanup.py",
    "backend/routes/teacher/communication.py",
    "backend/routes/teacher/notes.py",
    "backend/routes/teacher/question_bank.py",
    "backend/routes/teacher/question_studio.py",
    "backend/routes/teacher/results.py",
    "backend/routes/teacher/students.py",
    "backend/routes/teacher/tests.py",
    "backend/routes/web/auth.py",
    "backend/routes/web/notifications.py",
    "backend/routes/web/public.py",
    "backend/services/activity_service.py",
    "backend/services/attendance_service.py",
    "backend/services/deletion_queue.py",
    "backend/services/exam_service.py",
    "backend/services/image_service.py",
    "backend/services/impersonation_service.py",
    "backend/services/notification_service.py",
    "backend/services/publish_service.py",
    "backend/services/push_service.py",
    "backend/services/question_library.py",
    "backend/utils/helpers.py",
    "backend/utils/timeutil.py",
    "static/js/chat.js",
    "static/js/hybrid_bank.js",
    "static/js/notify-center.js",
    "static/js/shell.js",
    "templates/public/index.html",
    "templates/student/leaderboard.html",
    "templates/student/notes.html",
    "templates/student/student_dashboard.html",
    "templates/student/student_profile.html",
    "templates/student/test_result.html",
    "templates/teacher/announcements.html",
    "templates/teacher/bank/bank_images.html",
    "templates/teacher/student_history.html",
    "templates/teacher/teacher_activity.html",
    "templates/teacher/teacher_contacts.html",
    "templates/teacher/teacher_dashboard.html",
    "templates/teacher/teacher_student_result.html",
    "templates/teacher/test_results_view.html",
    "templates/teacher/upload_note.html"
]
ALLOWED_CHANGED |= set(PHASE2_IST_FILES)
ALLOWED_ADDED = {"tests/test_ist_timezone.py", "tests/fixtures/legacy_007_schema_only.db"}  # new tests; the fixture the original ZIP lacked (rebuilt from the repo's own migrations)
ALLOWED_REMOVED = {"HYBRID_PHASE3_FIX_DEPLOYMENT_BN.md", "HYBRID_PHASE4_DEPLOYMENT_BN.md"}  # deployment guides of the cancelled architecture
IGNORED_DIRS = {"__pycache__", ".git", ".pytest_cache"}


def main():
    zpath = Path(sys.argv[1])
    root = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parents[2]
    z = zipfile.ZipFile(zpath)
    names = [n for n in z.namelist() if not n.endswith("/")]
    prefix = names[0].split("/")[0] + "/"
    original = {n[len(prefix):]: hashlib.sha256(z.read(n)).hexdigest() for n in names
                if not n[len(prefix):].startswith("hybrid-question-maker/") and not (set(n.split("/")) & IGNORED_DIRS)}
    current = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root).as_posix()
        if p.is_file() and not rel.startswith("hybrid-question-maker/") and not (set(rel.split("/")) & IGNORED_DIRS):
            current[rel] = hashlib.sha256(p.read_bytes()).hexdigest()

    changed = sorted(f for f in original if f in current and original[f] != current[f])
    removed = sorted(f for f in original if f not in current)
    added = sorted(f for f in current if f not in original)
    bad_changed = [f for f in changed if f not in ALLOWED_CHANGED]
    bad_removed = [f for f in removed if f not in ALLOWED_REMOVED]
    print(f"Math Class files compared: {len(original)} (outside hybrid-question-maker/)")
    print(f"identical: {len(original) - len(changed) - len(removed)}")
    print(f"changed (allowed): {[f for f in changed if f in ALLOWED_CHANGED]}")
    print(f"removed (allowed): {[f for f in removed if f in ALLOWED_REMOVED]}")
    ok = True
    for label, items in (("UNEXPECTEDLY CHANGED", bad_changed), ("UNEXPECTEDLY REMOVED", bad_removed), ("UNEXPECTEDLY ADDED", [f for f in added if f not in ALLOWED_ADDED])):
        if items:
            ok = False
            print(f"{label}: {items}")
    print("RESULT:", "Math Class is unchanged apart from the allowed files" if ok else "DIFFERENCES FOUND")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
