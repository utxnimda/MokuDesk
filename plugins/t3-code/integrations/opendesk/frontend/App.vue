<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import type { HostModuleSummary, HostTool, HostToolIdentity, ModuleBridge } from '@opendesk/module-sdk';
import { errorMessage, startDisplayPolling } from '@opendesk/module-sdk';
import {
  accessLabel,
  buildMcpSnippet,
  formatLogTime,
  normalizeHostPalette,
  RECOMMENDED_FORK_URL,
  resolveEffectiveT3Theme,
  stateLabel,
  T3_IFRAME_SANDBOX,
  T3_INDEPENDENT_THEMES,
  t3SourceLabel,
  t3ThemeLabel,
  validateLoopbackProxyUrl,
  type HostPalette,
  type LogEntryDto,
  type McpBridgeDto,
  type T3ConfigDto,
  type T3IndependentTheme,
  type T3StatusDto,
  type T3ThemeMode,
} from './state';

const props = defineProps<{ bridge: ModuleBridge }>();

const status = ref<T3StatusDto | null>(null);
const logs = ref<LogEntryDto[]>([]);
const busy = ref(false);
const bannerError = ref('');
const bannerNotice = ref('');
const showConsole = ref(false);
const toolbarCollapsed = ref(false);
const styleMenuOpen = ref(false);
const styleSaving = ref(false);
const iframeRef = ref<HTMLIFrameElement | null>(null);
const iframeKey = ref(0);
const dirtyConfig = ref(false);

const hostPalette = ref<HostPalette>(normalizeHostPalette(props.bridge.host.appearance?.getSnapshot().theme ?? document.documentElement.dataset.theme));
const hostFrosted = ref<boolean>(props.bridge.host.appearance?.getSnapshot().frosted ?? document.documentElement.dataset.frosted === 'true');
let bridgeReady = false;
let stopAppearanceSub: (() => void) | null = null;
let lastBackdropSent: 'transparent' | 'opaque' | null = null;

const hostToolsSupported = ref(Boolean(props.bridge.host.tools));
const hostToolsV2Supported = ref(Boolean(props.bridge.host.tools?.listModules && props.bridge.host.tools?.openModule));
const availableHostModules = ref<HostModuleSummary[]>([]);
const availableHostTools = ref<HostTool[]>([]);
const selectedToolKeys = ref<string[]>([]);
const mcpState = ref<McpBridgeDto | null>(null);
const mcpBusy = ref(false);
const mcpError = ref('');
const mcpNotice = ref('');
const revealMcpSnippet = ref(false);

const draft = reactive<T3ConfigDto>({
  schemaVersion: 1,
  launchMode: 'managed',
  t3Source: 'auto',
  sourceLaunchMode: 'built',
  customT3Path: '',
  nodePath: '',
  installChannel: 'stable',
  homeMode: 'isolated',
  customHomeDir: '',
  workspaceDir: '',
  autoStart: true,
  externalUrl: '',
  themeMode: 'host',
  independentTheme: 'native',
  independentFrosted: false,
});

const effectiveTheme = computed(() =>
  resolveEffectiveT3Theme(draft, hostPalette.value, hostFrosted.value),
);

const toolbarStyleLabel = computed(() => {
  if (draft.themeMode === 'host') {
    return `风格：跟随主页 · ${t3ThemeLabel(hostPalette.value)}`;
  }
  if (draft.independentTheme === 'native') {
    return '风格：独立 · T3 原生';
  }
  return `风格：独立 · ${t3ThemeLabel(draft.independentTheme)}`;
});

const readyProviderCount = computed(
  () => (status.value?.probe.providers ?? []).filter((p) => p.available && p.id !== 'git' && p.id !== 'gh').length,
);

function readHostAppearance() {
  const snap = props.bridge.host.appearance?.getSnapshot();
  if (snap) {
    hostPalette.value = normalizeHostPalette(snap.theme);
    hostFrosted.value = Boolean(snap.frosted);
    return;
  }
  hostPalette.value = normalizeHostPalette(document.documentElement.dataset.theme);
  hostFrosted.value = document.documentElement.dataset.frosted === 'true' || document.documentElement.dataset.material === 'glass';
}

function syncHostBackdrop() {
  const desired = effectiveTheme.value.hostBackdrop;
  if (!bridgeReady || disposed || !props.bridge.host.appearance || lastBackdropSent === desired) return;
  lastBackdropSent = desired;
  void props.bridge.host.appearance.setBackdrop(desired).catch(() => {
    lastBackdropSent = null;
  });
}

function pushThemeToIframe() {
  const frame = iframeRef.value;
  const proxyUrl = safeProxyUrl.value;
  if (!frame?.contentWindow || !proxyUrl) return;
  try {
    const targetOrigin = new URL(proxyUrl).origin;
    frame.contentWindow.postMessage(
      {
        type: 'mokudesk:t3-theme',
        palette: effectiveTheme.value.palette,
        frosted: effectiveTheme.value.frosted,
        transparentHost: effectiveTheme.value.transparentHost,
      },
      targetOrigin,
    );
  } catch {
    // Iframe may still be navigating; initial theme also arrives via /__mokudesk_theme.js.
  }
}

async function syncHostThemeToWorker() {
  if (!bridgeReady || disposed) return;
  try {
    await props.bridge.host.callWorker('t3.theme.sync', {
      palette: hostPalette.value,
      frosted: hostFrosted.value,
    });
  } catch {
    // Non-fatal: iframe postMessage still updates live UI immediately.
  }
}

watch(effectiveTheme, () => {
  syncHostBackdrop();
  pushThemeToIframe();
}, { deep: true });

watch([hostPalette, hostFrosted], () => {
  void syncHostThemeToWorker();
});

async function applyStyleChange(patch: {
  themeMode?: T3ThemeMode;
  independentTheme?: T3IndependentTheme;
  independentFrosted?: boolean;
}) {
  if (patch.themeMode !== undefined) draft.themeMode = patch.themeMode;
  if (patch.independentTheme !== undefined) draft.independentTheme = patch.independentTheme;
  if (patch.independentFrosted !== undefined) draft.independentFrosted = patch.independentFrosted;
  pushThemeToIframe();
  if (!bridgeReady || standalone.value?.delegated) return;
  styleSaving.value = true;
  bannerError.value = '';
  try {
    const next = await props.bridge.host.callWorker<T3StatusDto>('t3.configure', {
      themeMode: draft.themeMode,
      independentTheme: draft.independentTheme,
      independentFrosted: draft.independentFrosted,
    });
    if (!disposed) {
      status.value = next;
    }
  } catch (error) {
    if (!disposed) bannerError.value = errorMessage(error);
  } finally {
    if (!disposed) styleSaving.value = false;
  }
}

function onGlobalPointerDown(event: PointerEvent) {
  if (!styleMenuOpen.value) return;
  const target = event.target as HTMLElement | null;
  if (target?.closest('.t3-style-menu-anchor')) return;
  styleMenuOpen.value = false;
}

function onGlobalKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && styleMenuOpen.value) {
    styleMenuOpen.value = false;
  }
}

let stopDisplayPolling: (() => void) | undefined;
let mcpTimer: ReturnType<typeof setInterval> | null = null;
let mcpPolling = false;
let updatingTools = false;
let disposed = false;

