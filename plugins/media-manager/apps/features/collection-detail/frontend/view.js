export default {
  name: "CollectionDetailView",
  data() {
    return { settingsOpen: false };
  },
  template: `
      <main id="collection-detail-view" class="feature-view" aria-label="库管理">
        <div class="collection-management-bar">
          <nav class="collection-detail-subtabs" aria-label="库管理子页签">
            <button type="button" class="collection-detail-subtab is-active" data-collection-detail-subtab="resource"
                aria-controls="collection-detail-resource-panel" aria-selected="true">
              资源库目录
            </button>
            <button type="button" class="collection-detail-subtab" data-collection-detail-subtab="index"
                aria-controls="collection-detail-index-panel" aria-selected="false">
              索引目录
            </button>
          </nav>
          <button type="button" class="btn secondary collection-settings-toggle"
              aria-controls="collection-detail-config-slot" :aria-expanded="String(settingsOpen)"
              @click="settingsOpen = !settingsOpen">
            <svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" fill="none" stroke-width="1.8" aria-hidden="true">
              <circle cx="12" cy="12" r="3" />
              <path stroke-linejoin="round" d="M10 2h4l.6 2.4 1.8 1 2.4-.6 2 3.5-1.7 1.8v3.8l1.7 1.8-2 3.5-2.4-.6-1.8 1L14 22h-4l-.6-2.4-1.8-1-2.4.6-2-3.5 1.7-1.8v-3.8L3.2 8.3l2-3.5 2.4.6 1.8-1Z" />
            </svg>
            库设置
          </button>
        </div>
        <section id="collection-detail-config-slot" class="collection-detail-subpanel" :hidden="!settingsOpen">
          <section id="config-panel" class="cfg-panel cfg-panel--in-feature" aria-label="库设置">
            <h2 class="cfg-title">数据库与索引配置</h2>
            <div class="cfg-grid">
              <label>
                浏览配置文件
                <input id="cfg-used-path" type="text" readonly placeholder="（未找到配置文件）" />
              </label>
              <label>
                数据库目录
                <input id="cfg-fs-root" type="text" readonly />
              </label>
              <label>
                保存备份目录
                <input id="cfg-history-root" type="text" readonly />
              </label>
              <label>
                索引输出目录（全部分类）
                <input id="cfg-link-shortcut-root" type="text" readonly />
              </label>
              <label>
                索引目录层级
                <input id="cfg-link-layout" type="text" readonly />
              </label>
              <label>
                索引链接命名
                <input id="cfg-link-name" type="text" readonly />
              </label>
            </div>
            <div class="cfg-actions">
              <button type="button" class="btn secondary" id="btn-reload-cfg">重新读取配置</button>
              <button type="button" class="btn secondary" id="btn-enum-editor" disabled aria-controls="enum-editor-panel">枚举管理</button>
            </div>
            <div id="enum-editor-panel" class="enum-editor-panel" hidden>
              <p class="enum-editor-note">重命名会同步更新作品记录。压制组需使用已登记的简称。</p>
              <div id="enum-editor-body" class="enum-editor-body"></div>
              <div class="enum-editor-actions">
                <button type="button" class="btn sm" id="btn-enum-save">保存枚举</button>
                <button type="button" class="btn secondary sm" id="btn-enum-close">取消编辑</button>
              </div>
            </div>
          </section>
        </section>
        <section id="collection-detail-resource-panel" class="collection-detail-subpanel" aria-label="资源库目录">
          <section id="collection-detail-resource-slot"></section>
        </section>
        <section id="collection-detail-index-panel" class="collection-detail-subpanel" aria-label="索引目录" hidden>
          <section id="collection-detail-album-index-slot" class="album-shortcut-index" aria-label="图集分类索引"></section>
          <section id="collection-detail-link-index-slot"></section>
        </section>
      </main>
  `,
};

