"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const { withCommonRuntime } = require("../../../framework/tests/frontend_runtime_fixture");

const FRONTEND = path.resolve(__dirname, "../frontend/index.js");
const RESOURCE_SLOT = "collection-detail-resource-slot";
const INDEX_SLOT = "collection-detail-link-index-slot";
const ALBUM_SLOT = "collection-detail-album-index-slot";
const flush = () => new Promise((resolve) => setImmediate(resolve));

function setup(options = {}) {
  const listeners = new Map();
  const slots = new Map([RESOURCE_SLOT, INDEX_SLOT, ALBUM_SLOT].map((id) => [id, {
    innerHTML: "",
    contains(node) { return node.owner === id; },
    querySelector() { return null; },
  }]));
  const requests = [];
  const statuses = [];
  const document = {
    getElementById(id) { return slots.get(id) || null; },
    querySelectorAll() { return []; },
    addEventListener(type, callback) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(callback);
    },
    removeEventListener(type, callback) {
      listeners.set(type, (listeners.get(type) || []).filter((value) => value !== callback));
    },
    body: { classList: { add() {}, remove() {} } },
  };
  const window = { document };
  const localStorage = {
    getItem() {
      if (options.storageDenied) throw new Error("Storage access denied");
      return null;
    },
    setItem() {
      if (options.storageDenied) throw new Error("Storage quota exceeded");
    },
    removeItem() {},
  };
  const context = {
    config: options.config,
    fetchJson(url, options) {
      return new Promise((resolve, reject) => requests.push({
        url, options,
        respond(data) { resolve({ res: { ok: true, status: 200 }, data }); },
        reject,
      }));
    },
    setStatus(message, error) { statuses.push({ message, error }); },
  };
  vm.runInNewContext(withCommonRuntime(fs.readFileSync(FRONTEND, "utf8")), {
    window, document, localStorage, URLSearchParams, console,
  }, { filename: FRONTEND });
  const feature = window.JpTvBrowseFeatureRegistry.features[0];
  feature.init(context);
  feature.activate(context);

  function emit(type, attributes, owner = RESOURCE_SLOT, value = "", checked = false) {
    const target = {
      owner, value, checked,
      getAttribute(name) { return attributes[name] ?? null; },
      matches(selector) { return Object.hasOwn(attributes, selector.slice(1, -1)); },
      closest(selector) { return this.matches(selector) ? this : null; },
    };
    for (const callback of listeners.get(type) || []) callback({ target, preventDefault() {} });
  }
  return {
    requests, statuses, feature, context,
    html: (id = RESOURCE_SLOT) => slots.get(id).innerHTML,
    tab(name) { emit("click", { "data-collection-detail-subtab": name }, ""); },
    action(name) { emit("click", { "data-resource-action": name }); },
    rootPath(path) { emit("input", { "data-resource-root-index": "0" }, RESOURCE_SLOT, path); },
    reloadIndex() { emit("click", { "data-link-index-action": "reload" }, INDEX_SLOT); },
    album(action) { emit("click", { "data-album-index": action }, ALBUM_SLOT); },
    kind(key, checked) { emit("input", { "data-album-kind": key }, ALBUM_SLOT, "", checked); },
    bound(name, value) { emit("input", { "data-album-bound": name }, ALBUM_SLOT, value); },
    filter(status) { emit("input", { "data-album-filter": "" }, ALBUM_SLOT, status); },
    search(query) {
      emit("input", { "data-resource-tree-search-input": "" }, RESOURCE_SLOT, query);
      emit("click", { "data-resource-action": "search-tree" });
    },
    select(relpath) { emit("click", { "data-resource-tree-select": relpath }); },
    toggle(relpath, collapsed) {
      const row = { getAttribute() { return relpath; } };
      const wrap = { querySelector() { return row; } };
      const target = { owner: RESOURCE_SLOT,
        classList: { contains() { return collapsed; } },
        closest(selector) {
          if (selector === "[data-resource-tree-toggle]") return this;
          if (selector === ".resource-tree-folder-wrap") return wrap;
          return null;
        },
      };
      for (const callback of listeners.get("click") || []) callback({ target, preventDefault() {} });
    },
  };
}

