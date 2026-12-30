"use strict";

const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");

const source = fs.readFileSync(path.resolve(__dirname, "../frontend/view.js"));
const viewModule = import("data:text/javascript;base64," + source.toString("base64"));
const tick = () => new Promise(resolve => setImmediate(resolve));
const pool = { platform: "yande.re", kind: "pool", externalId: "42", url: "https://yande.re/pool/show/42" };
const item = { id: "original", title: "原图集", code: "00042", artist: "Studio", sources: [pool],
  variants: [{ path: "D:\\Art\\Sky", format: "JPEG + PNG", imageCount: 12, yandePostIds: ["345", "346"] }] };
const good = (albums, revision = "rev1") => ({ res: { ok: true }, data: { ok: true, revision, albums } });
const documentOf = candidates => ({ kind: "image-inventory", schemaVersion: 1, root: "D:/Art", candidates });
const candidate = (album, match = "id") => ({ match, album, warnings: ["请核对"], origin: match === "ledger" ? "ledger" : "folder" });

async function createView(dataMode = false) {
  const { default: view } = await viewModule;
  const editor = { showModal() { this.open = true; }, close() { this.open = false; } };
  const emitted = [];
  const vm = { ...view.data(), ...view.methods, dataMode, $refs: { editor }, $nextTick: tick,
    $emit(name, result) { emitted.push([name, result]); }, emitted };
  for (const [name, get] of Object.entries(view.computed)) Object.defineProperty(vm, name, { get });
  return { vm, editor };
}

async function setup(albums = [item], save, context = {}, dataMode = false) {
  const { vm, editor } = await createView(dataMode);
  const calls = [];
  await vm.feature().activate({ ...context, async fetchJson(url, options) {
    assert.equal(options.method, "POST");
    const payload = JSON.parse(options.body);
    calls.push({ url, payload });
    if (url === "/api/image-manager/list") {
      assert.deepEqual(payload, {});
      return good(albums);
    }
    assert.equal(url, "/api/image-manager/save");
    return save(payload);
  } });
  await tick();
  assert.equal(vm.error, "");
  return { vm, editor, calls, load(data) {
    return vm.loadFile({ files: [{ size: 1, async text() { return "\uFEFF" + JSON.stringify(data); } }] });
  } };
}

test("albums share the library domain navigation and can return to work results from a deep link", async () => {
  const workDomains = [{ value: "", label: "全部" }, { value: "movie", label: "电影 3" }];
  const domains = [];
  let backs = 0;
  const albums = Array.from({ length: 30 }, (_, i) => ({ ...item, id: String(i), title: "画集 " + i }));
  const { vm } = await setup(albums, null, {
    workDomains, selectWorkDomain(domain) { domains.push(domain); }, openAlbumId: "28", backToWorks() { backs++; },
  });
  assert.deepEqual(vm.workDomains, workDomains);
  assert.equal(vm.feature().tabId, undefined);
  assert.equal(vm.page, 2);
  assert.equal(vm.inDetail, true);
  assert.equal(vm.detail.id, "28");
  await vm.back();
  assert.equal(backs, 1);
  vm.selectWorkDomain("movie");
  assert.deepEqual(domains, ["movie"]);
  vm.feature().deactivate();
  await vm.feature().activate({ ...vm._context, openAlbumId: "gone" });
  assert.match(vm.error, /未找到/);
  assert.equal(vm.inDetail, false);
  await vm.back();
  assert.equal(backs, 2);
});

test("the album table reuses the current sort and filters across all pages and releases its host before leaving", async t => {
  const { default: view } = await viewModule;
  const calls = [], preferences = new Map([["nimda.catalog-library.view", "table"]]);
  const original = globalThis.NimdaCommon;
  globalThis.NimdaCommon = { readPreference: key => preferences.get(key), writePreference: (key, value) => preferences.set(key, value) };
  t.after(() => { if (original) globalThis.NimdaCommon = original; else delete globalThis.NimdaCommon; });
  const albums = Array.from({ length: 32 }, (_, i) => ({ ...item, id: String(i), title: "测试图册 " + i, code: String(32 - i) }));
  albums.push({ ...item, id: "hidden", title: "B" });
  const rows = albums.map(row => ({ name: row.title, album_id: row.id }));
  const { vm } = await createView();
  vm.$refs.sheet = {};
  const watch = () => view.watch.tableScope.handler.call(vm, vm.tableScope);
  const feature = vm.feature();
  await feature.activate({
    collectionTable: {
      show(container, scope) { assert.equal(container, vm.$refs.sheet); calls.push(scope); },
      hide(container) { assert.equal(container, vm.$refs.sheet); calls.push("hidden"); },
    },
    async fetchJson() {
      const result = good(albums);
      result.data.album_rows = rows;
      return result;
    },
  });
  assert.equal(vm.mode, "table");
  vm.searchDraft = "测试图册 ";
  vm.search();
  vm.sort = "code";
  vm.turnPage(2);
  watch();
  assert.equal(calls[0].kind, "albums");
  assert.equal(calls[0].sort, "code");
  assert.equal(calls[0].rows, rows);
  assert.deepEqual(calls[0].ids, Array.from({ length: 32 }, (_, i) => String(31 - i)));
  vm.display("mode", "list");
  watch();
  assert.equal(calls[1], "hidden");
  assert.equal(vm.page, 2);
  assert.equal(preferences.get("nimda.catalog-library.view"), "list");
  vm.display("mode", "table");
  vm.query = "no matches";
  watch();
  assert.deepEqual(calls[2].ids, []);
  vm.showPreview(true);
  watch();
  assert.equal(vm.tableScope, null);
  assert.equal(vm.displayMode, "cards");
  assert.equal(preferences.get("nimda.catalog-library.view"), "table");
  assert.equal(calls[3], "hidden");
  vm.showPreview(false);
  watch();
  await vm.openDetail(vm.visible[0].key);
  watch();
  assert.equal(calls[5], "hidden");
  await vm.back();
  watch();
  feature.deactivate();
  watch();
  assert.equal(calls[7], "hidden");
  assert.equal(calls.length, 8);
});

