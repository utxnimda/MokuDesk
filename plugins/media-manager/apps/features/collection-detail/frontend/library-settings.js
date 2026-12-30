const fields = { press_format: "压制格式", press_group: "压制组" };
const keys = Object.keys(fields);

function enumEdits(draft) {
  const edits = [];
  for (const key of keys) {
    const seen = new Set();
    for (const row of draft[key]) {
      const value = row.deleted ? "" : row.value.trim();
      if (value) {
        if (seen.has(value)) throw new Error(fields[key] + " 重复：" + value);
        seen.add(value);
      }
      if (row.old === value) continue;
      if (!row.old) edits.push({ enum_key: key, action: "add", new_value: value });
      else if (!value) edits.push({ enum_key: key, action: "delete", value: row.old });
      else edits.push({ enum_key: key, action: "rename", value: row.old, new_value: value });
    }
  }
  return edits;
}

// The session owns persisted options. Keep only an explicit edit draft here:
// loading the table or switching tabs must never overwrite unsaved enum edits.
export function createLibrarySettings({ root, library, canSave, onSaved, setStatus, fetchJson, enumFields, esc }) {
  const node = id => root.querySelector("#" + id);
  const reload = node("btn-reload-cfg");
  const edit = node("btn-enum-editor");
  const panel = node("enum-editor-panel");
  const body = node("enum-editor-body");
  const save = node("btn-enum-save");
  const close = node("btn-enum-close");
  const cleanup = [];
  let ready = false, busy = false, disposed = false;
  let draft, baseline, source;

  function listen(target, type, handler) {
    target.addEventListener(type, handler);
    cleanup.push(() => target.removeEventListener(type, handler));
  }

  function syncButtons() {
    reload.disabled = busy;
    edit.disabled = busy || !ready || !panel.hidden;
    edit.setAttribute("aria-expanded", String(!panel.hidden));
    panel.inert = busy;
    save.disabled = busy || !ready;
  }

  function applyConfig(config) {
    const paths = config.paths || {};
    const links = config.link_index || {};
    const roots = Array.isArray(links.shortcut_roots) ? links.shortcut_roots : [links.shortcut_root];
    const values = {
      "cfg-used-path": config.config_used,
      "cfg-fs-root": paths.filesystem_root,
      "cfg-history-root": paths.history_root,
      "cfg-link-shortcut-root": roots.map(path => String(path || "").trim()).filter(Boolean).join(" / "),
      "cfg-link-layout": Array.isArray(links.layout_levels) ? links.layout_levels.join(" / ") : "",
      "cfg-link-name": links.shortcut_name,
    };
    for (const [id, value] of Object.entries(values)) {
      const input = node(id);
      input.value = input.title = value || "";
    }
    source = JSON.stringify([config.config_used, paths.filesystem_root, ...keys.map(key => config.enum_options?.[key])]);
    ready = true;
    syncButtons();
  }

  function renderEditor() {
    body.innerHTML = keys.map(key => {
      const label = fields[key];
      const rows = draft[key].map((row, index) => {
        const attributes = `data-enum-key="${key}" data-enum-row-index="${index}"`;
        return `<div class="enum-editor-row${row.deleted ? " is-deleted" : ""}" ${attributes}>
          <input class="enum-editor-input" type="text" autocomplete="off" spellcheck="false"
            aria-label="${label} ${index + 1}" value="${esc(row.value)}" data-action="enum-input" ${attributes}${row.deleted ? " disabled" : ""} />
          <button type="button" class="enum-row-delete-btn${row.deleted ? " is-undo" : ""}"
            data-action="enum-delete" ${attributes}>${row.deleted ? "撤销" : "删除"}</button></div>`;
      });
      return `<section class="enum-editor-section" data-enum-key="${key}">
        <div class="enum-editor-head"><span>${label}</span>
        <button type="button" class="enum-add-btn" data-action="enum-add" data-enum-key="${key}"
          aria-label="新增${label}">＋</button></div>
        <div class="enum-editor-list">${rows.join("")}</div></section>`;
    }).join("");
  }

  function openEditor() {
    if (busy || !ready || draft) return;
    draft = {};
    baseline = source;
    for (const key of keys) {
      draft[key] = enumFields.values(library.context.config.enum_options, key)
        .map(value => ({ old: value, value, deleted: false }));
    }
    panel.hidden = false;
    renderEditor();
    syncButtons();
  }

  function closeEditor() {
    draft = null;
    panel.hidden = true;
    body.innerHTML = "";
    syncButtons();
  }

  async function saveEdits() {
    if (busy || !ready || !draft) return;
    let edits;
    try { edits = enumEdits(draft); }
    catch (error) { return setStatus(error.message, true); }
    if (!edits.length) return setStatus("枚举没有变化。", false);
    if (baseline !== source) return setStatus("枚举配置已变化，请核对草稿后取消编辑并重新打开枚举管理。", true);
    if (!canSave()) return setStatus("作品表格有未保存的修改或正在写入。请先完成表格编辑，再保存枚举。", true);
    busy = true;
    syncButtons();
    setStatus("保存枚举中…", false);
    let committed = false;
    try {
      const { res, data } = await fetchJson("/api/config/enum-edits", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({ edits }),
      });
      if (disposed) return;
      if (!res.ok || !data?.ok) throw new Error(data?.error || "服务端未确认保存。");
      committed = true;
      // Never re-submit a successful write when only the refresh failed.
      ready = false;
      closeEditor();
      try { await library.reload(); }
      finally { if (!disposed) await onSaved(); }
      const count = data.data_writes?.length || 0;
      if (!disposed) setStatus("枚举已保存" + (count ? "，同步更新 " + count + " 个 YAML。" : "。"), false);
    } catch (error) {
      const prefix = committed ? "枚举已保存，刷新失败，请重新读取配置。" : "枚举保存失败。";
      if (!disposed) setStatus(prefix + (error.message || String(error)), true);
    } finally {
      busy = false;
      if (!disposed) syncButtons();
    }
  }

  cleanup.push(library.subscribe(applyConfig));
  listen(reload, "click", async () => {
    if (busy) return;
    busy = true;
    syncButtons();
    try {
      await library.reload();
      if (!disposed) setStatus("配置已重新读取。", false);
    } catch (error) {
      if (!disposed) setStatus("读取配置失败：" + (error.message || String(error)), true);
    } finally {
      busy = false;
      if (!disposed) syncButtons();
    }
  });
  listen(edit, "click", openEditor);
  listen(close, "click", () => { if (!busy) closeEditor(); });
  listen(save, "click", saveEdits);
  listen(body, "input", ({ target }) => {
    if (busy || !draft || target.dataset.action !== "enum-input") return;
    const { enumKey, enumRowIndex } = target.dataset;
    const row = draft[enumKey]?.[enumRowIndex];
    if (row && !row.deleted) row.value = target.value;
  });
  listen(body, "click", ({ target }) => {
    const button = target.closest("button[data-action]");
    if (busy || !draft || !button || !body.contains(button)) return;
    const { action, enumKey, enumRowIndex } = button.dataset;
    if (!keys.includes(enumKey)) return;
    const rows = draft[enumKey];
    if (action === "enum-add") {
      rows.push({ old: "", value: "", deleted: false });
      renderEditor();
      body.querySelector(`input[data-enum-key="${enumKey}"][data-enum-row-index="${rows.length - 1}"]`)?.focus();
    } else if (action === "enum-delete") {
      const row = rows[enumRowIndex];
      if (!row) return;
      if (row.old) row.deleted = !row.deleted;
      else rows.splice(enumRowIndex, 1);
      renderEditor();
    }
  });
  return {
    dispose() {
      disposed = true;
      for (const remove of cleanup.splice(0)) remove();
    },
  };
}
