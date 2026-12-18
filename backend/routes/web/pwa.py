# -*- coding: utf-8 -*-
"""PWA files served from the site root (manifest, service worker)."""

from flask import send_from_directory, make_response

from backend.config import STATIC_FOLDER
from backend.core import app


@app.route("/manifest.json")
def manifest():
    resp = make_response(send_from_directory(STATIC_FOLDER, "manifest.json"))
    resp.headers["Content-Type"] = "application/manifest+json; charset=utf-8"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/sw.js")
def service_worker():
    resp = make_response(send_from_directory(STATIC_FOLDER, "sw.js"))
    resp.headers["Content-Type"] = "application/javascript; charset=utf-8"
    # Allow the service worker to control the whole origin (registered from /sw.js)
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp
