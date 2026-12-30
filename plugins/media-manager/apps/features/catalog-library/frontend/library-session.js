// One configuration owner for the mounted workspace. Loading the config must
// never require opening a directory panel or fetching an editable work sheet.
export function createLibrarySession({ fetchJson, setStatus, host }) {
  let pending, disposed = false;
  const listeners = new Set();
  const config = { enum_options: {}, enum_labels: {}, enum_section_labels: {} };

  async function read() {
    const { res, data } = await fetchJson("/api/config");
    if (disposed) return;
    if (!res.ok || !data || data.ok === false) {
      throw new Error(data?.error || "配置不可用，请检查库管理中的数据库路径。");
    }
    config.enum_options = data.enum_options || {};
    config.enum_labels = data.enum_labels || {};
    config.enum_section_labels = data.enum_section_labels || {};
    config.paths = data.paths || {};
    config.link_index = data.link_index || {};
    for (const apply of listeners) apply(data);
    host.configure(data.app || {});
    host.refresh();
  }
  function reload() {
    if (!pending) pending = read().finally(() => { pending = null; });
    return pending;
  }
  return {
    reload,
    subscribe(apply) {
      listeners.add(apply);
      return () => listeners.delete(apply);
    },
    context: { config, fetchJson, setStatus, loadServerConfig: reload,
      browseEnumDisplay: (key, value) => config.enum_labels[key]?.[value] || value || "—",
      browseEnumOptions: () => config.enum_options },
    dispose() { disposed = true; listeners.clear(); },
  };
}

// One persistent editable sheet. Both library layouts provide explicit mount
// points, so no feature has to look up another feature's DOM or copy drafts.
export function createTablePort({ root, table, detail, getContext }) {
  let owner;
  return {
    show(container, scope) {
      if (!container) return;
      if (container !== owner) {
        if (owner) detail.deactivate();
        owner = container;
        container.appendChild(root);
        root.hidden = false;
      }
      root.setAttribute("data-scope", scope.kind);
      table.show(scope);
      detail.activate(getContext());
    },
    hide(container) {
      if (!owner || container !== owner) return;
      detail.deactivate();
      table.hide();
      root.hidden = true;
      owner = null;
    },
    invalidate: table.invalidate,
    dispose() { detail.dispose(); owner = null; },
  };
}
