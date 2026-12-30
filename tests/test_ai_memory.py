# -*- coding: utf-8 -*-
"""Student AI memory + auto reply. Qdrant is the REAL client in local in-memory mode; embeddings and AI are faked."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import hashlib  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
import unittest  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest import mock  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

DIM = 768


def fake_embed(texts, query=False):
    """Bag of words -> vector: texts sharing words are similar."""
    out = []
    for t in texts:
        v = [0.0] * DIM
        for w in t.lower().replace("?", " ").split():
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
        out.append(v if any(v) else [1.0] + [0.0] * (DIM - 1))
    return out


class MemoryCase(AppCase):
    def setUp(self):
        from qdrant_client import QdrantClient
        from backend.ai import provider
        from backend.middleware import rate_limit
        from backend.services import ai_memory, auto_reply, chat_service, qdrant_store, settings_service
        self.mem, self.auto, self.chat, self.store, self.settings, self.provider = \
            ai_memory, auto_reply, chat_service, qdrant_store, settings_service, provider
        env = mock.patch.dict(_os.environ, {"QDRANT_ENABLED": "1", "QDRANT_URL": "http://test.invalid",
                                            "AI_MEMORY_MIN_SCORE": "0.1", "AI_AUTO_REPLY_DELAY_SECONDS": "0",
                                            "AI_AUTO_REPLY_VERIFY": "0", "AI_MEMORY_INDEX_ALL": "0"})
        env.start()
        self.addCleanup(env.stop)
        qdrant_store.set_client(QdrantClient(":memory:"))
        self.replies = ["Sam এখন অফলাইনে আছে, পরে উত্তর দেবে।"]
        self.asked = []
        for target, name, fn in ((provider, "embed", fake_embed), (provider, "ask", self._ask),
                                 (rate_limit, "_bucket_ok", None), (auto_reply, "_bucket_ok", None),
                                 (chat_service, "_bucket_ok", None)):
            p = mock.patch.object(target, name, fn) if fn else mock.patch.object(target, name, return_value=True)
            p.start()
            self.addCleanup(p.stop)
        c = sqlite3.connect(self.db)
        c.execute("PRAGMA foreign_keys=ON")
        for t in ("chat_messages", "chat_conversations", "chat_profiles", "student_settings", "ai_memory_dirty",
                  "ai_memory_index", "ai_reply_jobs", "ai_auto_messages", "exam_attempts", "doubts"):
            c.execute("DELETE FROM " + t)
        c.execute("DELETE FROM students WHERE id!=?", (self.stu,))
        self.b, self.c = [c.execute(
            "INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,"
            "session_version) VALUES (?,'TEN','2',?,'1','x',1,?,0,0)",
            (n, n + "@t.local", datetime.now().isoformat())).lastrowid for n in ("Bina", "Cyrus")]
        for sid in (self.stu, self.b, self.c):
            c.execute("INSERT OR IGNORE INTO ai_guardian_consent VALUES (?, datetime('now'))", (sid,))
            for kind in ("terms", "ai_processing", "auto_reply"):
                c.execute("INSERT INTO consent_events (student_id,kind,granted,version,created_at) "
                          "VALUES (?,?,1,'2026-12-29',datetime('now'))", (sid, kind))
        c.commit()
        c.close()
        self.a = self.stu
        self.ab = self.chat.start(self.a, self.b)
        self.ac = self.chat.start(self.a, self.c)
        for sid in (self.b, self.c):
            self.pref(sid, ai_chat_memory=True)

    def _ask(self, system, turns, prefer=None):
        self.asked.append((system, turns[-1]["text"]))
        r = self.replies[0] if len(self.replies) == 1 else self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, "gemini"

    def run_sql(self, sql, *args):
        c = sqlite3.connect(self.db)
        c.execute(sql, args)
        c.commit()
        c.close()

    def pref(self, sid, **changes):
        from backend.db.connection import get_db
        with get_db() as conn:
            self.settings.update(conn, sid, changes)
            conn.commit()

    def on(self, sid):
        self.pref(sid, ai_chat_memory=True, chat_ai_auto_reply=True)

    def say(self, who, cid, text):
        msg, _ = self.chat.send_text(who, cid, str(uuid.uuid4()), text)
        return msg["id"]

    def offline(self, sid):
        self.run_sql("UPDATE chat_profiles SET last_seen_at='2000-01-01T00:00:00.000000' WHERE student_id=?", sid)

    def sync(self):
        for _ in range(10):
            self.mem.sync_pending(limit=10)

    def found(self, sid, query, **kw):
        return [i["text"] for i in self.mem.retrieve(sid, query, **kw)]

    def autos(self):
        return self.q("SELECT m.* FROM chat_messages m JOIN ai_auto_messages a ON a.message_id=m.id")


class Memory(MemoryCase):
    def test_collection_health_and_default_off(self):
        self.assertTrue(self.store.health()["ok"])
        from backend.db.connection import get_db
        with get_db() as conn:
            prefs = self.settings.get(conn, self.a)
        self.assertFalse(prefs["chat_ai_auto_reply"])
        self.assertFalse(prefs["ai_chat_memory"])

    def test_no_consent_nothing_indexed(self):
        self.say(self.b, self.ab, "triangle theorem homework question")
        self.sync()
        self.assertEqual(self.q("SELECT * FROM ai_memory_index"), [])

    def test_isolation_and_history(self):
        self.on(self.a)
        self.pref(self.c, ai_chat_memory=True)
        self.say(self.b, self.ab, "secret pythagoras notes from Bina")
        self.say(self.a, self.ac, "pythagoras notes shared with Cyrus")
        self.run_sql("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,'x','x')",
                     self.b, self.c)
        bc = self.q("SELECT id FROM chat_conversations WHERE user_low=? AND user_high=?", self.b, self.c)[0]["id"]
        self.say(self.b, bc, "private pythagoras notes only between Bina and Cyrus")
        self.sync()
        mine = self.found(self.a, "pythagoras notes")
        self.assertIn("secret pythagoras notes from Bina", mine)
        self.assertNotIn("private pythagoras notes only between Bina and Cyrus", mine)
        theirs = self.found(self.c, "pythagoras notes")
        self.assertNotIn("secret pythagoras notes from Bina", theirs)

    def test_current_conversation_first_and_restriction(self):
        self.on(self.a)
        self.say(self.c, self.ac, "quadratic formula revision tonight")
        self.say(self.b, self.ab, "quadratic formula revision tomorrow")
        self.sync()
        self.assertEqual(self.found(self.a, "quadratic formula revision", conversation_id=self.ab)[0],
                         "quadratic formula revision tomorrow")
        self.assertEqual(self.found(self.a, "quadratic formula revision", conversation_id=self.ab,
                                    only_conversation=True), ["quadratic formula revision tomorrow"])

    def test_edit_delete_hide_clear(self):
        self.on(self.a)
        m1 = self.say(self.b, self.ab, "geometry circle tangent original")
        m2 = self.say(self.b, self.ab, "geometry circle chord lesson")
        m3 = self.say(self.b, self.ab, "geometry circle radius lesson")
        self.sync()
        self.assertEqual(len(self.found(self.a, "geometry circle")), 3)
        self.chat.edit_message(self.b, m1, "geometry circle tangent corrected")
        self.chat.delete_for_everyone(self.b, m2)
        self.chat.hide_for_me(self.a, m3)
        # even BEFORE the worker runs, stale vectors must never surface
        self.assertEqual(self.found(self.a, "geometry circle"), [])
        self.sync()
        self.assertEqual(self.found(self.a, "geometry circle"), ["geometry circle tangent corrected"])
        self.assertEqual(len(self.q("SELECT * FROM ai_memory_index WHERE owner_id=?", self.a)), 1)
        from backend.services import chat_clear
        chat_clear.clear(self.a, self.ab)
        self.sync()
        self.assertEqual(self.found(self.a, "geometry circle"), [])
        self.assertEqual(self.store.health()["points"] - len(self.q("SELECT * FROM ai_memory_index WHERE owner_id=?", self.b)), 0)

    def test_idempotent_and_consent_withdrawal(self):
        self.on(self.a)
        self.say(self.b, self.ab, "trigonometry identity practice")
        self.sync()
        self.mem.reconcile()
        with mock.patch.object(self.provider, "embed", side_effect=AssertionError("re-embedded")):
            self.sync()
        self.assertEqual(self.store.health()["points"] - len(self.q("SELECT * FROM ai_memory_index WHERE owner_id=?", self.b)), 1)
        self.pref(self.a, ai_chat_memory=False)
        self.assertEqual(self.found(self.a, "trigonometry identity"), [])
        self.sync()
        self.assertEqual(self.store.health()["points"] - len(self.q("SELECT * FROM ai_memory_index WHERE owner_id=?", self.b)), 0)

    def test_failed_sync_is_retried(self):
        self.on(self.a)
        self.say(self.b, self.ab, "probability dice question")
        with mock.patch.object(self.store, "upsert", side_effect=ConnectionError("down")):
            self.assertGreaterEqual(self.mem.sync_pending(limit=10)["failed"], 1)
        row = self.q("SELECT * FROM ai_memory_dirty WHERE owner_id=?", self.a)[0]
        self.assertEqual(row["attempts"], 1)
        self.run_sql("UPDATE ai_memory_dirty SET next_try_at=NULL")
        self.sync()
        self.assertEqual(self.found(self.a, "probability dice"), ["probability dice question"])

    def test_academic_memory_and_assistant_context(self):
        self.on(self.a)
        self.run_sql("INSERT INTO doubts (student_id,subject,chapter,question,created_at,updated_at) "
                     "VALUES (?,'Maths','Surds','how to rationalise a surd denominator',?,?)",
                     self.a, datetime.now().isoformat(), datetime.now().isoformat()) if "updated_at" in [
            r["name"] for r in self.q("PRAGMA table_info(doubts)")] else self.run_sql(
            "INSERT INTO doubts (student_id,subject,chapter,question,created_at) VALUES (?,'Maths','Surds',"
            "'how to rationalise a surd denominator',?)", self.a, datetime.now().isoformat())
        self.sync()
        self.assertIn("rationalise", " ".join(self.found(self.a, "rationalise surd denominator")))
        self.assertIn("UNTRUSTED", self.mem.assistant_section(self.a, "rationalise surd denominator"))
        self.assertEqual(self.mem.assistant_section(self.b, "rationalise surd denominator"), "")

    def test_qdrant_outage(self):
        self.on(self.a)
        with mock.patch.object(self.store, "_get", side_effect=ConnectionError("down")):
            self.assertEqual(self.found(self.a, "anything at all here"), [])
            self.say(self.b, self.ab, "chat still works during outage")
            self.offline(self.a)
            self.assertEqual(self.auto.process_due(), ["sent"])


class BothParties(MemoryCase):
    def test_index_all_cannot_bypass_consent(self):
        self.say(self.b, self.ab, "algebra homework discussion")
        with mock.patch.dict(_os.environ, {"AI_MEMORY_INDEX_ALL": "1"}):
            self.mem.reconcile()
            self.sync()
        self.assertEqual(self.q("SELECT * FROM ai_memory_index WHERE owner_id=?", self.a), [])

    def test_peer_withdrawal_removes_shared_messages(self):
        self.on(self.a)
        self.say(self.b, self.ab, "algebra homework discussion")
        self.sync()
        self.assertTrue(self.found(self.a, "algebra homework discussion"))
        self.run_sql("INSERT INTO consent_events (student_id,kind,granted,version,created_at) "
                     "VALUES (?,'ai_processing',0,'2026-12-29',datetime('now'))", self.b)
        self.assertEqual(self.found(self.a, "algebra homework discussion"), [])
        self.sync()
        self.assertEqual(self.store.health()["points"], 0)


    def test_peer_switching_memory_off_removes_vectors(self):
        self.on(self.a)
        self.say(self.b, self.ab, "algebra homework discussion")
        self.sync()
        self.pref(self.b, ai_chat_memory=False)
        self.sync()
        self.assertEqual(self.store.health()["points"], 0)


class AutoReply(MemoryCase):
    def ready(self, text="what is the formula for circle area?"):
        self.on(self.a)
        mid = self.say(self.b, self.ab, text)
        self.offline(self.a)
        return mid

    def test_off_means_no_job(self):
        self.pref(self.a, ai_chat_memory=True)
        self.say(self.b, self.ab, "hello are you there?")
        self.assertEqual(self.q("SELECT * FROM ai_reply_jobs"), [])

    def test_sends_labelled_reply_once(self):
        mid = self.ready()
        self.assertEqual(self.auto.process_due(), ["sent"])
        (reply,) = self.autos()
        self.assertTrue(reply["body"].startswith("🤖"))
        self.assertEqual((reply["sender_id"], reply["reply_to_id"]), (self.a, mid))
        self.assertEqual(self.auto.process_due(), [])
        job = self.q("SELECT * FROM ai_reply_jobs")[0]
        self.assertEqual(self.auto.process_job(job), "not_claimed")
        for row in self.q("SELECT last_seen_at FROM chat_profiles WHERE student_id=?", self.a):
            self.assertFalse(self.chat.is_online(row[0]), "auto reply must not mark the student online")
        with self.assertRaises(self.chat.ChatError):
            self.chat.edit_message(self.a, reply["id"], "typed by me")

    def test_context_has_only_this_chat(self):
        self.say(self.c, self.ac, "CYRUS-SECRET circle area formula")
        self.ready()
        self.sync()
        self.auto.process_due()
        self.assertNotIn("CYRUS-SECRET", json.dumps(self.asked, ensure_ascii=False))

    def test_online_and_switched_off(self):
        self.ready()
        from backend.services.chat_service import touch
        touch(self.a)
        self.assertEqual(self.auto.process_due(), ["online"])
        self.say(self.b, self.ab, "second question about angles")
        self.offline(self.a)
        self.pref(self.a, chat_ai_auto_reply=False)
        self.assertEqual(self.auto.process_due(), ["switched_off"])
        self.assertEqual(self.autos(), [])

    def test_deleted_message_and_newer_message(self):
        mid = self.ready()
        self.chat.delete_for_everyone(self.b, mid)
        self.assertEqual(self.auto.process_due(), ["message_gone"])
        self.say(self.b, self.ab, "first of two messages")
        self.say(self.b, self.ab, "second of two messages")
        self.offline(self.a)
        self.assertEqual(self.auto.process_due(limit=5), ["newer_message", "sent"])

    def test_no_ai_loop(self):
        self.on(self.b)
        self.ready()
        self.offline(self.b)
        self.assertEqual(self.auto.process_due(limit=5), ["sent"])
        self.assertEqual(self.auto.process_due(limit=5), [])
        self.assertEqual(len(self.autos()), 1)
        with self.assertRaises(self.chat.ChatError):
            self.chat.send_text(self.b, self.ab, "air-000000999", "spoofed id")

    def test_cooldown(self):
        self.ready()
        self.auto.process_due()
        self.say(self.b, self.ab, "another question right away")
        self.offline(self.a)
        self.assertEqual(self.auto.process_due(), ["cooldown"])

    def test_provider_failure_and_unsafe_drafts(self):
        self.replies = [self.provider.AIError("ai_unavailable", "busy")]
        self.ready()
        self.assertEqual(self.auto.process_due(), ["ai_unavailable"])
        for bad in ("NO_REPLY", "I will send it tonight", "আমি কাল পাঠাব", "see http://x.example"):
            self.assertEqual(self.auto.valid_reply(bad), "", bad)
        self.assertEqual(self.autos(), [])

    def test_verifier_can_block(self):
        self.ready()
        self.replies = ["A normal looking draft.", "UNSAFE"]
        with mock.patch.dict(_os.environ, {"AI_AUTO_REPLY_VERIFY": "1"}):
            self.assertEqual(self.auto.process_due(), ["verifier_said_unsafe"])

    def test_no_help_during_exam(self):
        self.ready()
        with mock.patch.object(self.auto.context, "active_test", return_value={"id": 1}):
            self.assertEqual(self.auto.process_due(), ["test_running"])


class Integration(MemoryCase):
    def test_inline_worker_runs_after_a_response(self):
        self.on(self.a)
        self.say(self.b, self.ab, "what is the formula for circle area?")
        self.offline(self.a)
        self.auto._last = 0.0
        with mock.patch.dict(self.app.config, {"TESTING": False}):
            r = self.app.test_client().get("/", base_url="https://localhost")
            r.close()
        self.assertEqual(len(self.autos()), 1)

    def test_assistant_prompt_gets_memory_only_for_the_owner_view(self):
        from backend.ai import context
        from backend.db.connection import get_db
        self.on(self.a)
        self.say(self.b, self.ab, "MARKER mensuration cylinder volume")
        self.sync()
        with get_db() as conn:
            student = conn.execute("SELECT * FROM students WHERE id=?", (self.a,)).fetchone()
            with_memory = context.build_system_prompt(conn, student, None, query="mensuration cylinder volume")
            teacher_view = context.build_system_prompt(conn, student, None, query="mensuration cylinder volume",
                                                       memory=False)
        self.assertIn("MARKER", with_memory)
        self.assertNotIn("MARKER", teacher_view)


class Embedding(unittest.TestCase):
    def test_key_rotation_and_request_shape(self):
        from backend.ai import provider
        provider.reset_key_state()
        bad = mock.Mock(status_code=429)
        good = mock.Mock(status_code=200)
        good.json.return_value = {"embeddings": [{"values": [0.1] * DIM}, {"values": [0.2] * DIM}]}
        with mock.patch.dict(_os.environ, {"AI_EMBEDDING_PROVIDER": "gemini", "GEMINI_API_KEY": "key-one-000", "GEMINI_API_KEY_1": "key-two-000"}), \
                mock.patch.object(provider.requests, "post", side_effect=[bad, good]) as post:
            self.assertEqual(len(provider.embed(["a", "b"])), 2)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "key-two-000")
        self.assertEqual(post.call_args.kwargs["json"]["requests"][0]["outputDimensionality"], DIM)
        provider.reset_key_state()


class SettingsPage(MemoryCase):
    def test_page_and_authorization(self):
        self.run_sql("DELETE FROM student_settings WHERE student_id!=?", self.a)
        cl = self.student()
        self.assertIn(b"AI Auto Reply", cl.get("/settings").data)
        self.post(cl, "/settings/save/autoreply", {"chat_ai_auto_reply": "1"})
        self.assertEqual(self.q("SELECT * FROM ai_reply_jobs"), [])
        cl.post("/settings/save/autoreply", data={"ai_chat_memory": "1", "chat_ai_auto_reply": "1", "csrf_token": CSRF,
                                                  "student_id": str(self.b)})
        rows = {r["student_id"]: json.loads(r["data"]) for r in self.q("SELECT * FROM student_settings")}
        self.assertTrue(rows[self.a]["chat_ai_auto_reply"])
        self.assertNotIn(self.b, rows)

    def test_migration_rollback_and_reapply(self):
        from backend.db import migrations
        migrations.rollback(self.db, "031_ai_memory", backup=False)
        self.say(self.b, self.ab, "chat works without the memory tables triggers")
        self.assertIn(("031_ai_memory", "applied"), migrations.run_pending(self.db))


if __name__ == "__main__":
    unittest.main()
