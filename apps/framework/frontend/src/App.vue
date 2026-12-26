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
import { errorMessage, host as desktopHost, type HostAdapter, type HostInfo } from './core/host';
import { EMPTY_CATALOG, packageKey, type PackageCatalog } from './core/packages';
import { moduleRoute } from './core/navigation';
import { useNavigation } from './core/use-navigation';
import { usePackageUpdates } from './core/use-package-updates';
import { useShellSettings } from './core/use-shell-settings';
import { uiStylePreset } from './core/ui-styles';
import CompanionOverlay from './companions/CompanionOverlay.vue';
import { useSmartCompanion } from './companions/smart-controller';
import LumenBackdrop from './components/LumenBackdrop.vue';
import WindowControls from './components/WindowControls.vue';
import { canDisplayCompanion, findCompanion, mergeCompanionCatalog, type CompanionCatalog, type CompanionModel } from './companions/contracts';
import { createPetPortraitProvider } from './companions/portraits';
import type { Personalization } from './core/personalization';
import './lumen.css';

const props = defineProps<{ adapter?: HostAdapter; companions?: CompanionCatalog }>();
const host = props.adapter ?? desktopHost;
const info = ref<HostInfo | null>(null);
const catalog = ref<PackageCatalog>(EMPTY_CATALOG);
const {
  route, settingsInitialSection, packagesInitialTab, content, modules, mountedModules, currentPage,
  selectedModule, pageLabel, openModule, openUpdateSettings, navigateModule, navigate,
} = useNavigation(catalog);
const {
  settings, settingsError, settingsReady, theme, uiStyle, stageVisual, frostedGlass, personalization,
  resolvedTheme, resolvedSurfaceEffects, companionRecall, updateSettings, loadSettings, subscribeSettings,
  previewTheme, previewStyle, previewFrosted, previewStageVisual, previewPersonalization, selectWorkspaceVisual,
} = useShellSettings(host, currentPage);
const {
  catalogLoading, packageError, scanReport, scanningUpdates, remoteReport, checkingRemoteUpdates,
  downloadProgress, recordDownloadProgress, catalogSchedulerReady, updateNotice, updateDialogOpen,
  updateDialogMode, updateDialogInstallCandidates, updateDialogSwitchCandidates, updateDialogBusy,
  updateDialogError, updateInstallResults, updateSwitchResults, pendingPackagesBadge, pendingAppUpdate,
  refreshCatalog, updateCatalog, runUpdateScan, openSwitchPrompt, closeUpdateDialog, handleInstallCandidates,
  handleSwitchVersions, handleSetAutoPrompt, handleManualImported, checkRemoteUpdates, dismissAppBanner,
} = usePackageUpdates(host, { catalog, route, info, settings, settingsReady, updateSettings });

const companionError = ref('');
let companionDesired = '';
let companionQueue = Promise.resolve();
const activeStyle = computed(() => uiStylePreset(uiStyle.value));
const initializing = ref(host.available);
const infoError = ref('');
let infoRequest = 0;
const runtimeError = ref('');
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
const smart = useSmartCompanion(host, resolvedTheme, (id, builtin) => {
  if (builtin) settingsInitialSection.value = 'companion';
  navigate(builtin ? 'settings' : moduleRoute(id));
});
const unsubscribe: Array<() => void> = [];
let unmounted = false;
const builtinNavigation = [{ id: 'workspace', label: '工作台', icon: Grid2X2 }, { id: 'packages', label: '功能管理', icon: Package }, { id: 'diagnostics', label: '运行诊断', icon: Activity }, { id: 'version', label: '版本与更新', icon: History }] as const;

onUnmounted(() => {
  unmounted = true;
  petPortraits?.dispose();
  unsubscribe.forEach(dispose => dispose());
});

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
  if (!host.available || unmounted) return;
  const request = ++infoRequest;
  infoError.value = '';
  try {
    const value = await host.getInfo();
    if (!unmounted && request === infoRequest) info.value = value;
  } catch (error) {
    if (!unmounted && request === infoRequest) infoError.value = errorMessage(error);
  }
}

