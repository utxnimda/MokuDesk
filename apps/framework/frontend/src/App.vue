<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { Activity, ArrowUpRight, Blocks, ChevronLeft, ChevronRight, CircleHelp, Eye, EyeOff, Grid2X2, History, Monitor, Package, Palette, Settings2 } from '@lucide/vue';
import appIconUrl from './assets/app-icon.png';
import WorkspacePage from './components/WorkspacePage.vue';
import DiagnosticsPage from './components/DiagnosticsPage.vue';
import SettingsPage from './components/SettingsPage.vue';
import PackageFrame from './components/PackageFrame.vue';
import PackagesPage from './components/PackagesPage.vue';
import PackageUpdatesDialog from './components/PackageUpdatesDialog.vue';
import VersionPage from './components/VersionPage.vue';
import { buildVersion } from './core/release';
import { clonePackageUpdateSettings, DEFAULT_SETTINGS, errorMessage, host as desktopHost, type HostAdapter, type HostInfo, type Settings, type StageVisual, type Theme, type UIStyle } from './core/host';
import {
  EMPTY_CATALOG,
  canOpenPackage,
  deriveSwitchCandidates,
  packageKey,
  type CatalogCheckReport,
  type DownloadProgressEvent,
  type InstallCandidate,
  type InstallCandidateResult,
  type PackageCatalog,
  type PackageUpdatesScan,
  type SwitchCandidate,
  type SwitchVersionResult,
  type SwitchVersionTarget,
} from './core/packages';
import { uiStylePreset } from './core/ui-styles';
import CompanionOverlay from './companions/CompanionOverlay.vue';
import { useSmartCompanion } from './companions/smart-controller';
import LumenBackdrop from './components/LumenBackdrop.vue';
import WindowControls from './components/WindowControls.vue';
import { canDisplayCompanion, findCompanion, mergeCompanionCatalog, type CompanionCatalog, type CompanionModel } from './companions/contracts';
import { createPetPortraitProvider } from './companions/portraits';
import { clonePersonalization, type Personalization } from './core/personalization';
import { surfaceEffects } from './core/appearance-state';
import './lumen.css';

const props = defineProps<{ adapter?: HostAdapter; companions?: CompanionCatalog }>();
const host = props.adapter ?? desktopHost;
const currentPage = ref('workspace');
const settingsInitialSection = ref<string>('style');
const packagesInitialTab = ref<'installed' | 'library'>('installed');
const info = ref<HostInfo | null>(null);
const settings = ref<Settings>({
  ...DEFAULT_SETTINGS,
  personalization: clonePersonalization(DEFAULT_SETTINGS.personalization),
  packageUpdates: clonePackageUpdateSettings(DEFAULT_SETTINGS.packageUpdates),
});
const theme = ref<Theme>('system');
const uiStyle = ref<UIStyle>(DEFAULT_SETTINGS.uiStyle);
const frostedGlass = ref<boolean>(DEFAULT_SETTINGS.frostedGlass ?? false);
const stageVisual = ref<StageVisual>(DEFAULT_SETTINGS.stageVisual ?? 'orbit');
const personalization = ref(clonePersonalization(DEFAULT_SETTINGS.personalization));
const companionError = ref('');
const companionRecall = ref(0);
const resolvedSurfaceEffects = computed(() => surfaceEffects(uiStyle.value, frostedGlass.value));
let companionDesired = '';
let companionQueue = Promise.resolve();
const content = ref<HTMLElement | null>(null);
const activeStyle = computed(() => uiStylePreset(uiStyle.value));
const initializing = ref(host.available);
const infoError = ref(''); const settingsError = ref(''); const packageError = ref('');
const runtimeError = ref('');
const settingsReady = ref(false);
const customCompanions = ref<CompanionModel[]>([]);
const mergedCompanions = computed<CompanionCatalog | undefined>(() =>
  props.companions || customCompanions.value.length
    ? mergeCompanionCatalog(props.companions, customCompanions.value)
    : undefined,
);
const heroCompanion = computed<CompanionModel | undefined>(() => {
  if (!personalization.value.pet.stageEnabled) return undefined;
  return findCompanion(mergedCompanions.value, personalization.value.pet.modelId)
    ?? findCompanion(mergedCompanions.value, null);
});
const livePortraitCatalog: CompanionCatalog = {
  get defaultId() { return mergedCompanions.value?.defaultId ?? null; },
  get models() { return mergedCompanions.value?.models ?? []; },
};
const petPortraits = host.available && props.companions
  ? createPetPortraitProvider(livePortraitCatalog, () => settingsReady.value ? settings.value.personalization.pet : null)
  : undefined;
