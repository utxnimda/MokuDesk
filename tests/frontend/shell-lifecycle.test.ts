import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRenderer, proxyRefs, ssrContextKey } from 'vue';
import App from '../../apps/framework/frontend/src/App.vue';
import { DEFAULT_SETTINGS } from '../../apps/framework/frontend/src/core/host';
import { EMPTY_CATALOG } from '../../apps/framework/frontend/src/core/packages';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}

// Mount the shell's setup with real Vue lifecycles, without rendering WebGL or native child views.
const renderer = createRenderer<object, object>({
  insert() {}, remove() {}, patchProp() {}, createElement: () => ({}), createText: () => ({}),
  createComment: () => ({}), setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
});
const cleanups: Array<() => void> = [];
afterEach(() => {
  cleanups.splice(0).forEach(fn => fn());
  vi.unstubAllGlobals();
});

function shell(overrides: object = {}) {
  const media = { matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() };
  const win = { matchMedia: () => media, addEventListener: vi.fn(), removeEventListener: vi.fn() };
  vi.stubGlobal('window', win);
  vi.stubGlobal('document', { documentElement: { dataset: {}, style: { setProperty() {} } } });
  const ready = deferred<void>();
  const dispose = vi.fn();
  const subscribe = async () => dispose;
  const settings = { ...DEFAULT_SETTINGS, stageVisual: 'orbit',
    packageUpdates: { ...DEFAULT_SETTINGS.packageUpdates, autoPrompt: false, remoteCheckEnabled: false } };
  const adapter = {
    available: true, getInfo: async () => ({ moduleSmoke: false }), getSettings: async () => settings,
    subscribeCompanionRecall: subscribe, subscribePackagesChanged: subscribe, subscribeSettingsChanged: subscribe,
    listPackages: vi.fn(async () => EMPTY_CATALOG), hideCompanion: vi.fn(), frontendReady: vi.fn(() => ready.resolve()),
    ...overrides,
  };
  const component = App as unknown as { setup: (props: object, ctx: object) => Record<string, any> };
  let vm!: Record<string, any>;
  const app = renderer.createApp({ setup() {
    vm = proxyRefs(component.setup({ adapter }, { expose() {} }));
    return () => null;
  } });
  app.provide(ssrContextKey, { modules: new Set() });
  app.mount({});
  let mounted = true;
  const unmount = () => { if (mounted) app.unmount(); mounted = false; };
  cleanups.push(unmount);
  return { vm, adapter, ready: ready.promise, media, win, dispose, unmount };
}