test("collection rows open only the requested album or its versions and keep edits across tab changes", async () => {
  const { default: view } = await viewModule;
  assert.doesNotMatch(view.template, /im-table|图集收集列表/);
  assert.match(view.template, /v-if="!dataMode"[^>]+class="library-browse"/);
  const albums = Array.from({ length: 30 }, (_, i) => ({ ...item, id: String(i), title: "画集 " + i }));
  let backs = 0;
  const { vm, editor, calls } = await setup(albums, null, {
    openAlbumId: "29", openAlbumVersions: true, backToWorks() { backs++; },
  }, true);
  assert.equal(vm.panel, "resources");
  assert.equal(vm.inDetail, true);
  assert.equal(vm.detail.id, "29");
  assert.equal(vm.tableScope, null);
  assert.equal(vm.page, 1);
  vm.read(0);
  assert.equal(vm.reader.record.id, "29");
  vm.closeReading();
  await vm.edit(vm.detail);
  vm.draft.title = "未保存的草稿";
  const feature = vm.feature();
  feature.deactivate();
  assert.equal(editor.open, false);
  await feature.activate(vm._context);
  assert.equal(calls.length, 1);
  assert.equal(editor.open, true);
  assert.equal(vm.draft.title, "未保存的草稿");
  vm.closeEditor();
  await vm.back();
  assert.equal(backs, 1);
  assert.equal(vm.current, undefined);
  await feature.activate({ ...vm._context, openAlbumId: "1", openAlbumVersions: false });
  assert.equal(vm.panel, "overview");
  assert.equal(vm.detail.id, "1");
});

test("missing or unreadable albums do not expose other works and can return to the collection sheet", async () => {
  const { vm } = await createView(true);
  const feature = vm.feature();
  let backs = 0;
  const ctx = { openAlbumId: "gone", backToWorks() { backs++; }, fetchJson: async () => good([item]) };
  await feature.activate(ctx);
  assert.match(vm.error, /未找到.*返回表格/);
  assert.equal(vm.current, undefined);
  await vm.back();
  assert.equal(backs, 1);
  let failed = true;
  await feature.activate({ ...ctx, openAlbumId: item.id, fetchJson: async () => {
    if (failed) throw new Error("无法读取图集");
    return good([item]);
  } });
  assert.equal(vm.error, "无法读取图集");
  assert.equal(vm.current, undefined);
  failed = false;
  await vm.reload();
  assert.equal(vm.detail.id, item.id);
  await vm.back();
  assert.equal(backs, 2);
  await feature.activate({ ...ctx, openAlbumId: "" });
  assert.match(vm.error, /缺少图集编号/);
  await vm.back();
  assert.equal(backs, 3);
});

test("both album entry points forward verified save summaries and leave failed writes out of the sheet", async () => {
  for (const dataMode of [true, false]) {
    const updates = [];
    const rows = [{ album_id: item.id, domain: "image", name: "已修改" }];
    const { vm } = await setup([item], ({ album }) => {
      const reply = good(album.title === "已修改" ? [album] : [], "rev2");
      reply.data.album_rows = rows;
      return reply;
    }, { openAlbumId: item.id, onAlbumsChanged: summary => updates.push(summary) }, dataMode);
    await vm.edit(vm.detail);
    await vm.save();
    assert.match(vm.editError, /缺少该图集/);
    assert.deepEqual(updates, []);
    assert.deepEqual(vm.emitted, []);
    vm.draft.title = "已修改";
    await vm.save();
    assert.equal(vm.detail.title, "已修改");
    assert.deepEqual(updates, [rows]);
    assert.equal(vm.draft, null);
    if (dataMode) {
      const { vm: library } = await setup();
      const [event, change] = vm.emitted[0];
      assert.equal(event, "album-library-change");
      library.query = "原图集";
      library.mode = "table";
      library.applyLibraryChange(change);
      assert.equal(library.revision, "rev2");
      assert.deepEqual(library.tableScope.ids, []);
      assert.deepEqual(library.tableScope.rows, rows);
      library.reset();
      assert.equal(library.visible[0].album.title, "已修改");
    } else assert.deepEqual(vm.emitted, []);
  }
});

