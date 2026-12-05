import json
import logging
import sys

from hqm.core.logging import JsonFormatter, redact
from conftest import SECRET, URI


def test_redact_uri_credentials_and_secrets():
    out = redact(f"connect {URI} key={SECRET}", [SECRET])
    assert "pa55word" not in out and SECRET not in out and "mongodb://***@" in out


def test_logs_are_json_and_redacted(client, settings, capfd):
    from hqm.core.logging import configure_logging
    configure_logging(settings)  # re-bind the stdout handler to the capture active now
    client.get("/api/v1/health")
    logging.getLogger("hqm").error("failed with %s", URI, extra={"token": SECRET})
    out = capfd.readouterr().out
    lines = [json.loads(l) for l in out.splitlines() if l.strip()]
    assert any(l.get("message") == "request" and l["status"] == 200 and l["path"] == "/api/v1/health" for l in lines)
    assert "pa55word" not in out and SECRET not in out


def test_file_logging_in_separate_dir(settings, tmp_path):
    from dataclasses import replace
    from hqm.core.logging import configure_logging
    configure_logging(replace(settings, log_dir=tmp_path / "logs"))
    logging.getLogger("hqm").info("hello")
    for h in logging.getLogger("hqm").handlers:
        h.flush()
    assert "hello" in (tmp_path / "logs" / "hybrid-question-maker.log").read_text()


def test_does_not_import_math_class_package():
    assert not any(m == "backend" or m.startswith("backend.") for m in sys.modules)
