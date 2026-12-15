import { createSSRApp, h } from 'vue';
import { renderToString } from 'vue/server-renderer';
import { describe, expect, it, vi } from 'vitest';
import PackagesPage from '../../apps/framework/frontend/src/components/PackagesPage.vue';
import PluginCatalogPanel from '../../apps/framework/frontend/src/components/PluginCatalogPanel.vue';
import SettingsPage from '../../apps/framework/frontend/src/components/SettingsPage.vue';
import VersionPage from '../../apps/framework/frontend/src/components/VersionPage.vue';
import { clonePackageUpdateSettings, createHostAdapter, DEFAULT_SETTINGS, type HostAdapter } from '../../apps/framework/frontend/src/core/host';
import { clonePersonalization } from '../../apps/framework/frontend/src/core/personalization';
import type { CatalogCheckReport, PackageCatalog } from '../../apps/framework/frontend/src/core/packages';

function mockHost(): HostAdapter {
  return createHostAdapter(vi.fn(async () => ({}) as never), vi.fn(async () => () => {}));
}

const sampleReport: CatalogCheckReport = {
  checkedAt: 1797312000,
  remoteCheckEnabled: true,
  fromCache: false,
  appUpdate: {
    currentVersion: '1.6.0',
    latestVersion: '1.7.0',
    hasUpdate: true,
    dismissed: false,
    publishedAt: 1797312000,
    releaseUrl: 'https://github.com/utxnimda/MokuDesk/releases/tag/v1.7.0',
    changelog: '新增官方插件库与个人源支持。',
    assets: [
      {
        kind: 'setup',
        target: 'windows-x64',
        fileName: 'MokuDesk_1.7.0_x64-setup.exe',
        url: 'https://github.com/utxnimda/MokuDesk/releases/download/v1.7.0/MokuDesk_1.7.0_x64-setup.exe',
        bytes: 34_000_000,
        sha256: 'a'.repeat(64),
      },
    ],
  },
  sources: [
    {
      id: 'official',
      name: 'MokuDesk 官方插件库',
      isOfficial: true,
      kind: 'catalog',
      url: 'https://utxnimda.github.io/MokuDesk/catalog.json',
      enabled: true,
      title: 'MokuDesk 官方插件库',
      description: '官方主仓库自动发布的公开模块',
      fetchedAt: 1797312000,
      lastError: null,
      modules: [
        {
          sourceId: 'official',
          sourceName: 'MokuDesk 官方插件库',
          id: 't3-code',
          label: 'T3 Code',
          summary: '开源多 Coding Agent 控制面',
          author: 'MokuDesk',
          category: 'ai-dev',
          homepage: 'https://github.com/utxnimda/MokuDesk/blob/main/docs/t3-code.md',
          repository: 'https://github.com/utxnimda/MokuDesk',
          installedVersion: '0.3.0',
          selectedVersion: '0.3.0',
          installedOriginSourceId: 'official',
          sourceConflict: false,
          sourceConflictNote: null,
          recommendedVersion: '0.4.0',
          status: 'update_available',
          versions: [
            {
              version: '0.4.0',
              channel: 'stable',
              publishedAt: 1797312000,
              hostApi: 2,
              webApp: true,
              dataSchema: 1,
              minHostVersion: null,
              target: 'windows-x64',
              fileName: 't3-code-0.4.0.ndpkg',
              bytes: 15_200_000,
              hasSha256: true,
              sha256: 'b'.repeat(64),
              releaseUrl: 'https://github.com/utxnimda/MokuDesk/releases/tag/modules/t3-code/v0.4.0',
              changelog: '支持插件库增量检测',
              yanked: false,
              compatible: true,
              incompatibleReason: null,
              installed: false,
            },
          ],
        },
      ],
    },
    {
      id: 'src-alice',
      name: 'Alice GitHub 仓库',
      isOfficial: false,
      kind: 'github-repo',
      url: 'https://github.com/alice/mokudesk-plugins',
      enabled: true,
      title: 'GitHub · alice/mokudesk-plugins',
      description: null,
      fetchedAt: 1797312000,
      lastError: null,
      modules: [
        {
          sourceId: 'src-alice',
          sourceName: 'Alice GitHub 仓库',
          id: 't3-code',
          label: 'T3 Code Fork',
          summary: '个人修改版',
          author: 'alice',
          category: 'personal',
          homepage: null,
          repository: 'https://github.com/alice/mokudesk-plugins',
          installedVersion: '0.3.0',
          selectedVersion: '0.3.0',
          installedOriginSourceId: 'official',
          sourceConflict: true,
          sourceConflictNote: '来源不同：本地已安装版本来自官方插件库。',
          recommendedVersion: '0.9.0',
          status: 'source_conflict',
          versions: [
            {
              version: '0.9.0',
              channel: 'stable',
              publishedAt: 1797312000,
              hostApi: 2,
              webApp: true,
              dataSchema: 1,
              minHostVersion: null,
              target: 'windows-x64',
              fileName: 't3-code-0.9.0.ndpkg',
              bytes: 15_000_000,
              hasSha256: false,
              sha256: null,
              releaseUrl: null,
              changelog: null,
              yanked: false,
              compatible: true,
              incompatibleReason: null,
              installed: false,
            },
          ],
        },
      ],
    },
  ],
  availableUpdates: [
    {
      sourceId: 'official',
      sourceName: 'MokuDesk 官方插件库',
      isOfficial: true,
      moduleId: 't3-code',
      label: 'T3 Code',
      currentVersion: '0.3.0',
      latestVersion: '0.4.0',
      channel: 'stable',
      bytes: 15_200_000,
      hasSha256: true,
      changelog: '支持插件库增量检测',
      releaseUrl: 'https://github.com/utxnimda/MokuDesk/releases/tag/modules/t3-code/v0.4.0',
      dismissed: false,
    },
  ],
};

