# -*- coding: utf-8 -*-
"""Unpredictable Class - entry point.

* Local:          python app.py
* PythonAnywhere: the WSGI file does  ``from app import app as application``
* Gunicorn:       gunicorn app:app

All real code lives in the backend/ package (see docs/ARCHITECTURE.md).
"""
from backend.bootstrap import app
from backend.config import DEBUG_MODE

if __name__ == "__main__":
    import os
    # Local development only. 127.0.0.1 keeps the (debug) server private to this computer; to test from a phone on your
    # Wi-Fi run:  HOST=0.0.0.0 python app.py   (only with a trusted network - never together with FLASK_DEBUG=1 on a public one).
    app.run(debug=DEBUG_MODE, host=os.environ.get("HOST", "127.0.0.1"), port=5000)
