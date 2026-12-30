import CollectionDetailView, { CollectionTableView, createTableDetail } from "/features/collection-detail/view.js?v=214";
import ImageManagerView from "/features/image-manager/view.js?v=214";
import SiteCollectionView from "/features/site-collection/view.js?v=213";

export default {
  name: "NimdaApp",
  components: { CollectionDetailView, CollectionTableView, ImageManagerView, SiteCollectionView },
  data() {
    return {
      featureError: "",
    };
  },
  mounted() {
    this._nimdaDisposed = false;
    this.mountFeatureRuntime();
  },
  beforeUnmount() {
    this._nimdaDisposed = true;
    if (!this._nimdaRuntime) return;
    this._nimdaRuntime.appearance.dispose();
    this._nimdaRuntime.host.dispose();
    this._nimdaRuntime.collectionTable.dispose();
    this._nimdaRuntime.settings.dispose();
    this._nimdaRuntime.table.dispose();
    this._nimdaRuntime.library.dispose();
    this._nimdaRuntime = null;
  },
  methods: {
    async mountFeatureRuntime() {
      try {
        await import("./common/operation-result.js?v=188");
        await import("./common/runtime.js?v=138");
        await import("./common/enum-fields.js?v=144");
        await import("./common/press-summary.js?v=213");
        await import("./common/directory-browser.js?v=146");
        await import("./common/section-tabs.js?v=147");
        await import("./operation-center.js?v=205");
        await import("./appearance.js?v=196");
        await import("./feature-host.js?v=198");
        const registry = window.NimdaFeatureHost.ensureRegistry(window);
        await import("/features/collection-detail/new-work-dialog.js?v=155");
        await import("/features/collection-detail/work-record-form.js?v=145");
        await import("/features/collection-detail/work-detail-dialog.js?v=214");
        await import("/features/collection-detail/index.js?v=214");
        const { createLibrarySession, createTablePort } = await import("/features/catalog-library/library-session.js?v=214");
        const { createLibrarySettings } = await import("/features/collection-detail/library-settings.js?v=214");
        await import("/features/catalog-library/chapter-number-format.js?v=164");
        await import("/features/catalog-library/chapter-title-format.js?v=171");
        await import("/features/catalog-library/chapter-batch-dialog.js?v=168");
        await import("/features/catalog-library/chapter-player.js?v=168");
        await import("/features/catalog-library/rating-browser.js?v=188");
        await import("/features/people-catalog/taxonomy.js?v=180");
        await import("/features/catalog-library/people-retry.js?v=190");
        await import("/features/catalog-library/people-selection.js?v=199");
        await import("/features/catalog-library/people-panel.js?v=194");
        await import("/features/people-catalog/profile-images.js?v=195");
        await import("/features/people-catalog/profile-dialog.js?v=204");
        await import("/features/catalog-library/display-settings.js?v=213");
        await import("/features/catalog-library/batch-resource-dialog.js?v=168");
        await import("/features/catalog-library/card-layout.js?v=183");
        await import("/features/catalog-library/card-popover.js?v=183");
        await import("/features/catalog-library/index.js?v=214");
        await import("/features/people-catalog/index.js?v=204");
        await import("/features/collection-detail/table-controller.js?v=214");
        if (this._nimdaDisposed) return;
        const albumFeature = this.$refs.imageManager.feature();
        const albumDataFeature = this.$refs.albumData.feature();
        const albumLanguage = albumFeature.language;
        const siteFeature = this.$refs.siteCollection.feature();
        let albumRequest = "";
        const setStatus = (message, isError) => {
          if (window.NimdaOperationCenter && window.NimdaOperationCenter.notice) {
            const activeFeature = document.body.getAttribute("data-active-tab");
            window.NimdaOperationCenter.notice(message, isError, { path: activeFeature ? "/api/" + activeFeature : "" });
          }
        };
        const fetchJson = window.NimdaCommon.fetchJson;
        const getContext = () => ({
          ...library.context,
          collectionTable,
          onAlbumsChanged: table.onAlbumsChanged,
          syncAlbumRows: table.syncAlbumRows,
          libraryContent: this.$refs.libraryContent,
          albumLanguage,
          albumFeature,
          albumDataFeature,
          openSiteRecord: (kind, number) => {
            siteFeature.requestRecord(kind, number);
            host.setActive("site-collection");
          },
          openSiteAlbum: id => {
            if ([this.$refs.imageManager, this.$refs.albumData].some(view => view.busy || view.draft)) {
              throw new Error("请先在作品库完成图集编辑或等待图集加载完成。");
            }
            detail.reset();
            albumRequest = id;
            host.setActive("catalog-library");
          },
          takeSiteAlbum: () => {
            const id = albumRequest;
            albumRequest = "";
            return id;
          },
        });
        const host = window.NimdaFeatureHost.create({
          document,
          registry: { features: [...registry.features, siteFeature] },
          initialId: "catalog-library",
          getContext,
          onBeforeTabChange: previous => {
            table.closeDbCatalogPopover();
            // A site collection job may have registered new album versions.
            if (previous === "site-collection") table.invalidate();
          },
        });
        const library = createLibrarySession({ host, fetchJson, setStatus });
        const table = window.NimdaCollectionTableController.create({
          featureHost: host, library, fetchJson, setStatus, albumLanguage,
        });
        const settings = createLibrarySettings({
          root: this.$refs.librarySettings.$el, library, fetchJson, setStatus,
          enumFields: window.NimdaEnumFields, esc: window.NimdaCommon.escapeHtml,
          canSave: table.canChangeCatalog, onSaved: table.invalidate,
        });
        const root = this.$refs.collectionTable.$el;
        const detail = createTableDetail({
          root, onOpenChange: open => this.$refs.libraryView.classList.toggle("is-sheet-detail", open),
        });
        const collectionTable = createTablePort({ root, table, detail, getContext });
        const appearance = window.NimdaAppearance.create({
          document,
          onThemeChanged: () => table.handleAppearanceChange(),
        });
        this._nimdaRuntime = { appearance, host, table, library, settings, collectionTable };
        appearance.mount();
        table.mount();
        try { await library.reload(); }
        catch (error) {
          if (!this._nimdaDisposed) setStatus("读取配置失败：" + error.message, true);
        }
        if (!this._nimdaDisposed) host.mount();
      } catch (error) {
        if (this._nimdaDisposed) return;
        const message = error && error.message ? error.message : String(error);
        if (window.NimdaOperationCenter && window.NimdaOperationCenter.notice) {
          window.NimdaOperationCenter.notice("功能加载失败：" + message, true);
        } else this.featureError = message;
      }
    },
  },
  template: `
    <div class="nimda-app-shell">
      <header class="top">
        <div class="app-brand" aria-label="作品管理器">
          <span class="app-brand-name">作品管理器</span>
        </div>
        <div class="toolbar toolbar-row appearance-toolbar">
          <label id="appearance-mode-control" class="theme-select-wrap" hidden>
            <span class="theme-select-label">外观</span>
            <span class="theme-select-ui">
              <select id="appearance-mode" class="theme-select" aria-label="外观来源">
                <option value="host">跟随 MokuDesk</option>
                <option value="independent">独立配色</option>
              </select>
            </span>
          </label>
          <label id="theme-control" class="theme-select-wrap">
            <span class="theme-select-label">色调</span>
            <span class="theme-select-ui">
              <select id="theme-select" class="theme-select" aria-label="界面色调" title="只改变色调，页面布局保持一致">
                <option value="midnight">深蓝</option>
                <option value="paper">纸张浅色</option>
                <option value="forest">森林暗绿</option>
                <option value="rose">玫紫暖色</option>
                <option value="contrast">高对比</option>
                <option value="ocean">海洋青蓝</option>
                <option value="sunset">落日暖橙</option>
                <option value="slate">岩灰靛紫</option>
                <option value="sakura">樱花浅色</option>
              </select>
            </span>
          </label>
          <label class="theme-select-wrap">
            <span class="theme-select-label">字体</span>
            <span class="theme-select-ui">
              <select id="font-select" class="theme-select font-select" aria-label="界面字体">
                <option value="reference">参考网页</option>
                <option value="system">系统默认</option>
                <option value="yahei">微软雅黑</option>
                <option value="song">宋体</option>
                <option value="mono">等宽</option>
              </select>
            </span>
          </label>
        </div>
      </header>

      <nav class="app-tabs nav" aria-label="页面">
        <button type="button" class="app-tab is-active" id="tab-catalog-library" data-tab="catalog-library">
          作品库
        </button>
        <button type="button" class="app-tab" id="tab-site-collection" data-tab="site-collection">
          站点收集
        </button>
        <button type="button" class="app-tab" id="tab-collection-detail" data-tab="collection-detail">
          库管理
        </button>
      </nav>

      <div class="app-shell">
        <section ref="libraryView" id="catalog-library-view" aria-label="作品库">
          <main ref="libraryContent" class="catalog-library-view"></main>
          <ImageManagerView ref="imageManager" />
          <CollectionTableView ref="collectionTable" hidden>
            <ImageManagerView ref="albumData" data-mode @album-library-change="$refs.imageManager.applyLibraryChange($event)" />
          </CollectionTableView>
        </section>
        <section id="site-collection-view" aria-label="站点收集" hidden>
          <SiteCollectionView ref="siteCollection" />
        </section>
        <CollectionDetailView ref="librarySettings" hidden />
      </div>
      <p v-if="featureError" class="status err">功能加载失败：{{ featureError }}</p>
      <footer class="foot muted" aria-hidden="true">&nbsp;</footer>
    </div>
  `,
};
