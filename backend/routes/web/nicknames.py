"""Private contact nicknames. Owner is always the session student."""
import json
from flask import request, session
from backend.core import app
from backend.services import chat_service as chat
from backend.utils.api_response import fail, ok, student_api

def _names(me):
    with chat.get_db() as conn:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT target_student_id, nickname FROM student_contact_names WHERE owner_student_id=?", (me,))}

@app.route("/api/chat/nickname/<int:cid>", methods=["POST"])
@student_api
def api_chat_nickname(cid):
    if session.get("impersonating"):
        return fail("readonly", "Read-only while viewing as a student.", 403)
    me = session["student_id"]
    nick = (request.get_json(silent=True) or {}).get("nickname")
    if not isinstance(nick, str) or len(nick.strip()) > 40:
        return fail("bad_request", "Nickname must be 40 characters or fewer.", 400)
    nick = " ".join(nick.split())
    try:
        with chat.get_db() as conn:
            other = chat._other(chat._member(conn, me, cid), me)
            if other == chat.teacher_row_id(conn):
                return fail("forbidden", "The verified name cannot be changed.", 403)
            if nick:
                conn.execute("INSERT INTO student_contact_names (owner_student_id,target_student_id,nickname) VALUES (?,?,?) "
                             "ON CONFLICT(owner_student_id,target_student_id) DO UPDATE SET nickname=excluded.nickname, "
                             "updated_at=CURRENT_TIMESTAMP", (me, other, nick))
            else:
                conn.execute("DELETE FROM student_contact_names WHERE owner_student_id=? AND target_student_id=?", (me, other))
            conn.commit()
    except chat.ChatError as exc:
        return fail(exc.code, exc.message, exc.status)
    return ok({"nickname": nick})

@app.after_request
def apply_nicknames(resp):
    """Swap names in this student's own chat JSON. (People search still matches real names.)"""
    me = session.get("student_id")
    if not me or not request.path.startswith("/api/chat/") or not resp.is_json:
        return resp
    try:
        names = _names(me)
        if not names:
            return resp
        def walk(x, key=""):
            if isinstance(x, list):
                for v in x:
                    walk(v, key)
            elif isinstance(x, dict):
                sid = x.get("student_id") if key == "requests" else x.get("id") if key in ("peer", "people") else None
                if "name" in x and sid in names and not x.get("verified"):
                    x["name"] = names[sid]
                for k, v in x.items():
                    walk(v, k)
        data = resp.get_json()
        walk(data)
        resp.set_data(json.dumps(data))
    except Exception:
        app.logger.exception("nickname overlay failed")
    return resp
