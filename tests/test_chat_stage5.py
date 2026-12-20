# -*- coding: utf-8 -*-
"""Stage 5: chat - real status ticks, reply, edit (+history), delete for me / for everyone, image + file sharing,
unread counters, typing / online / last seen (+ privacy), notifications without duplicates. Cloudinary is MOCKED."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import io  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
import unittest  # noqa: E402
import zipfile  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest import mock  # noqa: E402

from werkzeug.security import generate_password_hash  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.4\n" + b"0" * 200


def docx_bytes():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
    return b.getvalue()


class _Img:
    n = 0

    @classmethod
    def upload(cls, filename, data, category=None, limit=None, kinds=None):
        from backend.services import image_store
        image_store.validate(filename, data, limit=limit, kinds=kinds)
        cls.n += 1
        return {"url": "https://res.cloudinary.com/demo/image/upload/v1/arnab/chat/c%d.png" % cls.n,
                "public_id": "arnab/chat/c%d" % cls.n, "width": 10, "height": 10, "bytes": len(data), "format": "png"}


class ChatStage5(AppCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = sqlite3.connect(cls.db)
        ids = []
        for name in ("Mia", "Noah", "Zed"):
            ids.append(c.execute(
                "INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version,"
                "profile_image_url) VALUES (?,?,?,?,?,?,1,?,0,0,?)",
                (name, "TEN", "9", name.lower() + "@t5.local", "1", generate_password_hash("StudentPass123"), datetime.now().isoformat(),
                 "https://res.cloudinary.com/demo/image/upload/v1/arnab/avatars/%s.png" % name.lower())).lastrowid)
        c.commit(); c.close()
        cls.mia, cls.noah, cls.zed = ids

    def as_(self, sid):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s.update(student_id=sid, student_name="x", student_class="TEN", sv=0, _csrf_token=CSRF)
        return cl

    def x(self, sql, *a):
        c = sqlite3.connect(self.db); cur = c.execute(sql, a); c.commit(); c.close(); return cur.lastrowid

    def js(self, cl, method, url, body=None):
        kw = {"headers": {"X-CSRFToken": CSRF}}
        if body is not None:
            kw["json"] = body
        r = getattr(cl, method)(url, **kw)
        return r.status_code, r.get_json()

    def setUp(self):
        for t in ("chat_message_hidden", "chat_message_edits", "chat_messages", "chat_conversations", "student_settings",
                  "notifications", "deletion_queue"):
            self.x("DELETE FROM %s" % t)
        self.x("DELETE FROM chat_profiles")
        self.x("DELETE FROM rate_limit_hits")
        self.cid = self.x("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)",
                          min(self.mia, self.noah), max(self.mia, self.noah), "2026-01-01", "2026-01-01")
        self.a, self.b = self.as_(self.mia), self.as_(self.noah)

    def say(self, cl, text, **extra):
        body = dict({"uuid": "u%08d" % (self.x("SELECT 1") or 0) if False else "uu-%s" % __import__("uuid").uuid4().hex[:12], "body": text}, **extra)
        st, d = self.js(cl, "post", "/api/chat/c/%d/messages" % self.cid, body)
        self.assertIn(st, (200, 201), d)
        return d["data"]["message"]

    def attach(self, cl, name, data, **form):
        f = {"file": (io.BytesIO(data), name), "uuid": "up-%s" % __import__("uuid").uuid4().hex[:12]}
        f.update(form)
        with mock.patch("backend.services.image_store.upload", side_effect=_Img.upload):
            r = cl.post("/api/chat/c/%d/attachments" % self.cid, data=f, content_type="multipart/form-data",
                        headers={"X-CSRFToken": CSRF})
        return r.status_code, r.get_json()

    # ---------------------------------------------------------------- 7.1 real status ticks
    def test_01_status_goes_sent_delivered_seen_from_real_events(self):
        m = self.say(self.a, "hello")
        self.assertEqual(m["status"], "sent")
        self.js(self.b, "get", "/api/chat/summary")                                  # Noah's app is open -> delivered
        self.assertEqual(self.js(self.a, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"][0]["status"], "delivered")
        self.js(self.b, "post", "/api/chat/c/%d/seen" % self.cid, {"upto": m["id"]})  # Noah opened it -> seen
        got = self.js(self.a, "get", "/api/chat/c/%d/poll?after=%d" % (self.cid, m["id"]))[1]["data"]
        self.assertEqual(self.js(self.a, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"][0]["status"], "seen")
        self.assertTrue(got["peer"] is not None)

    def test_02_tick_markup_is_driven_by_status_not_css_alone(self):
        js = open(_os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "static/js/chat.js"), encoding="utf-8").read()
        self.assertIn('status === "sent" ? "fa-check" : "fa-check-double"', js)
        self.assertIn('"check-double": [', js)                 # the ticks are inline SVG: they never depend on a downloaded icon font
        css = open(_os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "static/css/chat.css"), encoding="utf-8").read()
        self.assertIn(".tick.seen", css)

    # ---------------------------------------------------------------- reply
    def test_10_reply_stores_preview_and_notifies_original_author(self):
        first = self.say(self.a, "What is 2+2?")
        r = self.say(self.b, "It is 4", reply_to=first["id"])
        self.assertEqual(r["reply"]["id"], first["id"])
        self.assertEqual(r["reply"]["text"], "What is 2+2?")
        self.assertFalse(r["reply"]["mine"])
        n = self.q("SELECT title FROM notifications WHERE student_id=?", self.mia)
        self.assertEqual(n[-1]["title"], "Noah replied to your message")

    def test_11_cannot_reply_to_other_chat_missing_or_deleted_message(self):
        other_cid = self.x("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)",
                           min(self.mia, self.zed), max(self.mia, self.zed), "d", "d")
        foreign = self.x("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                         other_cid, self.zed, "private", "foreign-uuid-1", "d", "d")
        for rid in (foreign, 99999):
            st, d = self.js(self.b, "post", "/api/chat/c/%d/messages" % self.cid, {"uuid": "rr-%d-abcdefgh" % rid, "body": "x", "reply_to": rid})
            self.assertEqual(st, 400, d)
        gone = self.say(self.a, "oops")
        self.js(self.a, "post", "/api/chat/messages/%d/delete" % gone["id"])
        st, _ = self.js(self.b, "post", "/api/chat/c/%d/messages" % self.cid, {"uuid": "rr-del-abcdefgh", "body": "x", "reply_to": gone["id"]})
        self.assertEqual(st, 400)
        st, _ = self.js(self.b, "post", "/api/chat/c/%d/messages" % self.cid, {"uuid": "rr-bad-abcdefgh", "body": "x", "reply_to": "abc"})
        self.assertEqual(st, 400)

    def test_12_reply_preview_after_original_deleted_hides_text(self):
        first = self.say(self.a, "secret words")
        r = self.say(self.b, "ok", reply_to=first["id"])
        self.js(self.a, "post", "/api/chat/messages/%d/delete" % first["id"])
        msgs = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"]
        reply = [m for m in msgs if m["id"] == r["id"]][0]["reply"]
        self.assertTrue(reply["deleted"])
        self.assertEqual(reply["text"], "")

    # ---------------------------------------------------------------- edit
    def test_20_author_edits_text_and_history_is_kept(self):
        m = self.say(self.a, "first version")
        st, d = self.js(self.a, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "second version"})
        self.assertEqual(st, 200)
        self.assertEqual((d["data"]["message"]["body"], d["data"]["message"]["edited"]), ("second version", True))
        self.js(self.a, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "third version"})
        v = self.js(self.a, "get", "/api/chat/messages/%d/history" % m["id"])[1]["data"]["versions"]
        self.assertEqual([x["body"] for x in v], ["second version", "first version"])
        self.assertEqual(self.js(self.b, "get", "/api/chat/messages/%d/history" % m["id"])[0], 403)   # only the author
        seen = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"][0]
        self.assertEqual((seen["body"], seen["edited"]), ("third version", True))

    def test_21_edit_reaches_the_other_student_through_poll(self):
        m = self.say(self.a, "before")
        first = self.js(self.b, "get", "/api/chat/c/%d/poll?after=%d" % (self.cid, m["id"]))[1]["data"]
        import time; time.sleep(1.1)
        self.js(self.a, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "after"})
        d = self.js(self.b, "get", "/api/chat/c/%d/poll?after=%d&since=%s" % (self.cid, m["id"], first["server_time"]))[1]["data"]
        self.assertIn("after", [u.get("body") for u in d["updates"]])

    def test_22_cannot_edit_others_deleted_empty_or_attachment_messages(self):
        m = self.say(self.a, "mine")
        self.assertEqual(self.js(self.b, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "hax"})[0], 403)
        self.assertEqual(self.js(self.a, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "   "})[0], 400)
        self.assertEqual(self.js(self.a, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "x" * 2001})[0], 400)
        self.js(self.a, "post", "/api/chat/messages/%d/delete" % m["id"])
        self.assertEqual(self.js(self.a, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "back"})[0], 409)
        st, d = self.attach(self.a, "p.png", PNG)
        self.assertEqual(self.js(self.a, "post", "/api/chat/messages/%d/edit" % d["data"]["message"]["id"], {"body": "cap"})[0], 400)
        stranger = self.as_(self.zed)
        self.assertEqual(self.js(stranger, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "x"})[0], 404)

    # ---------------------------------------------------------------- delete for me / everyone
    def test_30_delete_for_me_hides_only_for_me_everywhere(self):
        m = self.say(self.a, "keep for noah")
        self.assertEqual(self.js(self.a, "post", "/api/chat/messages/%d/hide" % m["id"])[0], 200)
        mine = self.js(self.a, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"]
        theirs = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"]
        self.assertEqual(mine, [])
        self.assertEqual([x["body"] for x in theirs], ["keep for noah"])
        self.assertEqual(self.js(self.a, "get", "/api/chat/chats")[1]["data"]["chats"][0]["last_text"], "")
        self.assertEqual(self.js(self.as_(self.zed), "post", "/api/chat/messages/%d/hide" % m["id"])[0], 404)

    def test_31_hidden_message_disappears_on_my_other_device_via_poll(self):
        m = self.say(self.a, "hide me")
        d1 = self.js(self.a, "get", "/api/chat/c/%d/poll?after=%d" % (self.cid, m["id"]))[1]["data"]
        import time; time.sleep(1.1)
        self.js(self.as_(self.mia), "post", "/api/chat/messages/%d/hide" % m["id"])
        d2 = self.js(self.a, "get", "/api/chat/c/%d/poll?after=%d&since=%s" % (self.cid, m["id"], d1["server_time"]))[1]["data"]
        self.assertIn({"id": m["id"], "hidden": True}, d2["updates"])

    def test_32_delete_for_everyone_removes_text_history_and_files(self):
        m = self.say(self.a, "v1")
        self.js(self.a, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "v2"})
        self.js(self.a, "post", "/api/chat/messages/%d/delete" % m["id"])
        for cl in (self.a, self.b):
            got = self.js(cl, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"][0]
            self.assertEqual((got["deleted"], got["body"]), (True, ""))
        self.assertEqual(self.q("SELECT COUNT(*) FROM chat_message_edits")[0][0], 0)
        self.assertEqual(self.js(self.b, "post", "/api/chat/messages/%d/delete" % m["id"])[0], 403)      # not the author

    # ---------------------------------------------------------------- images (Cloudinary) and files
    def test_40_image_goes_to_cloudinary_and_is_stored_with_public_id(self):
        st, d = self.attach(self.a, "photo.png", PNG, body="look")
        self.assertEqual(st, 201, d)
        msg = d["data"]["message"]
        self.assertEqual((msg["kind"], msg["body"]), ("image", "look"))
        self.assertTrue(msg["attachment"]["url"].startswith("https://res.cloudinary.com/"))
        row = self.q("SELECT attachment_url, attachment_public_id, attachment_file FROM chat_messages WHERE id=?", msg["id"])[0]
        self.assertTrue(row["attachment_public_id"].startswith("arnab/chat/"))
        self.assertIsNone(row["attachment_file"])                                    # nothing stored on the server's disk
        seen = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"][0]
        self.assertEqual(seen["attachment"]["kind"], "image")

    def test_41_retry_with_same_uuid_does_not_upload_twice(self):
        form = {"file": (io.BytesIO(PNG), "a.png"), "uuid": "same-uuid-12345"}
        with mock.patch("backend.services.image_store.upload", side_effect=_Img.upload) as up:
            for _ in range(2):
                form["file"] = (io.BytesIO(PNG), "a.png")
                self.a.post("/api/chat/c/%d/attachments" % self.cid, data=dict(form), content_type="multipart/form-data", headers={"X-CSRFToken": CSRF})
            self.assertEqual(up.call_count, 1)
        self.assertEqual(self.q("SELECT COUNT(*) FROM chat_messages")[0][0], 1)

    def test_42_pdf_and_docx_are_stored_privately_and_downloadable_by_members_only(self):
        for name, data in (("notes.pdf", PDF), ("essay.docx", docx_bytes())):
            st, d = self.attach(self.a, name, data)
            self.assertEqual(st, 201, d)
            msg = d["data"]["message"]
            self.assertEqual((msg["kind"], msg["attachment"]["name"]), ("file", name))
            url = msg["attachment"]["url"]
            r = self.b.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertIn("attachment", r.headers["Content-Disposition"])
            self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(r.data, data)
            self.assertEqual(self.as_(self.zed).get(url).status_code, 404)                 # outsider
            self.assertEqual(self.app.test_client().get(url).status_code, 401)             # logged out
        stored = self.q("SELECT attachment_file FROM chat_messages WHERE kind='file'")[0][0]
        self.assertNotIn(stored, "static")
        from backend.services import chat_files
        self.assertTrue(_os.path.isfile(_os.path.join(chat_files.CHAT_FOLDER, stored)))

    def test_43_dangerous_or_fake_files_are_rejected(self):
        bad = (("run.exe", b"MZ" + b"0" * 100), ("page.html", b"<script>alert(1)</script>"), ("x.svg", b"<svg onload=alert(1)>"),
               ("fake.pdf", b"not a pdf at all"), ("fake.docx", b"PK\x03\x04junk"), ("a.pdf.exe", PDF), ("evil.txt", b"abc\x00def"),
               ("empty.pdf", b""), ("big.pdf", b"%PDF-" + b"0" * (10 * 1024 * 1024 + 10)))
        for name, data in bad:
            st, d = self.attach(self.a, name, data)
            self.assertIn(st, (400, 413), (name, d))
        self.assertEqual(self.q("SELECT COUNT(*) FROM chat_messages")[0][0], 0)

    def test_44_path_traversal_in_filename_is_neutralised(self):
        st, d = self.attach(self.a, "../../etc/passwd.pdf", PDF)
        self.assertEqual(st, 201)
        self.assertNotIn("..", d["data"]["message"]["attachment"]["name"])
        stored = self.q("SELECT attachment_file FROM chat_messages")[0][0]
        self.assertEqual(_os.path.basename(stored), stored)

    def test_45_deleting_for_everyone_removes_cloudinary_image_and_local_file(self):
        _, d = self.attach(self.a, "p.png", PNG)
        img = d["data"]["message"]["id"]
        _, d = self.attach(self.a, "n.pdf", PDF)
        doc = d["data"]["message"]["id"]
        from backend.services import chat_files
        path = _os.path.join(chat_files.CHAT_FOLDER, self.q("SELECT attachment_file FROM chat_messages WHERE id=?", doc)[0][0])
        self.assertTrue(_os.path.isfile(path))
        public = self.q("SELECT attachment_public_id FROM chat_messages WHERE id=?", img)[0][0]
        with mock.patch("backend.services.image_store.destroy") as gone:
            self.js(self.a, "post", "/api/chat/messages/%d/delete" % img)
            gone.assert_called_once_with(public)
        self.js(self.a, "post", "/api/chat/messages/%d/delete" % doc)
        self.assertFalse(_os.path.exists(path))
        row = self.q("SELECT attachment_url, attachment_public_id, attachment_file FROM chat_messages WHERE id=?", img)[0]
        self.assertEqual(tuple(row), (None, None, None))
        self.assertEqual(self.b.get("/api/chat/messages/%d/file" % doc).status_code, 404)

    def test_46_failed_cloudinary_delete_is_queued_for_retry(self):
        _, d = self.attach(self.a, "p.png", PNG)
        public = self.q("SELECT attachment_public_id FROM chat_messages")[0][0]
        from backend.services import image_store
        with mock.patch("backend.services.image_store.destroy", side_effect=image_store.ImageStoreError("down")):
            self.js(self.a, "post", "/api/chat/messages/%d/delete" % d["data"]["message"]["id"])
        q = self.q("SELECT kind, ref, status FROM deletion_queue")
        self.assertEqual([tuple(r) for r in q], [("cloudinary", public, "pending")])

    def test_47_db_failure_after_upload_discards_the_uploaded_image(self):
        from backend.services import chat_service
        with mock.patch("backend.services.image_store.upload", side_effect=_Img.upload), \
             mock.patch.object(chat_service, "_send", side_effect=RuntimeError("db down")), \
             mock.patch("backend.services.image_service.discard_orphan") as gone:
            with self.assertRaises(RuntimeError):
                chat_service.send_attachment(self.mia, self.cid, "uuid-fail-12345", "p.png", PNG)
            gone.assert_called_once()

    def test_48_attachment_in_a_chat_you_are_not_in_is_refused(self):
        stranger = self.as_(self.zed)
        with mock.patch("backend.services.image_store.upload", side_effect=_Img.upload) as up:
            r = stranger.post("/api/chat/c/%d/attachments" % self.cid, data={"file": (io.BytesIO(PNG), "p.png"), "uuid": "stranger-uuid-1"},
                              content_type="multipart/form-data", headers={"X-CSRFToken": CSRF})
            self.assertEqual(r.status_code, 404)
            up.assert_not_called()

    def test_49_attachment_notification_text_and_reply_with_image(self):
        first = self.say(self.b, "send a picture")
        st, d = self.attach(self.a, "p.png", PNG, reply_to=str(first["id"]))
        self.assertEqual(d["data"]["message"]["reply"]["id"], first["id"])
        self.assertEqual(self.q("SELECT message FROM notifications WHERE student_id=?", self.noah)[-1]["message"], "Sent you a photo.")

    # ---------------------------------------------------------------- unread / notifications / presence
    def test_50_unread_counter_and_one_bell_row_per_chat(self):
        for i in range(3):
            self.say(self.a, "m%d" % i)
        chats = self.js(self.b, "get", "/api/chat/chats")[1]["data"]["chats"]
        self.assertEqual(chats[0]["unread"], 3)
        self.assertEqual(self.js(self.b, "get", "/api/chat/summary")[1]["data"]["messages"], 3)
        self.assertEqual(self.q("SELECT COUNT(*) FROM notifications WHERE student_id=?", self.noah)[0][0], 1)   # not 3
        self.js(self.b, "post", "/api/chat/c/%d/seen" % self.cid, {})
        self.assertEqual(self.js(self.b, "get", "/api/chat/summary")[1]["data"]["messages"], 0)

    def test_51_retrying_the_same_message_creates_no_second_notification(self):
        body = {"uuid": "dup-uuid-123456", "body": "hi"}
        self.js(self.a, "post", "/api/chat/c/%d/messages" % self.cid, body)
        from backend.services import notification_service as ns
        with mock.patch.object(ns, "send_push_to_class") as push:
            self.js(self.a, "post", "/api/chat/c/%d/messages" % self.cid, body)
            push.assert_not_called()
        self.assertEqual(self.q("SELECT COUNT(*) FROM chat_messages")[0][0], 1)

    def test_52_chat_notification_switch_in_settings_is_respected(self):
        self.x("INSERT INTO student_settings (student_id,data,updated_at) VALUES (?,?,?)", self.noah, json.dumps({"notif_chat": False}), "now")
        self.say(self.a, "silent")
        self.assertEqual(self.q("SELECT COUNT(*) FROM notifications WHERE student_id=?", self.noah)[0][0], 0)
        self.assertEqual(self.js(self.b, "get", "/api/chat/chats")[1]["data"]["chats"][0]["unread"], 1)   # the counter still works

    def test_53_typing_indicator(self):
        self.js(self.a, "post", "/api/chat/c/%d/typing" % self.cid, {"typing": True})
        self.assertTrue(self.js(self.b, "get", "/api/chat/c/%d/poll" % self.cid)[1]["data"]["peer"]["typing"])
        self.js(self.a, "post", "/api/chat/c/%d/typing" % self.cid, {"typing": False})
        self.assertFalse(self.js(self.b, "get", "/api/chat/c/%d/poll" % self.cid)[1]["data"]["peer"]["typing"])

    def test_54_online_and_last_seen_respect_the_peers_privacy_setting(self):
        self.js(self.a, "get", "/api/chat/summary")                       # Mia's app open
        self.js(self.a, "get", "/api/chat/chats")
        peer = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["peer"]
        self.assertTrue(peer["online"])
        self.assertIsNotNone(peer["last_seen"])
        self.x("INSERT INTO student_settings (student_id,data,updated_at) VALUES (?,?,?)", self.mia, json.dumps({"chat_show_last_seen": False}), "now")
        peer = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["peer"]
        self.assertEqual((peer["online"], peer["last_seen"]), (False, None))
        self.assertFalse(self.js(self.b, "get", "/api/chat/chats")[1]["data"]["chats"][0]["online"])

    def test_55_profile_picture_shown_only_when_the_owner_allows_it(self):
        peer = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["peer"]
        self.assertIn("res.cloudinary.com", peer["avatar"])
        self.x("INSERT INTO student_settings (student_id,data,updated_at) VALUES (?,?,?)", self.mia, json.dumps({"chat_show_photo": False}), "now")
        peer = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["peer"]
        self.assertNotIn("avatar", peer)

    def test_56_timestamps_are_utc_iso(self):
        m = self.say(self.a, "time")
        self.assertRegex(m["created_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d.*Z$")

    # ---------------------------------------------------------------- permissions
    def test_60_non_members_cannot_use_any_message_endpoint(self):
        m = self.say(self.a, "private")
        z = self.as_(self.zed)
        self.assertEqual(self.js(z, "get", "/api/chat/c/%d/messages" % self.cid)[0], 404)
        self.assertEqual(self.js(z, "post", "/api/chat/c/%d/messages" % self.cid, {"uuid": "zz-uuid-123456", "body": "hi"})[0], 404)
        self.assertEqual(self.js(z, "post", "/api/chat/messages/%d/edit" % m["id"], {"body": "x"})[0], 404)
        self.assertEqual(self.js(z, "post", "/api/chat/messages/%d/delete" % m["id"])[0], 404)
        self.assertEqual(self.js(z, "get", "/api/chat/messages/%d/history" % m["id"])[0], 404)

    def test_61_read_only_teacher_view_cannot_write(self):
        cl = self.as_(self.mia)
        with cl.session_transaction() as s:
            s["impersonating"] = True
        m = self.say(self.b, "from noah")
        self.assertNotEqual(self.js(cl, "post", "/api/chat/c/%d/messages" % self.cid, {"uuid": "ro-uuid-123456", "body": "x"})[0], 201)
        self.assertNotEqual(self.js(cl, "post", "/api/chat/messages/%d/hide" % m["id"])[0], 200)
        r = cl.post("/api/chat/c/%d/attachments" % self.cid, data={"file": (io.BytesIO(PNG), "p.png"), "uuid": "ro-uuid-654321"},
                    content_type="multipart/form-data", headers={"X-CSRFToken": CSRF})
        self.assertNotEqual(r.status_code, 201)

    def test_62_csrf_required_on_new_endpoints(self):
        m = self.say(self.a, "csrf")
        cl = self.as_(self.mia)
        for url, kw in (("/api/chat/messages/%d/edit" % m["id"], {"json": {"body": "x"}}), ("/api/chat/messages/%d/hide" % m["id"], {}),
                        ("/api/chat/c/%d/attachments" % self.cid, {"data": {"file": (io.BytesIO(PNG), "p.png"), "uuid": "csrf-uuid-1234"}, "content_type": "multipart/form-data"})):
            self.assertNotIn(cl.post(url, **kw).status_code, (200, 201), url)
        self.assertEqual(self.q("SELECT body FROM chat_messages WHERE id=?", m["id"])[0][0], "csrf")

    def test_63_migration_023_idempotent_and_old_messages_still_load(self):
        self.x("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at) VALUES (?,?,?,?,?,?)",
               self.cid, self.mia, "legacy row", "legacy-uuid-1", "2026-01-01 10:00:00", "2026-01-01 10:00:00")
        from backend.db import m023_chat_features as m
        c = sqlite3.connect(self.db); m.up(c); m.up(c); c.close()
        got = self.js(self.b, "get", "/api/chat/c/%d/messages" % self.cid)[1]["data"]["messages"][0]
        self.assertEqual((got["body"], got["kind"], got["edited"], got["reply"], got["attachment"]), ("legacy row", "text", False, None, None))

    # ---------------------------------------------------------------- the real chat screen, run in a DOM
    def test_70_chat_screen_in_jsdom(self):
        import shutil, subprocess, tempfile
        node = shutil.which("node")
        jsdom = next((p for p in (_os.environ.get("NODE_PATH", ""), "/tmp/jsd/node_modules") if p and _os.path.isdir(_os.path.join(p, "jsdom"))), None)
        if not node or not jsdom:
            self.skipTest("node + jsdom are needed (npm install jsdom)")
        html = self.a.get("/chat/%d" % self.cid).get_data(as_text=True)
        # the fake API in the test numbers the chat 1
        html = html.replace('data-conv="%d"' % self.cid, 'data-conv="1"')
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
            f.write(html)
        root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        r = subprocess.run([node, _os.path.join(root, "tests", "js", "chat.dom.test.js"), f.name], capture_output=True, text=True,
                           timeout=120, env=dict(_os.environ, NODE_PATH=jsdom))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CHAT DOM OK", r.stdout)


    def test_71_message_selection_in_jsdom(self):
        """WhatsApp-style selection (long press / right click, multi select, toolbar, bulk delete) against the real chat.html."""
        import shutil, subprocess, tempfile
        node = shutil.which("node")
        jsdom = next((p for p in (_os.environ.get("NODE_PATH", ""), "/tmp/jsd/node_modules") if p and _os.path.isdir(_os.path.join(p, "jsdom"))), None)
        if not node or not jsdom:
            self.skipTest("node + jsdom are needed (npm install jsdom)")
        html = self.a.get("/chat/%d" % self.cid).get_data(as_text=True)
        html = html.replace('data-conv="%d"' % self.cid, 'data-conv="1"')
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
            f.write(html)
        root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        r = subprocess.run([node, _os.path.join(root, "tests", "js", "chat_select.dom.test.js"), f.name], capture_output=True, text=True,
                           timeout=180, env=dict(_os.environ, NODE_PATH=jsdom))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CHAT SELECT OK", r.stdout)


    def test_72_reply_to_photo_and_file_is_stored_serialized_and_survives_deletes(self):
        """Swipe-to-reply sends reply_to = the swiped message id; photos get a small thumb in the quote, files their name; history stays intact."""
        st, d = self.attach(self.b, "pic.png", PNG)
        self.assertEqual(st, 201, d)
        pic = d["data"]["message"]
        st, d = self.attach(self.b, "notes.pdf", PDF)
        self.assertEqual(st, 201, d)
        doc = d["data"]["message"]
        r1 = self.say(self.a, "nice picture", reply_to=pic["id"])
        r2 = self.say(self.a, "thanks for the notes", reply_to=doc["id"])
        self.assertEqual(self.q("SELECT reply_to_id FROM chat_messages WHERE id=?", r1["id"])[0][0], pic["id"], "the swiped id is what is stored")
        self.assertEqual(self.q("SELECT reply_to_id FROM chat_messages WHERE id=?", r2["id"])[0][0], doc["id"])
        self.assertEqual((r1["reply"]["kind"], r1["reply"]["text"], r1["reply"]["mine"]), ("image", "Photo", False))
        self.assertTrue(r1["reply"]["thumb"].startswith("https://res.cloudinary.com/demo/image/upload/"), r1["reply"])
        self.assertIsNone(r2["reply"]["thumb"])
        self.assertEqual((r2["reply"]["kind"], r2["reply"]["text"]), ("file", "notes.pdf"))
        # both students see the same quotes after a reload (reply history intact)
        for cl in (self.a, self.b):
            st, d = self.js(cl, "get", "/api/chat/c/%d/messages" % self.cid)
            got = {m["id"]: m for m in d["data"]["messages"]}
            self.assertEqual(got[r1["id"]]["reply"]["id"], pic["id"])
            self.assertEqual(got[r2["id"]]["reply"]["id"], doc["id"])
        # the author deletes the photo for everyone: the quote loses text AND picture, the reply itself stays
        st, _ = self.js(self.b, "post", "/api/chat/messages/%d/delete" % pic["id"])
        self.assertEqual(st, 200)
        st, d = self.js(self.a, "get", "/api/chat/c/%d/messages" % self.cid)
        q = [m for m in d["data"]["messages"] if m["id"] == r1["id"]][0]
        self.assertEqual(q["body"], "nice picture")
        self.assertTrue(q["reply"]["deleted"]); self.assertEqual(q["reply"]["text"], ""); self.assertIsNone(q["reply"]["thumb"])
        # cannot reply to a deleted message any more
        st, d = self.js(self.a, "post", "/api/chat/c/%d/messages" % self.cid, {"uuid": "rr-gone-abcdefgh", "body": "x", "reply_to": pic["id"]})
        self.assertEqual(st, 400)


if __name__ == "__main__":
    unittest.main()
