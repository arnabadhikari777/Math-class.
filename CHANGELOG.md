# Changelog

## 2027-01-02

### Fixed
- "Select all usable" (Hybrid question picker) and "Clear selection" no longer jump to the top or reopen closed categories.
- CI: 33 failing tests left over from the removal of AI Auto Reply (commit 135deeb).
- Rolling back `031_ai_memory` on its own no longer leaves triggers that make every student update fail.

### Added
- Test Control bar on the Test Workspace (Dashboard > Recent tests > Open).
- Tests: `test_test_control.py`, `test_hqg_select_all.py` (+ `js/hqg_select_all.test.js`), `test_retired_ai_migrations.py`.

### Removed (unused remains of AI Auto Reply / consent, already unreachable)
- `backend/services/{ai_memory,auto_reply,qdrant_store,consent}.py`
- `backend/routes/web/consent_pages.py`, `backend/routes/teacher/ai_status.py`
- `templates/public/policy.html`, `templates/teacher/ai_status.html`
- `scripts/ai_memory_worker.py`, `tests/test_ai_memory.py`, `tests/test_consent.py`
