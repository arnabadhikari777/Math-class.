"""Teacher: why is AI Auto Reply (not) working? Live service checks, per-student readiness, guardian consent."""
from flask import flash, redirect, render_template, request, url_for

from backend.ai import provider
from backend.core import app
from backend.db.connection import get_db
from backend.middleware.auth import teacher_login_required
from backend.services import ai_memory, auto_reply, consent, qdrant_store, settings_service


def _live_checks():
    out = [("Qdrant", bool(qdrant_store.health().get("ok")), str(qdrant_store.health().get("detail", "")))]
    for name, call in (("Embedding", lambda: provider.embed(["health check"])),
                       ("Language model", lambda: provider.ask("Reply OK", [{"role": "user", "text": "OK"}]))):
        try:
            call()
            out.append((name, True, ""))
        except Exception as exc:          # show the kind of error only, never keys or response bodies
            out.append((name, False, "%s %s" % (type(exc).__name__, getattr(exc, "code", ""))))
    return out


def _missing(conn, sid, stu):
    prefs = settings_service.get(conn, sid)
    need = [(stu["is_verified"] and not stu["is_blocked"], "account verified/unblocked নয়"),
            (consent.active(conn, sid, "terms"), "Settings > সম্মতি: শর্তাবলি"),
            (consent.active(conn, sid, "ai_processing"), "Settings > সম্মতি: AI Data Processing"),
            (prefs.get("ai_chat_memory"), "Settings: AI chat memory switch"),
            (not ai_memory.guardian_required() or conn.execute(
                "SELECT 1 FROM ai_guardian_consent WHERE student_id=?", (sid,)).fetchone(), "Guardian সম্মতি")]
    reply = [(consent.active(conn, sid, "auto_reply"), "Settings > সম্মতি: AI Auto Reply"),
             (prefs.get("chat_ai_auto_reply"), "Settings: AI Auto Reply switch")]
    return [t for ok, t in need if not ok], [t for ok, t in reply if not ok]


@app.route("/teacher/ai-status", methods=["GET", "POST"])
@teacher_login_required
def teacher_ai_status():
    checks = []
    with get_db() as conn:
        if request.method == "POST" and request.form.get("guardian"):
            sid = request.form.get("guardian", type=int)
            if request.form.get("confirm") != "1":
                flash("আগে নিশ্চিত করুন যে guardian-এর লিখিত সম্মতি আপনার কাছে আছে।", "error")
            elif conn.execute("SELECT 1 FROM students WHERE id=?", (sid,)).fetchone():
                conn.execute("INSERT OR IGNORE INTO ai_guardian_consent VALUES (?, datetime('now'))", (sid,))
                consent_row = (sid, consent.VERSION)
                conn.execute("INSERT INTO consent_events (student_id,kind,granted,version,created_at) "
                             "VALUES (?,'guardian',1,?,datetime('now'))", consent_row)
                conn.commit()
            return redirect(url_for("teacher_ai_status"))
        if request.method == "POST" and request.form.get("run"):
            done = auto_reply.process_due(limit=3)
            flash("ফলাফল: " + (", ".join(done) if done else "এই মুহূর্তে পাঠানোর মতো কিছু নেই (৬০ সেকেন্ড অপেক্ষা করুন)"), "success")
            return redirect(url_for("teacher_ai_status"))
        students = []
        for s in conn.execute("SELECT id,name,is_verified,is_blocked FROM students "
                              "WHERE COALESCE(is_archived,0)=0 ORDER BY name").fetchall():
            memory, reply = _missing(conn, s["id"], s)
            students.append({"id": s["id"], "name": s["name"], "memory": memory, "reply": reply,
                             "guardian": "Guardian সম্মতি" in memory})
        jobs = conn.execute("SELECT j.status, j.reason, j.created_at, s.name, p.name AS sender FROM ai_reply_jobs j "
                            "JOIN students s ON s.id=j.student_id "
                            "LEFT JOIN chat_messages m ON m.id=j.message_id LEFT JOIN students p ON p.id=m.sender_id ORDER BY j.created_at DESC LIMIT 10").fetchall()
    if request.method == "POST":
        checks = _live_checks()
    return render_template("teacher/ai_status.html", students=students, jobs=jobs, checks=checks,
                           enabled=ai_memory.globally_enabled() and auto_reply.globally_enabled())
