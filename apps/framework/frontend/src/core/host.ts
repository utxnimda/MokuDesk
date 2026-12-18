import type { HostModuleSummary, HostOpenModuleResult, HostTool, HostToolIdentity } from '../../../module-sdk/src/module-tools';
import { invoke, isTauri } from '@tauri-apps/api/core';
import { getCurrentWebviewWindow } from '@tauri-apps/api/webviewWindow';
import frameworkDefaults from '../../../../../config/framework/defaults.json';
import type {
  AppAssetDownloadResult,
  CatalogCheckReport,
  CatalogDownloadModuleResponse,
  DownloadProgressEvent,
  InstallCandidatesResponse,
  PackageCatalog,
  PackageInstance,
  PackageUpdatesScan,
  ProbeSourceResult,
  RemotePluginSource,
  SwitchVersionsResponse,
  SwitchVersionTarget,
} from './packages';
import type { CompanionStageConfig, Personalization, PetPreferenceChange } from './personalization';
export type { CompanionStageConfig, Personalization, PetSettings } from './personalization';
import type { CompanionModel } from '../companions/contracts';
import type { CompanionHitMask } from '../companions/hit-mask';
export type { CompanionHitMask } from '../companions/hit-mask';
import type { Appearance, UIStyle } from '../../../module-sdk/src/index';
import type { ModuleSurfaceOptions } from '../../../module-sdk/src/module-surface';
import type { StageVisual } from './stage-visuals';

export type Theme = 'system' | Appearance;
export type { UIStyle } from '../../../module-sdk/src/index';
export type { StageVisual } from './stage-visuals';

export interface PackageUpdateSettings {
  autoPrompt: boolean;
  scanDirectories: string[];
  remoteCheckEnabled?: boolean;
  checkIntervalHours?: number;
  officialCatalogUrl?: string | null;
  includePrerelease?: boolean;
  sources?: RemotePluginSource[];
  dismissedAppVersion?: string | null;
  dismissedModuleVersions?: Record<string, string>;
}

export function clonePackageUpdateSettings(
  value?: Partial<PackageUpdateSettings> | null,
): Required<PackageUpdateSettings> {
  return {
    autoPrompt: value?.autoPrompt ?? true,
    scanDirectories: [...(value?.scanDirectories ?? [])],
    remoteCheckEnabled: value?.remoteCheckEnabled ?? true,
    checkIntervalHours: value?.checkIntervalHours ?? 6,
    officialCatalogUrl: value?.officialCatalogUrl ?? null,
    includePrerelease: value?.includePrerelease ?? false,
    sources: (value?.sources ?? []).map((src) => ({ ...src })),
    dismissedAppVersion: value?.dismissedAppVersion ?? null,
    dismissedModuleVersions: { ...(value?.dismissedModuleVersions ?? {}) },
  };
}

export interface Settings {
  schemaVersion: 1;
  theme: Theme;
  uiStyle: UIStyle;
  frostedGlass: boolean;
  stageVisual: StageVisual;
  closeToTray: boolean;
  personalization: Personalization;
  packageUpdates: PackageUpdateSettings;
}

export interface HostInfo {
  appVersion: string;
  platform: string;
  architecture: string;
  dataDir: string;
  workerState: 'stopped' | 'running';
  packaged: boolean;
  moduleSmoke?: boolean;
}

export interface PingResult {
  message: 'pong';
  protocolVersion: 1;
  pid: number;
  pythonVersion: string;
}

export interface CompanionMenuContext { generation: number; modelId: string; canAnimate: boolean }
export interface PackageSurfaceContext { generation: string; instance: PackageInstance; view: string; context: Record<string, unknown>; alwaysOnTop: boolean }

export interface DesktopHost {
  readonly available: boolean;
  getInfo(): Promise<HostInfo>;
  callWorker<T>(method: string, params?: Record<string, unknown>): Promise<T>;
  stopWorker(): Promise<void>;
  frontendReady(): Promise<void>;
  startWindowDrag?(): Promise<void>;
  minimizeWindow?(): Promise<void>;
  toggleMaximizeWindow?(): Promise<boolean>;
  isWindowMaximized?(): Promise<boolean>;
  closeWindow?(): Promise<void>;
}

export interface SettingsHost {
  getSettings(): Promise<Settings>;
  saveSettings(settings: Settings): Promise<Settings>;
  saveAppearance(settings: Settings): Promise<Settings>;
  subscribeSettingsChanged(callback: () => void): Promise<() => void>;
}

