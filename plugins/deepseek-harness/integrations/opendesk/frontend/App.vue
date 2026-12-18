<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import type { HostModuleSummary, HostTool, HostToolIdentity, ModuleBridge } from '@opendesk/module-sdk';
import { errorMessage, startDisplayPolling } from '@opendesk/module-sdk';
import {
  accessLabel,
  buildMcpSnippet,
  DSH_IFRAME_SANDBOX,
  DSH_INDEPENDENT_THEMES,
  dshSourceLabel,
  dshThemeLabel,
  formatLogTime,
  normalizeHostPalette,
  resolveEffectiveDshTheme,
  stateLabel,
  validateLoopbackProxyUrl,
  type DshConfigDto,
  type DshIndependentTheme,
  type DshStatusDto,
  type DshThemeMode,
  type HostPalette,
  type LogEntryDto,
  type McpBridgeDto,
} from './state';

const props = defineProps<{ bridge: ModuleBridge }>();

const status = ref<DshStatusDto | null>(null);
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

// Controlled MokuDesk cross-tab host tools (v1 + v2) -> local Streamable HTTP MCP bridge
// Note: `bridge.host.tools` is populated asynchronously after the `nimdadesk:connect` handshake
// (not a Vue reactive object), so track support in refs updated after `await props.bridge.ready`.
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

const draft = reactive<DshConfigDto>({
  schemaVersion: 1,
  launchMode: 'managed',
  dshSource: 'auto',
  sourceLaunchMode: 'built',
  customDshPath: '',
  nodePath: '',
  homeMode: 'isolated',
  customHomeDir: '',
  workspaceDir: '',
  profile: 'web',
  autoStart: true,
  externalUrl: '',
  themeMode: 'host',
  independentTheme: 'native',
  independentFrosted: false,
});

const effectiveTheme = computed(() =>
  resolveEffectiveDshTheme(draft, hostPalette.value, hostFrosted.value),
);

