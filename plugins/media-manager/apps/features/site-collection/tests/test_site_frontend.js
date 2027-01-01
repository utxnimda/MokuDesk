"use strict";

const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");

const asModule = source => "data:text/javascript;base64," + Buffer.from(source).toString("base64");
const coversUrl = asModule(fs.readFileSync(path.resolve(__dirname, "../frontend/pool-covers.js")));
const source = fs.readFileSync(path.resolve(__dirname, "../frontend/view.js"), "utf8");
const viewModule = import(asModule(source.replace(/\.\/pool-covers\.js\?v=\d+/, coversUrl)));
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
  assert.deepEqual(calls.at(-1).payload, { view: "progress", page: 1, kind: "post", start_id: 400 });
  assert.equal(vm.focusNumber, 430);
  assert.equal(vm.markOf({ checked: true }), "checked");
  assert.equal(vm.markOf({ state: "failed", checked: true }), "abnormal");
  assert.equal(vm.markOf({ state: "complete", decision: "ignore" }), "ignored");
  assert.equal(vm.markOf({ undownloaded: true, decision: "later" }), "ignored");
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

test("the number map aligns to decimal boundaries and keeps sparse Pool and Post picks separate", async () => {
  const { vm, calls } = await setup((_, p) => {
    if (p.view !== "progress") return;
    const items = Array.from({length: Math.min(100, 2147483648 - p.start_id)}, (_, i) => ({number:p.start_id + i}));
    return {...inspect(p), start_id:p.start_id, items};
  });
  await vm.go("progress", "pool");
  assert.equal(vm.cells.length, 99);
  assert.deepEqual(vm.segments[0], {from:1, to:99});
  await vm.jump(405);
  assert.equal(vm.position, 405);
  assert.equal(vm.segmentEnd, 499);
  vm.selectCell({ctrlKey:true}, vm.cells[5]);
  vm.selectCell({ctrlKey:true}, vm.cells[1]);
  await vm.jump(1159);
  assert.equal(vm.thousand, 1000);
  assert.deepEqual(vm.segments[1], {from:1100, to:1199});
  vm.toggleIds(vm.pageIds);
  assert.match(vm.pickError, /100/);
  assert.deepEqual(vm.selectedIds, [405,401]);
  vm.selectRange(1136,1137);
  vm.addRange();
  assert.deepEqual(vm.selectedIds,[1137,1136,405,401]);
  await vm.go("progress","post");
  assert.deepEqual(vm.selectedIds, []);
  vm.toggleIds([401]);
  vm.accepted("pool",[405,401]);
  assert.deepEqual(vm.selectedIds, [401]);
  assert.deepEqual(vm.picked.pool,[1137,1136]);
  await vm.jump(2147483647);
  assert.equal(vm.cells.at(-1).number, 2147483647);
  assert.equal(vm.segments.at(-1).to, 2147483647);
  assert.ok(calls.every(call => call.endpoint === "inspect"));
});

test("directory pages are opt-in and use fresh local status on filtering, re-entry and layout changes", async () => {
  let collected = false;
  const {vm,feature,ctx,calls} = await setup((endpoint,p) => {
    if (endpoint === "pool-directory") return {status:"ok",page:p.page,has_more:false,
      items:[420,419,418].map(number => ({kind:"pool",number,title:"Title "+number,directory_total:5}))};
    if (!p.numbers) return;
    return {...inspect(p),items:[
      {number:420,registered:collected,undownloaded:!collected,total:4,verified:collected?4:0},
      {number:419,registered:true,state:"partial"}]};
  });
  await vm.go("pool","pool",{state:"undownloaded"});
  assert.equal(calls.at(-1).payload.state, "undownloaded");
  await vm.browseDirectory(1);
  assert.deepEqual(calls.at(-1).payload, {view:"resources", kind:"pool", numbers:[420,419,418],page_size:20});
  assert.equal(vm.result.items[0].total,4);
  assert.equal(vm.result.items[0].directory_total,5);
  assert.equal(vm.labelFor(vm.result.items[2]),"未登记 · 待核对");
  await vm.filterPool("unlinked_pool");
  assert.deepEqual(vm.pageIds,[418]);
  await vm.filterPool("undownloaded");
  assert.deepEqual(vm.pageIds,[420]);
  vm.toggleIds(vm.pageIds);
  await vm.changeLayout(false);
  vm.density=0;
  await vm.changeLayout(true);
  assert.equal(vm.pageSize,12);
  assert.deepEqual(vm.selectedIds,[420]);
  feature.deactivate();
  collected=true;
  await feature.activate(ctx);
  assert.equal(vm.result.total,0);
  assert.deepEqual(calls.filter(c=>c.endpoint!=="inspect"),[{endpoint:"pool-directory",payload:{page:1}}]);
});