export interface UpdateHost {
  savePackageUpdates(autoPrompt: boolean): Promise<Settings>;
  saveRemoteUpdates?(options: {
    remoteCheckEnabled: boolean;
    checkIntervalHours: number;
    includePrerelease: boolean;
    officialCatalogUrl: string | null;
  }): Promise<Settings>;
  addPackageScanDir(): Promise<Settings>;
  removePackageScanDir(path: string): Promise<Settings>;
  checkCatalogUpdates?(force?: boolean): Promise<CatalogCheckReport>;
  probeCatalogSource?(url: string): Promise<ProbeSourceResult>;
  addCatalogSource?(url: string, name?: string | null): Promise<Settings>;
  removeCatalogSource?(sourceId: string): Promise<Settings>;
  toggleCatalogSource?(sourceId: string, enabled: boolean): Promise<Settings>;
  dismissCatalogUpdate?(targetType: 'app' | 'module', version: string, moduleId?: string | null): Promise<Settings>;
  clearDismissedUpdates?(): Promise<Settings>;
  downloadCatalogModule?(options: {
    downloadId: string;
    sourceId: string;
    moduleId: string;
    version: string;
    allowSourceOverride?: boolean;
  }): Promise<CatalogDownloadModuleResponse>;
  downloadCatalogAppAsset?(options: {
    downloadId: string;
    version: string;
    assetKind: 'setup' | 'portable';
  }): Promise<AppAssetDownloadResult>;
  cancelCatalogDownload?(downloadId: string): Promise<boolean>;
  revealCatalogAppAsset?(path: string): Promise<void>;
  openCatalogExternal?(url: string): Promise<void>;
  subscribeCatalogDownloadProgress?(callback: (event: DownloadProgressEvent) => void): Promise<() => void>;
  scanPackageUpdates(): Promise<PackageUpdatesScan>;
  installPackageCandidates(candidateIds: string[]): Promise<InstallCandidatesResponse>;
  switchPackageVersions(targets: SwitchVersionTarget[]): Promise<SwitchVersionsResponse>;
}

export interface CompanionHost {
  readonly smart?: import('../companions/smart').SmartBridge;
  selectCompanion(modelId: string | null): Promise<Settings>;
  configureCompanion?(config: CompanionStageConfig): Promise<Settings>;
  listCustomCompanions?(): Promise<CompanionModel[]>;
  deleteCustomCompanion?(id: string): Promise<CompanionModel[]>;
  installCustomCompanionFromModule?(token: string, exportId: string): Promise<CompanionModel>;
  subscribeCompanionsChanged?(callback: () => void): Promise<() => void>;
  updateCompanion(change: PetPreferenceChange, menuGeneration?: number): Promise<Settings>;
  openCompanionApp(): Promise<void>;
  showCompanionMenu(modelId: string, canAnimate: boolean): Promise<CompanionMenuContext>;
  getCompanionMenuContext(): Promise<CompanionMenuContext>;
  closeCompanionMenu(generation: number): Promise<void>;
  companionMenuReady(generation: number): Promise<void>;
  subscribeCompanionMenuChanged(callback: () => void): Promise<() => void>;
  showCompanion(): Promise<void>;
  hideCompanion(menuGeneration?: number): Promise<void>;
  startCompanionDrag(): Promise<void>;
  setCompanionHitMask?(mask: CompanionHitMask | null): Promise<void>;
  getCompanionState(): Promise<{ visible: boolean }>;
  companionReady(modelId: string): Promise<void>;
  subscribeCompanionVisibilityChanged(callback: (visible: boolean) => void): Promise<() => void>;
  subscribeCompanionRecall(callback: () => void): Promise<() => void>;
}

export interface PackageHost {
  listPackages(): Promise<PackageCatalog>;
  importPackage(): Promise<PackageCatalog>;
  selectPackage(id: string, version: string, digest: string): Promise<PackageCatalog>;
  setPackageEnabled(id: string, enabled: boolean): Promise<PackageCatalog>;
  openPackage(id: string): Promise<PackageInstance>;
  callPackage<T>(token: string, method: string, params?: Record<string, unknown>): Promise<T>;
  closePackage(token: string): Promise<void>;
  reportPackageReady(token: string, id: string, version: string, digest: string): Promise<void>;
  reportPackageLoadFailed(token: string, reason: string): Promise<PackageCatalog>;
  subscribePackagesChanged(callback: () => void): Promise<() => void>;
  subscribeSmokeNavigate(callback: (id: string) => void): Promise<() => void>;
}

