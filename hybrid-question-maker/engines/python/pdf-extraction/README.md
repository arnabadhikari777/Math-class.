# PDF Extraction Engine (Python)

Independent engine that will turn PDF files into text/pages/images for the question pipeline.
**Phase 1.1 contains only the protocol skeleton** (`describe`, `ping`); all extraction operations
answer `not_implemented`.

## Contract
Reads one JSON request per line on stdin and writes one JSON response per line on stdout
(`shared/contracts/engine-request.schema.json` / `engine-response.schema.json`). Logs go to stderr.
PDF files are passed **by reference** (`input.refs`, kind `file`, path relative to the shared work
directory) - never inline.

## Planned operations
`extract_text`, `extract_pages`, `extract_images` (Phase 2). Scanned pages that need OCR are handed to
the C++ OCR engine by the orchestrator; this engine does not run OCR itself.

## Build / test
```bash
cd engines/python/pdf-extraction
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cd tests && python -m pytest
echo '{"protocol_version":"1","request_id":"req-0000001","job_id":"job-0000001","operation":"ping"}' | PYTHONPATH=src python -m pdf_extraction
```
Dependencies: see `requirements.txt` (none yet; PyMuPDF is the planned Phase 2 candidate).