function hostToolKey(tool: Pick<HostToolIdentity, 'moduleId' | 'name' | 'generation'>): string {
  return `${tool.moduleId}::${tool.name}::${tool.generation}`;
}

const mcpSnippet = computed(() => {
  if (!mcpState.value?.active || !mcpState.value.url || !mcpState.value.token) return '';
  return buildMcpSnippet(mcpState.value.url, mcpState.value.token);
});

async function refreshHostTools() {
  const client = props.bridge.host.tools;
  if (!client) return;
  mcpBusy.value = true;
  mcpError.value = '';
  try {
    const [listedTools, listedModules] = await Promise.all([
      client.list(),
      client.listModules ? client.listModules() : Promise.resolve<HostModuleSummary[]>([]),
    ]);
    if (disposed) return;
    availableHostTools.value = listedTools;
    availableHostModules.value = listedModules;
    const validKeys = new Set(listedTools.map(hostToolKey));
    selectedToolKeys.value = selectedToolKeys.value.filter((k) => validKeys.has(k));
  } catch (error) {
    if (!disposed) mcpError.value = errorMessage(error);
  } finally {
    if (!disposed) mcpBusy.value = false;
  }
}

async function handleOpenSiblingModule(moduleId: string, focus = false) {
  const client = props.bridge.host.tools;
  if (!client?.openModule) return;
  mcpBusy.value = true;
  mcpError.value = '';
  mcpNotice.value = '';
  try {
    const opened = await client.openModule(moduleId, { focus });
    if (disposed) return;
    await refreshHostTools();
    mcpNotice.value = `页签「${opened.label}」已就绪，发现 ${opened.tools.length} 个可用工具。`;
  } catch (error) {
    if (!disposed) mcpError.value = errorMessage(error);
  } finally {
    if (!disposed) mcpBusy.value = false;
  }
}

function toggleToolSelection(key: string) {
  if (selectedToolKeys.value.includes(key)) {
    selectedToolKeys.value = selectedToolKeys.value.filter((k) => k !== key);
  } else {
    selectedToolKeys.value = [...selectedToolKeys.value, key];
  }
}

function stopMcpPoller() {
  if (mcpTimer) {
    clearInterval(mcpTimer);
    mcpTimer = null;
  }
}

function ensureMcpPoller() {
  if (mcpTimer || !mcpState.value?.active || !props.bridge.host.tools) return;
  mcpTimer = setInterval(() => {
    void drainMcpCalls();
  }, 400);
}

type PolledMcpCall =
  | { callId: string; kind: 'list-modules' }
  | { callId: string; kind: 'open-module'; moduleId: string; focus?: boolean }
  | { callId: string; kind?: 'tool-call'; grantRevision: string; tool: HostToolIdentity; arguments?: Record<string, unknown> };

async function drainMcpCalls() {
  if (disposed || mcpPolling || !mcpState.value?.active) return;
  const client = props.bridge.host.tools;
  if (!client) return;
  mcpPolling = true;
  try {
    const reply = await props.bridge.host.callWorker<{ calls: PolledMcpCall[] }>('t3.mcp.poll', {});
    for (const item of reply.calls ?? []) {
      if (disposed) break;
      try {
        let result: unknown;
        if (item.kind === 'list-modules') {
          if (!client.listModules) throw new Error('当前宿主不支持枚举模块目录。');
          result = { modules: await client.listModules() };
        } else if (item.kind === 'open-module') {
          if (!client.openModule) throw new Error('当前宿主不支持受控打开模块。');
          result = await client.openModule(item.moduleId, { focus: Boolean(item.focus) });
          void refreshHostTools();
        } else {
          if (!item.grantRevision) throw new Error('缺少工具授权版本，请重新授权。');
          result = await client.call(item.tool, item.arguments ?? {}, item.grantRevision);
        }
        await props.bridge.host.callWorker('t3.mcp.respond', {
          callId: item.callId,
          ok: true,
          result,
        });
      } catch (error) {
        await props.bridge.host.callWorker('t3.mcp.respond', {
          callId: item.callId,
          ok: false,
          error: errorMessage(error),
        });
      }
    }
  } catch {
    // Transient polling error will retry on next interval.
  } finally {
    mcpPolling = false;
  }
}

async function handleGrantMcpTools() {
  const client = props.bridge.host.tools;
  if (!client || updatingTools) return;
  if (!client.revoke) {
    mcpError.value = '当前宿主不支持撤销业务工具授权，请升级 MokuDesk 后重试。';
    return;
  }
  const picked = availableHostTools.value.filter((tool) => selectedToolKeys.value.includes(hostToolKey(tool)));
  if (!picked.length) {
    mcpError.value = '请至少勾选一个插件工具。';
    return;
  }
  updatingTools = true;
  let granted = false;
  mcpBusy.value = true;
  mcpError.value = '';
  mcpNotice.value = '';
  try {
    const grantRevision = await client.grant(
      picked.map((t) => ({
        name: t.name,
        moduleId: t.moduleId,
        version: t.version,
        digest: t.digest,
        generation: t.generation,
      })),
    );
    granted = true;
    if (!grantRevision) throw new Error('宿主未返回工具授权版本。');
    const synced = await props.bridge.host.callWorker<McpBridgeDto>('t3.mcp.sync', {
      grantRevision,
      tools: picked.map((t) => ({
        name: t.name,
        moduleId: t.moduleId,
        version: t.version,
        digest: t.digest,
        generation: t.generation,
        title: t.title,
        description: t.description,
        readOnly: t.readOnly,
        access: t.access ?? (t.readOnly ? 'read' : 'write'),
        contractVersion: t.contractVersion,
        inputSchema: t.inputSchema,
      })),
      hostMetaEnabled: hostToolsV2Supported.value,
    });
    if (disposed) return;
    mcpState.value = synced;
    ensureMcpPoller();
    mcpNotice.value = `已授权 ${synced.toolCount} 个插件工具并推送到本机 MCP 端点（隔离托管模式下所有 T3 编排的 Agent 自动生效）。`;
  } catch (error) {
    let detail = errorMessage(error);
    if (granted) {
      try {
        await client.revoke();
        detail += ' 同步未完成，宿主已撤销业务工具授权，请重新同步。';
      } catch (rollbackError) {
        detail += ' 撤销失败，请关闭页签并检查授权。' + errorMessage(rollbackError);
      }
    }
    if (!disposed) mcpError.value = detail;
  } finally {
    updatingTools = false;
    if (!disposed) mcpBusy.value = false;
  }
}

async function handleClearMcpTools() {
  if (updatingTools) return;
  updatingTools = true;
  mcpBusy.value = true;
  mcpError.value = '';
  mcpNotice.value = '';
  let revoked = false;
  try {
    const client = props.bridge.host.tools;
    if (!client?.revoke) throw new Error('当前宿主不支持撤权，请关闭页签并升级 MokuDesk。');
    await client.revoke();
    revoked = true;
    const synced = await props.bridge.host.callWorker<McpBridgeDto>('t3.mcp.sync', {
      tools: [],
      hostMetaEnabled: hostToolsV2Supported.value,
    });
    if (disposed) return;
    mcpState.value = synced;
    revealMcpSnippet.value = false;
    if (!synced.active) stopMcpPoller();
    mcpNotice.value = hostToolsV2Supported.value
      ? '已撤销所有业务页签工具授权（保留宿主页签发现/唤醒元工具）。'
      : '已撤销 MCP 工具桥接。';
  } catch (error) {
    if (!disposed) mcpError.value = (revoked ? '宿主已撤权，MCP 工具列表同步失败，请重试。' : '') + errorMessage(error);
  } finally {
    updatingTools = false;
    if (!disposed) mcpBusy.value = false;
  }
}

