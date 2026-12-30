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
      if (url === "/api/catalog-library/browse" && JSON.parse(init.body).table) {
        const table_rows = [...(options.groups || []).flatMap(group => group.rows.map(row => ({
          ref: { yaml_source_rel: row.yaml_source_rel, index_in_file: row.index_in_file }
        }))), ...albumRows.map(row => ({ album_id: row.album_id }))];
        return { res: { ok: true }, data: { ok: true, total: table_rows.length, items: [], table_rows } };
      }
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
      if (url === "/api/browse/default") return { res: { ok: true, status: 200 }, data: {
        ok: true, profile_groups: options.groups || [], album_rows: albumRows, album_error: options.albumError,
      } };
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
      vm.runInContext("(() => {" + moduleSource.replace("export default {", "window.SiteCollectionView = {") + "})();", context, { filename: actual });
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
  const viewImport = originalApp.match(/^import CollectionDetailView, \{ CollectionTableView, createTableDetail \} from "([^"]+)";/m);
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
  function imageView(dataMode) {
    const view = { ...images.data(), ...images.methods, $nextTick: tick, $refs: {}, dataMode };
    for (const [name, get] of Object.entries(images.computed)) Object.defineProperty(view, name, { get });
    return view;
  }
  const imageManager = imageView(false), albumData = imageView(true);
  const libraryContent = new Element();
  elements.get("catalog-library-view").appendChild(libraryContent);
  const siteCollection = { ...sites.data(), ...sites.methods, $nextTick: tick, $refs: {} };
  for (const [name, get] of Object.entries(sites.computed)) Object.defineProperty(siteCollection, name, { get });
  elements.get("enum-editor-panel").hidden = true;
  const libraryView = elements.get("catalog-library-view");
  const collectionTable = { $el: elements.get("collection-detail-list-panel") };
  collectionTable.$el.hidden = true;
  const librarySettings = { $el: elements.get("collection-detail-view") };
  const app = { ...window.App.data(), $refs: { imageManager, albumData, libraryContent, siteCollection,
    libraryView, librarySettings, collectionTable } };
  await window.App.methods.mountFeatureRuntime.call(app);
  await tick();
  return { app, window, document, elements, nav, imports, requests, notices };
}