const hostError = computed(() => [infoError.value, settingsError.value].filter(Boolean).join('；'));
const catalog = ref<PackageCatalog>(EMPTY_CATALOG);
const catalogLoading = ref(false);
const scanReport = ref<PackageUpdatesScan | null>(null);
const scanningUpdates = ref(false);
const remoteReport = ref<CatalogCheckReport | null>(null);
const checkingRemoteUpdates = ref(false);
const downloadProgress = ref<Record<string, DownloadProgressEvent>>({});
let remoteStartupTimer: ReturnType<typeof setTimeout> | null = null;
let remoteIntervalTimer: ReturnType<typeof setInterval> | null = null;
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
const visited = ref(new Set<string>());
const modules = computed(() => catalog.value.modules.filter(canOpenPackage));
const mountedModules = computed(() => modules.value.filter((module) => visited.value.has(module.id)));
const resolvedTheme = ref<Exclude<Theme, 'system'>>('light');
const smart = useSmartCompanion(host, resolvedTheme, id => {
  if (id === 'settings') settingsInitialSection.value = 'companion';
  navigate(id);
});
const unsubscribe: Array<() => void> = [];
let unmounted = false;
let settingsRequest = 0;
const systemTheme = window.matchMedia('(prefers-color-scheme: dark)');
const selectedModule = computed(() => modules.value.find((module) => module.id === currentPage.value));
const pageLabel = computed(() => ({ workspace: '工作台', packages: '功能管理', diagnostics: '运行诊断', settings: '设置', version: '版本与更新' }[currentPage.value] ?? selectedModule.value?.label ?? '工作台'));
const builtinNavigation = [{ id: 'workspace', label: '工作台', icon: Grid2X2 }, { id: 'packages', label: '功能管理', icon: Package }, { id: 'diagnostics', label: '运行诊断', icon: Activity }, { id: 'version', label: '版本与更新', icon: History }];

function applyTheme() { resolvedTheme.value = theme.value === 'system' ? (systemTheme.matches ? 'dark' : 'light') : theme.value; document.documentElement.dataset.theme = resolvedTheme.value; }
watch(theme, applyTheme, { immediate: true });
watch(uiStyle, (value) => { document.documentElement.dataset.uiStyle = value; }, { immediate: true });
watch(frostedGlass, (value) => { document.documentElement.dataset.frosted = value ? 'true' : 'false'; }, { immediate: true });
systemTheme.addEventListener('change', applyTheme);
function onWindowFocus() {
  if (!host.available || info.value?.moduleSmoke || !settingsReady.value) return;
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
  if (remoteStartupTimer) clearTimeout(remoteStartupTimer);
  if (remoteIntervalTimer) clearInterval(remoteIntervalTimer);
  petPortraits?.dispose();
  settingsRequest++;
  systemTheme.removeEventListener('change', applyTheme);
  window.removeEventListener('focus', onWindowFocus);
  unsubscribe.forEach((dispose) => dispose());
});

watch(resolvedSurfaceEffects, (effects) => {
  const root = document.documentElement;
  root.dataset.material = effects.material;
  root.dataset.motion = effects.motion;
  root.style.setProperty('--glass-opacity', effects.transparency + '%');
}, { immediate: true });

function reconcileCompanion(value: Personalization['pet']) {
  if (!host.available) return;
  const shouldShow = canDisplayCompanion(mergedCompanions.value, value, 'desktop');
  const desired = JSON.stringify({ pet: value, shouldShow });
  if (desired === companionDesired) return;
  companionDesired = desired;
  companionQueue = companionQueue.then(async () => {
    if (unmounted || desired !== companionDesired) return;
    companionError.value = '';
    if (shouldShow) await host.showCompanion();
    else await host.hideCompanion();
  }).catch((error) => {
    if (!unmounted && desired === companionDesired) { companionDesired = ''; companionError.value = '宠物窗口操作失败：' + errorMessage(error); }
  });
}
watch(mergedCompanions, () => { reconcileCompanion(settings.value.personalization.pet); }, { deep: true });

async function refreshCustomCompanions() {
  if (!host.available || !host.listCustomCompanions) return;
  try {
    const list = await host.listCustomCompanions();
    if (!unmounted) customCompanions.value = Array.isArray(list) ? list : [];
  } catch (error) {
    if (!unmounted) companionError.value = '读取自定义桌宠失败：' + errorMessage(error);
  }
}

async function refreshInfo() {
  if (!host.available) return;
  infoError.value = '';
  try { info.value = await host.getInfo(); } catch (error) { infoError.value = errorMessage(error); }
}

