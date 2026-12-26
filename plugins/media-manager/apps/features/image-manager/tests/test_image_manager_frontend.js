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

async function setup(albums = [item], save, context = {}) {
  const { default: view } = await viewModule;
  const editor = { showModal() { this.open = true; }, close() { this.open = false; } };
  const calls = [];
  const vm = { ...view.data(), ...view.methods, $refs: { editor }, $nextTick: tick };
  for (const [name, get] of Object.entries(view.computed)) Object.defineProperty(vm, name, { get });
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
