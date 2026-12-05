from flask import Blueprint

bp = Blueprint("api_v1", __name__)

from . import health, internal  # noqa: E402,F401  (register routes)