function folder(name, childrenLoaded = true) {
  return { type: "folder", name, relpath: name, path: "S:\\" + name,
    children_loaded: childrenLoaded, children: [], files: [] };
}

function setupIndex() {
  const app = setup();
  const initial = app.requests.shift();
  assert.equal(initial.url, "/api/collection-detail/resource-libraries/cache");
  assert.equal(initial.options.method, "GET");
  app.tab("index");
  initial.respond(resourceData("stale-library"));
  return app;
}

function resourceData(name, extra = {}) {
  return { ok: true, scanned_at: name, config: { resource_roots: ["S:\\"] },
    tree: { type: "folder", name: "资源库", relpath: "", children_loaded: true,
      children: [folder(name)] }, ...extra };
}

test("collection detail initializes even when browser preference storage is unavailable", () => {
  const app = setup({ storageDenied: true });
  assert.equal(app.feature.label, "库管理");
  assert.match(app.html(), /资源库目录/);
  assert.equal(app.requests[0].url, "/api/collection-detail/resource-libraries/cache");
  app.tab("list");
  app.tab("resource");
  assert.equal(app.requests.length, 1, "retired collection list cannot switch out of the resource browser");
  app.tab("index");
  assert.equal(app.requests.length, 2);
  assert.equal(app.requests[1].url, "/api/collection-detail/link-index?lite=1&quick=1");
});

test("returning to a rerendered table restores the original album action and scroll position", () => {
  const source = fs.readFileSync(path.resolve(__dirname, "../frontend/view.js"), "utf8");
  const window = { scrollX: 80, scrollY: 170, scrollTo(x, y) { this.scrollX = x; this.scrollY = y; } };
  const create = vm.runInNewContext(source.replace("export default", "const management =")
    .replaceAll("export ", "") + "\ncreateTableDetail", { window });
  let click, focused, album, refreshed, disposed;
  const row = (action) => ({
    getAttribute(name) { return name === "data-action" ? action : "a01"; },
    closest() { return this; }, focus() { focused = action; },
  });
  const trigger = row("album-versions");
  const wrap = { scrollTop: 470, scrollLeft: 130 };
  const table = {
    contains(button) { return button === trigger; },
    querySelector() { return wrap; },
    querySelectorAll() { return [row("album-details"), row("album-versions")]; },
  };
  const tools = {}, detail = {};
  const root = {
    querySelector(key) {
      return { "#viewport": table, "#collection-detail-table-tools": tools, "#collection-detail-album-detail": detail }[key];
    },
    addEventListener(type, fn) { if (type === "click") click = fn; },
    removeEventListener(type, fn) { if (type === "click" && click === fn) click = null; },
  };
  const changes = [];
  const controller = create({ root, onOpenChange(open) { changes.push(open); } });
  const ctx = {
    albumDataFeature: {
      activate(data) { album = data; },
      deactivate() { album = null; },
      refreshAfterConfig(data) { refreshed = data; },
      dispose() { disposed = true; },
    },
  };
  click({ target: trigger });
  assert.equal(controller.isOpen(), false);
  controller.activate(ctx);
  click({ target: row("album-details") });
  assert.equal(controller.isOpen(), false, "other album views cannot open the table's detail");
  click({ target: trigger });
  assert.equal(album.openAlbumId, "a01");
  assert.equal(album.openAlbumVersions, true);
  assert.equal(window.scrollY, 0);
  assert.ok(table.hidden && tools.hidden && !detail.hidden);
  controller.refreshAfterConfig(ctx);
  assert.equal(refreshed.openAlbumId, "a01");
  controller.deactivate();
  assert.equal(album, null);
  controller.activate(ctx);
  wrap.scrollTop = wrap.scrollLeft = 0;
  album.backToWorks();
  assert.equal(focused, "album-versions");
  assert.equal(window.scrollX, 80);
  assert.equal(window.scrollY, 170);
  assert.deepEqual(wrap, { scrollTop: 470, scrollLeft: 130 });
  assert.ok(!table.hidden && !tools.hidden && detail.hidden);
  assert.deepEqual(changes, [false, true, false, true, false]);
  click({ target: trigger });
  controller.deactivate();
  focused = null;
  controller.reset();
  assert.equal(controller.isOpen(), false);
  controller.activate(ctx);
  assert.equal(album, null);
  assert.equal(focused, null, "site navigation must not return focus to stale table rows");
  assert.ok(!table.hidden && !tools.hidden && detail.hidden);
  controller.dispose();
  assert.equal(disposed, true);
  assert.equal(click, null);
});