test("search drafts, combined chips, sorting and paging stay in place on normal detail return", async () => {
  const albums = Array.from({ length: 215 }, (_, i) =>
    ({ ...item, id: "a" + i, title: "画集 " + i, code: String(214 - i), tags: ["插画"], releaseDate: i ? "2023" : "" }));
  const { vm } = await setup(albums);
  vm.turnPage(5);
  assert.deepEqual(vm.pageNumbers, [1, 3, 4, 5, 6, 7, 9]);
  assert.equal(vm.visible.length, 24);
  vm.searchDraft = "画集 2";
  assert.equal(vm.filtered.length, albums.length);
  vm.search();
  vm.status = "collected"; vm.tag = "插画"; vm.format = "PNG"; vm.platform = "yande.re";
  assert.equal(vm.filters.length, 5);
  assert.equal(vm.page, 1);
  assert.equal(vm.filtered.length, 26);
  vm.removeFilter("query");
  assert.equal(vm.searchDraft, "");
  vm.sort = "code";
  assert.equal(vm.visible[0].album.code, "0");
  vm.turnPage(5);
  let focused = false;
  await vm.openDetail(vm.visible[6].key, { isConnected: true, focus() { focused = true; } });
  assert.equal(vm.inDetail, true);
  await vm.back();
  assert.equal(focused, true);
  assert.equal(vm.inDetail, false);
  assert.equal(vm.page, 5);
  assert.equal(vm.filters.length, 4);
  vm.reset();
  vm.sort = "date_asc";
  assert.equal(vm.filtered.at(-1).album.releaseDate, "");
});

test("detail tabs support wrapping arrows and Home / End with roving keyboard focus", async () => {
  const { vm } = await setup();
  let focused = 0, prevented = 0;
  vm.$refs.tablist = { querySelector(selector) {
    assert.equal(selector, '[aria-selected="true"]');
    return { focus() { focused++; } };
  } };
  for (const [key, expected] of [["ArrowLeft", "sources"], ["ArrowRight", "overview"], ["ArrowRight", "resources"],
    ["End", "sources"], ["Home", "overview"], ["Tab", "overview"]]) {
    await vm.changePanel({ key, preventDefault() { prevented++; } });
    assert.equal(vm.panel, expected);
  }
  assert.equal(focused, 5);
  assert.equal(prevented, 5);
});

test("the shared cover component uses only approved local thumbnails and falls back on load failure", async () => {
  const coverUrl = "/api/catalog-library/assets/" + "b".repeat(64) + ".jpg";
  const { vm, load } = await setup([{ ...item, coverUrl }]);
  const { default: view } = await viewModule;
  const Cover = view.components.AlbumCover;
  const ctx = { record: vm.detail, failed: "" };
  assert.equal(Cover.computed.cover.call(ctx), coverUrl);
  ctx.failed = coverUrl;
  assert.equal(Cover.computed.cover.call(ctx), "");
  await load(documentOf([candidate({ ...item, coverUrl })]));
  assert.equal(vm.detail.coverUrl, "");
  assert.match(view.template, /library-card-cover-link/);
  assert.match(view.template, /library-detail-sidebar/);
  assert.match(view.template, /library-domain-nav/);
  assert.doesNotMatch(view.template, /tab-image-manager|v-html/);
});

test("new manual albums open the correct sorted page and cover updates are explicit", async () => {
  const albums = Array.from({ length: 25 }, (_, i) => ({ ...item, id: "id" + i, title: "Album " + i }));
  const { vm, calls } = await setup(albums, ({ album }) => good([...albums, { ...album, id: "new" }], "rev2"));
  await vm.edit();
  vm.draft.title = "Album 101";
  vm.coverChange = "data:image/jpeg;base64,ZmFrZQ==";
  await vm.save();
  await tick();
  assert.equal(vm.editError, "");
  assert.equal(vm.page, 2);
  assert.equal(vm.inDetail, true);
  assert.equal(vm.detail.id, "new");
  assert.equal(calls[1].payload.coverDataUrl, "data:image/jpeg;base64,ZmFrZQ==");
  assert.equal(vm.coverChange, null);
});