export interface PackageSurfaceHost {
  openPackageSurface(token: string, options: ModuleSurfaceOptions): Promise<void>;
  getPackageSurfaceContext(): Promise<PackageSurfaceContext>;
  callPackageSurface<T>(generation: string, method: string, params?: Record<string, unknown>): Promise<T>;
  closePackageSurface(generation: string): Promise<void>;
  startPackageSurfaceDrag(generation: string): Promise<void>;
  setPackageSurfaceAlwaysOnTop(generation: string, enabled: boolean): Promise<void>;
}

export interface PackageToolHost {
  listPackageTools?(token: string): Promise<HostTool[]>;
  listPackageToolModules?(token: string): Promise<HostModuleSummary[]>;
  openPackageToolModule?(token: string, moduleId: string, focus?: boolean): Promise<HostOpenModuleResult>;
  grantPackageTools?(token: string, tools: HostToolIdentity[]): Promise<string>;
  callPackageTool?(token: string, tool: HostToolIdentity, args: Record<string, unknown>, grantRevision: string): Promise<unknown>;
  subscribeModuleToolsOpen?(callback: (request: { moduleId: string; focus: boolean }) => void): Promise<() => void>;
}

export interface RemoteWebAppPortMapping {
  localPort: number;
  publicPort: number;
}
export interface RemotePairedDevice {
  id: string;
  name: string;
  createdAt: number;
  lastSeenAt: number;
  revoked: boolean;
}
export interface RemoteAccessConfig {
  schemaVersion: number;
  enabled: boolean;
  transportMode: 'cloudflared' | 'lan' | 'tailscale';
  lanHost: string;
  tailscaleHost: string;
  mainPort: number;
  allowedModules: Record<string, boolean>;
  webappPorts: Record<string, RemoteWebAppPortMapping>;
  devices: RemotePairedDevice[];
}
export interface RemoteEligibleModule {
  id: string;
  label: string;
  version: string;
  digest: string;
  mode: 'dedicated' | 'responsive' | 'webapp-proxy';
  entry: string;
  webApp: boolean;
  methods: string[];
  allowed: boolean;
  running: boolean;
}
export interface RemoteGatewayRuntime {
  running: boolean;
  transportMode: 'cloudflared' | 'lan' | 'tailscale';
  mainPort: number | null;
  publicUrl: string | null;
  boundWebapps: Array<{ moduleId: string; localPort: number; publicPort: number; publicUrl?: string | null }>;
  lastError: string | null;
}
export interface RemoteAccessStatus {
  config: RemoteAccessConfig;
  runtime: RemoteGatewayRuntime;
  tailscaleDetected: string | null;
  lanDetected: string | null;
  cloudflared: { installed: boolean; version: string; path: string | null };
  eligibleModules: RemoteEligibleModule[];
}
export interface RemotePairingTicket {
  url: string;
  token: string;
  expiresInSeconds: number;
}
export interface RemoteConfigUpdatePayload {
  enabled: boolean;
  transportMode: 'cloudflared' | 'lan' | 'tailscale';
  lanHost: string;
  tailscaleHost: string;
  mainPort: number;
  allowedModules: Record<string, boolean>;
  webappPorts: Record<string, RemoteWebAppPortMapping>;
}
export interface RemoteAccessHost {
  getRemoteStatus?(): Promise<RemoteAccessStatus>;
  saveRemoteConfig?(payload: RemoteConfigUpdatePayload): Promise<RemoteAccessStatus>;
  installRemoteCloudflared?(): Promise<RemoteAccessStatus>;
  createRemotePairTicket?(): Promise<RemotePairingTicket>;
  revokeRemoteDevice?(deviceId: string): Promise<RemoteAccessStatus>;
}

// Existing clients may still pass one adapter. Individual controllers require only their capabilities.
export interface HostAdapter extends DesktopHost, SettingsHost, UpdateHost, CompanionHost,
  PackageHost, PackageSurfaceHost, PackageToolHost, RemoteAccessHost {}

export type InvokeBridge = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;
export type EventBridge = (event: string, callback: (payload: unknown) => void) => Promise<() => void>;

// This is only a form draft until settings_get succeeds. Never persist this fallback.
export const DEFAULT_SETTINGS = Object.freeze(frameworkDefaults as Settings);
export const BROWSER_UNAVAILABLE = '浏览器预览，桌面能力不可用。请通过桌面应用运行此操作。';

