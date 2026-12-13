"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../frontend/resource-maintenance.js"), "utf8");
const flush = () => new Promise(resolve => setImmediate(resolve));

function setup(initial = "") {
  const requests = [];
  const fields = new Map();
  function field(key) {
    if (!fields.has(key)) fields.set(key, {
      value: "", hidden: true, classList: { add() {}, remove() {}, toggle() {} },
      querySelector: field, append() {}, prepend() {}, replaceChildren() {}, add() {},
    });
    return fields.get(key);
  }
  const entry = field("path");
  const form = field("form");
  form.elements = { path: entry, history: field("history") };
  const dialog = { querySelector: field, setAttribute() {}, showModal() { this.open = true; } };
  const document = {
    body: { append() {} },
    createElement(tag) { return tag === "dialog" ? dialog : field(tag); },
  };
  const open = vm.runInNewContext(source.replace("export function", "function") + "\nopenDirectoryReview", {
    document, Option: class {},
  });
  open((url, opts) => new Promise(resolve => {
    assert.equal(url, "/api/collection-detail/resource-libraries/completion");
    assert.equal(opts.method, "POST");
    requests.push({
      body: JSON.parse(opts.body),
      reply(data) { resolve({ res: { ok: data.ok }, data }); },
    });
  }), initial);
  return {
    requests, entry, dialog, toggle: field("[data-toggle]"), status: field('[role="status"]'),
    check(value) {
      entry.value = value;
      entry.oninput();
      form.onsubmit({ preventDefault() {} });
    },
  };
}

const reviewed = value => ({
  ok: true, path: value, expected: "checked-" + value, can_mark: true,
  completion_marked: false, bindings: [], issue: "",
});

test("history opens without probing any path and late results cannot authorize edits", async () => {
  const ui = setup();
  assert.deepEqual(ui.requests.map(x => x.body), [{}]);
  ui.requests[0].reply({ ok: true, items: [{ path: "U:/Offline", completion_marked: true }] });
  await flush();
  assert.equal(ui.requests.length, 1);
  ui.check("T:/Old");
  ui.check("T:/Current");
  ui.requests[2].reply(reviewed("T:/Current"));
  ui.requests[1].reply(reviewed("T:/Old"));
  await flush();
  assert.equal(ui.entry.value, "T:/Current");
  assert.equal(ui.toggle.hidden, false);
  ui.entry.value = "T:/Changed";
  ui.entry.oninput();
  assert.equal(ui.toggle.hidden, true);
  ui.toggle.onclick();
  assert.equal(ui.requests.length, 3);
});

test("one explicit click sends one revision-bound change and an error forces rechecking", async () => {
  const ui = setup("T:/Custom");
  ui.requests[1].reply(reviewed("T:/Custom"));
  await flush();
  ui.toggle.onclick();
  ui.toggle.onclick();
  assert.equal(ui.requests.length, 3);
  assert.deepEqual(ui.requests[2].body, { path: "T:/Custom", completed: true, expected: "checked-T:/Custom" });
  ui.requests[2].reply({ ok: false, error: "目录已变化" });
  await flush();
  assert.equal(ui.status.textContent, "目录已变化");
  assert.equal(ui.toggle.hidden, true);
  ui.requests[3].reply({ ok: true, items: [] });
  ui.check("T:/Custom");
  ui.requests[4].reply({ ...reviewed("T:/Custom"), issue: "目录离线" });
  await flush();
  assert.match(ui.status.textContent, /暂无法核实.*目录离线/);
  assert.equal(ui.toggle.hidden, true);
});
