import { describe, expect, it } from 'vitest';
import { createSSRApp, proxyRefs, ssrContextKey } from 'vue';
import PluginCatalogPanel from '../../apps/framework/frontend/src/components/PluginCatalogPanel.vue';
import VersionPage from '../../apps/framework/frontend/src/components/VersionPage.vue';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: string) => void;
  const promise = new Promise<T>((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

function panel(component: unknown, props: object) {
  // Run the same SFC event handlers with the two IPC promises controlled independently.
  const { setup } = component as { setup: (props: object, ctx: object) => Record<string, any> };
  const app = createSSRApp({}).provide(ssrContextKey, { modules: new Set() });
  return app.runWithContext(() => proxyRefs(setup(props, { expose() {}, emit() {} })));
}

describe.each(['module', 'app'])('%s download cancellation', kind => {
  function scenario() {
    const operation = deferred<unknown>();
    const cancel = deferred<boolean>();
    const host = {
      downloadCatalogModule: () => operation.promise,
      downloadCatalogAppAsset: () => operation.promise,
      cancelCatalogDownload: () => cancel.promise,
    };
    const mod = { id: 'demo', sourceId: 'official', label: 'Demo', versions: [{ version: '1.0.0' }] };
    const app = kind === 'app';
    const view = panel(app ? VersionPage : PluginCatalogPanel, { host, report: null, downloads: {}, appUpdate: { latestVersion: '1.0.0' } });
    const done = app ? view.downloadAsset('setup') : view.startDownload(mod);
    const id = app ? view.activeDownloadId : view.activeDownloadIds['official::demo'];
    const pending = app ? view.cancelAssetDownload() : view.cancelDownload(mod);
    return { operation, cancel, pending, done,
      progress: () => view.cancelStatus?.[id],
      error: () => app ? view.updateError : view.panelError,
      notice: () => app ? view.updateNotice : view.panelNotice };
  }
  it('waits for the transfer result after cancellation is accepted', async () => {
    const transfer = scenario();
    transfer.cancel.resolve(true);
    await transfer.pending;
    expect(transfer.progress()).toContain('等待');
    transfer.operation.reject('下载已取消。');
    await transfer.done;
    expect(transfer.error()).toBe('');
    expect(transfer.notice()).toContain('已取消');
    expect(transfer.progress()).toBeUndefined();
  });
  it('keeps the actual outcome when cancellation is refused or arrives late', async () => {
    for (const late of [false, true]) {
      const transfer = scenario();
      if (!late) {
        transfer.cancel.resolve(false);
        await transfer.pending;
        expect(transfer.progress()).toContain('未受理');
      }
      transfer.operation.reject('校验失败');
      await transfer.done;
      if (late) {
        transfer.cancel.reject('请求过期');
        await transfer.pending;
      }
      expect(transfer.error()).toContain('校验失败');
      expect(transfer.progress()).toBeUndefined();
    }
  });
});
