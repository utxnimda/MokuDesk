import { describe, expect, it } from 'vitest';
import { createSSRApp } from 'vue';
import { renderToString } from 'vue/server-renderer';
import PackagesPage from '../../apps/framework/frontend/src/components/PackagesPage.vue';
import PackageUpdatesDialog from '../../apps/framework/frontend/src/components/PackageUpdatesDialog.vue';
import SettingsPage from '../../apps/framework/frontend/src/components/SettingsPage.vue';
import { createHostAdapter, DEFAULT_SETTINGS } from '../../apps/framework/frontend/src/core/host';
import {
  canOpenPackage,
  canSelectPackage,
  compareSemver,
  deriveSwitchCandidates,
  packageKey,
  packagePermissions,
  packageSandbox,
  safeRepositoryLink,
  type InstalledModule,
  type PackageVersion,
} from '../../apps/framework/frontend/src/core/packages';

const oldVersion: PackageVersion = { version: '1.0.0', digest: 'old-digest', source: 'bundled', compatible: true, error: null };
const newVersion: PackageVersion = { version: '1.1.0', digest: 'new-digest', source: 'imported', compatible: true, error: null };
const module: InstalledModule = { id: 'test-lab', label: '测试', enabled: true, selectedVersion: '1.1.0', selectedDigest: 'new-digest', state: 'ready', error: null, versions: [oldVersion, newVersion] };
describe('package selection contract', () => {
  it('grants forms, dialogs and separate popup windows only to verified web-app instances', () => {
    const staticSandbox = 'allow-scripts allow-same-origin allow-downloads';
    expect(packageSandbox(null)).toBe(staticSandbox);
    expect(packageSandbox({})).toBe(staticSandbox);
    expect(packageSandbox({ webApp: false })).toBe(staticSandbox);
    expect(packageSandbox({ webApp: true })).toBe(`${staticSandbox} allow-forms allow-modals allow-popups allow-popups-to-escape-sandbox`);
    expect(packagePermissions(null)).toBe('');
    expect(packagePermissions({})).toBe('');
    expect(packagePermissions({ webApp: false })).toBe('');
    expect(packagePermissions({ webApp: true })).toBe('clipboard-write');
  });
  it('remounts a restored web-app origin without remounting on the first open or status changes', () => {
    const initial = packageKey(module);
    expect(packageKey({ ...module, uiRevision: 0, state: 'running' })).toBe(initial);
    expect(packageKey({ ...module, uiRevision: 1 })).not.toBe(initial);
    expect(packageKey({ ...module, uiRevision: 1, state: 'running' })).toBe(packageKey({ ...module, uiRevision: 1, state: 'ready' }));
  });
  it('shows the retained failed-load reason alongside the restored current version', async () => {
    const restored = { ...module, selectedVersion: oldVersion.version, selectedDigest: oldVersion.digest, error: null, lastError: 'v1.1.0 UI identity mismatch; restored v1.0.0' };
    const html = await renderToString(createSSRApp(PackagesPage, {
      host: createHostAdapter(), loading: false,
      catalog: { hostApi: 1, modules: [restored], imports: [] },
    }));
    expect(html).toContain('最近一次加载失败');
    expect(html).toContain(restored.lastError);
    expect(html).toContain('<strong>v1.0.0</strong>');
    expect(html).toContain('当前生效版本以上方');
  });
  it('only exposes credential-free HTTPS repository links from package metadata', () => {
    expect(safeRepositoryLink('https://github.com/example/project')).toBe('https://github.com/example/project');
    expect(safeRepositoryLink('javascript:alert(1)')).toBeUndefined();
    expect(safeRepositoryLink('https://user:password@example.com/project')).toBeUndefined();
    expect(safeRepositoryLink('file:///C:/private')).toBeUndefined();
  });
  it('does not activate disabled, missing or incompatible packages', () => {
    expect(canOpenPackage(module)).toBe(true);
    expect(canOpenPackage({ ...module, enabled: false })).toBe(false);
    expect(canOpenPackage({ ...module, selectedDigest: 'missing' })).toBe(false);
    expect(canOpenPackage({ ...module, versions: [{ ...newVersion, compatible: false }] })).toBe(false);
  });
  it('allows selecting an older compatible package without treating a version string as identity', () => {
    expect(canSelectPackage(module, oldVersion)).toBe(true);
    expect(canSelectPackage(module, newVersion)).toBe(false);
    expect(canSelectPackage(module, { ...oldVersion, compatible: false })).toBe(false);
    expect(packageKey(module)).not.toBe(packageKey({ ...module, selectedDigest: 'different-content' }));
  });
  it('keeps A instance identity unchanged when only B selection changes', () => {
    const a = { ...module, id: 'module-a' }; const b = { ...module, id: 'module-b' };
    const originalA = packageKey(a); const originalB = packageKey(b);
    const switchedB = { ...b, selectedVersion: oldVersion.version, selectedDigest: oldVersion.digest };
    expect(packageKey(a)).toBe(originalA); expect(packageKey(switchedB)).not.toBe(originalB);
  });
  it('derives switch candidates strictly for newer compatible versions and prioritizes enabled or newly installed apps', () => {
    expect(compareSemver('1.10.0', '1.2.0')).toBeGreaterThan(0);
    expect(compareSemver('1.2.0', '1.2.0')).toBe(0);
    const enabledBehind: InstalledModule = {
      id: 'virtual-partner',
      label: '虚拟伙伴',
      enabled: true,
      selectedVersion: '1.6.3',
      selectedDigest: 'd163',
      state: 'running',
      error: null,
      versions: [
        { version: '1.6.3', digest: 'd163', source: 'imported', compatible: true, error: null },
        { version: '1.7.0', digest: 'd170', source: 'imported', compatible: true, error: null },
        { version: '2.0.0', digest: 'd200', source: 'imported', compatible: false, error: 'schema mismatch' },
      ],
    };
    const disabledBehind: InstalledModule = {
      id: 'legacy-app',
      label: '旧应用',
      enabled: false,
      selectedVersion: '0.9.0',
      selectedDigest: 'd090',
      state: 'disabled',
      error: null,
      versions: [
        { version: '0.9.0', digest: 'd090', source: 'bundled', compatible: true, error: null },
        { version: '0.10.0', digest: 'd010', source: 'bundled', compatible: true, error: null },
      ],
    };
    const candidates = deriveSwitchCandidates({ hostApi: 2, modules: [enabledBehind, disabledBehind], imports: [] });
    expect(candidates).toHaveLength(2);
    const vp = candidates.find((c) => c.moduleId === 'virtual-partner')!;
    expect(vp.recommended).toBe(true);
    expect(vp.latestVersion).toBe('1.7.0');
    expect(vp.availableVersions.map((v) => v.version)).toEqual(['1.7.0']);
    const legacy = candidates.find((c) => c.moduleId === 'legacy-app')!;
    expect(legacy.recommended).toBe(false);

    // Passing prioritizeIds promotes a newly installed disabled module into recommended
    const prioritized = deriveSwitchCandidates({ hostApi: 2, modules: [disabledBehind], imports: [] }, new Set(['legacy-app']));
    expect(prioritized[0].recommended).toBe(true);
  });
  it('renders install prompt, switch prompt, and auto-prompt settings controls clearly', async () => {
    const installHtml = await renderToString(createSSRApp(PackageUpdatesDialog, {
      open: true,
      mode: 'install',
      busy: false,
      autoPrompt: true,
      installCandidates: [
        {
          candidateId: 'cand-vp',
          moduleId: 'virtual-partner',
          label: '虚拟伙伴',
          version: '1.7.0',
          currentSelectedVersion: '1.6.3',
          highestInstalledVersion: '1.6.3',
          kind: 'update',
          fileName: 'virtual-partner-1.7.0.ndpkg',
          directory: 'D:\\packages',
          digest: 'abc123',
          fileSize: 11_090_906,
          compatible: true,
          error: null,
        },
      ],
      switchCandidates: [],
    }));
    expect(installHtml).toContain('发现本地新版本包体');
    expect(installHtml).toContain('一键安装全部 (1)');
    expect(installHtml).toContain('v1.7.0');
    expect(installHtml).toContain('不再自动提示');

    const switchHtml = await renderToString(createSSRApp(PackageUpdatesDialog, {
      open: true,
      mode: 'switch',
      busy: false,
      autoPrompt: true,
      installCandidates: [],
      switchCandidates: [
        {
          moduleId: 'virtual-partner',
          label: '虚拟伙伴',
          enabled: true,
          recommended: true,
          currentVersion: '1.6.3',
          currentDigest: 'd163',
          latestVersion: '1.7.0',
          latestDigest: 'd170',
          availableVersions: [
            { version: '1.7.0', digest: 'd170', source: 'imported', compatible: true },
            { version: '1.6.4', digest: 'd164', source: 'imported', compatible: true },
          ],
        },
      ],
    }));
    expect(switchHtml).toContain('切换到新版本应用');
    expect(switchHtml).toContain('一键切换到新版本 (1)');
    expect(switchHtml).toContain('v1.7.0');
    expect(switchHtml).toContain('v1.6.4');

    const settingsHtml = await renderToString(createSSRApp(SettingsPage, {
      host: createHostAdapter(),
      settings: {
        ...DEFAULT_SETTINGS,
        packageUpdates: { autoPrompt: false, scanDirectories: ['D:\\MyPackages'] },
      },
      settingsReady: true,
    }));
    expect(settingsHtml).toContain('包体与更新');
    expect(settingsHtml).toContain('自动扫描并提示安装 / 切换新版本');
    expect(settingsHtml).toContain('D:\\MyPackages');
  });
});