describe('Plugin catalog & update UI', () => {
  it('wires all catalog host commands with exact argument keys', async () => {
    const calls: Array<[string, Record<string, unknown> | undefined]> = [];
    const host = createHostAdapter(async (command, args) => {
      calls.push([command, args]);
      return {} as never;
    });
    await host.checkCatalogUpdates?.(true);
    await host.probeCatalogSource?.('github:alice/demo');
    await host.addCatalogSource?.('github:alice/demo', 'Alice');
    await host.toggleCatalogSource?.('src-1', false);
    await host.removeCatalogSource?.('src-1');
    await host.dismissCatalogUpdate?.('app', '1.7.0', null);
    await host.clearDismissedUpdates?.();
    await host.saveRemoteUpdates?.({
      remoteCheckEnabled: false,
      checkIntervalHours: 24,
      includePrerelease: true,
      officialCatalogUrl: null,
    });
    await host.downloadCatalogModule?.({
      downloadId: 'dl-1',
      sourceId: 'official',
      moduleId: 't3-code',
      version: '0.4.0',
      allowSourceOverride: false,
    });
    await host.downloadCatalogAppAsset?.({ downloadId: 'dl-app', version: '1.7.0', assetKind: 'setup' });
    await host.cancelCatalogDownload?.('dl-1');
    await host.revealCatalogAppAsset?.('C:\\updates\\setup.exe');
    await host.openCatalogExternal?.('https://github.com/utxnimda/MokuDesk');

    expect(calls.map(([cmd]) => cmd)).toEqual([
      'catalog_check_updates',
      'catalog_probe_source',
      'catalog_add_source',
      'catalog_toggle_source',
      'catalog_remove_source',
      'catalog_dismiss_update',
      'catalog_clear_dismissed',
      'settings_save_remote_updates',
      'catalog_download_module',
      'catalog_download_app_asset',
      'catalog_cancel_download',
      'catalog_reveal_app_asset',
      'catalog_open_external',
    ]);
  });

  it('renders PluginCatalogPanel with official & personal sources and offline banner when disabled', async () => {
    const html = await renderToString(
      createSSRApp(PluginCatalogPanel, {
        host: mockHost(),
        report: sampleReport,
        checking: false,
        remoteEnabled: true,
        downloads: {},
      }),
    );
    expect(html).toContain('MokuDesk 官方插件库');
    expect(html).toContain('Alice GitHub 仓库');
    expect(html).toContain('T3 Code');
    expect(html).toContain('可更新 v0.4.0');
    expect(html).toContain('SHA-256');

    const offlineHtml = await renderToString(
      createSSRApp(PluginCatalogPanel, {
        host: mockHost(),
        report: { ...sampleReport, remoteCheckEnabled: false },
        checking: false,
        remoteEnabled: false,
        downloads: {},
      }),
    );
    expect(offlineHtml).toContain('纯离线模式');
  });

  it('renders PackagesPage sub-tabs and inline remote update action for installed modules', async () => {
    const installedCatalog: PackageCatalog = {
      hostApi: 2,
      imports: [],
      modules: [
        {
          id: 't3-code',
          label: 'T3 Code',
          enabled: true,
          selectedVersion: '0.3.0',
          selectedDigest: 'a'.repeat(64),
          state: 'stopped',
          error: null,
          versions: [
            {
              version: '0.3.0',
              digest: 'a'.repeat(64),
              source: 'imported',
              originSourceId: 'official',
              compatible: true,
              error: null,
            },
          ],
        },
      ],
    };
    const html = await renderToString(
      createSSRApp(PackagesPage, {
        host: mockHost(),
        catalog: installedCatalog,
        loading: false,
        remoteReport: sampleReport,
        checkingRemote: false,
        remoteEnabled: true,
      }),
    );
    expect(html).toContain('插件库（官方 / 个人源）');
    expect(html).toContain('1 个更新');
    expect(html).toContain('官方插件库');
    expect(html).toContain('发现新版本 v0.4.0');
  });

  it('renders VersionPage host app update banner with SHA-256 installer download button', async () => {
    const html = await renderToString(
      createSSRApp({
        render: () =>
          h(VersionPage, {
            hostVersion: '1.6.0',
            host: mockHost(),
            appUpdate: sampleReport.appUpdate,
            checking: false,
            remoteEnabled: true,
            downloads: {},
          }),
      }),
    );
    expect(html).toContain('发现新版本 MokuDesk v1.7.0');
    expect(html).toContain('新增官方插件库与个人源支持');
    expect(html).toContain('下载安装器');
    expect(html).toContain('忽略此版本');
  });

  it('renders SettingsPage online catalog settings with personal source list', async () => {
    const html = await renderToString(
      createSSRApp(SettingsPage, {
        host: mockHost(),
        settingsReady: true,
        initialSection: 'updates',
        settings: {
          ...DEFAULT_SETTINGS,
          personalization: clonePersonalization(DEFAULT_SETTINGS.personalization),
          packageUpdates: {
            ...clonePackageUpdateSettings(DEFAULT_SETTINGS.packageUpdates),
            sources: [
              {
                id: 'src-alice',
                name: 'Alice GitHub 仓库',
                kind: 'github-repo',
                url: 'https://github.com/alice/mokudesk-plugins',
                enabled: true,
              },
            ],
          },
        },
      }),
    );
    expect(html).toContain('在线插件库与版本自动检测');
    expect(html).toContain('启用官方插件库与个人源自动版本检测');
    expect(html).toContain('每 6 小时（推荐）');
    expect(html).toContain('Alice GitHub 仓库');
  });
});
