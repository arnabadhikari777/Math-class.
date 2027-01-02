# Implementation report (2027-01-02)

## Modified files
- `static/js/hybrid_generated.js`
- `backend/routes/teacher/tests.py`
- `templates/teacher/studio/studio_questions.html`
- `templates/teacher/partials/test_control_bar.html` (new)
- `static/css/teacher.css`
- `backend/db/m031_ai_memory.py`
- `tests/security_sql_review.json`, new tests, removed files (see CHANGELOG.md)

## 1. Scroll bug
Cause: the button called `render()`, which emptied and rebuilt the whole list. The page collapsed, so the browser moved to the top.
Fix: `syncSelection()` updates the existing checkboxes and the counter. "Clear selection" uses it too.

## 2. Test Control
Reuses the existing routes: publish, unpublish, toggle (pause/resume), notify, archive, restore, delete (permanent, existing
confirmation page), results. Manage Questions, Review Questions and Test Settings open the existing workspace sections.
Only actions valid for the status are shown. Settings stay locked while published.
Forms send `from=workspace` so the teacher stays on the test (Delete still goes to All Tests). The All Tests page behaves as before.
Login, CSRF and teacher-only checks are those of the existing routes. The head's duplicate Review button is hidden on this page.

## 3. CI failures: root cause
Commit 135deeb ("Ai auto reply delete.") removed the wiring (routes, migration registration, `provider.embed`,
`qdrant-client` requirement, settings, terms checkbox) but kept the feature's files and tests. The removal is now finished.
The feature was NOT restored.

| Tests | Cause | Fix |
|---|---|---|
| 26 in test_ai_memory | `qdrant_client` no longer installed | orphaned test and code removed |
| 1 in test_ai_memory | `provider.embed` removed | same |
| 5 in test_consent (Pages) | pages and terms check removed | same |
| 1 SQL review | 7 unreviewed functions | 3 removed with their file, 4 reviewed (below) |

`test_consent.py` also held one passing ledger test, removed with `consent.py`.

## 4. Dynamic SQL review
- `ai_memory.py::_messages`, `_answers`, `_doubts` (removed): only constant SQL fragments and `?` placeholders were joined
  into the text; all values were bound parameters. No injection found.
- `m031_ai_memory.py::up/down`, `m032_consent.py::up/down` (kept, for databases that already ran them): DDL built only from
  constants in the file. No request, user or environment input. SQLite cannot bind identifiers. Added to the reviewed list,
  with a test that these files keep taking no outside input.

## 5. Failing tests before the fix (33)
- tests/test_ai_memory.py::Memory::test_academic_memory_and_assistant_context
- tests/test_ai_memory.py::Memory::test_collection_health_and_default_off
- tests/test_ai_memory.py::Memory::test_current_conversation_first_and_restriction
- tests/test_ai_memory.py::Memory::test_edit_delete_hide_clear
- tests/test_ai_memory.py::Memory::test_failed_sync_is_retried
- tests/test_ai_memory.py::Memory::test_idempotent_and_consent_withdrawal
- tests/test_ai_memory.py::Memory::test_isolation_and_history
- tests/test_ai_memory.py::Memory::test_no_consent_nothing_indexed
- tests/test_ai_memory.py::Memory::test_qdrant_outage
- tests/test_ai_memory.py::BothParties::test_index_all_cannot_bypass_consent
- tests/test_ai_memory.py::BothParties::test_peer_switching_memory_off_removes_vectors
- tests/test_ai_memory.py::BothParties::test_peer_withdrawal_removes_shared_messages
- tests/test_ai_memory.py::AutoReply::test_context_has_only_this_chat
- tests/test_ai_memory.py::AutoReply::test_cooldown
- tests/test_ai_memory.py::AutoReply::test_deleted_message_and_newer_message
- tests/test_ai_memory.py::AutoReply::test_no_ai_loop
- tests/test_ai_memory.py::AutoReply::test_no_help_during_exam
- tests/test_ai_memory.py::AutoReply::test_off_means_no_job
- tests/test_ai_memory.py::AutoReply::test_online_and_switched_off
- tests/test_ai_memory.py::AutoReply::test_provider_failure_and_unsafe_drafts
- tests/test_ai_memory.py::AutoReply::test_sends_labelled_reply_once
- tests/test_ai_memory.py::AutoReply::test_verifier_can_block
- tests/test_ai_memory.py::Integration::test_assistant_prompt_gets_memory_only_for_the_owner_view
- tests/test_ai_memory.py::Integration::test_inline_worker_runs_after_a_response
- tests/test_ai_memory.py::Embedding::test_key_rotation_and_request_shape
- tests/test_ai_memory.py::SettingsPage::test_migration_rollback_and_reapply
- tests/test_ai_memory.py::SettingsPage::test_page_and_authorization
- tests/test_consent.py::Pages::test_check_button_does_not_crash
- tests/test_consent.py::Pages::test_policy_pages_open
- tests/test_consent.py::Pages::test_register_requires_terms
- tests/test_consent.py::Pages::test_teacher_ai_status_page
- tests/test_consent.py::Pages::test_teacher_can_run_pending_replies
- tests/test_sec_files_and_exposure.py::FilesAndExposure::test_18_every_dynamic_sql_statement_in_the_code_base_is_reviewed

## 6. Test results (local, Python 3.12)
- Before: 819 passed, 33 failed, 20 skipped.
- After: 826 passed, 0 failed, 20 skipped. Secret scan and pip-audit clean.
- Chromium check with a mocked HQM API, 1280px and 390px: scroll position unchanged after "Select all usable",
  no horizontal overflow, section links open, delete asks for confirmation.
- NOT verified: a GitHub Actions run, the live HQM service, the live database, a real phone. Skipped tests were not run.

## 7. Remaining notes
- If the live database ran 031/032, their tables and triggers stay there, unused. Nothing was deleted from any database.
  `ai_memory_dirty` / `ai_reply_jobs` may keep receiving marker rows.
- `docs/AI_MEMORY_BN.md` and `docs/CONSENT_DEPLOY_BN.md` describe the removed feature.
- Disable any PythonAnywhere task that runs `scripts/ai_memory_worker.py`.

## 8. HQM
No file in `hybrid-question-maker/`, no `render.yaml` and no HQM hosting setting was modified. The one related change is
the Math Class picker script `static/js/hybrid_generated.js`; its API calls are unchanged.
