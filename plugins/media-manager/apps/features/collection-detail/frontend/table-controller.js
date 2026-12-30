(function () {
  "use strict";

  function createTableController(context) {
    if (!context || !context.featureHost || typeof context.fetchJson !== "function" || typeof context.setStatus !== "function") {
      throw new Error("Collection table requires featureHost, fetchJson and setStatus context");
    }
    var mounted = false;
    var disposed = false;
    var persistentListeners = [];

    function listen(target, type, callback, options) {
      target.addEventListener(type, callback, options);
      if (type !== "pointermove" && type !== "pointerup") {
        persistentListeners.push(function () { target.removeEventListener(type, callback, options); });
      }
    }

  const $file = document.getElementById("yaml-file");
  const $meta = document.getElementById("file-meta");
  const $yamlPickPanel = document.getElementById("yaml-pick-panel");
  const $yamlPickList = document.getElementById("yaml-pick-list");
  const $yamlPickCount = document.getElementById("yaml-pick-count");
  const $btnYamlPickAll = document.getElementById("btn-yaml-pick-all");
  const $btnYamlPickNone = document.getElementById("btn-yaml-pick-none");
  const $btnYamlPickLoad = document.getElementById("btn-yaml-pick-load");
  /** 当前文件选择器中解析得到的 File[]（与 #yaml-pick-list 勾选项对齐） */
  var yamlPickFiles = [];
  const $view = document.getElementById("viewport");
  const $btnDefault = document.getElementById("btn-load-default");
  const $chkEdit = document.getElementById("chk-sheet-edit");
  const $btnSaveYaml = document.getElementById("btn-sheet-save");
  const $btnAddRow = document.getElementById("btn-sheet-add-row");
  const $dbCatalogAnchor = document.querySelector(".db-catalog-anchor");
  const $dbCatalogPopover = document.getElementById("db-catalog-popover");
  const $dbCatalogList = document.getElementById("db-catalog-list");
  const $dbCatalogTotal = document.getElementById("db-catalog-total");
  const $btnDbCatalogAll = document.getElementById("btn-db-catalog-all");
  const $btnDbCatalogNone = document.getElementById("btn-db-catalog-none");
  const $selDbCatalogLoadMode = document.getElementById("db-catalog-load-mode");
  const $btnDbCatalogRun = document.getElementById("btn-db-catalog-run");

  /** GET /api/config 返回的 catalog_yaml_relpaths 副本（与后端规范化 key 一致） */
  var lastCatalogYamlRels = [];
  /** 最近一次 GET /api/config 的完整结果；用于未打开数据时判断能否新增到 DB */
  var lastServerConfig = null;
  /** 最近一次成功 POST /api/browse/catalog 的路径列表；本地上传或 GET 整库后为 null · 保存后据此刷新同一子集或整库 */
  var lastDbCatalogLoadedPaths = null;
  const LS_KEY_LAST_DB_CATALOG_LOAD = "nimda.collectionDetail.lastDbCatalogLoad.v2";
  let scope = null;
  let scopeOrder = null;
  let stale = false;
  let localPreview = false;
  let visible = false;
  let lastQuerySort = "";
  const dirtyRows = new Set();
  let columnObserver;
  let currentLoad = null;

  let dbCatalogPopoverDismissBound = false;

  function syncDbCatalogLoadBtnAria(open) {
    if ($btnDefault)
      $btnDefault.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function closeDbCatalogPopover() {
    if (!$dbCatalogPopover || $dbCatalogPopover.hidden) return;
    $dbCatalogPopover.hidden = true;
    syncDbCatalogLoadBtnAria(false);
  }

  function openDbCatalogPopover() {
    if (!$dbCatalogPopover || !$btnDefault || $btnDefault.disabled) return;
    renderDbCatalogList();
    $dbCatalogPopover.hidden = false;
    syncDbCatalogLoadBtnAria(true);
  }

  /** 「加载DB数据」按钮：切换打开/收起数据浮层；打开前先刷新配置列表 */
  async function toggleDbYearbookPopoverFromPrimaryBtn() {
    await context.library.reload();
    if (!$btnDefault || $btnDefault.disabled) {
      setStatus("无法加载数据列表。", true);
      return;
    }
    if (!$dbCatalogPopover) return;
    if ($dbCatalogPopover.hidden) {
      openDbCatalogPopover();
      if (!lastCatalogYamlRels.length) {
        setStatus("数据列表为空。", true);
      } else {
        setStatus("共 " + lastCatalogYamlRels.length + " 个文件。", false);
      }
    } else {
      closeDbCatalogPopover();
    }
  }

  function bindDbCatalogPopoverDismissOnce() {
    if (dbCatalogPopoverDismissBound) return;
    dbCatalogPopoverDismissBound = true;
    listen(document, "click", function (ev) {
      if (!$dbCatalogPopover || $dbCatalogPopover.hidden) return;
      if ($dbCatalogAnchor && $dbCatalogAnchor.contains(ev.target)) return;
      closeDbCatalogPopover();
    });
    listen(document, "keydown", function (evk) {
      if (evk.key !== "Escape") return;
      closeDbCatalogPopover();
    });
  }

  /** 与 #chk-sheet-edit 勾选一致；在每轮表格渲染开始时同步 */
  let sheetEditMode = false;

  /** 便于切换编辑模式后重绘表格而不必重新上传 */
  let lastBrowsePayload = null;
  let albumRowsDirty = false;
  // Album filter values stay independent of the language and the editable video enums.
  const albumLabels = {
    "album:Album": ["Album", "图集"], "album:Singles": ["Singles", "散图"],
    "album:Archived": ["Archived", "已归档"], "album:Unidentified": ["Pending review", "待核实"],
    "album:Conflict": ["Conflict", "有冲突"], "album:Incomplete": ["Incomplete", "不完整"],
    "album:External": ["External", "外部同步"], "album:Collected": ["Collected", "已收集"],
    "album:Missing": ["Missing", "待收集"],
  };
  let albumChinese = false;

  function albumType(row) {
    return row.archive_state === "Loose" ? "album:Singles" : "album:Album";
  }

  function albumState(row) {
    const key = "album:" + row.archive_state;
    return albumLabels[key] ? key : (row.variant_count ? "album:Collected" : "album:Missing");
  }

  function albumDescription(row) {
    return (albumChinese && row.album_collection_summary_zh) || row.album_collection_summary ||
      (row.album_formats || []).join(" + ") || row.album_format || "—";
  }

  function albumIssue(row) {
    return /^\d+$/.test(row.issue) ? "#" + row.issue : row.issue;
  }

  function compareAlbumDates(a, b) {
    var first = collectionDateSortKey(a.date && a.date.start) || "99999999";
    var second = collectionDateSortKey(b.date && b.date.start) || "99999999";
    return first.localeCompare(second) || (a.issue || "").localeCompare(b.issue || "", "zh-CN", { numeric: true }) ||
      (a.album_post_range || "").localeCompare(b.album_post_range || "", undefined, { numeric: true });
  }

  // The DB sheet contains album projections alongside editable work records.
  // Never put a projection in profile_groups: that is the video YAML write set.
  function onAlbumsChanged(rows) {
    if (disposed) return;
    if (!Array.isArray(rows)) throw new Error("缺少更新后的图集摘要，请重新加载 DB 数据。");
    if (isAlbumScope()) {
      scope.rows = rows;
      albumRowsDirty = true;
    }
    if (!lastBrowsePayload || !Array.isArray(lastBrowsePayload.album_rows)) return;
    lastBrowsePayload.album_rows = rows;
    delete lastBrowsePayload.album_error;
    albumRowsDirty = true;
    // A changed title or release date can move the album across search
    // results. Recompute the same query without reloading editable drafts.
    if (visible && !isAlbumScope() && !localPreview) scope?.onSaved?.();
  }

  function syncAlbumRows() {
    const languageChanged = albumChinese !== (context.albumLanguage?.() === "zh");
    if ((albumRowsDirty || languageChanged) && (lastBrowsePayload || isAlbumScope()) && !browseLoading && !browseSaving) {
      renderCurrentSheet();
    }
  }

  const FMT = "press_format";
  const GRP = "press_group";
  // Keep the existing key for column widths and filters across upgrades.
  const SHEET_PRESS_AGG_SORT_KEY = "press_fmt_agg";
  const LS_KEY_SHEET_COL_WIDTHS = "nimda.collectionDetail.sheetColWidths.v3";
  var sheetManualColWidths = loadSheetManualColWidths();
  var sheetColumnResizeBound = false;
  var sheetColumnFitRaf = 0;
  var sheetMeasureEl = null;

  /** 表格列排序：null 表示按数据文件 + 文件内 index_in_file；同一列再次点击切换升序/降序 */
  let sheetSortKey = null;
  let sheetSortDir = 1;
  let newSheetRowSequence = 0;
  let sheetSortEventsBound = false;
  /** 筛选下拉：表格外点击关闭（仅绑定一次） */
  let sheetFilterPopoversBound = false;

  /** 每个「整页会话」唯一，写入筛选 input 的 name，避免浏览器刷新后恢复上一会话的输入 */
  const SHEET_FILTER_NAME_PREFIX =
    "_jp_tv_sf_" + Date.now() + "_" + Math.random().toString(36).slice(2, 11);

  /** 各列筛选框当前文本（仅本次打开页面；不写入 localStorage） */
  let persistedSheetFilters = Object.create(null);
  let sheetFilterListenersBound = false;
  /** 视频汇总保留原有压制格式的排序。 */
  let sheetRenderFmColsRef = [];
  let sheetEditActionsBound = false;
  let sheetInlineEditBound = false;
  let sheetAddRowBound = false;
  let deletedSheetRows = Object.create(null);

  function nzForSort(s) {
    var t = String(s == null ? "" : s).trim();
    if (!t || t === "—") return "";
    return t;
  }

  /** 筛选：不区分大小写的子串匹配 */
  function filterHaystackPiece(s) {
    return String(s == null ? "" : s).trim().toLowerCase();
  }

  /** Display-only conversion: preserve partial/unknown dates; validation belongs to the API. */
  function compactCollectionDate(value) {
    return String(value == null ? "" : value).trim().replace(
      /^([0-9Xx?]{4})-([0-9Xx?]{2})-([0-9Xx?]{2})$/, "$1$2$3",
    );
  }

  function displayCollectionDate(value) {
    return compactCollectionDate(value).replace(
      /^([0-9Xx?]{4})([0-9Xx?]{2})([0-9Xx?]{2})$/, "$1-$2-$3",
    );
  }

  function collectionDateFilterHaystack(value) {
    return filterHaystackPiece(displayCollectionDate(value) + " " + compactCollectionDate(value).replace(/[-./]/g, ""));
  }

  function collectionDateSortKey(value) {
    const raw = nzForSort(compactCollectionDate(value));
    const date = /^(\d{4})(?:[-./]?(\d{2})(?:[-./]?(\d{2}))?)?$/.exec(raw);
    return date ? date[1] + (date[2] || "00") + (date[3] || "00") : raw;
  }

  /** 配置里 enum[] 每项 → slug 字符串 */
  function rawEnumOptSlug(entry) {
    if (entry == null) return "";
    if (typeof entry === "object" && !Array.isArray(entry)) {
      if (entry.value != null && String(entry.value).trim() !== "") {
        return String(entry.value).trim();
      }
      return "";
    }
    return String(entry).trim();
  }

  /**
   * 用于筛选下拉的枚举项（若无配置则返回 null → 降级为文本框）。
   * @returns {Array<{value: string, label: string}>}|null
   */
  function enumFilterTuples(enumKey) {
    var opts = browseEnumOptions[enumKey];
    var albums = lastBrowsePayload && lastBrowsePayload.album_rows;
    if (Array.isArray(albums) && albums.length) {
      // Supplement filter choices only. Do not change editable YAML enums.
      if (enumKey === "domain" || enumKey === "release_type" || enumKey === "markers") {
        const rows = (lastBrowsePayload.profile_groups || []).flatMap(group => group.rows || []);
        const found = rows.flatMap(row => row[enumKey] || []);
        const added = enumKey === "domain" ? ["image"] : albums.map(enumKey === "markers" ? albumState : albumType);
        opts = (opts || []).concat(Array.from(new Set(found.concat(added))));
      }
    }
    if (!opts || !Array.isArray(opts) || !opts.length) return null;
    var tuples = [];
    var seen = Object.create(null);
    var qi;
    for (qi = 0; qi < opts.length; qi++) {
      var vv = rawEnumOptSlug(opts[qi]);
      if (!vv || seen[vv]) continue;
      seen[vv] = true;
      var disp = browseEnumDisplay(enumKey, vv);
      if (disp === "—") disp = vv;
      tuples.push({ value: vv, label: disp });
    }
    return tuples.length ? tuples : null;
  }

  function rowSlugSetIntersects(selectedSlugs, rowSlugList) {
    if (!selectedSlugs || !selectedSlugs.length) return false;
    var rk = Object.create(null);
    var ix;
    for (ix = 0; ix < rowSlugList.length; ix++) {
      rk[rowSlugList[ix]] = true;
    }
    var j;
    for (j = 0; j < selectedSlugs.length; j++) {
      var kk = filterHaystackPiece(selectedSlugs[j]);
      if (kk && rk[kk]) return true;
    }
    return false;
  }
  function packSortComparable(pack, key) {
    const r = pack.row;
    const d = r.date || {};
    switch (key) {
      case "domain":
        return (
          nzForSort(browseEnumDisplay("domain", r.domain)) ||
          nzForSort(r.domain)
        ).toLowerCase();
      case "release_type":
        return (
          nzForSort(browseEnumDisplay("release_type", r.release_type)) ||
          nzForSort(r.release_type)
        ).toLowerCase();
      case "date_start":
        return collectionDateSortKey(d.start);
      case "date_end":
        return collectionDateSortKey(d.end);
      case "country":
        return (
          nzForSort(browseEnumDisplay("country", r.country)) ||
          nzForSort(r.country)
        ).toLowerCase();
      case "name":
        return nzForSort(r.name || "").toLowerCase();
      case "markers": {
        const m = Array.isArray(r.markers) ? r.markers : [];
        const bits = [];
        let j;
        for (j = 0; j < m.length; j++) {
          const mv = typeof m[j] === "string" ? m[j].trim() : "";
          if (!mv) continue;
          bits.push((browseEnumDisplay("markers", mv) || mv).toLowerCase());
        }
        return bits.join("\u0001");
      }
      case SHEET_PRESS_AGG_SORT_KEY:
        if (pack.album) return albumDescription(r);
        return sortComparableAllPressFormats(r, sheetRenderFmColsRef);
      default:
        return "";
    }
  }

  function isUnsavedNewRow(row) {
    return !!(row && row._isNew && !row._persistedPendingRefresh);
  }

  /** 草稿先按新增顺序置顶；普通行再使用当前列的排序规则。 */
  function compareFlatPack(a, b) {
    var aDraft = isUnsavedNewRow(a.row);
    var bDraft = isUnsavedNewRow(b.row);
    if (aDraft !== bDraft) return aDraft ? -1 : 1;
    if (aDraft) return (Number(b.row._newRowOrder) || 0) - (Number(a.row._newRowOrder) || 0);
    if (!sheetSortKey) {
      if (a.libraryRank != null && b.libraryRank != null) return a.libraryRank - b.libraryRank;
      if (!!a.album !== !!b.album) return a.album ? 1 : -1;
      if (a.album) return a.row.name.localeCompare(b.row.name, "zh-CN", { numeric: true }) || compareAlbumDates(a.row, b.row);
      var rya = nzForSort(String(a.row.yaml_source_rel || "")).toLowerCase();
      var ryb = nzForSort(String(b.row.yaml_source_rel || "")).toLowerCase();
      var lrRel = rya.localeCompare(ryb, undefined, {
        numeric: true,
        sensitivity: "base",
      });
      if (lrRel !== 0) return lrRel;
      return (
        (a.row.index_in_file || 0) - (b.row.index_in_file || 0)
      );
    }
    const key = sheetSortKey;
    const va = packSortComparable(a, key);
    const vb = packSortComparable(b, key);
    const sa = nzForSort(String(va));
    const sb = nzForSort(String(vb));
    var ea = !sa;
    var eb = !sb;
    if (ea && eb) return 0;
    if (ea) return 1 * sheetSortDir;
    if (eb) return -1 * sheetSortDir;
    if (key === "name" && sa === sb && a.album && b.album) return compareAlbumDates(a.row, b.row) * sheetSortDir;
    return (
      String(sa).localeCompare(String(sb), undefined, {
        numeric: true,
        sensitivity: "base",
      }) * sheetSortDir
    );
  }

  function filterSafeControlName(sortKey) {
    return (
      SHEET_FILTER_NAME_PREFIX +
      "_" +
      String(sortKey).replace(/[^a-zA-Z0-9_.-]/g, "_")
    );
  }

  function filterPopoverIdForSortKey(sortKey) {
    return filterSafeControlName(sortKey) + "_pop";
  }

  function persistedFilterLooksActive(sortKey, isEnum) {
    var pk = persistedSheetFilters[sortKey];
    if (pk == null || String(pk).trim() === "") return false;
    if (isEnum) {
      try {
        var a = JSON.parse(pk);
        return Array.isArray(a) && a.length > 0;
      } catch (e_pf) {
        return false;
      }
    }
    return true;
  }

  function loadSheetManualColWidths() {
    try {
      var raw = window.NimdaCommon.readPreference(LS_KEY_SHEET_COL_WIDTHS);
      var parsed = raw ? JSON.parse(raw) : {};
      var out = Object.create(null);
      if (parsed && typeof parsed === "object") {
        Object.keys(parsed).forEach(function (k) {
          var n = Number(parsed[k]);
          if (Number.isFinite(n) && n >= 36 && n <= 1200) out[k] = n;
        });
      }
      return out;
    } catch (e) {
      return Object.create(null);
    }
  }

  function saveSheetManualColWidths() {
    try {
      window.NimdaCommon.writePreference(
        LS_KEY_SHEET_COL_WIDTHS,
        JSON.stringify(sheetManualColWidths || {}),
      );
    } catch (e) {}
  }

  const SHEET_COLUMN_KEYS = [
    "domain", "release_type", "date_start", "date_end", "country", "name", "markers", SHEET_PRESS_AGG_SORT_KEY,
  ];

  function sheetColumns() {
    return isAlbumScope() ? SHEET_COLUMN_KEYS.filter(key => key !== "date_end" && key !== "country") : SHEET_COLUMN_KEYS;
  }

  function renderSheetColGroup() {
    var keys = sheetColumns();
    var h = "<colgroup>";
    var i;
    for (i = 0; i < keys.length; i++) {
      h += '<col data-col-key="' + esc(keys[i]) + '" />';
    }
    return h + "</colgroup>";
  }

  function sheetColumnHardMin(key) {
    if (key === SHEET_PRESS_AGG_SORT_KEY) return 150;
    if (key === "name") return 146;
    if (key === "markers" || key === "release_type") return 104;
    if (key === "date_start" || key === "date_end") return 100;
    if (key === "domain" || key === "country") return 80;
    return 48;
  }

  function sheetHeaderNeedCap(key) {
    if (key === "release_type" || key === "markers") return 110;
    if (key === "date_start" || key === "date_end") return 108;
    if (key === "domain" || key === "country") return 84;
    if (key === "name") return 92;
    if (key === SHEET_PRESS_AGG_SORT_KEY) return 150;
    return 92;
  }

  function sheetTableAvailableWidth(table) {
    if (!table) return 0;
    var wrap = table.closest(".sheet-wrap");
    var rect = wrap ? wrap.getBoundingClientRect() : table.getBoundingClientRect();
    var left = rect && Number.isFinite(rect.left) ? Math.max(0, rect.left) : 0;
    var viewport = Math.max(320, document.documentElement.clientWidth || window.innerWidth || 0);
    return Math.max(320, Math.min(wrap?.clientWidth || viewport, Math.floor(viewport - left - 12)));
  }

  function sheetVisibleRows(table) {
    return arrSlice.call(table.querySelectorAll("tbody tr.sheet-row")).filter(function (tr) {
      return tr.style.display !== "none";
    });
  }

  function sheetCellsForColumn(table, key, rows) {
    var out = [];
    var ths = arrSlice.call(table.querySelectorAll('thead th[data-col-key]'));
    var i;
    for (i = 0; i < ths.length; i++) {
      if (ths[i].getAttribute("data-col-key") === key) out.push(ths[i]);
    }
    for (i = 0; i < rows.length; i++) {
      var cells = rows[i].cells || [];
      var j;
      for (j = 0; j < cells.length; j++) {
        if (cells[j].getAttribute("data-col-key") === key) {
          out.push(cells[j]);
          break;
        }
      }
    }
    return out;
  }

  function sheetCellInlineExtra(cell) {
    if (!cell) return 0;
    var cs = window.getComputedStyle(cell);
    function px(name) {
      var n = parseFloat(cs.getPropertyValue(name));
      return Number.isFinite(n) ? n : 0;
    }
    return px("padding-left") + px("padding-right") + px("border-left-width") + px("border-right-width") + 2;
  }

  function sheetMeasureTextNeed(cell, text, preserveSpaces) {
    var raw =
      text == null
        ? ""
        : preserveSpaces
          ? String(text).replace(/[\r\n\t]/g, " ")
          : String(text).replace(/\s+/g, " ").trim();
    if (!String(raw).trim()) return 0;
    if (!sheetMeasureEl) {
      sheetMeasureEl = document.createElement("span");
      sheetMeasureEl.style.position = "fixed";
      sheetMeasureEl.style.left = "-10000px";
      sheetMeasureEl.style.top = "-10000px";
      sheetMeasureEl.style.visibility = "hidden";
      sheetMeasureEl.style.whiteSpace = "pre";
      sheetMeasureEl.style.pointerEvents = "none";
      document.body.appendChild(sheetMeasureEl);
    }
    var cs = window.getComputedStyle(cell);
    sheetMeasureEl.style.font = cs.font;
    sheetMeasureEl.style.letterSpacing = cs.letterSpacing;
    sheetMeasureEl.textContent = raw;
    return Math.ceil(sheetMeasureEl.getBoundingClientRect().width + sheetCellInlineExtra(cell));
  }

  function sheetIsVisibleElement(el) {
    if (!el || el.nodeType !== 1) return false;
    var cs = window.getComputedStyle(el);
    return cs.display !== "none" && cs.visibility !== "hidden";
  }

  function sheetCssGap(el) {
    if (!el) return 0;
    var cs = window.getComputedStyle(el);
    var raw = cs.columnGap || cs.gap || "0";
    var n = Number(String(raw).replace("px", ""));
    return Number.isFinite(n) ? n : 0;
  }

  function sheetHeaderContentNeed(th) {
    if (!th) return 0;
    var inner = th.querySelector(".sheet-th-combo-inner");
    if (!inner) {
      return sheetMeasureTextNeed(th, th.innerText || th.textContent || "");
    }
    var gap = sheetCssGap(inner);
    var kids = arrSlice.call(inner.children || []);
    var total = sheetCellInlineExtra(th);
    var visibleKids = 0;
    var i;
    for (i = 0; i < kids.length; i++) {
      var child = kids[i];
      if (!sheetIsVisibleElement(child)) continue;
      var txt =
        child.innerText ||
        child.textContent ||
        child.getAttribute("aria-label") ||
        "";
      var part = sheetMeasureTextNeed(child, txt);
      if (!part) part = Math.ceil(child.scrollWidth || 0);
      if (part <= 0) continue;
      if (visibleKids) total += gap;
      total += part;
      visibleKids++;
    }
    return Math.ceil(total + 6);
  }

  function sheetLabelTextForCell(cell, key) {
    if (!cell) return "";
    if (key === "name") {
      return cell.getAttribute("title") || cell.innerText || cell.textContent || "";
    }
    var plain = cell.querySelector(
      ".sheet-plain-scalar, .sheet-plain-val, .cell-empty",
    );
    return plain ? plain.textContent || "" : cell.innerText || cell.textContent || "";
  }

  function sheetTagChildLabel(child) {
    if (!child) return "";
    var label = child.querySelector(
      ".pill-agg-fmt-gp, .enum-plain, .sheet-plain-val",
    );
    return label ? label.textContent || "" : child.innerText || child.textContent || "";
  }

  function sheetTagRowContentNeed(cell) {
    var row = cell ? cell.querySelector(".tag-row") : null;
    if (!row) return 0;
    var gap = sheetCssGap(row);
    var kids = arrSlice.call(row.children || []);
    var total = sheetCellInlineExtra(cell);
    var visibleKids = 0;
    var i;
    for (i = 0; i < kids.length; i++) {
      var child = kids[i];
      if (!sheetIsVisibleElement(child)) continue;
      var label = sheetTagChildLabel(child);
      var preserve = !!(
        child.classList &&
        (child.classList.contains("pill-equal-pre") ||
          child.querySelector(".pill-equal-pre"))
      );
      var part = Math.ceil(child.getBoundingClientRect().width || 0);
      if (!part) part = sheetMeasureTextNeed(child, label, preserve);
      if (!part && child.tagName && String(child.tagName).toLowerCase() === "button") {
        part = Math.ceil(child.getBoundingClientRect().width || child.scrollWidth || 0);
      }
      if (part <= 0) continue;
      if (visibleKids) total += gap;
      total += part;
      visibleKids++;
    }
    return Math.ceil(total + 2);
  }

  function sheetPressAggregateContentNeed(cell) {
    var album = cell && cell.querySelector(".sheet-album-summary");
    if (album) return Math.min(320, sheetMeasureTextNeed(cell, album.textContent));
    var row = cell ? cell.querySelector(".tag-row-press-agg") : null;
    if (!row) return 0;
    var gap = sheetCssGap(row);
    var kids = arrSlice.call(row.children || []);
    var total = sheetCellInlineExtra(cell);
    var visibleKids = 0;
    var i;
    for (i = 0; i < kids.length; i++) {
      var child = kids[i];
      if (!sheetIsVisibleElement(child)) continue;
      var part = 0;
      if (child.classList && child.classList.contains("pill-press-agg")) {
        part = Math.ceil(child.getBoundingClientRect().width || 0);
        var labelNode = child.querySelector(".pill-agg-fmt-gp");
        if (!part) {
          part = sheetMeasureTextNeed(
            child,
            labelNode ? labelNode.textContent || "" : child.textContent || "",
            true,
          );
        }
      } else {
        part = Math.ceil(Math.max(child.scrollWidth || 0, child.getBoundingClientRect().width || 0));
      }
      if (part <= 0) continue;
      if (visibleKids) total += gap;
      total += part;
      visibleKids++;
    }
    return Math.ceil(total + 2);
  }

  function sheetColumnContentNeed(table, key, rows) {
    var cells = sheetCellsForColumn(table, key, rows);
    var maxNeed = sheetColumnHardMin(key);
    var i;
    for (i = 0; i < cells.length; i++) {
      var cell = cells[i];
      if (
        key === SHEET_PRESS_AGG_SORT_KEY &&
        cell.tagName &&
        String(cell.tagName).toLowerCase() === "th"
      ) {
        continue;
      }
      var need = 0;
      var tagName = cell.tagName ? String(cell.tagName).toLowerCase() : "";
      if (tagName === "th") {
        need = Math.min(sheetHeaderContentNeed(cell), sheetHeaderNeedCap(key));
      } else if (cell.classList && cell.classList.contains("cell-press-aggregate")) {
        need = sheetPressAggregateContentNeed(cell);
      } else if (cell.querySelector && cell.querySelector(".tag-row")) {
        need = sheetTagRowContentNeed(cell);
      } else {
        var textNeed = sheetMeasureTextNeed(
          cell,
          sheetLabelTextForCell(cell, key),
          key === "name",
        );
        if (textNeed) need = textNeed;
        // The shared folder name alone is often shorter than the source and post range.
        if (key === "name" && cell.parentElement?.classList.contains("sheet-album-row")) {
          const credit = cell.querySelector(".sheet-album-credit");
          if (credit) need = Math.max(need, Math.min(280, sheetMeasureTextNeed(cell, credit.textContent)));
        }
      }
      maxNeed = Math.max(maxNeed, need + 2);
    }
    return maxNeed;
  }

  function applySheetColumnWidths(table, cols) {
    var total = 0;
    var colNodes = arrSlice.call(table.querySelectorAll("col[data-col-key]"));
    var i;
    for (i = 0; i < cols.length; i++) {
      var w = Math.max(sheetColumnHardMin(cols[i].key), Math.round(cols[i].width || 0));
      cols[i].width = w;
      total += w;
      var c;
      for (c = 0; c < colNodes.length; c++) {
        if (colNodes[c].getAttribute("data-col-key") === cols[i].key) {
          colNodes[c].style.width = w + "px";
          break;
        }
      }
    }
    table.classList.add("sheet-cols-managed");
    table.style.width = total + "px";
    table.style.minWidth = total + "px";
  }

  function shrinkSheetColumns(cols, shrinkNeeded, allowManual, useHardMin) {
    var guard = 0;
    while (shrinkNeeded > 0.5 && guard < 80) {
      guard++;
      var candidates = cols
        .filter(function (c) {
          if (c.key === SHEET_PRESS_AGG_SORT_KEY && !useHardMin) return false;
          if (!allowManual && c.manual) return false;
          var floor = useHardMin ? c.hardMin : Math.min(c.fitNeed, c.width);
          return c.width - floor > 0.5;
        })
        .sort(function (a, b) {
          var af = useHardMin ? a.hardMin : Math.min(a.fitNeed, a.width);
          var bf = useHardMin ? b.hardMin : Math.min(b.fitNeed, b.width);
          return b.width - bf - (a.width - af);
        });
      if (!candidates.length) break;
      var top = candidates[0];
      var floorTop = useHardMin ? top.hardMin : Math.min(top.fitNeed, top.width);
      var take = Math.min(shrinkNeeded, Math.max(0, top.width - floorTop));
      top.width -= take;
      shrinkNeeded -= take;
    }
    return shrinkNeeded;
  }

  function fitSheetColumnsNow() {
    if (!$view) return;
    var table = $view.querySelector("table.sheet");
    if (!table) return;
    var colNodes = arrSlice.call(table.querySelectorAll("col[data-col-key]"));
    if (!colNodes.length) return;
    table.classList.remove("sheet-cols-managed");
    table.style.width = "";
    table.style.minWidth = "";
    var clearI;
    for (clearI = 0; clearI < colNodes.length; clearI++) {
      colNodes[clearI].style.width = "";
    }
    // Measuring text forces layout. Sample across large catalogs; longer
    // values outside the sample can still wrap or be expanded manually.
    const visibleRows = sheetVisibleRows(table);
    const sample = visibleRows.length <= 96 ? visibleRows :
      Array.from({ length: 96 }, (_, i) => visibleRows[Math.floor(i * (visibleRows.length - 1) / 95)]);
    var cols = colNodes.map(function (col) {
      var key = col.getAttribute("data-col-key") || "";
      var th = table.querySelector('thead th[data-col-key="' + key.replace(/"/g, '\\"') + '"]');
      var measured = th ? sheetHeaderContentNeed(th) : 0;
      var fitNeed = sheetColumnContentNeed(table, key, sample);
      var hardMin = sheetColumnHardMin(key);
      var manual = Object.prototype.hasOwnProperty.call(sheetManualColWidths, key);
      var width = manual ? Number(sheetManualColWidths[key]) : Math.max(measured, fitNeed, hardMin);
      return {
        key: key,
        width: Math.max(hardMin, width),
        fitNeed: Math.max(hardMin, fitNeed),
        hardMin: hardMin,
        manual: manual,
      };
    });
    var total = cols.reduce(function (acc, c) { return acc + c.width; }, 0);
    var available = sheetTableAvailableWidth(table);
    var overflow = Math.max(0, total - available);
    overflow = shrinkSheetColumns(cols, overflow, false, false);
    if (overflow > 0) shrinkSheetColumns(cols, overflow, false, true);
    if (available > total) {
      const name = cols.find(col => col.key === "name");
      if (name && !name.manual) name.width += available - total;
    }
    applySheetColumnWidths(table, cols);
  }

  function scheduleSheetColumnFit() {
    if (sheetColumnFitRaf) return;
    sheetColumnFitRaf = requestAnimationFrame(function () {
      sheetColumnFitRaf = 0;
      fitSheetColumnsNow();
      repositionOpenSheetFilterPopover();
    });
  }

  function bindSheetColumnResizeOnce() {
    if (sheetColumnResizeBound || !$view) return;
    sheetColumnResizeBound = true;
    listen(window, "resize", scheduleSheetColumnFit);
    if (typeof ResizeObserver === "function") {
      let width = 0;
      columnObserver = new ResizeObserver(([entry]) => {
        if (entry.contentRect.width === width) return;
        width = entry.contentRect.width;
        if (width > 0 && !disposed) scheduleSheetColumnFit();
      });
      columnObserver.observe($view);
    }
    listen($view, "dblclick", function (ev) {
      var handle = ev.target && ev.target.closest ? ev.target.closest(".sheet-col-resizer") : null;
      if (!handle || !$view.contains(handle)) return;
      ev.preventDefault();
      ev.stopPropagation();
      var th = handle.closest("th[data-col-key]");
      var key = th ? th.getAttribute("data-col-key") : "";
      if (!key) return;
      delete sheetManualColWidths[key];
      saveSheetManualColWidths();
      scheduleSheetColumnFit();
    });
    listen($view, "pointerdown", function (ev) {
      var handle = ev.target && ev.target.closest ? ev.target.closest(".sheet-col-resizer") : null;
      if (!handle || !$view.contains(handle)) return;
      var th = handle.closest("th[data-col-key]");
      var key = th ? th.getAttribute("data-col-key") : "";
      var table = th ? th.closest("table.sheet") : null;
      if (!key || !table) return;
      ev.preventDefault();
      ev.stopPropagation();
      var startX = ev.clientX;
      var startW = Math.ceil(th.getBoundingClientRect().width || sheetColumnHardMin(key));
      var minW = sheetColumnHardMin(key);
      document.body.classList.add("sheet-col-resizing");
      function onMove(moveEv) {
        var next = Math.max(minW, Math.round(startW + moveEv.clientX - startX));
        sheetManualColWidths[key] = next;
        saveSheetManualColWidths();
        fitSheetColumnsNow();
      }
      function onUp() {
        document.body.classList.remove("sheet-col-resizing");
        window.removeEventListener("pointermove", onMove, true);
        window.removeEventListener("pointerup", onUp, true);
      }
      listen(window, "pointermove", onMove, true);
      listen(window, "pointerup", onUp, true);
    });
  }

  function filterPopoverTextBodyHtml(sortKey, placeholder) {
    var raw =
      persistedSheetFilters[sortKey] != null
        ? String(persistedSheetFilters[sortKey])
        : "";
    var safeName = filterSafeControlName(sortKey);
    return (
      '<div class="sheet-filter-popover-body">' +
      '<input type="search" class="sheet-col-filter sheet-col-filter-field sheet-filter-popover-input" data-filter-key="' +
      esc(sortKey) +
      '" name="' +
      esc(safeName) +
      '" placeholder="' +
      esc(placeholder) +
      '" value="' +
      esc(raw) +
      '" autocomplete="off" spellcheck="false" />' +
      "</div>"
    );
  }

  function filterPopoverEnumBodyHtml(sortKey, tuples) {
    var selMap = Object.create(null);
    var ps = persistedSheetFilters[sortKey];
    if (ps) {
      try {
        var arr = JSON.parse(ps);
        if (Array.isArray(arr)) {
          var ui_pb;
          for (ui_pb = 0; ui_pb < arr.length; ui_pb++) {
            selMap[filterHaystackPiece(String(arr[ui_pb]))] = true;
          }
        }
      } catch (e_pb) {}
    }
    var safeNamePb = filterSafeControlName(sortKey);
    var bi =
      '<div class="sheet-filter-popover-body sheet-filter-enum-checks">';
    var qi_pb;
    for (qi_pb = 0; qi_pb < tuples.length; qi_pb++) {
      var tv = tuples[qi_pb].value;
      var sel = selMap[filterHaystackPiece(tv)] ? " checked" : "";
      bi +=
        '<label class="sheet-filter-enum-label">' +
        '<input type="checkbox" class="sheet-enum-filter-cb" name="' +
        esc(safeNamePb) +
        '" data-filter-key="' +
        esc(sortKey) +
        '" value="' +
        esc(tv) +
        '"' +
        sel +
        ' />' +
        "<span>" +
        esc(tuples[qi_pb].label) +
        "</span>" +
        "</label>";
    }
    bi += "</div>";
    return bi;
  }

  /** 排序表头和筛选菜单，枚举为复选，文本列为搜索框。 */
  function sortThWithFilter(
    sortKey,
    sectionEnumKeyOrNull,
    fallbackText,
    filterEnumKeyOrNull,
    filterTextPlaceholder,
  ) {
    var labelHead =
      sectionEnumKeyOrNull == null
        ? fallbackText
        : enumSectionTh(sectionEnumKeyOrNull, fallbackText);
    var actClassSw = sheetSortKey === sortKey ? " sheet-sort-active" : "";
    var sufSw = "";
    if (sheetSortKey === sortKey) {
      sufSw = sheetSortDir > 0 ? " ▲" : " ▼";
    }
    var popIdSw = filterPopoverIdForSortKey(sortKey);
    var tuplesSw =
      filterEnumKeyOrNull != null && String(filterEnumKeyOrNull).trim() !== ""
        ? enumFilterTuples(filterEnumKeyOrNull)
        : null;
    var hasEnumSw = tuplesSw && tuplesSw.length;
    var innerSw = hasEnumSw
      ? filterPopoverEnumBodyHtml(sortKey, tuplesSw)
      : filterPopoverTextBodyHtml(
          sortKey,
          filterTextPlaceholder ? String(filterTextPlaceholder) : "…",
        );
    var trigClsSw = "sheet-filter-trigger";
    if (persistedFilterLooksActive(sortKey, !!hasEnumSw)) {
      trigClsSw += " sheet-filter-trigger-active";
    }

    return (
      '<th scope="col" class="sheet-sort-col sheet-th-combo" data-col-key="' +
      esc(sortKey) +
      '">' +
      '<div class="sheet-th-combo-inner">' +
      '<span class="sheet-th-sort sheet-th-sortable' +
      actClassSw +
      '" data-sort="' +
      esc(sortKey) +
      '" tabindex="0">' +
      esc(labelHead + sufSw) +
      "</span>" +
      '<button type="button" class="' +
      esc(trigClsSw) +
      '" aria-expanded="false" aria-haspopup="true" aria-controls="' +
      esc(popIdSw) +
      '" aria-label="' +
      esc(labelHead) +
      '">' +
      esc("▼") +
      "</button>" +
      "</div>" +
      '<div id="' +
      esc(popIdSw) +
      '" class="sheet-filter-popover" hidden role="dialog" aria-label="' +
      esc(labelHead) +
      '">' +
      innerSw +
      "</div>" +
      '<span class="sheet-col-resizer" role="separator" aria-hidden="true" title="拖动调整列宽，双击恢复自动宽度"></span>' +
      "</th>"
    );
  }

  function stripSheetFilterDropdownThLift() {
    if (!$view) return;
    arrSlice
      .call($view.querySelectorAll("th.sheet-th-dropdown-open"))
      .forEach(function (thEl) {
        thEl.classList.remove("sheet-th-dropdown-open");
      });
  }

  function stripSheetFilterPopoverPlacement(popEl) {
    if (!popEl || !popEl.style) return;
    var keys = ["position","left","top","right","bottom","visibility","transform","maxWidth","width"];
    var ki;
    for (ki = 0; ki < keys.length; ki++) popEl.style[keys[ki]] = "";
  }

  /**
   * 筛选下拉：水平以「▼」按钮中心对齐（正下方略偏即视觉在箭头下），
   * 仅当会超出视口左右边时做夹紧微调，不再向屏幕正中拉拢。
   */
  function positionSheetFilterPopover(trigEl, popEl) {
    if (!trigEl || !popEl) return;
    var margin = 10;
    var vpW = window.innerWidth || 640;
    var vpH = window.innerHeight || 480;
    /** 触发元素须为 .sheet-filter-trigger，使面板顶边从箭头下缘起算 */
    var rect = trigEl.getBoundingClientRect();

    popEl.style.position = "fixed";
    popEl.style.right = "auto";
    popEl.style.bottom = "auto";
    popEl.style.transform = "none";

    popEl.style.visibility = "hidden";
    popEl.style.left = "-10000px";
    popEl.style.top = "-10000px";

    popEl.style.width = "";
    popEl.style.maxWidth = vpW - margin * 2 + "px";

    void popEl.offsetWidth;
    void popEl.offsetHeight;
    var pw = popEl.offsetWidth;
    var ph = popEl.offsetHeight;

    var trigCx = rect.left + rect.width / 2;
    var left = trigCx - pw / 2;
    if (left < margin) left = margin;
    if (left + pw > vpW - margin) left = vpW - margin - pw;

    var gap = 5;
    var topBelow = rect.bottom + gap;
    var belowFits = topBelow + ph <= vpH - margin;
    var topAbove = rect.top - gap - ph;
    var aboveFits = topAbove >= margin;
    var top;
    if (belowFits) {
      top = topBelow;
    } else if (aboveFits) {
      top = topAbove;
    } else {
      top = topBelow;
      if (top + ph > vpH - margin) top = vpH - margin - ph;
      if (top < margin) top = margin;
    }

    popEl.style.left = Math.round(left) + "px";
    popEl.style.top = Math.round(top) + "px";
    popEl.style.visibility = "";
  }

  function repositionOpenSheetFilterPopover() {
    if (!$view) return;
    arrSlice
      .call($view.querySelectorAll(".sheet-filter-trigger[aria-expanded='true']"))
      .forEach(function (btn) {
        var pid = btn.getAttribute("aria-controls");
        var popFound = pid ? document.getElementById(pid) : null;
        if (
          popFound &&
          !popFound.hidden &&
          $view.contains(btn)
        )
          positionSheetFilterPopover(btn, popFound);
      });
  }

  var sheetFilterReposRaf = 0;

  function scheduleSheetFilterPopoverRepos() {
    if (!$view) return;
    if (sheetFilterReposRaf) return;
    sheetFilterReposRaf = requestAnimationFrame(function () {
      sheetFilterReposRaf = 0;
      repositionOpenSheetFilterPopover();
    });
  }

  function closeAllSheetFilterPopovers() {
    if (!$view) return;
    stripSheetFilterDropdownThLift();
    arrSlice
      .call($view.querySelectorAll(".sheet-filter-popover"))
      .forEach(function (pEl) {
        stripSheetFilterPopoverPlacement(pEl);
        pEl.hidden = true;
      });
    arrSlice
      .call($view.querySelectorAll(".sheet-filter-trigger"))
      .forEach(function (bEl) {
        bEl.setAttribute("aria-expanded", "false");
      });
  }

  function bindSheetFilterPopoversOnce() {
    if (sheetFilterPopoversBound) return;
    sheetFilterPopoversBound = true;
    listen($view, "click", function (ev) {
      var trig = ev.target.closest(".sheet-filter-trigger");
      if (!trig || !$view.contains(trig)) return;
      ev.stopPropagation();
      var pid = trig.getAttribute("aria-controls");
      var pop = pid ? document.getElementById(pid) : null;
      var wasOpen = !!(pop && !pop.hidden);
      arrSlice
        .call($view.querySelectorAll(".sheet-filter-popover"))
        .forEach(function (pEl) {
          stripSheetFilterPopoverPlacement(pEl);
          pEl.hidden = true;
        });
      arrSlice
        .call($view.querySelectorAll(".sheet-filter-trigger"))
        .forEach(function (bEl) {
          bEl.setAttribute("aria-expanded", "false");
        });
      stripSheetFilterDropdownThLift();
      if (pop && !wasOpen) {
        var thLift = trig.closest("th.sheet-th-combo");
        if (thLift) {
          thLift.classList.add("sheet-th-dropdown-open");
        }
        pop.hidden = false;
        requestAnimationFrame(function () {
          if (!pop.hidden && document.getElementById(pid || "") === pop) {
            positionSheetFilterPopover(trig, pop);
          }
        });
        trig.setAttribute("aria-expanded", "true");
      }
    });
    listen(window, "resize", scheduleSheetFilterPopoverRepos);
    listen(window,
      "scroll",
      scheduleSheetFilterPopoverRepos,
      true,
    );
    listen(document, "click", function (evDoc) {
      if (!$view.contains(evDoc.target)) {
        closeAllSheetFilterPopovers();
        return;
      }
      if (
        evDoc.target.closest(".sheet-filter-popover") ||
        evDoc.target.closest(".sheet-filter-trigger")
      ) {
        return;
      }
      closeAllSheetFilterPopovers();
    });
    listen(document, "keydown", function (evK) {
      if (evK.key !== "Escape") return;
      closeAllSheetFilterPopovers();
    });
  }

  function bindSheetSortingOnce() {
    if (sheetSortEventsBound) return;
    sheetSortEventsBound = true;
    listen($view, "click", function (ev) {
      var sortEl = ev.target.closest(".sheet-th-sort");
      if (!sortEl || !$view.contains(sortEl)) return;
      var skSort = sortEl.getAttribute("data-sort");
      if (!skSort) return;
      if (sheetSortKey === skSort) {
        sheetSortDir = -sheetSortDir;
      } else {
        sheetSortKey = skSort;
        sheetSortDir = 1;
      }
      renderCurrentSheet();
    });
    listen($view, "keydown", function (ev) {
      if (ev.key !== "Enter" && ev.key !== " ") return;
      var sortElK = ev.target.closest(".sheet-th-sort");
      if (!sortElK || !$view.contains(sortElK)) return;
      ev.preventDefault();
      sortElK.click();
    });
  }

  /** 读出格式/组；非标量转为字符串（避免 typeof !== "string" 导致整列为空）。 */
  function pressPairCells(it) {
    return window.NimdaPressSummary.pair(it);
  }

  function setStatus(msg, isErr) {
    context.setStatus(msg, isErr);
  }

  function esc(s) {
    return window.NimdaCommon.escapeHtml(s);
  }

  /** name / date / 作品名等在编辑模式下的输入框 */
  function renderSheetScalarField(fieldKey, rawVal, rowIndexNum, yamlRelEsc, displayLabel) {
    yamlRelEsc = yamlRelEsc == null ? "" : String(yamlRelEsc);
    var cur = rawVal == null ? "" : String(rawVal);
    if (fieldKey === "date_start" || fieldKey === "date_end") {
      cur = displayCollectionDate(cur);
    }
    var sid = esc(String(Number(rowIndexNum)));
    if (!sheetEditMode) {
      return '<span class="sheet-plain-val sheet-plain-scalar">' + esc(cur) + "</span>";
    }
    return (
      '<span class="sheet-plain-val sheet-plain-scalar sheet-edit-trigger" tabindex="0" role="button" data-action="inline-edit-scalar" data-sheet-iif="' +
      sid +
      '" data-yaml-rel="' +
      yamlRelEsc +
      '" data-field="' +
      esc(fieldKey) +
      '" data-current-value="' +
      esc(cur) +
      '">' +
      esc(displayLabel == null ? cur : displayLabel) +
      "</span>"
    );
  }

  function renderWorkNameField(row, yamlRelEsc) {
    var title = String(row.name || "未命名作品");
    var h = '<button type="button" class="sheet-work-name-link" data-action="work-details" data-sheet-iif="' +
      esc(String(Number(row.index_in_file))) + '" data-yaml-rel="' + yamlRelEsc +
      '" title="点击查看完整作品信息">' + esc(title) + '</button>';
    if (sheetEditMode) {
      h += '<span class="sheet-work-name-edit">' +
        renderSheetScalarField("name", row.name || "", row.index_in_file, yamlRelEsc, "编辑") + '</span>';
      h = '<span class="sheet-work-name-content">' + h + '</span>';
    }
    return h;
  }

  function workDetailDraftRecord(row) {
    var collection = { domain: row.domain || "", release_type: row.release_type || "",
      path: row.path || "", markers: (row.markers || []).slice(), collectioned: [] };
    var continuations = new Map();
    getOrderedTags(row).forEach(function (item) {
      var press = JSON.parse(JSON.stringify(item));
      delete press.segment;
      delete press.continuation_index;
      delete press.continuation_title;
      if (item.segment !== "continuation") {
        collection.collectioned.push(press);
        return;
      }
      var key = item.continuation_index == null ? 0 : item.continuation_index;
      if (!continuations.has(key)) {
        var block = { collectioned: [] };
        if (item.continuation_title) block.title = item.continuation_title;
        continuations.set(key, block);
      }
      continuations.get(key).collectioned.push(press);
    });
    if (continuations.size) collection.continuations = Array.from(continuations.values());
    return { attributes: [
      { type: "date", data: { start: compactCollectionDate((row.date || {}).start), end: compactCollectionDate((row.date || {}).end) } },
      { type: "collection-type", data: collection },
      { type: "country", data: row.country || "" },
      { type: "name", data: row.name || "" },
    ] };
  }

  function sourceHashForRow(row) {
    if (!row || row._isNew || !lastBrowsePayload) return "";
    var sources = Array.isArray(lastBrowsePayload.sources_loaded) ? lastBrowsePayload.sources_loaded : [];
    var source = sources.find(function (item) {
      return item && normalizedCatalogRelKey(item.relpath || "") === normalizedCatalogRelKey(row.yaml_source_rel || "");
    });
    return source && typeof source.sha256 === "string" ? source.sha256.trim().toLowerCase() : "";
  }

  function openWorkDetails(yamlRel, indexInFile) {
    var hit = findPayloadRow(yamlRel, indexInFile);
    if (!hit || !Number.isInteger(Number(indexInFile))) return false;
    if (!window.NimdaWorkDetailDialog) {
      setStatus("作品信息页面尚未加载，请刷新应用后重试。", true);
      return false;
    }
    var row = JSON.parse(JSON.stringify(hit.row));
    var sourceHash = sourceHashForRow(row);
    var uploaded = !row._isNew && row.source_record && typeof row.source_record === "object";
    var sourceLabel = row._isNew ? "当前新增草稿 · 尚未写入数据库" :
      (row.yaml_source_rel || "上传记录") + " · 第 " + (Number(row.index_in_file) + 1) + " 条";
    var notice = row._isNew ? "这里展示当前新增草稿，不代表已保存的数据库记录。" :
      uploaded ? "只读查看上传文件中的完整记录，不会写入数据库。" :
        "只读查看数据库已保存的完整记录；列表中尚未保存的修改不会计入本页。";
    window.NimdaWorkDetailDialog.open({
      title: row.name || "未命名作品", sourceLabel: sourceLabel, notice: notice,
      enumLabel: browseEnumDisplay,
      loadRecord: async function () {
        if (row._persistedPendingRefresh) throw new Error("作品已经保存，请先加载 DB 数据刷新列表后再查看完整记录。");
        if (row._isNew) return { record: workDetailDraftRecord(row) };
        if (uploaded) return { record: row.source_record };
        if (!sourceHash) throw new Error("当前列表缺少来源版本信息，请重新加载 DB 数据后再查看作品详情。");
        var out = await fetchJson("/api/collection-detail/work/detail", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ yaml_source_rel: row.yaml_source_rel,
            index_in_file: Number(row.index_in_file), source_sha256: sourceHash }),
        });
        if (!out.res.ok || !out.data || out.data.ok !== true || !out.data.record) {
          throw new Error((out.data && out.data.error) || "读取完整作品记录失败，请稍后重试。");
        }
        return { record: out.data.record, source: out.data.source };
      },
    });
    return true;
  }

  /** GET /api/config 字段 ``enum_options``：配置文件 ``enum[].name`` → 允许取值 */
  var browseEnumOptions = {};
  /** GET /api/config ``enum_labels``：name → { 取值 slug: ``desc``/``description`` 等展示的文案 } */
  var browseEnumLabels = {};
  /** GET /api/config ``enum_section_labels``：枚举块顶层 ``desc`` 等 → 表格列头等 */
  var browseEnumSectionLabels = {};

  function setBrowseEnumOptions(map) {
    browseEnumOptions = map && typeof map === "object" ? map : {};
  }

  function setBrowseEnumLabels(map) {
    browseEnumLabels = map && typeof map === "object" ? map : {};
  }

  function setBrowseEnumSectionLabels(map) {
    browseEnumSectionLabels = map && typeof map === "object" ? map : {};
  }

  /** 使用配置里 enum 块顶层 ``desc`` 等；无时回退 fallback */
  function enumSectionTh(enumKey, fallback) {
    var s =
      browseEnumSectionLabels &&
      Object.prototype.hasOwnProperty.call(browseEnumSectionLabels, enumKey)
        ? browseEnumSectionLabels[enumKey]
        : null;
    if (s != null && String(s).trim() !== "") {
      return String(s).trim();
    }
    return fallback;
  }

  /** 表格展示用可读文案（无映射时仍为 YAML 取值） */
  function browseEnumDisplay(enumKey, rawVal) {
    var v = enumValueForUi(enumKey, rawVal);
    if (!v) {
      return "—";
    }
    if ((enumKey === "release_type" || enumKey === "markers") && Object.hasOwn(albumLabels, v)) {
      return albumLabels[v][albumChinese ? 1 : 0];
    }
    var row = browseEnumLabels[enumKey];
    if (
      row &&
      typeof row === "object" &&
      Object.prototype.hasOwnProperty.call(row, v)
    ) {
      var t = row[v];
      if (t != null && String(t).trim() !== "") {
        return String(t).trim();
      }
    }
    return enumKey === "domain" && v === "image" ? "图片" : v;
  }

  /** 非编辑模式：纯文本；编辑模式：下拉（表格内普通下拉见 browse.css 与各主题 ``--select-*``） */
  function renderEnumSelect(enumKey, cur, extraAttrs) {
    extraAttrs = extraAttrs || "";
    cur = cur == null ? "" : String(cur).trim();

    if (!sheetEditMode) {
      if (!cur) {
        return '<span class="cell-empty">—</span>';
      }
      return '<span class="sheet-plain-val">' + esc(browseEnumDisplay(enumKey, cur)) + "</span>";
    }

    var editPlainCls = "sheet-plain-val sheet-edit-trigger";
    if (!cur) editPlainCls += " cell-empty";
    var editShow = browseEnumDisplay(enumKey, cur);
    return (
      '<span class="' +
      editPlainCls +
      '" tabindex="0" role="button" data-action="inline-edit-enum" data-enum-key="' +
      esc(enumKey) +
      '" data-current-value="' +
      esc(cur) +
      '" ' +
      extraAttrs +
      ">" +
      esc(editShow) +
      "</span>"
    );
  }

  function sheetRowKey(yamlRel, indexInFile) {
    return normalizedCatalogRelKey(yamlRel) + "#" + String(Number(indexInFile));
  }

  function defaultEnumValue(enumKey, fallback) {
    var opts = browseEnumOptions[enumKey];
    if (Array.isArray(opts)) {
      var i;
      for (i = 0; i < opts.length; i++) {
        var v = rawEnumOptSlug(opts[i]);
        if (v) return v;
      }
    }
    return fallback || "";
  }

  function currentYearCatalogRelForNewRow(patch) {
    patch = patch || {};
    var country = String(patch.country || defaultEnumValue("country", "japan")).trim().toLowerCase();
    var codes = { japan: "JP", korea: "KR", china: "CN", usa: "US", uk: "UK" };
    if (!codes[country]) throw new Error("新增作品暂不支持国家代码：" + country);
    var start = compactCollectionDate((patch.date || {}).start || patch.start);
    var year = /^\d{4}/.test(start) && start.slice(0, 4) !== "0000" ? start.slice(0, 4) : String(new Date().getFullYear());
    return "[" + codes[country] + "][TVInfo][" + year + "].yaml";
  }

  function hasWritableDbConfigForNewRow() {
    var paths = lastServerConfig && lastServerConfig.paths ? lastServerConfig.paths : null;
    return !!(paths && typeof paths.filesystem_root === "string" && paths.filesystem_root.trim());
  }

  function nextSyntheticIndexForRel(yamlRel) {
    var keyRel = normalizedCatalogRelKey(yamlRel);
    var maxIx = -1;
    if (lastBrowsePayload && lastBrowsePayload.profile_groups) {
      var groups = lastBrowsePayload.profile_groups || [];
      var gi;
      for (gi = 0; gi < groups.length; gi++) {
        var rows = groups[gi].rows || [];
        var ri;
        for (ri = 0; ri < rows.length; ri++) {
          var r = rows[ri];
          if (normalizedCatalogRelKey(r.yaml_source_rel || "") !== keyRel) continue;
          var n = Number(r.index_in_file);
          if (Number.isFinite(n)) maxIx = Math.max(maxIx, n);
        }
      }
    }
    return maxIx + 1;
  }

  function profileKeyForPayloadRow(row) {
    return String(row.domain || "").trim() + "-" + String(row.release_type || "").trim();
  }

  function findOrCreateProfileGroupForRow(row) {
    if (!lastBrowsePayload.profile_groups) lastBrowsePayload.profile_groups = [];
    var key = profileKeyForPayloadRow(row);
    var groups = lastBrowsePayload.profile_groups;
    var gi;
    for (gi = 0; gi < groups.length; gi++) {
      if (String(groups[gi].profile_key || "") === key) return groups[gi];
    }
    var g = {
      profile_key: key,
      registered_profile: false,
      profile_label: "新增 · " + key,
      presenter_key: "_fallback",
      rows: [],
    };
    groups.push(g);
    return g;
  }

  function ensurePayloadForNewRow(patch) {
    if (
      lastBrowsePayload &&
      lastBrowsePayload.ok &&
      lastBrowsePayload.save &&
      lastBrowsePayload.save.enabled
    ) {
      return true;
    }
    if (!hasWritableDbConfigForNewRow()) return false;
    var rel = currentYearCatalogRelForNewRow(patch);
    var existingAlbums = lastBrowsePayload && lastBrowsePayload.album_rows;
    lastBrowsePayload = {
      ok: true,
      filename: "新增行",
      album_rows: existingAlbums || [],
      profile_groups: [],
      counts_by_profile: {},
      sources_loaded: [{ relpath: rel, count: 0 }],
      total: 0,
      save: {
        enabled: true,
        multi_file: false,
        target_path: rel,
        target_paths: [rel],
        history_hint: "",
        help: "新增作品按国家和开播年份归档；开播年份未知时使用当前年份。",
      },
    };
    lastDbCatalogLoadedPaths = null;
    deletedSheetRows = Object.create(null);
    return true;
  }

  function addPayloadRow(patch) {
    if (!patch || !String(patch.name || "").trim()) {
      throw new Error("请填写作品名称，不能添加空白行。");
    }
    var rel = currentYearCatalogRelForNewRow(patch);
    if (!ensurePayloadForNewRow(patch)) return false;
    var row = {
      _isNew: true,
      _newRowOrder: ++newSheetRowSequence,
      index_in_file: nextSyntheticIndexForRel(rel),
      yaml_source_rel: rel,
      domain: String(patch.domain || defaultEnumValue("domain", "animation")),
      release_type: String(patch.release_type || defaultEnumValue("release_type", "tv")),
      country: String(patch.country || defaultEnumValue("country", "japan")),
      name: String(patch.name).trim(),
      path: String(patch.path || "").trim(),
      date: { start: compactCollectionDate((patch.date || {}).start), end: compactCollectionDate((patch.date || {}).end) },
      markers: Array.isArray(patch.markers) ? patch.markers.slice() : [],
      collectioned_ordered: JSON.parse(JSON.stringify(patch.collectioned_ordered || [])),
    };
    var group = findOrCreateProfileGroupForRow(row);
    if (!Array.isArray(group.rows)) group.rows = [];
    group.rows.push(row);
    if (typeof lastBrowsePayload.total === "number") lastBrowsePayload.total += 1;
    return rel;
  }

  function findPayloadRow(yamlRel, indexInFile) {
    if (!lastBrowsePayload || !lastBrowsePayload.profile_groups) return null;
    var keyRel = normalizedCatalogRelKey(yamlRel);
    var idx = Number(indexInFile);
    var groups = lastBrowsePayload.profile_groups || [];
    var gi;
    for (gi = 0; gi < groups.length; gi++) {
      var rows = groups[gi].rows || [];
      var ri;
      for (ri = 0; ri < rows.length; ri++) {
        var r = rows[ri];
        if (
          Number(r.index_in_file) === idx &&
          normalizedCatalogRelKey(r.yaml_source_rel || "") === keyRel
        ) {
          return { group: groups[gi], rows: rows, row: r, rowIndex: ri };
        }
      }
    }
    return null;
  }

  function trimPathValue(v) {
    return v == null ? "" : String(v).trim();
  }

  function joinPressTargetForUi(workPath, pressPath) {
    var work = trimPathValue(workPath);
    var press = trimPathValue(pressPath);
    if (!work) return press;
    if (!press) return work;
    return work.replace(/[\\\/]+$/g, "") + "/" + press.replace(/^[\\\/]+/g, "");
  }

  function pressConnectionState(row, item) {
    var workPath = trimPathValue(row && row.path);
    var pressPath = trimPathValue(item && item.press_path);
    if (workPath && pressPath) return "configured";
    if (workPath || pressPath) return "partial";
    return "empty";
  }

  function pressConnectionClass(row, item) {
    return " press-link-" + pressConnectionState(row, item);
  }

  function pressConnectionTooltipText(row, item) {
    var workPath = trimPathValue(row && row.path);
    var pressPath = trimPathValue(item && item.press_path);
    if (workPath && pressPath) {
      return "连接：" + joinPressTargetForUi(workPath, pressPath);
    }
    if (workPath || pressPath) {
      return (
        "连接配置不完整：" +
        (workPath ? "作品父路径已配置" : "作品父路径未配置") +
        " / " +
        (pressPath ? "压制路径已配置" : "压制路径未配置")
      );
    }
    return "无连接";
  }

  function renderPressOpenFolderButton(row, item) {
    var workPath = trimPathValue(row && row.path);
    var pressPath = trimPathValue(item && item.press_path);
    if (!workPath || !pressPath) return "";
    var targetLabel = joinPressTargetForUi(workPath, pressPath);
    return (
      '<button type="button" class="press-open-folder-btn" data-action="open-press-folder" data-work-path="' +
      esc(workPath) +
      '" data-press-path="' +
      esc(pressPath) +
      '" title="' +
      esc("打开连接目录：" + targetLabel) +
      '" aria-label="打开连接目录">打开</button>'
    );
  }

  function pressItemEditAttrs(rowIndexNum, yamlRelEsc, sourceOrd) {
    if (!sheetEditMode) return "";
    return (
      ' data-action="edit-press-item" data-sheet-iif="' +
      esc(String(Number(rowIndexNum))) +
      '" data-yaml-rel="' +
      yamlRelEsc +
      '" data-source-ord="' +
      esc(String(sourceOrd)) +
      '"'
    );
  }

  function renderPressAddButton(rowIndexNum, yamlRelEsc) {
    if (!sheetEditMode) return "";
    return (
      '<button type="button" class="press-add-btn" title="新增压制信息" aria-label="新增压制信息" data-action="add-press-item" data-sheet-iif="' +
      esc(String(Number(rowIndexNum))) +
      '" data-yaml-rel="' +
      yamlRelEsc +
      '">+</button>'
    );
  }

  function normalizePressRelPathForUi(path) {
    return String(path == null ? "" : path)
      .trim()
      .replace(/\\/g, "/")
      .replace(/^\/+|\/+$/g, "");
  }

  /** Legacy empty-group placeholders and new empty strings share one UI value; source data stays unchanged. */
  function enumValueForUi(enumKey, value) {
    var next = value == null ? "" : String(value).trim();
    return enumKey === GRP && next === "----" ? "" : next;
  }

  function enumValueTuplesForEditor(enumKey, currentValue) {
    var opts = browseEnumOptions[enumKey];
    // A group is optional; the placeholder is a UI choice, not a registered group.
    var out = enumKey === GRP ? [{ value: "", label: browseEnumDisplay(GRP, "") }] : [];
    var seen = Object.create(null);
    var i;
    if (Array.isArray(opts)) {
      for (i = 0; i < opts.length; i++) {
        var v = enumValueForUi(enumKey, rawEnumOptSlug(opts[i]));
        if (!v || seen[v]) continue;
        seen[v] = true;
        out.push({ value: v, label: browseEnumDisplay(enumKey, v) });
      }
    }
    var cur = enumValueForUi(enumKey, currentValue);
    if (cur && !seen[cur]) {
      out.splice(enumKey === GRP ? 1 : 0, 0, { value: cur, label: browseEnumDisplay(enumKey, cur) });
    }
    return out;
  }

  function enumSelectForPressEditor(enumKey, currentValue, id) {
    var cur = enumValueForUi(enumKey, currentValue);
    var vals = enumValueTuplesForEditor(enumKey, cur);
    if (enumKey !== GRP && !cur && vals.length) cur = vals[0].value;
    var h =
      '<select id="' +
      esc(id) +
      '" class="press-editor-select">';
    var i;
    for (i = 0; i < vals.length; i++) {
      h +=
        '<option value="' +
        esc(vals[i].value) +
        '"' +
        (vals[i].value === cur ? " selected" : "") +
        ">" +
        esc(vals[i].label) +
        "</option>";
    }
    if (!vals.length) {
      h += '<option value=""></option>';
    }
    h += "</select>";
    return h;
  }

  function closePressEditor() {
    var old = document.getElementById("press-editor-modal");
    if (old && old.parentNode) old.parentNode.removeChild(old);
  }

  function openPressItemEditor(yamlRel, indexInFile, sourceOrd, mode) {
    if (!sheetEditMode) return false;
    var hit = findPayloadRow(yamlRel, indexInFile);
    if (!hit) return false;
    var isAdd = mode === "add";
    var ord = Number(sourceOrd);
    var ordered;
    try {
      ordered = JSON.parse(JSON.stringify(getOrderedTags(hit.row)));
    } catch (_unused) {
      ordered = [];
    }
    if (!isAdd && (!Number.isFinite(ord) || ord < 0 || !ordered[ord])) return false;
    var item = isAdd ? {} : ordered[ord];
    var curFmt = item[FMT] || defaultEnumValue(FMT, "");
    var curGrp = enumValueForUi(GRP, item[GRP]);
    var curWorkPath = typeof hit.row.path === "string" ? hit.row.path : "";
    var curPressPath = typeof item.press_path === "string" ? item.press_path : "";

    closePressEditor();
    var modal = document.createElement("div");
    modal.id = "press-editor-modal";
    modal.className = "press-editor-backdrop";
    modal.innerHTML =
      '<div class="press-editor-panel" role="dialog" aria-modal="true" aria-label="压制信息编辑">' +
      '<div class="press-editor-head">' +
      '<strong>' +
      esc(isAdd ? "新增压制信息" : "编辑压制信息") +
      "</strong>" +
      '<button type="button" class="press-editor-close" data-press-editor-action="cancel" aria-label="关闭">×</button>' +
      "</div>" +
      '<div class="press-editor-grid">' +
      '<label><span>压制格式</span>' +
      enumSelectForPressEditor(FMT, curFmt, "press-editor-fmt") +
      "</label>" +
      '<label><span>压制组</span>' +
      enumSelectForPressEditor(GRP, curGrp, "press-editor-grp") +
      "</label>" +
      '<label class="press-editor-wide"><span>作品父路径</span><input id="press-editor-work-path" type="text" value="' +
      esc(curWorkPath) +
      '" autocomplete="off" spellcheck="false" /></label>' +
      '<label class="press-editor-wide"><span>压制路径</span><input id="press-editor-press-path" type="text" value="' +
      esc(curPressPath) +
      '" autocomplete="off" spellcheck="false" /></label>' +
      "</div>" +
      '<div class="press-editor-actions">' +
      (!isAdd
        ? '<button type="button" class="press-editor-danger" data-press-editor-action="delete">删除</button>'
        : "") +
      '<span class="press-editor-spacer"></span>' +
      '<button type="button" class="btn sm" data-press-editor-action="cancel">取消</button>' +
      '<button type="button" class="btn sm primary" data-press-editor-action="save">保存</button>' +
      "</div>" +
      "</div>";
    document.body.appendChild(modal);

    var panel = modal.querySelector(".press-editor-panel");
    function savePressEditor() {
      var fmtNode = modal.querySelector("#press-editor-fmt");
      var grpNode = modal.querySelector("#press-editor-grp");
      var workNode = modal.querySelector("#press-editor-work-path");
      var pressNode = modal.querySelector("#press-editor-press-path");
      var nextFmt = normalizePressRelPathForUi(fmtNode && fmtNode.value);
      var nextGrp = normalizePressRelPathForUi(grpNode && grpNode.value);
      if (!nextFmt) {
        setStatus("压制格式不能为空。", true);
        return;
      }
      hit.row.path = normalizePressRelPathForUi(workNode && workNode.value);
      var nextItem = isAdd ? {} : ordered[ord];
      nextItem[FMT] = nextFmt;
      nextItem[GRP] = nextGrp;
      var nextPressPath = normalizePressRelPathForUi(pressNode && pressNode.value);
      if (nextPressPath) {
        nextItem.press_path = nextPressPath;
      } else if (Object.prototype.hasOwnProperty.call(nextItem, "press_path")) {
        delete nextItem.press_path;
      }
      if (isAdd) {
        ordered.push(nextItem);
      } else {
        ordered[ord] = nextItem;
      }
      dirtyRows.add(hit.row);
      hit.row.collectioned_ordered = ordered;
      closePressEditor();
      renderPayload(lastBrowsePayload, true);
      setStatus(isAdd ? "已新增压制信息，保存后写入 YAML。" : "已更新压制信息，保存后写入 YAML。", false);
    }

    modal.addEventListener("click", function (ev) {
      var t = ev.target;
      if (!t || !t.closest) return;
      if (t === modal) {
        closePressEditor();
        return;
      }
      var actionNode = t.closest("[data-press-editor-action]");
      if (!actionNode || !modal.contains(actionNode)) return;
      var action = actionNode.getAttribute("data-press-editor-action");
      if (action === "cancel") {
        closePressEditor();
        return;
      }
      if (action === "save") {
        savePressEditor();
        return;
      }
      if (action === "delete" && !isAdd) {
        if (!window.confirm("删除这个压制信息？")) return;
        if (removePayloadPressItem(yamlRel, indexInFile, ord)) {
          closePressEditor();
          renderPayload(lastBrowsePayload, true);
          setStatus("已删除 1 个压制信息，保存后写入 YAML。", false);
        }
      }
    });
    modal.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        closePressEditor();
      }
      if (ev.key === "Enter" && ev.ctrlKey) {
        ev.preventDefault();
        savePressEditor();
      }
    });
    var focusTarget = modal.querySelector("#press-editor-fmt");
    if (focusTarget) focusTarget.focus();
    if (panel) panel.scrollTop = 0;
    return true;
  }

  function removePayloadRow(yamlRel, indexInFile) {
    var hit = findPayloadRow(yamlRel, indexInFile);
    if (!hit) return false;
    var isNew = !!hit.row._isNew;
    dirtyRows.delete(hit.row);
    hit.rows.splice(hit.rowIndex, 1);
    if (typeof lastBrowsePayload.total === "number" && lastBrowsePayload.total > 0) {
      lastBrowsePayload.total -= 1;
    }
    if (!isNew) {
      deletedSheetRows[sheetRowKey(yamlRel, indexInFile)] = {
        yaml_source_rel: normalizedCatalogRelKey(yamlRel),
        index_in_file: Number(indexInFile),
      };
    }
    return true;
  }

  function removePayloadPressItem(yamlRel, indexInFile, sourceOrd) {
    var hit = findPayloadRow(yamlRel, indexInFile);
    if (!hit) return false;
    var ord = Number(sourceOrd);
    if (!Number.isFinite(ord) || ord < 0) return false;
    var ordered;
    try {
      ordered = JSON.parse(JSON.stringify(getOrderedTags(hit.row)));
    } catch (_unused) {
      ordered = [];
    }
    if (!ordered[ord]) return false;
    ordered.splice(ord, 1);
    dirtyRows.add(hit.row);
    hit.row.collectioned_ordered = ordered;
    return true;
  }

  function updatePayloadScalarField(yamlRel, indexInFile, fieldKey, value) {
    var hit = findPayloadRow(yamlRel, indexInFile);
    if (!hit) return false;
    var next = value == null ? "" : String(value);
    if (fieldKey === "date_start") {
      if (!hit.row.date || typeof hit.row.date !== "object") hit.row.date = {};
      dirtyRows.add(hit.row);
      hit.row.date.start = next.trim();
      return true;
    }
    if (fieldKey === "date_end") {
      if (!hit.row.date || typeof hit.row.date !== "object") hit.row.date = {};
      dirtyRows.add(hit.row);
      hit.row.date.end = next.trim();
      return true;
    }
    if (fieldKey === "name") {
      dirtyRows.add(hit.row);
      hit.row.name = next;
      return true;
    }
    return false;
  }

  function updatePayloadEnumFieldFromEl(el, value) {
    if (!el) return false;
    var yrel = el.getAttribute("data-yaml-rel") || "";
    var iif = parseInt(el.getAttribute("data-sheet-iif"), 10);
    if (!Number.isFinite(iif)) return false;
    var enumKey = el.getAttribute("data-enum-key") || "";
    var fieldKey = el.getAttribute("data-field") || "";
    var next = value == null ? "" : String(value).trim();
    var hit = findPayloadRow(yrel, iif);
    if (!hit) return false;
    if (fieldKey && (fieldKey === "domain" || fieldKey === "release_type" || fieldKey === "country")) {
      dirtyRows.add(hit.row);
      hit.row[fieldKey] = next;
      return true;
    }
    if (enumKey === "markers") {
      var markerI = parseInt(el.getAttribute("data-marker-i"), 10);
      if (!Number.isFinite(markerI) || markerI < 0) return false;
      var markers = Array.isArray(hit.row.markers) ? hit.row.markers.slice() : [];
      markers[markerI] = next;
      dirtyRows.add(hit.row);
      hit.row.markers = markers.filter(function (x) {
        return x != null && String(x).trim();
      });
      return true;
    }
    return false;
  }

  function enumEditSelectHtml(trigger) {
    var enumKey = trigger.getAttribute("data-enum-key") || "";
    var cur = enumValueForUi(enumKey, trigger.getAttribute("data-current-value"));
    var opts = browseEnumOptions[enumKey];
    if (enumKey !== GRP && (!Array.isArray(opts) || !opts.length)) return "";
    var vals = enumValueTuplesForEditor(enumKey, cur);
    var i;
    var attrs = "";
    var attrNames = [
      "data-sheet-iif",
      "data-yaml-rel",
      "data-field",
      "data-marker-i",
    ];
    for (i = 0; i < attrNames.length; i++) {
      var av = trigger.getAttribute(attrNames[i]);
      if (av != null) attrs += " " + attrNames[i] + '="' + esc(av) + '"';
    }
    var h =
      '<select class="sheet-select sheet-inline-select" data-enum-key="' +
      esc(enumKey) +
      '"' +
      attrs +
      ">";
    for (i = 0; i < vals.length; i++) {
      var v = vals[i].value;
      h +=
        '<option value="' +
        esc(v) +
        '"' +
        (v === cur ? " selected" : "") +
        ">" +
        esc(vals[i].label) +
        "</option>";
    }
    h += "</select>";
    return h;
  }

  function beginInlineEnumEdit(trigger) {
    if (!sheetEditMode || !trigger || trigger.getAttribute("data-inline-active") === "1") return;
    var html = enumEditSelectHtml(trigger);
    if (!html) return;
    trigger.setAttribute("data-inline-active", "1");
    trigger.innerHTML = html;
    var sel = trigger.querySelector("select.sheet-inline-select");
    if (sel) {
      sel.focus();
      if (typeof sel.showPicker === "function") {
        try {
          sel.showPicker();
        } catch (_unused) {}
      }
    }
  }

  function beginInlineScalarEdit(trigger) {
    if (!sheetEditMode || !trigger || trigger.getAttribute("data-inline-active") === "1") return;
    var cur = trigger.getAttribute("data-current-value") || "";
    var sid = trigger.getAttribute("data-sheet-iif") || "";
    var yrel = trigger.getAttribute("data-yaml-rel") || "";
    var fieldKey = trigger.getAttribute("data-field") || "";
    var dateAttrs = fieldKey === "date_start" || fieldKey === "date_end"
      ? ' placeholder="YYYY-MM-DD" title="日期格式：YYYY-MM-DD；未知部分保留 0 或 X"'
      : "";
    if (dateAttrs) cur = displayCollectionDate(cur);
    trigger.setAttribute("data-inline-active", "1");
    trigger.innerHTML =
      '<input type="text" class="sheet-field-input sheet-field-scalar sheet-inline-input" autocomplete="off" spellcheck="false" data-sheet-iif="' +
      esc(sid) +
      '" data-yaml-rel="' +
      esc(yrel) +
      '" data-field="' +
      esc(fieldKey) +
      '" value="' +
      esc(cur) +
      '"' + dateAttrs + ' />';
    var inp = trigger.querySelector("input.sheet-inline-input");
    if (inp) {
      inp.focus();
      inp.select();
    }
  }

  function commitInlineScalarInput(input) {
    if (!input) return false;
    var wrap = input.closest('[data-action="inline-edit-scalar"]');
    if (!wrap) return false;
    var yrel = wrap.getAttribute("data-yaml-rel") || "";
    var iif = parseInt(wrap.getAttribute("data-sheet-iif"), 10);
    var fieldKey = wrap.getAttribute("data-field") || "";
    if (!Number.isFinite(iif)) return false;
    return updatePayloadScalarField(yrel, iif, fieldKey, input.value);
  }

  function bindSheetInlineEditOnce() {
    if (sheetInlineEditBound || !$view) return;
    sheetInlineEditBound = true;
    listen($view, "click", function (ev) {
      var t = ev.target;
      if (!t || !t.closest) return;
      var workTrigger = t.closest('[data-action="work-details"]');
      if (workTrigger && $view.contains(workTrigger)) {
        openWorkDetails(workTrigger.getAttribute("data-yaml-rel") || "", Number(workTrigger.getAttribute("data-sheet-iif")));
        return;
      }
      if (!sheetEditMode) return;
      if (t.closest("select, input, button")) return;
      var enumTrigger = t.closest('[data-action="inline-edit-enum"]');
      if (enumTrigger && $view.contains(enumTrigger)) {
        beginInlineEnumEdit(enumTrigger);
        return;
      }
      var scalarTrigger = t.closest('[data-action="inline-edit-scalar"]');
      if (scalarTrigger && $view.contains(scalarTrigger)) {
        beginInlineScalarEdit(scalarTrigger);
      }
    });
    listen($view, "keydown", function (ev) {
      var t = ev.target;
      if (!t || !t.closest || !sheetEditMode) return;
      if (t.matches && t.matches("input.sheet-inline-input")) {
        if (ev.key === "Enter") {
          if (commitInlineScalarInput(t)) renderPayload(lastBrowsePayload, true);
        } else if (ev.key === "Escape") {
          renderPayload(lastBrowsePayload, true);
        }
        return;
      }
      if (ev.key !== "Enter" && ev.key !== " ") return;
      var enumTrigger = t.closest('[data-action="inline-edit-enum"]');
      var scalarTrigger = t.closest('[data-action="inline-edit-scalar"]');
      if (enumTrigger && $view.contains(enumTrigger)) {
        ev.preventDefault();
        beginInlineEnumEdit(enumTrigger);
      } else if (scalarTrigger && $view.contains(scalarTrigger)) {
        ev.preventDefault();
        beginInlineScalarEdit(scalarTrigger);
      }
    });
    listen($view, "change", function (ev) {
      var t = ev.target;
      if (!t || !t.matches || !t.matches("select.sheet-inline-select")) return;
      if (updatePayloadEnumFieldFromEl(t, t.value)) {
        renderPayload(lastBrowsePayload, true);
      }
    });
    listen($view,
      "focusout",
      function (ev) {
        var t = ev.target;
        if (!t || !t.matches || !t.matches("input.sheet-inline-input")) return;
        window.setTimeout(function () {
          if (commitInlineScalarInput(t)) renderPayload(lastBrowsePayload, true);
        }, 0);
      },
      true,
    );
  }

  function deletedRowsForSave() {
    var out = [];
    var k;
    for (k in deletedSheetRows) {
      if (Object.prototype.hasOwnProperty.call(deletedSheetRows, k)) {
        var row = Object.assign({}, deletedSheetRows[k]);
        var sourceHash = sourceHashForRow(row);
        if (sourceHash) row.source_sha256 = sourceHash;
        out.push(row);
      }
    }
    return out;
  }

  async function openPressConfiguredFolder(btn) {
    var workPath = trimPathValue(btn && btn.getAttribute("data-work-path"));
    var pressPath = trimPathValue(btn && btn.getAttribute("data-press-path"));
    if (!workPath || !pressPath) {
      setStatus("连接配置不完整，无法打开目录。", true);
      return;
    }
    setStatus("打开连接目录中…", false);
    try {
      var out = await fetchJson("/api/collection-detail/press/open", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: workPath, press_path: pressPath }),
      });
      if (out.res.status >= 400 || !out.data || out.data.ok === false) {
        setStatus(
          (out.data && out.data.error) || browseHttpFailHint(out.res.status, "打开连接目录"),
          true,
        );
        return;
      }
      setStatus("已打开连接目录：" + (out.data.path || pressPath), false);
    } catch (err) {
      setStatus("打开连接目录失败：" + (err.message || String(err)), true);
    }
  }

  function bindSheetEditActionsOnce() {
    if (sheetEditActionsBound || !$view) return;
    sheetEditActionsBound = true;
    listen($view, "click", function (ev) {
      var t = ev.target;
      if (!t || !t.closest) return;
      var btn = t.closest("[data-action]");
      if (!btn || !$view.contains(btn)) return;
      var action = btn.getAttribute("data-action");
      if (
        action !== "delete-row" &&
        action !== "edit-press-item" &&
        action !== "add-press-item" &&
        action !== "open-press-folder"
      )
        return;
      if (action === "open-press-folder") {
        ev.preventDefault();
        ev.stopPropagation();
        void openPressConfiguredFolder(btn);
        return;
      }
      if (!sheetEditMode) return;
      var yrel = btn.getAttribute("data-yaml-rel") || "";
      var iif = parseInt(btn.getAttribute("data-sheet-iif"), 10);
      if (!Number.isFinite(iif)) return;
      if (action === "delete-row") {
        if (removePayloadRow(yrel, iif)) {
          renderPayload(lastBrowsePayload, true);
          setStatus("已删除 1 行，保存后写入 YAML。", false);
        }
        return;
      }
      if (action === "add-press-item") {
        openPressItemEditor(yrel, iif, null, "add");
      } else if (action === "edit-press-item") {
        openPressItemEditor(yrel, iif, parseInt(btn.getAttribute("data-source-ord"), 10), "full");
      }
    });
  }

  function bindSheetAddRowOnce() {
    if (sheetAddRowBound || !$btnAddRow) return;
    sheetAddRowBound = true;
    listen($btnAddRow, "click", openNewWorkDialog);
  }

  function isTableActive() {
    return context.featureHost.getActiveId() === "catalog-library" && !isAlbumScope() && (!mounted || visible);
  }

  function canAddNewWork() {
    if (browseSaving || browseLoading || localPreview || !isTableActive()) return false;
    if (lastBrowsePayload && lastBrowsePayload.ok && !lastBrowsePayload.albumsOnly) {
      return !!(lastBrowsePayload.save && lastBrowsePayload.save.enabled);
    }
    return hasWritableDbConfigForNewRow();
  }

  function openNewWorkDialog() {
    if (!canAddNewWork()) {
      setStatus("当前不可新增作品；请载入可写 DB 数据，或等待保存完成。", true);
      return;
    }
    if (!window.NimdaNewWorkDialog) {
      setStatus("新增作品表单尚未加载，请刷新页面后重试。", true);
      return;
    }
    var openingPayload = lastBrowsePayload;
    var enumOptions = {};
    Object.keys(browseEnumOptions).forEach(function (key) {
      enumOptions[key] = (browseEnumOptions[key] || []).map(rawEnumOptSlug).filter(Boolean);
    });
    window.NimdaNewWorkDialog.open({
      enumOptions: enumOptions,
      enumLabel: browseEnumDisplay,
      defaults: {
        domain: defaultEnumValue("domain", "animation"),
        release_type: defaultEnumValue("release_type", "tv"),
        country: defaultEnumValue("country", "japan"),
      },
      targetLabel: currentYearCatalogRelForNewRow(),
      targetLabelForDraft: currentYearCatalogRelForNewRow,
      onSubmit: function (patch) {
        if (!canAddNewWork() || lastBrowsePayload !== openingPayload) {
          throw new Error("列表数据已重新加载，请保留填写内容，关闭后重新打开新增表单。");
        }
        var rel = addPayloadRow(patch);
        if (!rel) throw new Error("当前数据不可写，尚未添加作品。");
        if ($chkEdit) $chkEdit.checked = true;
        sheetEditMode = true;
        renderPayload(lastBrowsePayload, true);
        setStatus("已加入待保存列表：" + patch.name + " · 点击「保存到 YAML」写入 " + rel + "。", false);
      },
    });
  }

  /**
   * Color chips by press_format (720p / BDRip, etc.).
   */
  function pressFormatTintKey(fmt) {
    const t = String(fmt || "")
      .trim()
      .toLowerCase()
      .replace(/\s+/g, "");
    if (!t) return "other";
    if (t.includes("2160") || t.includes("3840") || t === "4k") return "uhd";
    if (t.includes("1080")) return "p1080";
    if (t.includes("720")) return "p720";
    if (t.includes("480")) return "p480";
    if (t.includes("bdrip") || t === "bd" || t.includes("bluray")) return "bdrip";
    if (t.includes("webrip")) return "webrip";
    if (t.includes("web-dl") || t.includes("webdl")) return "webdl";
    if (t.includes("hdtv")) return "hdtv";
    if (t.includes("dvd")) return "dvd";
    if (t.includes("aac") || t.includes("mp4") || t.includes("mkv")) return "mux";
    return "other";
  }

  /** 后端未提供 ordered 时在浏览器侧拼接 */
  function buildCollectionedOrderedFallback(r) {
    const out = [];
    const main = r.collectioned || [];
    let i;
    for (i = 0; i < main.length; i++) {
      out.push(
        Object.assign({}, main[i], {
          segment: "main",
          continuation_index: null,
          continuation_title: null,
        }),
      );
    }
    const conts = r.continuations || [];
    for (let bi = 0; bi < conts.length; bi++) {
      const b = conts[bi];
      const title = typeof b.title === "string" && b.title.trim() ? b.title.trim() : null;
      const rows = b.collectioned || [];
      for (let j = 0; j < rows.length; j++) {
        out.push(
          Object.assign({}, rows[j], {
            segment: "continuation",
            continuation_index: bi,
            continuation_title: title,
          }),
        );
      }
    }
    return out;
  }

  function getOrderedTags(r) {
    const od = r.collectioned_ordered;
    let base = Array.isArray(od) ? od : buildCollectionedOrderedFallback(r);
    if (!Array.isArray(base)) return [];
    return base.filter(function (x) {
      return x != null && typeof x === "object";
    });
  }

  /**
   * 列顺序：`enum_options.press_format` 中出现的格式优先，再接数据中出现但尚未列出的格式（出现顺序）。
   */
  function derivePressFormatColumns(flat) {
    return window.NimdaPressSummary.columns(flat.flatMap(function (item) {
      return getOrderedTags(item.row);
    }), browseEnumOptions[FMT]);
  }

  function buildBrowseFlatPacks(groups) {
    const flatOut = [];
    var giBp;
    for (giBp = 0; giBp < groups.length; giBp++) {
      const gb = groups[giBp];
      const pkB = gb.profile_key || "";
      const lblB = gb.profile_label || pkB;
      const rowsB = gb.rows || [];
      var riBp;
      for (riBp = 0; riBp < rowsB.length; riBp++) {
        flatOut.push({
          profile_key: pkB,
          profile_label: lblB,
          registered_profile: !!gb.registered_profile,
          row: rowsB[riBp],
        });
      }
    }
    return flatOut;
  }

  /** 压制组展示名／slug（用于同人列多 pill 的字母序） */
  function pressGroupSortKey(gpTrim) {
    if (!gpTrim) return "";
    var d = browseEnumDisplay(GRP, gpTrim);
    if (d === "—") d = gpTrim;
    return String(d).trim();
  }

  /** 汇总 pill：按格式 slug 稳定映射到 12 个色槽，减少不同 slug 撞色 */
  function pressFmtAggHueSlot(slug) {
    var k = filterHaystackPiece(slug == null ? "" : String(slug));
    var u = 2166136261 >>> 0;
    var qq;
    for (qq = 0; qq < k.length; qq++)
      u = Math.imul(u ^ k.charCodeAt(qq), 16777619) >>> 0;
    var n = u % 12;
    return n < 10 ? "0" + n : String(n);
  }

  /** 汇总行对齐：粗略计算「半宽等效格数」（ASCII≈1、常见日文/汉字区块≈2） */
  function aggDispSlots(str) {
    var s = String(str || "");
    var total = 0;
    var i = 0;
    while (i < s.length) {
      var cp = s.codePointAt(i);
      i += cp > 0xffff ? 2 : 1;
      var w = 1;
      if (cp >= 0x20 && cp <= 0x7e) w = 1;
      else if (
        cp === 0x3000 ||
        (cp >= 0x3040 && cp <= 0x30ff) ||
        (cp >= 0x3400 && cp <= 0x4dbf) ||
        (cp >= 0x4e00 && cp <= 0x9fff) ||
        (cp >= 0xf900 && cp <= 0xfaff) ||
        (cp >= 0xff00 && cp <= 0xffef) ||
        (cp >= 0x20000 && cp <= 0x2ffff)
      )
        w = 2;
      total += w;
    }
    return total;
  }

  /** 尾部补 ASCII 空格，使 aggDispSlots 达到 targetSlots（与同列其它 pill 拉齐） */
  function aggPadTrailingToSlots(str, targetSlots) {
    var tgt =
      typeof targetSlots === "number" && targetSlots > 0
        ? targetSlots
        : 0;
    var out = String(str || "");
    while (aggDispSlots(out) < tgt) out += "\u0020";
    return out;
  }

  /** 与作品卡片共用压制信息的格式和次序。 */
  function gatherPressAggSpecs(row, fmCols) {
    return window.NimdaPressSummary.aggregate(getOrderedTags(row), {
      formatOrder: fmCols, display: browseEnumDisplay,
    });
  }

  /** 同格式的压制组按展示顺序排序（多组字母序；分隔 \\u0001）。 */
  function sortComparablePressFormatGroups(r, fm) {
    const want =
      fm == null ? "" : String(fm).trim();
    if (!want) return "";
    const ordered = getOrderedTags(r);
    var bits = [];
    var ii;
    for (ii = 0; ii < ordered.length; ii++) {
      const pc = pressPairCells(ordered[ii]);
      const fmc =
        pc.fm == null ? "" : String(pc.fm).trim();
      var gpRaw = pc.gp;
      var gp =
        gpRaw == null || String(gpRaw).trim() === ""
          ? ""
          : String(gpRaw).trim();
      if (fmc !== want) continue;
      bits.push({
        gpTrim: gp,
        plain: nzForSort(pressGroupSortKey(gp)).toLowerCase(),
      });
    }
    bits.sort(function (aa, bb) {
      var paa = aa.plain;
      var pbb = bb.plain;
      var ezA = paa === "";
      var ezB = pbb === "";
      if (ezA !== ezB) return ezA ? 1 : -1;
      return paa.localeCompare(pbb, undefined, {
        numeric: true,
        sensitivity: "base",
      });
    });
    var outParts = [];
    var biJoin;
    for (biJoin = 0; biJoin < bits.length; biJoin++) {
      outParts.push(bits[biJoin].plain);
    }
    return outParts.join("\u0001");
  }

  /** 行内出现、但未列入配置的压制格式（按在行内标签序中首次出现排序） */
  function orphanPressFormatsForRow(row, fmColOrder) {
    var inCols = Object.create(null);
    var ci;
    for (ci = 0; ci < (fmColOrder || []).length; ci++) {
      var sc = fmColOrder[ci] == null ? "" : String(fmColOrder[ci]).trim();
      if (sc) inCols[sc] = true;
    }
    var out = [];
    var seen = Object.create(null);
    const ordered = getOrderedTags(row);
    var ii;
    for (ii = 0; ii < ordered.length; ii++) {
      var pc = pressPairCells(ordered[ii]);
      var fmc = pc.fm == null ? "" : String(pc.fm).trim();
      if (!fmc || inCols[fmc] || seen[fmc]) continue;
      seen[fmc] = true;
      out.push(fmc);
    }
    return out;
  }

  /** 视频收集汇总按配置中的格式顺序排序，未配置格式排在末尾 */
  function sortComparableAllPressFormats(row, fmColOrder) {
    if (!fmColOrder || !fmColOrder.length) return "";
    var acc = [];
    var ai;
    for (ai = 0; ai < fmColOrder.length; ai++) {
      var piece = sortComparablePressFormatGroups(row, fmColOrder[ai]);
      if (piece) acc.push(piece);
    }
    var orphans = orphanPressFormatsForRow(row, fmColOrder);
    for (ai = 0; ai < orphans.length; ai++) {
      var op = sortComparablePressFormatGroups(row, orphans[ai]);
      if (op) acc.push(op);
    }
    return acc.join("\u0002");
  }

  /** 只检索本行实际收集的格式、组和续行标题，避免匹配其他行的格式。 */
  function pressFilterHaystack(row) {
    return getOrderedTags(row).map(function (item) {
      const { fm, gp } = pressPairCells(item);
      if (!fm) return "";
      return [fm, browseEnumDisplay(FMT, fm), gp, gp && browseEnumDisplay(GRP, gp),
        item.segment === "continuation" && item.continuation_title].filter(Boolean).join(" ");
    }).join(" ");
  }

  function buildRowFilterBlob(pack) {
    const r = pack.row;
    const d = r.date || {};
    const blob = {};

    blob.__domainSlug = filterHaystackPiece(r.domain || "");
    blob.__releaseSlug = filterHaystackPiece(r.release_type || "");
    blob.__countrySlug = filterHaystackPiece(r.country || "");

    blob.domain =
      filterHaystackPiece(browseEnumDisplay("domain", r.domain)) +
      " " +
      filterHaystackPiece(r.domain);
    blob.release_type =
      filterHaystackPiece(browseEnumDisplay("release_type", r.release_type)) +
      " " +
      filterHaystackPiece(r.release_type);
    blob.date_start = collectionDateFilterHaystack(d.start);
    blob.date_end = collectionDateFilterHaystack(d.end);
    blob.country =
      filterHaystackPiece(browseEnumDisplay("country", r.country)) +
      " " +
      filterHaystackPiece(r.country);

    blob.name =
      filterHaystackPiece(r.name || "") +
      " " +
      filterHaystackPiece(pack.profile_label || "") +
      " " +
      filterHaystackPiece(r.yaml_source_rel || "");

    var mkParts = [];
    const mArr = Array.isArray(r.markers) ? r.markers : [];
    var mj;
    var mkSlugs = [];
    for (mj = 0; mj < mArr.length; mj++) {
      var mv = typeof mArr[mj] === "string" ? mArr[mj].trim() : "";
      if (!mv) continue;
      mkSlugs.push(filterHaystackPiece(mv));
      mkParts.push(filterHaystackPiece(browseEnumDisplay("markers", mv) + " " + mv));
    }
    blob.markers = mkParts.join(" ");
    blob.__markersSlugs = mkSlugs;

    if (pack.album) {
      blob.name += " " + filterHaystackPiece([
        r.catalog_title, r.original_title, r.album_code, r.artist, r.credit, r.circle, r.publisher, albumIssue(r),
        r.album_source_label, r.album_post_range, ...albumLabels[r.release_type],
      ].join(" "));
      blob[SHEET_PRESS_AGG_SORT_KEY] = filterHaystackPiece([
        r.album_collection_summary, r.album_collection_summary_zh, r.album_resolution, r.album_source_label,
        r.album_post_range, ...(r.album_formats || []), r.album_format,
      ].join(" "));
      return blob;
    }

    blob[SHEET_PRESS_AGG_SORT_KEY] = filterHaystackPiece(pressFilterHaystack(r));
    return blob;
  }

  function syncSheetFiltersFromInputs() {
    var active = Object.create(null);
    arrSlice
      .call($view.querySelectorAll("[data-filter-key].sheet-col-filter"))
      .forEach(function (el) {
        var fk = el.getAttribute("data-filter-key");
        if (!fk) return;
        if (el.type === "checkbox") return;
        var need = filterHaystackPiece(el.value);
        if (!need) return;
        active[fk] = { filterKind: "substr", needle: need };
      });
    var enumAcc = Object.create(null);
    arrSlice
      .call($view.querySelectorAll("input.sheet-enum-filter-cb[data-filter-key]"))
      .forEach(function (ecb) {
        var fkEb = ecb.getAttribute("data-filter-key");
        if (!fkEb || !ecb.checked) return;
        var slugV = filterHaystackPiece(
          ecb.value == null ? "" : String(ecb.value),
        );
        if (!slugV) return;
        if (!enumAcc[fkEb]) enumAcc[fkEb] = [];
        enumAcc[fkEb].push(slugV);
      });
    var fkEn;
    for (fkEn in enumAcc) {
      if (!Object.prototype.hasOwnProperty.call(enumAcc, fkEn)) continue;
      if (enumAcc[fkEn].length)
        active[fkEn] = { filterKind: "enumAny", vals: enumAcc[fkEn] };
    }
    return active;
  }

  function applySheetFilters() {
    if (!$view) return;
    var active = syncSheetFiltersFromInputs();
    var rows = arrSlice.call($view.querySelectorAll("tbody tr.sheet-row"));
    var total = rows.length;
    var vis = 0;
    var pinned = 0;
    var fkList = Object.keys(active);
    var hasFilter = fkList.length > 0;
    var ri;
    for (ri = 0; ri < rows.length; ri++) {
      var tr = rows[ri];
      if (tr.getAttribute("data-sheet-pinned-new") === "1") {
        tr.style.display = "";
        vis++;
        pinned++;
        continue;
      }
      if (!hasFilter) {
        tr.style.display = "";
        vis++;
        continue;
      }
      var raw = tr.getAttribute("data-sheet-fblob");
      if (!raw) {
        tr.style.display = "none";
        continue;
      }
      var blob;
      try {
        blob = JSON.parse(decodeURIComponent(raw));
      } catch (e) {
        tr.style.display = "";
        vis++;
        continue;
      }
      var ok = true;
      var fi;
      for (fi = 0; fi < fkList.length; fi++) {
        var fk = fkList[fi];
        var spec = active[fk];
        if (!spec || !spec.filterKind) continue;
        if (spec.filterKind === "substr") {
          var haySub = blob[fk];
          if (
            haySub == null ||
            String(haySub).indexOf(spec.needle) === -1
          ) {
            ok = false;
            break;
          }
          continue;
        }
        if (spec.filterKind === "enumAny") {
          if (fk === "domain") {
            if (
              !rowSlugSetIntersects(spec.vals, [
                blob.__domainSlug || "",
              ])
            ) {
              ok = false;
              break;
            }
            continue;
          }
          if (fk === "release_type") {
            if (
              !rowSlugSetIntersects(spec.vals, [
                blob.__releaseSlug || "",
              ])
            ) {
              ok = false;
              break;
            }
            continue;
          }
          if (fk === "country") {
            if (
              !rowSlugSetIntersects(spec.vals, [
                blob.__countrySlug || "",
              ])
            ) {
              ok = false;
              break;
            }
            continue;
          }
          if (fk === "markers") {
            if (
              !rowSlugSetIntersects(
                spec.vals,
                Array.isArray(blob.__markersSlugs)
                  ? blob.__markersSlugs
                  : [],
              )
            ) {
              ok = false;
              break;
            }
            continue;
          }
          ok = false;
          break;
        }
      }
      tr.style.display = ok ? "" : "none";
      if (ok) vis++;
    }
    var onlyImages = active.domain && active.domain.vals && active.domain.vals.length === 1 && active.domain.vals[0] === "image";
    if (isAlbumScope() || (lastBrowsePayload && lastBrowsePayload.albumsOnly) || onlyImages) {
      updateSheetHeader("date_start", "发行日期");
    } else {
      updateSheetHeader("date_start", enumSectionTh("date_start", "开播"));
    }
    var hint = document.getElementById("sheet-filter-hint");
    scheduleSheetColumnFit();
    if (!hint) return;
    var pinnedHint = pinned ? "待保存新增 " + pinned + " 行已置顶（不受筛选影响）" : "";
    if (!isAlbumScope() && dirtyRows.size) {
      pinnedHint += (pinnedHint ? " · " : "") + "已编辑 " + dirtyRows.size + " 行，保存包括被筛选隐藏的修改";
    }
    if (!hasFilter || !total) {
      hint.textContent = pinnedHint;
      return;
    }
    hint.textContent =
      "筛选后可见 " +
      vis +
      " / " +
      total +
      " 行（列标题右侧 ▼：枚举勾选任一；文本为包含；清空该列即取消条件）" +
      (pinnedHint ? "；" + pinnedHint : "");
  }

  function updateSheetHeader(key, label) {
    var th = $view.querySelector('th[data-col-key="' + key + '"]');
    if (!th) return;
    var sort = th.querySelector(".sheet-th-sort");
    var filter = th.querySelector(".sheet-filter-trigger");
    var text = label + (sheetSortKey === key ? (sheetSortDir > 0 ? " ▲" : " ▼") : "");
    if (sort && sort.textContent !== text) sort.textContent = text;
    if (filter) filter.setAttribute("aria-label", label);
  }

  function syncFilterPersistedFromEnumKey(k) {
    var valsAcc = [];
    var allCb = arrSlice.call(
      $view.querySelectorAll("input.sheet-enum-filter-cb[data-filter-key]"),
    );
    var ic;
    for (ic = 0; ic < allCb.length; ic++) {
      if (String(allCb[ic].getAttribute("data-filter-key")) !== String(k))
        continue;
      if (!allCb[ic].checked) continue;
      var vv = filterHaystackPiece(
        allCb[ic].value == null ? "" : String(allCb[ic].value),
      );
      if (vv) valsAcc.push(vv);
    }
    if (valsAcc.length) persistedSheetFilters[k] = JSON.stringify(valsAcc);
    else delete persistedSheetFilters[k];
  }

  function syncFilterPersistedFromEl(t) {
    var kEl = t.getAttribute("data-filter-key");
    if (!kEl) return;
    if (filterHaystackPiece(t.value)) persistedSheetFilters[kEl] = t.value;
    else delete persistedSheetFilters[kEl];
  }

  function bindSheetFiltersOnce() {
    if (sheetFilterListenersBound) return;
    sheetFilterListenersBound = true;
    function onFilter(ev) {
      var tf = ev.target;
      if (!tf || !tf.getAttribute || typeof tf.closest !== "function") return;
      if (!$view.contains(tf)) return;
      if (tf.classList && tf.classList.contains("sheet-enum-filter-cb")) {
        var kk = tf.getAttribute("data-filter-key");
        if (!kk) return;
        syncFilterPersistedFromEnumKey(kk);
        applySheetFilters();
        return;
      }
      if (!tf.classList || !tf.classList.contains("sheet-col-filter"))
        return;
      if (!tf.getAttribute("data-filter-key")) return;
      syncFilterPersistedFromEl(tf);
      applySheetFilters();
    }
    listen($view, "input", onFilter);
    listen($view, "change", onFilter);
  }

  /** 视频收集汇总按格式着色，同一行的压制信息等宽对齐。 */
  function renderPressAggregateColumnCell(
    row,
    fmCols,
    rowIndexNum,
    yamlRelEsc,
  ) {
    yamlRelEsc = yamlRelEsc == null ? "" : String(yamlRelEsc);
    fmCols = fmCols || [];

    var specs = gatherPressAggSpecs(row, fmCols);
    if (!specs.length) {
      if (sheetEditMode) {
        return (
          '<div class="tag-row tag-row-press-agg" aria-label="收集汇总">' +
          '<span class="cell-empty">—</span>' +
          renderPressAddButton(rowIndexNum, yamlRelEsc) +
          "</div>"
        );
      }
      return '<span class="cell-empty">—</span>';
    }

    var maxSlots = 0;
    var si;
    for (si = 0; si < specs.length; si++) {
      maxSlots = Math.max(maxSlots, aggDispSlots(specs[si].plainLine));
    }

    var rowOpen = '<div class="tag-row tag-row-press-agg" aria-label="收集汇总">';
    var hInner = "";

    var lastContBiAg = null;
    var qi;
    for (qi = 0; qi < specs.length; qi++) {
      var sp = specs[qi];
      var itCellAg = sp.itCellAg;
      var fmSlugP = sp.fmSlugP;
      var gpTrimP = sp.gpTrimP;
      var plainLinePad = aggPadTrailingToSlots(sp.plainLine, maxSlots);

      const isContinAg = itCellAg.segment === "continuation";
      var tipStrAg = "";
      if (isContinAg) {
        var partsCtAg = ["续行"];
        if (itCellAg.continuation_title)
          partsCtAg.push(String(itCellAg.continuation_title));
        partsCtAg.push(String(fmSlugP) + " / " + (gpTrimP || "—"));
        partsCtAg.push(pressConnectionTooltipText(row, itCellAg));
        tipStrAg = esc(partsCtAg.join(" · "));
        var biIxAg =
          typeof itCellAg.continuation_index === "number"
            ? itCellAg.continuation_index
            : 0;
        if (lastContBiAg !== null && biIxAg !== lastContBiAg) {
          hInner += '<span class="pill-gap" aria-hidden="true"></span>';
        }
        lastContBiAg = biIxAg;
      } else {
        lastContBiAg = null;
        tipStrAg = esc(
          "主行 · " +
            String(fmSlugP) +
            " / " +
            (gpTrimP || "—") +
            " · " +
            pressConnectionTooltipText(row, itCellAg),
        );
      }

      var tintAg = pressFormatTintKey(fmSlugP);
      var slotAg = pressFmtAggHueSlot(fmSlugP);
      var aggKindCls = sheetEditMode ? " pill-press-agg-ed" : " pill-press-agg-plain";
      var baseClsAg =
        "pill pill-pair pill-press-agg fmt-agg-s" +
        slotAg +
        aggKindCls +
        pressConnectionClass(row, itCellAg);

      hInner +=
        '<span class="' +
        baseClsAg +
        '" data-fmt-tint="' +
        esc(tintAg) +
        '" title="' +
        tipStrAg +
        '"' +
        pressItemEditAttrs(rowIndexNum, yamlRelEsc, sp._sourceOrd) +
        ">";
      hInner +=
        '<span class="pill-agg-fmt-gp pill-equal-pre">' +
        esc(plainLinePad) +
        "</span>";
      hInner += renderPressOpenFolderButton(row, itCellAg);
      hInner += "</span>";
    }

    return rowOpen + hInner + renderPressAddButton(rowIndexNum, yamlRelEsc) + "</div>";
  }

  function renderMarkerSelects(markers, rowIndexNum, yamlRelEsc) {
    yamlRelEsc = yamlRelEsc == null ? "" : String(yamlRelEsc);
    markers = markers || [];
    if (!Array.isArray(markers) || !markers.length) {
      return '<span class="cell-empty">—</span>';
    }
    var stackCls = sheetEditMode
      ? "tag-row markers-enum-stack"
      : "tag-row markers-plain-stack";
    let h = '<div class="' + stackCls + '" aria-label="Markers">';
    markers.forEach(function (m, mi) {
      if (typeof m !== "string" || !String(m).trim()) return;
      const mv = String(m).trim();
      var mkExtras = "";
      if (sheetEditMode && rowIndexNum != null && !Number.isNaN(Number(rowIndexNum))) {
        mkExtras =
          'data-sheet-iif="' +
          esc(String(rowIndexNum)) +
          '" data-yaml-rel="' +
          yamlRelEsc +
          '" data-marker-i="' +
          String(mi) +
          '" ';
      }
      h +=
        '<div class="enum-stack-cell">' +
        '<span class="pill pill-marker" title="' +
        esc(mv) +
        '">' +
        renderEnumSelect("markers", mv, mkExtras) +
        "</span>" +
        "</div>";
    });
    h += "</div>";
    return h;
  }

  function renderAlbumRow(pack) {
    const row = pack.row;
    const id = esc(row.album_id);
    const name = esc(row.name);
    const credit = esc([albumIssue(row), row.credit || row.artist || row.circle || row.publisher,
      row.album_source_label, row.album_post_range].filter(Boolean).join(" · "));
    const facts = esc(encodeURIComponent(JSON.stringify(buildRowFilterBlob(pack))));
    const summary = albumDescription(row).split(" · ").map(part => "<span>" + esc(part) + "</span>").join(" · ");
    return '<tr class="sheet-row sheet-album-row" data-album-id="' + id + '" data-sheet-fblob="' + facts + '">' +
      '<td class="col-tax" data-col-key="domain">' + esc(browseEnumDisplay("domain", row.domain)) + '</td>' +
      '<td class="col-tax" data-col-key="release_type">' + esc(browseEnumDisplay("release_type", row.release_type)) + '</td>' +
      '<td class="col-date" data-col-key="date_start">' + esc(displayCollectionDate(row.date && row.date.start) || "—") + '</td>' +
      (isAlbumScope() ? "" : '<td class="col-date" data-col-key="date_end">—</td><td class="col-tax" data-col-key="country">—</td>') +
      '<td class="col-name" data-col-key="name" title="' + name + '">' +
        '<button type="button" class="sheet-work-name-link" data-action="album-details" data-album-id="' + id + '">' + name + '</button>' +
        (credit ? '<span class="sheet-album-credit">' + credit + '</span>' : "") + '</td>' +
      '<td class="cell-tags" data-col-key="markers">' + esc(browseEnumDisplay("markers", row.markers[0])) + '</td>' +
      '<td class="cell-tags cell-tags-press cell-press-aggregate" data-col-key="' + SHEET_PRESS_AGG_SORT_KEY + '">' +
        '<button type="button" data-action="album-versions" data-album-id="' + id + '" ' +
          'class="sheet-work-name-link sheet-album-summary" title="查看收集版本和来源">' + summary +
          '</button></td></tr>';
  }

  function renderFlatTable(groups, albums) {
    bindSheetSortingOnce();
    bindSheetFilterPopoversOnce();
    bindSheetInlineEditOnce();
    if (sheetSortKey === "idx") {
      sheetSortKey = null;
    }
    if ($chkEdit) sheetEditMode = !isAlbumScope() && !!$chkEdit.checked;

    let flat = buildBrowseFlatPacks(groups);
    albumChinese = context.albumLanguage?.() === "zh";
    const fmCols = derivePressFormatColumns(flat);
    (albums || []).forEach(function (album) {
      flat.push({ album: true, row: Object.assign({}, album, {
        domain: "image", release_type: albumType(album), markers: [albumState(album)],
      }) });
    });
    sheetRenderFmColsRef = fmCols;
    if (scopeOrder && (!localPreview || isAlbumScope())) {
      flat = flat.filter(pack => {
        const row = pack.row;
        const key = pack.album ? "album:" + row.album_id : sheetRowKey(row.yaml_source_rel, row.index_in_file);
        pack.libraryRank = scopeOrder.get(key);
        return pack.libraryRank != null || row._isNew;
      });
    }
    flat.sort(compareFlatPack);

    let h =
      '<div class="sheet-wrap"><table class="sheet' +
      (sheetEditMode ? " sheet-editing" : "") +
      '" role="table">' +
      renderSheetColGroup() +
      "<thead><tr>" +
      sortThWithFilter(
        "domain",
        "domain",
        "大类",
        "domain",
        "大类…",
      ) +
      sortThWithFilter(
        "release_type",
        "release_type",
        "发行形态",
        "release_type",
        "发行形态…",
      ) +
      sortThWithFilter("date_start", "date_start", "开播", null, "开播 / 发行日期…") +
      (isAlbumScope() ? "" : sortThWithFilter("date_end", "date_end", "完结", null, "完结…") +
        sortThWithFilter("country", "country", "国家", "country", "国家…")) +
      sortThWithFilter(
        "name",
        "name",
        "作品",
        null,
        "作品 / 作者 / 社团 / 番号 / 来源 / 号段 / 数据文件名…",
      ) +
      sortThWithFilter(
        "markers",
        "markers",
        "收集标记",
        "markers",
        "标记…",
      ) +
      sortThWithFilter(
        SHEET_PRESS_AGG_SORT_KEY,
        null,
        "收集汇总",
        null,
        "压制组 / 格式 / 图片数量 / 版本…",
      );

    h += '</tr></thead><tbody>';

    let i;
    for (i = 0; i < flat.length; i++) {
      const pack = flat[i];
      if (pack.album) {
        h += renderAlbumRow(pack);
        continue;
      }
      const r = pack.row;
      const d = r.date || {};
      const iifStr = String(Number(r.index_in_file));
      var yrAttr = esc(String(r.yaml_source_rel == null ? "" : r.yaml_source_rel));
      const enumRowAttr =
        'data-sheet-iif="' + esc(iifStr) + '" data-yaml-rel="' + yrAttr + '"';
      var fbAttr = encodeURIComponent(
        JSON.stringify(buildRowFilterBlob(pack)),
      );

      h +=
        '<tr class="sheet-row' +
        (r._isNew ? " sheet-row-new" : "") +
        '" data-sheet-pinned-new="' + (isUnsavedNewRow(r) ? "1" : "0") +
        '" data-sheet-iif="' +
        esc(iifStr) +
        '" data-yaml-rel="' +
        yrAttr +
        '" data-sheet-fblob="' +
        fbAttr +
        '">';
      h +=
        '<td class="col-tax" data-col-key="domain" title="' +
        esc(pack.profile_label) +
        '">' +
        renderEnumSelect(
          "domain",
          r.domain,
          enumRowAttr + ' data-field="domain"',
        ) +
        "</td>";
      h +=
        '<td class="col-tax" data-col-key="release_type">' +
        renderEnumSelect(
          "release_type",
          r.release_type,
          enumRowAttr + ' data-field="release_type"',
        ) +
        "</td>";
      if (!sheetEditMode) {
        h +=
          '<td class="col-date" data-col-key="date_start">' + esc(displayCollectionDate(d.start)) + "</td>" +
          '<td class="col-date" data-col-key="date_end">' + esc(displayCollectionDate(d.end)) + "</td>";
      } else {
        h +=
          '<td class="col-date" data-col-key="date_start">' +
          renderSheetScalarField("date_start", d.start || "", r.index_in_file, yrAttr) +
          "</td>" +
          '<td class="col-date" data-col-key="date_end">' +
          renderSheetScalarField("date_end", d.end || "", r.index_in_file, yrAttr) +
          "</td>";
      }
      var rowDeleteInline = "";
      if (sheetEditMode) {
        rowDeleteInline =
          '<button type="button" class="row-delete-btn row-delete-inline-btn" title="删除此行" aria-label="删除此行" data-action="delete-row" data-sheet-iif="' +
          esc(iifStr) +
          '" data-yaml-rel="' +
          yrAttr +
          '">删除</button>';
      }
      h +=
        '<td class="col-tax" data-col-key="country">' +
        renderEnumSelect(
          "country",
          r.country,
          enumRowAttr + ' data-field="country"',
        ) +
        '</td><td class="col-name" data-col-key="name" title="' +
        esc(String(r.name || "")) +
        '">' +
        renderWorkNameField(r, yrAttr) +
        (r._isNew ? '<span class="sheet-new-work-badge">' +
          (r._persistedPendingRefresh ? "已保存，待刷新" : "待保存") + '</span>' : "") +
        rowDeleteInline +
        "</td>";
      h +=
        '<td class="cell-tags" data-col-key="markers">' +
        renderMarkerSelects(r.markers || [], r.index_in_file, yrAttr) +
        "</td>" +
        '<td class="cell-tags cell-tags-press cell-press-aggregate" data-col-key="' +
        esc(SHEET_PRESS_AGG_SORT_KEY) +
        '">' +
        renderPressAggregateColumnCell(
          r,
          fmCols,
          r.index_in_file,
          yrAttr,
        ) +
        "</td>";
      h += "</tr>";
    }

    if (!flat.length) {
      h +=
        '<tr><td colspan="' +
        String(sheetColumns().length) +
        "\" class=\"cell-empty\">—</td></tr>";
    }

    h += "</tbody></table></div>";
    return h;
  }

  var arrSlice = Array.prototype.slice;
  var browseSaveBound = false;
  var browseSaving = false;
  var browseLoading = false;

  function beginBrowseLoad() {
    if (browseSaving || browseLoading) {
      setStatus("正在保存或载入数据，请完成后再切换数据源。", true);
      return false;
    }
    if (!canChangeCatalog() && !window.confirm("表格有未保存的修改。载入成功后将丢弃这些草稿，确定继续？")) return false;
    browseLoading = true;
    $view.inert = true;
    syncSaveToolbar();
    return true;
  }

  function finishBrowseLoad() {
    browseLoading = false;
    $view.inert = false;
    syncSaveToolbar();
  }

  function syncSaveToolbar() {
    if (!$btnSaveYaml) return;
    sheetEditMode = !isAlbumScope() && !!$chkEdit?.checked;
    if ($chkEdit) $chkEdit.disabled = browseSaving || browseLoading || localPreview;
    if (browseSaving || browseLoading) {
      $btnSaveYaml.disabled = true;
      $btnSaveYaml.title = browseSaving ? "正在保存，请勿重复提交" : "正在载入数据";
      if ($btnAddRow) $btnAddRow.disabled = true;
      return;
    }
    if (!isTableActive() || localPreview) {
      $btnSaveYaml.disabled = true;
      if ($btnAddRow) $btnAddRow.disabled = true;
      return;
    }
    if ($btnAddRow) {
      var addAllowedWithoutPayload = hasWritableDbConfigForNewRow();
      $btnAddRow.disabled = !addAllowedWithoutPayload;
      $btnAddRow.title = addAllowedWithoutPayload
        ? "打开新增作品表单，确认后加入待保存列表"
        : "请先读取包含 paths.filesystem_root 的配置";
    }
    if (!lastBrowsePayload || !lastBrowsePayload.ok || lastBrowsePayload.albumsOnly) {
      $btnSaveYaml.disabled = true;
      $btnSaveYaml.title = "";
      return;
    }
    var sg = lastBrowsePayload.save;
    var allow = !!(sg && sg.enabled);
    $btnSaveYaml.disabled = !sheetEditMode || !allow;
    if ($btnAddRow) {
      $btnAddRow.disabled = !allow;
      $btnAddRow.title = allow
        ? "打开新增作品表单，确认后加入待保存列表"
        : ((sg && sg.reason) || "不可新增");
    }
    if (allow) {
      if (sg.multi_file && sg.target_paths && sg.target_paths.length > 1) {
        $btnSaveYaml.title =
          "写入 " +
          sg.target_paths.length +
          " 个 YAML（按数据文件拆分保存）";
      } else {
        $btnSaveYaml.title = sg.target_path ? "写入：" + sg.target_path : "保存到磁盘";
      }
    } else {
      $btnSaveYaml.title = (sg && sg.reason) || "不可保存";
    }
  }

  function gatherBrowseSaveRows() {
    var rows = [];
    var newRows = [];
    if (!lastBrowsePayload || !lastBrowsePayload.profile_groups) {
      return { rows: rows, new_rows: newRows };
    }
    var groups = lastBrowsePayload.profile_groups;
    var gix;
    for (gix = 0; gix < groups.length; gix++) {
      var gx = groups[gix];
      var rowList = gx.rows || [];
      var rj;
      for (rj = 0; rj < rowList.length; rj++) {
        var r = rowList[rj];
        var iif = parseInt(String(r.index_in_file), 10);
        if (!Number.isFinite(iif)) continue;
        var ysr = typeof r.yaml_source_rel === "string" ? r.yaml_source_rel : "";
        var tr = $view.querySelector(
          'tr.sheet-row[data-sheet-iif="' +
            esc(String(iif)) +
            '"][data-yaml-rel="' +
            esc(ysr) +
            '"]',
        );
        // An edited row can leave the global search while its draft is
        // pending. Its payload remains writable with the original source hash.
        if (!tr && !r._isNew && !dirtyRows.has(r)) continue;
        // New drafts remain part of the save even if a view/filter did not
        // materialize their row. The payload is their source of truth.
        if (!tr) tr = { querySelector: function () { return null; }, querySelectorAll: function () { return []; } };

        var sd = tr.querySelector('input[data-field="date_start"]');
        var ed = tr.querySelector('input[data-field="date_end"]');
        var nmNode = tr.querySelector('input[data-field="name"]');
        var sdSel = tr.querySelector('select[data-field="domain"]');
        var rtSel = tr.querySelector('select[data-field="release_type"]');
        var cySel = tr.querySelector('select[data-field="country"]');

        var ordered = [];
        try {
          ordered = JSON.parse(JSON.stringify(r.collectioned_ordered || []));
        } catch (_unused) {
          ordered = [];
        }

        var markersOut;
        var markerNodes = arrSlice.call(tr.querySelectorAll("select[data-marker-i]"));
        if (markerNodes.length) {
          markerNodes.sort(function (a, b) {
            var na = parseInt(a.getAttribute("data-marker-i"), 10);
            var nb = parseInt(b.getAttribute("data-marker-i"), 10);
            return (Number.isNaN(na) ? 0 : na) - (Number.isNaN(nb) ? 0 : nb);
          });
          markersOut = [];
          var mk;
          for (mk = 0; mk < markerNodes.length; mk++) {
            var vx = markerNodes[mk].value == null ? "" : String(markerNodes[mk].value).trim();
            if (vx) markersOut.push(vx);
          }
        } else {
          markersOut = Array.isArray(r.markers) ? r.markers.slice() : [];
        }

        var patch = {
          index_in_file: iif,
          yaml_source_rel: ysr,
          domain: sdSel ? String(sdSel.value).trim() : String(r.domain || "").trim(),
          release_type: rtSel ? String(rtSel.value).trim() : String(r.release_type || "").trim(),
          country: cySel ? String(cySel.value).trim() : String(r.country || "").trim(),
          name: nmNode ? String(nmNode.value) : String(r.name || ""),
          date: {
            start: sd ? String(sd.value || "").trim() : ((r.date && r.date.start) || ""),
            end: ed ? String(ed.value || "").trim() : ((r.date && r.date.end) || ""),
          },
          markers: markersOut,
          collectioned_ordered: ordered,
          path: typeof r.path === "string" ? r.path : "",
        };
        if (r._isNew) {
          newRows.push(patch);
        } else {
          var sourceHash = sourceHashForRow(r);
          if (sourceHash) patch.source_sha256 = sourceHash;
          rows.push(patch);
        }
      }
    }
    return { rows: rows, new_rows: newRows };
  }

  function bindBrowseSaveOnce() {
    if (browseSaveBound || !$btnSaveYaml) return;
    browseSaveBound = true;
    listen($btnSaveYaml, "click", function () {
      void doSaveBrowseYaml();
    });
  }

  async function doSaveBrowseYaml() {
    if (browseSaving || browseLoading || !isTableActive() || localPreview) return;
    bindBrowseSaveOnce();
    if (!lastBrowsePayload || !lastBrowsePayload.save || !lastBrowsePayload.save.enabled) {
      var r0 =
        lastBrowsePayload && lastBrowsePayload.save && lastBrowsePayload.save.reason
          ? lastBrowsePayload.save.reason
          : "当前不可保存（请通过「加载DB数据」按钮浮层载入）。";
      setStatus(r0, true);
      return;
    }
    if (!sheetEditMode) {
      setStatus("请先勾选「编辑模式」再保存。", true);
      return;
    }
    var collected;
    var newRows;
    var deletedRows;
    try {
      var gathered = gatherBrowseSaveRows();
      collected = gathered.rows || [];
      newRows = gathered.new_rows || [];
      deletedRows = deletedRowsForSave();
    } catch (err) {
      setStatus("收集表格数据失败：" + (err.message || String(err)), true);
      return;
    }
    if (!collected.length && !newRows.length && !deletedRows.length) {
      setStatus(
        "当前没有收集到可保存的数据变更。请先通过「加载DB数据」浮层载入 DB 数据后再保存；不要使用仅上传预览。仍异常请 Ctrl+F5。",
        true,
      );
      return;
    }
    /* path 不写进 body：始终以服务端配置的 resolved YAML 为准，避免 Windows 盘符大小写等与 JSON 比对失败 */
    var body = { rows: collected, new_rows: newRows, deleted_rows: deletedRows };
    const onSaved = scope?.onSaved;
    browseSaving = true;
    syncSaveToolbar();
    var previousInert = $view.inert;
    $view.inert = true;
    setStatus("保存中…", false);
    try {
      var out = await fetchJson("/api/browse/save", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify(body),
      });
      if (!out.data || !out.data.ok) {
        setStatus(
          (out.data && out.data.error)
            ? String(out.data.error)
            : "保存失败（HTTP " + out.res.status + "）",
          true,
        );
        return;
      }
      var w = out.data.writes || [];
      var msgHist =
        w.length === 1
          ? String(w[0].history_file || "新建文件")
          : w.length + " 个备份文件（History）";
      // A confirmed save must never leave its old new_rows executable when
      // the following reload fails; retrying them would append duplicates.
      dirtyRows.clear();
      lastBrowsePayload.save.enabled = false;
      lastBrowsePayload.save.reason = "本次数据已写入。请重新加载 DB 数据后再编辑，避免重复新增。";
      (lastBrowsePayload.profile_groups || []).forEach(function (group) {
        (group.rows || []).forEach(function (row) {
          if (row._isNew) row._persistedPendingRefresh = true;
        });
      });
      if (newRows.length) {
        lastDbCatalogLoadedPaths = null;
        if ($meta) $meta.textContent = "";
      }
      const refreshed = await reloadBrowseAfterSave();
      if (!disposed) onSaved?.();
      if (refreshed) {
        setStatus("已保存 · " + msgHist + " · 已刷新列表。", false);
      } else {
        renderPayload(lastBrowsePayload, true);
        setStatus("数据已经保存，但刷新列表失败。请使用「加载DB数据」重新载入，不要重复新增。", true);
      }
    } catch (err2) {
      setStatus("保存请求异常：" + (err2.message || String(err2)), true);
    } finally {
      browseSaving = false;
      $view.inert = previousInert;
      syncSaveToolbar();
    }
  }

  /** @param preserveSheetSort 为 true 时保留当前排序列与升降序（表头排序、勾选编辑模式重绘时使用） */
  function renderPayload(data, preserveSheetSort, projectionOnly = false) {
    if (disposed) return;
    albumRowsDirty = false;
    if (!data.ok) {
      lastBrowsePayload = null;
      sheetSortKey = null;
      sheetSortDir = 1;
      persistedSheetFilters = Object.create(null);
      deletedSheetRows = Object.create(null);
      setStatus(data.error || "未知错误", true);
      $view.innerHTML = "";
      syncSaveToolbar();
      return;
    }
    if (!projectionOnly) {
      if (lastBrowsePayload !== data) dirtyRows.clear();
      lastBrowsePayload = data;
    }
    if (!preserveSheetSort) {
      sheetSortKey = null;
      sheetSortDir = 1;
      persistedSheetFilters = Object.create(null);
      deletedSheetRows = Object.create(null);
    }
    if (isAlbumScope() && !projectionOnly) return renderCurrentSheet();
    setStatus("", false);
    const groups = data.profile_groups || [];
    const albums = data.album_rows || [];
    if (!groups.length && !albums.length) {
      $view.innerHTML = data.album_error ? '<p class="status err" role="alert">' + esc(data.album_error) + '</p>' :
        '<p class="muted" role="status">没有符合条件的作品。</p>';
      syncSaveToolbar();
      return;
    }
    var saveNote = "";
    if (data.save && !data.save.enabled && data.save.reason) {
      saveNote =
        '<p class="save-blocked-banner" role="status">' +
        esc(String(data.save.reason)) +
        "</p>";
    }
    const hdr =
      (data.album_error ? '<p class="save-blocked-banner" role="alert">' + esc(data.album_error) + '</p>' : "") +
      saveNote +
      '<span id="sheet-filter-hint" class="sheet-filter-hint" aria-live="polite"></span>';
    const blk = "profile-block profile-wrap animation-tv";
    $view.innerHTML =
      '<section class="' +
      blk +
      '">' +
      hdr +
      renderFlatTable(groups, albums) +
      "</section>";
    bindBrowseSaveOnce();
    bindSheetAddRowOnce();
    bindSheetEditActionsOnce();
    bindSheetFiltersOnce();
    bindSheetColumnResizeOnce();
    applySheetFilters();
    scheduleSheetColumnFit();
    syncSaveToolbar();
  }

  async function fetchJson(url, opts) {
    return context.fetchJson(url, opts);
  }

  function browseHttpFailHint(status, verb) {
    return window.NimdaCommon.httpErrorHint(status, verb);
  }

  function clearYamlPickUi() {
    yamlPickFiles = [];
    if ($yamlPickPanel) $yamlPickPanel.hidden = true;
    if ($yamlPickList) $yamlPickList.innerHTML = "";
    if ($yamlPickCount) $yamlPickCount.textContent = "0";
  }

  function setYamlPickCheckAll(on) {
    if (!$yamlPickList) return;
    var cbs = $yamlPickList.querySelectorAll("input.yaml-pick-cb");
    var ci;
    for (ci = 0; ci < cbs.length; ci++) cbs[ci].checked = !!on;
  }

  function refreshYamlPickFromInput() {
    if (!$yamlPickPanel || !$yamlPickList || !$yamlPickCount) return;
    var fl = $file && $file.files ? $file.files : null;
    if (!fl || !fl.length) {
      clearYamlPickUi();
      return;
    }
    yamlPickFiles = Array.prototype.slice.call(fl, 0);
    $yamlPickCount.textContent = String(yamlPickFiles.length);
    $yamlPickList.innerHTML = "";
    var ix;
    for (ix = 0; ix < yamlPickFiles.length; ix++) {
      var f = yamlPickFiles[ix];
      var li = document.createElement("li");
      li.className = "yaml-pick-row";
      var lab = document.createElement("label");
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "yaml-pick-cb";
      cb.checked = true;
      cb.dataset.idx = String(ix);
      var sp = document.createElement("span");
      sp.className = "yaml-pick-name";
      sp.textContent = f.name + "（" + f.size + " B）";
      lab.appendChild(cb);
      lab.appendChild(sp);
      li.appendChild(lab);
      $yamlPickList.appendChild(li);
    }
    $yamlPickPanel.hidden = false;
  }

  function collectCheckedYamlFiles() {
    if (!$yamlPickList || !yamlPickFiles.length) return [];
    var out = [];
    var cbs = $yamlPickList.querySelectorAll("input.yaml-pick-cb");
    var ci;
    for (ci = 0; ci < cbs.length; ci++) {
      if (!cbs[ci].checked) continue;
      var ix = parseInt(String(cbs[ci].getAttribute("data-idx") || ""), 10);
      if (!Number.isNaN(ix) && yamlPickFiles[ix]) out.push(yamlPickFiles[ix]);
    }
    return out;
  }

  async function uploadYamlFiles(fileArr) {
    if (!fileArr || !fileArr.length) return;
    if (!beginBrowseLoad()) return;
    try {
      await context.library.reload();
      var sumB = 0;
      var ni;
      for (ni = 0; ni < fileArr.length; ni++) sumB += fileArr[ni].size || 0;
      const sourceLabel =
        fileArr.length === 1
          ? fileArr[0].name + "（" + fileArr[0].size + " B）"
          : fileArr.length + " 个文件 · 共 " + sumB + " B";
      setStatus("解析中…", false);
      var fd = new FormData();
      var fi;
      for (fi = 0; fi < fileArr.length; fi++) {
        fd.append("file", fileArr[fi], fileArr[fi].name);
      }
      const out = await fetchJson("/api/browse", { method: "POST", body: fd });
      if (disposed) return;
      if (!out.res.ok || !out.data?.ok) {
        setStatus(out.data?.error || browseHttpFailHint(out.res.status, "解析"), true);
        return;
      }
      localPreview = true;
      if ($chkEdit) $chkEdit.checked = false;
      $meta.textContent = "文件预览 · " + sourceLabel + "（不应用作品库筛选）";
      renderPayload(out.data);
      lastDbCatalogLoadedPaths = null;
      clearRememberedDbCatalogLoad();
      clearYamlPickUi();
      if ($file) $file.value = "";
      closeDbCatalogPopover();
    } finally {
      finishBrowseLoad();
    }
  }

  function applyServerConfig(c) {
    if (lastServerConfig && currentDbCatalogScope() !== String(c.paths?.filesystem_root || "")) {
      invalidate();
      if (lastBrowsePayload?.save) {
        lastBrowsePayload.save.enabled = false;
        lastBrowsePayload.save.reason = "数据库目录已更改。请核对草稿并重新载入，避免写入其他数据库。";
      }
    }
    lastServerConfig = c && typeof c === "object" ? c : null;
    setBrowseEnumOptions(c.enum_options || {});
    setBrowseEnumLabels(c.enum_labels || {});
    setBrowseEnumSectionLabels(c.enum_section_labels || {});
    var crls = (c.paths && c.paths.catalog_yaml_relpaths) || [];
    lastCatalogYamlRels = Array.isArray(crls) ? crls.slice() : [];
    const en = !!(c.default_load && c.default_load.enabled);
    $btnDefault.disabled = !en;
    if ($btnDbCatalogRun) $btnDbCatalogRun.disabled = !en;
    if ($selDbCatalogLoadMode) $selDbCatalogLoadMode.disabled = !en;
    if (!en) closeDbCatalogPopover();
    syncSaveToolbar();
  }

  function renderDbCatalogList() {
    if (!$dbCatalogList || !$dbCatalogTotal) return;
    var rels = lastCatalogYamlRels || [];
    var remembered = readRememberedDbCatalogLoad();
    var rememberedSet = Object.create(null);
    if (remembered && remembered.mode === "paths") {
      remembered.paths.forEach(function (rel) {
        rememberedSet[rel] = true;
      });
    }
    $dbCatalogTotal.textContent = String(rels.length);
    $dbCatalogList.innerHTML = "";
    var ix;
    for (ix = 0; ix < rels.length; ix++) {
      var rel = normalizedCatalogRelKey(String(rels[ix] || ""));
      if (!rel) continue;
      var li = document.createElement("li");
      li.className = "yaml-pick-row";
      var lab = document.createElement("label");
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "yaml-pick-cb db-catalog-cb";
      cb.checked = remembered && remembered.mode === "all" ? true : !!rememberedSet[rel];
      cb.dataset.rel = rel;
      var sp = document.createElement("span");
      sp.className = "yaml-pick-name";
      sp.textContent = rel;
      lab.appendChild(cb);
      lab.appendChild(sp);
      li.appendChild(lab);
      $dbCatalogList.appendChild(li);
    }
  }

  function setDbCatalogCheckAll(on) {
    if (!$dbCatalogList) return;
    var cbs = $dbCatalogList.querySelectorAll("input.db-catalog-cb");
    var ci;
    for (ci = 0; ci < cbs.length; ci++) cbs[ci].checked = !!on;
  }

  function normalizedCatalogRelKey(s) {
    return String(s == null ? "" : s).replace(/\\/g, "/").trim().replace(/^\/+/g, "");
  }

  function currentDbCatalogScope() {
    return String(
      (lastServerConfig && lastServerConfig.paths && lastServerConfig.paths.filesystem_root) || "",
    );
  }

  function availableDbCatalogRelSet() {
    var set = Object.create(null);
    var rels = lastCatalogYamlRels || [];
    var i;
    for (i = 0; i < rels.length; i++) {
      var key = normalizedCatalogRelKey(rels[i]);
      if (key) set[key] = true;
    }
    return set;
  }

  function filterAvailableDbCatalogRels(paths) {
    var set = availableDbCatalogRelSet();
    var out = [];
    var seen = Object.create(null);
    var arr = Array.isArray(paths) ? paths : [];
    var i;
    for (i = 0; i < arr.length; i++) {
      var key = normalizedCatalogRelKey(arr[i]);
      if (!key || !set[key] || seen[key]) continue;
      seen[key] = true;
      out.push(key);
    }
    return out;
  }

  function rememberDbCatalogLoad(mode, paths) {
    try {
      var rec = {
        mode: mode === "all" ? "all" : "paths",
        paths: mode === "all" ? [] : filterAvailableDbCatalogRels(paths),
        filesystem_root: currentDbCatalogScope(),
        saved_at: new Date().toISOString(),
      };
      if (rec.mode === "paths" && !rec.paths.length) return;
      window.NimdaCommon.writePreference(LS_KEY_LAST_DB_CATALOG_LOAD, JSON.stringify(rec));
    } catch (_) {}
  }

  function clearRememberedDbCatalogLoad() {
    window.NimdaCommon.writePreference(LS_KEY_LAST_DB_CATALOG_LOAD, null);
  }

  function readRememberedDbCatalogLoad() {
    var raw = window.NimdaCommon.readPreference(LS_KEY_LAST_DB_CATALOG_LOAD) || "";
    if (!raw) return null;
    var rec = null;
    try {
      rec = JSON.parse(raw);
    } catch (_) {
      clearRememberedDbCatalogLoad();
      return null;
    }
    if (!rec || typeof rec !== "object") return null;
    if (String(rec.filesystem_root || "") !== currentDbCatalogScope()) return null;
    if (rec.mode === "all") return { mode: "all", paths: [] };
    var paths = filterAvailableDbCatalogRels(rec.paths);
    if (!paths.length) {
      clearRememberedDbCatalogLoad();
      return null;
    }
    return { mode: "paths", paths: paths };
  }

  /** 按列表从上到下收集已勾选的相对路径（与配置字符串一致） */
  function collectCheckedDbCatalogRels() {
    if (!$dbCatalogList) return [];
    var out = [];
    var cbs = $dbCatalogList.querySelectorAll("input.db-catalog-cb");
    var ci;
    for (ci = 0; ci < cbs.length; ci++) {
      if (!cbs[ci].checked) continue;
      var r = cbs[ci].getAttribute("data-rel");
      var nk = normalizedCatalogRelKey(r);
      if (nk !== "") out.push(nk);
    }
    return out;
  }

  /** 主区尚无表格时的说明 */
  // Catalog filters apply to the complete ordered result, never just the card
  // page. Column filters and draft edits are a second, in-memory layer.
  function isAlbumScope() { return scope?.kind === "albums"; }

  function canChangeCatalog() {
    return !browseLoading && !browseSaving && dirtyRows.size === 0 &&
      !Object.keys(deletedSheetRows).length &&
      !lastBrowsePayload?.profile_groups?.some(group => group.rows?.some(isUnsavedNewRow));
  }

  function invalidate() {
    stale = true;
    localPreview = false;
  }

  function hide() {
    closeDbCatalogPopover();
    closeAllSheetFilterPopovers();
    visible = false;
  }

  function show(next) {
    if (disposed) return;
    visible = true;
    const previous = scope;
    scope = next;
    const sort = next.kind + ":" + next.sort;
    if (lastQuerySort !== sort) sheetSortKey = null;
    lastQuerySort = sort;
    if (previous && previous.kind !== next.kind) persistedSheetFilters = Object.create(null);
    scopeOrder = new Map();
    if (isAlbumScope()) {
      next.ids.forEach((id, index) => scopeOrder.set("album:" + id, index));
      if (lastBrowsePayload && !localPreview && Array.isArray(next.rows)) onAlbumsChanged(next.rows);
    } else {
      next.items.forEach((item, index) => scopeOrder.set(item.album_id
        ? "album:" + item.album_id : sheetRowKey(item.ref.yaml_source_rel, item.ref.index_in_file), index));
    }
    if (!isAlbumScope() && !localPreview && (!lastBrowsePayload || stale)) {
      if (currentLoad || browseSaving || browseLoading) return;
      if (canChangeCatalog()) {
        currentLoad = loadLibrarySheet().finally(() => {
          currentLoad = null;
          if (visible && !disposed && !isAlbumScope() && lastBrowsePayload && stale) show(scope);
        });
        return;
      }
      setStatus("已保留表格草稿。请先保存或重新载入数据，再刷新作品。", true);
    }
    renderCurrentSheet();
  }

  function renderCurrentSheet() {
    if (isAlbumScope()) {
      // The Albums view already has the projection. Do not load the entire
      // video catalog or replace its editable payload for this read-only view.
      renderPayload({ ok: true, albumsOnly: true, album_rows: scope.rows }, true, true);
    } else if (lastBrowsePayload) renderPayload(lastBrowsePayload, true);
  }

  async function loadLibrarySheet() {
    if (!beginBrowseLoad()) return;
    stale = false;
    $view.innerHTML = '<p class="muted" role="status">正在读取作品表格…</p>';
    try {
      const albumOnly = $btnDefault.disabled;
      const out = albumOnly
        ? await fetchJson("/api/image-manager/list", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
        : await fetchJson("/api/browse/default", { method: "GET" });
      if (disposed) return;
      if (!out.res.ok || !out.data?.ok || (albumOnly && !Array.isArray(out.data.album_rows))) {
        throw new Error(out.data?.error || browseHttpFailHint(out.res.status, "加载表格"));
      }
      lastDbCatalogLoadedPaths = null;
      lastBrowsePayload = albumOnly
        ? { ok: true, albumsOnly: true, profile_groups: [], album_rows: out.data.album_rows }
        : out.data;
      if ($meta) $meta.textContent = "";
      if (!isAlbumScope()) renderCurrentSheet();
    } catch (error) {
      if (disposed) return;
      stale = true;
      lastBrowsePayload = null;
      const message = "加载作品表格失败：" + error.message + "。请刷新本地列表重试。";
      if (!isAlbumScope()) $view.innerHTML = '<p class="status err" role="alert">' + esc(message) + '</p>';
      setStatus(message, true);
    } finally {
      if (!disposed) finishBrowseLoad();
    }
  }

  /** 浮层内：下拉载入范围 +「载入」—— POST catalog 子集或 GET default 整库 */
  function runDbCatalogLoadFromUi() {
    var mode =
      $selDbCatalogLoadMode && $selDbCatalogLoadMode.value
        ? String($selDbCatalogLoadMode.value)
        : "picked";
    if (mode === "all") {
      return loadAllDbCatalogFromDefault();
    }
    return loadCheckedDbCatalogFromApi();
  }

  async function loadCheckedDbCatalogFromApi() {
    var paths = collectCheckedDbCatalogRels();
    if (!paths.length) {
      setStatus("请至少勾选一个 DB 数据文件。", true);
      return;
    }
    return loadDbCatalogPathsFromApi(paths);
  }

  async function loadDbCatalogPathsFromApi(paths) {
    paths = filterAvailableDbCatalogRels(paths);
    if (!paths.length) {
      setStatus("请至少勾选一个 DB 数据文件。", true);
      return;
    }
    if (!beginBrowseLoad()) return;
    setStatus("从 DB 读取所选数据…", false);
    try {
      var out = await fetchJson("/api/browse/catalog", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({ paths: paths }),
      });
      if (disposed) return;
      if (!out.res.ok || !out.data.ok) {
        setStatus(out.data.error || browseHttpFailHint(out.res.status, "加载"), true);
        return;
      }
      localPreview = stale = false;
      $meta.textContent = "已限定 " + paths.length + " 个作品文件 · 图集仍取自图集库";
      lastDbCatalogLoadedPaths = paths.slice();
      rememberDbCatalogLoad("paths", paths);
      clearYamlPickUi();
      if ($file) $file.value = "";
      renderPayload(out.data);
      closeDbCatalogPopover();
    } catch (errCat) {
      if (!disposed) setStatus("加载请求异常：" + (errCat.message || String(errCat)), true);
    } finally {
      if (!disposed) finishBrowseLoad();
    }
  }

  function renderSavedBrowsePayload(data) {
    // Preserve filters but discard deleted record indexes on successful reload.
    deletedSheetRows = Object.create(null);
    stale = false;
    renderPayload(data, true);
  }

  /** 保存成功后刷新：与子集载入一致则用 POST catalog，否则退回整库 GET default */
  async function reloadBrowseAfterSave() {
    try {
      if (lastDbCatalogLoadedPaths && lastDbCatalogLoadedPaths.length > 0) {
        var outSub = await fetchJson("/api/browse/catalog", {
          method: "POST",
          headers: { "Content-Type": "application/json; charset=utf-8" },
          body: JSON.stringify({ paths: lastDbCatalogLoadedPaths }),
        });
        if (!outSub.res.ok || !outSub.data.ok) {
          setStatus(outSub.data.error || browseHttpFailHint(outSub.res.status, "刷新"), true);
          return false;
        }
        renderSavedBrowsePayload(outSub.data);
        return true;
      }
      setStatus("从 DB 重新读取数据中…", false);
      var outAll = await fetchJson("/api/browse/default", { method: "GET" });
      if (!outAll.res.ok || !outAll.data.ok) {
        setStatus(outAll.data.error || browseHttpFailHint(outAll.res.status, "刷新"), true);
        return false;
      }
      renderSavedBrowsePayload(outAll.data);
      return true;
    } catch (errRf) {
      setStatus("刷新请求异常：" + (errRf.message || String(errRf)), true);
      return false;
    }
  }

  /** 与服务端 GET /api/browse/default 对齐：整库载入，保存刷新走整库 */
  async function loadAllDbCatalogFromDefault() {
    if (!$btnDefault || $btnDefault.disabled) {
      setStatus("当前配置无法从 DB 载入数据。", true);
      return;
    }
    if (!beginBrowseLoad()) return;
    clearYamlPickUi();
    if ($file) $file.value = "";
    setStatus("从 DB 读取全部数据…", false);
    try {
      var outAllDb = await fetchJson("/api/browse/default", { method: "GET" });
      if (disposed) return;
      if (!outAllDb.res.ok || !outAllDb.data.ok) {
        setStatus(
          outAllDb.data.error || browseHttpFailHint(outAllDb.res.status, "加载"),
          true,
        );
        return;
      }
      lastDbCatalogLoadedPaths = null;
      localPreview = stale = false;
      $meta.textContent = "";
      rememberDbCatalogLoad("all", []);
      renderPayload(outAllDb.data);
      closeDbCatalogPopover();
    } catch (eAllDb) {
      if (!disposed) setStatus("加载请求异常：" + (eAllDb.message || String(eAllDb)), true);
    } finally {
      if (!disposed) finishBrowseLoad();
    }
  }

  function mount() {
    if (disposed || mounted) return;
    mounted = true;
  listen($file, "change", function () {
    refreshYamlPickFromInput();
    var fl = $file.files;
    if (fl && fl.length === 1) {
      uploadYamlFiles([fl[0]]).catch(function (e) {
        setStatus("加载失败：" + (e.message || String(e)), true);
      });
    }
  });

  if ($btnYamlPickAll) {
    listen($btnYamlPickAll, "click", function () {
      setYamlPickCheckAll(true);
    });
  }
  if ($btnYamlPickNone) {
    listen($btnYamlPickNone, "click", function () {
      setYamlPickCheckAll(false);
    });
  }
  if ($btnYamlPickLoad) {
    listen($btnYamlPickLoad, "click", function () {
      var chosen = collectCheckedYamlFiles();
      if (!chosen.length) {
        setStatus("请至少勾选一个 YAML 文件", true);
        return;
      }
      uploadYamlFiles(chosen).catch(function (e) {
        setStatus("加载失败：" + (e.message || String(e)), true);
      });
    });
  }

  if ($chkEdit) {
    listen($chkEdit, "change", function () {
      if (lastBrowsePayload && lastBrowsePayload.ok) {
        renderPayload(lastBrowsePayload, true);
      } else {
        syncSaveToolbar();
      }
    });
  }

  listen($btnDefault, "click", function (ev) {
    ev.stopPropagation();
    toggleDbYearbookPopoverFromPrimaryBtn().catch(function (e) {
      setStatus("数据浮层：" + (e.message || String(e)), true);
    });
  });

  if ($btnDbCatalogAll) {
    listen($btnDbCatalogAll, "click", function () {
      setDbCatalogCheckAll(true);
    });
  }
  if ($btnDbCatalogNone) {
    listen($btnDbCatalogNone, "click", function () {
      setDbCatalogCheckAll(false);
    });
  }
  if ($btnDbCatalogRun) {
    listen($btnDbCatalogRun, "click", function () {
      Promise.resolve(runDbCatalogLoadFromUi()).catch(function (e) {
        setStatus("加载失败：" + (e.message || String(e)), true);
      });
    });
  }

  persistentListeners.push(context.library.subscribe(applyServerConfig));
  bindDbCatalogPopoverDismissOnce();
  bindSheetAddRowOnce();

  /** 从往返缓存恢复时，整页状态含筛选框；强制清空列筛并重绘 */
  listen(window, "pageshow", function (ev) {
    if (!ev.persisted) return;
    persistedSheetFilters = Object.create(null);
    if (lastBrowsePayload && lastBrowsePayload.ok) {
      renderPayload(lastBrowsePayload, true);
    }
  });

  }

  function handleAppearanceChange() {
    if (visible && !browseLoading && !browseSaving) renderCurrentSheet();
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    columnObserver?.disconnect();
    persistentListeners.splice(0).forEach(function (remove) { remove(); });
    sheetMeasureEl?.remove();
    if (sheetColumnFitRaf) cancelAnimationFrame(sheetColumnFitRaf);
    if (sheetFilterReposRaf) cancelAnimationFrame(sheetFilterReposRaf);
    closePressEditor();
    closeDbCatalogPopover();
  }

  return { mount, dispose, show, hide, invalidate, canChangeCatalog,
    onAlbumsChanged, syncAlbumRows, handleAppearanceChange, closeDbCatalogPopover };
  }

  window.NimdaCollectionTableController = { create: createTableController };
})();
