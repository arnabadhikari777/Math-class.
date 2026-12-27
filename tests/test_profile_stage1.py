# -*- coding: utf-8 -*-
"""Stage 1: student profile editing, teacher permission, 10 MB picture, teacher password reset + audit log."""
import io
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from appcase import AppCase  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 64
GIF = b"GIF89a" + b"\x00" * 64


def _fake_upload(filename, data, category=None, limit=None, kinds=None):
    from backend.services import image_store
    image_store.validate(filename, data, limit=limit, kinds=kinds)
    _fake_upload.n += 1
    return {"url": "https://res.cloudinary.com/demo/image/upload/a%d.png" % _fake_upload.n,
            "public_id": "arnab/avatars/a%d" % _fake_upload.n}


_fake_upload.n = 0


class ProfileStage1(AppCase):
    def setUp(self):
        self.q_exec("UPDATE students SET profile_edit_enabled=1, bio=NULL, mobile='1', profile_image_url=NULL, "
                    "profile_image_public_id=NULL WHERE id=?", self.stu)

    def q_exec(self, sql, *a):
        import sqlite3
        c = sqlite3.connect(self.db)
        c.execute(sql, a)
        c.commit()
        c.close()

    def row(self):
        return self.q("SELECT * FROM students WHERE id=?", self.stu)[0]

    # ---------------------------------------------------------------- migration
    def test_01_migration_columns_and_audit_table(self):
        cols = {r[1] for r in self.q("PRAGMA table_info(students)")}
        self.assertTrue({"bio", "profile_edit_enabled", "profile_updated_at"} <= cols)
        self.assertEqual(self.q("SELECT name FROM sqlite_master WHERE name='audit_log'")[0][0], "audit_log")
        self.assertEqual(self.row()["profile_edit_enabled"], 1)          # default keeps today's behaviour

    def test_02_migration_is_idempotent(self):
        from backend.db import m020_profile_permissions as m
        import sqlite3
        c = sqlite3.connect(self.db)
        m.up(c)
        m.up(c)
        c.close()

    # ---------------------------------------------------------------- student text fields
    def test_10_student_edits_mobile_and_bio(self):
        r = self.post(self.student(), "/profile/edit", {"mobile": "+91 98765-43210", "bio": "I love algebra"})
        self.assertEqual(r.status_code, 302)
        row = self.row()
        self.assertEqual((row["mobile"], row["bio"]), ("9876543210", "I love algebra"))

    def test_11_student_cannot_change_name_even_if_sent(self):
        self.post(self.student(), "/profile/edit", {"mobile": "9876543210", "bio": "x", "name": "Hacker",
                                                     "class_name": "TWELVE", "email": "evil@x.y"})
        row = self.row()
        self.assertEqual((row["name"], row["class_name"], row["email"]), ("Sam", "TEN", "s@t.local"))

    def test_12_validation(self):
        cl = self.student()
        self.post(cl, "/profile/edit", {"mobile": "12345", "bio": "ok"})
        self.assertEqual(self.row()["mobile"], "1")                       # rejected, unchanged
        self.post(cl, "/profile/edit", {"mobile": "abcdefghij", "bio": "ok"})
        self.assertEqual(self.row()["mobile"], "1")
        self.post(cl, "/profile/edit", {"mobile": "9876543210", "bio": "x" * 301})
        self.assertIsNone(self.row()["bio"])

    def test_13_html_in_bio_is_escaped_on_the_page(self):
        cl = self.student()
        self.post(cl, "/profile/edit", {"mobile": "9876543210", "bio": "<script>alert(1)</script>"})
        html = cl.get("/profile").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    # ---------------------------------------------------------------- permission enforced on the server
    def test_20_disabled_blocks_text_edit_on_backend(self):
        self.q_exec("UPDATE students SET profile_edit_enabled=0 WHERE id=?", self.stu)
        self.post(self.student(), "/profile/edit", {"mobile": "9876543210", "bio": "nope"})
        row = self.row()
        self.assertEqual((row["mobile"], row["bio"]), ("1", None))

    def test_21_disabled_blocks_avatar_upload_and_remove(self):
        self.q_exec("UPDATE students SET profile_edit_enabled=0, profile_image_url='https://x/y.png', "
                    "profile_image_public_id='old' WHERE id=?", self.stu)
        with mock.patch("backend.services.image_store.upload", side_effect=_fake_upload) as up:
            self.post(self.student(), "/profile/avatar", {"avatar": (io.BytesIO(PNG), "me.png")},
                      content_type="multipart/form-data")
            up.assert_not_called()
        self.post(self.student(), "/profile/avatar/remove")
        self.assertEqual(self.row()["profile_image_public_id"], "old")

    def test_22_disabled_page_hides_forms(self):
        self.q_exec("UPDATE students SET profile_edit_enabled=0 WHERE id=?", self.stu)
        html = self.student().get("/profile").get_data(as_text=True)
        self.assertNotIn('action="/profile/edit"', html)
        self.assertIn("turned off by your teacher", html)

    def test_23_teacher_toggles_permission_and_it_is_audited(self):
        t = self.teacher()
        self.post(t, "/teacher/students/%d/profile-permission" % self.stu, {"enabled": "0"})
        self.assertEqual(self.row()["profile_edit_enabled"], 0)
        self.post(t, "/teacher/students/%d/profile-permission" % self.stu, {"enabled": "1"})
        self.assertEqual(self.row()["profile_edit_enabled"], 1)
        acts = [r["action"] for r in self.q("SELECT action FROM audit_log WHERE target_student_id=? ORDER BY id", self.stu)]
        self.assertEqual(acts[-2:], ["profile_editing_disabled", "profile_editing_enabled"])

    def test_24_student_cannot_toggle_own_permission(self):
        self.q_exec("UPDATE students SET profile_edit_enabled=0 WHERE id=?", self.stu)
        r = self.post(self.student(), "/teacher/students/%d/profile-permission" % self.stu, {"enabled": "1"})
        self.assertIn(r.status_code, (302, 401, 403))
        self.assertEqual(self.row()["profile_edit_enabled"], 0)

    # ---------------------------------------------------------------- picture
    def test_30_avatar_types_and_replace_removes_old(self):
        cl = self.student()
        with mock.patch("backend.services.image_store.upload", side_effect=_fake_upload), \
             mock.patch("backend.services.image_service.discard_orphan") as gone:
            for name, data in (("a.png", PNG), ("b.jpg", JPG), ("c.webp", WEBP)):
                self.post(cl, "/profile/avatar", {"avatar": (io.BytesIO(data), name)}, content_type="multipart/form-data")
                self.assertTrue(self.row()["profile_image_url"])
            self.assertEqual(gone.call_count, 2)                          # 2nd and 3rd upload removed the previous one

    def test_31_avatar_rejects_gif_fake_and_oversize(self):
        cl = self.student()
        with mock.patch("backend.services.image_store.upload", side_effect=_fake_upload):
            for name, data in (("a.gif", GIF), ("evil.png", b"<?php echo 1;?>" + b"0" * 50),
                               ("big.png", PNG + b"0" * (10 * 1024 * 1024 + 1))):
                self.post(cl, "/profile/avatar", {"avatar": (io.BytesIO(data), name)}, content_type="multipart/form-data")
                self.assertIsNone(self.row()["profile_image_url"], name)

    def test_32_avatar_limit_is_10mb_not_3mb(self):
        data = PNG + b"0" * (4 * 1024 * 1024)
        with mock.patch("backend.services.image_store.upload", side_effect=_fake_upload):
            self.post(self.student(), "/profile/avatar", {"avatar": (io.BytesIO(data), "ok.png")},
                      content_type="multipart/form-data")
        self.assertTrue(self.row()["profile_image_url"])

    def test_33_db_failure_after_upload_discards_cloudinary_file(self):
        from backend.services import profile_service as ps
        with mock.patch("backend.services.image_store.upload", side_effect=_fake_upload), \
             mock.patch("backend.services.profile_service.get_db", side_effect=RuntimeError("db down")), \
             mock.patch("backend.services.image_service.discard_orphan") as gone:
            with self.assertRaises(ps.ProfileError):
                ps.save_avatar(self.stu, "a.png", PNG)
            gone.assert_called_once()

    # ---------------------------------------------------------------- teacher edits everything
    def test_40_teacher_edits_name_mobile_bio(self):
        t = self.teacher()
        r = self.post(t, "/teacher/students/%d/edit" % self.stu,
                      {"name": "অর্ণব অধিকারী", "class_name": "TEN", "roll": "7", "mobile": "9123456789", "bio": "Topper"})
        self.assertEqual(r.status_code, 302)
        row = self.row()
        self.assertEqual((row["name"], row["mobile"], row["bio"]), ("অর্ণব অধিকারী", "9123456789", "Topper"))
        self.q_exec("UPDATE students SET name='Sam' WHERE id=?", self.stu)

    def test_41_teacher_edit_works_even_when_student_editing_disabled(self):
        self.q_exec("UPDATE students SET profile_edit_enabled=0 WHERE id=?", self.stu)
        self.post(self.teacher(), "/teacher/students/%d/edit" % self.stu,
                  {"name": "Sam", "class_name": "TEN", "mobile": "9123456789", "bio": "by teacher"})
        self.assertEqual(self.row()["bio"], "by teacher")

    def test_42_teacher_sets_and_removes_picture(self):
        t = self.teacher()
        with mock.patch("backend.services.image_store.upload", side_effect=_fake_upload), \
             mock.patch("backend.services.image_service.discard_orphan") as gone:
            self.post(t, "/teacher/students/%d/avatar" % self.stu, {"avatar": (io.BytesIO(PNG), "x.png")},
                      content_type="multipart/form-data")
            self.assertTrue(self.row()["profile_image_url"])
            self.post(t, "/teacher/students/%d/avatar/remove" % self.stu)
            self.assertIsNone(self.row()["profile_image_url"])
            gone.assert_called()

    # ---------------------------------------------------------------- password reset
    def test_50_teacher_resets_password_without_otp(self):
        from backend.security.passwords import verify_password as check_password_hash   # SECURITY UPGRADE: hashes are Argon2id now
        before = self.row()
        r = self.post(self.teacher(), "/teacher/students/%d/reset-password" % self.stu,
                      {"new_password": "BrandNew2026", "confirm_password": "BrandNew2026"})
        self.assertEqual(r.status_code, 302)
        after = self.row()
        self.assertNotEqual(before["password_hash"], after["password_hash"])
        self.assertTrue(check_password_hash(after["password_hash"], "BrandNew2026"))
        self.assertNotIn("BrandNew2026", after["password_hash"])
        self.assertEqual(after["session_version"], (before["session_version"] or 0) + 1)
        self.q_exec("UPDATE students SET session_version=0 WHERE id=?", self.stu)

    def test_51_old_student_session_is_logged_out_after_reset(self):
        cl = self.student()
        self.assertEqual(cl.get("/profile").status_code, 200)
        self.post(self.teacher(), "/teacher/students/%d/reset-password" % self.stu,
                  {"new_password": "BrandNew2026", "confirm_password": "BrandNew2026"})
        self.assertEqual(cl.get("/profile").status_code, 302)
        self.q_exec("UPDATE students SET session_version=0 WHERE id=?", self.stu)

    def test_52_weak_or_mismatched_password_rejected(self):
        before = self.row()["password_hash"]
        t = self.teacher()
        for pw, cf in (("short1", "short1"), ("onlyletters", "onlyletters"), ("12345678", "12345678"),
                       ("GoodPass123", "Different123")):
            self.post(t, "/teacher/students/%d/reset-password" % self.stu, {"new_password": pw, "confirm_password": cf})
        self.assertEqual(self.row()["password_hash"], before)

    def test_53_student_cannot_reset_a_password(self):
        before = self.row()["password_hash"]
        self.post(self.student(), "/teacher/students/%d/reset-password" % self.stu,
                  {"new_password": "BrandNew2026", "confirm_password": "BrandNew2026"})
        self.assertEqual(self.row()["password_hash"], before)

    def test_54_reset_is_audited_without_the_password(self):
        self.post(self.teacher(), "/teacher/students/%d/reset-password" % self.stu,
                  {"new_password": "AuditPass2026", "confirm_password": "AuditPass2026"})
        rows = self.q("SELECT * FROM audit_log WHERE action='student_password_reset' AND target_student_id=?", self.stu)
        self.assertTrue(rows)
        blob = " ".join(str(tuple(r)) for r in rows)
        self.assertNotIn("AuditPass2026", blob)
        self.assertEqual(rows[-1]["actor_type"], "teacher")
        self.q_exec("UPDATE students SET session_version=0 WHERE id=?", self.stu)

    def test_55_new_password_actually_logs_in(self):
        self.post(self.teacher(), "/teacher/students/%d/reset-password" % self.stu,
                  {"new_password": "LoginPass2026", "confirm_password": "LoginPass2026"})
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s["_csrf_token"] = "csrf-test-token"
        r = cl.post("/login", data={"email": "s@t.local", "password": "LoginPass2026"},
                    headers={"X-CSRFToken": "csrf-test-token"})
        self.assertEqual(r.status_code, 302)
        with cl.session_transaction() as s:
            self.assertEqual(s.get("student_id"), self.stu)
        self.q_exec("UPDATE students SET session_version=0 WHERE id=?", self.stu)

    def test_57_teacher_edit_page_renders_all_sections(self):
        html = self.teacher().get("/teacher/students/%d/edit" % self.stu).get_data(as_text=True)
        for needle in ("Editing Enabled", "Reset password", "Profile picture", 'name="bio"'):
            self.assertIn(needle, html)

    def test_58_students_list_has_quick_toggle_and_audit_log_page_shows_events(self):
        t = self.teacher()
        self.post(t, "/teacher/students/%d/profile-permission" % self.stu, {"enabled": "0"})
        html = t.get("/teacher/students").get_data(as_text=True)
        self.assertIn("Editing off", html)
        self.assertIn("Allow editing", html)
        self.post(t, "/teacher/students/%d/reset-password" % self.stu, {"new_password": "AuditView2026", "confirm_password": "AuditView2026"})
        log = t.get("/teacher/audit-log").get_data(as_text=True)
        self.assertIn("Password reset by teacher", log)
        self.assertIn("Profile editing turned OFF", log)
        self.assertNotIn("AuditView2026", log)
        self.assertEqual(self.student().get("/teacher/audit-log").status_code, 302)
        self.assertEqual(self.app.test_client().get("/teacher/audit-log").status_code, 302)
        self.q_exec("UPDATE students SET session_version=0 WHERE id=?", self.stu)

    def test_56_csrf_required_for_teacher_actions(self):
        before = self.row()["password_hash"]
        t = self.teacher()
        t.post("/teacher/students/%d/reset-password" % self.stu,
               data={"new_password": "NoCsrf2026", "confirm_password": "NoCsrf2026"})     # no CSRF token sent
        t.post("/teacher/students/%d/profile-permission" % self.stu, data={"enabled": "0"})
        self.assertEqual(self.row()["password_hash"], before)
        self.assertEqual(self.row()["profile_edit_enabled"], 1)


if __name__ == "__main__":
    unittest.main()