test("resource scanning uses an explicit JSON POST because it writes the scan cache", async () => {
  const app = setup();
  app.tab("resource");
  app.requests[0].respond(resourceData("cached-library"));
  await flush();
  app.action("scan");
  const scan = app.requests[1];
  assert.equal(scan.url, "/api/collection-detail/resource-libraries/scan");
  assert.equal(scan.options.method, "POST");
  assert.equal(scan.options.headers["Content-Type"], "application/json; charset=utf-8");
  assert.deepEqual(JSON.parse(scan.options.body), {});
  scan.respond(resourceData("fresh-library"));
  await flush();
  assert.match(app.html(), /fresh-library/);
});

test("resource directory drafts survive configuration changes and saving refreshes the shared session once", async () => {
  const config = { link_index: { resource_roots: ["S:/Original"] } };
  const app = setup({ config });
  let reloads = 0;
  app.context.loadServerConfig = async () => {
    reloads++;
    config.link_index = { resource_roots: ["S:/Updated"] };
    app.feature.refreshAfterConfig(app.context);
  };
  app.action("toggle-root-config");
  assert.match(app.html(), /value="S:\/Original"/);
  app.rootPath("S:/Updated");
  app.requests[0].respond(resourceData("cached-library"));
  await flush();
  app.feature.refreshAfterConfig(app.context);
  assert.match(app.html(), /cached-library/);
  assert.match(app.html(), /value="S:\/Updated"/);
  app.action("save-roots");
  app.action("save-roots");
  assert.equal(app.requests.length, 2);
  assert.equal(app.requests[1].url, "/api/collection-detail/resource-libraries/config");
  assert.deepEqual(JSON.parse(app.requests[1].options.body), { roots: [{ path: "S:/Updated", excludes: [] }] });
  app.requests[1].respond({ ok: true, config: { resource_roots: ["S:/Updated"] } });
  await flush();
  assert.equal(reloads, 1);
  assert.equal(app.requests.length, 2);
  assert.match(app.html(), /value="S:\/Updated"/);
  assert.equal(app.statuses.at(-1).error, false);
});

test("a failed config refresh after saving roots reports the completed write without retrying it", async () => {
  const app = setup();
  assert.match(app.html(), /data-resource-action="save-roots" disabled/);
  app.requests[0].respond(resourceData("cached-library"));
  await flush();
  app.context.loadServerConfig = async () => { throw new Error("unavailable"); };
  app.action("toggle-root-config");
  app.rootPath("S:/New");
  app.action("save-roots");
  app.requests[1].respond({ ok: true, config: { resource_roots: ["S:/New"] } });
  await flush();
  assert.match(app.statuses.at(-1).message, /已保存.*刷新失败.*unavailable/);
  assert.match(app.html(), /value="S:\/New"/);
  assert.equal(app.requests.length, 2);
});

