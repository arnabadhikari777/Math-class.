# -*- coding: utf-8 -*-
"""Google OAuth 2.0 + Google Meet REST API v2 (plain ``requests``; no Google SDK needed).

Used endpoints: spaces.create, spaces.get, spaces.patch, spaces.endActiveConference.
The Meet API has NO "delete space" call. Tokens are Fernet-encrypted at rest and never leave the server.
"""
import base64
import hashlib
import json
import logging
import secrets
import time
from urllib.parse import urlencode

import requests
from cryptography.fernet import Fernet, InvalidToken

from backend import config
from backend.db.connection import get_db
from backend.utils.timeutil import now_ist_iso

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://meet.googleapis.com/v2/"
TIMEOUT = 15


class MeetError(Exception):
    """``message`` is safe to show to the teacher (it never contains a token or secret)."""
    def __init__(self, message, code="error"):
        super().__init__(message)
        self.message = message
        self.code = code


def config_problems():
    if config.GOOGLE_MEET_MOCK:
        return []
    problems = [n for n in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI",
                            "GOOGLE_TOKEN_ENCRYPTION_KEY") if not getattr(config, n)]
    if config.GOOGLE_TOKEN_ENCRYPTION_KEY:
        try:
            Fernet(config.GOOGLE_TOKEN_ENCRYPTION_KEY.encode())
        except (ValueError, TypeError):
            problems.append("GOOGLE_TOKEN_ENCRYPTION_KEY is not a valid Fernet key")
    return problems


def _cipher():
    if config_problems():
        raise MeetError("Google Meet is not configured on the server.", "config")
    return Fernet(config.GOOGLE_TOKEN_ENCRYPTION_KEY.encode())


def _enc(text):
    return _cipher().encrypt(text.encode()).decode()


def _dec(text):
    try:
        return _cipher().decrypt(text.encode()).decode()
    except InvalidToken:
        _mark_reauth()
        raise MeetError("The saved Google connection cannot be read (encryption key changed). "
                        "Please connect Google again.", "reauth")


def _row():
    with get_db() as conn:
        return conn.execute("SELECT * FROM google_oauth WHERE id=1").fetchone()


def _mark_reauth():
    with get_db() as conn:
        conn.execute("UPDATE google_oauth SET needs_reauth=1, access_token_enc=NULL, updated_at=? WHERE id=1",
                     (now_ist_iso(),))


def status():
    """State for the teacher page: mock | config | disconnected | reauth | connected."""
    if config.GOOGLE_MEET_MOCK:
        return {"state": "mock", "email": "", "problems": []}
    problems = config_problems()
    if problems:
        return {"state": "config", "email": "", "problems": problems}
    row = _row()
    if row is None:
        return {"state": "disconnected", "email": "", "problems": []}
    return {"state": "reauth" if row["needs_reauth"] else "connected",
            "email": row["account_email"] or "", "problems": []}


# ------------------------------------------------------------------ OAuth
def authorization_url():
    """Returns (url, state, pkce_verifier). The caller keeps the last two in the session."""
    _cipher()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = {"client_id": config.GOOGLE_CLIENT_ID, "redirect_uri": config.GOOGLE_REDIRECT_URI,
             "response_type": "code", "scope": " ".join(config.GOOGLE_OAUTH_SCOPES), "state": state,
             "access_type": "offline", "prompt": "consent", "code_challenge": challenge,
             "code_challenge_method": "S256"}
    return AUTH_URL + "?" + urlencode(query), state, verifier


def _token_request(data):
    data.update(client_id=config.GOOGLE_CLIENT_ID, client_secret=config.GOOGLE_CLIENT_SECRET)
    try:
        resp = requests.post(TOKEN_URL, data=data, timeout=TIMEOUT)
        body = resp.json()
    except (requests.RequestException, ValueError):
        raise MeetError("Google could not be reached. Please try again.", "network")
    if resp.status_code != 200:
        error = str(body.get("error", ""))
        log.warning("Google token request failed: HTTP %s %s", resp.status_code, error)
        if error == "invalid_grant":
            raise MeetError("Google access has expired or was revoked. Please connect Google again.", "reauth")
        if error in ("invalid_client", "unauthorized_client", "redirect_uri_mismatch"):
            raise MeetError("Google rejected the Client ID, Client Secret or Redirect URI. "
                            "Check the server settings.", "config")
        raise MeetError("Google sign-in failed. Please try again.", "api")
    return body


def _email_from_id_token(id_token):
    """Display only. The token arrived directly from Google's token endpoint over HTTPS."""
    try:
        part = id_token.split(".")[1]
        return str(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("email", ""))[:200]
    except (IndexError, ValueError, AttributeError):
        return ""