export const CollectionTableView = {
  name: "CollectionTableView",
  template: `
      <section id="collection-detail-list-panel" class="collection-detail-subpanel" aria-label="作品表格">
        <div id="collection-detail-table-tools" class="cfg-actions" role="group" aria-label="表格操作">
          <div class="yaml-file-block yaml-file-block--cfg-actions">
            <div class="yaml-file-head-row">
              <div class="db-catalog-anchor">
                <button
                  type="button"
                  class="btn"
                  id="btn-load-default"
                  disabled
                  aria-expanded="false"
                  aria-haspopup="dialog"
                  aria-controls="db-catalog-popover"
                >
                  加载 DB 数据
                </button>
                <div
                  id="db-catalog-popover"
                  class="db-catalog-popover"
                  role="dialog"
                  aria-modal="false"
                  aria-label="从 DB 选择数据并入表"
                  hidden
                >
                  <div class="db-catalog-inner">
                    <h3 class="db-catalog-title">DB 数据文件</h3>
                    <div class="yaml-pick-toolbar db-catalog-toolbar">
                      <span class="yaml-pick-summary">共 <strong id="db-catalog-total">0</strong> 个</span>
                      <button type="button" class="btn secondary sm" id="btn-db-catalog-all">全选</button>
                      <button type="button" class="btn secondary sm" id="btn-db-catalog-none">全不选</button>
                    </div>
                    <div class="db-catalog-load-inline" role="group" aria-label="载入 DB 数据">
                      <select id="db-catalog-load-mode" class="db-catalog-load-select" aria-label="载入范围" disabled>
                        <option value="picked">仅勾选数据</option>
                        <option value="all">全部数据</option>
                      </select>
                      <button type="button" class="btn sm" id="btn-db-catalog-run" disabled>载入</button>
                    </div>
                    <ul id="db-catalog-list" class="yaml-pick-list db-catalog-list"></ul>
                  </div>
                </div>
              </div>
              <button type="button" class="btn secondary" @click="$refs.yamlFile.click()">选择 YAML 文件</button>
              <input id="yaml-file" ref="yamlFile" type="file" multiple accept=".yaml,.yml,text/yaml" hidden />
              <button type="button" class="btn secondary" id="btn-sheet-add-row" disabled aria-haspopup="dialog">新增作品</button>
              <label class="edit-toggle edit-toggle--cfg-actions">
                <input id="chk-sheet-edit" type="checkbox" autocomplete="off" />
                <span>编辑模式</span>
              </label>
              <button type="button" class="btn" id="btn-sheet-save" disabled>保存到 YAML</button>
              <span id="file-meta" class="muted"></span>
            </div>
            <div id="yaml-pick-panel" class="yaml-pick-panel" hidden>
              <div class="yaml-pick-toolbar">
                <span class="yaml-pick-summary">已选 <strong id="yaml-pick-count">0</strong> 个</span>
                <button type="button" class="btn secondary sm" id="btn-yaml-pick-all">全选</button>
                <button type="button" class="btn secondary sm" id="btn-yaml-pick-none">全不选</button>
                <button type="button" class="btn sm" id="btn-yaml-pick-load">载入勾选</button>
              </div>
              <ul id="yaml-pick-list" class="yaml-pick-list"></ul>
            </div>
          </div>
        </div>
        <section id="viewport"></section>
        <section id="collection-detail-album-detail" class="collection-detail-subpanel" hidden>
          <slot />
        </section>
      </section>
  `,
};

// A detail replaces the sheet without remounting it. Keep the original scroll
// position and trigger, including when the album projection changes on save.
export function createTableDetail({ root, onOpenChange }) {
  const table = root.querySelector("#viewport");
  const tools = root.querySelector("#collection-detail-table-tools");
  const detail = root.querySelector("#collection-detail-album-detail");
  let context, current;
  let active = false;

  function albumContext() {
    return {
      ...context,
      openAlbumId: current.id,
      openAlbumVersions: current.action === "album-versions",
      backToWorks: returnToSheet,
    };
  }

  function syncPanel() {
    detail.hidden = !current;
    table.hidden = tools.hidden = !!current;
    onOpenChange?.(!!current);
    if (current) context.albumDataFeature.activate(albumContext());
    else context.syncAlbumRows?.();
  }

  function returnToSheet() {
    if (!active || !current) return;
    const previous = current;
    context.albumDataFeature.deactivate();
    current = null;
    syncPanel();
    const wrap = table.querySelector(".sheet-wrap");
    if (wrap) {
      wrap.scrollLeft = previous.left;
      wrap.scrollTop = previous.top;
    }
    let target = previous.trigger;
    if (!target.isConnected) {
      target = Array.from(table.querySelectorAll("[data-album-id]")).find(item =>
        item.getAttribute("data-album-id") === previous.id && item.getAttribute("data-action") === previous.action);
    }
    target?.focus({ preventScroll: true });
    window.scrollTo?.(previous.scrollX, previous.scrollY);
  }

  function openAlbumDetail(event) {
    if (!active || current) return;
    const button = event.target.closest?.('[data-action="album-details"], [data-action="album-versions"]');
    const id = button?.getAttribute("data-album-id");
    if (!id || !table.contains(button)) return;
    if (!context.albumDataFeature) return context.setStatus("图集详情未加载，请重新打开作品管理器。", true);
    const wrap = table.querySelector(".sheet-wrap");
    current = { id, action: button.getAttribute("data-action"), trigger: button,
      scrollX: window.scrollX || 0, scrollY: window.scrollY || 0, left: wrap?.scrollLeft || 0, top: wrap?.scrollTop || 0 };
    syncPanel();
    window.scrollTo?.(0, 0);
  }

  root.addEventListener("click", openAlbumDetail);
  return {
    activate(nextCtx) {
      context = nextCtx;
      if (active) return;
      active = true;
      syncPanel();
    },
    deactivate() {
      if (!active) return;
      active = false;
      if (current) context.albumDataFeature.deactivate();
      onOpenChange?.(false);
    },
    refreshAfterConfig(nextCtx) {
      context = nextCtx;
      if (active && current) context.albumDataFeature.refreshAfterConfig(albumContext());
    },
    reset() {
      if (!current) return;
      if (active) context.albumDataFeature.deactivate();
      current = null;
      detail.hidden = true;
      table.hidden = tools.hidden = false;
      onOpenChange?.(false);
    },
    isOpen() { return !!current; },
    dispose() {
      root.removeEventListener("click", openAlbumDetail);
      context?.albumDataFeature?.dispose();
      active = false;
      current = context = null;
    },
  };
}