async function handleCopyMcpSnippet() {
  if (!mcpSnippet.value) return;
  try {
    await navigator.clipboard.writeText(mcpSnippet.value);
    mcpNotice.value = 'MCP 配置 JSON 已复制到剪贴板，可粘贴到 T3 Code 的 settings.json → mcpServers。';
  } catch {
    revealMcpSnippet.value = true;
    mcpNotice.value = '剪贴板不可用，已展开配置文本供手动复制。';
  }
}

const runtimeState = computed(() => status.value?.runtime.state ?? 'idle');
const standalone = computed(() => status.value?.standalone);
const installState = computed(() => status.value?.runtime.install.state ?? 'idle');
const sourceTaskState = computed(() => status.value?.runtime.sourceTask?.state ?? 'idle');
const sourceTaskKind = computed(() => status.value?.runtime.sourceTask?.kind ?? '');
const sourceRepo = computed(() => status.value?.probe.sourceRepo ?? null);
const safeProxyUrl = computed(() =>
  validateLoopbackProxyUrl(status.value?.runtime.proxyUrl ?? '', window.location.origin),
);
const canShowIframe = computed(
  () => !standalone.value?.delegated && runtimeState.value === 'running' && Boolean(safeProxyUrl.value) && !showConsole.value,
);

function syncDraftFromStatus(data: T3StatusDto) {
  if (dirtyConfig.value) return;
  draft.launchMode = data.config.launchMode;
  draft.t3Source = data.config.t3Source;
  draft.sourceLaunchMode = data.config.sourceLaunchMode ?? 'built';
  draft.customT3Path = data.config.customT3Path;
  draft.nodePath = data.config.nodePath;
  draft.installChannel = data.config.installChannel ?? 'stable';
  draft.homeMode = data.config.homeMode;
  draft.customHomeDir = data.config.customHomeDir;
  draft.workspaceDir = data.config.workspaceDir;
  draft.autoStart = data.config.autoStart;
  draft.externalUrl = data.config.externalUrl;
  if (!styleSaving.value) {
    draft.themeMode = data.config.themeMode ?? 'host';
    draft.independentTheme = data.config.independentTheme ?? 'native';
    draft.independentFrosted = Boolean(data.config.independentFrosted);
  }
}

async function refreshStatus(includeLogs = false, isCurrent = () => !disposed) {
  try {
    const previousState = status.value?.runtime.state;
    const next = await props.bridge.host.callWorker<T3StatusDto>('t3.status', {});
    if (!isCurrent()) return;
    status.value = next;
    syncDraftFromStatus(next);
    if (previousState !== 'running' && next.runtime.state === 'running') {
      iframeKey.value += 1;
    }
    if (
      includeLogs ||
      showConsole.value ||
      next.runtime.state !== 'running' ||
      next.runtime.install.state === 'running' ||
      next.runtime.sourceTask?.state === 'running'
    ) {
      const logReply = await props.bridge.host.callWorker<{ entries: LogEntryDto[] }>('t3.logs', { limit: 200 });
      if (isCurrent()) logs.value = logReply.entries;
    }
  } catch (error) {
    if (isCurrent()) bannerError.value = errorMessage(error);
  }
}

async function runAction(task: () => Promise<T3StatusDto>, notice = '') {
  busy.value = true;
  bannerError.value = '';
  bannerNotice.value = '';
  try {
    const next = await task();
    if (disposed) return;
    status.value = next;
    syncDraftFromStatus(next);
    if (notice) bannerNotice.value = notice;
    await refreshStatus(true);
  } catch (error) {
    if (!disposed) bannerError.value = errorMessage(error);
  } finally {
    if (!disposed) busy.value = false;
  }
}

async function handleProbe() {
  busy.value = true;
  bannerError.value = '';
  try {
    const reply = await props.bridge.host.callWorker<{ status: T3StatusDto }>('t3.probe', {});
    if (!disposed) {
      status.value = reply.status;
      syncDraftFromStatus(reply.status);
      bannerNotice.value = '环境、源码仓与 Coding Agents 检测已刷新。';
    }
  } catch (error) {
    if (!disposed) bannerError.value = errorMessage(error);
  } finally {
    if (!disposed) busy.value = false;
  }
}

async function handleSaveConfig() {
  const payload = {
    launchMode: draft.launchMode,
    t3Source: draft.t3Source,
    sourceLaunchMode: draft.sourceLaunchMode,
    customT3Path: draft.customT3Path,
    nodePath: draft.nodePath,
    installChannel: draft.installChannel,
    homeMode: draft.homeMode,
    customHomeDir: draft.customHomeDir,
    workspaceDir: draft.workspaceDir,
    autoStart: draft.autoStart,
    externalUrl: draft.externalUrl,
    themeMode: draft.themeMode,
    independentTheme: draft.independentTheme,
    independentFrosted: draft.independentFrosted,
  };
  await runAction(async () => {
    const next = await props.bridge.host.callWorker<T3StatusDto>('t3.configure', payload);
    dirtyConfig.value = false;
    return next;
  }, '配置已保存。若当前实例正在运行，点击「重启」使新配置生效。');
}

async function handleStart() {
  if (dirtyConfig.value) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  showConsole.value = false;
  await runAction(() => props.bridge.host.callWorker<T3StatusDto>('t3.start', {}));
}

async function handleStop() {
  await runAction(() => props.bridge.host.callWorker<T3StatusDto>('t3.stop', {}), '已停止。');
}

async function handleRestart() {
  if (dirtyConfig.value) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  showConsole.value = false;
  await runAction(() => props.bridge.host.callWorker<T3StatusDto>('t3.restart', {}), '正在重启 T3 Code…');
}

async function handleInstall() {
  if (dirtyConfig.value) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  showConsole.value = true;
  await runAction(
    () => props.bridge.host.callWorker<T3StatusDto>('t3.install', {}),
    '正在从官方 GitHub Releases 下载并校验 SHA-256，安装自包含 t3.exe 到插件隔离目录…',
  );
}

async function handleCancelInstall() {
  await runAction(() => props.bridge.host.callWorker<T3StatusDto>('t3.install.cancel', {}), '已请求取消安装。');
}

async function handleSourceInstall() {
  if (dirtyConfig.value) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  showConsole.value = true;
  await runAction(
    () => props.bridge.host.callWorker<T3StatusDto>('t3.source.install', {}),
    '正在源码仓执行 vp install，请查看下方实时日志…',
  );
}

async function handleSourceBuild(restartAfter = false) {
  if (dirtyConfig.value) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  showConsole.value = true;
  await runAction(
    () => props.bridge.host.callWorker<T3StatusDto>('t3.source.build', { restartAfter }),
    restartAfter
      ? '正在构建前端与服务端产物（vp run --filter t3 build），完成后将自动重启 T3 Code…'
      : '正在构建前端与服务端产物（vp run --filter t3 build），请查看下方实时日志…',
  );
}

async function handleCancelSourceTask() {
  await runAction(() => props.bridge.host.callWorker<T3StatusDto>('t3.source.cancel', {}), '已请求取消源码任务。');
}