function openPluginLibrary() {
  packagesInitialTab.value = 'library';
  navigate('packages');
  if (!remoteReport.value && settings.value.packageUpdates?.remoteCheckEnabled !== false) {
    void checkRemoteUpdates(false);
  }
}
async function loadDesktopState() {
  if (!host.available || unmounted) return;
  initializing.value = true;
  const [, saved] = await Promise.all([refreshInfo(), loadSettings()]);
  if (unmounted) return;
  if (saved && saved === settings.value) reconcileCompanion(saved.personalization.pet);
  initializing.value = false;
}

// Subscription errors must survive unrelated catalog and preference refreshes.
type Subscribe = () => Promise<() => void>;
interface FailedSubscription { start: Subscribe; label: string; message: string }
const missingSubscriptions = ref<FailedSubscription[]>([]);
const retryingSubscriptions = ref(false);
const subscriptionError = computed(() => missingSubscriptions.value.map(item => item.message).join('；'));

async function subscribe(start: Subscribe, label: string) {
  if (unmounted) return;
  try {
    const dispose = await start();
    if (unmounted) dispose();
    else unsubscribe.push(dispose);
  } catch (cause) {
    if (!unmounted) missingSubscriptions.value.push({ start, label, message: label + '：' + errorMessage(cause) });
  }
}

async function retrySubscriptions() {
  if (retryingSubscriptions.value || !missingSubscriptions.value.length) return;
  retryingSubscriptions.value = true;
  try {
    const failed = missingSubscriptions.value.splice(0);
    for (const { start, label } of failed) await subscribe(start, label);
    if (!unmounted) await Promise.all([loadSettings(), refreshCatalog(), refreshCustomCompanions()]);
  } finally {
    retryingSubscriptions.value = false;
  }
}