test("bootstrap opens the library once and offers site collection even with old settings", async () => {
  const fixture = await setup();
  assert.equal(fixture.app.featureError, "");
  assert.ok(fixture.app._nimdaRuntime.table);
  assert.ok(fixture.imports.some((url) => url.includes("table-controller.js?v=214")));
  assert.ok(fixture.imports.some((url) => /appearance\.js\?v=\d+$/.test(url)));
  assert.ok(fixture.imports.some((url) => url.includes("feature-host.js?v=198")));
  const commonIndex = fixture.imports.findIndex((url) => url.includes("common/runtime.js"));
  const featureIndex = fixture.imports.indexOf("/features/collection-detail/index.js?v=214");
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
  for (const asset of ["/features/catalog-library/chapter-number-format.js?v=164", "/features/catalog-library/chapter-title-format.js?v=171", "/features/catalog-library/chapter-batch-dialog.js?v=168", "/features/catalog-library/chapter-player.js?v=168", "/features/catalog-library/people-panel.js?v=194", "/features/catalog-library/display-settings.js?v=213", "/features/catalog-library/batch-resource-dialog.js?v=168", "/features/catalog-library/index.js?v=214", "/features/people-catalog/profile-images.js?v=195", "/features/people-catalog/profile-dialog.js?v=204", "/features/people-catalog/index.js?v=204", "/features/people-catalog/taxonomy.js?v=180", "/features/catalog-library/people-retry.js?v=190", "/features/catalog-library/people-selection.js?v=199", "./common/press-summary.js?v=213", "./common/operation-result.js?v=188", "./operation-center.js?v=205"]) assert.ok(fixture.imports.includes(asset));
  assert.ok(fixture.imports.indexOf("/features/people-catalog/profile-images.js?v=195") < fixture.imports.indexOf("/features/people-catalog/profile-dialog.js?v=204"));
  assert.equal(typeof fixture.window.NimdaPeopleImages.render, "function");
  assert.ok(fixture.imports.every((url) => !url.includes("browser-capture")), "removed source capture must not be loaded");
  assert.equal(fixture.window.NimdaBrowserCapture, undefined);
  assert.ok(fixture.imports.includes("/features/catalog-library/rating-browser.js?v=188"));
  assert.equal(typeof fixture.window.NimdaRatingBrowser.create, "function");
  assert.ok(fixture.imports.indexOf("/features/catalog-library/people-retry.js?v=190") < fixture.imports.indexOf("/features/catalog-library/people-selection.js?v=199"));
  for (const asset of ["card-layout.js", "card-popover.js"]) {
    const index = fixture.imports.indexOf("/features/catalog-library/" + asset + "?v=183");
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

test("unmounting during module imports never starts the table or API work afterwards", async () => {
  const fixture = await setup({ unmountDuringImport: true });
  assert.equal(fixture.app.featureError, "");
  assert.equal(fixture.app._nimdaRuntime, undefined);
  assert.deepEqual(fixture.requests, []);
  assert.equal(fixture.elements.get("tab-catalog-library").listeners.size, 0);
  assert.equal(fixture.document.listeners.size, 0);
});

test("unmounting during config prevents activation and removes the table listeners", async () => {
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
  assert.ok(fixture.imports.includes("/features/collection-detail/view.js?v=214"));
  assert.match(fixture.window.App.template, /<CollectionTableView ref="collectionTable" hidden>\s*<ImageManagerView ref="albumData" data-mode/);
  assert.match(fixture.window.App.template, /<CollectionDetailView ref="librarySettings" hidden \/>/);
  assert.doesNotMatch(fixture.window.App.template, /id="(?:config-panel|cfg-fs-root|viewport|collection-detail-view)"|collection-detail-subtabs/);
  assert.deepEqual(Array.from(fixture.window.App.template.matchAll(/\bdata-tab="([^"]+)"/g), (match) => match[1]),
    ["catalog-library", "site-collection", "collection-detail"]);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

async function showTable(fixture) {
  const tab = childMatching(fixture.app.$refs.libraryContent, n => n.textContent === "表格");
  assert.ok(tab);
  tab.click();
  await tick();
}

test("only the table loads editable data, even with a previously saved DB preference", async () => {
  const fixture = await setup({ restoreDb: true });
  const management = fixture.elements.get("tab-collection-detail");
  management.click();
  await tick();
  assert.ok(fixture.requests.includes("/api/collection-detail/resource-libraries/cache"));
  assert.equal(fixture.requests.includes("/api/browse/default"), false);
  assert.equal(fixture.elements.get("btn-enum-editor").disabled, false);
  fixture.elements.get("btn-reload-cfg").click();
  await tick();
  fixture.elements.get("tab-catalog-library").click();
  await tick();
  await showTable(fixture);
  assert.equal(fixture.requests.at(-1), "/api/browse/default");
  management.click();
  fixture.elements.get("tab-catalog-library").click();
  await tick();
  assert.equal(fixture.requests.filter(url => url === "/api/browse/default").length, 1);
  fixture.window.App.beforeUnmount.call(fixture.app);
  assert.equal(management.listeners.get("click").size, 0);
});

test("the shared sheet returns to work drafts after an album-only projection without a second DB request", async () => {
  const fixture = await setup({ restoreDb: true, groups: [
    { rows: [{ name: "Video", domain: "animation", index_in_file: 0, date: {} }] },
  ] });
  const port = fixture.app._nimdaRuntime.collectionTable;
  const host = fixture.document.createElement("div");
  const other = fixture.document.createElement("div");
  const viewport = fixture.elements.get("viewport");
  const works = {kind: "works", items: [{ ref: { index_in_file: 0 } }]};
  port.show(host, works);
  await tick();
  assert.match(viewport.innerHTML, /Video/);
  port.hide(host);
  port.show(other, {kind: "albums", ids: ["b", "a"], rows: [
    { album_id: "a", name: "Alpha" }, { album_id: "b", name: "Beta" }, { album_id: "c", name: "Excluded" },
  ]});
  port.hide(host);
  assert.equal(fixture.app.$refs.collectionTable.$el.hidden, false);
  assert.match(viewport.innerHTML, /Beta[\s\S]+Alpha/);
  assert.doesNotMatch(viewport.innerHTML, /Video|Excluded|data-col-key="date_end"|data-col-key="country"/);
  port.hide(other);
  port.show(host, works);
  assert.match(viewport.innerHTML, /Video/);
  assert.equal(fixture.requests.filter(url => url === "/api/browse/default").length, 1);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("the DB sheet displays albums and opens a version in place without losing the other records", async () => {
  const fixture = await setup({ restoreDb: true, albums: [{ id: "a1", title: "Summer", variants: [], sources: [] }],
    groups: [{ rows: [{ name: "Video", domain: "animation", country: "japan", index_in_file: 0, date: {} }] }],
  });
  const { albumData, imageManager } = fixture.app.$refs;
  await showTable(fixture);
  assert.equal(albumData.active, false);
  const sheet = fixture.elements.get("viewport");
  assert.equal((sheet.innerHTML.match(/<table /g) || []).length, 1);
  assert.match(sheet.innerHTML, /data-filter-key="domain" value="image"[^>]*>[\s\S]*图片/);
  assert.match(sheet.innerHTML, /Video/);
  assert.match(sheet.innerHTML, /data-action="album-versions"/);
  assert.match(sheet.innerHTML, /Summer/);
  const btn = fixture.document.createElement("button");
  btn.setAttribute("data-action", "album-versions");
  btn.setAttribute("data-album-id", "a1");
  btn.closest = selector => selector.includes('data-action="album-versions"') ? btn : null;
  sheet.appendChild(btn);
  fixture.app.$refs.collectionTable.$el.emit("click", { target: btn });
  await tick();
  assert.equal(imageManager.active, false);
  assert.equal(albumData.active, true);
  assert.equal(albumData.prefix, "im-data-");
  assert.equal(albumData.detail.title, "Summer");
  assert.equal(albumData.panel, "resources");
  assert.equal(fixture.elements.get("collection-detail-table-tools").hidden, true);
  assert.equal(sheet.hidden, true);
  assert.deepEqual(fixture.requests, ["/api/config", "/api/catalog-library/browse", "/api/catalog-library/browse", "/api/browse/default", "/api/image-manager/list"]);
  fixture.elements.get("tab-collection-detail").click();
  assert.equal(albumData.active, false);
  fixture.elements.get("tab-catalog-library").click();
  await tick();
  assert.equal(albumData.active, true);
  albumData._context.onAlbumsChanged([{ album_id: "a1", name: "New title", variant_count: 1, source_count: 2 }]);
  await albumData.back();
  assert.equal(albumData.active, false);
  assert.equal(sheet.hidden, false);
  assert.match(sheet.innerHTML, /New title/);
  assert.match(sheet.innerHTML, /Video/);
  assert.equal(fixture.requests.filter(url => url === "/api/browse/default").length, 1);
  assert.equal(fixture.elements.get("collection-detail-table-tools").hidden, false);
  assert.equal(fixture.elements.get("collection-detail-list-panel").hidden, false);
  assert.equal(fixture.elements.get("collection-detail-album-detail").hidden, true);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("no prior video selection is required to see images and add a first video work", async () => {
  const fixture = await setup({ albums: [{ id: "a1", title: "Summer", variants: [], sources: [] }] });
  await showTable(fixture);
  assert.match(fixture.elements.get("viewport").innerHTML, /Summer/);
  assert.equal(fixture.elements.get("btn-sheet-add-row").disabled, false);
  assert.equal(fixture.elements.get("btn-sheet-save").disabled, true);
  assert.equal(fixture.app.$refs.albumData.active, false);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("failed album reads are visible alongside working video rows", async () => {
  const fixture = await setup({ restoreDb: true, albumError: "图集读取失败 <test>", groups: [
    { rows: [{ name: "Video", domain: "animation", index_in_file: 0 }] },
  ] });
  await showTable(fixture);
  const html = fixture.elements.get("viewport").innerHTML;
  assert.match(html, /图集读取失败 &lt;test&gt;/);
  assert.match(html, /Video/);
  fixture.window.App.beforeUnmount.call(fixture.app);
});

test("closing the plugin before a DB restore finishes does not update saved preferences", async () => {
  const fixture = await setup({ restoreDb: true });
  const key = "nimda.collectionDetail.lastDbCatalogLoad.v2";
  const saved = fixture.window.localStorage.getItem(key);
  fixture.app._nimdaRuntime.collectionTable.show(fixture.document.createElement("div"), {kind:"works", items:[]});
  assert.equal(fixture.requests.at(-1), "/api/browse/default");
  fixture.window.App.beforeUnmount.call(fixture.app);
  await tick();
  assert.equal(fixture.window.localStorage.getItem(key), saved);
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

test("the collection view preserves every toolbar, popup and subpanel node required by the real controller", async () => {
  const fixture = await setup();
  const management = fixture.window.App.components.CollectionDetailView.template;
  const collectionList = fixture.window.App.components.CollectionTableView.template;
  const template = management + collectionList;
  assert.doesNotMatch(management, /收集列表|id="viewport"|id="collection-detail-list-panel"/);
  assert.doesNotMatch(collectionList, /id="config-panel"|id="btn-enum-editor"/);
  const expected = `
    collection-detail-view collection-detail-config-slot config-panel
    cfg-used-path cfg-fs-root cfg-history-root cfg-link-shortcut-root cfg-link-layout cfg-link-name
    btn-reload-cfg yaml-file file-meta btn-load-default db-catalog-popover db-catalog-total
    btn-db-catalog-all btn-db-catalog-none db-catalog-load-mode btn-db-catalog-run db-catalog-list
    btn-sheet-save btn-sheet-add-row btn-enum-editor yaml-pick-panel yaml-pick-count
    btn-yaml-pick-all btn-yaml-pick-none btn-yaml-pick-load yaml-pick-list
    enum-editor-panel enum-editor-body btn-enum-save btn-enum-close chk-sheet-edit
    collection-detail-list-panel collection-detail-table-tools viewport collection-detail-index-panel collection-detail-album-index-slot collection-detail-link-index-slot
    collection-detail-resource-panel collection-detail-resource-slot collection-detail-album-detail
  `.trim().split(/\s+/).sort();
  const actual = Array.from(template.matchAll(/\bid="([^"]+)"/g), (match) => match[1]).sort();
  assert.deepEqual(actual, expected);
  assert.equal(new Set(actual).size, actual.length);
  assert.deepEqual(Array.from(template.matchAll(/\bdata-collection-detail-subtab="([^"]+)"/g), (match) => match[1]),
    ["resource", "index"]);
  assert.doesNotMatch(template, /data-collection-kind|收集类型/);
  assert.match(collectionList, /id="viewport"[\s\S]*id="collection-detail-album-detail"[\s\S]*<slot \/>/);
  assert.match(template, /<main id="collection-detail-view" class="feature-view" aria-label="库管理">/);
  assert.equal(fixture.app.featureError, "");
  assert.equal(fixture.elements.get("btn-reload-cfg").listeners.get("click").size, 1);
  assert.equal(fixture.elements.get("yaml-file").listeners.get("change").size, 1);
  fixture.window.App.beforeUnmount.call(fixture.app);
});