test("collapsed resource trees omit hidden descendants and reveal one requested level", async () => {
  const app = setup();
  const parent = folder("root:0");
  const child = folder("root:0/child");
  child.children = [folder("root:0/child/grandchild")];
  parent.children = [child];
  app.tab("resource");
  app.requests[0].respond({ ok: true, tree: { type: "folder", relpath: "", children_loaded: true, children: [parent] } });
  await flush();
  app.action("collapse-tree");
  assert.doesNotMatch(app.html(), /data-resource-tree-select="root:0\/child"/);
  assert.doesNotMatch(app.html(), /data-resource-tree-select="root:0\/child\/grandchild"/);
  app.toggle("root:0", true);
  assert.match(app.html(), /data-resource-tree-select="root:0\/child"/);
  assert.doesNotMatch(app.html(), /data-resource-tree-select="root:0\/child\/grandchild"/);
  app.select("root:0/child");
  assert.match(app.html(), /data-resource-tree-select="root:0\/child\/grandchild"/);
  app.toggle("root:0/child", true);
  assert.match(app.html(), /resource-tree-folder-row[^>]+data-resource-tree-select="root:0\/child\/grandchild"/);
  app.select("");
  app.toggle("root:0", false);
  assert.doesNotMatch(app.html(), /data-resource-tree-select="root:0\/child"/);
  app.toggle("root:0", true);
  assert.match(app.html(), /resource-tree-folder-row[^>]+data-resource-tree-select="root:0\/child\/grandchild"/);
  assert.equal(app.requests.length, 1, "expanding loaded folders must not make redundant requests");
});

test("initial index read uses quick mode until the user explicitly checks actual targets", async () => {
  const app = setupIndex();
  assert.equal(app.requests.length, 1);
  assert.equal(app.requests[0].url, "/api/collection-detail/link-index?lite=1&quick=1");
  app.requests[0].respond({ ok: true, quick: true, plan_summary: { total: 9 } });
  await flush();
  assert.match(app.html(INDEX_SLOT), /目标未核验/);
  assert.match(app.html(INDEX_SLOT), />核对实际目标<\/button>/);
  app.reloadIndex();
  assert.equal(app.requests.length, 2);
  assert.equal(app.requests[1].url, "/api/collection-detail/link-index?lite=1&refresh_links=1");
  app.requests[1].respond({ ok: true, plan_summary: { total: 9 } });
  await flush();
  assert.doesNotMatch(app.html(INDEX_SLOT), /目标未核验/);
});

const kinds = ["Date", "Artist", "Gallery", "Event", "Magazine", "Shop", "Category", "Site", "Custom"];

function albumIndex(created = false, selected = kinds) {
  return {
    ok: true, revision: "r1", root: "R:/LinkImage", total: 3, kinds: selected, stale: 0, removed: 0,
    pending: created ? 0 : 1, existing: 1, skipped: 1, created: created ? 1 : 0,
    items: [
      { kind: selected[0], title: "Art <2020>", target: "D:/Art", link: "R:/LinkImage/[2020]/Art.lnk", status: created ? "created" : "pending" },
      { kind: selected.at(-1), title: "Prints", target: "D:/Prints", link: "R:/LinkImage/[2021]/Prints.lnk", status: "existing" },
      { kind: selected[0], title: "Calendar", target: "", link: "", status: "skipped", reason: "缺少 <目录>" },
    ],
  };
}

test("album shortcuts are explicit, escape metadata, and use only the reviewed revision", async () => {
  const app = setupIndex();
  assert.equal(app.requests.length, 1);
  assert.match(app.html(ALBUM_SLOT), /生成图集快捷方式/);
  app.album("preview"); app.album("generate");
  assert.equal(app.requests.length, 2);
  assert.equal(app.requests[1].url, "/api/image-manager/index/preview");
  assert.equal(app.requests[1].options.method, "POST");
  assert.deepEqual(JSON.parse(app.requests[1].options.body), { kinds });
  app.requests[1].respond(albumIndex());
  await flush();
  assert.equal(app.requests.length, 2);
  assert.match(app.html(ALBUM_SLOT), /待创建 1 · 已有 1 · 跳过 1/);
  assert.match(app.html(ALBUM_SLOT), /缺少 &lt;目录&gt;[\s\S]*Art &lt;2020&gt;/);
  app.requests[0].respond({ ok: true, quick: true, plan_summary: { total: 7 } });
  await flush();
  assert.match(app.html(ALBUM_SLOT), /R:\/LinkImage/);
  app.album("generate"); app.album("generate");
  assert.equal(app.requests.length, 3);
  assert.equal(app.requests[2].url, "/api/image-manager/index/generate");
  assert.deepEqual(JSON.parse(app.requests[2].options.body), { kinds, revision: "r1" });
  app.requests[2].respond(albumIndex(true));
  await flush();
  assert.match(app.html(ALBUM_SLOT), /新建 1 · 已有 1 · 跳过 1/);
  assert.match(app.html(INDEX_SLOT), /压制索引 7/);
});