async function handleOpenExternal() {
  bannerError.value = '';
  try {
    await props.bridge.host.callWorker('t3.browser.open', {});
  } catch (error) {
    bannerError.value = errorMessage(error);
  }
}

function reloadIframe() {
  iframeKey.value += 1;
}

async function handleOpenStandalone() {
  if (dirtyConfig.value && !standalone.value?.delegated) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  busy.value = true;
  bannerError.value = '';
  bannerNotice.value = '';
  try {
    const result = await props.bridge.host.callWorker<{ opened: boolean }>('module.standalone.open', {});
    if (!result.opened) throw new Error('独立窗口尚未确认打开，请检查运行状态。');
    stopMcpPoller();
    mcpState.value = null;
    showConsole.value = false;
    await refreshStatus(false);
    bannerNotice.value = '独立窗口已打开。退出 MokuDesk 后仍会继续运行；关闭独立窗口后可返回页签。';
  } catch (error) {
    bannerError.value = errorMessage(error);
    showConsole.value = true;
  } finally {
    busy.value = false;
  }
}

onMounted(async () => {
  readHostAppearance();
  if (props.bridge.host.appearance) {
    stopAppearanceSub = props.bridge.host.appearance.onChange((snap) => {
      hostPalette.value = normalizeHostPalette(snap.theme);
      hostFrosted.value = Boolean(snap.frosted);
    });
  }
  window.addEventListener('pointerdown', onGlobalPointerDown);
  window.addEventListener('keydown', onGlobalKeydown);

  await props.bridge.ready;
  if (disposed) return;
  bridgeReady = true;
  readHostAppearance();
  hostToolsSupported.value = Boolean(props.bridge.host.tools);
  hostToolsV2Supported.value = Boolean(props.bridge.host.tools?.listModules && props.bridge.host.tools?.openModule);
  await syncHostThemeToWorker();
  if (disposed) return;
  // Bootstrap even in the background to discover delegation and start the independent MCP loop.
  await refreshStatus(true);
  if (disposed) return;
  syncHostBackdrop();
  pushThemeToIframe();
  stopDisplayPolling = startDisplayPolling(props.bridge.host.visibility, 1500, async isCurrent => {
    if (busy.value) return;
    const runtime = status.value?.runtime;
    const includeLogs = runtime?.state === 'starting' || runtime?.state === 'stopping' ||
      runtime?.install.state === 'running' || runtime?.sourceTask?.state === 'running' || showConsole.value;
    await refreshStatus(includeLogs, isCurrent);
  });
  if (hostToolsSupported.value && !standalone.value?.delegated) {
    if (hostToolsV2Supported.value) {
      updatingTools = true;
      try {
        await props.bridge.host.tools?.revoke?.();
        if (disposed) return;
        const synced = await props.bridge.host.callWorker<McpBridgeDto>('t3.mcp.sync', {
          tools: [],
          hostMetaEnabled: true,
        });
        if (!disposed) {
          mcpState.value = synced;
          ensureMcpPoller();
        }
      } catch (error) {
        if (!disposed) mcpError.value = errorMessage(error);
      } finally {
        updatingTools = false;
      }
    }
    if (!disposed) void refreshHostTools();
  }
});

onUnmounted(() => {
  disposed = true;
  stopDisplayPolling?.();
  stopMcpPoller();
  stopAppearanceSub?.();
  stopAppearanceSub = null;
  window.removeEventListener('pointerdown', onGlobalPointerDown);
  window.removeEventListener('keydown', onGlobalKeydown);
});
</script>