test("inventory previews locally, filters mixed formats, distinguishes the four matching modes and strips foreign IDs", async () => {
  const { vm, calls, load } = await setup();
  await load(documentOf(["id", "title", "unmatched", "ledger"].map(match => candidate(item, match))));
  assert.equal(vm.detail.id, "");
  assert.equal(vm.detail.code, "00042");
  assert.deepEqual(vm.formats, ["JPEG", "PNG"]);
  vm.platform = "yande.re";
  vm.format = "PNG";
  vm.query = "346";
  for (const status of ["id", "title", "unmatched", "ledger"]) {
    vm.status = status;
    assert.equal(vm.filtered.length, 1);
    assert.equal(vm.current.match, status);
  }
  vm.query = "Unknown";
  assert.equal(vm.filtered.length, 0);
  assert.equal(calls.length, 1);
});

test("matching Pool and path fill only missing data and preserve all per-image IDs with one explicit save", async () => {
  const { vm, editor, calls, load } = await setup([item], ({ album }) => good([album], "rev2"));
  await load(documentOf([candidate({ title: "草稿", artist: "另一个作者", tags: ["新标签"],
    sources: [{ url: "https://yande.re/pool/show/00042" }],
    variants: [{ path: "d:/art/SKY/", imageCount: 19, resolution: "4K", yandePostIds: ["346", "347"] },
      { path: "E:/Archive", format: "WEBP" }] })]));
  assert.equal(vm.matches.length, 1);
  await vm.edit(vm.matches[0], vm.current);
  assert.equal(editor.open, true);
  assert.equal(calls.length, 1);
  assert.equal(vm.draft.artist, "Studio");
  assert.equal(vm.draft.title, "原图集");
  assert.equal(vm.draft.sources.length, 1);
  assert.equal(vm.draft.variants.length, 2);
  assert.equal(vm.draft.variants[0].resolution, "4K");
  assert.equal(vm.draft.variants[0].imageCount, 12);
  assert.deepEqual(vm.draft.variants[0].yandePostIds, ["345", "346", "347"]);
  assert.equal(vm.albums[0].variants.length, 1);
  await Promise.all([vm.save(), vm.save()]);
  assert.equal(calls.length, 2);
  assert.equal(calls[1].payload.album.id, item.id);
  assert.equal(calls[1].payload.revision, "rev1");
  assert.equal(vm.current.savedId, item.id);
  assert.equal(vm.revision, "rev2");
  assert.equal(editor.open, false);
});

test("disjoint source and path matches are distinguishable and Post 42 is independent of Pool 42", async () => {
  const second = { ...item, id: "second", title: "第二部", variants: [], sources: [{ ...pool, kind: "post", url: "https://yande.re/post/show/42" }] };
  const { vm, load } = await setup([item, second]);
  await load(documentOf([candidate({ ...second, variants: item.variants }), candidate(second)]));
  assert.equal(vm.matches.length, 2);
  vm.selected = "1";
  assert.deepEqual(vm.matches.map(item => item.id), ["second"]);
});

function singles(id) {
  const directory = "D:/Image/Singles/Yande";
  const post = { platform: "yande.re", kind: "post", externalId: id, url: "https://yande.re/post/show/" + id };
  return { id, title: "散图 " + id, directory, archiveState: "Loose", sources: [post],
    variants: [{ variantId: id.padStart(32, "d"), path: directory, imageCount: 1, sizeBytes: 1234,
      yandePostIds: [id], fileNames: ["yande.re " + id + ".jpg"], sources: [post] }] };
}

test("folder display names preserve stored titles and show a distinct range in either language", async () => {
  const { vm } = await createView();
  const record = { ...singles("281830"), title: "散图 0281000–0281999", tags: ["散图"] };
  const projection = { album_id: record.id, name: "0280000-0289999", album_source_label: "yande.re",
    album_post_range: "0281000-0281999" };
  let saved;
  await vm.feature().activate({ async fetchJson(url, options) {
    if (url.endsWith("/save")) saved = JSON.parse(options.body).album;
    const result = good([record]);
    result.data.album_rows = [projection];
    return result;
  } });
  const row = vm.albums[0];
  assert.equal(vm.displayTitle(row), projection.name);
  assert.deepEqual(vm.cardInfo(row), ["Singles", "yande.re", "0281xxx"]);
  assert.equal(vm.describe("社团 · Example"), "Circle · Example");
  assert.equal(vm.describe("yande.re 原图"), "yande.re original");
  assert.equal(vm.describe("本版本含 3 种尺寸。"), "3 image sizes");
  assert.equal(vm.describe("手工备注"), "手工备注");
  for (const query of [record.title, projection.name, "Singles", projection.album_post_range]) {
    vm.query = query;
    assert.equal(vm.filtered.length, 1);
  }
  vm.language = "zh";
  assert.deepEqual(vm.cardInfo(row), ["散图", "yande.re", "0281xxx"]);
  await vm.edit(row);
  assert.equal(vm.draft.title, projection.name);
  await vm.save();
  assert.equal(saved.title, record.title);
  assert.deepEqual(saved.tags, record.tags);
  assert.equal(saved.displayTitle, undefined);
  assert.equal(saved.postRange, undefined);
});

