# -*- coding: utf-8 -*-
"""Routes for one-way camera viewing. CSRF is enforced globally."""
from flask import flash, redirect, render_template, request, session, url_for

from backend.core import app
from backend.middleware.auth import teacher_login_required
from backend.middleware.rate_limit import _bucket_ok
from backend.services import camera_service as cam
from backend.utils.api_response import fail, ok, student_api


def _run(fn, limit=None):
    if session.get("impersonating") or not cam.enabled():
        return fail("unavailable", "Camera viewing is not available.", 403)
    me = session["student_id"]
    if limit and not _bucket_ok("cam%s:%d" % (limit[0], me), limit[1], 60):
        return fail("rate_limited", "Too many attempts. Wait a minute.", 429)
    try:
        return ok(fn(me))
    except cam.CameraError as exc:
        return fail(exc.code, exc.message, exc.status)


@app.route("/api/camera/state")
@student_api
def api_camera_state():
    return _run(lambda me: cam.state(me, request.args.get("cid", type=int), request.args.get("sid")))


@app.route("/api/camera/request", methods=["POST"])
@student_api
def api_camera_request():
    data = request.get_json(silent=True) or {}
    return _run(lambda me: {"id": cam.request(me, int(data.get("cid") or 0))}, ("req", 6))


@app.route("/api/camera/<sid>/<action>", methods=["POST"])
@student_api
def api_camera_action(sid, action):
    def go(me):
        if action in ("allow", "deny"):
            cam.answer(me, sid, action == "allow")
        elif action == "end":
            cam.end(me, sid)
        elif action == "token":
            return {"token": cam.token(me, sid), "url": cam.engine_url()}
        else:
            raise cam.CameraError("bad_request", "Unknown action.", 400)
        return {}
    return _run(go, ("act", 30))


@app.route("/teacher/camera", methods=["GET", "POST"])
@teacher_login_required
def teacher_camera():
    if request.method == "POST":
        try:
            if request.form.get("revoke"):
                cam.revoke(int(request.form["revoke"]))
            else:
                cam.grant(int(request.form["viewer"]), int(request.form["owner"]), int(request.form["minutes"]))
            flash("Camera permissions updated.", "success")
        except (cam.CameraError, ValueError, KeyError) as exc:
            flash(getattr(exc, "message", "Invalid input."), "error")
        return redirect(url_for("teacher_camera"))
    students = cam.eligible_students()
    return render_template("teacher/camera.html", students=students, grants=cam.active_grants(), ready=cam.enabled(),
                           now=__import__("time").time())