const toolbarStyleLabel = computed(() => {
  if (draft.themeMode === 'host') {
    return `风格：跟随主页 · ${dshThemeLabel(hostPalette.value)}`;
  }
  if (draft.independentTheme === 'native') {
    return '风格：独立 · DSH 原生';
  }
  return `风格：独立 · ${dshThemeLabel(draft.independentTheme)}`;
});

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
        type: 'mokudesk:dsh-theme',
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
    await props.bridge.host.callWorker('dsh.theme.sync', {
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
  themeMode?: DshThemeMode;
  independentTheme?: DshIndependentTheme;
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
    const next = await props.bridge.host.callWorker<DshStatusDto>('dsh.configure', {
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
  if (target?.closest('.dsh-style-menu-anchor')) return;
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
    const reply = await props.bridge.host.callWorker<{ calls: PolledMcpCall[] }>('dsh.mcp.poll', {});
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
        await props.bridge.host.callWorker('dsh.mcp.respond', {
          callId: item.callId,
          ok: true,
          result,
        });
      } catch (error) {
        await props.bridge.host.callWorker('dsh.mcp.respond', {
          callId: item.callId,
          ok: false,
          error: errorMessage(error),
        });
      }
    }
  } catch {
    // Transient polling error will retry on next interval; worker state stays authoritative.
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
    const synced = await props.bridge.host.callWorker<McpBridgeDto>('dsh.mcp.sync', {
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
    mcpNotice.value = `已授权 ${synced.toolCount} 个插件工具并推送通知到本机 MCP 端点（隔离托管模式下 DSH 自动生效）。`;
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
    const synced = await props.bridge.host.callWorker<McpBridgeDto>('dsh.mcp.sync', {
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
    mcpNotice.value = 'MCP 配置 JSON 已复制到剪贴板。';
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

function syncDraftFromStatus(data: DshStatusDto) {
  if (dirtyConfig.value) return;
  draft.launchMode = data.config.launchMode;
  draft.dshSource = data.config.dshSource;
  draft.sourceLaunchMode = data.config.sourceLaunchMode ?? 'built';
  draft.customDshPath = data.config.customDshPath;
  draft.nodePath = data.config.nodePath;
  draft.homeMode = data.config.homeMode;
  draft.customHomeDir = data.config.customHomeDir;
  draft.workspaceDir = data.config.workspaceDir;
  draft.profile = data.config.profile;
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
    const next = await props.bridge.host.callWorker<DshStatusDto>('dsh.status', {});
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
      const logReply = await props.bridge.host.callWorker<{ entries: LogEntryDto[] }>('dsh.logs', { limit: 200 });
      if (isCurrent()) logs.value = logReply.entries;
    }
  } catch (error) {
    if (isCurrent()) bannerError.value = errorMessage(error);
  }
}

async function runAction(task: () => Promise<DshStatusDto>, notice = '') {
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
    const reply = await props.bridge.host.callWorker<{ status: DshStatusDto }>('dsh.probe', {});
    if (!disposed) {
      status.value = reply.status;
      syncDraftFromStatus(reply.status);
      bannerNotice.value = '环境检测已刷新。';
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
    dshSource: draft.dshSource,
    sourceLaunchMode: draft.sourceLaunchMode,
    customDshPath: draft.customDshPath,
    nodePath: draft.nodePath,
    homeMode: draft.homeMode,
    customHomeDir: draft.customHomeDir,
    workspaceDir: draft.workspaceDir,
    profile: draft.profile,
    autoStart: draft.autoStart,
    externalUrl: draft.externalUrl,
    themeMode: draft.themeMode,
    independentTheme: draft.independentTheme,
    independentFrosted: draft.independentFrosted,
  };
  await runAction(async () => {
    const next = await props.bridge.host.callWorker<DshStatusDto>('dsh.configure', payload);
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
  await runAction(() => props.bridge.host.callWorker<DshStatusDto>('dsh.start', {}));
}

async function handleStop() {
  await runAction(() => props.bridge.host.callWorker<DshStatusDto>('dsh.stop', {}), '已停止。');
}

async function handleRestart() {
  if (dirtyConfig.value) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  showConsole.value = false;
  await runAction(() => props.bridge.host.callWorker<DshStatusDto>('dsh.restart', {}), '正在重启 DeepSeek Harness…');
}

async function handleInstall() {
  showConsole.value = true;
  await runAction(
    () => props.bridge.host.callWorker<DshStatusDto>('dsh.install', {}),
    '正在将 @deepseek-ai/dsh 安装到插件数据目录，请查看下方实时日志…',
  );
}

async function handleCancelInstall() {
  await runAction(() => props.bridge.host.callWorker<DshStatusDto>('dsh.install.cancel', {}), '已请求取消安装。');
}

async function handleSourceInstall() {
  if (dirtyConfig.value) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  showConsole.value = true;
  await runAction(
    () => props.bridge.host.callWorker<DshStatusDto>('dsh.source.install', {}),
    '正在源码仓执行 pnpm install，请查看下方实时日志…',
  );
}

async function handleSourceBuild(restartAfter = false) {
  if (dirtyConfig.value) {
    await handleSaveConfig();
    if (bannerError.value) return;
  }
  showConsole.value = true;
  await runAction(
    () => props.bridge.host.callWorker<DshStatusDto>('dsh.source.build', { restartAfter }),
    restartAfter
      ? '正在构建源码仓产物（pnpm run build:artifacts），完成后将自动重启 DeepSeek Harness…'
      : '正在构建源码仓产物（pnpm run build:artifacts），请查看下方实时日志…',
  );
}

async function handleCancelSourceTask() {
  await runAction(() => props.bridge.host.callWorker<DshStatusDto>('dsh.source.cancel', {}), '已请求取消源码任务。');
}

async function handleOpenExternal() {
  bannerError.value = '';
  try {
    await props.bridge.host.callWorker('dsh.browser.open', {});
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
        const synced = await props.bridge.host.callWorker<McpBridgeDto>('dsh.mcp.sync', {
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
    class="dsh-shell"
    :data-theme-preview="effectiveTheme.wrapperTheme"
    :data-md-frosted="effectiveTheme.frosted ? 'true' : 'false'"
    :data-dsh-frosted="effectiveTheme.frosted ? 'true' : 'false'"
    :data-dsh-transparent-host="effectiveTheme.transparentHost ? 'true' : 'false'"
    :data-dsh-theme-mode="draft.themeMode"
  >
    <header v-if="!toolbarCollapsed || !canShowIframe" class="dsh-toolbar md-toolbar">
      <div class="dsh-toolbar-left">
        <span class="dsh-title">DeepSeek Harness</span>
        <span class="dsh-badge" :class="`is-${runtimeState}`">
          <span class="dsh-dot"></span>
          {{ standalone?.running ? '独立运行' : standalone?.pending ? '独立启动中' : stateLabel(runtimeState) }}
        </span>
        <span v-if="status?.runtime.mode === 'external'" class="dsh-badge">外部实例</span>
        <span v-else-if="status?.runtime.launchKind === 'source-dev'" class="dsh-badge is-starting">源码热开发</span>
        <span v-else-if="sourceRepo?.isRepo" class="dsh-badge">本地源码</span>
        <span v-if="mcpState?.active" class="dsh-badge is-running">
          MCP: {{ mcpState.hostMetaEnabled ? '页签调度+' : '' }}{{ mcpState.toolCount }} 工具
        </span>
        <span v-if="status?.runtime.effectiveDshHome" class="dsh-meta" :title="status.runtime.effectiveDshHome">
          HOME: {{ status.runtime.effectiveDshHome }}
        </span>
      </div>

      <div class="dsh-toolbar-right">
        <div class="dsh-style-menu-anchor">
          <button
            type="button"
            class="dsh-btn dsh-btn-compact dsh-style-trigger"
            :class="{ 'is-open': styleMenuOpen }"
            :aria-expanded="styleMenuOpen"
            title="切换跟随 MokuDesk 主页面风格或独立控制 DSH 外观"
            @click="styleMenuOpen = !styleMenuOpen"
          >
            {{ toolbarStyleLabel }}
          </button>
          <div v-if="styleMenuOpen" class="dsh-style-popover" role="dialog" aria-label="DSH 外观风格控制">
            <div class="dsh-style-popover-head">
              <strong>外观风格控制</strong>
              <span>实时生效 · 无需重启</span>
            </div>
            <div class="dsh-style-segment" role="radiogroup" aria-label="风格来源">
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
            <p v-if="draft.themeMode === 'host'" class="dsh-style-sync-note">
              当前已实时同步主页面：<strong>{{ dshThemeLabel(hostPalette) }}</strong>{{ hostFrosted ? ' · 深度磨砂已开启' : '' }}
            </p>
            <template v-else>
              <div class="dsh-style-chips" role="radiogroup" aria-label="独立主题选择">
                <button
                  v-for="item in DSH_INDEPENDENT_THEMES"
                  :key="item.id"
                  type="button"
                  role="radio"
                  class="dsh-style-chip"
                  :class="{ active: draft.independentTheme === item.id }"
                  :aria-checked="draft.independentTheme === item.id"
                  :disabled="styleSaving"
                  @click="applyStyleChange({ independentTheme: item.id })"
                >
                  {{ item.label }}
                </button>
              </div>
              <label v-if="draft.independentTheme !== 'native'" class="dsh-checkbox dsh-style-frosted-row">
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
          class="dsh-btn dsh-btn-compact dsh-btn-primary"
          :disabled="busy || installState === 'running' || sourceTaskState === 'running' || standalone?.pending"
          title="打开独立应用窗口，退出 MokuDesk 后继续运行"
          @click="handleOpenStandalone"
        >
          {{ standalone?.running ? '打开独立窗口' : '独立运行' }}
        </button>
        <button
          v-if="!standalone?.delegated && sourceRepo?.isRepo && status?.runtime.launchKind !== 'source-dev' && sourceTaskState !== 'running'"
          class="dsh-btn dsh-btn-compact"
          :disabled="busy || !sourceRepo.depsInstalled || !status?.probe.pnpm?.available"
          title="执行 pnpm run build:artifacts 并在构建成功后自动重启"
          @click="handleSourceBuild(true)"
        >
          重建并重启
        </button>
        <button
          v-if="runtimeState === 'running'"
          class="dsh-btn dsh-btn-compact"
          :disabled="busy"
          @click="reloadIframe"
        >
          刷新视图
        </button>
        <button
          v-if="runtimeState === 'running'"
          class="dsh-btn dsh-btn-compact"
          :disabled="busy"
          @click="handleOpenExternal"
        >
          浏览器打开
        </button>
        <button
          v-if="runtimeState === 'running' || runtimeState === 'starting'"
          class="dsh-btn dsh-btn-compact"
          :disabled="busy"
          @click="handleRestart"
        >
          重启
        </button>
        <button
          v-if="runtimeState === 'running' || runtimeState === 'starting'"
          class="dsh-btn dsh-btn-compact dsh-btn-danger"
          :disabled="busy"
          @click="handleStop"
        >
          {{ status?.runtime.mode === 'external' ? '断开' : '停止' }}
        </button>
        <button
          v-else-if="!standalone?.delegated"
          class="dsh-btn dsh-btn-compact dsh-btn-primary"
          :disabled="busy"
          @click="handleStart"
        >
          启动
        </button>
        <button
          v-if="runtimeState === 'running'"
          class="dsh-btn dsh-btn-compact"
          @click="showConsole = !showConsole; if (showConsole && hostToolsSupported) void refreshHostTools()"
        >
          {{ showConsole ? '返回 DSH' : '设置与日志' }}
        </button>
        <button
          v-if="canShowIframe"
          class="dsh-btn dsh-btn-compact"
          title="收起顶栏以全屏使用 DeepSeek Harness"
          @click="toolbarCollapsed = true"
        >
          收起
        </button>
      </div>
    </header>

    <button
      v-if="toolbarCollapsed && canShowIframe"
      class="dsh-btn dsh-btn-compact dsh-floating-toggle"
      @click="toolbarCollapsed = false"
    >
      DSH 控制
    </button>

    <div class="dsh-stage">
      <iframe
        v-if="canShowIframe"
        ref="iframeRef"
        :key="iframeKey"
        class="dsh-iframe"
        :class="{ 'is-transparent-host': effectiveTheme.transparentHost, 'is-frosted': effectiveTheme.frosted }"
        title="DeepSeek Harness Web UI"
        :src="safeProxyUrl"
        :sandbox="DSH_IFRAME_SANDBOX"
        allow="clipboard-write"
        referrerpolicy="no-referrer"
        @load="pushThemeToIframe"
      ></iframe>

      <div v-else-if="standalone?.delegated" class="dsh-panel-scroll">
        <div class="dsh-panel-inner">
          <div v-if="bannerError" class="dsh-alert" role="alert">{{ bannerError }}</div>
          <div v-if="bannerNotice" class="dsh-alert dsh-alert-info" role="status">{{ bannerNotice }}</div>
          <section class="dsh-card">
            <h2>{{ standalone.running ? 'DSH 正在独立运行' : standalone.pending ? '正在打开独立窗口…' : '独立窗口已关闭' }}</h2>
            <p>独立窗口使用现有会话、插件和模型配置。退出 MokuDesk 后继续运行，关闭独立窗口时停止其 DSH 后台。</p>
            <p>关闭独立窗口后，点击「返回 MokuDesk」即可恢复页签运行。</p>
            <div v-if="standalone.error" class="dsh-alert" role="alert">{{ standalone.error }}</div>
            <button v-if="standalone.running" class="dsh-btn dsh-btn-primary" :disabled="busy" @click="handleOpenStandalone">打开独立窗口</button>
            <button v-else-if="!standalone.pending" class="dsh-btn dsh-btn-primary" :disabled="busy" @click="handleStart">返回 MokuDesk</button>
          </section>
        </div>
      </div>

      <div v-else class="dsh-panel-scroll">
        <div class="dsh-panel-inner">
          <div v-if="status?.configError" class="dsh-alert" role="alert">
            配置文件读取失败（已保留原文件，不会自动覆盖）：{{ status.configError }}
          </div>
          <div v-if="bannerError" class="dsh-alert" role="alert">{{ bannerError }}</div>
          <div v-if="status?.runtime.error" class="dsh-alert" role="alert">{{ status.runtime.error }}</div>
          <div v-if="bannerNotice" class="dsh-alert dsh-alert-info" role="status">{{ bannerNotice }}</div>

          <section class="dsh-card">
            <div class="dsh-card-head">
              <div>
                <h2>DeepSeek Harness 运行环境</h2>
                <p>通过本地 HTTP/WebSocket 反向代理完整承载原生 dsh web（含 Cordis 插件、MCP、Subagents、Plan 与定时任务）。</p>
              </div>
              <button class="dsh-btn" :disabled="busy" @click="handleProbe">重新检测</button>
            </div>

            <div v-if="status" class="dsh-env-grid">
              <div class="dsh-env-item">
                <span class="dsh-env-label">Node.js（要求 >= {{ status.probe.minNodeVersion }}）</span>
                <span
                  class="dsh-env-value"
                  :class="status.probe.node.available && status.probe.node.meetsMinimum ? 'dsh-ok' : 'dsh-err'"
                >
                  {{ status.probe.node.available ? `v${status.probe.node.version}` : '未检测到' }}
                </span>
                <span class="dsh-env-sub">{{ status.probe.node.error || status.probe.node.path }}</span>
              </div>

              <div class="dsh-env-item">
                <span class="dsh-env-label">DeepSeek Harness CLI</span>
                <span class="dsh-env-value" :class="status.probe.dsh.available ? 'dsh-ok' : 'dsh-warn'">
                  {{ status.probe.dsh.available ? (status.probe.dsh.version ? `v${status.probe.dsh.version}` : '已就绪') : '未安装 / 未配置' }}
                </span>
                <span class="dsh-env-sub">
                  {{ dshSourceLabel(status.probe.dsh.source) }}
                  <template v-if="status.probe.dsh.script || status.probe.dsh.executable">
                    · {{ status.probe.dsh.script || status.probe.dsh.executable }}
                  </template>
                </span>
              </div>

              <div class="dsh-env-item">
                <span class="dsh-env-label">运行状态与本地代理</span>
                <span class="dsh-env-value">{{ stateLabel(runtimeState) }}</span>
                <span class="dsh-env-sub">
                  {{ status.runtime.proxyUrl || '等待初始化' }}
                  <template v-if="status.runtime.pid"> · PID {{ status.runtime.pid }}</template>
                </span>
              </div>
            </div>

            <div class="dsh-actions">
              <button
                class="dsh-btn dsh-btn-primary"
                :disabled="busy || runtimeState === 'starting' || runtimeState === 'stopping'"
                @click="handleStart"
              >
                {{ runtimeState === 'starting' ? '正在启动…' : (draft.launchMode === 'external' ? '连接外部 DSH' : '启动 DeepSeek Harness') }}
              </button>

              <button
                v-if="installState !== 'running'"
                class="dsh-btn"
                :disabled="busy || !status?.probe.node.meetsMinimum || !status?.probe.npmPath"
                @click="handleInstall"
              >
                {{ status?.probe.managedCliInstalled ? '更新插件目录中的 @deepseek-ai/dsh' : '安装 @deepseek-ai/dsh 到插件数据目录' }}
              </button>

              <button
                v-else
                class="dsh-btn dsh-btn-danger"
                :disabled="busy"
                @click="handleCancelInstall"
              >
                取消安装
              </button>

              <button
                v-if="runtimeState === 'running'"
                class="dsh-btn"
                @click="showConsole = false"
              >
                进入 DSH 界面
              </button>
            </div>

            <p v-if="installState === 'running'" class="dsh-field-hint">
              正在通过本机 npm 将 @deepseek-ai/dsh 安装到 {{ status?.probe.managedCliDir }}，不会修改全局环境。
            </p>
            <p v-else-if="status?.runtime.install.error" class="dsh-err">
              {{ status.runtime.install.error }}
            </p>
          </section>

          <section v-if="sourceRepo?.isRepo" class="dsh-card">
            <div class="dsh-card-head">
              <div>
                <h2>DeepSeek Harness 本地源码工作区</h2>
                <p>
                  已识别本地源码仓，支持直接修改源码后一键安装依赖、构建产物或使用 <code>dev:web</code> 热开发。
                </p>
              </div>
              <span v-if="sourceRepo.gitBranch" class="dsh-badge">
                {{ sourceRepo.gitBranch }}@{{ sourceRepo.gitCommit }}{{ sourceRepo.gitDirty ? ' (已修改)' : '' }}
              </span>
            </div>

            <div class="dsh-env-grid">
              <div class="dsh-env-item">
                <span class="dsh-env-label">源码仓库</span>
                <span class="dsh-env-value">v{{ sourceRepo.version || '未知' }}</span>
                <span class="dsh-env-sub">{{ sourceRepo.repoRoot }}</span>
              </div>
              <div class="dsh-env-item">
                <span class="dsh-env-label">依赖与包管理器</span>
                <span class="dsh-env-value" :class="sourceRepo.depsInstalled ? 'dsh-ok' : 'dsh-warn'">
                  {{ sourceRepo.depsInstalled ? '依赖已安装' : '尚未安装依赖' }}
                </span>
                <span class="dsh-env-sub">
                  {{ status?.probe.pnpm?.available ? `工具：${status.probe.pnpm.display}` : (status?.probe.pnpm?.error || '缺少 pnpm/corepack') }}
                </span>
              </div>
              <div class="dsh-env-item">
                <span class="dsh-env-label">构建产物与热开发</span>
                <span class="dsh-env-value" :class="sourceRepo.artifactsBuilt ? 'dsh-ok' : 'dsh-warn'">
                  {{ sourceRepo.artifactsBuilt ? '产物已就绪' : '尚未构建产物' }}
                </span>
                <span class="dsh-env-sub">
                  {{ sourceRepo.hasDevWeb ? '支持 dev:web 热开发监听' : '未找到 scripts/dev-web.ts' }}
                  <template v-if="sourceRepo.enginesNode"> · engines.node {{ sourceRepo.enginesNode }}</template>
                </span>
              </div>
            </div>

            <div class="dsh-actions">
              <template v-if="sourceTaskState !== 'running'">
                <button
                  class="dsh-btn"
                  :disabled="busy || !status?.probe.pnpm?.available || !status?.probe.node.meetsMinimum"
                  @click="handleSourceInstall"
                >
                  {{ sourceRepo.depsInstalled ? '重新同步依赖 (pnpm install)' : '1. 安装依赖 (pnpm install)' }}
                </button>
                <button
                  class="dsh-btn"
                  :disabled="busy || !sourceRepo.depsInstalled || !status?.probe.pnpm?.available || !status?.probe.node.meetsMinimum"
                  @click="handleSourceBuild(false)"
                >
                  2. 构建产物 (build:artifacts)
                </button>
                <button
                  class="dsh-btn dsh-btn-primary"
                  :disabled="busy || !sourceRepo.depsInstalled || !status?.probe.pnpm?.available || !status?.probe.node.meetsMinimum"
                  @click="handleSourceBuild(true)"
                >
                  构建并启动 / 重启
                </button>
              </template>
              <button
                v-else
                class="dsh-btn dsh-btn-danger"
                :disabled="busy"
                @click="handleCancelSourceTask"
              >
                取消源码任务（{{ sourceTaskKind === 'install' ? 'pnpm install' : 'build:artifacts' }}）
              </button>
            </div>

            <p v-if="sourceTaskState === 'running'" class="dsh-field-hint">
              正在源码仓执行 {{ sourceTaskKind === 'install' ? 'pnpm install' : 'pnpm run build:artifacts' }}，实时输出见下方日志…
            </p>
            <p v-else-if="status?.runtime.sourceTask?.error" class="dsh-err">
              {{ status.runtime.sourceTask.error }}
            </p>
          </section>

          <section class="dsh-card">
            <div class="dsh-card-head">
              <div>
                <h2>外观与风格控制</h2>
                <p>支持与 MokuDesk 主框架实时统一风格（配色 + 深度磨砂玻璃），或切换为独立控制（含 DSH 原生风格）。</p>
              </div>
              <span class="dsh-badge">{{ toolbarStyleLabel }}</span>
            </div>

            <div class="dsh-style-segment dsh-style-segment-wide" role="radiogroup" aria-label="DSH 风格模式">
              <button
                type="button"
                role="radio"
                :aria-checked="draft.themeMode === 'host'"
                :class="{ active: draft.themeMode === 'host' }"
                :disabled="styleSaving"
                @click="applyStyleChange({ themeMode: 'host' })"
              >
                跟随 MokuDesk 主页面风格（实时同步：{{ dshThemeLabel(hostPalette) }}{{ hostFrosted ? ' · 磨砂' : '' }}）
              </button>
              <button
                type="button"
                role="radio"
                :aria-checked="draft.themeMode === 'independent'"
                :class="{ active: draft.themeMode === 'independent' }"
                :disabled="styleSaving"
                @click="applyStyleChange({ themeMode: 'independent' })"
              >
                独立控制 DSH 风格（不受主页面切换影响）
              </button>
            </div>

            <template v-if="draft.themeMode === 'independent'">
              <div class="dsh-style-grid" role="radiogroup" aria-label="DSH 独立配色">
                <button
                  v-for="item in DSH_INDEPENDENT_THEMES"
                  :key="item.id"
                  type="button"
                  role="radio"
                  class="dsh-style-option-card"
                  :class="{ active: draft.independentTheme === item.id }"
                  :aria-checked="draft.independentTheme === item.id"
                  :disabled="styleSaving"
                  @click="applyStyleChange({ independentTheme: item.id })"
                >
                  <strong>{{ item.label }}</strong>
                  <span>{{ item.description }}</span>
                </button>
              </div>

              <label v-if="draft.independentTheme !== 'native'" class="dsh-checkbox">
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

          <section class="dsh-card">
            <div class="dsh-card-head">
              <h2>运行与隔离配置</h2>
              <button class="dsh-btn dsh-btn-primary" :disabled="busy || !dirtyConfig" @click="handleSaveConfig">
                保存配置
              </button>
            </div>

            <div class="dsh-form-grid">
              <div class="dsh-field">
                <label for="dsh-launch-mode">运行方式</label>
                <select id="dsh-launch-mode" v-model="draft.launchMode" @change="dirtyConfig = true">
                  <option value="managed">托管模式（由 MokuDesk 启动并管理进程）</option>
                  <option value="external">外部模式（连接已独立运行的 dsh web）</option>
                </select>
                <span class="dsh-field-hint">
                  托管模式随 MokuDesk 页签/宿主退出而优雅关闭；外部模式不会终止外部进程。
                </span>
              </div>

              <div v-if="draft.launchMode === 'managed'" class="dsh-field">
                <label for="dsh-profile">Profile 名称</label>
                <input
                  id="dsh-profile"
                  v-model="draft.profile"
                  type="text"
                  placeholder="web"
                  @input="dirtyConfig = true"
                />
                <span class="dsh-field-hint">默认 web；支持自定义 profile，不允许使用保留名 desktop。</span>
              </div>

              <template v-if="draft.launchMode === 'managed'">
                <div class="dsh-field">
                  <label for="dsh-source">DSH 程序来源</label>
                  <select id="dsh-source" v-model="draft.dshSource" @change="dirtyConfig = true">
                    <option value="auto">自动检测（npm 预编译包：插件隔离目录 / 系统 PATH）</option>
                    <option value="custom">本地源码仓 / 自定义入口（支持自行修改 DSH 源码）</option>
                  </select>
                </div>

                <div class="dsh-field">
                  <label for="dsh-home-mode">DSH_HOME 数据目录策略</label>
                  <select id="dsh-home-mode" v-model="draft.homeMode" @change="dirtyConfig = true">
                    <option value="isolated">独立隔离目录（推荐，不读写本机 ~/.dsh）</option>
                    <option value="system">复用本机默认 ~/.dsh</option>
                    <option value="custom">自定义绝对目录</option>
                  </select>
                </div>

                <div v-if="draft.dshSource === 'custom'" class="dsh-field full">
                  <label for="dsh-custom-path">本地源码仓目录或入口文件（推荐填 deepseek-harness 仓库根目录）</label>
                  <input
                    id="dsh-custom-path"
                    v-model="draft.customDshPath"
                    type="text"
                    placeholder="例如 D:\Workspaces\deepseek-harness 或 D:\Workspaces\deepseek-harness\apps\cli\lib\bin.js"
                    @input="dirtyConfig = true"
                  />
                </div>

                <div v-if="draft.dshSource === 'custom'" class="dsh-field full">
                  <label for="dsh-source-mode">源码仓运行模式（当上方填写源码仓根目录时生效）</label>
                  <select id="dsh-source-mode" v-model="draft.sourceLaunchMode" @change="dirtyConfig = true">
                    <option value="built">已构建产物模式（推荐：启动快、资源省，改完代码点「重建并重启」）</option>
                    <option value="dev">源码热开发模式（pnpm run dev:web：自动监听前端与插件变更热重建）</option>
                  </select>
                  <span class="dsh-field-hint">
                    修改 Host 后端代码需在产物模式下点击「重建并重启」或重启进程；修改前端 / Client 插件代码可用热开发模式自动重建。
                  </span>
                </div>

                <div v-if="draft.homeMode === 'custom'" class="dsh-field full">
                  <label for="dsh-custom-home">自定义 DSH_HOME 目录</label>
                  <input
                    id="dsh-custom-home"
                    v-model="draft.customHomeDir"
                    type="text"
                    placeholder="绝对路径，例如 D:\Data\dsh-home"
                    @input="dirtyConfig = true"
                  />
                </div>

                <div class="dsh-field">
                  <label for="dsh-workspace">默认启动工作目录（可选）</label>
                  <input
                    id="dsh-workspace"
                    v-model="draft.workspaceDir"
                    type="text"
                    placeholder="留空则使用插件数据目录下的 workspace"
                    @input="dirtyConfig = true"
                  />
                </div>

                <div class="dsh-field">
                  <label for="dsh-node-path">指定 Node.js 路径（可选）</label>
                  <input
                    id="dsh-node-path"
                    v-model="draft.nodePath"
                    type="text"
                    placeholder="留空自动从系统 PATH 查找 (>= 24.9)"
                    @input="dirtyConfig = true"
                  />
                </div>
              </template>

              <div v-else class="dsh-field full">
                <label for="dsh-external-url">外部 dsh web 地址（含可选 ?token=...）</label>
                <input
                  id="dsh-external-url"
                  v-model="draft.externalUrl"
                  type="text"
                  placeholder="例如 http://127.0.0.1:3080/?token=..."
                  @input="dirtyConfig = true"
                />
                <span class="dsh-field-hint">
                  仅允许本机回环地址。令牌仅由本地代理在服务端换取会话 Cookie，不会暴露到浏览器地址栏。
                </span>
              </div>

              <div class="dsh-field full">
                <label class="dsh-checkbox">
                  <input v-model="draft.autoStart" type="checkbox" @change="dirtyConfig = true" />
                  <span>打开页签时自动启动 / 连接（仅当环境已就绪时生效，不会自动联网下载依赖）</span>
                </label>
              </div>
            </div>
          </section>

          <section class="dsh-card">
            <div class="dsh-card-head">
              <div>
                <h2>MokuDesk 跨页签操控桥接（MCP）</h2>
                <p>
                  托管隔离模式下已自动向 DSH 注入 <code>mcp__opendesk__*</code> 与 <code>opendesk-workbench</code> 路由技能；
                  支持发现/受控唤醒已启用页签，以及按需授权业务页签工具（只读/导航会话授权，写操作强制逐次原生审批）。
                </p>
              </div>
              <button
                v-if="hostToolsSupported"
                class="dsh-btn dsh-btn-compact"
                :disabled="mcpBusy"
                @click="refreshHostTools"
              >
                刷新目录
              </button>
            </div>

            <div v-if="!hostToolsSupported" class="dsh-field-hint">
              当前宿主未开放模块工具桥接能力（需 MokuDesk 0.19+ 宿主）。
            </div>

            <template v-else>
              <div v-if="mcpError" class="dsh-alert" role="alert">{{ mcpError }}</div>
              <div v-if="mcpNotice" class="dsh-alert dsh-alert-info" role="status">{{ mcpNotice }}</div>

              <div v-if="hostToolsV2Supported && availableHostModules.length" class="dsh-mcp-list">
                <div class="dsh-field-hint">
                  已启用的 MokuDesk 页签（DSH 可通过 <code>opendesk_list_modules</code> / <code>opendesk_open_module</code> 发现并经你确认唤醒）：
                </div>
                <div
                  v-for="mod in availableHostModules"
                  :key="mod.moduleId"
                  class="dsh-mcp-item"
                >
                  <div class="dsh-mcp-item-body">
                    <div class="dsh-mcp-item-title">
                      <strong>{{ mod.label }}</strong>
                      <code>{{ mod.moduleId }}</code>
                      <span class="dsh-badge">v{{ mod.version }}</span>
                      <span class="dsh-badge" :class="mod.ready ? 'is-running' : ''">
                        {{ mod.ready ? '已就绪' : (mod.opened ? '加载中' : '未打开') }}
                      </span>
                      <span v-if="mod.supportsTools" class="dsh-badge">导出工具</span>
                    </div>
                  </div>
                  <button
                    v-if="!mod.ready"
                    class="dsh-btn dsh-btn-compact"
                    :disabled="mcpBusy"
                    @click="handleOpenSiblingModule(mod.moduleId, false)"
                  >
                    后台打开
                  </button>
                </div>
              </div>

              <div v-if="!availableHostTools.length" class="dsh-field-hint">
                暂未发现已打开页签导出的业务工具。可先打开提供工具的页签（如虚拟伙伴、作品管理器），再点击「刷新目录」。
              </div>

              <div v-else class="dsh-mcp-list">
                <label
                  v-for="tool in availableHostTools"
                  :key="hostToolKey(tool)"
                  class="dsh-mcp-item"
                >
                  <input
                    type="checkbox"
                    :checked="selectedToolKeys.includes(hostToolKey(tool))"
                    @change="toggleToolSelection(hostToolKey(tool))"
                  />
                  <div class="dsh-mcp-item-body">
                    <div class="dsh-mcp-item-title">
                      <strong>{{ tool.title }}</strong>
                      <code>{{ tool.name }}</code>
                      <span class="dsh-badge">{{ tool.moduleId }} v{{ tool.version }}</span>
                      <span class="dsh-badge" :class="tool.access === 'write' ? 'is-error' : 'is-running'">
                        {{ accessLabel(tool.access) }}
                      </span>
                    </div>
                    <span class="dsh-field-hint">{{ tool.description }}</span>
                  </div>
                </label>
              </div>

              <div class="dsh-actions">
                <button
                  class="dsh-btn dsh-btn-primary"
                  :disabled="mcpBusy || !selectedToolKeys.length"
                  @click="handleGrantMcpTools"
                >
                  请求宿主授权并同步到 MCP
                </button>
                <button
                  v-if="mcpState && mcpState.toolCount > 0"
                  class="dsh-btn dsh-btn-danger"
                  :disabled="mcpBusy"
                  @click="handleClearMcpTools"
                >
                  撤销业务工具授权
                </button>
              </div>

              <div v-if="mcpState?.active && mcpSnippet" class="dsh-mcp-endpoint">
                <div class="dsh-actions">
                  <span class="dsh-ok">
                    MCP 端点已就绪：<code>{{ mcpState.url }}</code>
                    <template v-if="status?.config.launchMode === 'managed' && status?.config.homeMode === 'isolated'">
                      （托管隔离模式已自动注入）
                    </template>
                  </span>
                  <button class="dsh-btn dsh-btn-compact" @click="handleCopyMcpSnippet">复制 MCP 配置 JSON</button>
                  <button class="dsh-btn dsh-btn-compact" @click="revealMcpSnippet = !revealMcpSnippet">
                    {{ revealMcpSnippet ? '隐藏令牌配置' : '查看配置文本' }}
                  </button>
                </div>
                <pre v-if="revealMcpSnippet" class="dsh-logs">{{ mcpSnippet }}</pre>
                <span class="dsh-field-hint">
                  令牌仅对本次页签会话有效，关闭页签或退出 MokuDesk 后自动失效；每次工具调用均由 Rust 宿主重校验 Schema、版本、摘要与分级审批。
                </span>
              </div>
            </template>
          </section>

          <section class="dsh-card">
            <div class="dsh-card-head">
              <h2>运行与安装日志（敏感令牌已脱敏）</h2>
              <button class="dsh-btn dsh-btn-compact" @click="refreshStatus(true)">刷新日志</button>
            </div>
            <div class="dsh-logs">
              <div v-if="!logs.length" class="dsh-field-hint">暂无日志输出。</div>
              <div v-for="(entry, idx) in logs" :key="`${entry.ts}-${idx}`" class="dsh-log-line">
                <span class="dsh-log-ts">{{ formatLogTime(entry.ts) }}</span>
                <span class="dsh-log-stream">[{{ entry.stream }}]</span>
                <span>{{ entry.line }}</span>
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  </div>
</template>
