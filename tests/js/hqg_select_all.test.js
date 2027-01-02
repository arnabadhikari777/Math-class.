// "Select all usable" must tick the existing cards and must NOT rebuild the list (rebuilding made the page jump to the top).
// Runs static/js/hybrid_generated.js in node with a minimal fake DOM - no browser, no packages.
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const src = fs.readFileSync(path.join(__dirname, '..', '..', 'static', 'js', 'hybrid_generated.js'), 'utf8');

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.on = {}; this.className = ''; this.value = ''; this.dataset = {}; this.removed = 0;
    this.classList = { toggle: (c, f) => { const s = new Set(this.className.split(' ').filter(Boolean)); f ? s.add(c) : s.delete(c); this.className = [...s].join(' '); } }; }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  appendChild(c) { this.children.push(c); c.parent = this; return c; }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); this.removed++; return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') this.className = v; if (k === 'value') this.value = v; }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(n, f) { this.on[n] = f; }
  closest(sel) { let n = this; while (n && !(' ' + n.className + ' ').includes(' ' + sel.slice(1) + ' ')) n = n.parent; return n; }
  all(out = []) { this.children.forEach(c => { out.push(c); c.all(out); }); return out; }
  querySelector() { return this.all().find(n => n.tag === 'input'); }
  querySelectorAll() { return this.all().filter(n => (' ' + n.className + ' ').includes(' hqb-card ')); }
}
const ids = {}, byId = id => ids[id] || (ids[id] = new Node('div'));
const root = byId('hqg'); root.dataset = { apiUrl: 'https://api.test', csrf: 'x', launchTokenUrl: '/token', importUrl: '/i/0' };
byId('hqg-by').value = 'set';
const q = (id, extra) => Object.assign({ id, question_text: id, answer_key: 'A', options: {}, difficulty: 1, set_id: 's' }, extra);
const json = data => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(data) });
const fetch = url => {
  if (url === '/token') return json({ ok: true, token: 't' });
  if (url.includes('sso')) return json({ ok: true, data: { session_token: 's' } });
  if (url.includes('generated-questions')) return json({ data: { total: 3, questions: [q('a'), q('b'), q('c', { teacher_review_status: 'rejected' })] } });
  return json({ data: { categories: [], sets: [] } });
};
const document = { getElementById: byId, createElement: t => new Node(t), dispatchEvent() {} };
vm.runInNewContext(src, { window: {}, document, fetch, URLSearchParams, Intl, Date, setTimeout, clearTimeout });

setTimeout(() => {
  const list = byId('hqg-list'), cards = list.querySelectorAll();
  assert.strictEqual(cards.length, 3);
  const box = c => c.querySelector('input');
  const button = list.all().find(n => n.tag === 'button');
  const category = list.firstChild;
  button.on.click();
  assert.strictEqual(list.removed, 0, 'list must not be cleared');
  assert.strictEqual(list.firstChild, category, 'same category element (open / closed state kept)');
  assert.deepStrictEqual(cards.map(c => !!box(c).checked), [true, true, false]);
  assert(cards[0].className.includes('sel') && !cards[2].className.includes('sel'));
  assert.strictEqual(byId('hqg-count').textContent, '2 selected');
  box(cards[0]).checked = false; box(cards[0]).on.change();
  assert.strictEqual(byId('hqg-count').textContent, '1 selected');
  byId('hqg-clear').on.click();
  assert.strictEqual(list.removed, 0);
  assert.deepStrictEqual(cards.map(c => !!box(c).checked), [false, false, false]);
  assert.strictEqual(byId('hqg-count').textContent, '0 selected');
  console.log('ok - select all usable keeps the list in place');
}, 50);
