// node tests/hqg_grouping_test.js - pure grouping/IST/eligibility logic of static/js/hybrid_generated.js
const assert = require("assert");
global.window = {}; global.document = { getElementById: () => ({ dataset: {} }) };
require("../static/js/hybrid_generated.js");
const H = global.window.HQG;
const mk = (id, subject, chapter, set, cls, diff, at, st = "VERIFIED", rv = "pending") => ({ id, set_id: set, difficulty: diff, created_at: at, verification_status: st, teacher_review_status: rv, answer_key: "A",
  category: { class: cls, subject, chapter, topic: "" } });
const sets = { s1: { title: "Test 1" }, s2: { title: "Test 2" } };
const items = [mk("1", "গণিত", "বীজগণিত", "s1", "Class 9", 3, "2026-12-10T20:00:00Z"), mk("2", "গণিত", "বীজগণিত", "s2", "Class 9", 8, "2026-12-11T01:00:00Z"),
  mk("3", "গণিত", "জ্যামিতি", "s1", "Class 10", 8, "2026-12-11T01:00:00Z"), mk("4", "বিজ্ঞান", "আলো", "s1", "Class 9", 1, null, "NEEDS_REVIEW")];
// IST: 20:00Z on 10 Dec is already 11 Dec 01:30 in India; null date must not invent a timestamp
assert.strictEqual(H.istDay("2026-12-10T20:00:00Z"), "2026-12-11");
assert.strictEqual(H.istDay(null), ""); assert.strictEqual(H.istTime(undefined), "");
let g = H.group(items, "set", sets);
assert.deepStrictEqual(g.map(c => [c.name, c.count]).sort(), [["গণিত › জ্যামিতি", 1], ["গণিত › বীজগণিত", 2], ["বিজ্ঞান › আলো", 1]].sort());   // categories never mix
assert.deepStrictEqual(g.find(c => c.name === "গণিত › বীজগণিত").subs.map(s => s.name), ["Test 1", "Test 2"]);
g = H.group(items, "difficulty", sets);
assert.deepStrictEqual(g.find(c => c.name === "গণিত › বীজগণিত").subs.map(s => s.name), ["Difficulty 3", "Difficulty 8"]);
g = H.group(items, "date", sets);
assert.deepStrictEqual(g.find(c => c.name === "গণিত › বীজগণিত").subs.map(s => s.name), ["2026-12-11"]);
assert.deepStrictEqual(g.find(c => c.name === "বিজ্ঞান › আলো").subs.map(s => s.name), ["No date"]);
assert.deepStrictEqual(H.group(items, "class", sets).find(c => c.name === "গণিত › বীজগণিত").subs.map(s => s.name), ["Class 9"]);
assert.strictEqual(H.categoryOf({ category: {} }), "Uncategorised");
// only verified or teacher-approved questions can be imported; rejected never
assert.strictEqual(H.importable(items[0]), true); assert.strictEqual(H.importable(items[3]), false);
assert.strictEqual(H.importable({ ...items[3], teacher_review_status: "approved" }), true);
assert.strictEqual(H.importable({ ...items[0], teacher_review_status: "rejected" }), false);
assert.strictEqual(H.importable({ ...items[0], answer_key: "" }), false);
console.log("hqg grouping tests passed");
