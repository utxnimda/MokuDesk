export const sourceLabels: Record<string, string> = {
  'start-menu': '开始菜单',
  desktop: '桌面',
  'registered-app': 'Windows 应用',
  'app-path': 'App Paths',
  'install-directory': '安装目录',
  'portable-directory': '常见便携目录',
  directory: '额外扫描目录',
};

export function displaySources(sources: string[]) {
  return sources.map(sourceId => sourceLabels[sourceId] ?? sourceId).join(' · ');
}

export interface IndexState {
  roots: string[];
  fixedDrives: string[];
  count: number;
  familyCount: number;
  updatedAt: string | null;
  warnings: string[];
  scan: {
    status: 'idle' | 'running' | 'cancelling' | 'cancelled' | 'completed' | 'failed';
    stage: string;
    found: number;
    error: string | null;
  };
}

export interface Program {
  id: string;
  name: string;
  target: string;
  sources: string[];
  category: string;
  manual: boolean;
  icon?: string | null;
  iconPending?: boolean;
  entryCount: number;
  defaultEntryId: string | null;
  versionLabel: string;
}

export interface ApplicationFamily {
  id: string;
  name: string;
  installationCount: number;
  knownVersionCount: number;
  matchedCount: number;
  representative: Program;
}

export interface ProgramFilters {
  search: string;
  category: string;
  source: string;
}

export interface LaunchEntry {
  id: string;
  name: string;
  kind: 'shortcut' | 'file' | 'app';
  path: string;
  sources: string[];
}

export interface EntriesResult {
  total: number;
  items: LaunchEntry[];
}

export interface QueryResult {
  items: ApplicationFamily[];
  total: number;
  categories: { name: string; count: number }[];
}

export interface IconsResult {
  icons: Record<string, string | null>;
}
