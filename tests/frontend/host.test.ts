import { clonePersonalization } from '../../apps/framework/frontend/src/core/personalization';
import { describe, expect, it, vi } from 'vitest';
import { BROWSER_UNAVAILABLE, createHostAdapter, DEFAULT_SETTINGS, type InvokeBridge, type Settings, type UIStyle } from '../../apps/framework/frontend/src/core/host';

describe('host adapter boundary', () => {
  it('forwards the grant revision to Rust and revokes only the calling session', async () => {
    const bridge = vi.fn().mockResolvedValue('revision-b');
    const host = createHostAdapter(bridge as InvokeBridge);
    const tool = { name: 'read', moduleId: 'target', generation: 'one', version: '1.0.0', digest: 'a'.repeat(64) };
    await host.callPackageTool!('caller', tool, {}, 'revision-a');
    expect(bridge).toHaveBeenCalledWith('modules_tools_call', { token: 'caller', tool, arguments: {}, grantRevision: 'revision-a' });
    await host.grantPackageTools!('caller', []);
    expect(bridge).toHaveBeenCalledWith('modules_tools_grant', { token: 'caller', tools: [] });
  });
  it('never simulates desktop or worker success in browser previews', async () => {
    const host = createHostAdapter();
    expect(host.available).toBe(false);
    await expect(host.getInfo()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.showCompanion()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.hideCompanion()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.startCompanionDrag()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.getCompanionState()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.showCompanionMenu('example-model', true)).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.getCompanionMenuContext()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.closeCompanionMenu(1)).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.companionReady('example-model')).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.getSettings()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.saveSettings({ schemaVersion: 1, theme: 'dark', uiStyle: 'lumen', frostedGlass: false, stageVisual: 'orbit', closeToTray: true, personalization: clonePersonalization(), packageUpdates: { autoPrompt: true, scanDirectories: [] } })).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.savePackageUpdates(false)).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.addPackageScanDir()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.removePackageScanDir('D:/packages')).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.callWorker('runtime.ping')).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.stopWorker()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.frontendReady()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.listPackages()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.importPackage()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.scanPackageUpdates()).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.installPackageCandidates(['cand-1'])).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.switchPackageVersions([{ id: 'test-lab', version: '1.1.0', digest: 'digest' }])).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.openPackage('test-lab')).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.selectPackage('test-lab', '1.0.0', 'digest')).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.setPackageEnabled('test-lab', true)).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.callPackage('token', 'test.echo')).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.reportPackageReady('token', 'test-lab', '1.0.0', 'digest')).rejects.toThrow(BROWSER_UNAVAILABLE);
    await expect(host.reportPackageLoadFailed('token', 'UI failed')).rejects.toThrow(BROWSER_UNAVAILABLE);
  });
  it('passes structured worker messages through the desktop bridge', async () => {
    const bridge = vi.fn().mockResolvedValue({ message: 'pong' }); const host = createHostAdapter(bridge as InvokeBridge);
    expect(host.available).toBe(true);
    await expect(host.callWorker('runtime.ping')).resolves.toEqual({ message: 'pong' });
    expect(bridge).toHaveBeenCalledWith('worker_call', { method: 'runtime.ping', params: {} });
  });
  it('preserves failures from the desktop host', async () => {
    const host = createHostAdapter(vi.fn().mockRejectedValue('worker unavailable') as InvokeBridge);
    await expect(host.callWorker('runtime.ping')).rejects.toBe('worker unavailable');
  });
  it('binds popup mutations and closure to a menu generation while ordinary pet changes stay narrow', async () => {
    const bridge = vi.fn().mockResolvedValue({});
    const host = createHostAdapter(bridge as InvokeBridge);
    const change = { type: 'animated' as const, value: false };
    await host.updateCompanion(change);
    await host.updateCompanion(change, 17);
    await host.hideCompanion(17);
    await host.closeCompanionMenu(17);
    expect(bridge.mock.calls).toEqual([
      ['companion_update', { change }],
      ['companion_update', { change, menuGeneration: 17 }],
      ['companion_hide', { menuGeneration: 17 }],
      ['companion_menu_close', { generation: 17 }],
    ]);
    bridge.mockRejectedValueOnce('Menu generation is no longer active');
    await expect(host.updateCompanion(change, 16)).rejects.toBe('Menu generation is no longer active');
  });
  it('keeps the default layout independent of the system color theme', () => {
    expect(DEFAULT_SETTINGS).toEqual({
      schemaVersion: 1,
      theme: 'ocean',
      uiStyle: 'lumen',
      frostedGlass: false,
      stageVisual: 'orbit',
      closeToTray: true,
      personalization: clonePersonalization(),
      packageUpdates: {
        autoPrompt: true,
        scanDirectories: [],
        remoteCheckEnabled: true,
        checkIntervalHours: 6,
        officialCatalogUrl: null,
        includePrerelease: false,
        sources: [],
        dismissedAppVersion: null,
        dismissedModuleVersions: {},
      },
    });
  });
  it.each<UIStyle>(['lumen'])('passes the %s style and color theme unchanged through settings IPC', async (uiStyle) => {
    const settings: Settings = { schemaVersion: 1, theme: 'ocean', uiStyle, frostedGlass: true, stageVisual: 'cyber-cube', closeToTray: false, personalization: clonePersonalization(), packageUpdates: { autoPrompt: true, scanDirectories: [] } };
    const bridge = vi.fn().mockResolvedValue(settings);
    const host = createHostAdapter(bridge as InvokeBridge);
    await expect(host.getSettings()).resolves.toBe(settings);
    expect(bridge).toHaveBeenNthCalledWith(1, 'settings_get', undefined);
    await expect(host.saveSettings(settings)).resolves.toBe(settings);
    expect(bridge).toHaveBeenNthCalledWith(2, 'settings_save', { settings });
    await expect(host.saveAppearance(settings)).resolves.toBe(settings);
    expect(bridge).toHaveBeenNthCalledWith(3, 'settings_save_appearance', { theme: 'ocean', uiStyle, frostedGlass: true, stageVisual: 'cyber-cube', closeToTray: false });
  });
  it('routes package update scanning, candidate installation, version switching, and auto-prompt settings through named IPC commands', async () => {
    const bridge = vi.fn().mockResolvedValue({});
    const host = createHostAdapter(bridge as InvokeBridge);
    await host.savePackageUpdates(false);
    await host.addPackageScanDir();
    await host.removePackageScanDir('D:\\MokuDesk\\packages');
    await host.scanPackageUpdates();
    await host.installPackageCandidates(['c1', 'c2']);
    await host.switchPackageVersions([{ id: 'virtual-partner', version: '1.7.0', digest: 'abc', enable: true }]);
    expect(bridge.mock.calls).toEqual([
      ['settings_save_package_updates', { autoPrompt: false }],
      ['modules_add_scan_dir', undefined],
      ['modules_remove_scan_dir', { path: 'D:\\MokuDesk\\packages' }],
      ['modules_scan_updates', undefined],
      ['modules_install_candidates', { candidateIds: ['c1', 'c2'] }],
      ['modules_switch_versions', { targets: [{ id: 'virtual-partner', version: '1.7.0', digest: 'abc', enable: true }] }],
    ]);
  });
  it('reports pre-ready failure for the bound token without substituting a close operation', async () => {
    const catalog = { hostApi: 1, modules: [], imports: [] };
    const bridge = vi.fn().mockResolvedValue(catalog);
    const host = createHostAdapter(bridge as InvokeBridge);
    await expect(host.reportPackageLoadFailed('failed-instance-token', 'UI_VERSION_MISMATCH')).resolves.toBe(catalog);
    expect(bridge).toHaveBeenCalledExactlyOnceWith('modules_load_failed', { token: 'failed-instance-token', reason: 'UI_VERSION_MISMATCH' });
  });
});
