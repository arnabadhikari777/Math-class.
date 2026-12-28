# -*- coding: utf-8 -*-
"""Teacher-granted, one-way live camera + microphone viewing (owner -> viewer only).
Every rule is enforced here; the browser is never trusted. Nothing is recorded or stored: only who may watch whom, who
agreed and when. Media travels peer to peer (or through TURN) and never touches this server."""
import base64, hashlib, hmac, json, os, re, secrets, time
import urllib.request
from urllib.parse import urlsplit

from backend.db.connection import get_db
from backend.security import events
from backend.services.chat_service import _ELIGIBLE, TEACHER_KEY

REQUEST_SECONDS = 60
TOKEN_SECONDS = 60
LIVE = ("requested", "approved")
MEDIA = "audio+video"          # what a viewer receives; shown to the owner in the consent text


def session_seconds():
    """Length of one approved session (CAMERA_SESSION_MINUTES, default 30, 5-60). After it ends a new request and a
    new Allow are needed, so consent never lasts longer than the owner agreed to."""
    try:
        minutes = int(os.environ.get("CAMERA_SESSION_MINUTES", "30"))
    except ValueError:
        minutes = 30
    return max(5, min(60, minutes)) * 60


class CameraError(Exception):
    def __init__(self, code, message, status=403):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


_NETLOC = re.compile(r"^(\[[0-9A-Fa-f:]+\]|[A-Za-z0-9.-]+)(:\d{1,5})?$")
_SCHEMES = {"https": "https", "wss": "https", "http": "http", "ws": "http"}


