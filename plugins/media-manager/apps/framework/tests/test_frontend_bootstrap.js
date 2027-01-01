"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const ROOT = path.resolve(__dirname, "../..");
const tick = () => new Promise((resolve) => setImmediate(resolve));

async function setup(options = {}) {
  class Element {
    constructor(id = "") {
      this.id = id; this.value = ""; this.checked = false; this.disabled = false;
      this.style = {}; this.hidden = false; this.textContent = ""; this.innerHTML = ""; this.attrs = {};
      this.children = []; this.listeners = new Map();
      this.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
    }
    addEventListener(type, callback) { if (!this.listeners.has(type)) this.listeners.set(type, new Set()); this.listeners.get(type).add(callback); }
    removeEventListener(type, callback) { this.listeners.get(type)?.delete(callback); }
    click() { this.emit("click"); }
    focus() { document.activeElement = this; }
    emit(type, event = {}) { [...(this.listeners.get(type) || [])].forEach((callback) => callback({ target: this, stopPropagation() {}, ...event })); }
    setAttribute(name, value) { this.attrs[name] = value; }
    getAttribute(name) { return this.attrs[name] ?? null; }
    removeAttribute(name) { delete this.attrs[name]; }
    get firstChild() { return this.children[0] || null; }
    appendChild(child) { this.children = this.children.filter((item) => item !== child); this.children.push(child); child.parentElement = child.parentNode = this; }
    removeChild(child) { this.children = this.children.filter((item) => item !== child); child.parentElement = child.parentNode = null; }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    contains(child) { return this.children.includes(child); }
    querySelector(selector) { if (selector.startsWith("#")) return elements.get(selector.slice(1)); return this.children.find((child) => "." + child.className === selector) || null; }
    querySelectorAll() { return []; }
  }
  const elements = new Map();
  const document = new Element();
  document.documentElement = new Element();
  document.body = new Element("body");
  const nav = new Element("nav");
  const shell = new Element("shell");
  document.getElementById = (id) => elements.get(id) || [...nav.children, ...shell.children].find((el) => el.id === id) || null;
  document.createElement = () => new Element();
  document.querySelector = (selector) => selector === ".app-tabs" ? nav : selector === ".app-shell" ? shell : null;
  const requests = [];
  const notices = [];
  const imports = [];
  const albumRows = (options.albums || []).map(row => ({
    domain: "image", album_id: row.id, name: row.title, date: { start: "2014" }, variant_count: row.variants.length,
    source_count: row.sources.length, album_formats: ["PNG"],
  }));
  const storage = new Map();
  if (options.restoreDb) storage.set("nimda.collectionDetail.lastDbCatalogLoad.v2", JSON.stringify({ mode: "all", filesystem_root: "fixture" }));
  const window = new Element();
  window.document = document;
  window.localStorage = { getItem(key) { return storage.get(key) || null; }, setItem(key, value) { storage.set(key, value); }, removeItem(key) { storage.delete(key); } };
  window.NimdaOperationCenter = {
    attachStatus() {},
    notice(message, isError) { notices.push({ message, isError }); },
    async fetchJson(url, init) {
      requests.push(url);
      if (url === "/api/config" && options.unmountDuringConfig) window.App.beforeUnmount.call(app);
      if (url === "/api/config" && options.failConfig) throw new Error("配置不可用");
      if (url === "/api/config") return { res: { ok: true, status: 200 }, data: {
        ok: true, enum_options: options.enumOptions || {}, enum_labels: options.enumLabels || {}, enum_section_labels: {},
        app: { features: options.features || [{ id: "collection-detail", label: "库管理", order: 10 }, { id: "collection-info", label: "收集情况", order: 20 }, { id: "directory-organizer", label: "目录整理", order: 30 }] },
        paths: { filesystem_root: "fixture", catalog_yaml_relpaths: [] }, default_load: { enabled: !!options.restoreDb },
      } };
      if (url === "/api/collection-detail/resource-libraries/cache")
        return { res: { ok: true }, data: { ok: true, config: {}, libraries: [] } };
      if (url === "/api/catalog-library/browse" && options.albumError)
        return { res: { ok: true }, data: { ok: true, total: 1, items: [{ name: "Video", id: "v1" }], album_error: options.albumError } };
      if (url === "/api/catalog-library/browse" && options.albums)
        return { res: { ok: true }, data: { ok: true, total: options.albums.length,
          items: options.albums.map(a => ({ name: a.title, id: "album:" + a.id, album_id: a.id, domain_label: "图集" })),
          facets: { domains: [{ value: "animation", label: "动画", count: 0 }, { value: "image-album", label: "图集", count: options.albums.length }] } } };
      if (url === "/api/catalog-library/browse" || url === "/api/catalog-library/people-library/browse")
        return { res: { ok: true, status: 200 }, data: { ok: true, items: [], total: 0 } };
      if (url === "/api/site-collection/inspect") {
        const { view, kind, number } = JSON.parse(init.body);
        return { res: { ok: true }, data: { ok: true, status: "ok", items: [], total: 0, stats: {}, progress: {},
          ...(view === "detail" ? { resource: { number, kind, albums: [] } } : {}) } };
      }
      if (url === "/api/image-manager/list")
        return { res: { ok: true, status: 200 }, data: { ok: true, revision: "v1", albums: options.albums || [], album_rows: albumRows } };
      throw new Error("Unexpected request: " + url);
    },
  };
  const context = vm.createContext({
    window, document, localStorage: window.localStorage, console, URLSearchParams,
    setTimeout, clearTimeout, requestAnimationFrame() { return 1; }, cancelAnimationFrame() {},
  });
  window.testImport = async (url) => {
    imports.push(url);
    if (options.unmountDuringImport && url.startsWith("./appearance.js")) window.App.beforeUnmount.call(app);
    if (url.startsWith("./operation-center.js")) {
      if (options.failOperationCenter) {
        delete window.NimdaOperationCenter;
        throw new Error("处理中心模块不可用");
      }
      return;
    }
    if (options.failFeatureImport && url.startsWith("/features/catalog-library/index.js")) throw new Error("作品库模块不可用");
    const withoutVersion = url.split("?")[0];
    let actual;
    if (withoutVersion.startsWith("/features/")) {
      const [feature, ...asset] = withoutVersion.slice("/features/".length).split("/");
      actual = path.join(ROOT, "features", feature, "frontend", ...asset);
    } else {
      actual = path.join(ROOT, "framework/frontend/src", withoutVersion);
    }
    const moduleSource = fs.readFileSync(actual, "utf8");
    if (withoutVersion === "/features/site-collection/view.js") {
      const covers = fs.readFileSync(path.join(path.dirname(actual), "pool-covers.js"), "utf8");
      const entry = moduleSource.replace(/^import .* from "\.\/pool-covers\.js\?v=\d+";/m, () => covers.replace(/^export /gm, ""));
      vm.runInContext("(() => {" + entry.replace("export default {", "window.SiteCollectionView = {") + "})();", context, { filename: actual });
      return { default: window.SiteCollectionView };
    }
    if (withoutVersion === "/features/image-manager/view.js") {
      vm.runInContext("(() => {" + moduleSource.replace("export default {", "window.ImageManagerView = {") + "})();", context, { filename: actual });
      return { default: window.ImageManagerView };
    }
    if (withoutVersion === "/features/collection-detail/view.js") {
      vm.runInContext(moduleSource.replaceAll("export ", "").replace("default {", "window.ImportedCollectionDetailView = {"), context, { filename: actual });
      return { default: window.ImportedCollectionDetailView };
    }
    if (/\/(library-session|library-settings)\.js$/.test(withoutVersion)) {
      const names = Array.from(moduleSource.matchAll(/export function (\w+)/g), m => m[1]);
      return vm.runInContext("(() => {" + moduleSource.replaceAll("export ", "") + "; return {" + names.join(",") + "}; })()", context);
    }
    vm.runInContext(moduleSource, context, { filename: actual });
  };
  const filename = path.join(ROOT, "framework/frontend/src/App.js");
  const originalApp = fs.readFileSync(filename, "utf8");
  const viewImport = originalApp.match(/^import CollectionDetailView from "([^"]+)";/m);
  assert.ok(viewImport, "the real App must statically import its feature view");
  const importedView = await window.testImport(viewImport[1]);
  assert.equal(importedView.default, window.ImportedCollectionDetailView);
  const imageImport = originalApp.match(/^import ImageManagerView from "([^"]+)";/m);
  const { default: images } = await window.testImport(imageImport[1]);
  const siteImport = originalApp.match(/^import SiteCollectionView from "([^"]+)";/m);
  const { default: sites } = await window.testImport(siteImport[1]);
  const source = originalApp
    .replace(siteImport[0], "const SiteCollectionView = window.SiteCollectionView;")
    .replace(viewImport[0], "const CollectionDetailView = window.ImportedCollectionDetailView;")
    .replace(imageImport[0], "const ImageManagerView = window.ImageManagerView;")
    .replace("export default {", "window.App = {")
    .replace(/await import\(([^)]+)\)/g, "await window.testImport($1)");
  vm.runInContext(source, context, { filename });
  const templates = [window.App.template, ...Object.values(window.App.components || {}).map((component) => component.template)];
  for (const template of templates) {
    for (const match of template.matchAll(/\bid="([^"]+)"/g)) {
      if (!elements.has(match[1])) elements.set(match[1], new Element(match[1]));
    }
  }
  for (const match of window.App.template.matchAll(/\bid="(tab-[^"]+)"/g)) nav.appendChild(elements.get(match[1]));
  const imageManager = { ...images.data(), ...images.methods, $nextTick: tick, $refs: {} };
  for (const [name, get] of Object.entries(images.computed)) Object.defineProperty(imageManager, name, { get });
  const libraryContent = new Element();
  elements.get("catalog-library-view").appendChild(libraryContent);
  const siteCollection = { ...sites.data(), ...sites.methods, $nextTick: tick, $refs: {} };
  for (const [name, get] of Object.entries(sites.computed)) Object.defineProperty(siteCollection, name, { get });
  elements.get("enum-editor-panel").hidden = true;
  const librarySettings = { $el: elements.get("collection-detail-view") };
  const app = { ...window.App.data(), $refs: { imageManager, libraryContent, siteCollection, librarySettings } };
  if (options.otherSite) {
    app.siteTabs = [...app.siteTabs, { key: "fixture", label: "Fixture", ref: "other" }];
    app.$refs.other = [{ feature: () => options.otherSite }];
  }
  await window.App.methods.mountFeatureRuntime.call(app);
  await tick();
  return { app, window, document, elements, nav, imports, requests, notices };
}