def exchange_code(code, verifier):
    body = _token_request({"grant_type": "authorization_code", "code": code, "code_verifier": verifier,
                           "redirect_uri": config.GOOGLE_REDIRECT_URI})
    scopes = body.get("scope", "")
    if config.GOOGLE_MEET_SCOPE not in scopes.split():
        raise MeetError("The Google Meet permission was not granted. Connect again and tick the Meet permission.",
                        "scope")
    if not body.get("refresh_token") or not body.get("access_token"):
        raise MeetError("Google did not return a refresh token. Remove this app at "
                        "myaccount.google.com/permissions, then connect again.", "api")
    now = now_ist_iso()
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO google_oauth (id, refresh_token_enc, access_token_enc, access_expires_at, "
            "scopes, account_email, needs_reauth, connected_at, updated_at) VALUES (1,?,?,?,?,?,0,?,?)",
            (_enc(body["refresh_token"]), _enc(body["access_token"]),
             time.time() + int(body.get("expires_in", 3600)), scopes,
             _email_from_id_token(body.get("id_token", "")), now, now))


def access_token(force_refresh=False):
    row = _row()
    if row is None:
        raise MeetError("Connect your Google account first.", "not_connected")
    if row["needs_reauth"]:
        raise MeetError("Google access has expired or was revoked. Please connect Google again.", "reauth")
    if not force_refresh and row["access_token_enc"] and row["access_expires_at"] > time.time() + 60:
        return _dec(row["access_token_enc"])
    try:
        body = _token_request({"grant_type": "refresh_token", "refresh_token": _dec(row["refresh_token_enc"])})
    except MeetError as exc:
        if exc.code == "reauth":
            _mark_reauth()
        raise
    token = body.get("access_token")
    if not token:
        raise MeetError("Google did not return an access token. Please try again.", "api")
    with get_db() as conn:
        conn.execute("UPDATE google_oauth SET access_token_enc=?, access_expires_at=?, updated_at=? WHERE id=1",
                     (_enc(token), time.time() + int(body.get("expires_in", 3600)), now_ist_iso()))
    return token


def disconnect():
    row = _row()
    if row is None:
        return
    try:
        requests.post(REVOKE_URL, data={"token": _dec(row["refresh_token_enc"])}, timeout=TIMEOUT)
    except (requests.RequestException, MeetError):
        log.warning("Google token could not be revoked; removing the local copy only")
    with get_db() as conn:
        conn.execute("DELETE FROM google_oauth WHERE id=1")


# ------------------------------------------------------------------ Meet API
def _call(method, path, payload=None, params=None):
    token = access_token()
    for attempt in (1, 2):
        try:
            resp = requests.request(method, API + path, json=payload, params=params, timeout=TIMEOUT,
                                    headers={"Authorization": "Bearer " + token})
        except requests.Timeout:
            raise MeetError("Google Meet did not answer in time. Please try again.", "timeout")
        except requests.RequestException:
            raise MeetError("Google Meet could not be reached. Please try again.", "network")
        if resp.status_code == 401 and attempt == 1:
            token = access_token(force_refresh=True)   # a 401 request was not executed: safe to repeat
            continue
        break
    try:
        body = resp.json() if resp.content else {}
    except ValueError:
        body = {}
    if resp.status_code == 200:
        return body
    error = body.get("error") or {}
    log.warning("Meet API %s %s failed: HTTP %s %s", method, path, resp.status_code, error.get("status", ""))
    if resp.status_code == 401:
        _mark_reauth()
        raise MeetError("Google access was rejected. Please connect Google again.", "reauth")
    if resp.status_code == 403:
        raise MeetError("Google refused the request. Check that the Google Meet API is enabled and the Meet "
                        "permission was granted.", "forbidden")
    if resp.status_code == 429:
        raise MeetError("Google's request limit was reached. Wait a minute and try again.", "quota")
    if error.get("status") == "FAILED_PRECONDITION":
        raise MeetError("There is no active call in this Meet.", "no_conference")
    if resp.status_code >= 500:
        raise MeetError("Google Meet is temporarily unavailable. Please try again.", "api")
    raise MeetError("Google Meet rejected the request (HTTP %d)." % resp.status_code, "api")


def create_space():
    """spaces.create -> {"name", "meetingUri", "meetingCode"}. Never retried automatically."""
    if config.GOOGLE_MEET_MOCK:
        code = "mock-%s" % secrets.token_hex(4)
        return {"name": "spaces/" + code, "meetingUri": "", "meetingCode": code}
    space = _call("POST", "spaces", {"config": {"accessType": config.GOOGLE_MEET_ACCESS_TYPE}})
    uri = str(space.get("meetingUri", ""))
    if not space.get("name") or not uri.startswith("https://meet.google.com/"):
        raise MeetError("Google Meet sent an incomplete answer. No class was created.", "api")
    return space


def get_space(name):
    if config.GOOGLE_MEET_MOCK:
        return {"name": name, "config": {"accessType": config.GOOGLE_MEET_ACCESS_TYPE}}
    return _call("GET", name)


def end_active_conference(name):
    if not config.GOOGLE_MEET_MOCK:
        _call("POST", name + ":endActiveConference", {})


def restrict_space(name):
    """For a cancelled class: everyone who is not invited has to ask to join."""
    if not config.GOOGLE_MEET_MOCK:
        _call("PATCH", name, {"config": {"accessType": "RESTRICTED"}}, {"updateMask": "config.accessType"})
