(function (global) {
  "use strict";
  var view, nav, context = {}, active = false, serial = 0, page = 1, query = "", category = "", reality = "", subtype = "", provider = "", categorySelect, subtypeSelect;
  function node(tag, cls, value) { var n = document.createElement(tag); if (cls) n.className = cls; if (value != null) n.textContent = String(value); return n; }
  function button(label, action, disabled) { var n = node("button", "library-button", label); n.type = "button"; n.disabled = !!disabled; n.addEventListener("click", function () { if (!n.disabled) action(); }); return n; }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  function options(control, rows, value) { clear(control); rows.forEach(function (row) { var option = node("option", "", row[1]); option.value = row[0]; control.appendChild(option); }); control.value = rows.some(function (row) { return row[0] === value; }) ? value : ""; }
  function updateSubtypes() { var taxonomy = global.NimdaPeopleTaxonomy, rows = category ? taxonomy.subtypes[category] || [] : []; if (!category) Object.keys(taxonomy.subtypes).forEach(function (key) { taxonomy.subtypes[key].forEach(function (row) { if (!rows.some(function (existing) { return existing[0] === row[0]; })) rows.push(row); }); }); options(subtypeSelect, [["", "全部细分类别"]].concat(rows), subtype); subtype = subtypeSelect.value; }
  // Switching tabs detaches the view, but a server-side index read can still
  // be running. Share only that in-flight read, never a completed response.
  var pending = new Map();
  var rebuilding = null, refreshButton, rebuildButton, indexSummary, indexNote;
  function showIndexNote(message, error) {
    indexNote.className = error ? "person-library-error" : "library-meta";
    indexNote.textContent = message;
    indexNote.hidden = !message;
  }
  function confirmRebuild() {
    if (!active || rebuilding) return;
    showIndexNote("将重新读取本地全部人物、角色和组织资料，可能需要几分钟。原始资料不会改动。");
    var actions = node("div", "library-actions");
    actions.appendChild(button("开始重建", function () { if (active && !rebuilding) load(true); }));
    var cancel = button("取消", function () { showIndexNote(""); rebuildButton.focus(); });
    actions.appendChild(cancel);
    indexNote.appendChild(actions);
    cancel.focus();
  }
  function describeIndex(stats) {
    if (!stats) return "";
    var total = "索引 " + stats.total + " 项";
    if (stats.mode === "full") return total + " · 全量读取";
    if (stats.mode === "incremental") return total + " · 复用 " + stats.reused + " · 更新 " + stats.updated + " · 移除 " + stats.removed;
    return total;
  }
  async function rebuild(body) {
    pending.clear();
    refreshButton.disabled = true;
    showIndexNote("正在全量重建人物索引，可切换到其他页面。");
    var job = { key: JSON.stringify(body), request: browse(Object.assign({}, body, { rebuild_index: true })) };
    rebuilding = job;
    try {
      var data = await job.request;
      if (rebuilding !== job) return data;
      var stats = data.index_stats;
      if (!stats || stats.mode !== "full") showIndexNote("列表已刷新，服务未确认全量重建。请检查作品管理器版本。", true);
      else if (stats.persisted) showIndexNote("已全量重建 " + stats.total + " 项，下次启动可复用索引。");
      else showIndexNote(stats.warning || "索引已在内存中重建，但未保存到磁盘。", true);
      return data;
    } catch (error) {
      if (rebuilding === job) showIndexNote("全量重建失败，请检查错误后重新发起重建。", true);
      throw error;
    } finally {
      if (rebuilding === job) {
        rebuilding = null;
        refreshButton.disabled = false;
        rebuildButton.disabled = false;
      }
    }
  }
  async function browse(body) {
    var key = JSON.stringify(body);
    if (pending.has(key)) return pending.get(key);
    var request = global.NimdaPersonProfile.request("people-library/browse", body);
    pending.set(key, request);
    try {
      return await request;
    } finally {
      if (pending.get(key) === request) pending.delete(key);
    }
  }
  function refresh() {
    pending.clear();
    if (rebuilding) rebuilding.key = null;
    else showIndexNote("");
    return load();
  }
  async function load(force) {
    if (!active) return;
    var sequence = ++serial, job = rebuilding;
    var body = { query: query, category: category, reality: reality, subtype: subtype, provider: provider, page: page, page_size: 36 };
    var grid = view.querySelector(".person-library-grid"), pagination = view.querySelector(".library-pagination");
    clear(grid); clear(pagination); grid.setAttribute("aria-busy", "true");
    grid.appendChild(node("p", "library-meta", force || job ? "正在重新读取全部资料…" : "正在读取人物库…"));
    rebuildButton.disabled = true;
    try {
      var data;
      if (force) data = await rebuild(body);
      else if (job) {
        // Tab switches share the current rebuild. Apply new filters only once
        // it has completed, without starting a second scan.
        data = await job.request;
        if (!active || sequence !== serial) return;
        if (job.key !== JSON.stringify(body)) data = await browse(body);
      } else data = await browse(body);
      if (!active || sequence !== serial) return;
      clear(grid);
      var stats = data.index_stats;
      indexSummary.textContent = describeIndex(stats);
      if (stats && stats.warning) showIndexNote(stats.warning, true);
      var facets = data.facets && data.facets.categories; if (Array.isArray(facets)) options(categorySelect, [["", "全部类别"]].concat(facets.map(function (row) { return [row.value, row.label + "（" + row.count + "）"]; })), category);
      (data.items || []).forEach(function (person) { var card = button("", function () { global.NimdaPersonProfile.open({ personId: person.id, preference: "chinese", trigger: card }); }); card.className = "person-library-card"; card.setAttribute("data-ui-custom", ""); card.appendChild(global.NimdaPeoplePanel.portrait(person, "chinese")); var info = node("div"), name = global.NimdaPeoplePanel.entityDisplay(person, "chinese"), summary = global.NimdaPeoplePanel.summaryDisplay(person, "chinese"); var title = node("strong", "", name.text); title.title = name.tooltip; info.appendChild(title); info.appendChild(node("p", "library-meta", [global.NimdaPeopleTaxonomy.label(person), (person.career || []).join(" / ")].filter(Boolean).join(" · "))); if (summary.text) info.appendChild(node("p", "person-library-excerpt", summary.text)); card.appendChild(info); grid.appendChild(card); });
      if (!(data.items || []).length) grid.appendChild(node("p", "library-meta", "没有符合条件的资料。")); var pages = Math.max(1, Math.ceil(data.total / 36)); pagination.appendChild(button("上一页", function () { page -= 1; load(); }, page <= 1)); pagination.appendChild(node("span", "library-meta", page + " / " + pages + " · " + data.total + " 项")); pagination.appendChild(button("下一页", function () { page += 1; load(); }, page >= pages));
    } catch (error) { if (active && sequence === serial) { clear(grid); indexSummary.textContent = ""; grid.appendChild(node("p", "person-library-error", error.message)); grid.appendChild(button("重试", refresh)); if (context.setStatus) context.setStatus(error.message, true); } }
    finally { if (active && sequence === serial) { grid.setAttribute("aria-busy", "false"); rebuildButton.disabled = false; } }
  }
  function mount(next) {
    context = next || context; if (view) return; var tabs = document.querySelector(".app-tabs"), shell = document.querySelector(".app-shell") || document.body;
    nav = node("button", "app-tab", "人物与组织"); nav.id = "tab-people-catalog"; nav.type = "button"; nav.setAttribute("role", "tab"); if (tabs) tabs.appendChild(nav);
    view = node("main", "person-library-view"); view.id = "people-catalog-view"; view.hidden = true;
    var header = node("header", "library-header"), actions = node("div", "library-actions");
    header.appendChild(node("h1", "", "人物与组织"));
    indexSummary = node("span", "library-meta");
    refreshButton = button("刷新本地列表", refresh);
    refreshButton.title = "按文件变化增量更新人物索引";
    rebuildButton = button("全量重建索引", confirmRebuild);
    rebuildButton.title = "忽略已有索引，重新读取所有本地人物资料";
    actions.appendChild(indexSummary);
    actions.appendChild(refreshButton);
    actions.appendChild(rebuildButton);
    header.appendChild(actions);
    view.appendChild(header);
    indexNote = node("div", "library-meta");
    indexNote.setAttribute("role", "status");
    indexNote.hidden = true;
    view.appendChild(indexNote);
    var form = node("form", "person-library-filters"), search = node("input"); search.type = "search"; search.value = query; search.placeholder = "搜索各语言姓名或别名"; search.setAttribute("aria-label", "搜索人物"); form.appendChild(search);
    function select(label, rows, value, change) { var s = node("select"); s.setAttribute("aria-label", label); options(s, rows, value); s.addEventListener("change", function () { change(s.value); query = search.value.trim(); page = 1; load(); }); form.appendChild(s); return s; }
    var taxonomy = global.NimdaPeopleTaxonomy;
    categorySelect = select("实体类别", [["", "全部类别"]].concat(taxonomy.categories), category, function (value) { category = value; updateSubtypes(); });
    select("现实性", [["", "全部现实性"]].concat(taxonomy.realities), reality, function (value) { reality = value; });
    subtypeSelect = select("细分类别", [["", "全部细分类别"]], subtype, function (value) { subtype = value; }); updateSubtypes();
    select("人物来源", [["", "全部来源"], ["bangumi", "Bangumi"], ["tmdb", "TMDB"], ["wikipedia", "中文维基百科"], ["douban", "豆瓣（历史资料）"]], provider, function (value) { provider = value; }); var submit = node("button", "library-button", "搜索"); submit.type = "submit"; form.appendChild(submit); form.addEventListener("submit", function (e) { e.preventDefault(); query = search.value.trim(); page = 1; load(); }); view.appendChild(form); view.appendChild(node("div", "person-library-grid")); var pagination = node("nav", "library-pagination"); pagination.setAttribute("aria-label", "资料分页"); view.appendChild(pagination); shell.appendChild(view); document.addEventListener("nimda-people-changed", refresh);
  }
  global.NimdaCommon.ensureFeatureRegistry(global).register({
    id: "people-catalog", label: "人物与组织", tabId: "tab-people-catalog", viewId: "people-catalog-view", order: 6,
    init: mount,
    activate: function (next) { mount(next); active = true; load(); },
    deactivate: function () { active = false; serial += 1; },
    dispose: function () {
      active = false;
      serial += 1;
      pending.clear();
      rebuilding = null;
      document.removeEventListener("nimda-people-changed", refresh);
      if (view) view.remove();
      if (nav) nav.remove();
      view = nav = null;
    },
    refreshAfterConfig: function (next) { context = next || context; refresh(); },
  });
})(window);