function updateSettings(value: Settings) {
  // Native save broadcasts may arrive after its response. An identical saved
  // value must not cancel a new preview made while that notification was in flight.
  if (JSON.stringify(settings.value) !== JSON.stringify(value)) {
    const previous = settings.value;
    const preserveTheme = currentPage.value === 'settings' && theme.value !== previous.theme && value.theme === previous.theme;
    const preserveStyle = currentPage.value === 'settings' && uiStyle.value !== previous.uiStyle && value.uiStyle === previous.uiStyle;
    const preserveFrosted = currentPage.value === 'settings' && frostedGlass.value !== (previous.frostedGlass ?? false) && (value.frostedGlass ?? false) === (previous.frostedGlass ?? false);
    const preserveVisual = currentPage.value === 'settings' && stageVisual.value !== (previous.stageVisual ?? 'orbit') && (value.stageVisual ?? 'orbit') === (previous.stageVisual ?? 'orbit');
    settings.value = {
      ...value,
      frostedGlass: value.frostedGlass ?? false,
      stageVisual: value.stageVisual ?? 'orbit',
      personalization: clonePersonalization(value.personalization),
      packageUpdates: clonePackageUpdateSettings(value.packageUpdates),
    };
    if (!preserveTheme) theme.value = value.theme;
    if (!preserveStyle) uiStyle.value = value.uiStyle;
    if (!preserveFrosted) frostedGlass.value = value.frostedGlass ?? false;
    if (!preserveVisual) stageVisual.value = value.stageVisual ?? 'orbit';
    personalization.value = clonePersonalization(value.personalization);
  }
  // Native preference commands own companion window effects. Replaying them
  // from an asynchronous settings mirror can hide a newer menu or window.
}
function previewTheme(value: Theme) {
  theme.value = value;
  if (!host.available) settings.value = { ...settings.value, theme: value };
}
function previewStyle(value: UIStyle) {
  uiStyle.value = value;
  if (!host.available) settings.value = { ...settings.value, uiStyle: value };
}
function previewFrosted(value: boolean) {
  frostedGlass.value = value;
  if (!host.available) settings.value = { ...settings.value, frostedGlass: value };
}
function previewStageVisual(value: StageVisual) {
  stageVisual.value = value;
  if (!host.available) settings.value = { ...settings.value, stageVisual: value };
}
async function selectWorkspaceVisual(value: StageVisual) {
  stageVisual.value = value;
  if (!host.available || !settingsReady.value) {
    settings.value = { ...settings.value, stageVisual: value };
    return;
  }
  try {
    const saved = await host.saveAppearance({ ...settings.value, stageVisual: value });
    updateSettings(saved);
  } catch (error) {
    settingsError.value = errorMessage(error);
  }
}
function previewPersonalization(value: Personalization) {
  personalization.value = clonePersonalization(value);
  if (!host.available) {
    settings.value = { ...settings.value, personalization: clonePersonalization(value) };
    if (value.pet.enabled) companionRecall.value++;
  }
}
function updateCatalog(value: PackageCatalog) {
  if (value.hostApi !== 1 && value.hostApi !== 2) { packageError.value = '功能目录的宿主接口版本不匹配。'; return; }
  const available = new Set(value.modules.filter(canOpenPackage).map((module) => module.id));
  for (const id of visited.value) if (!available.has(id)) visited.value.delete(id);
  catalog.value = value;
  if (!['workspace', 'packages', 'diagnostics', 'settings', 'version'].includes(currentPage.value) && !modules.value.some((module) => module.id === currentPage.value)) currentPage.value = 'packages';
}
async function refreshCatalog() {
  if (!host.available) return;
  catalogLoading.value = true; packageError.value = '';
  try { updateCatalog(await host.listPackages()); }
  catch (error) { packageError.value = errorMessage(error); }
  finally { catalogLoading.value = false; }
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
async function runUpdateScan(interactive: boolean) {
  if (!host.available || scanningUpdates.value) return;
  if (!interactive && (!settingsReady.value || !settings.value.packageUpdates?.autoPrompt || info.value?.moduleSmoke)) return;
  scanningUpdates.value = true;
  if (interactive) updateNotice.value = '';
  lastAutoScanAt = Date.now();
  try {
    const report = await host.scanPackageUpdates();
    if (unmounted) return;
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
    if (interactive) packageError.value = `本地包体扫描失败：${errorMessage(error)}`;
  } finally {
    scanningUpdates.value = false;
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
    updateCatalog(response.catalog);
    updateInstallResults.value = response.results;
    const newlyInstalledIds = response.results
      .filter((item) => item.status === 'installed' && item.moduleId)
      .map((item) => item.moduleId as string);
    // Refresh scan report silently so inline banners stay accurate
    void host.scanPackageUpdates().then((report) => { if (!unmounted) scanReport.value = report; }).catch(() => {});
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
    updateDialogError.value = errorMessage(error);
  } finally {
    updateDialogBusy.value = false;
  }
}
async function handleSwitchVersions(targets: SwitchVersionTarget[]) {
  if (!host.available || updateDialogBusy.value || !targets.length) return;
  updateDialogBusy.value = true;
  updateDialogError.value = '';
  updateSwitchResults.value = [];
  try {
    const response = await host.switchPackageVersions(targets);
    updateCatalog(response.catalog);
    updateSwitchResults.value = response.results;
    void host.scanPackageUpdates().then((report) => { if (!unmounted) scanReport.value = report; }).catch(() => {});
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
    updateDialogError.value = errorMessage(error);
  } finally {
    updateDialogBusy.value = false;
  }
}
async function handleSetAutoPrompt(enabled: boolean) {
  if (!host.available) return;
  try {
    const saved = await host.savePackageUpdates(enabled);
    updateSettings(saved);
  } catch (error) {
    updateDialogError.value = `保存自动提示偏好失败：${errorMessage(error)}`;
  }
}
function handleManualImported(moduleIds: string[]) {
  if (!moduleIds.length) return;
  if (settings.value.packageUpdates?.autoPrompt) {
    openSwitchPrompt(moduleIds, false);
  }
}
async function checkRemoteUpdates(force: boolean) {
  if (!host.available || !host.checkCatalogUpdates || checkingRemoteUpdates.value) return;
  if (!force && (info.value?.moduleSmoke || !settingsReady.value || settings.value.packageUpdates?.remoteCheckEnabled === false)) {
    return;
  }
  checkingRemoteUpdates.value = true;
  try {
    const report = await host.checkCatalogUpdates(force);
    if (!unmounted) remoteReport.value = report;
  } catch (error) {
    if (force) packageError.value = `插件库更新检查失败：${errorMessage(error)}`;
  } finally {
    checkingRemoteUpdates.value = false;
  }
}
async function dismissAppBanner() {
  const app = pendingAppUpdate.value;
  if (!app || !host.dismissCatalogUpdate) return;
  try {
    const saved = await host.dismissCatalogUpdate('app', app.latestVersion, null);
    updateSettings(saved);
    void checkRemoteUpdates(false);
  } catch { /* ignore */ }
}
function openPluginLibrary() {
  packagesInitialTab.value = 'library';
  navigate('packages');
  if (!remoteReport.value && settings.value.packageUpdates?.remoteCheckEnabled !== false) {
    void checkRemoteUpdates(false);
  }
}
function openUpdateSettings() {
  settingsInitialSection.value = 'updates';
  navigate('settings');
}
function navigate(page: string) {
  if (page !== 'settings') settingsInitialSection.value = 'style';
  if (page !== 'packages') packagesInitialTab.value = 'installed';
  if (currentPage.value === 'settings' && page !== 'settings' && host.available) {
    theme.value = settings.value.theme;
    uiStyle.value = settings.value.uiStyle;
    frostedGlass.value = settings.value.frostedGlass ?? false;
    stageVisual.value = settings.value.stageVisual ?? 'orbit';
    personalization.value = clonePersonalization(settings.value.personalization);
  }
  currentPage.value = page;
  if (modules.value.some((module) => module.id === page)) visited.value.add(page);
  void nextTick(() => { content.value?.scrollTo({ top: 0, behavior: 'instant' }); });
}

async function loadDesktopState() {
  if (!host.available) return;
  const request = ++settingsRequest;
  initializing.value = true;
  infoError.value = ''; settingsError.value = '';
  const results = await Promise.allSettled([host.getInfo(), host.getSettings()]);
  if (results[0].status === 'fulfilled') info.value = results[0].value;
  else infoError.value = errorMessage(results[0].reason);
  if (!unmounted && request === settingsRequest) {
    if (results[1].status === 'fulfilled') { updateSettings(results[1].value); settingsReady.value = true; reconcileCompanion(results[1].value.personalization.pet); }
    else { settingsError.value = errorMessage(results[1].reason); settingsReady.value = false; }
  }
  initializing.value = false;
}
onMounted(async () => {
  if (host.available) {
    try {
      const dispose = await host.subscribeCompanionRecall(() => { companionRecall.value++; });
      if (unmounted) dispose(); else unsubscribe.push(dispose);
    } catch (error) { companionError.value = '宠物召回订阅失败：' + errorMessage(error); }
    try {
      const dispose = await host.subscribePackagesChanged(() => { void refreshCatalog(); });
      if (unmounted) dispose(); else unsubscribe.push(dispose);
    } catch (error) { packageError.value = `功能状态订阅失败：${errorMessage(error)}`; }
    if (host.subscribeModuleToolsOpen) {
      try {
        const dispose = await host.subscribeModuleToolsOpen(({ moduleId, focus }) => {
          if (!modules.value.some((module) => module.id === moduleId)) return;
          const next = new Set(visited.value);
          next.add(moduleId);
          visited.value = next;
          if (focus) navigate(moduleId);
        });
        if (unmounted) dispose(); else unsubscribe.push(dispose);
      } catch (error) { packageError.value = `页签协同唤醒订阅失败：${errorMessage(error)}`; }
    }
    if (host.subscribeCompanionsChanged) {
      try {
        const dispose = await host.subscribeCompanionsChanged(() => { void refreshCustomCompanions(); });
        if (unmounted) dispose(); else unsubscribe.push(dispose);
      } catch (error) { companionError.value = '自定义桌宠订阅失败：' + errorMessage(error); }
    }
    if (host.subscribeCatalogDownloadProgress) {
      try {
        const dispose = await host.subscribeCatalogDownloadProgress((ev) => {
          if (unmounted) return;
          if (ev.phase === 'done' || ev.phase === 'cancelled' || ev.phase === 'failed') {
            const next = { ...downloadProgress.value };
            delete next[ev.downloadId];
            downloadProgress.value = next;
          } else {
            downloadProgress.value = { ...downloadProgress.value, [ev.downloadId]: ev };
          }
        });
        if (unmounted) dispose(); else unsubscribe.push(dispose);
      } catch { /* non-fatal progress event subscription */ }
    }
    await refreshCustomCompanions();
  }
  await loadDesktopState();
  if (host.available) {
    try {
      const dispose = await host.subscribeSettingsChanged(() => {
        const request = ++settingsRequest;
        void host.getSettings().then((value) => { if (!unmounted && request === settingsRequest) updateSettings(value); }).catch((error) => { if (!unmounted && request === settingsRequest) settingsError.value = errorMessage(error); });
      });
      if (unmounted) dispose(); else unsubscribe.push(dispose);
    } catch (error) { settingsError.value = '设置订阅失败：' + errorMessage(error); }
  }
  await refreshCatalog();
  if (info.value?.moduleSmoke) {
    try {
      const dispose = await host.subscribeSmokeNavigate((id) => { void refreshCatalog().then(() => { if (modules.value.some((module) => module.id === id)) navigate(id); }); });
      if (unmounted) dispose(); else unsubscribe.push(dispose);
    } catch (error) { packageError.value = `模块验证订阅失败：${errorMessage(error)}`; }
  }
  if (host.available) {
    try { await host.frontendReady(); }
    catch (error) { infoError.value = `前端就绪通知失败：${errorMessage(error)}`; }
    if (!info.value?.moduleSmoke && settingsReady.value && settings.value.packageUpdates?.autoPrompt) {
      void runUpdateScan(false);
    }
    if (!info.value?.moduleSmoke && settingsReady.value && settings.value.packageUpdates?.remoteCheckEnabled !== false) {
      // Delay initial static catalog check by 10s so startup stays instant; respects host 6h ETag cache.
      remoteStartupTimer = setTimeout(() => {
        if (!unmounted) void checkRemoteUpdates(false);
      }, 10_000);
      remoteIntervalTimer = setInterval(() => {
        if (!unmounted && settings.value.packageUpdates?.remoteCheckEnabled !== false && (settings.value.packageUpdates?.checkIntervalHours ?? 6) > 0) {
          void checkRemoteUpdates(false);
        }
      }, 30 * 60 * 1000);
    }
  }
});
const isTopBarStyle = computed(() => uiStyle.value === 'lumen');
const ZEN_STORAGE_KEY = 'mokudesk:workspace-zen:v1';
const workspaceZen = ref<boolean>((() => {
  try { return typeof window !== 'undefined' && window.localStorage?.getItem(ZEN_STORAGE_KEY) === '1'; }
  catch { return false; }
})());
const isZenActive = computed(() => currentPage.value === 'workspace' && workspaceZen.value);
function setWorkspaceZen(next: boolean) {
  workspaceZen.value = next;
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.setItem(ZEN_STORAGE_KEY, next ? '1' : '0');
    }
  } catch { /* ignore storage errors */ }
}
function onGlobalKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && isZenActive.value) {
    setWorkspaceZen(false);
  }
}
onMounted(() => { window.addEventListener('keydown', onGlobalKeydown); });
onUnmounted(() => { window.removeEventListener('keydown', onGlobalKeydown); });
const navScrollRef = ref<HTMLElement | null>(null);
const navCanScrollLeft = ref(false);
const navCanScrollRight = ref(false);
let navResizeObserver: ResizeObserver | null = null;

