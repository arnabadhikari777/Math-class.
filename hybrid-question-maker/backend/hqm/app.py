"""Application factory."""
from __future__ import annotations

import logging
from typing import Optional

from flask import Flask

from .api import CURRENT_API_VERSION, register_api
from .config import Settings
from .core.errors import fail, register_error_handlers
from .core.logging import configure_logging
from .core.security import register_request_hooks
from .services import Services, build_services


def create_app(settings: Optional[Settings] = None, services: Optional[Services] = None) -> Flask:
    """Create the API app. Raises ``ConfigError`` (clear message) if configuration is invalid."""
    settings = settings or Settings.from_env()
    configure_logging(settings)

    app = Flask("hqm", static_folder=None)  # API only: no static files, no templates, no homepage
    app.url_map.strict_slashes = False
    app.json.ensure_ascii = False
    app.json.sort_keys = False
    app.config.update(
        SECRET_KEY=settings.secret_key,
        MAX_CONTENT_LENGTH=settings.max_content_length,
        HQM_SETTINGS=settings,
    )

    register_error_handlers(app)
    register_request_hooks(app, settings, CURRENT_API_VERSION)
    register_api(app)

    @app.get("/")
    def _no_homepage():
        return fail(404, "not_found", "This is an API-only service")

    app.extensions["hqm"] = services or build_services(settings)
    logging.getLogger("hqm").info(
        "started", extra={"environment": settings.environment, "platform": settings.platform,
                          "database": settings.database_name},
    )
    return app