test("bootstrap opens the library once and offers site collection even with old settings", async () => {
  const fixture = await setup();
  assert.equal(fixture.app.featureError, "");
  assert.ok(fixture.app._nimdaRuntime.library);
  assert.doesNotMatch(fixture.imports.join("\n"), /table-controller\.js|work-detail-dialog\.js/);
  const assets = fixture.imports.map(url => url.split("?")[0]);
  assert.ok(fixture.imports.every(url => /\?v=\d+$/.test(url)), "frontend entry points use versioned assets");
  assert.ok(assets.includes("./appearance.js"));
  assert.ok(assets.includes("./feature-host.js"));
  const commonIndex = fixture.imports.findIndex((url) => url.includes("common/runtime.js"));
  const featureIndex = assets.indexOf("/features/collection-detail/index.js");
  assert.ok(commonIndex >= 0 && commonIndex < featureIndex);
  assert.ok(fixture.imports.some((url) => url.includes("common/operation-result.js")));
  assert.doesNotMatch(fixture.imports.join("\n"), /collection-info|directory-organizer/);
  assert.doesNotMatch(fs.readFileSync(path.join(ROOT, "framework/frontend/index.html"), "utf8"), /collection-info|directory-organizer/);
  const enumIndex = fixture.imports.findIndex((url) => url.includes("common/enum-fields.js"));
  const newWorkIndex = fixture.imports.findIndex((url) => url.startsWith("/features/collection-detail/new-work-dialog.js"));
  assert.ok(enumIndex >= 0 && enumIndex < newWorkIndex && newWorkIndex < featureIndex);
  const browserIndex = fixture.imports.findIndex((url) => url.includes("common/directory-browser.js"));
  const recordFormIndex = fixture.imports.findIndex((url) => url.includes("work-record-form.js"));
  assert.ok(browserIndex >= 0 && browserIndex < featureIndex && recordFormIndex >= 0 && recordFormIndex < featureIndex);
  assert.equal(typeof fixture.window.NimdaCommon.DirectoryBrowser.mount, "function");
  assert.equal(typeof fixture.window.NimdaWorkRecordForm.applyPatch, "function");
  assert.ok(fixture.imports.every((url) => !url.includes("legacy/shell")));
  assert.deepEqual(Array.from(fixture.window.JpTvBrowseFeatureRegistry.features, (item) => item.id), ["collection-detail", "catalog-library", "people-catalog"]);
  assert.deepEqual(fixture.nav.children.map((button) => button.textContent), ["作品库", "人物与组织", "站点收集", "库管理"]);
  assert.deepEqual(fixture.notices, []);
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse"]);
  assert.equal(fixture.app._nimdaRuntime.host.getActiveId(), "catalog-library");
  assert.equal(fixture.elements.get("collection-detail-view").hidden, true);
  assert.equal(fixture.document.getElementById("people-catalog-view").hidden, true);
  assert.equal(fixture.elements.get("catalog-library-view").hidden, false);
  assert.ok(fixture.imports.some((url) => url.startsWith("/features/catalog-library/index.js")));
  const chapterPlayerIndex = fixture.imports.findIndex((url) => url.startsWith("/features/catalog-library/chapter-player.js"));
  const libraryIndex = fixture.imports.findIndex((url) => url.startsWith("/features/catalog-library/index.js"));
  assert.ok(chapterPlayerIndex > commonIndex && chapterPlayerIndex < libraryIndex, "load the passive chapter player before the library feature");
  const numberFormatIndex = fixture.imports.findIndex((url) => url.startsWith("/features/catalog-library/chapter-number-format.js"));
  assert.ok(numberFormatIndex > commonIndex && numberFormatIndex < chapterPlayerIndex);
  assert.equal(typeof fixture.window.NimdaChapterNumbers.label, "function");
  assert.equal(typeof fixture.window.NimdaChapterPlayer.mount, "function");
  for (const asset of [
    "/features/catalog-library/chapter-number-format.js", "/features/catalog-library/chapter-title-format.js",
    "/features/catalog-library/chapter-batch-dialog.js", "/features/catalog-library/chapter-player.js",
    "/features/catalog-library/people-panel.js", "/features/catalog-library/display-settings.js",
    "/features/catalog-library/batch-resource-dialog.js", "/features/catalog-library/index.js",
    "/features/people-catalog/profile-images.js", "/features/people-catalog/profile-dialog.js",
    "/features/people-catalog/index.js", "/features/people-catalog/taxonomy.js",
    "/features/catalog-library/people-retry.js", "/features/catalog-library/people-selection.js",
    "./common/press-summary.js", "./common/operation-result.js", "./operation-center.js",
  ]) assert.ok(assets.includes(asset), asset);
  assert.ok(assets.indexOf("/features/people-catalog/profile-images.js") < assets.indexOf("/features/people-catalog/profile-dialog.js"));
  assert.equal(typeof fixture.window.NimdaPeopleImages.render, "function");
  assert.ok(fixture.imports.every((url) => !url.includes("browser-capture")), "removed source capture must not be loaded");
  assert.equal(fixture.window.NimdaBrowserCapture, undefined);
  assert.ok(assets.includes("/features/catalog-library/rating-browser.js"));
  assert.equal(typeof fixture.window.NimdaRatingBrowser.create, "function");
  assert.ok(assets.indexOf("/features/catalog-library/people-retry.js") < assets.indexOf("/features/catalog-library/people-selection.js"));
  for (const asset of ["card-layout.js", "card-popover.js"]) {
    const index = assets.indexOf("/features/catalog-library/" + asset);
    assert.ok(index > commonIndex && index < libraryIndex);
  }
  for (const helper of ["chapter-title-format.js", "chapter-batch-dialog.js"]) {
    const helperIndex = fixture.imports.findIndex((url) => url.includes("/catalog-library/" + helper));
    assert.ok(helperIndex > commonIndex && helperIndex < chapterPlayerIndex);
  }
  for (const dialog of ["display-settings.js", "batch-resource-dialog.js"]) {
    const dialogIndex = fixture.imports.findIndex((url) => url.includes("/catalog-library/" + dialog));
    assert.ok(dialogIndex > recordFormIndex && dialogIndex < libraryIndex);
  }
  assert.equal(typeof fixture.window.NimdaPeoplePanel.render, "function");
  fixture.window.App.beforeUnmount.call(fixture.app);
  assert.equal(fixture.app._nimdaRuntime, null);
  assert.equal(fixture.elements.get("btn-reload-cfg").listeners.get("click").size, 0);
});

