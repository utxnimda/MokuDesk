/** Browser-only module SDK. It deliberately has no Tauri or host-process imports. */
import { parseToolOperation, toolIdentity, type ModuleToolsClient, type HostTool, type HostModuleSummary, type HostOpenModuleResult } from './module-tools';
export type { HostTool, HostToolAccess, HostToolIdentity, HostModuleSummary, HostOpenModuleResult, ModuleToolsClient } from './module-tools';
import { isSurfaceContext, parseSurfaceOperation, type ModuleSurfaceClient, type ModuleSurfaceContext } from './module-surface';
export type { ModuleSurfaceClient, ModuleSurfaceContext, ModuleSurfaceOptions } from './module-surface';
import { parsePetPortraitOperation, type PetPortraitCatalog, type PetPortraitFrame, type PetPortraitsClient } from './pet-portraits';
export type { PetPortraitCatalog, PetPortraitPet, PetPortraitSource, PetPortraitFrame, PetPortraitsClient } from './pet-portraits';
import { parseCompanionOperation, type CompanionStudioClient, type RegisteredCompanion } from './companions';
export type { CompanionStudioClient, RegisteredCompanion } from './companions';
import { isHostBackdropMode, parseAppearanceOperation, type AppearanceOperation, type HostAppearanceClient, type HostAppearanceSnapshot, type HostBackdropMode } from './appearance';
export { isHostBackdropMode, parseAppearanceOperation, type AppearanceOperation, type HostAppearanceClient, type HostAppearanceSnapshot, type HostBackdropMode } from './appearance';
import type { ModuleVisibilityClient } from './visibility';
export { startDisplayPolling, type ModuleVisibilityClient } from './visibility';
export const BRIDGE_PROTOCOL = 1;
// Protocol 1 keeps its legacy nimdadesk:* messages and nd-* fragment keys so
// already installed module packages can still connect after the MokuDesk rename.
export const BROWSER_UNAVAILABLE = '此功能需要由 MokuDesk 打开，独立浏览器不能调用桌面能力。';
/** Resolved appearances; the host resolves its system preference before transport. */
export const SUPPORTED_APPEARANCES = ['light', 'dark', 'dusk', 'sakura', 'ocean'] as const;
export type Appearance = typeof SUPPORTED_APPEARANCES[number];
/** Unified UE5 UI style shared by host and module packages. */
export const SUPPORTED_UI_STYLES = ['lumen'] as const;
export type UIStyle = typeof SUPPORTED_UI_STYLES[number];

/** A bounded visual description only. Wallpaper bytes and local paths stay in the host. */
export interface SurfaceEffects {
  material: 'solid' | 'glass';
  transparency: number;
  motion: 'off' | 'subtle' | 'full';
  transparentBackground: boolean;
}
export const DEFAULT_SURFACE_EFFECTS: Readonly<SurfaceEffects> = Object.freeze({
  material: 'solid', transparency: 78, motion: 'off', transparentBackground: false,
});

/** Protocol 1 base for installed SDKs that do not know a newer appearance. */
export function getBaseTheme(appearance: Appearance): 'light' | 'dark' {
  return appearance === 'dark' || appearance === 'dusk' ? 'dark' : 'light';
}

export interface ModuleIdentity {
  moduleId: string;
  version: string;
  digest: string;
  generation: string;
}
export type HostFormFactor = 'desktop' | 'mobile';
export interface HostViewport {
  readonly formFactor: HostFormFactor;
}
export interface LimitedHost {
  readonly available: boolean;
  /** Live host appearance snapshot, transparent backdrop negotiation, and change subscription. */
  readonly appearance?: HostAppearanceClient;
  /** Read-only form factor reported by the current host shell (defaults to desktop). */
  readonly viewport?: HostViewport;
  /** Undefined on older hosts; context is null in the owning main view. */
  readonly surface?: ModuleSurfaceClient;
  /** Optional display state only. It never grants or revokes worker capabilities. */
  readonly visibility?: ModuleVisibilityClient;
  readonly tools?: ModuleToolsClient;
  readonly petPortraits?: PetPortraitsClient;
  readonly companions?: CompanionStudioClient;
  callWorker<T>(method: string, params?: Record<string, unknown>): Promise<T>;
}
export interface ModuleServices { host: LimitedHost }
export interface ConnectMessage {
  type: 'nimdadesk:connect'; protocol: 1; identity: ModuleIdentity; theme: 'light' | 'dark';
  /** Optional extension: unrecognized values fall back to the protocol 1 base. */
  appearance?: unknown;
  /** Optional extension: older hosts and unknown styles use the simple layout. */
  uiStyle?: unknown;
  /** Optional extension: older hosts retain an opaque, motion-free module surface. */
  surfaceEffects?: unknown;
  frosted?: unknown;
  stageVisual?: unknown;
  hostBackdrop?: unknown;
  viewport?: unknown;
  moduleSurface?: unknown;
  moduleTools?: unknown;
  moduleToolsV2?: unknown;
  moduleToolGrants?: unknown;
  moduleVisibility?: unknown;
  visible?: unknown;
  petPortraits?: unknown;
  companions?: unknown;
}
export interface ModuleBridge {
  host: LimitedHost;
  ready: Promise<ModuleIdentity>;
  dispose(): void;
}

