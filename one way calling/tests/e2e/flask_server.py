# -*- coding: utf-8 -*-
"""Starts the REAL Unpredictable Class Flask app (temporary copy + fresh DB) on a port, seeds students, and prints session cookies as JSON.
usage: flask_server.py PORT ENGINE_URL HMAC_SECRET     (used by harness.mjs; stops when killed)"""
import importlib, json, os, shutil, sqlite3, sys, tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
port, engine, hmac_secret = int(sys.argv[1]), sys.argv[2], sys.argv[3]
sys.path.insert(0, os.path.join(ROOT, "tests"))
tmp = tempfile.mkdtemp(prefix="mathclass-e2e-")
proj = os.path.join(tmp, "proj")
shutil.copytree(ROOT, proj, ignore=shutil.ignore_patterns("backups", ".secret_key", "__pycache__", ".env", "uploads", "node_modules", "one way calling", "hybrid-question-maker", "chat-status-engine"))
db = os.path.join(proj, "database.db")
if os.path.exists(db):
    os.remove(db)
__import__("legacy").ensure_legacy_db(db)
os.environ.update({"FORCE_HTTPS": "0", "SECRET_KEY": "e2e-" + "x" * 48, "TEACHER_USERNAME": "sir", "TEACHER_PASSWORD": "TeacherPass123",
                   "EMAIL_ADDRESS": "", "EMAIL_APP_PASSWORD": "", "CAMERA_ENGINE_URL": engine, "CAMERA_HMAC_SECRET": hmac_secret})
sys.path.insert(0, proj)
app = importlib.import_module("app").app
CSRF = "csrf-e2e-token"
c = sqlite3.connect(db)
ids, now = {}, datetime.now().isoformat()
for n in ("Amit", "Rupam", "Mallory", "Dev", "Kiran"):
    ids[n] = c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
                       " VALUES (?,'TEN',?,?,'1','x',1,?,0,0)", (n, n, n + "@t.local", now)).lastrowid
convs = {}
for a, b in (("Amit", "Rupam"), ("Dev", "Kiran"), ("Mallory", "Rupam")):
    lo, hi = sorted((ids[a], ids[b]))
    convs[a + b] = c.execute("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)", (lo, hi, now, now)).lastrowid
c.commit(); c.close()

def cookie(**kw):
    cl = app.test_client()
    with cl.session_transaction() as s:
        s.update(_csrf_token=CSRF, **kw)
    return cl.get_cookie("session").value

out = {"db": db, "csrf": CSRF, "ids": ids, "convs": convs, "teacher": cookie(is_teacher=True)}
for n, i in ids.items():
    out["cookie_" + n] = cookie(student_id=i, student_name=n, student_class="TEN", sv=0)
import logging; logging.getLogger("werkzeug").setLevel(logging.ERROR)
from werkzeug.serving import make_server
srv = make_server("127.0.0.1", port, app, threaded=True)
print("READY " + json.dumps(out), flush=True)
srv.serve_forever()
