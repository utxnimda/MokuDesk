// One configuration owner for the mounted workspace. Loading the config must
// never require opening a directory panel.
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