export function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return typeof error === 'string' ? error : JSON.stringify(error) || '未知错误';
}
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
export function matchesSource(event: { origin: string; source: unknown }, source: unknown, origin: string): boolean {
  return source !== null && event.source === source && event.origin === origin && origin !== 'null';
}
export function isConnectMessage(value: unknown, generation: string): value is ConnectMessage {
  if (!isRecord(value) || value.type !== 'nimdadesk:connect' || value.protocol !== BRIDGE_PROTOCOL || !isRecord(value.identity)) return false;
  const identity = value.identity;
  return identity.generation === generation && ['moduleId', 'version', 'digest', 'generation'].every((key) => typeof identity[key] === 'string' && identity[key] !== '')
    && (value.theme === 'light' || value.theme === 'dark');
}

/** Both handshake and later theme events use the same safe, compatible parser. */
export function resolveMessageAppearance(theme: unknown, appearance?: unknown): Appearance | null {
  if (theme !== 'light' && theme !== 'dark') return null;
  return SUPPORTED_APPEARANCES.find((value) => value === appearance) ?? theme;
}

export function resolveMessageUIStyle(uiStyle?: unknown): UIStyle {
  return SUPPORTED_UI_STYLES.find((value) => value === uiStyle) ?? 'lumen';
}

export function resolveMessageSurfaceEffects(value?: unknown): SurfaceEffects {
  const fields = isRecord(value) ? value : {};
  return {
    material: fields.material === 'glass' ? 'glass' : 'solid',
    transparency: typeof fields.transparency === 'number' && Number.isFinite(fields.transparency)
      && fields.transparency >= 40 && fields.transparency <= 100 ? fields.transparency : 78,
    motion: fields.motion === 'subtle' || fields.motion === 'full' ? fields.motion : 'off',
    transparentBackground: fields.transparentBackground === true,
  };
}

function resolveStageVisual(value?: unknown): string {
  return typeof value === 'string' && /^[a-z0-9-]{1,40}$/.test(value) ? value : 'orbit';
}

function applySurfaceEffects(value?: unknown, extra?: { frosted?: unknown; stageVisual?: unknown; backdrop?: HostBackdropMode }) {
  const effects = resolveMessageSurfaceEffects(value);
  const frosted = typeof extra?.frosted === 'boolean' ? extra.frosted : effects.material === 'glass';
  const stageVisual = resolveStageVisual(extra?.stageVisual);
  const backdrop: HostBackdropMode = extra?.backdrop ?? 'opaque';
  const root = document.documentElement;
  root.dataset.material = effects.material;
  root.dataset.motion = effects.motion;
  root.dataset.shellBackground = String(effects.transparentBackground);
  root.dataset.frosted = String(frosted);
  root.dataset.stageVisual = stageVisual;
  root.dataset.hostBackdrop = backdrop;
  root.style.setProperty('--glass-opacity', `${effects.transparency}%`);
  return { effects, frosted, stageVisual, backdrop };
}