test("one-click album generation obtains a plan and never posts a stale or malformed plan", async () => {
  const app = setupIndex();
  app.album("generate");
  app.requests[1].respond({ ...albumIndex(), pending: 0 });
  await flush();
  assert.match(app.html(ALBUM_SLOT), /结果不完整/);
  assert.equal(app.requests.length, 2);
  app.album("generate");
  app.feature.deactivate(app.context);
  app.requests[2].respond(albumIndex());
  await flush();
  assert.equal(app.requests.length, 3);
  assert.equal(app.html(ALBUM_SLOT), "");
  app.feature.activate(app.context);
  app.album("generate");
  app.requests.at(-1).respond(albumIndex());
  await flush();
  assert.equal(app.requests.at(-1).url, "/api/image-manager/index/generate");
  app.requests.at(-1).respond({ ok: false, error: "图集已变化，请重新预览" });
  await flush();
  assert.match(app.html(ALBUM_SLOT), /图集已变化，请重新预览/);
  assert.doesNotMatch(app.html(ALBUM_SLOT), /已创建/);
  app.album("generate");
  assert.equal(app.requests.at(-1).url, "/api/image-manager/index/preview");
  const count = app.requests.length;
  app.requests.at(-1).respond({ ...albumIndex(), items: [], total: 0, pending: 0, skipped: 0, existing: 0 });
  await flush();
  assert.equal(app.requests.length, count);
  assert.match(app.html(ALBUM_SLOT), /所选分类暂无可生成的索引项/);
});

test("album index selection is independent of video settings, and Post requires an explicit, bounded range", async () => {
  const app = setupIndex();
  app.album("clear");
  app.album("preview");
  assert.match(app.html(ALBUM_SLOT), /至少选择一种/);
  app.kind("Artist", true);
  app.kind("Site", true);
  app.album("preview");
  assert.deepEqual(JSON.parse(app.requests.at(-1).options.body), { kinds: ["Artist", "Site"] });
  app.requests.at(-1).respond(albumIndex(false, ["Artist", "Site"]));
  await flush();
  app.filter("skipped");
  assert.match(app.html(ALBUM_SLOT), /Calendar/);
  assert.doesNotMatch(app.html(ALBUM_SLOT), /Prints/);
  app.kind("Site", false);
  app.kind("Post", true);
  for (const [start, end] of [["", ""], ["1e2", "120"], ["0", "9"], ["20", "2"], ["1", "1001"], ["2147483647", "2147483648"]]) {
    app.bound("post_start", start);
    app.bound("post_end", end);
    app.album("generate");
    assert.match(app.html(ALBUM_SLOT), /role="alert"/);
  }
  assert.equal(app.requests.length, 2);
  app.bound("post_start", "23");
  app.bound("post_end", "1022");
  app.album("generate");
  const params = { kinds: ["Artist", "Post"], post_start: 23, post_end: 1022 };
  assert.equal(app.requests.at(-1).url, "/api/image-manager/index/preview");
  assert.deepEqual(JSON.parse(app.requests.at(-1).options.body), params);
  app.requests.at(-1).respond(albumIndex(false, ["Post", "Artist"]));
  await flush();
  assert.deepEqual(JSON.parse(app.requests.at(-1).options.body), { ...params, revision: "r1" });
  app.requests.at(-1).respond(albumIndex(true, ["Post", "Artist"]));
  await flush();
  app.album("clear");
  app.album("select");
  app.album("preview");
  assert.deepEqual(JSON.parse(app.requests.at(-1).options.body), { kinds });
});

