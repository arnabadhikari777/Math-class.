// Pure logic, no DOM: node --test tests/search_grouping.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
globalThis.document = { createElement: () => ({ setAttribute() {}, append() {}, appendChild() {}, classList: { add() {} }, style: {} }), createTextNode: (t) => t };
const { groupQuestions } = await import("../js/search.js");
const q = (id, subject, chapter, cls, difficulty, at) => ({ id, difficulty, created_at: at, category: { class: cls, subject, chapter, topic: "" } });
const qs = [q("1", "গণিত", "বীজগণিত", "9", 3, "2026-12-10T20:00:00Z"), q("2", "গণিত", "জ্যামিতি", "9", 8, null), q("3", "গণিত", "বীজগণিত", "9", 8, "2026-12-11T05:00:00Z")];
test("categories never mix and difficulty is the second level", () => {
  const g = groupQuestions(qs, "difficulty");
  assert.equal(g.length, 2);
  const alg = g.find((c) => c.name === "গণিত › বীজগণিত");
  assert.deepEqual(alg.subs.map((s) => s.label), ["Level 3", "Level 8"]);
  assert.equal(alg.count, 2);
});
test("date grouping uses the Indian day and never invents a date", () => {
  const g = groupQuestions(qs, "date");
  assert.deepEqual(g.find((c) => c.name === "গণিত › বীজগণিত").subs.map((s) => s.label), ["2026-12-11"]);   // 20:00Z on 10 Dec is 11 Dec in India
  assert.deepEqual(g.find((c) => c.name === "গণিত › জ্যামিতি").subs.map((s) => s.label), ["No date"]);
});