test("shared loose folders keep only their own member files across metadata edits", async () => {
  const left = singles("101"), right = singles("2001");
  const { vm, calls } = await setup([left, right], ({ album }) => good([album, right], "rev2"));
  await vm.edit(vm.albums[0]);
  assert.equal(vm.sharedDraft, true);
  assert.notEqual(vm.draft.variants[0].fileNames, vm.albums[0].variants[0].fileNames);
  vm.draft.title = "散图 A";
  await vm.save();
  const saved = calls[1].payload.album;
  assert.equal(saved.title, "散图 A");
  assert.equal(saved.archiveState, "Loose");
  assert.equal(saved.directory, left.directory);
  assert.equal(saved.variants[0].variantId, left.variants[0].variantId);
  assert.deepEqual(saved.variants[0].fileNames, left.variants[0].fileNames);
  assert.deepEqual(vm.albums[1].variants[0].fileNames, right.variants[0].fileNames);
});

test("inventory cannot infer ownership of a shared folder, merge by source or inject members", async () => {
  const left = singles("101"), right = singles("2001");
  const { vm, load, editor, calls } = await setup([left, right]);
  await load(documentOf([
    candidate({ title: "共享文件夹", variants: [{ path: "d:\\IMAGE\\Singles\\Yande\\", fileNames: ["foreign.jpg"] }] }),
    candidate({ title: "按来源", sources: right.sources }),
    candidate({ title: "未登记图集", variants: [{ path: "D:/Other", fileNames: ["injected.jpg"] }] }),
  ]));
  assert.deepEqual(vm.matches, []);
  assert.equal(vm.sharedReview, true);
  assert.equal(vm.detail.variants[0].fileNames, undefined);
  await vm.edit(null, vm.current);
  assert.equal(editor.open, undefined);
  assert.match(vm.error, /共享散图/);
  vm.selected = "1";
  assert.deepEqual(vm.matches.map(item => item.id), [right.id]);
  assert.equal(vm.sharedReview, true);
  await vm.edit(vm.matches[0], vm.current);
  assert.equal(vm.draft, null);
  vm.selected = "2";
  vm.existingQuery = "散图";
  assert.deepEqual(vm.suggestions, []);
  assert.equal(vm.sharedReview, false);
  await vm.edit(vm.albums[0], vm.current);
  assert.equal(vm.draft, null);
  await vm.edit(null, vm.current);
  assert.equal(editor.open, true);
  assert.equal(vm.sharedDraft, false);
  assert.equal(vm.draft.variants[0].fileNames, undefined);
  assert.equal(calls.length, 1);
});

test("manual work stays a draft until explicit save and reports conflicts without clearing input", async () => {
  const { vm, calls, editor } = await setup([], () => ({ res: { ok: false, status: 400 },
    data: { ok: false, error: "图集列表已变更，请刷新后重试" } }));
  await vm.edit();
  vm.draft.title = "新图集";
  vm.addSource(true);
  vm.draft.sources[0].externalId = "123";
  vm.addVariant();
  await vm.save();
  assert.match(vm.editError, /路径/);
  assert.equal(calls.length, 1);
  vm.draft.variants[0].path = "D:/Art";
  vm.draft.variants[0].imageCount = "";
  await vm.save();
  assert.equal(calls[1].payload.album.variants[0].imageCount, null);
  assert.match(vm.editError, /刷新/);
  assert.equal(vm.draft.title, "新图集");
  assert.equal(editor.open, true);
  assert.deepEqual(vm.albums, []);
  vm.closeEditor();
  assert.equal(vm.draft, null);
});

test("a ledger-only candidate creates a pending album and reopens with its saved ID", async () => {
  const { vm, load, calls } = await setup([], ({ album }) => good([{ ...album, id: "new" }], "rev2"));
  await load(documentOf([candidate({ id: "unknown", title: "待收集" }, "ledger")]));
  await vm.edit(null, vm.current);
  await vm.save();
  assert.equal(calls[1].payload.album.id, "");
  assert.equal(vm.current.savedId, "new");
  vm.showPreview(false);
  vm.status = "pending";
  assert.equal(vm.detail.title, "待收集");
  assert.equal(vm.detail.id, "new");
  assert.equal(vm.collected, 0);
});