function childMatching(node, predicate) {
  if (predicate(node)) return node;
  for (const child of node.children) {
    const result = childMatching(child, predicate);
    if (result) return result;
  }
}

test("albums live in the work domain row, including when an old top-level preference remains", async () => {
  const fixture = await setup({ features: [
    { id: "catalog-library", label: "作品库", order: 5 },
    { id: "people-catalog", label: "人物与组织", order: 6 },
    { id: "image-manager", label: "Image 管理器", order: 7 },
    { id: "collection-detail", label: "库管理", order: 10 },
  ] });
  assert.deepEqual(fixture.nav.children.map((button) => button.textContent), ["作品库", "人物与组织", "站点收集", "库管理"]);
  const { libraryContent, imageManager } = fixture.app.$refs;
  const tab = childMatching(libraryContent, n => n.textContent === "Albums");
  assert.equal(imageManager.active, false);
  tab.emit("click");
  tab.emit("click");
  await tick();
  assert.equal(imageManager.active, true);
  assert.equal(libraryContent.hidden, true);
  assert.equal(imageManager.revision, "v1");
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse", "/api/image-manager/list"]);
  fixture.app._nimdaRuntime.host.refresh();
  await tick();
  assert.equal(fixture.requests.at(-1), "/api/image-manager/list");
  fixture.elements.get("tab-collection-detail").emit("click");
  assert.equal(imageManager.active, false);
  fixture.elements.get("tab-catalog-library").emit("click");
  await tick();
  assert.equal(imageManager.active, true);
  imageManager.selectWorkDomain("");
  await tick();
  assert.equal(imageManager.active, false);
  assert.equal(libraryContent.hidden, false);
  assert.equal(fixture.requests.at(-1), "/api/catalog-library/browse");
  fixture.window.App.beforeUnmount.call(fixture.app);
  assert.equal(imageManager._context, null);
});

