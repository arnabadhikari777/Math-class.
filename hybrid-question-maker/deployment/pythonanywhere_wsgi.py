# PythonAnywhere WSGI configuration for the Hybrid Question Maker API (template).
# Paste into the web app's WSGI file, replace <username>/<repo>. This is a SEPARATE web app
# from Math Class (never edit the Math Class WSGI file for this).
import os
import sys

PROJECT = "/home/<username>/<repo>/hybrid-question-maker"
BACKEND = PROJECT + "/backend"

if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

# Secrets live in a .env file that is NOT in git (chmod 600) or in os.environ here.
os.environ.setdefault("HYBRID_ENV_FILE", PROJECT + "/.env")

from hqm import create_app  # noqa: E402

application = create_app()
