# -*- coding: utf-8 -*-
"""Teacher > Security: a read-only list of recent security events (failed logins, lockouts, blocked requests ...).

Teacher-only (the site has no Admin role). The page shows what the monitoring recorded; nothing here changes data, and the
events themselves never contain passwords, tokens, API keys or message text.
"""
from flask import render_template, request

from backend.core import app
from backend.middleware.auth import teacher_login_required
from backend.security import events

SEVERITY_ORDER = ("info", "notice", "warning", "critical")


@app.route("/teacher/security")
@teacher_login_required
def teacher_security():
    level = request.args.get("level", "")
    if level not in SEVERITY_ORDER:
        level = ""
    rows = events.recent(limit=200, min_severity=level or None)
    counts = {}
    for r in events.recent(limit=500):
        counts[r["severity"]] = counts.get(r["severity"], 0) + 1
    return render_template("teacher/security.html", rows=rows, level=level, counts=counts,
                           retention_days=events.retention_days())
