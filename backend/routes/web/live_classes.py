# -*- coding: utf-8 -*-
"""Student: live class list and the protected Join redirect (the Meet link is never put into a page)."""
from flask import abort, flash, redirect, render_template, session, url_for

from backend import config
from backend.core import app
from backend.middleware.auth import student_login_required
from backend.middleware.rate_limit import _bucket_ok
from backend.services import live_class_service as live


@app.route("/live-classes")
@student_login_required
def student_live_classes():
    return render_template("student/live_classes.html", classes=live.for_student(session["student_id"]),
                           test_mode=config.GOOGLE_MEET_MOCK,
                           join_early=config.LIVE_CLASS_JOIN_EARLY_MINUTES)


@app.route("/live-classes/<int:class_id>/join")
@student_login_required
def student_live_join(class_id):
    item = live.for_student_join(class_id, session["student_id"])
    if item is None:
        abort(404)   # other class / unknown id: indistinguishable
    if not _bucket_ok("live_join:%d" % session["student_id"], 30, 300):
        flash("Too many attempts. Please wait a few minutes.", "error")
    elif not item["can_join"]:
        flash({"cancelled": "This class was cancelled.", "completed": "This class is over."}.get(
            item["phase"], "Joining has not opened yet."), "error")
    elif item["is_mock"]:
        flash("TEST MODE: access check passed. There is no real Google Meet behind this class.", "info")
    else:
        return redirect(item["meeting_uri"])
    return redirect(url_for("student_live_classes"))
