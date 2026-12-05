"""API versioning: every version lives in its own package and URL prefix.

``/api/v1`` is the current version. A breaking change creates ``v2`` next to it;
``v1`` keeps working until it is announced as removed (see docs/API.md).
"""
from flask import Flask

CURRENT_API_VERSION = "v1"


def register_api(app: Flask) -> None:
    from .v1 import bp as v1_bp

    app.register_blueprint(v1_bp, url_prefix="/api/v1")