function updatePlan(removed = false, selected = kinds) {
  const result = albumIndex(removed, selected);
  result.total += 1;
  const status = removed ? "removed" : "stale";
  result[status] += 1;
  result.items.push({ title: "Outdated", kind: selected[0], link: "R:/LinkImage/old.lnk", status });
  return result;
}

test("updates require explicit confirmation on the matching plan, even if only obsolete links remain", async () => {
  const app = setupIndex();
  app.album("confirm");
  assert.equal(app.requests.length, 1);
  app.album("update");
  assert.equal(app.requests[1].url, "/api/image-manager/index/preview");
  assert.deepEqual(JSON.parse(app.requests[1].options.body), { kinds, mode: "update" });
  const plan = updatePlan();
  plan.items.shift();
  plan.total -= 1;
  plan.pending = 0;
  app.requests[1].respond(plan);
  await flush();
  assert.equal(app.requests.length, 2);
  assert.match(app.html(ALBUM_SLOT), /移除 1 个.*确认更新/);
  assert.match(app.html(ALBUM_SLOT), /Outdated.*Calendar/);
  app.filter("skipped");
  app.album("confirm"); app.album("confirm");
  assert.equal(app.requests.length, 3);
  assert.equal(app.requests[2].url, "/api/image-manager/index/generate");
  assert.deepEqual(JSON.parse(app.requests[2].options.body), { kinds, mode: "update", revision: "r1" });
  const result = updatePlan(true);
  result.items.shift();
  result.total -= 1;
  result.created = 0;
  app.requests[2].respond(result);
  await flush();
  assert.match(app.html(ALBUM_SLOT), /已移除 1/);
  assert.doesNotMatch(app.html(ALBUM_SLOT), /确认更新/);
  app.album("confirm");
  assert.equal(app.requests.length, 3);
});

test("normal generation cannot reuse an update plan or accept unexpected removal or index kinds", async () => {
  const app = setupIndex();
  app.album("update");
  app.requests[1].respond(updatePlan());
  await flush();
  app.album("generate");
  assert.equal(app.requests[2].url, "/api/image-manager/index/preview");
  assert.deepEqual(JSON.parse(app.requests[2].options.body), { kinds });
  app.requests[2].respond(updatePlan());
  await flush();
  assert.match(app.html(ALBUM_SLOT), /结果不完整/);
  app.album("generate");
  app.requests[3].respond(albumIndex(false, ["Date"]));
  await flush();
  assert.match(app.html(ALBUM_SLOT), /结果不完整/);
  assert.equal(app.requests.length, 4);
});

test("editing Post range or album categories invalidates a previous update confirmation", async () => {
  const app = setupIndex();
  app.album("clear");
  app.kind("Post", true);
  app.bound("post_start", "10"); app.bound("post_end", "10");
  app.album("update");
  app.requests.at(-1).respond(updatePlan(false, ["Post"]));
  await flush();
  app.bound("post_end", "11");
  app.album("confirm");
  assert.equal(app.requests.length, 2);
  app.album("update");
  app.requests.at(-1).respond(updatePlan(false, ["Post"]));
  await flush();
  app.kind("Date", true);
  app.album("confirm");
  assert.equal(app.requests.length, 3);
  assert.doesNotMatch(app.html(ALBUM_SLOT), /确认更新/);
});

test("older index reloads cannot replace the most recent visible index", async () => {
  const app = setupIndex();
  app.reloadIndex();
  assert.equal(app.requests.length, 2);
  app.requests[1].respond({ ok: true, plan_summary: { total: 222 } });
  await flush();
  assert.match(app.html(INDEX_SLOT), /索引 222 项/);
  app.requests[0].respond({ ok: true, plan_summary: { total: 111 } });
  await flush();
  assert.match(app.html(INDEX_SLOT), /索引 222 项/);
  assert.doesNotMatch(app.html(INDEX_SLOT), /索引 111 项/);
});