def engine_url():
    """CAMERA_ENGINE_URL as a plain http(s) origin, or "" when unset or invalid (the feature is then off).
    https / wss / a bare host name all mean TLS; a path or query is dropped because the engine serves from its root."""
    raw = os.environ.get("CAMERA_ENGINE_URL", "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    scheme = _SCHEMES.get(parts.scheme.lower())
    if not scheme or not _NETLOC.match(parts.netloc):
        return ""
    return scheme + "://" + parts.netloc


def _secret():
    return os.environ.get("CAMERA_HMAC_SECRET", "").strip().encode("utf-8")   # the engine trims too


def enabled():
    return bool(engine_url()) and len(_secret()) >= 32


def _audit(kind, detail):
    events.log_event("camera_" + kind, "info", detail)


def _post(url, body, headers, timeout):
    """One tiny HTTP POST. Separate function so tests can replace it."""
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL comes from the operator's .env
        return resp.status


def notify_engine(session_ids, reason):
    """Best effort: tell the camera engine to cut these sessions NOW (signed server-to-server call), so both browsers
    stop immediately. If it cannot be reached the browsers still stop at their next status check (a few seconds) and the
    engine refuses every new token - so this call only makes revocation faster, never possible."""
    base = engine_url()
    if not base or not session_ids:
        return 0
    done = 0
    for sid in list(session_ids)[:10]:
        body = json.dumps({"call_id": sid, "reason": reason, "ts": int(time.time())}, separators=(",", ":")).encode("utf-8")
        sig = hmac.new(_secret(), b"revoke\n" + body, hashlib.sha256).hexdigest()
        try:
            _post(base + "/revoke", body, {"Content-Type": "application/json", "X-Camera-Signature": sig}, 2.5)
            done += 1
        except Exception as exc:  # noqa: BLE001 - never let a network problem break revocation in the database
            _audit("engine_revoke_failed", "session=%s error=%s" % (sid, type(exc).__name__))
    return done


def _expire(conn, now):
    conn.execute("UPDATE camera_sessions SET status='expired', ended_at=? WHERE status IN (?,?) AND expires_at<=?",
                 (now,) + LIVE + (now,))
    # A blocked, archived or unverified student can neither share nor watch, even in a session already approved.
    ok = "SELECT s.id FROM students s WHERE " + _ELIGIBLE
    conn.execute("UPDATE camera_sessions SET status='revoked', revoked_at=?, ended_at=? WHERE status IN (?,?) "
                 "AND (viewer_id NOT IN (" + ok + ") OR owner_id NOT IN (" + ok + "))", (now, now) + LIVE)


def _eligible(conn, *ids):
    """True when every id is a real, verified, unblocked, unarchived student (never the reserved teacher chat row)."""
    marks = ",".join("?" * len(ids))
    found = conn.execute("SELECT COUNT(*) FROM students s WHERE s.id IN (" + marks + ") AND s.email!=? AND " + _ELIGIBLE,
                         tuple(ids) + (TEACHER_KEY,)).fetchone()[0]
    return found == len(ids)


def eligible_students():
    with get_db() as conn:
        return conn.execute("SELECT s.id, s.name, s.class_name, s.roll FROM students s WHERE s.email!=? AND " + _ELIGIBLE +
                            " ORDER BY s.class_name, s.name", (TEACHER_KEY,)).fetchall()


def _grant_for(conn, viewer, owner, now):
    if not _eligible(conn, viewer, owner):
        return None
    return conn.execute("SELECT * FROM camera_grants WHERE viewer_id=? AND owner_id=? AND revoked_at IS NULL "
                        "AND expires_at>? ORDER BY expires_at DESC", (viewer, owner, now)).fetchone()


def grant(viewer, owner, minutes):
    now = int(time.time())
    if viewer == owner or not 1 <= minutes <= 1440:
        raise CameraError("bad_request", "Choose two different students and 1-1440 minutes.", 400)
    with get_db() as conn:
        if not _eligible(conn, viewer, owner):
            raise CameraError("not_found", "Student not found.", 404)
        conn.execute("INSERT INTO camera_grants (viewer_id, owner_id, created_at, expires_at) VALUES (?,?,?,?)",
                     (viewer, owner, now, now + minutes * 60))
    _audit("grant", "viewer=%d owner=%d minutes=%d" % (viewer, owner, minutes))


def revoke(grant_id):
    now = int(time.time())
    with get_db() as conn:
        g = conn.execute("SELECT * FROM camera_grants WHERE id=?", (grant_id,)).fetchone()
        if g is None:
            return
        # Revoke the whole pair, so an older overlapping grant cannot keep access alive.
        pair = (g["viewer_id"], g["owner_id"])
        live = [r["id"] for r in conn.execute("SELECT id FROM camera_sessions WHERE viewer_id=? AND owner_id=? AND status IN (?,?)",
                                              pair + LIVE).fetchall()]
        conn.execute("UPDATE camera_grants SET revoked_at=? WHERE viewer_id=? AND owner_id=? AND revoked_at IS NULL", (now,) + pair)
        conn.execute("UPDATE camera_sessions SET status='revoked', revoked_at=?, ended_at=? "
                     "WHERE viewer_id=? AND owner_id=? AND status IN (?,?)", (now, now) + pair + LIVE)
    _audit("revoke", "viewer=%d owner=%d live_sessions=%d" % (pair + (len(live),)))
    notify_engine(live, "teacher_revoked")


def active_grants():
    now = int(time.time())
    with get_db() as conn:
        _expire(conn, now)
        return conn.execute(
            "SELECT g.id, g.expires_at, v.name AS viewer, o.name AS owner, "
            "(SELECT s.status FROM camera_sessions s WHERE s.viewer_id=g.viewer_id AND s.owner_id=g.owner_id "
            " AND s.status IN ('requested','approved') ORDER BY s.created_at DESC LIMIT 1) AS live "
            "FROM camera_grants g JOIN students v ON v.id=g.viewer_id JOIN students o ON o.id=g.owner_id "
            "WHERE g.revoked_at IS NULL AND g.expires_at>? ORDER BY g.id DESC", (now,)).fetchall()


def _peer(conn, me, cid):
    row = conn.execute("SELECT * FROM chat_conversations WHERE id=?", (cid,)).fetchone()
    if row is None or me not in (row["user_low"], row["user_high"]):
        raise CameraError("not_found", "Conversation not found.", 404)
    return row["user_high"] if me == row["user_low"] else row["user_low"]


def _view(conn, me, s):
    if s is None:
        return None
    role = "owner" if me == s["owner_id"] else "viewer"
    other = s["viewer_id"] if role == "owner" else s["owner_id"]
    name = conn.execute("SELECT name FROM students WHERE id=?", (other,)).fetchone()
    return {"id": s["id"], "role": role, "status": s["status"], "peer_name": name["name"] if name else "",
            "media": MEDIA, "expires_at": s["expires_at"]}


def state(me, cid=None, sid=None):
    now = int(time.time())
    out = {"can_view": False, "incoming": None, "session": None}
    with get_db() as conn:
        _expire(conn, now)
        if cid:
            out["can_view"] = _grant_for(conn, me, _peer(conn, me, cid), now) is not None
        out["incoming"] = _view(conn, me, conn.execute(
            "SELECT * FROM camera_sessions WHERE owner_id=? AND status='requested'", (me,)).fetchone())
        if sid:
            out["session"] = _view(conn, me, conn.execute(
                "SELECT * FROM camera_sessions WHERE id=? AND (viewer_id=? OR owner_id=?)", (sid, me, me)).fetchone())
    return out


def request(me, cid):
    now = int(time.time())
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")          # two simultaneous requests must not both pass the "busy" check
        _expire(conn, now)
        owner = _peer(conn, me, cid)
        g = _grant_for(conn, me, owner, now)
        if g is None:
            raise CameraError("no_permission", "Your teacher has not given you this permission.")
        if conn.execute("SELECT 1 FROM camera_sessions WHERE status IN (?,?) AND (owner_id IN (?,?) OR viewer_id IN (?,?))",
                        LIVE + (me, owner, me, owner)).fetchone():
            raise CameraError("busy", "A camera request is already in progress.", 409)
        sid = secrets.token_hex(16)
        conn.execute("INSERT INTO camera_sessions (id, grant_id, viewer_id, owner_id, status, created_at, expires_at) "
                     "VALUES (?,?,?,?,'requested',?,?)",
                     (sid, g["id"], me, owner, now, min(now + REQUEST_SECONDS, g["expires_at"])))
    _audit("request", "viewer=%d owner=%d" % (me, owner))
    return sid


def answer(me, sid, allow):
    now = int(time.time())
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")          # a revoke or Cancel cannot slip in between the check and the update
        _expire(conn, now)
        s = conn.execute("SELECT * FROM camera_sessions WHERE id=? AND owner_id=? AND status='requested'", (sid, me)).fetchone()
        if s is None:
            raise CameraError("gone", "This request is no longer active.", 410)
        g = _grant_for(conn, s["viewer_id"], me, now)
        if allow and g is None:
            raise CameraError("no_permission", "The permission has ended.")
        if allow:
            conn.execute("UPDATE camera_sessions SET status='approved', approved_at=?, expires_at=? WHERE id=?",
                         (now, min(now + session_seconds(), g["expires_at"]), sid))
        else:
            conn.execute("UPDATE camera_sessions SET status='denied', denied_at=?, ended_at=? WHERE id=?", (now, now, sid))
    _audit("approve" if allow else "deny", "viewer=%d owner=%d media=%s" % (s["viewer_id"], me, MEDIA))


def end(me, sid):
    """Either participant stops the session. The browsers also hang up themselves; this makes the server state final."""
    with get_db() as conn:
        cur = conn.execute("UPDATE camera_sessions SET status='ended', ended_at=? WHERE id=? AND (viewer_id=? OR owner_id=?) "
                           "AND status IN (?,?)", (int(time.time()), sid, me, me) + LIVE)
        changed = cur.rowcount
    if changed:
        _audit("end", "session_by=%d" % me)
        notify_engine([sid], "stopped")


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def token(me, sid):
    """One-use signed token for the engine. owner = 'caller' (only publisher), viewer = 'callee'."""
    now = int(time.time())
    with get_db() as conn:
        _expire(conn, now)
        s = conn.execute("SELECT * FROM camera_sessions WHERE id=? AND (viewer_id=? OR owner_id=?) AND status='approved'",
                         (sid, me, me)).fetchone()
        if s is None or _grant_for(conn, s["viewer_id"], s["owner_id"], now) is None:
            raise CameraError("gone", "This camera session is not active.", 410)
        cid = conn.execute("SELECT id FROM chat_conversations WHERE user_low=? AND user_high=?",
                           tuple(sorted((s["viewer_id"], s["owner_id"])))).fetchone()
    owner = me == s["owner_id"]
    claims = {"v": 1, "uid": me, "pid": s["viewer_id"] if owner else s["owner_id"], "cid": cid["id"] if cid else 0,
              "type": "camera", "call_id": sid, "role": "caller" if owner else "callee", "jti": secrets.token_hex(16),
              "iat": now, "exp": now + TOKEN_SECONDS, "until": s["expires_at"]}
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    return body + "." + _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