/** Only this adapter knows about Tauri. Features consume the framework contract. */
export function createHostAdapter(bridge?: InvokeBridge, events?: EventBridge): HostAdapter {
  async function request<T>(command: string, args?: Record<string, unknown>): Promise<T> {
    if (!bridge) throw new Error(BROWSER_UNAVAILABLE);
    return bridge<T>(command, args);
  }

  return {
    available: Boolean(bridge),
    smart: bridge && events ? {
      request: (payload) => request('smart_request', { request: payload }),
      surface: (payload) => request('smart_surface', { request: payload }),
      window: (action, automatic, pinned) => request('companion_panel_window', { action, automatic, pinned }),
      listen: <T>(event: 'smart-update-pet'|'smart-update-panel'|'smart-update-menu'|'smart-action'|'smart-snapshot', handler:(value:T)=>void) => events(event, value=>handler(value as T)),
    } : undefined,
    getInfo: () => request('host_info'),
    getSettings: () => request('settings_get'),
    saveSettings: (settings) => request('settings_save', { settings }),
    saveAppearance: ({ theme, uiStyle, frostedGlass = false, stageVisual = 'orbit', closeToTray }) =>
      request('settings_save_appearance', { theme, uiStyle, frostedGlass, stageVisual, closeToTray }),
    savePackageUpdates: (autoPrompt) => request('settings_save_package_updates', { autoPrompt }),
    saveRemoteUpdates: ({ remoteCheckEnabled, checkIntervalHours, includePrerelease, officialCatalogUrl }) =>
      request('settings_save_remote_updates', {
        remoteCheckEnabled,
        checkIntervalHours,
        includePrerelease,
        officialCatalogUrl,
      }),
    addPackageScanDir: () => request('modules_add_scan_dir'),
    removePackageScanDir: (path) => request('modules_remove_scan_dir', { path }),
    checkCatalogUpdates: (force = false) => request('catalog_check_updates', { force }),
    probeCatalogSource: (url) => request('catalog_probe_source', { url }),
    addCatalogSource: (url, name = null) => request('catalog_add_source', { url, name }),
    removeCatalogSource: (sourceId) => request('catalog_remove_source', { sourceId }),
    toggleCatalogSource: (sourceId, enabled) => request('catalog_toggle_source', { sourceId, enabled }),
    dismissCatalogUpdate: (targetType, version, moduleId = null) =>
      request('catalog_dismiss_update', { targetType, moduleId, version }),
    clearDismissedUpdates: () => request('catalog_clear_dismissed'),
    downloadCatalogModule: ({ downloadId, sourceId, moduleId, version, allowSourceOverride = false }) =>
      request('catalog_download_module', {
        downloadId,
        sourceId,
        moduleId,
        version,
        allowSourceOverride,
      }),
    downloadCatalogAppAsset: ({ downloadId, version, assetKind }) =>
      request('catalog_download_app_asset', { downloadId, version, assetKind }),
    cancelCatalogDownload: (downloadId) => request('catalog_cancel_download', { downloadId }),
    revealCatalogAppAsset: (path) => request('catalog_reveal_app_asset', { path }),
    openCatalogExternal: (url) => request('catalog_open_external', { url }),
    subscribeCatalogDownloadProgress: (callback) =>
      events
        ? events('catalog-download-progress', (payload) => {
            if (payload && typeof payload === 'object') callback(payload as DownloadProgressEvent);
          })
        : Promise.resolve(() => {}),
    selectCompanion: (modelId) => request('companion_select', { modelId }),
    configureCompanion: (config) => request('companion_configure', { config }),
    listCustomCompanions: () => request('companion_list_custom'),
    deleteCustomCompanion: (id) => request('companion_delete_custom', { id }),
    installCustomCompanionFromModule: (token, exportId) => request('companion_install_from_module', { token, exportId }),
    subscribeCompanionsChanged: (callback) => events ? events('companions-changed', callback) : Promise.resolve(() => {}),
    updateCompanion: (change, menuGeneration) => request('companion_update', menuGeneration === undefined ? { change } : { change, menuGeneration }),
    openCompanionApp: () => request('companion_open_main'),
    showCompanionMenu: (modelId, canAnimate) => request('companion_menu_show', { modelId, canAnimate }),
    getCompanionMenuContext: () => request('companion_menu_get_context'),
    closeCompanionMenu: (generation) => request('companion_menu_close', { generation }),
    companionMenuReady: (generation) => request('companion_menu_ready', { generation }),
    subscribeCompanionMenuChanged: (callback) => events ? events('companion-menu-context-changed', callback) : Promise.resolve(() => {}),
    showCompanion: () => request('companion_show'),
    hideCompanion: (menuGeneration) => request('companion_hide', menuGeneration === undefined ? undefined : { menuGeneration }),
    startCompanionDrag: () => request('companion_start_drag'),
    setCompanionHitMask: (mask) => request('companion_set_hit_mask', { mask }),
    getCompanionState: () => request('companion_get_state'),
    companionReady: (modelId) => request('companion_ready', { modelId }),
    subscribeSettingsChanged: (callback) => events ? events('settings-changed', callback) : Promise.resolve(() => {}),
    subscribeCompanionVisibilityChanged: (callback) => events ? events('companion-visibility-changed', (value) => { if (typeof value === 'boolean') callback(value); }) : Promise.resolve(() => {}),
    subscribeCompanionRecall: (callback) => events ? events('companion-recall', callback) : Promise.resolve(() => {}),
    callWorker: (method, params = {}) => request('worker_call', { method, params }),
    stopWorker: () => request('worker_stop'),
    frontendReady: () => request('frontend_ready'),
    startWindowDrag: () => request('window_start_drag'),
    minimizeWindow: () => request('window_minimize'),
    toggleMaximizeWindow: () => request('window_toggle_maximize'),
    isWindowMaximized: () => request('window_is_maximized'),
    closeWindow: () => request('window_close'),
    listPackages: () => request('modules_list'),
    importPackage: () => request('modules_import'),
    scanPackageUpdates: () => request('modules_scan_updates'),
    installPackageCandidates: (candidateIds) => request('modules_install_candidates', { candidateIds }),
    switchPackageVersions: (targets) => request('modules_switch_versions', { targets }),
    selectPackage: (id, version, digest) => request('modules_select', { id, version, digest }),
    setPackageEnabled: (id, enabled) => request('modules_enable', { id, enabled }),
    openPackage: (id) => request('modules_open', { id }),
    openPackageSurface: (token, options) => request('module_surface_open', { token, options }),
    getPackageSurfaceContext: () => request('module_surface_context'),
    callPackageSurface: (generation, method, params = {}) => request('module_surface_call', { generation, method, params }),
    closePackageSurface: (generation) => request('module_surface_close', { generation }),
    startPackageSurfaceDrag: (generation) => request('module_surface_start_drag', { generation }),
    setPackageSurfaceAlwaysOnTop: (generation, enabled) => request('module_surface_set_always_on_top', { generation, enabled }),
    listPackageTools: token => request('modules_tools_list', { token }),
    listPackageToolModules: token => request('modules_tools_list_modules', { token }),
    openPackageToolModule: (token, moduleId, focus = false) => request('modules_tools_open_module', { token, moduleId, focus }),
    grantPackageTools: (token, tools) => request('modules_tools_grant', { token, tools }),
    callPackageTool: (token, tool, args, grantRevision) => request('modules_tools_call', { token, tool, arguments: args, grantRevision }),
    subscribeModuleToolsOpen: (callback) => events ? events('module-tools-open', (payload) => {
      if (typeof payload === 'object' && payload !== null && 'moduleId' in payload && typeof (payload as { moduleId?: unknown }).moduleId === 'string') {
        callback({
          moduleId: (payload as { moduleId: string }).moduleId,
          focus: (payload as { focus?: unknown }).focus === true,
        });
      }
    }) : Promise.resolve(() => {}),
    callPackage: (token, method, params = {}) => request('modules_call', { token, method, params }),
    closePackage: (token) => request('modules_close', { token }),
    reportPackageReady: (token, id, version, digest) => request('modules_ui_ready', { token, id, version, digest }),
    reportPackageLoadFailed: (token, reason) => request('modules_load_failed', { token, reason }),
    getRemoteStatus: () => request('remote_get_status'),
    saveRemoteConfig: (payload) => request('remote_save_config', { ...payload }),
    installRemoteCloudflared: () => request('remote_install_cloudflared'),
    createRemotePairTicket: () => request('remote_pair_create'),
    revokeRemoteDevice: (deviceId) => request('remote_device_revoke', { deviceId }),
    subscribePackagesChanged: (callback) => events ? events('modules-changed', callback) : Promise.resolve(() => {}),
    subscribeSmokeNavigate: (callback) => events ? events('modules-smoke-navigate', (payload) => {
      const id = typeof payload === 'string' ? payload : typeof payload === 'object' && payload !== null && 'id' in payload ? payload.id : null;
      if (typeof id === 'string') callback(id);
    }) : Promise.resolve(() => {}),
  };
}

const desktop = typeof window !== 'undefined' && isTauri();
export const host = createHostAdapter(
  desktop ? invoke : undefined,
  desktop ? (event, callback) => getCurrentWebviewWindow().listen(event, (message) => callback(message.payload)) : undefined,
);

export function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return typeof error === 'string' ? error : JSON.stringify(error) || '未知错误';
}
