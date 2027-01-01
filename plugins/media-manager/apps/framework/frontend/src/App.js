import CollectionDetailView from "/features/collection-detail/view.js?v=215";
import ImageManagerView from "/features/image-manager/view.js?v=215";
import SiteCollectionView from "/features/site-collection/view.js?v=217";

// Each site owns its view and its lifecycle. Album links currently target yande.re.
const siteTabs = Object.freeze([
  { key: "yande", label: "yande.re", component: "SiteCollectionView", ref: "siteCollection" },
]);

export default {
  name: "NimdaApp",
  components: { CollectionDetailView, ImageManagerView, SiteCollectionView },
  data() {
    return {
      featureError: "",
      siteTabs, activeSite: siteTabs[0].key,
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
    this._nimdaRuntime.settings.dispose();
    this._nimdaRuntime.library.dispose();
    this._nimdaRuntime = null;
  },
  methods: {
    changeSite(key) {
      if (!this._nimdaRuntime || this.activeSite === key) return;
      this._nimdaRuntime.switchSite(key);
    },
    stepSite(event, index) {
      const step = event.key === "ArrowRight" ? 1 : -1;
      const next = (index + step + this.siteTabs.length) % this.siteTabs.length;
      const key = this.siteTabs[next].key;
      this.changeSite(key);
      this.$nextTick(() => this.$refs["siteTab-" + key]?.[0]?.focus());
    },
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
        await import("/features/collection-detail/index.js?v=215");
        const { createLibrarySession } = await import("/features/catalog-library/library-session.js?v=215");
        const { createLibrarySettings } = await import("/features/collection-detail/library-settings.js?v=215");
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
        await import("/features/catalog-library/index.js?v=215");
        await import("/features/people-catalog/index.js?v=204");
        if (this._nimdaDisposed) return;
        const albumFeature = this.$refs.imageManager.feature();
        const albumLanguage = albumFeature.language;
        const pages = new Map(this.siteTabs.map(({ key, ref }) => {
          const view = this.$refs[ref];
          return [key, (Array.isArray(view) ? view[0] : view).feature()];
        }));
        const activePage = () => pages.get(this.activeSite);
        const siteFeature = {
          id: "site-collection", tabId: "tab-site-collection", viewId: "site-collection-view", label: "站点收集", order: 8,
          activate: ctx => activePage().activate(ctx),
          refreshAfterConfig: ctx => activePage().refreshAfterConfig(ctx),
          deactivate: () => activePage().deactivate(),
          dispose: () => pages.forEach(page => page.dispose()),
        };
        const switchSite = key => {
          if (!pages.has(key) || key === this.activeSite) return;
          const visible = host.getActiveId() === siteFeature.id;
          if (visible) activePage().deactivate();
          this.activeSite = key;
          if (visible) activePage().activate(getContext());
        };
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
          libraryContent: this.$refs.libraryContent,
          albumLanguage,
          albumFeature,
          openSiteDownload: (kind, number) => {
            pages.get("yande").requestDownload(kind, number);
            switchSite("yande");
            host.setActive("site-collection");
          },
          openSiteRecord: (kind, number) => {
            pages.get("yande").requestRecord(kind, number);
            switchSite("yande");
            host.setActive("site-collection");
          },
          openSiteAlbum: id => {
            if (this.$refs.imageManager.busy || this.$refs.imageManager.draft) {
              throw new Error("请先在作品库完成图集编辑或等待图集加载完成。");
            }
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
        });
        const library = createLibrarySession({ host, fetchJson, setStatus });
        const settings = createLibrarySettings({
          root: this.$refs.librarySettings.$el, library, fetchJson, setStatus,
          enumFields: window.NimdaEnumFields, esc: window.NimdaCommon.escapeHtml,
        });
        const appearance = window.NimdaAppearance.create({ document });
        this._nimdaRuntime = { appearance, host, library, settings, switchSite };
        appearance.mount();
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
        <section id="catalog-library-view" aria-label="作品库">
          <main ref="libraryContent" class="catalog-library-view"></main>
          <ImageManagerView ref="imageManager" />
        </section>
        <section id="site-collection-view" aria-label="站点收集" hidden>
          <div v-for="site in siteTabs" :key="site.key" v-show="site.key === activeSite"
            :id="'site-panel-' + site.key" role="tabpanel" :aria-labelledby="'site-tab-' + site.key">
            <component :is="site.component" :ref="site.ref">
              <template #sites>
                <nav class="sc-sites" role="tablist" aria-label="收集站点">
                  <button v-for="(item,i) in siteTabs" :key="item.key" :id="'site-tab-' + item.key"
                    :ref="'siteTab-' + item.key" type="button" data-ui-custom role="tab" :aria-selected="item.key === activeSite"
                    :aria-controls="'site-panel-' + item.key" :tabindex="item.key === activeSite ? 0 : -1"
                    @keydown.left.right.prevent="stepSite($event,i)" @click="changeSite(item.key)">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9.25"/><ellipse cx="12" cy="12" rx="4" ry="9.25"/><path d="M3 10h18M3 14h18"/></svg>
                    {{ item.label }}
                  </button>
                </nav>
              </template>
            </component>
          </div>
        </section>
        <CollectionDetailView ref="librarySettings" hidden />
      </div>
      <p v-if="featureError" class="status err">功能加载失败：{{ featureError }}</p>
      <footer class="foot muted" aria-hidden="true">&nbsp;</footer>
    </div>
  `,
};
