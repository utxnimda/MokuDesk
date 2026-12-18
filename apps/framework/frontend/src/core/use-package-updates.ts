import { computed, onUnmounted, ref, watch, type Ref } from 'vue';
import { errorMessage, type DesktopHost, type HostInfo, type PackageHost, type Settings, type UpdateHost } from './host';
import type { Route } from './navigation';
import {
  scheduleCatalogChecks,
  deriveSwitchCandidates,
  type CatalogCheckReport,
  type DownloadProgressEvent,
  type InstallCandidate,
  type InstallCandidateResult,
  type PackageCatalog,
  type PackageUpdatesScan,
  type SwitchCandidate,
  type SwitchVersionResult,
  type SwitchVersionTarget,
} from './packages';

type PackageUpdatesHost = Pick<DesktopHost, 'available'> & Pick<PackageHost, 'listPackages'> &
  Pick<UpdateHost, 'installPackageCandidates' | 'switchPackageVersions' | 'scanPackageUpdates' |
    'savePackageUpdates' | 'checkCatalogUpdates' | 'dismissCatalogUpdate'>;

interface Context {
  catalog: Ref<PackageCatalog>;
  route: Ref<Route>;
  info: Ref<HostInfo | null>;
  settings: Ref<Settings>;
  settingsReady: Ref<boolean>;
  updateSettings(value: Settings): void;
}

