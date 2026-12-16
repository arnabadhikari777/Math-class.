# Phase 2 – Academic category system (Class → Subject → Chapter → Topic)

## Root cause of the old category/search problems

Traced through the frontend, the API, the Go store and the MongoDB queries of Phase 1.1 and the Math Class "Hybrid Question Bank" page:

1. A question stored only the **free-text strings** `subject` and `topic`. There was no class level and no chapter level, so "Class 5 → Mathematics → Chapter X → Topic Y" could not even be expressed.
2. Filtering used a **case-insensitive regular expression on those strings**. A rename, a typo or a different spelling silently orphaned every question; two spellings were two categories.
3. Categories had **no identity and no parent**: nothing prevented a "Mathematics" chapter from being filed under Geography, and nothing prevented duplicates.
4. The existing "category" in Math Class (`bank_categories`) belongs to the **Image Library** (a SQLite table of another application). It is a different system and was **not touched**.

A UI-only fix could not repair this; the data model had to change.

## The new model (`internal/curriculum`, collection `hqm_categories`)

* Every category is a record with a **stable id** (`cat-…`), a kind (`class|subject|chapter|topic`), a **parent id**, the ids of its ancestors (`class_id`, `subject_id`, `chapter_id`), name, description, display order, status (`active|archived`), source (`auto|teacher|import`), version and timestamps (UTC).
* A subject's parent must be a class, a chapter's a subject, a topic's a chapter – enforced by the service for create **and** move.
* **Duplicates are impossible**: a unique index on `(owner, kind, parent_id, name_key)`; `name_key` is Unicode-normalised, lower-cased, whitespace-collapsed. The same name under a *different* parent is allowed. Tested with 8 concurrent creations: exactly one succeeds.
* Questions and sets store **ids only** (`class_id, subject_id, chapter_id, topic_id`). Names are looked up when displaying. Renaming therefore cannot break anything (tested against memory and a real MongoDB).
* **Moving** a subject/chapter/topic to another valid parent rewrites the ancestor ids of its descendants, its questions and its sets (idempotent; a refused move changes nothing).
* **Archive** hides a category and everything under it from selection and generation, keeps all questions and references, and can be **restored** (a category archived on its own stays archived when its parent is restored). New generation never uses archived categories; existing questions keep working.
* **Delete** only when the category has no sub-categories and no questions (`409 category_in_use` with the counts; the UI then suggests archiving). The API needs `?confirm=true`; the UI asks first. Classes can never be deleted.
* Optimistic locking: an editor that saw an older `version` gets `409 version_conflict`.
* All records are private to the signed-in teacher.

## Classes

"Class 1" … "Class 12" are created automatically (structural records, `source: auto`, idempotent, race-safe). They are not curriculum content.

## Curriculum content – honest limitation

**The repository contains no curriculum data** (searched: no chapter or syllabus lists anywhere), and the application does **not invent or ship any chapter list, and never labels anything "official"**. Subjects, chapters and topics come from the teacher, in two ways:

* **Create** them with the "+ New subject / chapter / topic" buttons (on *Create questions* and on *Categories*);
* **Import** a list the teacher pastes on the *Categories* page (`POST /curriculum/import`), format `hqm-curriculum/1`:

```json
{
  "format": "hqm-curriculum/1",
  "source": "free text: where you got this list (not verified, never shown as official)",
  "classes": [
    { "class": 5, "subjects": [
      { "name": "Mathematics", "chapters": [
        { "name": "Chapter name", "topics": ["Topic one", { "name": "Topic two", "description": "optional" }] }
      ] }
    ] }
  ]
}
```

Import is idempotent (an existing name under the same parent is left alone and counted, never duplicated or overwritten), limited to 5,000 items, reports every rejected item, and marks created records `source: import`. A template without content is in `docs/curriculum-import-template.json`.

## Teacher tools (page *Categories*)

Edit name / description / display order, move to another valid parent, add subject/chapter/topic, question counts and sub-category counts on every row, search by name, show archived, archive/restore, delete when safe (with confirmation and dependency message), import.

## Category-wise question search (page *Find questions*, `GET /generated-questions`)

Filters: class, subject, chapter, topic, difficulty (1-10), verification status, creation date from/to (Indian calendar days), words in the question, plus review status and set via the API. **All filters are combined with AND and compare stable ids/exact values** – a category filter can never return "everything". Pagination (`limit` ≤ 100, `skip`, exact `total`), a clear empty state, and a stable order (newest first, then id). Verified by tests that run identically on the in-memory store and on a real MongoDB (more than twenty filter combinations, date boundaries, pagination, ownership).

## Not changed

The Math Class Image Library categories (`bank_categories`) and the Phase 1.1 collections/pages are untouched.
