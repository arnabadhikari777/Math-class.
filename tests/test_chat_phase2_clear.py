# -*- coding: utf-8 -*-
"""Phase 2: push acknowledgement, video upload, Clear Chat lifecycles, backup, teacher recovery, retention."""
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import unittest
import uuid
from datetime import datetime

from werkzeug.security import generate_password_hash

from appcase import AppCase, CSRF


def mp4(video=True, extra=200):
    def box(kind, body):
        return (len(body) + 8).to_bytes(4, "big") + kind + body
    return box(b"ftyp", b"isom0000") + box(b"moov", box(b"hdlr", b"0" * 8 + (b"vide" if video else b"soun"))) \
        + box(b"mdat", b"x" * extra)


class Phase2Tests(AppCase):
    def setUp(self):
        self.a, self.b = self.student("Ana"), self.student("Bob")
        self.A, self.B = self.client(self.a), self.client(self.b)
        self.cid = self.post(self.A, "/api/chat/start", {"student_id": self.b})[1]["data"]["conversation_id"]
        from backend import config
        from backend.services import chat_clear
        self.cfg, self.cc = config, chat_clear
        config.CHAT_BACKUP_DIR = os.path.join(self.tmp, "backups-test")

    def tearDown(self):
        c = sqlite3.connect(self.db)
        for t in ("chat_deletion_items", "chat_deletion_batches"):
            c.execute("DELETE FROM " + t)
        c.commit(); c.close()

    def student(self, name):
        c = sqlite3.connect(self.db)
        sid = c.execute(
            "INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
            " VALUES (?,?,?,?,?,?,1,?,0,0)", (name, "TEN", "9", uuid.uuid4().hex + "@t.local", "1",
                                              generate_password_hash("StudentPass123"), datetime.now().isoformat())).lastrowid
        c.commit(); c.close()
        return sid

    def client(self, sid):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s.update(student_id=sid, student_name="X", student_class="TEN", sv=0, _csrf_token=CSRF)
        return cl

    def post(self, cl, url, body=None):
        r = cl.post(url, json=body or {}, headers={"X-CSRFToken": CSRF})
        out = r.status_code, r.get_json()
        r.close()                                     # runs the after-response backup
        return out

    def send(self, cl, text, reply_to=None):
        st, d = self.post(cl, "/api/chat/c/%d/messages" % self.cid,
                          {"uuid": str(uuid.uuid4()), "body": text, "reply_to": reply_to})
        self.assertEqual(st, 201, d)
        return d["data"]["message"]["id"]

    def upload(self, cl, name, data, mime):
        r = cl.post("/api/chat/c/%d/attachments" % self.cid, headers={"X-CSRFToken": CSRF},
                    data={"uuid": str(uuid.uuid4()), "file": (io.BytesIO(data), name, mime)})
        return r.status_code, r.get_json()

    def history(self, cl):
        return cl.get("/api/chat/c/%d/messages" % self.cid).get_json()["data"]

    def ids(self, cl):
        return [m["id"] for m in self.history(cl)["messages"]]

    def clear(self, cl, upto=None):
        st, d = self.post(cl, "/api/chat/c/%d/clear" % self.cid, {} if upto is None else {"upto": upto})
        self.assertEqual(st, 200, d)
        return d["data"]

    def batches(self):
        return self.q("SELECT * FROM chat_deletion_batches WHERE conversation_id=? ORDER BY id", self.cid)

    def items(self, bid):
        return [r[0] for r in self.q("SELECT message_id FROM chat_deletion_items WHERE batch_id=? ORDER BY 1", bid)]

    def expire(self):
        c = sqlite3.connect(self.db)
        c.execute("UPDATE chat_deletion_batches SET purge_after='2000-01-01T00:00:00.000000'")
        c.commit(); c.close()

    # ------------------------------------------------------------ delivered
    def test_push_ack(self):
        from backend.services import chat_push_ack
        mid = self.send(self.A, "hi")
        status = lambda: self.q("SELECT status FROM chat_messages WHERE id=?", mid)[0][0]
        anon = self.app.test_client()                     # like the service worker: no cookie, no CSRF
        ack = lambda token: anon.post("/api/chat/push-ack", json={"token": token}).status_code
        self.assertEqual(status(), "sent")                # no acknowledgement = not delivered
        self.assertEqual(ack("1.2.3.bad"), 400)
        self.assertEqual(ack(chat_push_ack.make(self.b, mid, -100000)), 400)      # expired
        self.assertEqual(ack(chat_push_ack.make(self.a, mid, 600)), 200)          # the sender cannot acknowledge
        self.assertEqual(status(), "sent")
        token = chat_push_ack.make(self.b, mid, 600)
        self.assertEqual(ack(token), 200)
        first = self.q("SELECT delivered_at FROM chat_messages WHERE id=?", mid)[0][0]
        self.assertEqual((status(), ack(token)), ("delivered", 200))
        self.assertEqual(self.q("SELECT delivered_at FROM chat_messages WHERE id=?", mid)[0][0], first)
        self.post(self.B, "/api/chat/c/%d/seen" % self.cid)
        ack(token)
        self.assertEqual(status(), "seen")

    # ------------------------------------------------------------ clear + lifecycles
    def test_one_side_only_keeps_everything(self):
        m1, m2 = self.send(self.A, "one"), self.send(self.B, "two")
        self.assertFalse(self.clear(self.A)["pending"])
        self.assertFalse(self.clear(self.A)["pending"])
        self.assertEqual((self.ids(self.A), self.ids(self.B)), ([], [m1, m2]))
        self.assertEqual(len(self.batches()), 0)
        self.assertEqual(self.post(self.A, "/api/chat/messages/%d/edit" % m1, {"body": "x"})[0], 404)
        reply = self.send(self.B, "re", reply_to=m1)
        seen_by_a = [m for m in self.history(self.A)["messages"] if m["id"] == reply][0]["reply"]
        self.assertEqual((seen_by_a["gone"], seen_by_a["text"]), (True, ""))       # no leak through a quote

    def test_b_only(self):
        m1 = self.send(self.A, "one")
        self.clear(self.B)
        self.assertEqual((self.ids(self.A), self.ids(self.B)), ([m1], []))

    def test_new_messages_between_clears_and_two_lifecycles(self):
        m1 = self.send(self.A, "old")
        self.clear(self.A)
        m2 = self.send(self.B, "new after A cleared")
        self.assertTrue(self.clear(self.B)["pending"])
        first = self.batches()[0]
        self.assertEqual(self.items(first["id"]), [m1])                            # m2 is not dragged along
        self.assertEqual((self.ids(self.A), self.ids(self.B)), ([m2], []))
        self.assertFalse(self.clear(self.B)["pending"])                            # no duplicate job
        m3 = self.send(self.A, "later")
        self.clear(self.A)
        self.clear(self.B)
        self.assertEqual([self.items(b["id"]) for b in self.batches()], [[m1], [m2], [m3]])
        self.assertEqual(self.batches()[0]["purge_after"], first["purge_after"])

    def test_message_arriving_during_dialog_survives(self):
        m1 = self.send(self.A, "seen by B")
        m2 = self.send(self.A, "arrives while dialog is open")
        self.clear(self.B, upto=m1)
        self.assertEqual(self.ids(self.B), [m2])

    # ------------------------------------------------------------ video
    def test_video(self):
        st, d = self.upload(self.A, "v.mp4", mp4(), "video/mp4")
        self.assertEqual((st, d["data"]["message"]["kind"]), (201, "video"), d)
        url = d["data"]["message"]["attachment"]["url"]
        r = self.B.get(url, headers={"Range": "bytes=0-9"})
        self.assertEqual((r.status_code, len(r.data), r.mimetype), (206, 10, "video/mp4"))
        r.close()
        self.assertEqual(self.client(self.student("Cy")).get(url).status_code, 404)
        for name, data, mime in (("v.mp4", b"not a video" * 9, "video/mp4"), ("v.mp4", mp4()[:-50], "video/mp4"),
                                 ("v.mp4", mp4(video=False), "video/mp4"), ("v.mp4", mp4(), "text/html"),
                                 ("v.avi", mp4(), "video/x-msvideo"), ("v.webm", mp4(), "video/webm")):
            self.assertEqual(self.upload(self.A, name, data, mime)[0], 400, (name, mime))
        old = self.cfg.CHAT_MAX_VIDEO_SIZE_MB
        self.cfg.CHAT_MAX_VIDEO_SIZE_MB = 1
        try:
            st, d = self.upload(self.A, "big.mp4", mp4(extra=2 * 1024 * 1024), "video/mp4")
            self.assertEqual(st, 400, d)
        finally:
            self.cfg.CHAT_MAX_VIDEO_SIZE_MB = old
        from backend.services import chat_files
        self.assertFalse([n for n in os.listdir(chat_files.CHAT_FOLDER) if n.endswith(".part")])
        self.post(self.A, "/api/chat/messages/%d/delete" % self.history(self.A)["messages"][-1]["id"])

    # ------------------------------------------------------------ backup, restore, purge
    def pending_chat(self):
        m1 = self.send(self.A, "zq-secret-text")
        m2 = self.send(self.B, "answer", reply_to=m1)
        st, d = self.upload(self.A, "v.mp4", mp4(), "video/mp4")
        m3 = d["data"]["message"]["id"]
        self.clear(self.A)
        self.clear(self.B)
        return [m1, m2, m3]

    def stored_path(self, mid):
        from backend.services import chat_files
        return chat_files.path_of(self.q("SELECT attachment_file FROM chat_messages WHERE id=?", mid)[0][0])

    def test_list_restore_twice(self):
        ids = self.pending_chat()
        batch = self.batches()[0]
        folder = os.path.join(self.cfg.CHAT_BACKUP_DIR, batch["backup_name"])
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["message_ids"], ids)
        before = [tuple(r) for r in self.q("SELECT id, created_at, reply_to_id FROM chat_messages WHERE conversation_id=?", self.cid)]
        T = self.teacher()
        page = T.get("/teacher/chat-recovery").get_data(as_text=True)
        self.assertIn("Ana and Bob", page)
        self.assertIn("30 days left", page)
        self.assertNotIn("zq-secret-text", page)
        os.remove(self.stored_path(ids[2]))                                         # lost file comes back
        url = "/teacher/chat-recovery/%d/restore" % batch["id"]
        self.assertEqual(T.post(url, data={"csrf_token": CSRF}).status_code, 302)
        self.assertEqual((self.ids(self.A), self.ids(self.B)), (ids, ids))
        self.assertTrue(os.path.isfile(self.stored_path(ids[2])))
        self.assertEqual(self.cc.restore(batch["id"]), "already")
        self.assertEqual(before, [tuple(r) for r in self.q("SELECT id, created_at, reply_to_id FROM chat_messages WHERE conversation_id=?", self.cid)])
        self.assertIn("Nothing to recover", T.get("/teacher/chat-recovery").get_data(as_text=True))
        self.clear(self.A)
        self.assertEqual((self.ids(self.A), self.ids(self.B)), ([], ids))           # clearing again works
        self.assertTrue(self.clear(self.B)["pending"])

    def test_rows_missing_are_restored_from_backup(self):
        ids = self.pending_chat()
        c = sqlite3.connect(self.db)
        c.execute("DELETE FROM chat_messages WHERE id=?", (ids[1],))
        c.commit(); c.close()
        self.assertEqual(self.cc.restore(self.batches()[0]["id"]), "restored")
        self.assertEqual(self.ids(self.A), ids)

    def test_damaged_backup_is_refused(self):
        self.pending_chat()
        batch = self.batches()[0]
        files = os.path.join(self.cfg.CHAT_BACKUP_DIR, batch["backup_name"], "files")
        with open(os.path.join(files, os.listdir(files)[0]), "ab") as fh:
            fh.write(b"!")
        with self.assertRaises(self.cc.RecoveryError):
            self.cc.restore(batch["id"])
        self.assertEqual((self.batches()[0]["state"], self.ids(self.A)), ("pending", []))

    def test_retention_purge_is_complete_and_repeatable(self):
        ids = self.pending_chat()
        keep = self.send(self.A, "newer message")
        path, name = self.stored_path(ids[2]), self.batches()[0]["backup_name"]
        self.assertEqual(self.cc.run_due()["purged"], 0)                             # not expired yet
        self.expire()
        with self.assertRaises(self.cc.RecoveryError):
            self.cc.restore(self.batches()[0]["id"])
        # a separate process = what happens after a server restart
        code = ("from backend import config; from backend.bootstrap import app; "
                "from backend.services import chat_clear; print(chat_clear.run_due())")
        env = dict(os.environ, CHAT_BACKUP_DIR=self.cfg.CHAT_BACKUP_DIR)
        out = subprocess.run([sys.executable, "-c", code], cwd=self.proj, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("'purged': 1", out.stdout)
        self.assertEqual([r[0] for r in self.q("SELECT id FROM chat_messages WHERE conversation_id=?", self.cid)], [keep])
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(os.path.join(self.cfg.CHAT_BACKUP_DIR, name)))
        self.assertEqual(len(self.batches()), 0)
        self.assertEqual(self.cc.run_due()["failed"], 0)

    def test_no_backup_means_no_deletion(self):
        blocker = os.path.join(self.tmp, "a-file")
        open(blocker, "w").close()
        self.cfg.CHAT_BACKUP_DIR = blocker
        self.send(self.A, "x")
        self.clear(self.A)
        self.clear(self.B)
        self.expire()
        self.assertEqual(self.cc.run_due()["purged"], 0)
        self.assertEqual(len(self.q("SELECT 1 FROM chat_messages WHERE conversation_id=?", self.cid)), 1)
        self.cfg.CHAT_BACKUP_DIR = os.path.join(self.tmp, "backups-test")
        self.assertEqual(self.cc.run_due()["purged"], 1)

    def test_picture_backup_and_reupload(self):
        """Cloudinary is faked: the backup must hold the bytes, and a lost picture is uploaded again on restore."""
        import urllib.error
        from unittest import mock
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
        mid = self.send(self.A, "pic")
        c = sqlite3.connect(self.db)
        c.execute("UPDATE chat_messages SET kind='image', attachment_url='https://res.cloudinary.com/demo/a.png', "
                  "attachment_public_id='old', attachment_name='a.png', attachment_size=? WHERE id=?", (len(png), mid))
        c.commit(); c.close()
        with mock.patch.object(self.cc, "fetch_image", side_effect=OSError):
            self.clear(self.A)
            self.clear(self.B)
            with self.assertRaises(self.cc.RecoveryError):              # no backup -> no "successful" restore
                self.cc.restore(self.batches()[0]["id"])
        with mock.patch.object(self.cc, "fetch_image", return_value=png):
            self.assertTrue(self.cc.ensure_backup(self.batches()[0]["id"]))
        gone = urllib.error.HTTPError("u", 404, "gone", {}, None)
        with mock.patch.object(self.cc, "fetch_image", side_effect=gone), mock.patch.object(
                self.cc.image_store, "upload",
                return_value={"url": "https://res.cloudinary.com/demo/b.png", "public_id": "new"}) as up:
            self.assertEqual(self.cc.restore(self.batches()[0]["id"]), "restored")
        self.assertEqual(up.call_args[0][1], png)
        self.assertEqual(self.q("SELECT attachment_public_id FROM chat_messages WHERE id=?", mid)[0][0], "new")

    def test_image_size_limit_from_config(self):
        old = self.cfg.CHAT_MAX_IMAGE_SIZE_MB
        self.cfg.CHAT_MAX_IMAGE_SIZE_MB = 1
        try:
            st, d = self.upload(self.A, "a.png", b"\x89PNG\r\n\x1a\n" + b"0" * (1024 * 1024), "image/png")
        finally:
            self.cfg.CHAT_MAX_IMAGE_SIZE_MB = old
        self.assertEqual((st, d["error"]["code"]), (413, "too_large"), d)

    def test_access_control(self):
        self.send(self.A, "x")
        self.assertEqual(self.post(self.client(self.student("Cy")), "/api/chat/c/%d/clear" % self.cid)[0], 404)
        self.assertEqual(self.A.post("/api/chat/c/%d/clear" % self.cid, json={}).status_code, 400)  # no CSRF
        self.assertNotEqual(self.A.get("/teacher/chat-recovery").status_code, 200)


if __name__ == "__main__":
    unittest.main()