function syncNavOverflow() {
  const el = navScrollRef.value;
  if (!el || !isTopBarStyle.value) {
    navCanScrollLeft.value = false;
    navCanScrollRight.value = false;
    return;
  }
  navCanScrollLeft.value = el.scrollLeft > 2;
  navCanScrollRight.value = el.scrollLeft + el.clientWidth < el.scrollWidth - 2;
}
function scrollTopNav(direction: -1 | 1) {
  const el = navScrollRef.value;
  if (!el) return;
  el.scrollBy({ left: direction * 220, behavior: 'smooth' });
}
function onTopNavWheel(event: WheelEvent) {
  if (!isTopBarStyle.value) return;
  const el = navScrollRef.value;
  if (!el || el.scrollWidth <= el.clientWidth + 1) return;
  const delta = Math.abs(event.deltaY) >= Math.abs(event.deltaX) ? event.deltaY : event.deltaX;
  if (delta === 0) return;
  event.preventDefault();
  el.scrollLeft += delta;
  syncNavOverflow();
}
watch([modules, uiStyle], () => { void nextTick(syncNavOverflow); }, { deep: true });
watch(currentPage, () => {
  void nextTick(() => {
    const el = navScrollRef.value;
    if (!el || !isTopBarStyle.value) return;
    el.querySelector<HTMLElement>('.nav-item.active')?.scrollIntoView({ inline: 'nearest', block: 'nearest', behavior: 'smooth' });
    syncNavOverflow();
  });
});
onMounted(() => {
  const el = navScrollRef.value;
  if (el && typeof ResizeObserver !== 'undefined') {
    navResizeObserver = new ResizeObserver(syncNavOverflow);
    navResizeObserver.observe(el);
  }
  void nextTick(syncNavOverflow);
});
onUnmounted(() => {
  navResizeObserver?.disconnect();
  navResizeObserver = null;
});
function startWindowDrag(event: MouseEvent) {
  if (!host.available || !host.startWindowDrag || event.button !== 0) return;
  const target = event.target as HTMLElement | null;
  if (target?.closest('button, a, input, select, textarea, [role="button"]')) return;
  if (event.detail === 2) {
    void host.toggleMaximizeWindow?.().catch(() => {});
    return;
  }
  void host.startWindowDrag().catch(() => {});
}
function onShellPointerMove(event: PointerEvent) {
  if (uiStyle.value !== 'lumen') return;
  const el = event.currentTarget as HTMLElement | null;
  if (!el) return;
  el.style.setProperty('--lumen-mx', `${event.clientX}px`);
  el.style.setProperty('--lumen-my', `${event.clientY}px`);
}
</script>