test("leaving a remote directory request behind cannot reopen Pool or replace the current selection", async () => {
  let release;
  const {vm} = await setup(endpoint=>endpoint==="pool-directory" ? new Promise(resolve=>{ release=resolve; }) : null);
  const request=vm.browseDirectory(1);
  await vm.go("post");
  release({status:"ok",page:1,has_more:false,items:[]});
  await request;
  assert.equal(vm.tab,"post");
  assert.equal(vm.directory,null);
  assert.equal(vm.directoryBusy,false);
});

test("Pool thumbnails are grid-only, opt-in locally and automatic for an explicitly requested directory", async () => {
  const row = {kind:"pool", number:901, directory_total:5};
  const {vm, feature, ctx, calls} = await setup(e=>e==="pool-directory" ?
    {status:"ok",page:1,has_more:false,items:[row]} : null);
  await vm.go("pool","pool",{state:"undownloaded"});
  assert.equal(vm.previewPool(row),false);
  vm.togglePreviews();
  assert.equal(vm.previewPool(row),true);
  const existing = {...row, cover_url:"/api/site-collection/thumbnail/pool/901"};
  assert.equal(vm.previewPool(existing),false);
  vm.coverErrors[existing.cover_url] = true;
  assert.equal(vm.previewPool(existing),true);
  assert.equal(vm.previewPool({...row, directory_total:0}),false);
  assert.equal(vm.previewPool({...row, kind:"post"}),false);
  vm.togglePreviews();
  await vm.browseDirectory(1);
  assert.equal(vm.previewPool(row),true);
  await vm.changeLayout(false);
  assert.equal(vm.previewPool(row),false);
  await vm.changeLayout(true);
  assert.equal(vm.previewPool(row),true);
  vm.togglePreviews();
  await vm.browseDirectory(1);
  assert.equal(vm.previewPool(row),false);
  vm.togglePreviews();
  feature.deactivate();
  await feature.activate(ctx);
  assert.equal(vm.previewPool(row),false);
  assert.ok(calls.every(c=>["inspect","pool-directory"].includes(c.endpoint)));
});

async function previewFixture(t) {
  const {createPoolPreviews} = await import(coversUrl);
  const previews = createPoolPreviews();
  const requests = [], results = [], elements = new Map();
  const doc = new EventTarget();
  let intersect;
  const originals = { document: global.document, IntersectionObserver: global.IntersectionObserver, fetch: global.fetch };
  global.document = doc;
  global.IntersectionObserver = class {
    constructor(callback) { intersect = callback; }
    observe(element) { elements.set(element.id, element); }
    unobserve(element) { elements.delete(element.id); }
    disconnect() { elements.clear(); }
  };
  global.fetch = (path, opts) => new Promise((resolve, reject) => {
    requests.push({path, opts, resolve, reject});
    opts.signal.addEventListener("abort", () => reject(new Error("cancelled")));
  });
  t.after(() => {
    previews.dispose();
    for (const [key, value] of Object.entries(originals)) {
      if (value === undefined) delete global[key];
      else global[key] = value;
    }
  });
  return { previews, doc, requests, results,
    watch: id => previews.watch({id}, id, (blob, error) => results.push({id,blob,error})),
    visible: (ids, isIntersecting=true) => intersect(ids.map(id => ({target:elements.get(id), isIntersecting}))),
    flush: () => new Promise(resolve => setImmediate(resolve)) };
}

test("only visible Pool cards get thumbnail requests, with two slots and no queue or original URLs", async t => {
  const {doc,requests,results,watch,visible,flush,previews} = await previewFixture(t);
  doc.hidden = true;
  const stops = [10,11,12,13].map(watch);
  visible([10,11,12,13]);
  visible([12],false);
  assert.equal(requests.length,0);
  doc.hidden = false;
  doc.dispatchEvent(new Event("visibilitychange"));
  assert.equal(requests.length,2);
  const jpeg = new Blob(["thumbnail"], {type:"image/jpeg"});
  requests[0].resolve({status:200,headers:new Headers({"Content-Type":"image/jpeg"}),blob:async()=>jpeg});
  await flush();
  assert.equal(requests.length,3);
  for (const [i, id] of [10,11,13].entries()) {
    const {path,opts}=requests[i];
    assert.equal(path,"/api/site-collection/pool-cover");
    assert.deepEqual(JSON.parse(opts.body),{pool_id:id});
    assert.equal(opts.method,"POST");
    assert.equal(opts.cache,"no-store");
    assert.equal(opts.redirect,"error");
  }
  stops[1]();
  assert.equal(requests[1].opts.signal.aborted,true);
  requests[2].resolve(new Response(null,{status:204}));
  await flush();
  assert.deepEqual(results.map(r=>[r.id,r.blob?.size,r.error]),[[10,jpeg.size,undefined],[13,undefined,undefined]]);
  stops[0]();stops[3]();
  watch(10);watch(13);
  assert.equal(results.length,4);
  assert.equal(requests.length,3);
  visible([12]);
  previews.dispose();
  await flush();
  assert.equal(requests[3].opts.signal.aborted,true);
  assert.equal(results.length,4);
});

