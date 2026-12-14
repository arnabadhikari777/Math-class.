# -*- coding: utf-8 -*-
"""Cloudinary central management: nothing is left orphaned when students / messages / doubts are removed,
failed deletions are queued, the orphan scan only touches old, unreferenced images, teacher controls are protected."""
import sys as _sys, os as _os  # noqa: E402,E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import sqlite3  # noqa: E402
import unittest  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest import mock  # noqa: E402

from werkzeug.security import generate_password_hash  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402


class CloudinaryStage6(AppCase):
    def x(self, sql, *a):
        c = sqlite3.connect(self.db); cur = c.execute(sql, a); c.commit(); c.close(); return cur.lastrowid

    def new_student(self, name="Gone"):
        return self.x("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version,"
                      "is_archived,profile_image_url,profile_image_public_id) VALUES (?,?,?,?,?,?,1,?,0,0,1,?,?)",
                      name, "TEN", "7", name.lower() + "@c6.local", "1", generate_password_hash("x"), "2026-01-01",
                      "https://res.cloudinary.com/demo/image/upload/a.png", "arnab/avatars/%s" % name.lower())

    # ------------------------------------------------------------ permanent delete leaves nothing behind
    def test_01_permanent_student_delete_removes_every_picture_and_chat_file(self):
        from backend.services import chat_files
        sid = self.new_student("Gone")
        other = self.new_student("Stay")
        self.x("INSERT INTO doubts (student_id,subject,question,image_url,image_public_id,created_at) VALUES (?,?,?,?,?,?)",
               sid, "Maths", "q", "https://res.cloudinary.com/demo/x.png", "arnab/doubts/d1", "2026-01-01")
        cid = self.x("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)", min(sid, other), max(sid, other), "d", "d")
        self.x("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at,kind,attachment_url,attachment_public_id) "
               "VALUES (?,?,?,?,?,?,?,?,?)", cid, sid, "", "c6-uuid-img-1", "d", "d", "image", "https://res.cloudinary.com/demo/c.png", "arnab/chat/c1")
        stored = chat_files.save(b"%PDF-1.4 hello", ".pdf")
        self.x("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at,kind,attachment_file,attachment_name) "
               "VALUES (?,?,?,?,?,?,?,?,?)", cid, sid, "", "c6-uuid-file-1", "d", "d", "file", stored, "n.pdf")
        # a picture sent by the OTHER student must not be touched
        self.x("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at,kind,attachment_url,attachment_public_id) "
               "VALUES (?,?,?,?,?,?,?,?,?)", cid, other, "", "c6-uuid-img-2", "d", "d", "image", "https://res.cloudinary.com/demo/o.png", "arnab/chat/other")
        t = self.teacher()
        gone = []
        with mock.patch("backend.services.image_store.destroy", side_effect=lambda pid: gone.append(pid) or True):
            self.post(t, "/teacher/students/%d/delete" % sid, {"confirm_name": "gone@c6.local"})
        self.assertEqual(sorted(gone), ["arnab/avatars/gone", "arnab/chat/c1", "arnab/doubts/d1"])
        self.assertFalse(_os.path.exists(_os.path.join(chat_files.CHAT_FOLDER, stored)))
        self.assertEqual(self.q("SELECT COUNT(*) FROM students WHERE id=?", sid)[0][0], 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM students WHERE id=?", other)[0][0], 1)

    def test_02_failed_cloudinary_delete_during_student_delete_is_queued(self):
        sid = self.new_student("Queued")
        from backend.services import image_store
        t = self.teacher()
        with mock.patch("backend.services.image_store.destroy", side_effect=image_store.ImageStoreError("down")):
            self.post(t, "/teacher/students/%d/delete" % sid, {"confirm_name": "queued@c6.local"})
        self.assertIn(("cloudinary", "arnab/avatars/queued"), [(r["kind"], r["ref"]) for r in self.q("SELECT kind, ref FROM deletion_queue")])

    def test_03_queue_retry_removes_the_image_later_and_reconcile_handles_chat_files(self):
        from backend.services import image_service, chat_files
        stored = chat_files.save(b"%PDF-1.4 x", ".pdf")
        self.x("DELETE FROM deletion_queue")
        self.x("INSERT INTO deletion_queue (kind,ref,reason,status,attempts,created_at,updated_at) VALUES ('cloudinary','arnab/x/retry','t','pending',1,'d','d')")
        self.x("INSERT INTO deletion_queue (kind,ref,reason,status,attempts,created_at,updated_at) VALUES ('file',?, 't','pending',1,'d','d')", "chat:" + stored)
        with mock.patch("backend.services.image_store.destroy") as gone:
            stats = image_service.reconcile()
            gone.assert_called_once_with("arnab/x/retry")
        self.assertEqual(stats["done"], 2)
        self.assertFalse(_os.path.exists(_os.path.join(chat_files.CHAT_FOLDER, stored)))

    def test_04_failed_chat_file_delete_is_queued_with_a_valid_queue_kind(self):
        from backend.services import chat_files
        self.x("DELETE FROM deletion_queue")
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row
        with mock.patch.object(chat_files, "remove", side_effect=OSError("busy")):
            chat_files.discard(c, "abc123.pdf", "test")
        c.commit(); c.close()
        self.assertEqual([tuple(r) for r in self.q("SELECT kind, ref, status FROM deletion_queue")], [("file", "chat:abc123.pdf", "pending")])

    # ------------------------------------------------------------ orphan scan
    def _listing(self, items):
        return mock.patch("backend.services.image_store.list_resources", return_value=(items, False))

    def test_10_scan_finds_only_old_unreferenced_images(self):
        from backend.services import image_service
        sid = self.new_student("Keeper")
        self.x("INSERT INTO doubts (student_id,subject,question,image_url,image_public_id,created_at) VALUES (?,?,?,?,?,?)", sid, "M", "q", "u", "arnab/doubts/kept", "d")
        self.x("INSERT INTO deletion_queue (kind,ref,reason,status,attempts,created_at,updated_at) VALUES ('cloudinary','arnab/x/queued','t','pending',0,'d','d') "
               "ON CONFLICT DO NOTHING")
        old = (datetime.utcnow() - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        new = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        items = [{"public_id": "arnab/avatars/keeper", "created_at": old}, {"public_id": "arnab/doubts/kept", "created_at": old},
                 {"public_id": "arnab/x/queued", "created_at": old}, {"public_id": "arnab/chat/orphan", "created_at": old},
                 {"public_id": "arnab/chat/fresh", "created_at": new}, {"public_id": "arnab/chat/noage", "created_at": None}]
        with self._listing(items):
            found, truncated = image_service.find_orphans()
        self.assertEqual([o["public_id"] for o in found], ["arnab/chat/orphan"])
        self.assertFalse(truncated)

    def test_11_delete_orphans_destroys_or_queues(self):
        from backend.services import image_service, image_store
        with mock.patch("backend.services.image_store.destroy", side_effect=[True, image_store.ImageStoreError("x")]) as d:
            n = image_service.delete_orphans([{"public_id": "arnab/o/1"}, {"public_id": "arnab/o/2"}])
        self.assertEqual((n, d.call_count), (2, 2))
        self.assertIn("arnab/o/2", [r["ref"] for r in self.q("SELECT ref FROM deletion_queue WHERE status='pending'")])

    def test_12_list_resources_pages_and_errors(self):
        from backend.services import image_store
        pages = [mock.Mock(status_code=200, json=lambda: {"resources": [{"public_id": "a", "created_at": "x", "bytes": 1}], "next_cursor": "c2"}),
                 mock.Mock(status_code=200, json=lambda: {"resources": [{"public_id": "b"}]})]
        with mock.patch.dict(_os.environ, {"CLOUDINARY_CLOUD_NAME": "democloud", "CLOUDINARY_API_KEY": "123456", "CLOUDINARY_API_SECRET": "s"}), \
             mock.patch("backend.services.image_store.requests.get", side_effect=pages) as g:
            items, truncated = image_store.list_resources("arnab/")
        self.assertEqual(([i["public_id"] for i in items], truncated, g.call_count), (["a", "b"], False, 2))
        bad = mock.Mock(status_code=401, json=lambda: {})
        with mock.patch.dict(_os.environ, {"CLOUDINARY_CLOUD_NAME": "democloud", "CLOUDINARY_API_KEY": "123456", "CLOUDINARY_API_SECRET": "s"}), \
             mock.patch("backend.services.image_store.requests.get", return_value=bad):
            with self.assertRaises(image_store.ImageStoreError):
                image_store.list_resources("arnab/")

    # ------------------------------------------------------------ teacher controls
    def test_20_teacher_media_page_and_actions(self):
        t = self.teacher()
        html = t.get("/teacher/media").get_data(as_text=True)
        for needle in ("What is stored", "Deletions waiting", "Orphaned images"):
            self.assertIn(needle, html)
        old = (datetime.utcnow() - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._listing([{"public_id": "arnab/orphan/zzz", "created_at": old}]):
            self.post(t, "/teacher/media/orphans/scan")
            self.assertIn("arnab/orphan/zzz", t.get("/teacher/media").get_data(as_text=True))
            with mock.patch("backend.services.image_store.destroy") as d:
                self.post(t, "/teacher/media/orphans/delete")
                d.assert_called_once_with("arnab/orphan/zzz")
        self.assertEqual(self.post(t, "/teacher/media/retry").status_code, 302)

    def test_21_students_and_visitors_cannot_use_the_media_tools(self):
        for cl in (self.student(), self.app.test_client()):
            self.assertEqual(cl.get("/teacher/media").status_code, 302)
            with mock.patch("backend.services.image_store.destroy") as d, \
                 mock.patch("backend.services.image_store.list_resources", return_value=([], False)):
                cl.post("/teacher/media/orphans/delete", data={"csrf_token": CSRF})
                d.assert_not_called()

    def test_22_every_image_upload_path_uses_the_one_cloudinary_store(self):
        """Static guard: user-uploaded pictures only reach Cloudinary through image_store/image_service."""
        root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        offenders = []
        for base, _, files in _os.walk(_os.path.join(root, "backend")):
            for f in files:
                if f.endswith(".py"):
                    body = open(_os.path.join(base, f), encoding="utf-8").read()
                    if "api.cloudinary.com" in body and f not in ("image_store.py",):
                        offenders.append(f)
                    for bad in (".save(os.path.join", "static/uploads", "uploads/images"):
                        if bad in body and f not in ("note_storage.py",):
                            offenders.append(f + ":" + bad)
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
