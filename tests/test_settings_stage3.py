# -*- coding: utf-8 -*-
"""Stage 3: Student Settings Centre - persistence, validation, effects (theme, AI prefs, notifications), security."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import json  # noqa: E402
import sqlite3  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from werkzeug.security import check_password_hash as _werkzeug_check  # noqa: E402


def check_password_hash(stored, password):   # SECURITY UPGRADE: new hashes are Argon2id; old Werkzeug hashes still verify here too
    from backend.security.passwords import verify_password
    return verify_password(stored, password)

from appcase import AppCase, CSRF  # noqa: E402

CURRENT = "StudentPass123"


class SettingsStage3(AppCase):
    def x(self, sql, *a):
        c = sqlite3.connect(self.db); cur = c.execute(sql, a); c.commit(); c.close(); return cur.lastrowid

    def saved(self):
        rows = self.q("SELECT data FROM student_settings WHERE student_id=?", self.stu)
        return json.loads(rows[0]["data"]) if rows else {}

    def setUp(self):
        self.x("DELETE FROM student_settings")
        self.x("UPDATE students SET session_version=0 WHERE id=?", self.stu)

    def save(self, cl, section, data):
        return self.post(cl, "/settings/save/%s" % section, data)

    # ---------------------------------------------------------------- page + persistence
    def test_01_page_renders_every_section(self):
        html = self.student().get("/settings").get_data(as_text=True)
        for anchor in ("account", "privacy", "chat", "notifications", "ai", "language", "appearance", "security",
                       "editing", "storage"):
            self.assertIn('id="%s"' % anchor, html)
        self.assertIn("Chat privacy", html)
        self.assertIn("Public", html)

    def test_02_settings_persist_and_load_after_a_fresh_login(self):
        self.save(self.student(), "appearance", {"theme": "dark", "font_size": "large"})
        self.save(self.student(), "language", {"ai_language": "en"})
        self.assertEqual((self.saved()["theme"], self.saved()["font_size"], self.saved()["ai_language"]), ("dark", "large", "en"))
        fresh = self.student()                                        # a different browser / new session
        html = fresh.get("/settings").get_data(as_text=True)
        self.assertIn('data-user-theme="dark"', html)
        self.assertIn('data-font="large"', html)
        self.assertIn('value="en" checked', html)

    def test_02b_theme_attribute_only_when_the_student_actually_chose_one(self):
        html = self.student().get("/settings").get_data(as_text=True)
        self.assertNotIn('data-user-theme="', html)             # the <html> attribute is absent: a phone-only dark choice is not wiped on every load
        self.assertIn("data-settings-url", html)
        self.save(self.student(), "appearance", {"theme": "system", "font_size": "normal"})
        self.assertIn('data-user-theme="system"', self.student().get("/settings").get_data(as_text=True))

    def test_03_checkbox_sections_turn_off_unticked_keys(self):
        cl = self.student()
        self.save(cl, "notifications", {"notif_chat": "1", "notif_doubt": "1", "notif_push": "1"})
        self.save(cl, "notifications", {"notif_chat": "1"})
        s = self.saved()
        self.assertEqual((s["notif_chat"], s["notif_doubt"], s["notif_push"]), (True, False, False))

    def test_04_invalid_values_rejected_and_nothing_saved(self):
        cl = self.student()
        self.save(cl, "appearance", {"theme": "neon", "font_size": "large"})
        self.assertEqual(self.saved(), {})
        self.save(cl, "ai", {"ai_style": "poem"})
        self.assertEqual(self.saved(), {})
        self.assertEqual(self.post(cl, "/settings/save/hack", {"x": "1"}).status_code, 404)

    def test_05_unknown_default_ai_choice_rejected(self):
        self.save(self.student(), "ai", {"ai_style": "short", "ai_default_choice": "nope"})
        self.assertEqual(self.saved(), {})

    def test_06_json_api_validates_and_cannot_store_other_keys(self):
        cl = self.student()
        h = {"X-CSRFToken": CSRF}
        self.assertEqual(cl.post("/api/student/settings", json={"theme": "light"}, headers=h).status_code, 200)
        self.assertEqual(cl.post("/api/student/settings", json={"is_admin": True}, headers=h).status_code, 400)
        self.assertEqual(cl.post("/api/student/settings", json={"theme": "<script>"}, headers=h).status_code, 400)
        from backend.services import settings_service
        self.assertEqual(self.saved(), dict(settings_service.DEFAULTS, theme="light"))
        self.assertEqual(self.app.test_client().get("/api/student/settings").status_code, 401)

    def test_07_settings_are_per_student(self):
        self.save(self.student(), "appearance", {"theme": "dark", "font_size": "normal"})
        from backend.services import settings_service
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row
        self.assertEqual(settings_service.get(c, self.stu + 999)["theme"], "system")
        c.close()

    def test_08_requires_login_and_csrf(self):
        anon = self.app.test_client()
        self.assertEqual(anon.get("/settings").status_code, 302)
        self.student().post("/settings/save/appearance", data={"theme": "dark", "font_size": "normal"})   # no CSRF token
        self.assertEqual(self.saved(), {})

    # ---------------------------------------------------------------- settings really change behaviour
    def test_10_ai_language_style_and_memory_change_the_prompt(self):
        from backend.ai import context
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row
        st = c.execute("SELECT * FROM students WHERE id=?", (self.stu,)).fetchone()
        base = context.build_system_prompt(c, st, None)
        en = context.build_system_prompt(c, st, None, prefs={"ai_language": "en", "ai_style": "short"})
        c.close()
        self.assertNotIn("chose English", base)
        self.assertIn("chose English", en)
        self.assertIn("very short", en)

    def test_11_ai_remember_chats_off_hides_earlier_chats_from_ai(self):
        from backend.ai import context
        cid = self.x("INSERT INTO ai_conversations (student_id,title,created_at,updated_at) VALUES (?,?,?,?)", self.stu, "Old chat zebra", "d", "d")
        self.x("INSERT INTO ai_messages (conversation_id,role,content,created_at) VALUES (?,?,?,?)", cid, "user", "zebra stripes question", "d")
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row
        st = c.execute("SELECT * FROM students WHERE id=?", (self.stu,)).fetchone()
        on = context.build_system_prompt(c, st, None, query="zebra stripes")
        off = context.build_system_prompt(c, st, None, query="zebra stripes", prefs={"ai_remember_chats": False})
        c.close()
        self.assertIn("zebra stripes question", on)
        self.assertNotIn("zebra stripes question", off)
        self.x("DELETE FROM ai_messages WHERE conversation_id=?", cid); self.x("DELETE FROM ai_conversations WHERE id=?", cid)

    def test_12_default_ai_choice_is_used_when_request_names_none(self):
        from backend.ai import provider
        seen = {}
        def fake_ask(system, turns, prefer=None):
            seen["prefer"] = prefer; return "ok", "gemini"
        fake_choices = [{"id": "alpha", "label": "Alpha"}, {"id": "beta", "label": "Beta"}]
        self.x("INSERT INTO student_settings (student_id,data,updated_at) VALUES (?,?,?)", self.stu,
               json.dumps({"ai_default_choice": "beta"}), "now")
        with mock.patch.object(provider, "is_enabled", return_value=True), \
             mock.patch.object(provider, "student_choices", return_value=fake_choices), \
             mock.patch.object(provider, "ask", fake_ask):
            self.student().post("/api/v1/ai/chat", json={"message": "hi"}, headers={"X-CSRFToken": CSRF})
            self.assertEqual(seen["prefer"], "beta")
            self.student().post("/api/v1/ai/chat", json={"message": "hi", "ai": "alpha"}, headers={"X-CSRFToken": CSRF})
            self.assertEqual(seen["prefer"], "alpha")                     # an explicit choice still wins
            st = self.student().get("/api/v1/ai/status").get_json()["data"]
            self.assertEqual(st["default_choice"], "beta")

    def test_13_notification_switches_are_respected(self):
        from backend.services import notification_service as ns
        self.x("DELETE FROM notifications WHERE student_id=?", self.stu)
        with mock.patch.object(ns, "send_push_to_class") as push:
            self.x("INSERT INTO student_settings (student_id,data,updated_at) VALUES (?,?,?)", self.stu,
                   json.dumps({"notif_chat": False}), "now")
            self.assertFalse(ns.notify_student(self.stu, "New message", "hi", "/chat/1", notif_type="chat"))
            push.assert_not_called()
            self.assertEqual(len(self.q("SELECT id FROM notifications WHERE student_id=?", self.stu)), 0)
            self.assertTrue(ns.notify_student(self.stu, "Doubt answered", "x", "/doubts/1", notif_type="doubt"))   # still on
            self.assertEqual(len(self.q("SELECT id FROM notifications WHERE student_id=?", self.stu)), 1)
            push.reset_mock()
            self.x("UPDATE student_settings SET data=? WHERE student_id=?", json.dumps({"notif_push": False}), self.stu)
            ns.notify_student(self.stu, "Doubt again", "x", "/doubts/2", notif_type="doubt")
            push.assert_not_called()                                      # bell row yes, phone pop-up no
            self.assertEqual(len(self.q("SELECT id FROM notifications WHERE student_id=?", self.stu)), 2)

    def test_14_data_saver_shrinks_thumbnails(self):
        from backend.routes.teacher.question_bank import _cdn_thumb
        url = "https://res.cloudinary.com/demo/image/upload/v1/x/y.png"
        with self.app.test_request_context("/"):
            from flask import session
            session["student_id"] = self.stu
            self.assertIn("w_1200", _cdn_thumb(url, 1200))
            self.x("INSERT INTO student_settings (student_id,data,updated_at) VALUES (?,?,?)", self.stu,
                   json.dumps({"data_saver": True}), "now")
            from flask import g
            g.pop("_student_settings", None)
            self.assertIn("w_400", _cdn_thumb(url, 1200))

    # ---------------------------------------------------------------- password & security
    def test_20_change_password_success_keeps_this_device_and_logs_out_others(self):
        a, b = self.student(), self.student()
        self.post(a, "/settings/password", {"current_password": CURRENT, "new_password": "FreshPass2026", "confirm_password": "FreshPass2026"})
        row = self.q("SELECT password_hash, session_version FROM students WHERE id=?", self.stu)[0]
        self.assertTrue(check_password_hash(row["password_hash"], "FreshPass2026"))
        self.assertEqual(row["session_version"], 1)
        self.assertEqual(a.get("/settings").status_code, 200)         # this device stays logged in
        self.assertEqual(b.get("/settings").status_code, 302)         # another device is logged out
        acts = [r["action"] for r in self.q("SELECT action FROM audit_log WHERE target_student_id=?", self.stu)]
        self.assertIn("student_password_changed", acts)
        blob = " ".join(str(tuple(r)) for r in self.q("SELECT * FROM audit_log WHERE target_student_id=?", self.stu))
        self.assertNotIn("FreshPass2026", blob)
        self.x("UPDATE students SET password_hash=(SELECT ?) WHERE id=?", __import__("werkzeug.security", fromlist=["x"]).generate_password_hash(CURRENT), self.stu)

    def test_21_wrong_current_weak_or_mismatched_password_rejected(self):
        before = self.q("SELECT password_hash FROM students WHERE id=?", self.stu)[0][0]
        cl = self.student()
        for cur, new, conf in (("WrongPass999", "FreshPass2026", "FreshPass2026"), (CURRENT, "short1", "short1"),
                               (CURRENT, "onlyletters", "onlyletters"), (CURRENT, "FreshPass2026", "Different2026"),
                               (CURRENT, CURRENT, CURRENT)):
            self.post(cl, "/settings/password", {"current_password": cur, "new_password": new, "confirm_password": conf})
        self.assertEqual(self.q("SELECT password_hash FROM students WHERE id=?", self.stu)[0][0], before)

    def test_22_logout_everywhere(self):
        a, b = self.student(), self.student()
        self.post(a, "/settings/logout-everywhere")
        self.assertEqual(a.get("/settings").status_code, 302)
        self.assertEqual(b.get("/settings").status_code, 302)
        self.assertIn("student_logout_everywhere",
                      [r["action"] for r in self.q("SELECT action FROM audit_log WHERE target_student_id=?", self.stu)])

    def test_23_teacher_viewing_as_student_cannot_change_anything(self):
        t = self.teacher()
        cl = self.student()
        with cl.session_transaction() as s:
            s["impersonating"] = True
        self.save(cl, "appearance", {"theme": "dark", "font_size": "normal"})
        self.post(cl, "/settings/password", {"current_password": CURRENT, "new_password": "FreshPass2026", "confirm_password": "FreshPass2026"})
        self.assertEqual(self.saved(), {})
        self.assertEqual(self.q("SELECT session_version FROM students WHERE id=?", self.stu)[0][0], 0)

    def test_24_profile_editing_status_shown(self):
        self.x("UPDATE students SET profile_edit_enabled=0 WHERE id=?", self.stu)
        self.assertIn("Editing disabled", self.student().get("/settings").get_data(as_text=True))
        self.x("UPDATE students SET profile_edit_enabled=1 WHERE id=?", self.stu)
        self.assertIn("Editing enabled", self.student().get("/settings").get_data(as_text=True))

    def test_25_old_chat_privacy_still_works(self):
        cl = self.student()
        self.post(cl, "/settings/chat-privacy", {"privacy": "private"})
        self.assertEqual(self.q("SELECT is_public FROM chat_profiles WHERE student_id=?", self.stu)[0][0], 0)
        self.post(cl, "/settings/chat-privacy", {"privacy": "public"})
        self.assertEqual(self.q("SELECT is_public FROM chat_profiles WHERE student_id=?", self.stu)[0][0], 1)

    def test_26_migration_022_idempotent(self):
        from backend.db import m022_student_settings as m
        c = sqlite3.connect(self.db); m.up(c); m.up(c); c.close()


if __name__ == "__main__":
    unittest.main()
