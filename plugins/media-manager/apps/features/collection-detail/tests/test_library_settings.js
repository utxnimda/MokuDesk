"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function setup() {
  const source = file => fs.readFileSync(path.resolve(__dirname, file), "utf8");
  const sandbox = vm.createContext({ window: {} });
  vm.runInContext(source("../../../framework/frontend/src/common/runtime.js"), sandbox);
  vm.runInContext(source("../../../framework/frontend/src/common/enum-fields.js"), sandbox);
  const create = vm.runInContext(source("../frontend/library-settings.js")
    .replace("export function", "function") + "\ncreateLibrarySettings", sandbox);
  const elements = new Map();
  function node(id) {
    if (!elements.has(id)) elements.set(id, {
      hidden: id === "enum-editor-panel", listeners: new Map(),
      setAttribute(key, value) { this[key] = value; },
      addEventListener(key, handler) { this.listeners.set(key, handler); },
      removeEventListener(key, handler) { if (this.listeners.get(key) === handler) this.listeners.delete(key); },
      contains() { return true; },
      querySelector() { return null; },
      click() { return this.listeners.get("click")?.({ target: this }); },
    });
    return elements.get(id);
  }
  const config = {
    config_used: "config.yaml",
    paths: { filesystem_root: "DB", history_root: "History" },
    link_index: { shortcut_roots: [" Videos ", "", "Albums"], layout_levels: ["Year", "Title"], shortcut_name: "Version" },
    enum_options: { press_format: ["BD", { value: "DVD" }], press_group: ["VCB", 'A" < B'] },
  };
  const listener = new Set();
  const app = {
    requests: [], notices: [], changes: 0, modifiable: true,
    config, node, listener,
    edit(action, enumKey, index, value) {
      const type = action === "enum-input" ? "input" : "click";
      node("enum-editor-body").listeners.get(type)({ target: {
        closest() { return this; }, dataset: { action, enumKey, enumRowIndex: String(index) }, value,
      } });
    },
  };
  const library = {
    context: { config },
    subscribe(fn) { listener.add(fn); return () => listener.delete(fn); },
    async reload() {
      if (app.failRead) throw new Error("read failed");
      listener.forEach(fn => fn(config));
    },
  };
  const controls = create({
    root: { querySelector: id => node(id.slice(1)) }, library,
    canSave: () => app.modifiable, onSaved() { app.changes++; },
    setStatus(text, error) { app.notices.push({ text, error }); },
    async fetchJson(url, opts) {
      app.requests.push([url, opts.method, JSON.parse(opts.body)]);
      if (app.failWrite) return { res: { ok: false }, data: { error: "write failed" } };
      return { res: { ok: true }, data: { ok: true, data_writes: [{}] } };
    },
    enumFields: sandbox.window.NimdaEnumFields, esc: sandbox.window.NimdaCommon.escapeHtml,
  });
  return Object.assign(app, { library, controls });
}

test("library paths and enum editing work without loading the table and dispose cleanly", async () => {
  const { node, controls, listener, requests, library, config } = setup();
  await library.reload();
  assert.equal(node("cfg-used-path").value, "config.yaml");
  assert.equal(node("cfg-fs-root").value, "DB");
  assert.equal(node("cfg-history-root").value, "History");
  assert.equal(node("cfg-link-shortcut-root").title, "Videos / Albums");
  assert.equal(node("cfg-link-layout").value, "Year / Title");
  assert.equal(node("cfg-link-name").value, "Version");
  config.link_index = { shortcut_root: "Legacy" };
  await node("btn-reload-cfg").click();
  assert.equal(node("cfg-link-shortcut-root").value, "Legacy");
  assert.equal(node("btn-enum-editor").disabled, false);
  node("btn-enum-editor").click();
  const html = node("enum-editor-body").innerHTML;
  assert.match(html, /value="DVD"/);
  assert.match(html, /value="A&quot; &lt; B"/);
  assert.equal(requests.length, 0);
  controls.dispose();
  assert.equal(listener.size, 0);
  for (const id of ["btn-reload-cfg", "btn-enum-editor", "btn-enum-save", "btn-enum-close", "enum-editor-body"]) {
    assert.equal(node(id).listeners.size, 0);
  }
});

test("blocked or rejected enum writes retain the pending edits and success refreshes once", async () => {
  const app = setup();
  const { node, edit, notices, requests } = app;
  await app.library.reload();
  node("btn-enum-editor").click();
  edit("enum-input", "press_format", 1, "BD ");
  await node("btn-enum-save").click();
  assert.match(notices.at(-1).text, /重复/);
  edit("enum-input", "press_format", 1, "DVDRip");
  edit("enum-delete", "press_format", 0);
  edit("enum-delete", "press_format", 0);
  edit("enum-delete", "press_group", 1);
  edit("enum-add", "press_group");
  edit("enum-input", "press_group", 2, "JSUM");
  app.modifiable = false;
  await node("btn-enum-save").click();
  assert.match(notices.at(-1).text, /请先完成表格编辑/);
  assert.equal(requests.length, 0);
  app.modifiable = true;
  app.failWrite = true;
  await node("btn-enum-save").click();
  assert.equal(node("enum-editor-panel").hidden, false);
  assert.match(notices.at(-1).text, /write failed/);
  assert.equal(app.changes, 0);
  app.failWrite = false;
  await Promise.all([node("btn-enum-save").click(), node("btn-enum-save").click()]);
  assert.equal(requests.length, 2);
  assert.deepEqual(requests[1], ["/api/config/enum-edits", "POST", { edits: [
    { enum_key: "press_format", action: "rename", value: "DVD", new_value: "DVDRip" },
    { enum_key: "press_group", action: "delete", value: 'A" < B' },
    { enum_key: "press_group", action: "add", new_value: "JSUM" },
  ] }]);
  assert.equal(app.changes, 1);
  assert.equal(node("enum-editor-panel").hidden, true);
  assert.match(notices.at(-1).text, /同步更新 1 个 YAML/);
});

test("changed configuration stops a stale draft and a failed post-write refresh never repeats a write", async () => {
  const app = setup();
  const { node, edit, notices, requests } = app;
  await app.library.reload();
  node("btn-enum-editor").click();
  edit("enum-input", "press_format", 0, "Blu-ray");
  app.config.enum_options.press_format.push("WEB");
  await node("btn-reload-cfg").click();
  await node("btn-enum-save").click();
  assert.match(notices.at(-1).text, /配置已变化/);
  assert.equal(requests.length, 0);
  node("btn-enum-close").click();
  node("btn-enum-editor").click();
  edit("enum-input", "press_format", 0, "Blu-ray");
  app.failRead = true;
  await node("btn-enum-save").click();
  assert.match(notices.at(-1).text, /已保存，刷新失败/);
  assert.equal(notices.at(-1).error, true);
  assert.equal(node("btn-enum-editor").disabled, true);
  await node("btn-enum-save").click();
  assert.equal(requests.length, 1);
  assert.equal(app.changes, 1);
  app.failRead = false;
  await node("btn-reload-cfg").click();
  assert.equal(node("btn-enum-editor").disabled, false);
});