test("album years, editions, source assignments, fingerprints and replicas survive a metadata edit", async () => {
  const book = { platform: "publisher", kind: "book", externalId: "47", url: "https://example.org/47" };
  const version = {
    ...item.variants[0], label: "数字版", format: "JPEG", sources: [pool, book], sourceUrl: pool.url,
    contentId: "c".repeat(64), fileCount: 12, variantId: "c".repeat(32), replicas: [{ label: "备用", path: "G:/Other", notes: "外部同步" }],
  };
  const other = { ...item.variants[0], path: "D:/Art/Sky/Scan", format: "PNG", label: "扫描", sources: [pool] };
  const row = { ...item, sources: [pool, book], variants: [version, other], circle: "样例社团", credit: "正式署名",
    event: "C97", directory: "D:/Art/Sky", yearLink: "D:/Date/2022/Example.lnk", legacyCode: "001234",
    evidence: ["https://example.org/evidence"], releaseDate: "2022-10", archiveState: "Archived" };
  const { vm, calls } = await setup([row, { ...item, id: "other" }], ({ album }) => good([album], "rev2"));
  assert.equal(vm.years.includes("年份待定"), true);
  vm.year = "2022";
  vm.state = "Archived";
  for (const query of ["样例社团", "001234", "正式署名", "G:/Other", "c".repeat(64)]) {
    vm.query = query;
    assert.equal(vm.filtered.length, 1);
  }
  vm.query = "";
  vm.platform = "publisher";
  vm.format = "PNG";
  assert.equal(vm.filtered.length, 0, "filter by edition, not unrelated sources on another edition");
  vm.format = "JPEG";
  assert.equal(vm.filtered.length, 1);
  await vm.edit(vm.albums[0]);
  const [s1, s2] = vm.draft.sources;
  assert.deepEqual(vm.sourceVersions(vm.draft, s1), ["数字版", "扫描"]);
  vm.removeSource(s1);
  assert.equal(vm.draft.sources.length, 2);
  s2.externalId = "48";
  s2.url = "https://example.org/48";
  vm.setSource(vm.draft.variants[0], s1, false);
  vm.setSource(vm.draft.variants[1], s2, true);
  assert.deepEqual(vm.sourceVersions(vm.draft, s2), ["数字版", "扫描"]);
  await vm.save();
  const saved = calls[1].payload.album;
  for (const key of ["directory", "yearLink", "credit", "legacyCode", "circle", "event", "archiveState", "evidence"]) {
    assert.deepEqual(saved[key], row[key]);
  }
  for (const key of ["contentId", "fileCount", "variantId", "replicas"]) assert.deepEqual(saved.variants[0][key], version[key]);
  assert.deepEqual(saved.variants[0].sources.map(s => s.externalId), ["48"]);
  assert.equal(saved.variants[0].sourceUrl, s2.url);
  assert.deepEqual(saved.variants[1].sources.map(s => s.externalId), ["42", "48"]);
  assert.equal(row.sources[1].externalId, "47");
});

test("legacy URL can be cleared and imported IDs cannot replace local fingerprints", async () => {
  const record = { ...item, variants: [{ ...item.variants[0], sourceUrl: pool.url }] };
  const { vm, calls, load } = await setup([record], ({ album }) => good([album], "rev2"));
  await vm.edit(vm.albums[0]);
  const s1 = vm.draft.sources[0];
  assert.equal(vm.draft.variants[0].sources[0], s1);
  vm.setSource(vm.draft.variants[0], s1, false);
  vm.removeSource(s1);
  await vm.save();
  assert.equal(calls[1].payload.album.variants[0].sourceUrl, "");
  assert.equal(calls[1].payload.album.sources.length, 0);
  await load(documentOf([candidate({ ...record, directory: "D:/Art", variants: [{ ...record.variants[0],
    variantId: "foreign", contentId: "foreign", fileCount: 12, replicas: [{ label: "untrusted", path: "G:/Other" }] }] })]));
  assert.equal(vm.detail.directory, "");
  assert.equal(vm.detail.variants[0].variantId, "");
  assert.equal(vm.detail.variants[0].contentId, "");
  assert.equal(vm.detail.variants[0].fileCount, null);
  assert.deepEqual(vm.detail.variants[0].replicas, []);
});

test("large collections keep offscreen links and page newly added sources into view", async () => {
  const sources = Array.from({ length: 2047 }, (_, i) => ({
    platform: "yande.re", kind: "post", externalId: String(i + 1), url: "https://yande.re/post/show/" + (i + 1),
  }));
  const record = { ...item, sources, variants: [{ ...item.variants[0], sources }] };
  const { vm, calls } = await setup([record], ({ album }) => good([album], "rev2"));
  await vm.edit(vm.albums[0]);
  const { default: view } = await viewModule;
  const pager = view.components.SourcePage;
  const page = { ...pager.data(), limit: 24, items: vm.draft.sources };
  for (const [key, get] of Object.entries(pager.computed)) Object.defineProperty(page, key, { get });
  assert.equal(vm.sourceSummary(page.items), "yande.re · 2047 sources");
  vm.addSource(false);
  pager.watch["items.length"].call(page, 2048, 2047);
  assert.equal(page.offset, 2040);
  const extra = page.items.at(-1);
  extra.url = "https://example.org/image/2048";
  vm.setSource(vm.draft.variants[0], extra, true);
  await vm.save();
  const saved = calls[1].payload.album.variants[0].sources;
  assert.equal(saved.length, 2048);
  assert.equal(saved[0].externalId, "1");
  assert.equal(saved.at(-1).url, extra.url);
});

