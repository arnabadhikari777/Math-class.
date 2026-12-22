# -*- coding: utf-8 -*-
"""Teacher: Chat Recovery (restore chats both students cleared, while the retention period lasts)."""
from datetime import datetime, timedelta

from flask import flash, redirect, render_template, url_for

from backend.core import app
from backend.middleware.auth import teacher_login_required
from backend.services import chat_clear


def _ist(value):
    return (datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S") + timedelta(hours=5, minutes=30)).strftime("%d %b %Y, %H:%M")


@app.route("/teacher/chat-recovery")
@teacher_login_required
def teacher_chat_recovery():
    chat_clear.run_due()
    items = chat_clear.recovery_list()
    for item in items:
        item["cleared_at"], item["pending_at"] = _ist(item["cleared_at"]), _ist(item["pending_at"])
    return render_template("teacher/chat_recovery.html", items=items)


@app.route("/teacher/chat-recovery/<int:batch_id>/restore", methods=["POST"])
@teacher_login_required
def teacher_chat_restore(batch_id):
    try:
        result = chat_clear.restore(batch_id)
        flash("Chat restored." if result == "restored" else "This chat was already restored.", "success")
    except chat_clear.RecoveryError as exc:
        flash(str(exc), "error")
    except Exception:
        app.logger.exception("chat restore failed")
        flash("The chat could not be restored. Nothing was changed. Please try again.", "error")
    return redirect(url_for("teacher_chat_recovery"))