test("all works opens a typed album detail and returns to the same library without requesting a video", async () => {
  const fixture = await setup({ albums: [{ id: "a1", title: "Summer", sources: [], variants: [] }] });
  const { libraryContent, imageManager } = fixture.app.$refs;
  const open = childMatching(libraryContent, n => n.className?.includes("library-card-link"));
  assert.ok(open);
  open.click();
  await tick();
  assert.equal(imageManager.fromWorks, true);
  assert.equal(imageManager.selected, "a1");
  assert.equal(imageManager.workDomains.at(-1).label, "动画 0");
  await imageManager.back();
  await tick();
  assert.equal(imageManager.active, false);
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse", "/api/image-manager/list", "/api/catalog-library/browse"]);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("the library download action opens a fresh yande.re Pool draft without submitting it", async () => {
  const fixture = await setup();
  const { libraryContent, siteCollection } = fixture.app.$refs;
  const button = childMatching(libraryContent, node => node.textContent === "yande.re 下载");
  assert.ok(button);
  button.click();
  await tick();
  assert.equal(fixture.app._nimdaRuntime.host.getActiveId(), "site-collection");
  assert.equal(siteCollection.active, true);
  assert.deepEqual({ ...siteCollection.downloadRequest }, { kind: "pool", number: null });
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse", "/api/site-collection/inspect"]);
  fixture.elements.get("tab-catalog-library").click();
  await tick();
  fixture.elements.get("tab-site-collection").click();
  await tick();
  assert.equal(siteCollection.downloadRequest, null, "normal navigation must not replay a previous download request");
  assert.equal(fixture.requests.includes("/api/site-collection/download"), false);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("an album source preselects its exact Pool or Post and returning reloads that album", async () => {
  const sources = [
    { platform: "yande.re", kind: "pool", externalId: "42" },
    { platform: "yande.re", kind: "post", externalId: "1729" },
  ];
  const fixture = await setup({ albums: [{ id: "a1", title: "Summer", variants: [], sources }] });
  const { imageManager, libraryContent, siteCollection } = fixture.app.$refs;
  childMatching(libraryContent, n => n.className?.includes("library-card-link")).click();
  await tick();
  for (const { kind, externalId } of sources) {
    assert.equal(imageManager.selected, "a1");
    const record = imageManager.siteRecords.find(item => item.kind === kind);
    imageManager.openDownload(record);
    await tick();
    assert.equal(fixture.app._nimdaRuntime.host.getActiveId(), "site-collection");
    assert.deepEqual({ ...siteCollection.downloadRequest }, { kind, number: Number(externalId) });
    assert.equal(fixture.requests.at(-1), "/api/site-collection/inspect");
    fixture.elements.get("tab-catalog-library").click();
    await tick();
    assert.equal(fixture.requests.at(-1), "/api/image-manager/list");
    assert.equal(imageManager.detail.id, "a1");
  }
  assert.equal(fixture.requests.includes("/api/site-collection/download"), false);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("site tabs activate only their own page and library requests target yande.re after switching", async () => {
  const events = [];
  const fixture = await setup({ otherSite: {
    activate() { events.push("activate"); },
    deactivate() { events.push("deactivate"); },
    dispose() { events.push("dispose"); },
  } });
  const { siteCollection } = fixture.app.$refs;
  fixture.elements.get("tab-site-collection").click();
  await tick();
  const runtime = fixture.app._nimdaRuntime;
  assert.equal(siteCollection.active, true);
  assert.deepEqual(events, []);
  runtime.switchSite("fixture");
  runtime.switchSite("fixture");
  runtime.switchSite("absent");
  assert.equal(siteCollection.active, false);
  assert.deepEqual(events, ["activate"]);
  fixture.elements.get("tab-catalog-library").click();
  await tick();
  siteCollection._ctx.openSiteDownload("pool", 11);
  await tick();
  assert.equal(fixture.app.activeSite, "yande");
  assert.equal(siteCollection.active, true);
  assert.equal(siteCollection.downloadRequest.number, 11);
  assert.equal(fixture.requests.includes("/api/site-collection/download"), false);
  fixture.window.App.beforeUnmount.call(fixture.app);
  assert.deepEqual(events, ["activate", "deactivate", "dispose"]);
});

test("site collection loads on demand and opens an album through the library without losing site filters", async () => {
  const fixture = await setup({ albums: [{ id: "a1", title: "Summer", variants: [],
    sources: [{ platform: "yande.re", kind: "pool", externalId: "24" }] }] });
  const { siteCollection, imageManager } = fixture.app.$refs;
  assert.equal(siteCollection.active, false);
  fixture.elements.get("tab-site-collection").click();
  await tick();
  assert.equal(siteCollection.active, true);
  assert.equal(siteCollection.tab, "overview");
  assert.equal(fixture.requests.at(-1), "/api/site-collection/inspect");
  await siteCollection.go("pool", "pool", { query: "Summer" });
  await siteCollection.detail({ kind: "pool", number: 24 });
  siteCollection.showAlbum("a1");
  await tick();
  assert.equal(siteCollection.active, false);
  assert.equal(imageManager.active, true);
  assert.equal(imageManager.selected, "a1");
  imageManager.openSite(imageManager.siteRecords[0]);
  await tick();
  assert.equal(siteCollection.record.number, 24);
  assert.equal(imageManager.active, false);
  await siteCollection.back();
  assert.equal(siteCollection.current.query, "Summer");
  fixture.window.App.beforeUnmount.call(fixture.app);
  assert.equal(siteCollection._ctx, null);
});

test("the people tab opens once, can switch to work data and is removed on disposal", async () => {
  const fixture = await setup();
  assert.equal(fixture.app.featureError, "");
  const people = fixture.document.getElementById("tab-people-catalog");
  people.emit("click");
  people.emit("click");
  await tick();
  assert.equal(fixture.app._nimdaRuntime.host.getActiveId(), "people-catalog");
  assert.equal(fixture.elements.get("collection-detail-view").hidden, true);
  assert.equal(fixture.elements.get("catalog-library-view").hidden, true);
  assert.equal(fixture.document.getElementById("people-catalog-view").hidden, false);
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse", "/api/catalog-library/people-library/browse"]);
  assert.deepEqual(fixture.notices, []);
  fixture.elements.get("tab-collection-detail").emit("click");
  assert.equal(fixture.app._nimdaRuntime.host.getActiveId(), "collection-detail");
  assert.equal(fixture.elements.get("collection-detail-view").hidden, false);
  fixture.window.App.beforeUnmount.call(fixture.app);
  assert.equal(people.listeners.get("click").size, 0);
  assert.equal(fixture.document.getElementById("tab-people-catalog"), null);
  assert.equal(fixture.document.getElementById("people-catalog-view"), null);
  assert.equal(fixture.elements.get("tab-catalog-library").listeners.get("click").size, 0);
  assert.equal(fixture.elements.get("theme-select").listeners.get("change").size, 0);
  assert.equal(fixture.elements.get("font-select").listeners.get("change").size, 0);
});

test("feature context exposes the same canonical enum config used by work-data forms", async () => {
  const enumOptions = { country: [{ value: "japan" }, "korea"], press_format: ["BDRip"] };
  const enumLabels = { country: { japan: "日本", korea: "韩国" } };
  const fixture = await setup({ enumOptions, enumLabels });
  assert.equal(fixture.app.featureError, "");
  const context = fixture.app._nimdaRuntime.library.context;
  assert.equal(context.config.enum_options, context.browseEnumOptions());
  assert.deepEqual(context.config.enum_options, enumOptions);
  assert.deepEqual(context.config.enum_labels, enumLabels);
  assert.equal(context.browseEnumDisplay("country", "korea"), context.config.enum_labels.country.korea);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("unmounting during module imports never starts API work afterwards", async () => {
  const fixture = await setup({ unmountDuringImport: true });
  assert.equal(fixture.app.featureError, "");
  assert.equal(fixture.app._nimdaRuntime, undefined);
  assert.deepEqual(fixture.requests, []);
  assert.equal(fixture.elements.get("tab-catalog-library").listeners.size, 0);
  assert.equal(fixture.document.listeners.size, 0);
});

test("unmounting during config prevents activation and removes settings listeners", async () => {
  const fixture = await setup({ unmountDuringConfig: true, restoreDb: true });
  assert.equal(fixture.app._nimdaRuntime, null);
  assert.deepEqual(fixture.requests, ["/api/config"]);
  assert.equal(fixture.elements.get("tab-catalog-library").listeners.size, 0);
  assert.equal(fixture.elements.get("btn-reload-cfg").listeners.get("click").size, 0);
});

test("a config error stays visible and does not block opening the library", async () => {
  const fixture = await setup({ failConfig: true });
  assert.match(fixture.notices[0].message, /读取配置失败.*配置不可用/);
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse"]);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("App composes the feature view without owning its collection configuration template", async () => {
  const fixture = await setup();
  const component = fixture.window.App.components.CollectionDetailView;
  assert.equal(component, fixture.window.ImportedCollectionDetailView);
  assert.equal(component.name, "CollectionDetailView");
  assert.ok(fixture.imports.some(url => url.startsWith("/features/collection-detail/view.js?")));
  assert.doesNotMatch(fixture.window.App.template, /CollectionTableView|data-mode|albumData/);
  assert.match(fixture.window.App.template, /<ImageManagerView ref="imageManager"/);
  assert.match(fixture.window.App.template, /<CollectionDetailView ref="librarySettings" hidden \/>/);
  assert.doesNotMatch(fixture.window.App.template, /id="(?:config-panel|cfg-fs-root|viewport|collection-detail-view)"|collection-detail-subtabs/);
  assert.deepEqual(Array.from(fixture.window.App.template.matchAll(/\bdata-tab="([^"]+)"/g), (match) => match[1]),
    ["catalog-library", "site-collection", "collection-detail"]);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("library management loads only the resource cache, preserving a legacy DB preference", async () => {
  const fixture = await setup({ restoreDb: true });
  const management = fixture.elements.get("tab-collection-detail");
  const key = "nimda.collectionDetail.lastDbCatalogLoad.v2";
  const saved = fixture.window.localStorage.getItem(key);
  management.click();
  await tick();
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse", "/api/collection-detail/resource-libraries/cache"]);
  assert.equal(fixture.elements.get("btn-enum-editor").disabled, false);
  fixture.elements.get("btn-reload-cfg").click();
  await tick();
  fixture.elements.get("tab-catalog-library").click();
  await tick();
  assert.equal(fixture.requests.filter(url => url === "/api/config").length, 2);
  assert.equal(fixture.requests.includes("/api/browse/default"), false);
  assert.equal(fixture.requests.at(-1), "/api/catalog-library/browse");
  assert.equal(fixture.window.localStorage.getItem(key), saved);
  fixture.window.App.beforeUnmount.call(fixture.app);
  assert.equal(management.listeners.get("click").size, 0);
});

test("an album-only library still offers both display modes and the first video work action", async () => {
  const fixture = await setup({ albums: [{ id: "a1", title: "Summer", variants: [], sources: [] }] });
  const content = fixture.app.$refs.libraryContent;
  const find = label => childMatching(content, node => node.textContent === label);
  assert.ok(find("Summer"));
  assert.equal(find("＋ 新增作品").disabled, false);
  assert.equal(find("表格"), undefined);
  for (const label of ["列表", "卡片"]) {
    find(label).click();
    await tick();
    assert.equal(find(label).getAttribute("aria-pressed"), "true");
    assert.ok(find("Summer"));
  }
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse"]);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("failed album reads are reported as text alongside working video cards", async () => {
  const fixture = await setup({ albumError: "图集读取失败 <test>" });
  const content = fixture.app.$refs.libraryContent;
  const warning = childMatching(content, node => node.getAttribute("role") === "alert" && node.textContent.includes("图集读取失败"));
  assert.ok(warning);
  assert.equal(warning.hidden, false);
  assert.match(warning.textContent, /图集读取失败 <test>/);
  assert.equal(warning.innerHTML, "");
  assert.ok(childMatching(content, node => node.textContent === "Video"));
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("feature status messages are displayed only through the shared operation center", async () => {
  const fixture = await setup();
  const context = fixture.app._nimdaRuntime.library.context;
  context.setStatus("请选择需要处理的文件", true);
  assert.deepEqual(fixture.notices.at(-1), { message: "请选择需要处理的文件", isError: true });
  assert.equal(fixture.elements.has("status-line"), false);
  assert.doesNotMatch(fixture.window.App.template, /app-brand-caption|本地收藏/);
  assert.match(fixture.window.App.template, /class="app-brand-name">作品管理器</);
  context.setStatus("已完成", false);
  assert.deepEqual(fixture.notices.at(-1), { message: "已完成", isError: false });
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("bootstrap errors are centralized with an inline fallback only if the operation center cannot load", async () => {
  const featureFailure = await setup({ failFeatureImport: true });
  assert.equal(featureFailure.app.featureError, "");
  assert.deepEqual(featureFailure.notices.at(-1), { message: "功能加载失败：作品库模块不可用", isError: true });
  const centerFailure = await setup({ failOperationCenter: true });
  assert.equal(centerFailure.app.featureError, "处理中心模块不可用");
  assert.equal(centerFailure.notices.length, 0);
});

test("library management contains the settings, resource and index controls without sheet tools", async () => {
  const fixture = await setup();
  const template = fixture.window.App.components.CollectionDetailView.template;
  assert.doesNotMatch(template, /收集列表|id="viewport"|id="collection-detail-list-panel"/);
  const expected = `
    collection-detail-view collection-detail-config-slot config-panel
    cfg-used-path cfg-fs-root cfg-history-root cfg-link-shortcut-root cfg-link-layout cfg-link-name
    btn-reload-cfg btn-enum-editor enum-editor-panel enum-editor-body btn-enum-save btn-enum-close
    collection-detail-index-panel collection-detail-album-index-slot collection-detail-link-index-slot
    collection-detail-resource-panel collection-detail-resource-slot
  `.trim().split(/\s+/).sort();
  const actual = Array.from(template.matchAll(/\bid="([^"]+)"/g), (match) => match[1]).sort();
  assert.deepEqual(actual, expected);
  assert.equal(new Set(actual).size, actual.length);
  assert.deepEqual(Array.from(template.matchAll(/\bdata-collection-detail-subtab="([^"]+)"/g), (match) => match[1]),
    ["resource", "index"]);
  assert.doesNotMatch(template, /data-collection-kind|收集类型/);
  assert.match(template, /<main id="collection-detail-view" class="feature-view" aria-label="库管理">/);
  assert.equal(fixture.app.featureError, "");
  assert.equal(fixture.elements.get("btn-reload-cfg").listeners.get("click").size, 1);
  assert.equal(fixture.elements.get("btn-enum-editor").listeners.get("click").size, 1);
  fixture.window.App.beforeUnmount.call(fixture.app);
});