test("invalid files and unsafe links stay local and cannot replace an existing preview", async () => {
  const { vm, calls, load } = await setup();
  await load(documentOf([candidate(item)]));
  for (const data of [{ kind: "invalid" }, documentOf([candidate({ title: {} })]), documentOf([candidate({ variants: [{ yandePostIds: [42] }] })])]) {
    await load(data);
    assert.match(vm.error, /载入失败/);
    assert.equal(vm.detail.title, item.title);
  }
  for (const url of ["javascript:alert(1)", "file:///c:/private", "https://user:x@example.com", "//example.com", "https://%"]) {
    assert.equal(vm.safeLink(url), "");
  }
  assert.equal(vm.safeLink(pool.url), pool.url);
  assert.equal(calls.length, 1);
  const { default: view } = await viewModule;
  assert.doesNotMatch(view.template, /v-html/);
});

function coverUrl(letter) { return "/api/catalog-library/assets/" + letter.repeat(64) + ".jpg"; }
function coverApi(vm, respond) {
  const calls = [];
  vm.$refs.confirmCover = { showModal() { this.open = true; }, close() { this.open = false; } };
  vm._context.fetchJson = async (url, options) => {
    assert.equal(url, "/api/image-manager/auto-cover");
    const body = JSON.parse(options.body);
    calls.push(body);
    const result = await respond?.(body, calls.length);
    if (result) return result;
    return { res: { ok: true }, data: { ok: true, albumId: body.albumId, revision: "rev" + (calls.length + 1),
      changed: true, coverUrl: coverUrl("a") } };
  };
  return calls;
}

test("auto covers apply the filter and the latest revision, skipping hand-picked covers and empty albums", async () => {
  const albums = [item, { ...item, id: "other" }, { ...item, id: "manual", coverUrl: coverUrl("b") },
    { ...item, id: "pending", variants: [] }, { ...item, id: "hidden", artist: "Elsewhere" }];
  const { vm } = await setup(albums);
  vm.query = "studio";
  const calls = coverApi(vm);
  await vm.askCover("batch");
  assert.equal(calls.length, 0);
  assert.equal(vm.$refs.confirmCover.open, true);
  await vm.generate();
  assert.deepEqual(calls, [{ albumId: item.id, revision: "rev1" }, { albumId: "other", revision: "rev2" }]);
  assert.equal(vm.albums[2].coverUrl, coverUrl("b"));
  assert.equal(vm.missingCovers.length, 0);
  assert.equal(vm.revision, "rev3");
  assert.equal(vm.batch, null);
});

test("cover cancellation waits for the in-flight result and a revision conflict stops later writes", async () => {
  const { vm } = await setup([item, { ...item, id: "other" }, { ...item, id: "last" }]);
  let finish;
  const calls = coverApi(vm, () => new Promise(resolve => { finish = resolve; }));
  await vm.askCover("batch");
  const run = vm.generate();
  vm.batch.stop = true;
  assert.equal(vm.busy, true);
  finish();
  await run;
  assert.equal(vm.busy, false);
  assert.equal(calls.length, 1);
  assert.equal(vm.missingCovers.length, 2);
  assert.match(vm.message, /已停止/);
  const conflicts = coverApi(vm, () => ({ res: { ok: false, status: 400 }, data: { error: "列表已变更，请刷新" } }));
  await vm.askCover("batch");
  await vm.generate();
  assert.equal(conflicts.length, 1);
  assert.match(vm.error, /请刷新/);
  assert.equal(vm.revision, "rev2");
});

test("a reader page replaces an existing cover only after confirmation and validates response URLs", async () => {
  const original = coverUrl("b");
  const { vm } = await setup([{ ...item, coverUrl: original }]);
  const calls = coverApi(vm);
  await vm.openDetail(item.id);
  vm.read(0);
  assert.equal(vm.reader.start, 0);
  const page = { pageKey: "a".repeat(64), variantIndex: 0 };
  await vm.askCover("page", page);
  vm.dismissCover();
  assert.equal(calls.length, 0);
  await vm.askCover("page", page);
  await vm.generate();
  assert.deepEqual(calls, [{ albumId: item.id, revision: "rev1", ...page, replace: true }]);
  assert.equal(vm.detail.coverUrl, coverUrl("a"));
  vm.closeReading();
  assert.equal(vm.inDetail, true);
  coverApi(vm, () => ({ res: { ok: true }, data: { ok: true, albumId: item.id, revision: "rev3", changed: true, coverUrl: "https://invalid/" } }));
  await vm.askCover("auto");
  await vm.generate();
  assert.match(vm.error, /结果不完整/);
  assert.equal(vm.detail.coverUrl, coverUrl("a"));
});