test("preview failures are retryable and unexpected formats never become object URLs", async t => {
  const {requests,results,watch,visible,flush}=await previewFixture(t);
  for (const response of [new Response("wrong type"), new Response(null,{status:502}),
    new Response(new Blob([],{type:"image/jpeg"}))]) {
    const stop=watch(5);
    visible([5]);
    requests.at(-1).resolve(response);
    await flush();
    stop();
    assert.equal(results.at(-1).blob,null);
    assert.ok(results.at(-1).error);
  }
  assert.equal(requests.length,3);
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

test("selected IDs are sent only after confirmation and never expanded into a continuous range", async t => {
  const {vm,sent,events} = await panel(t,()=>snapshot, p=>({...snapshot, state:"running",ids:p.ids,
    start_id:405,end_id:401,done:0,total:2}));
  await vm.update();
  vm.open({kind:"pool",ids:[405,405]});
  await vm.launch();
  assert.match(vm.hint,/不重复/);
  vm.invalidateSelection("pool");
  assert.equal(vm.draft,null);
  const ids = [405,401];
  vm.open({kind:"pool",ids});
  ids.push(400);
  assert.deepEqual(sent,[]);
  await vm.launch();
  assert.deepEqual(sent,[{action:"start",root:"X:/Packages",kind:"pool",ids:[405,401]}]);
  assert.deepEqual(events,["accepted"]);
  assert.equal(vm.draft,null);
  assert.equal(vm.running,true);
});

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

test("library navigation opens a one-shot draft after a local status read only", async t => {
  const { feature, vm: site, ctx, calls } = await setup();
  feature.deactivate();
  feature.requestDownload("post", 205);
  await feature.activate(ctx);
  assert.deepEqual(site.downloadRequest, { kind: "post", number: 205 });
  assert.ok(calls.every(call => call.endpoint === "inspect"));
  const { vm, sent } = await panel(t, () => snapshot);
  vm._pendingOpen = site.downloadRequest;
  await vm.update();
  assert.equal(vm.draft.kind, "post");
  assert.equal(vm.draft.start, 205);
  vm.draft.start = "206";
  await vm.update();
  assert.equal(vm.draft.start, "206");
  feature.deactivate();
  await feature.activate(ctx);
  assert.equal(site.downloadRequest, null);
  assert.equal(sent.length, 0);
});

test("a delayed progress response preserves a selected range and a paused job needs consent", async t => {
  const { vm, sent } = await panel(t, () => ({ ...snapshot, state: "paused" }));
  vm._pendingOpen = { kind: "pool", number: null };
  await vm.update();
  assert.equal(vm.draft, null);
  vm.task = null;
  vm.open({ kind: "post", number: 1004, end_id: 1000 });
  await vm.update();
  assert.deepEqual(vm.scope, { kind: "post", start_id: 1004, end_id: 1000 });
  await vm.launch();
  assert.match(vm.hint, /替换/);
  assert.equal(sent.length, 0);
});

test("a pasted source only supplies the kind and number, never a network address", async t => {
  const { vm, sent } = await panel(t, () => snapshot, p => ({ ...snapshot, state:"running", kind:p.kind }));
  await vm.update();
  vm.open();
  for (const link of ["https://yande.re.fake/post/show/2", "https://yande.re@fake/post/show/2",
    "https://yande.re/post/show/0", "https://yande.re/pool/show/123bad", "file:///pool/show/123"]) {
    vm.draft.start = link;
    await vm.launch();
    assert.ok(vm.hint);
  }
  vm.draft.start = "https://yande.re/post/show/445566/sample?pool_id=789#tag";
  vm.readSource();
  assert.equal(vm.draft.kind, "post");
  assert.equal(vm.draft.start, "445566");
  vm.draft.start = "https://yande.re/pool/show/42";
  assert.deepEqual(vm.scope, { kind:"pool", start_id:42, end_id:42 });
  assert.equal(sent.length, 0);
  await vm.launch();
  assert.deepEqual(sent, [{ action:"start", kind:"pool", root:"X:/Packages", start_id:42, end_id:42 }]);
});