export function usePackageUpdates(host: PackageUpdatesHost, context: Context) {
  const { catalog, route, info, settings, settingsReady, updateSettings } = context;
  const packageError = ref('');
  let unmounted = false;
  let catalogRequest = 0;
  let scanRequest = 0;
  let interactiveScan = false;
  let remoteRequest = 0;
  const catalogLoading = ref(false);
  const scanReport = ref<PackageUpdatesScan | null>(null);
  const scanningUpdates = ref(false);
  const checkedReport = ref<CatalogCheckReport | null>(null);
  // A check can finish after the user dismissed a version or cleared the list.
  // Use the latest saved preferences for every view of the same catalog snapshot.
  const remoteReport = computed<CatalogCheckReport | null>(() => {
    const report = checkedReport.value;
    if (!report) return null;
    const prefs = settings.value.packageUpdates;
    const app = report.appUpdate;
    return {
      ...report,
      appUpdate: app ? { ...app, dismissed: prefs?.dismissedAppVersion === app.latestVersion } : null,
      availableUpdates: report.availableUpdates.map(update => ({
        ...update,
        dismissed: prefs?.dismissedModuleVersions?.[update.moduleId] === update.latestVersion,
      })),
    };
  });
  const checkingRemoteUpdates = ref(false);
  const downloadProgress = ref<Record<string, DownloadProgressEvent>>({});
  const catalogSchedulerReady = ref(false);
  const updateNotice = ref('');
  const updateDialogOpen = ref(false);
  const updateDialogMode = ref<'install' | 'switch'>('install');
  const updateDialogInstallCandidates = ref<InstallCandidate[]>([]);
  const updateDialogSwitchCandidates = ref<SwitchCandidate[]>([]);
  const updateDialogBusy = ref(false);
  const updateDialogError = ref('');
  const updateInstallResults = ref<InstallCandidateResult[]>([]);
  const updateSwitchResults = ref<SwitchVersionResult[]>([]);
  const dismissedInstallKeys = new Set<string>();
  const dismissedSwitchKeys = new Set<string>();
  let lastAutoScanAt = 0;

  function onWindowFocus() {
    if (!catalogSchedulerReady.value || !host.available || !info.value || info.value.moduleSmoke || !settingsReady.value) return;
    if (!settings.value.packageUpdates?.autoPrompt) return;
    if (updateDialogOpen.value || scanningUpdates.value || updateDialogBusy.value) return;
    if (Date.now() - lastAutoScanAt < 15_000) return;
    void runUpdateScan(false);
  }
  window.addEventListener('focus', onWindowFocus);
  const pendingRemoteModuleUpdates = computed(() =>
    (remoteReport.value?.availableUpdates ?? []).filter((u) => !u.dismissed).length,
  );
  const pendingPackagesBadge = computed(() => {
    const localNew = (scanReport.value?.installCandidates ?? []).filter((c) => c.compatible).length;
    const switchable = deriveSwitchCandidates(catalog.value).filter((c) => c.recommended).length;
    return pendingRemoteModuleUpdates.value + localNew + switchable;
  });
  const pendingAppUpdate = computed(() => {
    const app = remoteReport.value?.appUpdate;
    return app && app.hasUpdate && !app.dismissed ? app : null;
  });

  onUnmounted(() => {
    unmounted = true;
    window.removeEventListener('focus', onWindowFocus);
  });

  function updateCatalog(value: PackageCatalog) {
    if (unmounted) return;
    catalogRequest++;
    catalogLoading.value = false;
    if (value.hostApi !== 1 && value.hostApi !== 2) {
      packageError.value = '功能目录的宿主接口版本不匹配。';
      return;
    }
    catalog.value = value;
  }

  async function refreshCatalog() {
    if (unmounted || !host.available) return;
    const request = ++catalogRequest;
    catalogLoading.value = true;
    packageError.value = '';
    try {
      const value = await host.listPackages();
      if (!unmounted && request === catalogRequest) updateCatalog(value);
    } catch (error) {
      if (!unmounted && request === catalogRequest) packageError.value = errorMessage(error);
    } finally {
      if (!unmounted && request === catalogRequest) catalogLoading.value = false;
    }
  }

  async function refreshScanReport() {
    const request = ++scanRequest;
    scanningUpdates.value = false;
    try {
      const report = await host.scanPackageUpdates();
      if (!unmounted && request === scanRequest) scanReport.value = report;
    } catch (error) {
      if (!unmounted && request === scanRequest) packageError.value = '更新后重新扫描失败：' + errorMessage(error);
    }
  }

  function installCandidateKey(item: InstallCandidate): string {
    return `${item.moduleId}:${item.version}:${item.digest}`;
  }
  function switchCandidateKey(item: SwitchCandidate): string {
    return `${item.moduleId}:${item.latestVersion}:${item.latestDigest}`;
  }
  function openSwitchPrompt(prioritizeIds: string[] = [], keepInstallResults = false) {
    const priority = new Set(prioritizeIds);
    const all = deriveSwitchCandidates(catalog.value, priority);
    const candidates = priority.size
      ? all.filter((item) => priority.has(item.moduleId) || item.recommended)
      : all.filter((item) => item.recommended);
    const list = candidates.length ? candidates : all;
    if (!list.length) return false;
    updateDialogMode.value = 'switch';
    updateDialogSwitchCandidates.value = list;
    updateDialogError.value = '';
    updateSwitchResults.value = [];
    if (!keepInstallResults) updateInstallResults.value = [];
    updateDialogOpen.value = true;
    return true;
  }
  // An old scan cannot reopen its dialog after a user leaves and re-enters a tab.
  watch(route, () => {
    if (scanningUpdates.value && interactiveScan) {
      scanRequest++;
      scanningUpdates.value = false;
    }
  }, { flush: 'sync' });

  watch(() => settings.value.packageUpdates.autoPrompt, enabled => {
    if (!enabled && !interactiveScan && scanningUpdates.value) {
      scanRequest++;
      scanningUpdates.value = false;
    }
  }, { flush: 'sync' });

  async function runUpdateScan(interactive: boolean) {
    if (!host.available || scanningUpdates.value) return;
    if (!interactive && (!settingsReady.value || !settings.value.packageUpdates?.autoPrompt || info.value?.moduleSmoke)) return;
    const request = ++scanRequest;
    interactiveScan = interactive;
    scanningUpdates.value = true;
    if (interactive) updateNotice.value = '';
    lastAutoScanAt = Date.now();
    try {
      const report = await host.scanPackageUpdates();
      if (unmounted || request !== scanRequest) return;
      scanReport.value = report;
      const installables = report.installCandidates.filter((item) =>
        interactive ? true : item.compatible && !dismissedInstallKeys.has(installCandidateKey(item)),
      );
      if (installables.length) {
        updateDialogMode.value = 'install';
        updateDialogInstallCandidates.value = installables;
        updateDialogSwitchCandidates.value = [];
        updateDialogError.value = '';
        updateInstallResults.value = [];
        updateSwitchResults.value = [];
        updateDialogOpen.value = true;
        return;
      }
      const switchables = report.switchCandidates.filter((item) =>
        interactive ? item.recommended : item.recommended && !dismissedSwitchKeys.has(switchCandidateKey(item)),
      );
      if (switchables.length) {
        updateDialogMode.value = 'switch';
        updateDialogInstallCandidates.value = [];
        updateDialogSwitchCandidates.value = switchables;
        updateDialogError.value = '';
        updateInstallResults.value = [];
        updateSwitchResults.value = [];
        updateDialogOpen.value = true;
        return;
      }
      if (interactive) {
        if (report.switchCandidates.length) {
          updateDialogMode.value = 'switch';
          updateDialogInstallCandidates.value = [];
          updateDialogSwitchCandidates.value = report.switchCandidates;
          updateDialogError.value = '';
          updateInstallResults.value = [];
          updateSwitchResults.value = [];
          updateDialogOpen.value = true;
        } else {
          updateNotice.value = '已完成本地目录扫描：当前没有更新的未安装包体，也没有待切换的新版本应用。';
        }
      }
    } catch (error) {
      if (!unmounted && request === scanRequest && interactive) packageError.value = `本地包体扫描失败：${errorMessage(error)}`;
    } finally {
      if (!unmounted && request === scanRequest) scanningUpdates.value = false;
    }
  }
  function closeUpdateDialog() {
    if (updateDialogBusy.value) return;
    if (updateDialogMode.value === 'install') {
      for (const item of updateDialogInstallCandidates.value) {
        dismissedInstallKeys.add(installCandidateKey(item));
      }
    } else {
      for (const item of updateDialogSwitchCandidates.value) {
        dismissedSwitchKeys.add(switchCandidateKey(item));
      }
    }
    updateDialogOpen.value = false;
    updateDialogError.value = '';
  }
  async function handleInstallCandidates(candidateIds: string[]) {
    if (!host.available || updateDialogBusy.value || !candidateIds.length) return;
    updateDialogBusy.value = true;
    updateDialogError.value = '';
    updateInstallResults.value = [];
    updateSwitchResults.value = [];
    try {
      const response = await host.installPackageCandidates(candidateIds);
      if (unmounted) return;
      updateCatalog(response.catalog);
      updateInstallResults.value = response.results;
      const newlyInstalledIds = response.results
        .filter((item) => item.status === 'installed' && item.moduleId)
        .map((item) => item.moduleId as string);
      // Refresh scan report silently so inline banners stay accurate
      void refreshScanReport();
      if (newlyInstalledIds.length) {
        const opened = openSwitchPrompt(newlyInstalledIds, true);
        if (!opened) {
          updateDialogOpen.value = false;
          updateNotice.value = `已安装 ${newlyInstalledIds.length} 个新版本包体。`;
        }
      } else if (response.results.every((item) => item.status === 'duplicate')) {
        updateDialogOpen.value = false;
        updateNotice.value = '所选包体均已存在，未重复安装。';
      }
    } catch (error) {
      if (!unmounted) updateDialogError.value = errorMessage(error);
    } finally {
      if (!unmounted) updateDialogBusy.value = false;
    }
  }
  async function handleSwitchVersions(targets: SwitchVersionTarget[]) {
    if (!host.available || updateDialogBusy.value || !targets.length) return;
    updateDialogBusy.value = true;
    updateDialogError.value = '';
    updateSwitchResults.value = [];
    try {
      const response = await host.switchPackageVersions(targets);
      if (unmounted) return;
      updateCatalog(response.catalog);
      updateSwitchResults.value = response.results;
      void refreshScanReport();
      const failed = response.results.filter((item) => !item.ok);
      if (!failed.length) {
        updateDialogOpen.value = false;
        updateNotice.value = `已成功切换 ${response.results.length} 个应用到新版本。`;
      } else {
        const remaining = deriveSwitchCandidates(response.catalog).filter((cand) =>
          failed.some((item) => item.id === cand.moduleId),
        );
        updateDialogSwitchCandidates.value = remaining;
        if (!remaining.length) updateDialogOpen.value = false;
      }
    } catch (error) {
      if (!unmounted) updateDialogError.value = errorMessage(error);
    } finally {
      if (!unmounted) updateDialogBusy.value = false;
    }
  }
  async function handleSetAutoPrompt(enabled: boolean) {
    if (!host.available) return;
    try {
      const saved = await host.savePackageUpdates(enabled);
      updateSettings(saved);
    } catch (error) {
      if (!unmounted) updateDialogError.value = `保存自动提示偏好失败：${errorMessage(error)}`;
    }
  }
  function handleManualImported(moduleIds: string[]) {
    if (!moduleIds.length) return;
    if (settings.value.packageUpdates?.autoPrompt) {
      openSwitchPrompt(moduleIds, false);
    }
  }
  async function checkRemoteUpdates(force: boolean) {
    if (unmounted || !host.available || !host.checkCatalogUpdates || checkingRemoteUpdates.value
      || !settingsReady.value || settings.value.packageUpdates?.remoteCheckEnabled === false) return;
    if (!force && info.value?.moduleSmoke) return;
    const request = ++remoteRequest;
    checkingRemoteUpdates.value = true;
    try {
      const report = await host.checkCatalogUpdates(force);
      if (!unmounted && request === remoteRequest) checkedReport.value = report;
    } catch (error) {
      if (unmounted || request !== remoteRequest) return;
      // Native cancellation may arrive before the settings-changed subscription.
      const reason = errorMessage(error);
      if (reason.startsWith('CATALOG_CHECK_SUPERSEDED:')) return;
      packageError.value = `插件库更新检查失败：${reason}`;
    } finally {
      if (!unmounted && request === remoteRequest) checkingRemoteUpdates.value = false;
    }
  }
  async function dismissAppBanner() {
    const app = pendingAppUpdate.value;
    if (!app || !host.dismissCatalogUpdate) return;
    try {
      const saved = await host.dismissCatalogUpdate('app', app.latestVersion, null);
      updateSettings(saved);
    } catch (error) {
      if (!unmounted) packageError.value = '忽略版本失败：' + errorMessage(error);
    }
  }
  function recordDownloadProgress(ev: DownloadProgressEvent) {
    if (unmounted) return;
    if (ev.phase === 'done' || ev.phase === 'cancelled' || ev.phase === 'failed') {
      const next = { ...downloadProgress.value };
      delete next[ev.downloadId];
      downloadProgress.value = next;
    } else {
      downloadProgress.value = { ...downloadProgress.value, [ev.downloadId]: ev };
    }
  }

  watch([
    () => catalogSchedulerReady.value && settingsReady.value && !info.value?.moduleSmoke,
    () => settings.value.packageUpdates?.remoteCheckEnabled !== false,
    () => settings.value.packageUpdates?.checkIntervalHours ?? 6,
    () => settings.value.packageUpdates?.officialCatalogUrl,
    () => settings.value.packageUpdates?.includePrerelease,
    () => JSON.stringify(settings.value.packageUpdates?.sources),
  ] as const, ([ready, enabled, hours], _, onCleanup) => {
    remoteRequest++;
    checkingRemoteUpdates.value = false;
    checkedReport.value = null;
    onCleanup(scheduleCatalogChecks(ready && enabled, hours, () => { void checkRemoteUpdates(false); }));
  }, { flush: 'sync' });

  return {
    catalogLoading, packageError, scanReport, scanningUpdates, remoteReport, checkingRemoteUpdates,
    downloadProgress, recordDownloadProgress, catalogSchedulerReady, updateNotice, updateDialogOpen,
    updateDialogMode, updateDialogInstallCandidates, updateDialogSwitchCandidates, updateDialogBusy,
    updateDialogError, updateInstallResults, updateSwitchResults, pendingPackagesBadge, pendingAppUpdate,
    refreshCatalog, updateCatalog, runUpdateScan, openSwitchPrompt, closeUpdateDialog, handleInstallCandidates,
    handleSwitchVersions, handleSetAutoPrompt, handleManualImported, checkRemoteUpdates, dismissAppBanner,
  };
}
