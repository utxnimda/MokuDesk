"use strict";

const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");

const source = fs.readFileSync(path.resolve(__dirname, "../frontend/view.js"));
const viewModule = import("data:text/javascript;base64," + source.toString("base64"));
const tick = fn => Promise.resolve().then(fn);
const progress = { pool: { next: 30 }, post: { next: 100 } };
const album = { album_id: "original", title: "Waves", variants: [{ variant_index: 1, label: "印刷版" }] };
const inspect = payload => ({ status: "ok", total: 0, page: 1, page_size: 16, items: [], stats: {}, progress,
  ...(payload.view === "detail" ? { resource: { kind: payload.kind, number: payload.number, albums: [album] } } : {}) });
const plan = { status: "ready", plan_id: "site_valid", summary: "确认范围", total: 1, items: [{ number: 1 }] };
const syncPlan = { ...plan, plan_id: "yande_valid", album_id: "original", variant_index: 1, directory: "D:/fixtures",
  download_bytes: 101, new_entries: [] };

async function setup(handler) {
  const { default: view } = await viewModule;
  const dialog = { showModal() { this.open = true; }, close() { this.open = false; }, querySelector() {} };
  const calls = [];
  const vm = { ...view.data(), ...view.methods, $refs: { dialog }, $nextTick: tick };
  for (const [name, get] of Object.entries(view.computed)) Object.defineProperty(vm, name, { get });
  const feature = vm.feature();
  const ctx = { async fetchJson(url, options) {
    assert.equal(options.method, "POST");
    assert.match(url, /^\/api\/site-collection\//);
    const endpoint = url.split("/").at(-1);
    const payload = JSON.parse(options.body);
    calls.push({ endpoint, payload });
    const data = await handler?.(endpoint, payload) ?? (endpoint === "inspect" ? inspect(payload) : plan);
    return { res: { ok: true }, data: { ok: true, ...data } };
  }};
  await feature.activate(ctx);
  return { vm, feature, ctx, calls, dialog };
}

test("the landing page reads only local records, and late responses cannot replace another tab", async () => {
  let release;
  const { vm, calls } = await setup((_, payload) => {
    if (payload.view === "resources" && payload.kind === "pool") {
      return new Promise(resolve => { release = () => resolve({ ...inspect(payload), total: 9 }); });
    }
  });
  assert.deepEqual(calls, [{ endpoint: "inspect", payload: { view: "overview" } }]);
  const prior = vm.go("pool");
  await vm.go("post");
  release();
  await prior;
  assert.equal(vm.result.total, 0);
  assert.equal(vm.kind, "post");
  assert.equal(vm.busy, false);
  vm.filters = { query: "  Rain ", state: "updated", decision: "follow", start_id: "12", end_id: "22" };
  await vm.search();
  assert.deepEqual(calls.at(-1).payload, { view: "resources", page: 1, kind: "post", order: "desc", page_size: 20,
    state: "updated", decision: "follow", start_id: 12, end_id: 22, query: "Rain" });
  assert.equal(vm.changes({ added: 1, removed: 0, changed: 2 }), "新增 1 · 原图更换 2");
});

test("checked ranges do not imply complete files; progress and selection never reuse a different kind's cursor", async () => {
  const { vm, calls } = await setup();
  await vm.go("progress", "post");
  await vm.jump(430);
  assert.deepEqual(calls.at(-1).payload, { view: "progress", page: 1, kind: "post", start_id: 430 });
  assert.equal(vm.markOf({ checked: true }), "checked");
  assert.equal(vm.markOf({ state: "failed", checked: true }), "abnormal");
  assert.equal(vm.markOf({ state: "complete", decision: "ignore" }), "ignored");
  vm.openForm("scan");
  assert.equal(vm.form.number, 100);
  vm.form.end = 200;
  await vm.inspectPlan();
  assert.match(vm.modalError, /100/);
  assert.equal(calls.at(-1).endpoint, "inspect");
  vm.form.end = 199;
  assert.deepEqual(vm.buildPayload(), { action: "scan", kind: "post", start_id: 100, end_id: 199 });
  vm.form.kind = "pool";
  vm.changeKind();
  assert.deepEqual(vm.buildPayload(), { action: "scan", kind: "pool", number: 30 });
  vm.form.number = "1e4";
  assert.throws(() => vm.buildPayload(), /整数编号/);
});

test("dragging selects an inclusive range without saving or starting a scan", async () => {
  const { vm, calls } = await setup();
  await vm.go("progress", "post");
  vm.startDrag({ button: 0 }, { number: 42 });
  vm.extendDrag({ buttons: 1 }, { number: 17 });
  vm.endDrag();
  assert.deepEqual(vm.selection, { number: 17, end: 42 });
  vm.openForm("scan", vm.kind, vm.selection);
  assert.deepEqual(vm.buildPayload(), { action: "scan", kind: "post", start_id: 17, end_id: 42 });
  assert.ok(calls.every(call => call.endpoint === "inspect"));
  vm.closeForm();
  await vm.go("progress", "pool");
  assert.equal(vm.selection, null);
});

test("decision changes require the preview's exact confirmation, followed by a fresh read", async () => {
  const { vm, calls, dialog } = await setup(e => e === "apply" ? { status: "applied", summary: "保存成功" } : undefined);
  vm.openForm("decision", "post", { number: 42, decision: "follow", note: "旧备注" });
  assert.equal(vm.form.decision, "follow");
  vm.form.note = "  新备注  ";
  await vm.applyPlan();
  assert.equal(calls.length, 1);
  await vm.inspectPlan();
  assert.equal(vm.canApply, true);
  assert.deepEqual(calls.at(-1).payload, { action: "decision", kind: "post", number: 42, decision: "follow", note: "新备注" });
  await Promise.all([vm.applyPlan(), vm.applyPlan()]);
  assert.deepEqual(calls.slice(2), [
    { endpoint: "apply", payload: { plan_id: plan.plan_id, summary: plan.summary } },
    { endpoint: "inspect", payload: { view: "overview" } },
  ]);
  assert.equal(vm.notice, "保存成功");
  assert.equal(dialog.open, false);
});

test("legacy and index maintenance accept no paths, and a changed plan page invalidates confirmation", async () => {
  const { vm, calls } = await setup(e => e === "plan" ? { ...plan, summary: "已变化" } : undefined);
  vm.openForm("rebuild_index");
  assert.deepEqual(vm.buildPayload(), { action: "rebuild_index" });
  vm.closeForm();
  vm.openForm("import_legacy");
  await vm.inspectPlan();
  assert.deepEqual(calls.at(-1).payload, { action: "import_legacy" });
  await vm.inspectPlan(2);
  assert.deepEqual(calls.at(-1).payload, { page: 2, plan_id: plan.plan_id });
  assert.ok(!vm.canApply);
  assert.match(vm.modalError, /重新预览/);
  await vm.applyPlan();
  assert.equal(calls.at(-1).endpoint, "plan");
});

test("a same-image preview uses only its anchor and selected album version, and checks the target before saving", async () => {
  let altered = true;
  const { vm, calls } = await setup(e => {
    if (e === "sync-preview") return altered ? { ...syncPlan, variant_index: 2 } : syncPlan;
    if (e === "sync-apply") return { status: "no_matches", rejected: [{}], downloaded_ids: [], verified_ids: [] };
  });
  await vm.detail({ kind: "pool", number: 42 });
  vm.openForm("sync", "pool", vm.record);
  assert.deepEqual(vm.buildPayload(), { pool_id: 42, album_id: "original", variant_index: 1 });
  vm.closeForm();
  vm.openForm("variants", "post", { number: 314 });
  await vm.inspectPlan();
  assert.deepEqual(calls.at(-1).payload, { variant_of: 314, album_id: "original", variant_index: 1 });
  assert.match(vm.modalError, /补收目标/);
  assert.ok(!vm.canApply);
  altered = false;
  await vm.inspectPlan();
  await vm.applyPlan();
  assert.deepEqual(calls.at(-2), { endpoint: "sync-apply", payload: { plan_id: syncPlan.plan_id, summary: syncPlan.summary } });
  assert.match(vm.notice, /新增 0 张.*排除 1 张/);
  assert.equal(calls.at(-1).endpoint, "inspect");
});

test("an unknown write outcome cannot be replayed, and leaving the page discards a proposal", async () => {
  const { vm, feature, ctx, calls } = await setup(e => { if (e === "apply") throw new Error("连接中断"); });
  vm.openForm("mark_checked");
  await vm.inspectPlan();
  await vm.applyPlan();
  assert.match(vm.modalError, /连接中断.*重新预览/);
  await vm.applyPlan();
  assert.equal(calls.filter(({endpoint}) => endpoint === "apply").length, 1);
  await vm.inspectPlan();
  feature.deactivate();
  await feature.activate(ctx);
  assert.equal(vm.preview, null);
  assert.equal(vm.form, null);
  assert.equal(vm.active, true);
});

test("external image URLs and relative traversal never become gallery covers", async () => {
  const { vm } = await setup();
  const url = "/api/catalog-library/assets/" + "b".repeat(64) + ".jpg";
  assert.equal(vm.coverOf({ cover_url: url }), url);
  const thumb = "/api/site-collection/thumbnail/";
  for (const kind of ["pool","post"]) {
    const cover_url = thumb + kind + "/123";
    assert.equal(vm.coverOf({kind,number:123,cover_url}),cover_url);
    assert.equal(vm.coverOf({kind,number:124,cover_url}),"");
  }
  for (const attack of ["https://example.org/a.png", "file:///secret", url + "/../a", "//remote", "data:text/html,hi",
    thumb+"other/123", thumb+"post/0", thumb+"post/12?x=1", thumb+"pool/../123", thumb+"post/3#post",
    thumb+"pool/123.png", thumb+"post/2147483648", thumb+"pool/1%2f", "//other.host"+thumb+"post/1"]) {
    assert.equal(vm.coverOf({ cover_url: attack }), "");
  }
});

test("grid and list use the same filters, maintain the page anchor, and link only to numeric source IDs", async () => {
  const { vm, calls } = await setup((_, p) => p.view === "resources" ? {
    ...inspect(p), total: 80, page: p.page, page_size: p.page_size, items: [{ number: 111 }],
  } : undefined);
  await vm.go("pool","pool",{ page: 2, query: "Waves" });
  assert.equal(vm.siteLink({kind:"pool",number:111}), "https://yande.re/pool/show/111");
  assert.equal(vm.siteLink({kind:"post",number:121}), "https://yande.re/post/show/121");
  assert.equal(vm.siteLink({kind:"pool/../",number:1}), "");
  assert.equal(vm.siteLink({kind:"pool",number:"../1"}), "");
  vm.density = 0;
  await vm.changeLayout();
  assert.deepEqual(calls.at(-1).payload, { view:"resources", kind:"pool", query:"Waves", order:"desc", page_size:12, page:2 });
  vm.descending = false;
  vm.rows = 10;
  await vm.changeLayout(false);
  assert.deepEqual(calls.at(-1).payload, { view:"resources", kind:"pool", query:"Waves", page_size:10, page:2 });
  vm.filters.query = "new draft";
  await vm.settled();
  assert.equal(vm.filters.query, "new draft");
  assert.equal(vm.current.page, 2);
  await vm.detail({kind:"pool",number:111});
  assert.equal(calls.at(-1).payload.order, undefined);
  await vm.back();
  assert.equal(vm.current.page, 2);
});

const snapshot = { ok:true, roots:["X:/Packages"], kind:"pool", state:"idle", total:5, done:2 };
async function panel(t, getState, post) {
  const { default: { components: { DownloadPanel: component } } } = await viewModule;
  const sent = [], events = [], reads = [];
  const vm = {
    ...component.data(), ...component.methods, $refs:{}, $el:{}, kind:"pool", $nextTick:tick,
    $emit: e => events.push(e),
    async post(endpoint, payload) {
      assert.equal(endpoint,"download");
      sent.push(payload);
      return post(payload);
    },
  };
  for (const [key, get] of Object.entries(component.computed)) Object.defineProperty(vm,key,{get});
  const saved = global.fetch;
  global.fetch = async (url, options) => {
    assert.equal(url, "/api/site-collection/download-status");
    assert.equal(options.cache, "no-store");
    reads.push(url);
    return { ok:true, json: getState };
  };
  t.after(() => { clearTimeout(vm._timer); global.fetch = saved; });
  return { vm,sent,events,reads };
}

test("downloads require a valid root and descending scope, and no network write runs when preparing a row", async t => {
  const {vm,sent} = await panel(t,()=>snapshot,p=>({...snapshot,state:"running",kind:p.kind}));
  await vm.update();
  vm.open({kind:"pool",number:281});
  assert.equal(vm.draft.start,281);
  vm.draft.mode="range";
  vm.draft.end="999";
  await vm.launch();
  assert.match(vm.hint,/结束编号/);
  vm.draft.end="280";
  vm.draft.root="Z:/elsewhere";
  await vm.launch();
  assert.match(vm.hint,/收藏根目录/);
  assert.equal(sent.length,0);
  vm.draft.root=snapshot.roots[0];
  await vm.launch();
  assert.deepEqual(sent,[{action:"start",kind:"pool",root:"X:/Packages",start_id:281,end_id:280}]);
  assert.equal(vm.state,"running");
  assert.equal(vm.draft,null);
});

test("new requests do not replace a paused checkpoint without explicit acknowledgement", async t => {
  const {vm,sent} = await panel(t,()=>({...snapshot,state:"paused"}),()=>({...snapshot,state:"running"}));
  await vm.update();
  vm.open({kind:"post",number:405});
  await vm.launch();
  assert.equal(sent.length,0);
  assert.match(vm.hint,/替换/);
  vm.draft.replace=true;
  vm.draft.mode="all";
  await vm.launch();
  assert.deepEqual(sent,[{action:"start",kind:"post",root:"X:/Packages",start_id:405,end_id:1,replace:true}]);
});

test("pausing remains pending until the worker acknowledges, and old polls never undo a control", async t => {
  let release;
  const {vm,sent,events,reads}=await panel(t,()=>reads.length===1 ?
    new Promise(resolve=>{ release=()=>resolve({...snapshot,state:"running"}); }) : {...snapshot,state:"paused"},
    p=>({...snapshot,state:p.action==="pause"?"pausing":"running"}));
  vm.task={...snapshot,state:"running"};
  const late=vm.update();
  await tick();
  await vm.update({action:"pause"});
  release();
  await late;
  assert.equal(vm.state,"pausing");
  assert.equal(events.length,0);
  await vm.update();
  assert.equal(vm.state,"paused");
  assert.deepEqual(events,["settled"]);
  await vm.update({action:"resume"});
  assert.deepEqual(sent,[{action:"pause"},{action:"resume"}]);
  assert.equal(vm.state,"running");
});

test("missing receipts do not start a second download and invalid status does not show completion", async t => {
  const {vm,sent}=await panel(t,()=>({...snapshot,state:"completed",done:800}),()=>{throw new Error("已断线")});
  vm.task=snapshot;
  vm.open({kind:"pool",number:77});
  await vm.launch();
  await vm.launch();
  assert.deepEqual(sent,[{action:"start",kind:"pool",root:"X:/Packages",start_id:77,end_id:77}]);
  assert.match(vm.fault,/刷新下载状态/);
  await vm.update();
  assert.match(vm.fault,/不完整/);
  assert.equal(vm.state,"idle");
});
