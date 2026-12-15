export type LaunchMode = 'managed' | 'external';
export type DshSource = 'auto' | 'custom';
export type SourceLaunchMode = 'built' | 'dev';
export type HomeMode = 'isolated' | 'system' | 'custom';
export type DshThemeMode = 'host' | 'independent';
export type HostPalette = 'ocean' | 'sakura' | 'light' | 'dusk' | 'dark';
export type DshIndependentTheme = 'native' | HostPalette;
export type RuntimeState = 'idle' | 'starting' | 'running' | 'stopping' | 'error' | 'exited';
export type InstallState = 'idle' | 'running' | 'succeeded' | 'failed' | 'cancelled';

export interface DshConfigDto {
  schemaVersion: number;
  launchMode: LaunchMode;
  dshSource: DshSource;
  sourceLaunchMode: SourceLaunchMode;
  customDshPath: string;
  nodePath: string;
  homeMode: HomeMode;
  customHomeDir: string;
  workspaceDir: string;
  profile: string;
  autoStart: boolean;
  externalUrl: string;
  externalUrlRedacted?: string;
  hasExternalToken?: boolean;
  themeMode: DshThemeMode;
  independentTheme: DshIndependentTheme;
  independentFrosted: boolean;
}

export const DSH_INDEPENDENT_THEMES: ReadonlyArray<{ id: DshIndependentTheme; label: string; description: string }> = [
  { id: 'native', label: 'DSH 原生', description: '完全保留 DeepSeek Harness 原始样式与自身明暗设置' },
  { id: 'ocean', label: '海盐极光', description: '冰蓝天青光场与晶透玻璃风格' },
  { id: 'sakura', label: '樱月星光', description: '柔雾樱粉光场与温润深灰字色' },
  { id: 'light', label: '晴空晶白', description: '极简高洁冰白纸感，专注编码与阅读' },
  { id: 'dusk', label: '暮霭柔暗', description: '柔和暮蓝深灰光场，比曜石暗夜更明亮通透' },
  { id: 'dark', label: '曜石暗夜', description: '低眩光深空曜石黑，夜间舒适高对比' },
] as const;

export function normalizeHostPalette(value: string | undefined | null): HostPalette {
  if (value === 'sakura' || value === 'light' || value === 'dusk' || value === 'dark' || value === 'ocean') return value;
  return 'ocean';
}

export function dshThemeLabel(id: DshIndependentTheme | HostPalette): string {
  return DSH_INDEPENDENT_THEMES.find((item) => item.id === id)?.label ?? '海盐极光';
}

export function resolveEffectiveDshTheme(
  config: Pick<DshConfigDto, 'themeMode' | 'independentTheme' | 'independentFrosted'>,
  hostPalette: HostPalette,
  hostFrosted: boolean,
): {
  palette: DshIndependentTheme;
  frosted: boolean;
  transparentHost: boolean;
  hostBackdrop: 'transparent' | 'opaque';
  wrapperTheme: HostPalette | undefined;
} {
  if (config.themeMode === 'independent') {
    const palette = config.independentTheme ?? 'native';
    const frosted = palette !== 'native' && Boolean(config.independentFrosted);
    const transparentHost = palette !== 'native' && palette === hostPalette;
    return {
      palette,
      frosted,
      transparentHost,
      hostBackdrop: transparentHost ? 'transparent' : 'opaque',
      wrapperTheme: palette === 'native' ? undefined : palette,
    };
  }
  return {
    palette: hostPalette,
    frosted: hostFrosted,
    transparentHost: true,
    hostBackdrop: 'transparent',
    wrapperTheme: hostPalette,
  };
}

export interface NodeProbeDto {
  available: boolean;
  path: string;
  version: string;
  meetsMinimum: boolean;
  error: string | null;
}

export interface PnpmProbeDto {
  available: boolean;
  kind: string;
  executable: string;
  script: string;
  display: string;
  error: string | null;
}

export interface SourceRepoDto {
  isRepo: boolean;
  repoRoot: string;
  version: string;
  enginesNode: string;
  depsInstalled: boolean;
  artifactsBuilt: boolean;
  hasDevWeb: boolean;
  gitBranch: string;
  gitCommit: string;
  gitDirty: boolean;
}

