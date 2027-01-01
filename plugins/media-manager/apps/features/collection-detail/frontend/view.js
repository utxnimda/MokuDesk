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