test("search result folding works independently and clearing search restores ordinary folding", async () => {
  const app = setup();
  const parent = folder("root:0");
  parent.children = [folder("root:0/matched")];
  const data = { ok: true, tree: { type: "folder", relpath: "", children_loaded: true, children: [parent] } };
  const childRow = /resource-tree-folder-row[^>]+data-resource-tree-select="root:0\/matched"/;
  app.tab("resource");
  app.requests[0].respond(data);
  await flush();
  app.action("collapse-tree");
  assert.doesNotMatch(app.html(), childRow);
  app.search("matched");
  app.requests[1].respond({ ...data, query: "matched" });
  await flush();
  assert.match(app.html(), childRow, "fresh matches should be visible even if the ordinary tree was folded");
  app.toggle("root:0", false);
  assert.doesNotMatch(app.html(), childRow, "the user's fold must override initial search expansion");
  app.toggle("root:0", true);
  assert.match(app.html(), childRow);
  app.action("collapse-tree");
  assert.doesNotMatch(app.html(), childRow);
  app.action("expand-tree");
  assert.match(app.html(), childRow);
  app.action("clear-search");
  assert.doesNotMatch(app.html(), childRow, "search expansion must not overwrite ordinary tree folding");
  assert.equal(app.requests.length, 2);
});

test("reopening the resource tab starts a fresh read and discards the former tab's response", async () => {
  const app = setup();
  app.tab("resource");
  app.feature.deactivate(app.context);
  app.feature.activate(app.context);
  assert.equal(app.requests.length, 2);
  app.requests[1].respond(resourceData("current-library"));
  await flush();
  app.requests[0].respond(resourceData("stale-library"));
  await flush();
  assert.match(app.html(), /current-library/);
  assert.doesNotMatch(app.html(), /stale-library/);
  assert.doesNotMatch(app.html(), /data-resource-action="scan" disabled/);
});

test("an old search cannot stop the current loading indicator or surface its error", async () => {
  const app = setup();
  app.tab("resource");
  app.requests[0].respond(resourceData("base-library"));
  await flush();
  app.search("old-query");
  app.search("new-query");
  app.requests[1].reject(new Error("outdated failure"));
  await flush();
  assert.match(app.html(), /data-resource-action="search-tree" disabled/);
  assert.equal(app.statuses.some((value) => value.message.includes("outdated failure")), false);
  app.requests[2].respond(resourceData("new-result", { query: "new-query" }));
  await flush();
  assert.match(app.html(), /new-result/);
  assert.doesNotMatch(app.html(), /data-resource-action="search-tree" disabled/);
});

test("clearing and repeating the same search ignores its earlier response", async () => {
  const app = setup();
  app.tab("resource");
  app.requests[0].respond(resourceData("base-library"));
  await flush();
  app.search("repeat");
  app.action("clear-search");
  app.search("repeat");
  app.requests[2].respond(resourceData("new-result", { query: "repeat" }));
  await flush();
  app.requests[1].respond(resourceData("stale-result", { query: "repeat" }));
  await flush();
  assert.match(app.html(), /new-result/);
  assert.doesNotMatch(app.html(), /stale-result/);
});

test("a slow directory response does not switch selection back from the user's newer folder", async () => {
  const app = setup();
  app.tab("resource");
  const data = resourceData("base");
  data.tree.children = [folder("slow", false), folder("current", true)];
  app.requests[0].respond(data);
  await flush();
  app.select("slow");
  app.select("current");
  app.requests[1].respond({ ok: true, node: folder("slow") });
  await flush();
  assert.match(app.html(), /link-index-list-location">S:\\current</);
  assert.doesNotMatch(app.html(), /link-index-list-location">S:\\slow</);
});

test("a directory read from a previous scan cannot modify a freshly reopened resource tree", async () => {
  const app = setup();
  app.tab("resource");
  const data = resourceData("shared");
  data.tree.children = [folder("shared", false)];
  app.requests[0].respond(data);
  await flush();
  app.select("shared");
  app.feature.deactivate(app.context);
  app.feature.activate(app.context);
  app.requests[2].respond(resourceData("shared"));
  await flush();
  const staleNode = folder("shared");
  staleNode.name = "stale-node";
  app.requests[1].respond({ ok: true, node: staleNode });
  await flush();
  assert.doesNotMatch(app.html(), /stale-node/);
});