export function createModuleBridge(options: { visibility?: boolean; petPortraits?: boolean; companions?: boolean; backdrop?: HostBackdropMode } = {}): ModuleBridge {
  const fragment = new URLSearchParams(window.location.hash.slice(1));
  const parentOrigin = fragment.get('nd-host-origin') ?? '';
  const generation = fragment.get('nd-generation') ?? '';
  const initialBackdrop: HostBackdropMode = isHostBackdropMode(options.backdrop) ? options.backdrop : 'opaque';
  let active = true;
  let accepted = false;
  let tools: ModuleToolsClient | undefined;
  let petPortraits: PetPortraitsClient | undefined;
  let companions: CompanionStudioClient | undefined;
  const visibilityRequested = options.visibility === true;
  const visibilityListeners = new Set<(visible: boolean) => void>();
  let visibility: ModuleVisibilityClient | undefined;
  let visible = true;
  const portraitListeners = new Set<() => void>();
  const appearanceListeners = new Set<(snapshot: HostAppearanceSnapshot) => void>();
  let appearanceSnapshot: HostAppearanceSnapshot = Object.freeze({
    theme: 'ocean',
    uiStyle: 'lumen',
    frosted: false,
    stageVisual: 'orbit',
    backdrop: initialBackdrop,
    surfaceEffects: DEFAULT_SURFACE_EFFECTS,
  });
  let port: MessagePort | null = null;
  let sequence = 0;
  let surface: ModuleSurfaceClient | undefined;
  let viewport: HostViewport = Object.freeze({ formFactor: 'desktop' });
  let resolveReady!: (identity: ModuleIdentity) => void;
  let rejectReady!: (reason: Error) => void;
  const pending = new Map<string, { resolve(value: unknown): void; reject(reason: Error): void; timer: ReturnType<typeof setTimeout> }>();
  const ready = new Promise<ModuleIdentity>((resolve, reject) => { resolveReady = resolve; rejectReady = reject; });
  const handshakeTimer = setTimeout(() => rejectReady(new Error('模块与宿主连接超时，请重新打开此功能。')), 15_000);

  function publishAppearance(next: HostAppearanceSnapshot) {
    appearanceSnapshot = Object.freeze(next);
    for (const listener of appearanceListeners) listener(appearanceSnapshot);
  }

  function applyHostAppearance(data: { theme?: unknown; appearance?: unknown; uiStyle?: unknown; surfaceEffects?: unknown; frosted?: unknown; stageVisual?: unknown; hostBackdrop?: unknown }) {
    const resolvedTheme = resolveMessageAppearance(data.theme, data.appearance);
    if (!resolvedTheme) return;
    const resolvedStyle = resolveMessageUIStyle(data.uiStyle);
    const backdrop = isHostBackdropMode(data.hostBackdrop) ? data.hostBackdrop : appearanceSnapshot.backdrop;
    document.documentElement.dataset.theme = resolvedTheme;
    document.documentElement.dataset.uiStyle = resolvedStyle;
    const applied = applySurfaceEffects(data.surfaceEffects, {
      frosted: data.frosted,
      stageVisual: data.stageVisual,
      backdrop,
    });
    publishAppearance({
      theme: resolvedTheme,
      uiStyle: resolvedStyle,
      frosted: applied.frosted,
      stageVisual: applied.stageVisual,
      backdrop: applied.backdrop,
      surfaceEffects: applied.effects,
    });
  }

  const appearanceClient: HostAppearanceClient = {
    getSnapshot() {
      return appearanceSnapshot;
    },
    async setBackdrop(mode: HostBackdropMode) {
      const operation = parseAppearanceOperation('set-backdrop', { mode });
      document.documentElement.dataset.hostBackdrop = operation.params.mode;
      publishAppearance({ ...appearanceSnapshot, backdrop: operation.params.mode });
      await ready;
      if (!active || !port) return;
      await sendHostRequest('appearance', operation, 10_000, '切换宿主背景透出模式超时。');
    },
    onChange(listener) {
      appearanceListeners.add(listener);
      return () => { appearanceListeners.delete(listener); };
    },
  };

  function receive(event: MessageEvent) {
    if (!active || port || !matchesSource(event, window.parent, parentOrigin) || !isConnectMessage(event.data, generation) || event.ports.length !== 1) return;
    port = event.ports[0];
    if (event.data.moduleTools === 1) {
      const v2 = event.data.moduleToolsV2 === 1;
      const revisioned = event.data.moduleToolGrants === 1;
      let currentRevision: string | undefined;
      tools = {
        list: () => toolRequest('list', {}) as Promise<HostTool[]>,
        grant: async items => {
          const result = await toolRequest('grant', { tools: items.map(toolIdentity) });
          if (!revisioned) return;
          if (typeof result !== 'string' || !result) throw new Error('宿主未返回工具授权版本，请重新授权。');
          currentRevision = result;
          return result;
        },
        ...(revisioned ? {
          revoke: async () => {
            currentRevision = undefined;
            await toolRequest('revoke', {});
          },
        } : {}),
        call: (tool, args, grantRevision = currentRevision) => toolRequest('call', {
          tool: toolIdentity(tool), arguments: args, ...(grantRevision !== undefined ? { grantRevision } : {}),
        }),
        ...(v2 ? {
          listModules: () => toolRequest('list-modules', {}) as Promise<HostModuleSummary[]>,
          openModule: (moduleId: string, opts?: { focus?: boolean }) =>
            toolRequest('open-module', { moduleId, focus: Boolean(opts?.focus) }) as Promise<HostOpenModuleResult>,
        } : {}),
      };
    }
    if (options.petPortraits === true && event.data.petPortraits === 1) petPortraits = {
      list: () => portraitRequest('list', {}) as Promise<PetPortraitCatalog>,
      frame: (petId, sourceId, index) => portraitRequest('frame', { petId, sourceId, index }) as Promise<PetPortraitFrame>,
      onChange(listener) { portraitListeners.add(listener); return () => { portraitListeners.delete(listener); }; },
    };
    if (options.companions === true && event.data.companions === 1) companions = {
      list: () => companionRequest('list', {}) as Promise<RegisteredCompanion[]>,
      install: (exportId) => companionRequest('install', { exportId }) as Promise<RegisteredCompanion>,
      select: async (modelId) => { await companionRequest('select', { modelId }); },
    };
    if (visibilityRequested && event.data.moduleVisibility === 1 && typeof event.data.visible === 'boolean') {
      visible = event.data.visible;
      visibility = {
        get visible() { return visible; },
        onChange(listener) { visibilityListeners.add(listener); return () => { visibilityListeners.delete(listener); }; },
      };
    }
    const identity = event.data.identity;
    if (isRecord(event.data.viewport) && (event.data.viewport.formFactor === 'mobile' || event.data.viewport.formFactor === 'desktop')) {
      viewport = Object.freeze({ formFactor: event.data.viewport.formFactor });
      if (viewport.formFactor === 'mobile') {
        document.documentElement.dataset.formFactor = 'mobile';
      }
    }
    applyHostAppearance(event.data);
    if (isRecord(event.data.moduleSurface) && (event.data.moduleSurface.context === null || isSurfaceContext(event.data.moduleSurface.context))) {
      const context = event.data.moduleSurface.context as ModuleSurfaceContext | null;
      surface = {
        context,
        open: (options) => surfaceRequest('open', options),
        close: () => surfaceRequest('close', {}),
        setAlwaysOnTop: (enabled) => surfaceRequest('always-on-top', { enabled }),
        startDrag: () => surfaceRequest('start-drag', {}),
      };
    }
    port.onmessage = (message: MessageEvent) => {
      const data: unknown = message.data;
      if (!active || !isRecord(data) || data.generation !== generation) return;
      if (data.type === 'accepted') { accepted = true; clearTimeout(handshakeTimer); resolveReady(identity); return; }
      if (data.type === 'host-error') { clearTimeout(handshakeTimer); rejectReady(new Error(typeof data.error === 'string' ? data.error : '宿主未接受此模块。')); return; }
      if (data.type === 'pet-portraits-changed' && accepted && petPortraits) {
        for (const listener of portraitListeners) listener();
        return;
      }
      if (data.type === 'visibility') {
        // A tab switch may race the ready/accepted exchange. Keep the latest state for bootstrap.
        if (visibility && typeof data.visible === 'boolean' && data.visible !== visible) {
          visible = data.visible;
          for (const listener of visibilityListeners) listener(visible);
        }
        return;
      }
      if (data.type === 'theme') {
        applyHostAppearance(data);
        return;
      }
      if (data.type !== 'result' || typeof data.id !== 'string') return;
      const request = pending.get(data.id);
      if (!request) return;
      pending.delete(data.id); clearTimeout(request.timer);
      if (data.ok === true) request.resolve(data.result);
      else request.reject(new Error(typeof data.error === 'string' ? data.error : '模块请求失败。'));
    };
    port.start();
    port.postMessage({ type: 'ready', generation, moduleId: __MODULE_ID__, version: __MODULE_VERSION__, digest: identity.digest });
    window.removeEventListener('message', receive);
  }
  window.addEventListener('message', receive);
  if (window.parent !== window && parentOrigin && parentOrigin !== 'null' && generation) {
    window.parent.postMessage({ type: 'nimdadesk:hello', protocol: BRIDGE_PROTOCOL, generation,
      moduleToolGrants: 1,
      ...(visibilityRequested ? { moduleVisibility: 1 } : {}),
      ...(initialBackdrop === 'transparent' ? { hostBackdrop: 'transparent' } : {}),
      ...(options.petPortraits === true ? { petPortraits: 1 } : {}),
      ...(options.companions === true ? { companions: 1 } : {}) }, parentOrigin);
  } else {
    clearTimeout(handshakeTimer); rejectReady(new Error(BROWSER_UNAVAILABLE));
  }

  async function surfaceRequest(action: string, params: unknown): Promise<void> {
    const operation = parseSurfaceOperation(action, params);
    await ready;
    if (!active || !port || !surface) throw new Error('当前宿主不支持独立窗口，或模块实例已关闭。');
    const id = `${generation}:${++sequence}`;
    return new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => { pending.delete(id); reject(new Error('独立窗口请求超时；没有自动重试。')); }, 15_000);
      pending.set(id, { resolve: () => resolve(), reject, timer });
      try { port!.postMessage({ type: 'surface', generation, id, ...operation }); }
      catch (error) { pending.delete(id); clearTimeout(timer); reject(new Error(errorMessage(error))); }
    });
  }
  async function toolRequest(action: string, params: unknown): Promise<unknown> {
    const operation = parseToolOperation(action, params);
    await ready;
    if (!active || !port || !tools) throw new Error('当前宿主尚未提供插件工具接口，请升级 MokuDesk。');
    return sendHostRequest('tools', operation, 180_000, '工具请求超时；没有自动重试。');
  }
  async function portraitRequest(action: string, params: unknown): Promise<unknown> {
    const operation = parsePetPortraitOperation(action, params);
    await ready;
    if (!active || !port || !petPortraits) throw new Error('当前模块实例无法读取桌宠头像。');
    return sendHostRequest('pet-portraits', operation, 30_000, '读取桌宠头像超时，请重新选帧。');
  }
  async function companionRequest(action: string, params: unknown): Promise<unknown> {
    const operation = parseCompanionOperation(action, params);
    await ready;
    if (!active || !port || !companions) throw new Error('当前宿主尚未支持自定义桌宠注册，请升级 MokuDesk。');
    return sendHostRequest('companions', operation, 30_000, '桌宠操作超时，请重试。');
  }
  function sendHostRequest(type: string, operation: object, timeout: number, timeoutMessage: string): Promise<unknown> {
    const id = generation + ':' + (++sequence);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { pending.delete(id); reject(new Error(timeoutMessage)); }, timeout);
      pending.set(id, { resolve, reject, timer });
      try { port!.postMessage({ type, generation, id, ...operation }); }
      catch (e) { pending.delete(id); clearTimeout(timer); reject(e); }
    });
  }
  const host: LimitedHost = {
    get available() { return active && accepted && port !== null; },
    get appearance() { return appearanceClient; },
    get viewport() { return viewport; },
    get surface() { return surface; },
    get visibility() { return visibility; },
    get tools() { return tools; },
    get petPortraits() { return petPortraits; },
    get companions() { return companions; },
    async callWorker<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
      await ready;
      if (!active || !port) throw new Error('模块实例已关闭，不能继续调用。');
      if (!/^[a-z][a-z0-9_.-]{0,127}$/.test(method) || !isRecord(params)) throw new Error('无效的模块请求。');
      if (new TextEncoder().encode(JSON.stringify(params)).byteLength > 65_536) throw new Error('模块请求超过大小限制。');
      const id = `${generation}:${++sequence}`;
      return new Promise<T>((resolve, reject) => {
        const timer = setTimeout(() => { pending.delete(id); reject(new Error('模块请求超时；没有自动重试。')); }, 65_000);
        pending.set(id, { resolve: (value) => resolve(value as T), reject, timer });
        try { port!.postMessage({ type: 'call', generation, id, method, params }); }
        catch (error) { pending.delete(id); clearTimeout(timer); reject(new Error(errorMessage(error))); }
      });
    },
  };
  function dispose() {
    if (!active) return;
    active = false; clearTimeout(handshakeTimer); window.removeEventListener('message', receive);
    rejectReady(new Error('模块实例已关闭。'));
    for (const request of pending.values()) { clearTimeout(request.timer); request.reject(new Error('模块实例已关闭。')); }
    pending.clear(); visibilityListeners.clear(); portraitListeners.clear(); appearanceListeners.clear(); port?.close(); port = null;
  }
  window.addEventListener('pagehide', dispose, { once: true });
  return { host, ready, dispose };
}
