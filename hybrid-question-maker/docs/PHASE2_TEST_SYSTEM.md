# Phase 2 – Question Sets and the test system

## Question Sets

Every generation creates one **Question Set**: id, title (class · subject · chapter · topic · level · creation time in IST – editable), class/subject/chapter/topic ids (names are shown from the current categories), difficulty, requested and created counts, counters by verification status, status (`generating`, `complete`, `partial`, `failed`), "saved" flag, creation/update time. Questions are numbered 1…n in creation order (`number`).

* **Save for later** – every set is stored automatically so nothing is lost; the ☆/★ button marks a set as saved and the list can show only saved sets. Rename, delete (with confirmation; deleting a set deletes its questions).
* **List** – filter by class/subject/chapter/topic, difficulty, saved, creation date (IST); pagination; empty state.
* **Teacher view** – every question with its number, full text, four separated options A-D, the answer key (✓), explanation, verification status and details (reason, verdict and evidence of both engines, answer proposed by the AI, final answer, change history), review buttons.
* **Answer key view** – compact table: number, answer, basis (*checked by both engines* / *teacher decision* / *proposed by the AI, not confirmed*), status.
* **Review** (teacher): approve the answer, choose A/B/C/D, leave a question out of tests, put it back. Every change of the key is appended to `answer_history` (time, from, to, by, reason); the AI's proposed answer is never overwritten.

## Test mode (preview / test taking)

1. *Take a test* creates an attempt from the set's usable questions (rejected ones are left out), in order.
2. The test taker sees **only** number, question text and the four options – no key, explanation, verification data (a test checks the serialised response for these words).
3. One option per question (tap again to clear), previous/next, a numbered navigator (answered / not answered / current), a "Not answered yet: 2, 5" line.
4. **Submit** (a confirmation if questions are unanswered). The server grades from the stored key (`final_verified_answer`, otherwise the proposed answer) and stores the result **with the key as it was at submission**, so later key changes never alter a past score.
5. Results (score, percent, correct/wrong/unanswered, per-question correct answer and explanation, submission time in IST) appear **only after submission**. A submitted test accepts no more answers and cannot be submitted twice.
6. Earlier attempts are listed on the set page. Attempts belong to the teacher who created them.

The score is only as trustworthy as the key: for questions whose basis is "proposed by the AI" the teacher should review or approve the key first.

## Not in Phase 2

Exporting a set to Math Class as an exam (no existing supported integration could be reused without changing Math Class behaviour) and student accounts for tests (HQM has only the teacher). The test mode is a teacher-operated preview/test.