async function reader(requestPages) {
  const { default: view } = await viewModule;
  const component = view.components.AlbumReader;
  const vm = { ...component.data.call({ start: 0 }), ...component.methods, $refs: {}, $nextTick: tick, record: item, requestPages };
  for (const [name, get] of Object.entries(component.computed)) Object.defineProperty(vm, name, { get });
  return vm;
}
function page(letter) {
  const base = "/api/image-manager/page/" + letter.repeat(64);
  return { name: letter + ".jpg", imageUrl: base + "/original", thumbnailUrl: base + "/thumb" };
}

test("reader guards page and thumbnail URLs, and ignores late responses after changing versions", async () => {
  let finish, first;
  const vm = await reader((id, index, signal) => {
    if (!index) return new Promise(resolve => { first = signal; finish = resolve; });
    return { pages: [{ ...page("b"), previewOnly: true }] };
  });
  const pending = vm.load(0);
  await vm.load(1);
  finish({ pages: [page("a")] });
  await pending;
  assert.equal(first.aborted, true);
  assert.equal(vm.page.name, "b.jpg");
  assert.equal(vm.page.previewOnly, true);
  for (const unsafe of [{ imageUrl: "file:///secret" }, { thumbnailUrl: "https://example.org/" }, { thumbnailUrl: page("c").thumbnailUrl }]) {
    vm.requestPages = async () => ({ pages: [{ ...page("b"), ...unsafe }] });
    await vm.load(1);
    assert.match(vm.problem, /图片地址无效/);
    assert.equal(vm.page, undefined);
  }
});

test("reader handles arrows, boundary jumps and valid page input without stealing select/input keys", async () => {
  const vm = await reader(async () => ({ pages: ["a","b","c"].map(page) }));
  await vm.load(0);
  let focused = false;
  vm.$refs.canvas = { focus() { focused = true; }, scrollTo() {} };
  const press = (key, tagName = "BUTTON") => vm.keydown({ key, target: { tagName }, preventDefault() {} });
  press("ArrowRight");
  assert.equal(vm.at, 1);
  assert.equal(focused, true);
  press("Home", "INPUT");
  press("ArrowRight", "SELECT");
  assert.equal(vm.at, 1);
  press("End");
  press("PageDown");
  assert.equal(vm.at, 2);
  press("PageUp");
  assert.equal(vm.at, 1);
  press("Home");
  assert.equal(vm.at, 0);
  vm.jump({ value: 100 });
  assert.equal(vm.at, 2);
});

test("optional page metadata follows the current image without turning invalid values into links", async () => {
  const metadata = { width: 2600, height: 3400, format: "JPEG", md5: "a".repeat(32), sameImageAs: "452" };
  const vm = await reader(async () => ({ pages: [{ ...page("a"), ...metadata },
    { ...page("b"), width: -10, height: "42", md5: "invalid", sameImageAs: "javascript:" }] }));
  await vm.load(0);
  for (const [key, value] of Object.entries(metadata)) assert.equal(vm.page[key], value);
  vm.turn(1);
  assert.equal(vm.page.md5, "");
  assert.equal(vm.page.sameImageAs, "");
  assert.equal(vm.page.height, 0);
  assert.equal(vm.page.width, 0);
});

test("album cards show type and date without a second line of specs", async () => {
  const { vm } = await setup();
  const row = { ...item, artist: "", circle: "画室", releaseDate: "2021-07-08",
    variants: [{ format: "WEBP", resolution: "" }, { resolution: "最大 7026 × 2500", format: "JPEG + PNG" }] };
  assert.deepEqual(vm.cardInfo(row), ["画室", "2021", "Album"]);
  assert.deepEqual(vm.cardInfo({ ...row, releaseDate: "", artist: "绘者" }), ["绘者", "Album"]);
  assert.deepEqual(vm.cardInfo({ ...row, releaseDate: "", circle: "" }), ["Album"]);
  const { default: view } = await viewModule;
  assert.doesNotMatch(view.template, /im-card-spec|cardStatus|library-card-resources/);
  vm.language = "zh";
  assert.deepEqual(vm.cardInfo(row), ["画室", "2021", "图集"]);
});

test("periodicals keep only the publication name in titles and sort by date and issue", async () => {
  const { vm } = await setup([
    { ...item, id: "later", releaseDate: "2017-01", issue: "12" },
    { ...item, id: "first", releaseDate: "2016-12", issue: "" },
    { ...item, id: "unknown", releaseDate: "", issue: "04" },
    { ...item, id: "middle", releaseDate: "201701", issue: "2" },
  ]);
  vm.sort = "name";
  assert.deepEqual(vm.filtered.map(row => row.album.id), ["first", "middle", "later", "unknown"]);
  assert.deepEqual(vm.cardInfo(vm.filtered[0].album), ["Studio", "2016-12", "Album"]);
  assert.deepEqual(vm.cardInfo(vm.filtered[1].album), ["2017-01 #2", "Album"]);
  assert.deepEqual(vm.cardInfo(vm.filtered[3].album), ["Studio", "#04", "Album"]);
  vm.query = "#12";
  assert.deepEqual(vm.filtered.map(row => row.album.title), [item.title]);
});
