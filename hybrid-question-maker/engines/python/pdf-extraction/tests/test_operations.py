"""Real PDF tests using the generated fixtures in shared/fixtures (no mocks)."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pymupdf")
FIX = Path(__file__).resolve().parents[4] / "shared" / "fixtures"
SRC = Path(__file__).resolve().parents[1] / "src"
REQ = {"protocol_version": "1", "request_id": "req-0000001", "job_id": "job-0000001"}


@pytest.fixture()
def work(tmp_path, monkeypatch):
    monkeypatch.setenv("HYBRID_WORK_DIR", str(tmp_path))
    up = tmp_path / "jobs" / "job-0000001" / "upload"
    up.mkdir(parents=True)
    for f in FIX.glob("*.pdf"):
        shutil.copy(f, up / f.name)
    return tmp_path


def call(op, name=None, **params):
    from pdf_extraction.engine import INFO
    from pdf_extraction.protocol import handle_line
    refs = [{"id": "in", "kind": "file", "path": f"jobs/job-0000001/upload/{name}"}] if name else []
    return handle_line(INFO, json.dumps({**REQ, "operation": op, "input": {"refs": refs, "params": params}}))


def test_extract_text_english_positions_and_pages(work):
    r = call("extract_text", "text_en.pdf")
    assert r["ok"], r
    d = r["data"]
    assert d["document"]["page_count"] == 2 and d["scanned_pages"] == []
    assert "Solve the equation 2x + 3 = 11" in d["pages"][0]["text"]
    assert [p["page_number"] for p in d["pages"]] == [1, 2]
    full = json.loads((work / r["output_refs"][0]["path"]).read_text(encoding="utf-8"))
    span = full["pages"][0]["blocks"][0]["lines"][0]["spans"][0]
    assert len(span["bbox"]) == 4 and span["size"] > 0 and r["output_refs"][0]["sha256"]


def test_extract_text_bengali_plain_layer(work):
    d = call("extract_text", "text_bn_plain.pdf")["data"]
    assert "গণিত ক্লাস পরীক্ষা" in d["pages"][0]["text"] and not d["pages"][0]["needs_ocr"]


def test_garbled_bengali_text_layer_is_flagged_for_ocr(work):
    d = call("extract_text", "text_bn.pdf")["data"]
    assert d["pages"][0]["classification"] == "garbled_text_layer" and d["scanned_pages"] == [1]


def test_scanned_and_blank_pages_detected(work):
    d = call("extract_text", "scanned_mixed.pdf")["data"]
    cls = {p["page_number"]: p["classification"] for p in d["pages"]}
    assert cls == {1: "text_layer_ok", 2: "image_only", 3: "blank"}
    assert d["scanned_pages"] == [2]


def test_page_selection_and_bad_pages(work):
    assert [p["page_number"] for p in call("extract_text", "text_en.pdf", pages=[2])["data"]["pages"]] == [2]
    assert call("extract_text", "text_en.pdf", pages=[9])["error"]["code"] == "invalid_params"


def test_extract_pages_renders_only_scanned(work):
    r = call("extract_pages", "scanned_mixed.pdf", only_needs_ocr=True, dpi=100)
    assert r["ok"] and [p["page_number"] for p in r["data"]["pages"]] == [2]
    png = work / r["output_refs"][0]["path"]
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_extract_images_finds_embedded_scan(work):
    r = call("extract_images", "scanned_mixed.pdf")
    assert r["ok"] and r["data"]["image_count"] == 1 and r["data"]["images"][0]["page_number"] == 2
    assert (work / r["output_refs"][0]["path"]).stat().st_size > 100


def test_errors_are_clean(work):
    assert call("extract_text", "missing.pdf")["error"]["code"] == "file_not_found"
    assert call("extract_text", "../../../../../../../../etc/passwd")["error"]["code"] == "path_outside_workdir"
    (work / "jobs/job-0000001/upload/fake.pdf").write_bytes(b"not a pdf")
    assert call("extract_text", "fake.pdf", allow_fallback=False)["error"]["code"] == "invalid_pdf"
    assert call("extract_text")["error"]["code"] == "invalid_request"
    assert call("extract_text", "text_en.pdf", output_dir="../escape")["error"]["code"] == "path_outside_workdir"


def test_process_level_jsonl(work):
    line = json.dumps({**REQ, "operation": "extract_text", "input": {"refs": [{"id": "in", "kind": "file", "path": "jobs/job-0000001/upload/text_en.pdf"}]}})
    p = subprocess.run([sys.executable, "-m", "pdf_extraction"], input=line + "\n", capture_output=True, text=True,
                       env={"PYTHONPATH": str(SRC), "HYBRID_WORK_DIR": str(work), "PATH": "/usr/bin:/bin"}, timeout=60)
    assert p.returncode == 0 and json.loads(p.stdout)["ok"]