<template>
  <div
    class="t3-shell"
    :data-theme-preview="effectiveTheme.wrapperTheme"
    :data-md-frosted="effectiveTheme.frosted ? 'true' : 'false'"
    :data-t3-frosted="effectiveTheme.frosted ? 'true' : 'false'"
    :data-t3-transparent-host="effectiveTheme.transparentHost ? 'true' : 'false'"
    :data-t3-theme-mode="draft.themeMode"
  >
    <header v-if="!toolbarCollapsed || !canShowIframe" class="t3-toolbar md-toolbar">
      <div class="t3-toolbar-left">
        <span class="t3-title">T3 Code</span>
        <span class="t3-badge" :class="`is-${runtimeState}`">
          <span class="t3-dot"></span>
          {{ standalone?.running ? '独立运行' : standalone?.pending ? '独立启动中' : stateLabel(runtimeState) }}
        </span>
        <span v-if="status?.runtime.mode === 'external'" class="t3-badge">外部实例</span>
        <span v-else-if="status?.runtime.launchKind === 'source-dev'" class="t3-badge is-starting">源码热开发</span>
        <span v-else-if="sourceRepo?.isRepo" class="t3-badge">本地源码</span>
        <span v-if="mcpState?.active" class="t3-badge is-running">
          MCP: {{ mcpState.hostMetaEnabled ? '页签调度+' : '' }}{{ mcpState.toolCount }} 工具
        </span>
        <span v-if="status?.runtime.effectiveT3Home" class="t3-meta" :title="status.runtime.effectiveT3Home">
          HOME: {{ status.runtime.effectiveT3Home }}
        </span>
      </div>

      <div class="t3-toolbar-right">
        <div class="t3-style-menu-anchor">
          <button
            type="button"
            class="t3-btn t3-btn-compact t3-style-trigger"
            :class="{ 'is-open': styleMenuOpen }"
            :aria-expanded="styleMenuOpen"
            title="切换跟随 MokuDesk 主页面风格或独立控制 T3 Code 外观"
            @click="styleMenuOpen = !styleMenuOpen"
          >
            {{ toolbarStyleLabel }}
          </button>
          <div v-if="styleMenuOpen" class="t3-style-popover" role="dialog" aria-label="T3 Code 外观风格控制">
            <div class="t3-style-popover-head">
              <strong>外观风格控制</strong>
              <span>实时生效 · 无需重启</span>
            </div>
            <div class="t3-style-segment" role="radiogroup" aria-label="风格来源">
              <button
                type="button"
                role="radio"
                :aria-checked="draft.themeMode === 'host'"
                :class="{ active: draft.themeMode === 'host' }"
                :disabled="styleSaving"
                @click="applyStyleChange({ themeMode: 'host' })"
              >
                跟随主页面
              </button>
              <button
                type="button"
                role="radio"
                :aria-checked="draft.themeMode === 'independent'"
                :class="{ active: draft.themeMode === 'independent' }"
                :disabled="styleSaving"
                @click="applyStyleChange({ themeMode: 'independent' })"
              >
                独立控制
              </button>
            </div>
            <p v-if="draft.themeMode === 'host'" class="t3-style-sync-note">
              当前已实时同步主页面：<strong>{{ t3ThemeLabel(hostPalette) }}</strong>{{ hostFrosted ? ' · 深度磨砂已开启' : '' }}
            </p>
            <template v-else>
              <div class="t3-style-chips" role="radiogroup" aria-label="独立主题选择">
                <button
                  v-for="item in T3_INDEPENDENT_THEMES"
                  :key="item.id"
                  type="button"
                  role="radio"
                  class="t3-style-chip"
                  :class="{ active: draft.independentTheme === item.id }"
                  :aria-checked="draft.independentTheme === item.id"
                  :disabled="styleSaving"
                  @click="applyStyleChange({ independentTheme: item.id })"
                >
                  {{ item.label }}
                </button>
              </div>
              <label v-if="draft.independentTheme !== 'native'" class="t3-checkbox t3-style-frosted-row">
                <input
                  type="checkbox"
                  :checked="draft.independentFrosted"
                  :disabled="styleSaving"
                  @change="applyStyleChange({ independentFrosted: ($event.target as HTMLInputElement).checked })"
                />
                <span>叠加深度磨砂玻璃</span>
              </label>
            </template>
          </div>
        </div>

        <button
          class="t3-btn t3-btn-compact t3-btn-primary"
          :disabled="busy || installState === 'running' || sourceTaskState === 'running' || standalone?.pending"
          title="打开独立应用窗口，退出 MokuDesk 后继续运行"
          @click="handleOpenStandalone"
        >
          {{ standalone?.running ? '打开独立窗口' : '独立运行' }}
        </button>
        <button
          v-if="!standalone?.delegated && sourceRepo?.isRepo && status?.runtime.launchKind !== 'source-dev' && sourceTaskState !== 'running'"
          class="t3-btn t3-btn-compact"
          :disabled="busy || !sourceRepo.depsInstalled || !status?.probe.vp?.available"
          title="执行 vp run --filter t3 build 并在构建成功后自动重启"
          @click="handleSourceBuild(true)"
        >
          重建并重启
        </button>
        <button
          v-if="runtimeState === 'running'"
          class="t3-btn t3-btn-compact"
          :disabled="busy"
          @click="reloadIframe"
        >
          刷新视图
        </button>
        <button
          v-if="runtimeState === 'running'"
          class="t3-btn t3-btn-compact"
          :disabled="busy"
          @click="handleOpenExternal"
        >
          浏览器打开
        </button>
        <button
          v-if="runtimeState === 'running' || runtimeState === 'starting'"
          class="t3-btn t3-btn-compact"
          :disabled="busy"
          @click="handleRestart"
        >
          重启
        </button>
        <button
          v-if="runtimeState === 'running' || runtimeState === 'starting'"
          class="t3-btn t3-btn-compact t3-btn-danger"
          :disabled="busy"
          @click="handleStop"
        >
          {{ status?.runtime.mode === 'external' ? '断开' : '停止' }}
        </button>
        <button
          v-else-if="!standalone?.delegated"
          class="t3-btn t3-btn-compact t3-btn-primary"
          :disabled="busy"
          @click="handleStart"
        >
          启动
        </button>
        <button
          v-if="runtimeState === 'running'"
          class="t3-btn t3-btn-compact"
          @click="showConsole = !showConsole; if (showConsole && hostToolsSupported) void refreshHostTools()"
        >
          {{ showConsole ? '返回 T3 Code' : '设置与日志' }}
        </button>
        <button
          v-if="canShowIframe"
          class="t3-btn t3-btn-compact"
          title="收起顶栏以全屏使用 T3 Code"
          @click="toolbarCollapsed = true"
        >
          收起
        </button>
      </div>
    </header>

    <button
      v-if="toolbarCollapsed && canShowIframe"
      class="t3-btn t3-btn-compact t3-floating-toggle"
      @click="toolbarCollapsed = false"
    >
      T3 控制
    </button>

    <div class="t3-stage">
      <iframe
        v-if="canShowIframe"
        ref="iframeRef"
        :key="iframeKey"
        class="t3-iframe"
        :class="{ 'is-transparent-host': effectiveTheme.transparentHost, 'is-frosted': effectiveTheme.frosted }"
        title="T3 Code Web UI"
        :src="safeProxyUrl"
        :sandbox="T3_IFRAME_SANDBOX"
        allow="clipboard-write"
        referrerpolicy="no-referrer"
        @load="pushThemeToIframe"
      ></iframe>

      <div v-else-if="standalone?.delegated" class="t3-panel-scroll">
        <div class="t3-panel-inner">
          <div v-if="bannerError" class="t3-alert" role="alert">{{ bannerError }}</div>
          <div v-if="bannerNotice" class="t3-alert t3-alert-info" role="status">{{ bannerNotice }}</div>
          <section class="t3-card">
            <h2>{{ standalone.running ? 'T3 Code 正在独立运行' : standalone.pending ? '正在打开独立窗口…' : '独立窗口已关闭' }}</h2>
            <p>独立窗口沿用现有项目、线程、Provider 与外观配置。退出 MokuDesk 后继续运行，关闭独立窗口时自动停止其后台。</p>
            <p>关闭独立窗口后，点击「返回 MokuDesk」即可恢复页签运行。</p>
            <div v-if="standalone.error" class="t3-alert" role="alert">{{ standalone.error }}</div>
            <button v-if="standalone.running" class="t3-btn t3-btn-primary" :disabled="busy" @click="handleOpenStandalone">打开独立窗口</button>
            <button v-else-if="!standalone.pending" class="t3-btn t3-btn-primary" :disabled="busy" @click="handleStart">返回 MokuDesk</button>
          </section>
        </div>
      </div>

      <div v-else class="t3-panel-scroll">
        <div class="t3-panel-inner">
          <div v-if="status?.configError" class="t3-alert" role="alert">
            配置文件读取失败（已保留原文件，不会自动覆盖）：{{ status.configError }}
          </div>
          <div v-if="bannerError" class="t3-alert" role="alert">{{ bannerError }}</div>
          <div v-if="status?.runtime.error" class="t3-alert" role="alert">{{ status.runtime.error }}</div>
          <div v-if="bannerNotice" class="t3-alert t3-alert-info" role="status">{{ bannerNotice }}</div>

          <section class="t3-card">
            <div class="t3-card-head">
              <div>
                <h2>T3 Code 运行环境（开源 Coding Agents 控制面）</h2>
                <p>推荐直接从推荐 Fork 源码仓（<code>{{ RECOMMENDED_FORK_URL }}</code>）本地自编译运行，也可使用预编译自包含 <code>t3.exe</code> 或连接外部实例。</p>
              </div>
              <button class="t3-btn" :disabled="busy" @click="handleProbe">重新检测</button>
            </div>

            <div v-if="status" class="t3-env-grid">
              <div class="t3-env-item">
                <span class="t3-env-label">当前运行入口</span>
                <span class="t3-env-value" :class="status.probe.t3.available ? 't3-ok' : 't3-warn'">
                  {{ status.probe.t3.available ? (status.probe.t3.version ? `v${status.probe.t3.version}` : '已就绪') : '未配置 / 未构建' }}
                </span>
                <span class="t3-env-sub">
                  {{ t3SourceLabel(status.probe.t3.source) }}
                  <template v-if="status.probe.t3.script || status.probe.t3.executable">
                    · {{ status.probe.t3.script || status.probe.t3.executable }}
                  </template>
                </span>
              </div>

              <div class="t3-env-item">
                <span class="t3-env-label">源码构建工具链（Node.js / Vite+ vp）</span>
                <span
                  class="t3-env-value"
                  :class="status.probe.node.available && status.probe.vp?.available ? 't3-ok' : 't3-warn'"
                >
                  {{ status.probe.node.available ? `Node v${status.probe.node.version}` : '未检测到 Node' }}
                  · {{ status.probe.vp?.available ? status.probe.vp.display : '未检测到 vp' }}
                </span>
                <span class="t3-env-sub">
                  {{ status.probe.vp?.error || status.probe.node.error || status.probe.vp?.executable || '源码仓编译就绪' }}
                </span>
              </div>

              <div class="t3-env-item">
                <span class="t3-env-label">运行状态与本地代理</span>
                <span class="t3-env-value">{{ stateLabel(runtimeState) }}</span>
                <span class="t3-env-sub">
                  {{ status.runtime.proxyUrl || '等待初始化' }}
                  <template v-if="status.runtime.pid"> · PID {{ status.runtime.pid }}</template>
                </span>
              </div>
            </div>

            <div class="t3-actions">
              <button
                class="t3-btn t3-btn-primary"
                :disabled="busy || runtimeState === 'starting' || runtimeState === 'stopping'"
                @click="handleStart"
              >
                {{ runtimeState === 'starting' ? '正在启动…' : (draft.launchMode === 'external' ? '连接外部 T3 Code' : '启动 T3 Code') }}
              </button>

              <button
                v-if="installState !== 'running'"
                class="t3-btn"
                :disabled="busy"
                title="备选方式：不编译源码时，直接从官方 GitHub Releases 下载校验后的 t3.exe 到插件隔离目录"
                @click="handleInstall"
              >
                {{ status?.probe.managedCliInstalled ? `更新备选官方 t3.exe (${draft.installChannel})` : `备选：下载官方 t3.exe (${draft.installChannel})` }}
              </button>

              <button
                v-else
                class="t3-btn t3-btn-danger"
                :disabled="busy"
                @click="handleCancelInstall"
              >
                取消下载安装
              </button>

              <button
                v-if="runtimeState === 'running'"
                class="t3-btn"
                @click="showConsole = false"
              >
                进入 T3 Code 界面
              </button>
            </div>

            <p v-if="installState === 'running'" class="t3-field-hint">
              {{ status?.runtime.install.progress || '正在从 GitHub Releases 下载并校验 SHA-256…' }}（安装到 {{ status?.probe.managedCliDir }}，不修改全局 PATH）
            </p>
            <p v-else-if="status?.runtime.install.error" class="t3-err">
              {{ status.runtime.install.error }}
            </p>
          </section>

          <section v-if="sourceRepo?.isRepo" class="t3-card">
            <div class="t3-card-head">
              <div>
                <h2>T3 Code 本地源码工作区（推荐）</h2>
                <p>
                  已识别本地源码仓（<code>{{ sourceRepo.gitOrigin || 'local checkout' }}</code>），支持直接修改源码后一键安装依赖、构建前端与服务端产物或启用 <code>vp run dev</code> 热开发。
                </p>
              </div>
              <span v-if="sourceRepo.gitBranch" class="t3-badge">
                {{ sourceRepo.gitBranch }}@{{ sourceRepo.gitCommit }}{{ sourceRepo.gitDirty ? ' (已修改)' : '' }}
              </span>
            </div>

            <div class="t3-env-grid">
              <div class="t3-env-item">
                <span class="t3-env-label">源码仓库</span>
                <span class="t3-env-value">v{{ sourceRepo.version || '未知' }}</span>
                <span class="t3-env-sub">{{ sourceRepo.repoRoot }}</span>
              </div>
              <div class="t3-env-item">
                <span class="t3-env-label">依赖与 Vite+ (vp)</span>
                <span class="t3-env-value" :class="sourceRepo.depsInstalled ? 't3-ok' : 't3-warn'">
                  {{ sourceRepo.depsInstalled ? '依赖已安装' : '尚未安装依赖' }}
                </span>
                <span class="t3-env-sub">
                  {{ status?.probe.vp?.available ? `工具：${status.probe.vp.display}` : (status?.probe.vp?.error || '缺少 vp') }}
                </span>
              </div>
              <div class="t3-env-item">
                <span class="t3-env-label">编译产物（Server + Web）</span>
                <span class="t3-env-value" :class="sourceRepo.artifactsBuilt ? 't3-ok' : 't3-warn'">
                  {{ sourceRepo.artifactsBuilt ? '产物已就绪' : '尚未构建产物' }}
                </span>
                <span class="t3-env-sub">
                  Server: {{ sourceRepo.serverBuilt ? '✓' : '✗' }} · Web: {{ sourceRepo.webBuilt ? '✓' : '✗' }}
                  <template v-if="sourceRepo.enginesNode"> · Node {{ sourceRepo.enginesNode }}</template>
                </span>
              </div>
            </div>

            <div class="t3-actions">
              <template v-if="sourceTaskState !== 'running'">
                <button
                  class="t3-btn"
                  :disabled="busy || !status?.probe.vp?.available"
                  @click="handleSourceInstall"
                >
                  {{ sourceRepo.depsInstalled ? '重新同步依赖 (vp install)' : '1. 安装依赖 (vp install)' }}
                </button>
                <button
                  class="t3-btn"
                  :disabled="busy || !sourceRepo.depsInstalled || !status?.probe.vp?.available"
                  @click="handleSourceBuild(false)"
                >
                  2. 构建产物 (vp run --filter t3 build)
                </button>
                <button
                  class="t3-btn t3-btn-primary"
                  :disabled="busy || !sourceRepo.depsInstalled || !status?.probe.vp?.available"
                  @click="handleSourceBuild(true)"
                >
                  构建并启动 / 重启
                </button>
              </template>
              <button
                v-else
                class="t3-btn t3-btn-danger"
                :disabled="busy"
                @click="handleCancelSourceTask"
              >
                取消源码任务（{{ sourceTaskKind === 'install' ? 'vp install' : 'build' }}）
              </button>
            </div>

            <p v-if="sourceTaskState === 'running'" class="t3-field-hint">
              正在源码仓执行 {{ sourceTaskKind === 'install' ? 'vp install' : 'vp run --filter t3 build' }}，实时输出见下方日志…
            </p>
            <p v-else-if="status?.runtime.sourceTask?.error" class="t3-err">
              {{ status.runtime.sourceTask.error }}
            </p>
          </section>

          <section v-else class="t3-card">
            <div class="t3-card-head">
              <div>
                <h2>推荐：从自有 Fork 源码仓本地编译运行</h2>
                <p>无需下载预编译 <code>t3.exe</code>，支持像 DeepSeek Harness 一样自行改造界面与功能，并在页签内一键重建重启。</p>
              </div>
              <span class="t3-badge">推荐方式</span>
            </div>
            <pre class="t3-logs">git clone --depth 1 -c core.longpaths=true {{ RECOMMENDED_FORK_URL }}.git D:\MyWorkspace\t3code</pre>
            <p class="t3-field-hint">
              克隆完成后，在下方「运行与隔离配置」将 <strong>程序来源</strong> 切换为 <strong>本地源码仓 / 自定义入口</strong>，填入本地目录并保存，即可在本面板一键执行 <code>vp install</code> 与 <code>vp run --filter t3 build</code>。
            </p>
          </section>

          <section v-if="status?.probe.providers?.length" class="t3-card">
            <div class="t3-card-head">
              <div>
                <h2>本机 Coding Agent Providers 检测</h2>
                <p>T3 Code 负责统一编排本机已登录的 Agent CLI，支持在同一个线程中随时切换模型与委派子任务；Codex / Antigravity 也可在 T3 界面内直接引导安装登录。</p>
              </div>
              <span class="t3-badge">{{ readyProviderCount }} 个可用</span>
            </div>

            <div class="t3-provider-grid">
              <div
                v-for="item in status.probe.providers"
                :key="item.id"
                class="t3-provider-chip"
                :class="{ 'is-ready': item.available }"
              >
                <div class="t3-provider-head">
                  <span>{{ item.label }}</span>
                  <span :class="item.available ? 't3-ok' : 't3-warn'">
                    {{ item.available ? '已安装' : '未检测到' }}
                  </span>
                </div>
                <span class="t3-provider-hint" :title="item.path || item.hint">
                  {{ item.available ? item.path : `登录 / 安装：${item.hint}` }}
                </span>
              </div>
            </div>
          </section>

          <section class="t3-card">
            <div class="t3-card-head">
              <div>
                <h2>外观与风格控制</h2>
                <p>支持与 MokuDesk 主框架实时融合（透出 WebGL2 光场 + 4 套配色 + 深度磨砂），或切换为独立控制（含 100% 原生 T3 Code 主题系统）。</p>
              </div>
              <span class="t3-badge">{{ toolbarStyleLabel }}</span>
            </div>

            <div class="t3-style-segment t3-style-segment-wide" role="radiogroup" aria-label="T3 Code 风格模式">
              <button
                type="button"
                role="radio"
                :aria-checked="draft.themeMode === 'host'"
                :class="{ active: draft.themeMode === 'host' }"
                :disabled="styleSaving"
                @click="applyStyleChange({ themeMode: 'host' })"
              >
                跟随 MokuDesk 主页面风格（实时同步：{{ t3ThemeLabel(hostPalette) }}{{ hostFrosted ? ' · 磨砂' : '' }}）
              </button>
              <button
                type="button"
                role="radio"
                :aria-checked="draft.themeMode === 'independent'"
                :class="{ active: draft.themeMode === 'independent' }"
                :disabled="styleSaving"
                @click="applyStyleChange({ themeMode: 'independent' })"
              >
                独立控制 T3 Code 风格（不受主页面切换影响）
              </button>
            </div>

            <template v-if="draft.themeMode === 'independent'">
              <div class="t3-style-grid" role="radiogroup" aria-label="T3 Code 独立配色">
                <button
                  v-for="item in T3_INDEPENDENT_THEMES"
                  :key="item.id"
                  type="button"
                  role="radio"
                  class="t3-style-option-card"
                  :class="{ active: draft.independentTheme === item.id }"
                  :aria-checked="draft.independentTheme === item.id"
                  :disabled="styleSaving"
                  @click="applyStyleChange({ independentTheme: item.id })"
                >
                  <strong>{{ item.label }}</strong>
                  <span>{{ item.description }}</span>
                </button>
              </div>

              <label v-if="draft.independentTheme !== 'native'" class="t3-checkbox">
                <input
                  type="checkbox"
                  :checked="draft.independentFrosted"
                  :disabled="styleSaving"
                  @change="applyStyleChange({ independentFrosted: ($event.target as HTMLInputElement).checked })"
                />
                <span>独立叠加深度磨砂玻璃效果（半透明背景 + 高斯模糊）</span>
              </label>
            </template>
          </section>

          <section class="t3-card">
            <div class="t3-card-head">
              <h2>运行与隔离配置</h2>
              <button class="t3-btn t3-btn-primary" :disabled="busy || !dirtyConfig" @click="handleSaveConfig">
                保存配置
              </button>
            </div>

            <div class="t3-form-grid">
              <div class="t3-field">
                <label for="t3-launch-mode">运行方式</label>
                <select id="t3-launch-mode" v-model="draft.launchMode" @change="dirtyConfig = true">
                  <option value="managed">托管模式（由 MokuDesk 启动并管理进程）</option>
                  <option value="external">外部模式（连接已独立运行的 t3 serve / 桌面端）</option>
                </select>
                <span class="t3-field-hint">
                  托管模式随 MokuDesk 退出经 Job Object 优雅回收进程树；外部模式绝不终止用户外部进程。
                </span>
              </div>

              <div v-if="draft.launchMode === 'managed'" class="t3-field">
                <label for="t3-source">T3 Code 程序来源</label>
                <select id="t3-source" v-model="draft.t3Source" @change="dirtyConfig = true">
                  <option value="custom">本地源码仓 / 自定义入口（推荐：Fork 自编译，支持随时修改重建）</option>
                  <option value="auto">自动检测（插件隔离目录 t3.exe / ~/.local/bin / ~/.t3 / PATH）</option>
                </select>
              </div>

              <template v-if="draft.launchMode === 'managed'">
                <div class="t3-field">
                  <label for="t3-home-mode">T3CODE_HOME 数据目录策略</label>
                  <select id="t3-home-mode" v-model="draft.homeMode" @change="dirtyConfig = true">
                    <option value="isolated">独立隔离目录（推荐，自动注入跨页签 MCP，不碰 ~/.t3）</option>
                    <option value="system">复用本机默认 ~/.t3（共享已有项目、线程与 Provider 配置）</option>
                    <option value="custom">自定义绝对目录（--base-dir）</option>
                  </select>
                </div>

                <div v-if="draft.t3Source === 'auto'" class="t3-field">
                  <label for="t3-channel">备选官方 CLI 下载通道</label>
                  <select id="t3-channel" v-model="draft.installChannel" @change="dirtyConfig = true">
                    <option value="stable">Stable（正式稳定版）</option>
                    <option value="nightly">Nightly（每日构建版）</option>
                  </select>
                </div>

                <div v-if="draft.t3Source === 'custom'" class="t3-field full">
                  <label for="t3-custom-path">本地源码仓目录或入口文件（推荐填 Fork 仓库根目录）</label>
                  <input
                    id="t3-custom-path"
                    v-model="draft.customT3Path"
                    type="text"
                    placeholder="例如 D:\MyWorkspace\t3code 或 D:\MyWorkspace\t3code\apps\server\dist\bin.mjs"
                    @input="dirtyConfig = true"
                  />
                </div>

                <div v-if="draft.t3Source === 'custom'" class="t3-field full">
                  <label for="t3-source-mode">源码仓运行模式（当上方填写源码仓根目录时生效）</label>
                  <select id="t3-source-mode" v-model="draft.sourceLaunchMode" @change="dirtyConfig = true">
                    <option value="built">已构建产物模式（推荐：启动极快、占用低，改完代码点顶栏「重建并重启」）</option>
                    <option value="dev">源码热开发模式（vp run dev：前端 HMR 热更新，适合高频改 UI）</option>
                  </select>
                  <span class="t3-field-hint">
                    日常使用与修改后端推荐「已构建产物模式」；高频修改前端页面样式时可临时切到「源码热开发模式」。
                  </span>
                </div>

                <div v-if="draft.homeMode === 'custom'" class="t3-field full">
                  <label for="t3-custom-home">自定义 T3CODE_HOME 目录</label>
                  <input
                    id="t3-custom-home"
                    v-model="draft.customHomeDir"
                    type="text"
                    placeholder="绝对路径，例如 D:\Data\t3-home"
                    @input="dirtyConfig = true"
                  />
                </div>

                <div class="t3-field">
                  <label for="t3-workspace">默认启动工作目录（可选）</label>
                  <input
                    id="t3-workspace"
                    v-model="draft.workspaceDir"
                    type="text"
                    placeholder="留空则使用插件数据目录下的 workspace"
                    @input="dirtyConfig = true"
                  />
                </div>

                <div class="t3-field">
                  <label for="t3-node-path">指定 Node.js 路径（可选）</label>
                  <input
                    id="t3-node-path"
                    v-model="draft.nodePath"
                    type="text"
                    placeholder="留空自动从系统 PATH 查找 (>= 24.10)"
                    @input="dirtyConfig = true"
                  />
                </div>
              </template>

              <div v-else class="t3-field full">
                <label for="t3-external-url">外部 T3 Code 地址或配对链接（支持 /pair#token=...）</label>
                <input
                  id="t3-external-url"
                  v-model="draft.externalUrl"
                  type="text"
                  placeholder="例如 http://127.0.0.1:3773/pair#token=..."
                  @input="dirtyConfig = true"
                />
                <span class="t3-field-hint">
                  仅允许本机回环地址。可在外部终端执行 <code>t3 pair</code> 生成一次性配对链接；令牌仅由本地代理在服务端换取 <code>t3_session</code> Cookie。
                </span>
              </div>

              <div class="t3-field full">
                <label class="t3-checkbox">
                  <input v-model="draft.autoStart" type="checkbox" @change="dirtyConfig = true" />
                  <span>打开页签时自动启动 / 连接（仅当环境已就绪时生效，不会自动联网下载）</span>
                </label>
              </div>
            </div>
          </section>

          <section class="t3-card">
            <div class="t3-card-head">
              <div>
                <h2>MokuDesk 跨页签操控桥接（MCP）</h2>
                <p>
                  托管隔离模式下已自动向 <code>userdata/settings.json</code> 写入 <code>mcpServers.opendesk</code>（通过 <code>${OPENDESK_MCP_TOKEN}</code> 环境变量传递，令牌不落盘），
                  你在 T3 Code 里调度的 Claude Code / Codex / OpenCode / Antigravity 均可经你授权后调用其他 MokuDesk 页签工具（写操作强制经 Rust 原生逐次审批）。
                </p>
              </div>
              <button
                v-if="hostToolsSupported"
                class="t3-btn t3-btn-compact"
                :disabled="mcpBusy"
                @click="refreshHostTools"
              >
                刷新目录
              </button>
            </div>

            <div v-if="!hostToolsSupported" class="t3-field-hint">
              当前宿主未开放模块工具桥接能力（需 MokuDesk 0.19+ 宿主）。
            </div>

            <template v-else>
              <div v-if="mcpError" class="t3-alert" role="alert">{{ mcpError }}</div>
              <div v-if="mcpNotice" class="t3-alert t3-alert-info" role="status">{{ mcpNotice }}</div>

              <div v-if="hostToolsV2Supported && availableHostModules.length" class="t3-mcp-list">
                <div class="t3-field-hint">
                  已启用的 MokuDesk 页签（可通过 <code>opendesk_list_modules</code> / <code>opendesk_open_module</code> 发现并经你确认唤醒）：
                </div>
                <div v-for="mod in availableHostModules" :key="mod.moduleId" class="t3-mcp-item">
                  <div class="t3-mcp-item-body">
                    <div class="t3-mcp-item-title">
                      <strong>{{ mod.label }}</strong>
                      <code>{{ mod.moduleId }}</code>
                      <span class="t3-badge">v{{ mod.version }}</span>
                      <span class="t3-badge" :class="mod.ready ? 'is-running' : ''">
                        {{ mod.ready ? '已就绪' : (mod.opened ? '加载中' : '未打开') }}
                      </span>
                      <span v-if="mod.supportsTools" class="t3-badge">导出工具</span>
                    </div>
                  </div>
                  <button
                    v-if="!mod.ready"
                    class="t3-btn t3-btn-compact"
                    :disabled="mcpBusy"
                    @click="handleOpenSiblingModule(mod.moduleId, false)"
                  >
                    后台打开
                  </button>
                </div>
              </div>

              <div v-if="!availableHostTools.length" class="t3-field-hint">
                暂未发现已打开页签导出的业务工具。可先打开提供工具的页签（如虚拟伙伴、作品管理器），再点击「刷新目录」。
              </div>

              <div v-else class="t3-mcp-list">
                <label v-for="tool in availableHostTools" :key="hostToolKey(tool)" class="t3-mcp-item">
                  <input
                    type="checkbox"
                    :checked="selectedToolKeys.includes(hostToolKey(tool))"
                    @change="toggleToolSelection(hostToolKey(tool))"
                  />
                  <div class="t3-mcp-item-body">
                    <div class="t3-mcp-item-title">
                      <strong>{{ tool.title }}</strong>
                      <code>{{ tool.name }}</code>
                      <span class="t3-badge">{{ tool.moduleId }} v{{ tool.version }}</span>
                      <span class="t3-badge" :class="tool.access === 'write' ? 'is-error' : 'is-running'">
                        {{ accessLabel(tool.access) }}
                      </span>
                    </div>
                    <span class="t3-field-hint">{{ tool.description }}</span>
                  </div>
                </label>
              </div>

              <div class="t3-actions">
                <button
                  class="t3-btn t3-btn-primary"
                  :disabled="mcpBusy || !selectedToolKeys.length"
                  @click="handleGrantMcpTools"
                >
                  请求宿主授权并同步到 MCP
                </button>
                <button
                  v-if="mcpState && mcpState.toolCount > 0"
                  class="t3-btn t3-btn-danger"
                  :disabled="mcpBusy"
                  @click="handleClearMcpTools"
                >
                  撤销业务工具授权
                </button>
              </div>

              <div v-if="mcpState?.active && mcpSnippet" class="t3-mcp-endpoint">
                <div class="t3-actions">
                  <span class="t3-ok">
                    MCP 端点已就绪：<code>{{ mcpState.url }}</code>
                    <template v-if="status?.config.launchMode === 'managed' && status?.config.homeMode === 'isolated'">
                      （托管隔离模式已自动注入到 T3 settings.json）
                    </template>
                  </span>
                  <button class="t3-btn t3-btn-compact" @click="handleCopyMcpSnippet">复制 MCP 配置 JSON</button>
                  <button class="t3-btn t3-btn-compact" @click="revealMcpSnippet = !revealMcpSnippet">
                    {{ revealMcpSnippet ? '隐藏令牌配置' : '查看配置文本' }}
                  </button>
                </div>
                <pre v-if="revealMcpSnippet" class="t3-logs">{{ mcpSnippet }}</pre>
                <span class="t3-field-hint">
                  令牌仅对本次页签会话有效，关闭页签或退出 MokuDesk 后自动失效；每次工具调用均由 Rust 宿主重校验 Schema、版本、摘要与分级审批。
                </span>
              </div>
            </template>
          </section>

          <section class="t3-card">
            <div class="t3-card-head">
              <h2>运行与安装日志（敏感令牌已脱敏）</h2>
              <button class="t3-btn t3-btn-compact" @click="refreshStatus(true)">刷新日志</button>
            </div>
            <div class="t3-logs">
              <div v-if="!logs.length" class="t3-field-hint">暂无日志输出。</div>
              <div v-for="(entry, idx) in logs" :key="`${entry.ts}-${idx}`" class="t3-log-line">
                <span class="t3-log-ts">{{ formatLogTime(entry.ts) }}</span>
                <span class="t3-log-stream">[{{ entry.stream }}]</span>
                <span>{{ entry.line }}</span>
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  </div>
</template>