<template>
  <div class="app-shell" :class="{ 'has-module': Boolean(selectedModule), 'is-zen-view': isZenActive }" :data-ui-style="uiStyle" @pointermove="onShellPointerMove">
    <LumenBackdrop :palette="resolvedTheme" />
    <aside class="sidebar" @mousedown="startWindowDrag">
      <div class="brand"><span class="brand-mark"><img :src="appIconUrl" alt="" class="brand-avatar" /></span><div><strong>MokuDesk</strong><button v-if="selectedModule" class="brand-style-switch" aria-label="切换界面风格" @click="navigate('settings')"><Palette :size="11" /><span>{{ activeStyle.label }}</span></button><span v-else>LOCAL WORKSPACE</span></div></div>
      <div class="sidebar-rule"></div>
      <div class="sidebar-scroll-wrap" :class="{ 'can-scroll-left': navCanScrollLeft, 'can-scroll-right': navCanScrollRight }">
      <button v-if="isTopBarStyle && navCanScrollLeft" class="nav-scroll-arrow is-left" aria-label="向左滚动导航" @click="scrollTopNav(-1)"><ChevronLeft :size="15" /></button>
      <div ref="navScrollRef" class="sidebar-scroll" @scroll="syncNavOverflow" @wheel="onTopNavWheel">
      <div class="navigation-label">工作空间</div>
      <nav class="navigation" aria-label="主导航"><button v-for="item in builtinNavigation" :key="item.id" class="nav-item" :class="{ active: currentPage === item.id }" :aria-current="currentPage === item.id ? 'page' : undefined" @click="navigate(item.id)"><component :is="item.icon" :size="18" :stroke-width="1.65" /><span>{{ item.label }}</span><span v-if="item.id === 'packages' && pendingPackagesBadge > 0" class="nav-update-badge" :title="`${pendingPackagesBadge} 项可用更新`">{{ pendingPackagesBadge }}</span><span v-else-if="item.id === 'version' && pendingAppUpdate" class="nav-update-dot" :title="`发现 MokuDesk v${pendingAppUpdate.latestVersion}`"></span><ChevronRight v-if="currentPage === item.id" :size="14" class="nav-arrow" /></button></nav>
      <template v-if="modules.length"><div class="navigation-label module-nav-label">功能模块</div><nav class="navigation" aria-label="功能模块"><button v-for="module in modules" :key="module.id" class="nav-item" :class="{ active: currentPage === module.id }" :aria-current="currentPage === module.id ? 'page' : undefined" @click="navigate(module.id)"><Blocks :size="18" :stroke-width="1.65" /><span>{{ module.label }}</span></button></nav></template>
      </div>
      <button v-if="isTopBarStyle && navCanScrollRight" class="nav-scroll-arrow is-right" aria-label="向右滚动导航" @click="scrollTopNav(1)"><ChevronRight :size="15" /></button>
      </div>
      <div class="sidebar-bottom"><div class="sidebar-note"><div class="note-icon"><CircleHelp :size="16" /></div><p>一个框架，<br />容纳你的下一个想法。</p><ArrowUpRight :size="15" /></div><button v-if="currentPage === 'workspace'" type="button" class="nav-item zen-topbar-btn" :class="{ active: isZenActive }" :aria-pressed="isZenActive" :title="isZenActive ? '显示工作台面板 (Esc)' : '隐藏选项以展示纯净背景'" :aria-label="isZenActive ? '显示工作台面板' : '隐藏选项以展示纯净背景'" @click="setWorkspaceZen(!workspaceZen)"><Eye v-if="isZenActive" :size="17" :stroke-width="1.65" /><EyeOff v-else :size="17" :stroke-width="1.65" /></button><button class="nav-item" :class="{ active: currentPage === 'settings' }" :aria-current="currentPage === 'settings' ? 'page' : undefined" @click="navigate('settings')"><Settings2 :size="18" :stroke-width="1.65" /><span>设置</span></button><button class="sidebar-version" :class="{ 'has-changes': buildVersion.git.dirty === true }" aria-label="查看应用版本与更新记录" @click="navigate('version')"><span class="version-dot"></span><span>{{ buildVersion.git.dirty === true ? '未提交构建' : '本地运行' }}</span><span class="version-number">{{ buildVersion.appVersion === 'unknown' ? '版本未知' : `v${buildVersion.appVersion}` }}</span></button><WindowControls v-if="isTopBarStyle" :host="host" /></div>
    </aside>
    <div class="main-shell">
      <div v-if="host.available && selectedModule && !isTopBarStyle" class="module-window-bar" @mousedown="startWindowDrag">
        <span>MokuDesk · {{ pageLabel }}</span>
        <WindowControls :host="host" />
      </div>
      <header v-if="!selectedModule && !isTopBarStyle" class="topbar" @mousedown="startWindowDrag">
        <div class="breadcrumb"><span>MokuDesk</span><ChevronRight :size="13" /><strong>{{ pageLabel }}</strong></div>
        <div class="topbar-actions"><button class="style-switch" aria-label="切换界面风格" @click="navigate('settings')"><Palette :size="15" /><span>{{ activeStyle.label }}</span></button><span class="environment-pill"><Monitor :size="13" />{{ host.available ? '桌面环境' : '浏览器预览' }}</span><WindowControls :host="host" /></div>
      </header>
      <main ref="content" class="main-content" :class="{ 'is-module-view': Boolean(selectedModule) }" :aria-label="pageLabel">
        <div v-if="companionError || smart?.failure" class="alert alert-error" role="alert"><strong>宠物状态</strong><span>{{ companionError || smart?.failure }}</span><button class="button button-quiet button-small" @click="settingsInitialSection = 'companion'; navigate('settings')">打开设置</button></div>
        <div v-if="!host.available" class="preview-banner"><Monitor :size="15" /><span>浏览器预览，桌面能力不可用</span><span class="preview-detail">可预览界面与主题</span></div>
        <div v-if="initializing" class="alert" role="status">正在读取桌面环境与设置…</div>
        <div v-if="hostError" class="alert alert-error" role="alert"><strong>桌面状态读取失败</strong><span>{{ hostError }}</span><button class="button button-quiet button-small" :disabled="initializing" @click="loadDesktopState">重新读取状态与设置</button></div>
        <div v-if="packageError" class="alert alert-error" role="alert"><strong>功能目录或实例操作失败</strong><span>{{ packageError }}</span><button class="button button-quiet button-small" :disabled="catalogLoading" @click="refreshCatalog">重新读取功能目录</button></div>
        <div v-if="runtimeError" class="alert alert-error" role="alert"><strong>功能运行记录</strong><span>{{ runtimeError }}</span><div class="button-row"><button class="button button-quiet button-small" @click="navigate('packages')">查看功能管理</button><button class="button button-quiet button-small" @click="runtimeError = ''">知道了</button></div></div>
        <div v-if="updateNotice" class="alert alert-success update-inline-banner" role="status"><span>{{ updateNotice }}</span><button class="button button-quiet button-small" @click="updateNotice = ''">知道了</button></div>
        <div v-if="pendingAppUpdate && currentPage !== 'version' && !selectedModule && !isZenActive && settings.packageUpdates?.autoPrompt !== false" class="alert update-inline-banner" role="status">
          <div>
            <strong>发现 MokuDesk 新版本 v{{ pendingAppUpdate.latestVersion }}</strong>
            <span>当前版本 v{{ pendingAppUpdate.currentVersion }}。前往「版本与更新」可查看更新日志并校验下载。</span>
          </div>
          <div class="button-row">
            <button class="button button-primary button-small" @click="navigate('version')">查看新版本</button>
            <button class="button button-quiet button-small" @click="dismissAppBanner">忽略此版本</button>
          </div>
        </div>
        <WorkspacePage v-if="currentPage === 'workspace'" :modules="modules" :desktop="host.available" :ui-style="uiStyle" :palette="resolvedTheme" :stage-visual="stageVisual" :loading="catalogLoading" :companion="heroCompanion" :companion-action="personalization.pet.stageAction" :companion-opacity="personalization.pet.opacity" :zen="workspaceZen" @navigate="navigate" @toggle-zen="setWorkspaceZen($event)" @select-visual="selectWorkspaceVisual" />
        <DiagnosticsPage v-else-if="currentPage === 'diagnostics'" :host="host" :info="info" @refresh="refreshInfo" />
        <SettingsPage v-else-if="currentPage === 'settings'" :host="host" :settings="settings" :settings-ready="settingsReady" :companions="mergedCompanions" :scan-report="scanReport" :scanning="scanningUpdates" :checking-remote="checkingRemoteUpdates" :initial-section="settingsInitialSection" @saved="updateSettings" @preview-theme="previewTheme" @preview-style="previewStyle" @preview-frosted="previewFrosted" @preview-stage-visual="previewStageVisual" @preview-personalization="previewPersonalization" @scan-updates="runUpdateScan(true)" @check-remote-updates="checkRemoteUpdates($event)" @open-plugin-library="openPluginLibrary" />
        <VersionPage v-else-if="currentPage === 'version'" :host-version="info?.appVersion" :host="host" :app-update="remoteReport?.appUpdate ?? null" :checking="checkingRemoteUpdates" :remote-enabled="settings.packageUpdates?.remoteCheckEnabled !== false" :downloads="downloadProgress" @check-updates="checkRemoteUpdates($event)" @settings-changed="updateSettings" />
        <PackagesPage v-else-if="currentPage === 'packages'" :host="host" :catalog="catalog" :loading="catalogLoading" :scan-report="scanReport" :scanning="scanningUpdates" :remote-report="remoteReport" :checking-remote="checkingRemoteUpdates" :remote-enabled="settings.packageUpdates?.remoteCheckEnabled !== false" :downloads="downloadProgress" :initial-tab="packagesInitialTab" @changed="updateCatalog" @settings-changed="updateSettings" @refresh="refreshCatalog" @open="navigate" @scan-updates="runUpdateScan(true)" @check-remote-updates="checkRemoteUpdates($event)" @open-switch-prompt="openSwitchPrompt()" @open-update-settings="openUpdateSettings" @imported-new="handleManualImported" />
        <PackageFrame v-for="module in mountedModules" v-show="currentPage === module.id" :key="packageKey(module)" :module="module" :host="host" :theme="resolvedTheme" :ui-style="uiStyle" :frosted="frostedGlass" :stage-visual="stageVisual" :surface-effects="resolvedSurfaceEffects" :pet-portraits="petPortraits" @failure="runtimeError = $event" />
        <footer v-if="!selectedModule && !isZenActive" class="main-footer"><span>MOKUDESK / PERSONAL TOOLKIT</span><span>清晰的边界 · 按需的能力</span></footer>
      </main>
    </div>
  </div>
  <PackageUpdatesDialog
    :open="updateDialogOpen"
    :mode="updateDialogMode"
    :install-candidates="updateDialogInstallCandidates"
    :switch-candidates="updateDialogSwitchCandidates"
    :busy="updateDialogBusy"
    :auto-prompt="settings.packageUpdates?.autoPrompt ?? true"
    :error="updateDialogError"
    :install-results="updateInstallResults"
    :switch-results="updateSwitchResults"
    @close="closeUpdateDialog"
    @install="handleInstallCandidates"
    @switch="handleSwitchVersions"
    @set-auto-prompt="handleSetAutoPrompt"
    @open-packages="closeUpdateDialog(); navigate('packages')"
  />
  <CompanionOverlay v-if="mergedCompanions" :host="host" :catalog="mergedCompanions" :settings="personalization.pet" :recall-key="companionRecall" @saved="updateSettings" @preview="previewPersonalization({ pet: $event })" />
</template>

<style scoped>
button.sidebar-version { width: 100%; text-align: left; background: transparent; border-right: 0; border-bottom: 0; border-left: 0; }
button.sidebar-version:hover { color: var(--sidebar-strong-hover, #dbe8fb); }
button.sidebar-version .version-number { color: var(--sidebar-version-number, #9baec8); }
button.sidebar-version.has-changes .version-dot { background: var(--sidebar-dirty, #dfad6f); }
button.sidebar-version.has-changes > span:nth-child(2) { color: var(--sidebar-dirty, #dfad6f); }
.nav-update-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 5px; border-radius: 999px;
  background: var(--accent); color: var(--on-accent, #fff); font-size: 10px; font-weight: 650;
  margin-left: auto;
}
.nav-update-dot {
  width: 7px; height: 7px; border-radius: 50%; background: var(--accent);
  box-shadow: 0 0 8px var(--accent-glow, var(--accent));
  margin-left: auto;
}
</style>