onMounted(async () => {
  if (!host.available) return;
  await subscribe(() => host.subscribeCompanionRecall(() => { companionRecall.value++; }),
    '宠物召回订阅失败');
  await subscribe(() => host.subscribePackagesChanged(() => { void refreshCatalog(); }),
    '功能状态订阅失败');
  if (host.subscribeModuleToolsOpen) {
    await subscribe(() => host.subscribeModuleToolsOpen!(({ moduleId, focus }) => openModule(moduleId, focus)),
      '页签协同唤醒订阅失败');
  }
  if (host.subscribeCompanionsChanged) {
    await subscribe(() => host.subscribeCompanionsChanged!(() => { void refreshCustomCompanions(); }),
      '自定义桌宠订阅失败');
  }
  if (host.subscribeCatalogDownloadProgress) {
    await subscribe(() => host.subscribeCatalogDownloadProgress!(recordDownloadProgress),
      '下载进度订阅失败');
  }
  if (unmounted) return;
  await refreshCustomCompanions();
  await loadDesktopState();
  await subscribe(subscribeSettings, '设置订阅失败');
  await refreshCatalog();
  if (unmounted) return;
  if (info.value?.moduleSmoke) {
    await subscribe(() => host.subscribeSmokeNavigate(id => {
      const previous = route.value;
      void refreshCatalog().then(() => {
        if (!unmounted && previous === route.value) openModule(id, true);
      });
    }), '模块验证订阅失败');
  }
  if (unmounted) return;
  try { await host.frontendReady(); }
  catch (error) { if (!unmounted) infoError.value = '前端就绪通知失败：' + errorMessage(error); }
  if (unmounted) return;
  if (!info.value?.moduleSmoke && settingsReady.value && settings.value.packageUpdates?.autoPrompt) {
    void runUpdateScan(false);
  }
  catalogSchedulerReady.value = true;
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
watch(route, () => {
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
// Only the workspace welcome panel consumes the pointer gradient.
let pointerFrame: number | null = null;
let pointerX = 0;
let pointerY = 0;
function cancelPointerFrame() {
  if (pointerFrame !== null) window.cancelAnimationFrame(pointerFrame);
  pointerFrame = null;
}
const showPointerGlow = computed(() => currentPage.value === 'workspace' && !isZenActive.value && uiStyle.value === 'lumen');
watch(showPointerGlow, visible => { if (!visible) cancelPointerFrame(); }, { flush: 'sync' });
onUnmounted(cancelPointerFrame);

function onShellPointerMove(event: PointerEvent) {
  if (!showPointerGlow.value || document.hidden) return;
  const el = event.currentTarget as HTMLElement | null;
  if (!el) return;
  pointerX = event.clientX;
  pointerY = event.clientY;
  if (pointerFrame !== null) return;
  pointerFrame = window.requestAnimationFrame(() => {
    pointerFrame = null;
    if (document.hidden || !showPointerGlow.value) return;
    el.style.setProperty('--lumen-mx', `${pointerX}px`);
    el.style.setProperty('--lumen-my', `${pointerY}px`);
  });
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
      <template v-if="modules.length"><div class="navigation-label module-nav-label">功能模块</div><nav class="navigation" aria-label="功能模块"><button v-for="module in modules" :key="module.id" class="nav-item" :class="{ active: selectedModule?.id === module.id }" :aria-current="selectedModule?.id === module.id ? 'page' : undefined" @click="navigateModule(module.id)"><Blocks :size="18" :stroke-width="1.65" /><span>{{ module.label }}</span></button></nav></template>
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
        <div v-if="subscriptionError" class="alert alert-error" role="alert"><strong>桌面事件订阅失败</strong><span>{{ subscriptionError }}</span><button class="button button-quiet button-small" :disabled="retryingSubscriptions" @click="retrySubscriptions">重试订阅</button></div>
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
        <WorkspacePage v-if="currentPage === 'workspace'" :modules="modules" :desktop="host.available" :ui-style="uiStyle" :palette="resolvedTheme" :stage-visual="stageVisual" :loading="catalogLoading" :companion="heroCompanion" :companion-action="personalization.pet.stageAction" :companion-opacity="personalization.pet.opacity" :zen="workspaceZen" @navigate="navigate" @open-module="navigateModule" @toggle-zen="setWorkspaceZen($event)" @select-visual="selectWorkspaceVisual" />
        <DiagnosticsPage v-else-if="currentPage === 'diagnostics'" :host="host" :info="info" @refresh="refreshInfo" />
        <SettingsPage v-else-if="currentPage === 'settings'" :host="host" :settings="settings" :settings-ready="settingsReady" :companions="mergedCompanions" :scan-report="scanReport" :scanning="scanningUpdates" :checking-remote="checkingRemoteUpdates" v-model:initial-section="settingsInitialSection" @saved="updateSettings" @preview-theme="previewTheme" @preview-style="previewStyle" @preview-frosted="previewFrosted" @preview-stage-visual="previewStageVisual" @preview-personalization="previewPersonalization" @scan-updates="runUpdateScan(true)" @check-remote-updates="checkRemoteUpdates($event)" @open-plugin-library="openPluginLibrary" />
        <VersionPage v-else-if="currentPage === 'version'" :host-version="info?.appVersion" :host="host" :app-update="remoteReport?.appUpdate ?? null" :checking="checkingRemoteUpdates" :remote-enabled="settings.packageUpdates?.remoteCheckEnabled !== false" :downloads="downloadProgress" @check-updates="checkRemoteUpdates($event)" @settings-changed="updateSettings" />
        <PackagesPage v-else-if="currentPage === 'packages'" :host="host" :catalog="catalog" :loading="catalogLoading" :scan-report="scanReport" :scanning="scanningUpdates" :remote-report="remoteReport" :checking-remote="checkingRemoteUpdates" :remote-enabled="settings.packageUpdates?.remoteCheckEnabled !== false" :downloads="downloadProgress" :initial-tab="packagesInitialTab" @changed="updateCatalog" @settings-changed="updateSettings" @refresh="refreshCatalog" @open="navigateModule" @scan-updates="runUpdateScan(true)" @check-remote-updates="checkRemoteUpdates($event)" @open-switch-prompt="openSwitchPrompt()" @open-update-settings="openUpdateSettings" @imported-new="handleManualImported" />
        <PackageFrame v-for="module in mountedModules" v-show="selectedModule?.id === module.id" :active="selectedModule?.id === module.id" :key="packageKey(module)" :module="module" :host="host" :theme="resolvedTheme" :ui-style="uiStyle" :frosted="frostedGlass" :stage-visual="stageVisual" :surface-effects="resolvedSurfaceEffects" :pet-portraits="petPortraits" @failure="runtimeError = $event" />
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