export interface DshEntryProbeDto {
  available: boolean;
  kind: string;
  source: string;
  executable: string;
  script: string;
  version: string;
  error: string | null;
}

export interface ProbeDto {
  node: NodeProbeDto;
  npmPath: string;
  pnpm?: PnpmProbeDto;
  dsh: DshEntryProbeDto;
  sourceRepo?: SourceRepoDto | null;
  managedCliDir: string;
  managedCliInstalled: boolean;
  systemDshHome: string;
  minNodeVersion: string;
}

export interface RuntimeSnapshotDto {
  state: RuntimeState;
  mode: LaunchMode;
  error: string | null;
  pid: number | null;
  upstreamPort: number | null;
  proxyUrl: string;
  effectiveDshHome: string;
  effectiveWorkspace: string;
  startedAt: number | null;
  launchKind?: string;
  install: {
    state: InstallState;
    error: string | null;
  };
  sourceTask?: {
    kind: string;
    state: InstallState;
    error: string | null;
  };
}

export interface McpToolItemDto {
  name: string;
  moduleId: string;
  version: string;
  digest: string;
  generation: string;
  title: string;
  description: string;
  readOnly: boolean;
  access?: 'read' | 'ui-navigate' | 'write';
  contractVersion: 1 | 2;
  inputSchema?: Record<string, unknown>;
}

export interface McpBridgeDto {
  active: boolean;
  listening?: boolean;
  hostMetaEnabled?: boolean;
  url: string;
  toolCount: number;
  tools: McpToolItemDto[];
  token?: string;
}

export function accessLabel(access?: string): string {
  switch (access) {
    case 'write':
      return '写操作·逐次确认';
    case 'ui-navigate':
      return '视图导航';
    default:
      return '只读';
  }
}

export interface DshStatusDto {
  version: string;
  dataDir: string;
  config: DshConfigDto;
  configError: string | null;
  probe: ProbeDto;
  runtime: RuntimeSnapshotDto;
  mcp?: McpBridgeDto;
  standalone?: {
    delegated: boolean;
    running: boolean;
    ready: boolean;
    pending: boolean;
    state?: RuntimeState;
    error?: string | null;
  };
}

export interface LogEntryDto {
  ts: number;
  stream: string;
  line: string;
}

export function buildMcpSnippet(url: string, token: string): string {
  return JSON.stringify(
    {
      mcpServers: {
        'opendesk-readonly-tools': {
          type: 'http',
          url,
          headers: {
            Authorization: `Bearer ${token}`,
          },
        },
      },
    },
    null,
    2,
  );
}

export const DSH_IFRAME_SANDBOX =
  'allow-scripts allow-same-origin allow-forms allow-modals allow-downloads allow-popups allow-popups-to-escape-sandbox';

export function validateLoopbackProxyUrl(raw: string, wrapperOrigin: string): string {
  if (!raw) return '';
  try {
    const parsed = new URL(raw);
    if (
      parsed.protocol !== 'http:' ||
      parsed.hostname !== '127.0.0.1' ||
      !parsed.port ||
      parsed.username ||
      parsed.password ||
      parsed.origin === wrapperOrigin
    ) {
      return '';
    }
    return parsed.href;
  } catch {
    return '';
  }
}

export function stateLabel(state: RuntimeState): string {
  switch (state) {
    case 'running':
      return '运行中';
    case 'starting':
      return '启动中';
    case 'stopping':
      return '停止中';
    case 'error':
      return '异常';
    case 'exited':
      return '已退出';
    default:
      return '未启动';
  }
}

export function dshSourceLabel(source: string): string {
  switch (source) {
    case 'managed-cli':
      return '插件隔离目录 (@deepseek-ai/dsh)';
    case 'path':
      return '系统 PATH (dsh)';
    case 'custom-repo':
      return '自定义源码仓库';
    case 'custom-file':
      return '自定义可执行文件';
    default:
      return '未检测到';
  }
}

export function formatLogTime(ts: number): string {
  const date = new Date(ts);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}
