export interface RunOptions {
  map?: string;
  address?: string;
  port?: number;
  windowed?: boolean;
  width?: number;
  height?: number;
  log?: boolean;
  extra?: string[];
  configuration?: string;
}

export interface Target {
  id: string;
  label: string;
  kind: string;
  platform: string;
  executable: string;
  root: string;
  runnable: boolean;
  configuration: string;
  freshness: 'current' | 'stale' | 'unknown';
  freshnessByConfiguration?: Record<string, Target['freshness']>;
  buildable: boolean;
  buildConfigurations: string[];
}

export interface Preset {
  name: string;
  options: RunOptions;
}

export interface Project {
  id: string;
  path: string;
  name: string;
  engineRoot: string;
  engineOverride?: string;
  extraRoots: string[];
  client: string;
  stream: string;
  presets: Preset[];
  selectedTarget?: string;
  selectedPreset?: string;
  targets: Target[];
  p4Status: string;
  scanStatus: string;
  scanError?: string;
}

export interface Candidate { path: string; client: string; stream: string }
export interface LauncherState {
  projects: Project[];
  selectedProject: string;
  discovery: {status: string; projects: Candidate[]; warnings: string[]};
  tasks: {id: string; label: string; status: string; detail: string; logs: string[]}[];
  buildLimit: number;
}

type Command =
  | 'ue.discover' | 'ue.add' | 'ue.refresh' | 'ue.select' | 'ue.configure'
  | 'ue.preset' | 'ue.preference' | 'ue.start' | 'ue.cancel' | 'ue.remove' | 'ue.limit';
export type Submit = (method: Command, args?: Record<string, unknown>) => Promise<boolean>;

const statuses: Record<string, string> = {
  idle: '待检查', scanning: '正在扫描', discovering: '正在发现', ready: '已就绪',
  queued: '排队中', waiting: '等待资源', running: '进行中', cancelling: '正在取消',
  failed: '失败', cancelled: '已取消', succeeded: '已完成', completed: '已完成',
  interrupted: '已中断', unknown: '未知', done: '已完成', error: '失败',
};
export const statusLabel = (status: string) => statuses[status] ?? status;
export const lines = (value: string) => value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
export function filePath(value: string) {
  const trimmed = value.trim();
  return trimmed.startsWith('"') && trimmed.endsWith('"') ? trimmed.slice(1, -1) : trimmed;
}