describe('desktop shell coordination', () => {
  it('merges pointer bursts into one style update per frame and drops stale writes', async () => {
    const { vm, win, ready, unmount } = shell();
    await ready;
    let id = 0;
    const queue = new Map<number, FrameRequestCallback>();
    Object.assign(win, {
      requestAnimationFrame(callback: FrameRequestCallback) { queue.set(++id, callback); return id; },
      cancelAnimationFrame(key: number) { queue.delete(key); },
    });
    const frame = () => {
      const callbacks = [...queue.values()];
      queue.clear();
      for (const fn of callbacks) fn(16);
    };
    const setProperty = vi.fn();
    const currentTarget = { style: { setProperty } };
    const burst = () => {
      for (let i = 0; i < 120; i++) vm.onShellPointerMove({ currentTarget, clientX: i, clientY: 2 * i });
    };
    burst();
    frame();
    expect(setProperty).toHaveBeenCalledTimes(2);
    expect(setProperty).toHaveBeenCalledWith('--lumen-mx', '119px');
    expect(setProperty).toHaveBeenCalledWith('--lumen-my', '238px');
    burst();
    vm.navigate('settings');
    frame();
    burst();
    frame();
    expect(setProperty).toHaveBeenCalledTimes(2);
    vm.navigate('workspace');
    burst();
    unmount();
    expect(queue.size).toBe(0);
  });

  it('starts without modules and reverts a failed workspace appearance save', async () => {
    const { vm, ready } = shell({ saveAppearance: async () => { throw new Error('write failed'); } });
    await ready;
    expect(vm.currentPage).toBe('workspace');
    expect(vm.mountedModules).toEqual([]);
    await vm.selectWorkspaceVisual('aurora-wave');
    expect(vm.hostError).toContain('write failed');
    expect(vm.stageVisual).toBe('orbit');
    expect(vm.settings.stageVisual).toBe('orbit');
  });

  it('discards a late save response after navigation and a newer settings notification', async () => {
    const saved = deferred<object>();
    const { vm, ready } = shell({ saveAppearance: () => saved.promise });
    await ready;
    const pending = vm.selectWorkspaceVisual('aurora-wave');
    vm.navigate('settings');
    vm.updateSettings({ ...vm.settings, theme: 'dark' });
    vm.previewTheme('sakura');
    saved.resolve({ ...DEFAULT_SETTINGS, stageVisual: 'aurora-wave' });
    await pending;
    expect(vm.theme).toBe('sakura');
    expect(vm.settings.theme).toBe('dark');
    vm.navigate('workspace');
    expect(vm.theme).toBe('dark');
  });

  it('keeps the newer catalog when refreshes finish in reverse order', async () => {
    const stale = deferred<object>();
    const { vm, ready, adapter } = shell();
    await ready;
    adapter.listPackages.mockImplementationOnce(() => stale.promise as Promise<typeof EMPTY_CATALOG>);
    const earlier = vm.refreshCatalog();
    vm.navigate('packages');
    adapter.listPackages.mockResolvedValueOnce({ ...EMPTY_CATALOG, hostApi: 2 });
    await vm.refreshCatalog();
    stale.resolve(EMPTY_CATALOG);
    await earlier;
    expect(vm.catalog.hostApi).toBe(2);
    expect(vm.currentPage).toBe('packages');
  });

  it('does not reopen a stale interactive scan after leaving and returning to the same tab', async () => {
    const scan = deferred<object>();
    const { vm, ready } = shell({ scanPackageUpdates: () => scan.promise });
    await ready;
    vm.navigate('packages');
    const request = vm.runUpdateScan(true);
    vm.navigate('workspace');
    vm.navigate('packages');
    scan.resolve({ installCandidates: [{ compatible: true }], switchCandidates: [] });
    await request;
    expect(vm.updateDialogOpen).toBe(false);
    expect(vm.scanningUpdates).toBe(false);
    expect(vm.scanReport).toBeNull();
  });

  it('treats a superseded check as cancellation even before the settings notification', async () => {
    const checkCatalogUpdates = vi.fn()
      .mockRejectedValueOnce('CATALOG_CHECK_SUPERSEDED: newer check')
      .mockRejectedValueOnce(new Error('cache failed'));
    const { vm, ready } = shell({ checkCatalogUpdates });
    await ready;
    // Wait for the shell to enable its scheduler after frontendReady.
    await new Promise(resolve => setTimeout(resolve, 0));
    vm.updateSettings({ ...vm.settings, packageUpdates: { ...vm.settings.packageUpdates, remoteCheckEnabled: true } });
    await vm.checkRemoteUpdates(true);
    expect(vm.checkingRemoteUpdates).toBe(false);
    expect(vm.packageError).toBe('');
    await vm.checkRemoteUpdates(true);
    expect(vm.packageError).toContain('cache failed');
  });

  it('keeps the newer remote report when a previous mirror responds late', async () => {
    const slow = deferred<object>();
    const checkCatalogUpdates = vi.fn().mockReturnValueOnce(slow.promise)
      .mockResolvedValueOnce({ checkedAt: 2, availableUpdates: [] });
    const { vm, ready } = shell({ checkCatalogUpdates });
    await ready;
    await new Promise(resolve => setTimeout(resolve, 0));
    vm.updateSettings({ ...vm.settings, packageUpdates: { ...vm.settings.packageUpdates, remoteCheckEnabled: true } });
    const earlier = vm.checkRemoteUpdates(true);
    vm.updateSettings({ ...vm.settings, packageUpdates: { ...vm.settings.packageUpdates,
      officialCatalogUrl: 'http://127.0.0.1/other' } });
    await vm.checkRemoteUpdates(true);
    slow.resolve({ checkedAt: 1, availableUpdates: [] });
    await earlier;
    expect(vm.remoteReport.checkedAt).toBe(2);
    expect(vm.checkingRemoteUpdates).toBe(false);
  });

  it('uses current app and module dismissals even when an earlier check completes later', async () => {
    const pending = deferred<object>();
    const report = (dismissed: boolean) => ({
      appUpdate: { latestVersion: '2.0.0', hasUpdate: true, dismissed },
      availableUpdates: [{ moduleId: 'demo', latestVersion: '3.0.0', dismissed }],
    });
    const check = vi.fn().mockResolvedValueOnce(report(false)).mockReturnValueOnce(pending.promise);
    const prefs = { ...DEFAULT_SETTINGS.packageUpdates, autoPrompt: false, remoteCheckEnabled: true };
    const dismissed = { ...prefs, dismissedAppVersion: '2.0.0', dismissedModuleVersions: { demo: '3.0.0' } };
    const { vm, ready } = shell({
      checkCatalogUpdates: check,
      dismissCatalogUpdate: async () => ({ ...DEFAULT_SETTINGS, packageUpdates: dismissed }),
    });
    await ready;
    await new Promise(resolve => setTimeout(resolve, 0));
    vm.updateSettings({ ...vm.settings, packageUpdates: prefs });
    await vm.checkRemoteUpdates(true);
    expect(vm.pendingAppUpdate.latestVersion).toBe('2.0.0');
    expect(vm.pendingPackagesBadge).toBe(1);
    const slow = vm.checkRemoteUpdates(true);
    await vm.dismissAppBanner();
    pending.resolve(report(false));
    await slow;
    expect(vm.pendingAppUpdate).toBeNull();
    expect(vm.pendingPackagesBadge).toBe(0);
    expect(vm.remoteReport.availableUpdates[0].dismissed).toBe(true);
    vm.updateSettings({ ...vm.settings, packageUpdates: prefs });
    expect(vm.pendingAppUpdate.latestVersion).toBe('2.0.0');
    expect(vm.pendingPackagesBadge).toBe(1);
    expect(check).toHaveBeenCalledTimes(2);
  });

  it('ignores a remote report that completed after switching to offline mode', async () => {
    const check = deferred<object>();
    const { vm, ready } = shell({ checkCatalogUpdates: () => check.promise });
    await ready;
    vm.updateSettings({ ...vm.settings, packageUpdates: { ...vm.settings.packageUpdates, remoteCheckEnabled: true } });
    const request = vm.checkRemoteUpdates(true);
    expect(vm.checkingRemoteUpdates).toBe(true);
    vm.updateSettings({ ...vm.settings, packageUpdates: { ...vm.settings.packageUpdates, remoteCheckEnabled: false } });
    check.resolve({ availableUpdates: [{ dismissed: false }] });
    await request;
    expect(vm.remoteReport).toBeNull();
    expect(vm.pendingPackagesBadge).toBe(0);
    expect(vm.checkingRemoteUpdates).toBe(false);
  });

  it('keeps subscription failures visible and retries only missing listeners', async () => {
    const changed = vi.fn().mockRejectedValueOnce(new Error('event channel unavailable')).mockResolvedValue(() => {});
    const { vm, ready, dispose, unmount } = shell({ subscribePackagesChanged: changed });
    await ready;
    expect(vm.subscriptionError).toContain('event channel unavailable');
    await vm.retrySubscriptions();
    expect(changed).toHaveBeenCalledTimes(2);
    expect(vm.subscriptionError).toBe('');
    unmount();
    expect(dispose).toHaveBeenCalledTimes(2);
  });

  it('does not show a pending automatic scan after prompts have been disabled', async () => {
    const scan = deferred<object>();
    const { vm, ready } = shell({ scanPackageUpdates: () => scan.promise });
    await ready;
    const enable = (autoPrompt: boolean) =>
      vm.updateSettings({ ...vm.settings, packageUpdates: { ...vm.settings.packageUpdates, autoPrompt } });
    enable(true);
    const request = vm.runUpdateScan(false);
    enable(false);
    scan.resolve({ installCandidates: [{ compatible: true }], switchCandidates: [] });
    await request;
    expect(vm.updateDialogOpen).toBe(false);
    await vm.runUpdateScan(true);
    expect(vm.updateDialogOpen).toBe(true);
  });

  it('reports a failed visual save even after an unrelated settings notification', async () => {
    const save = deferred<void>();
    const { vm, ready } = shell({ saveAppearance: async () => { await save.promise; throw new Error('disk busy'); } });
    await ready;
    const request = vm.selectWorkspaceVisual('mobius');
    const closeToTray = !vm.settings.closeToTray;
    vm.updateSettings({ ...vm.settings, closeToTray });
    expect(vm.stageVisual).toBe('mobius');
    save.resolve();
    await request;
    expect(vm.hostError).toContain('disk busy');
    expect(vm.settings.closeToTray).toBe(closeToTray);
    expect(vm.stageVisual).toBe('orbit');
  });

  it('does not replay an old pet preference while waiting for slow host info', async () => {
    const info = deferred<object>();
    const { vm, ready, adapter } = shell({ getInfo: () => info.promise });
    await new Promise(resolve => setTimeout(resolve, 0));
    vm.updateSettings({ ...vm.settings, personalization: {
      ...vm.settings.personalization, pet: { ...vm.settings.personalization.pet, enabled: true },
    } });
    info.resolve({ moduleSmoke: false });
    await ready;
    expect(adapter.hideCompanion).not.toHaveBeenCalled();
  });

  it('never starts a focus scan before smoke mode is known', async () => {
    const info = deferred<object>();
    const scan = vi.fn(async () => ({ installCandidates: [], switchCandidates: [] }));
    const { win, ready } = shell({
      getInfo: () => info.promise,
      getSettings: async () => ({ ...DEFAULT_SETTINGS,
        packageUpdates: { ...DEFAULT_SETTINGS.packageUpdates, autoPrompt: true } }),
      scanPackageUpdates: scan, subscribeSmokeNavigate: async () => () => {},
    });
    await new Promise(resolve => setTimeout(resolve, 0));
    const focus = win.addEventListener.mock.calls.find(([name]) => name === 'focus')![1];
    focus();
    info.resolve({ moduleSmoke: true });
    await ready;
    focus();
    expect(scan).not.toHaveBeenCalled();
  });

  it('disposes a late subscription and does not continue startup after unmount', async () => {
    const pending = deferred<() => void>();
    const dispose = vi.fn();
    const { unmount, adapter, win, media } = shell({ subscribeCompanionRecall: () => pending.promise });
    unmount();
    pending.resolve(dispose);
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(dispose).toHaveBeenCalledOnce();
    expect(win.removeEventListener).toHaveBeenCalledWith('focus', expect.any(Function));
    expect(media.removeEventListener).toHaveBeenCalledWith('change', expect.any(Function));
    expect(adapter.frontendReady).not.toHaveBeenCalled();
    expect(adapter.listPackages).not.toHaveBeenCalled();
  });
});
