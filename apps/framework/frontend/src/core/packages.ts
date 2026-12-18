export interface PackageMobileContract {
  supported: boolean;
  mode: 'dedicated' | 'responsive' | 'webapp-proxy';
  entry?: string;
  methods?: string[];
}
export interface PackageVersion {
  version: string;
  digest: string;
  source: 'bundled' | 'imported';
  originSourceId?: string | null;
  compatible: boolean;
  webApp?: boolean;
  mobile?: PackageMobileContract | null;
  error: string | null;
  sourceCommit?: string | null;
  sourceRepository?: string | null;
  sourceDirty?: boolean | null;
}
export interface InstalledModule {
  id: string;
  label: string;
  enabled: boolean;
  selectedVersion: string | null;
  selectedDigest: string | null;
  state: string;
  error: string | null;
  lastError?: string | null;
  uiRevision?: number;
  versions: PackageVersion[];
}
export interface PackageImport {
  id: string;
  fileName: string;
  storedPath: string;
  status: 'installed' | 'duplicate' | 'rejected';
  error: string | null;
  moduleId: string | null;
  version: string | null;
  digest: string | null;
  createdAt: number;
}
export interface PackageCatalog { hostApi: 1 | 2; modules: InstalledModule[]; imports: PackageImport[] }
export interface ScanDirectoryStatus {
  path: string;
  source: 'custom' | 'inbox' | 'app-packages' | 'app-dir' | string;
  exists: boolean;
  removable: boolean;
  packageFiles: number;
}
export interface InstallCandidate {
  candidateId: string;
  moduleId: string;
  label: string;
  version: string;
  currentSelectedVersion: string | null;
  highestInstalledVersion: string | null;
  kind: 'update' | 'new';
  fileName: string;
  directory: string;
  digest: string;
  fileSize: number;
  compatible: boolean;
  error: string | null;
}
export interface SwitchVersionOption {
  version: string;
  digest: string;
  source: 'bundled' | 'imported' | string;
  compatible: boolean;
}
export interface SwitchCandidate {
  moduleId: string;
  label: string;
  enabled: boolean;
  recommended: boolean;
  currentVersion: string | null;
  currentDigest: string | null;
  latestVersion: string;
  latestDigest: string;
  availableVersions: SwitchVersionOption[];
}
export interface PackageUpdatesScan {
  scannedAt: number;
  directories: ScanDirectoryStatus[];
  installCandidates: InstallCandidate[];
  switchCandidates: SwitchCandidate[];
}
export interface InstallCandidateResult {
  candidateId: string;
  moduleId: string | null;
  label: string | null;
  version: string | null;
  digest: string | null;
  status: 'installed' | 'duplicate' | 'rejected' | string;
  error: string | null;
}
export interface InstallCandidatesResponse {
  catalog: PackageCatalog;
  results: InstallCandidateResult[];
}
export interface SwitchVersionTarget {
  id: string;
  version: string;
  digest: string;
  enable?: boolean;
}
export interface SwitchVersionResult {
  id: string;
  version: string;
  digest: string;
  ok: boolean;
  error: string | null;
}
export interface SwitchVersionsResponse {
  catalog: PackageCatalog;
  results: SwitchVersionResult[];
}
export interface PackageInstance {
  moduleId: string;
  version: string;
  digest: string;
  generation: string;
  url: string;
  token: string;
  webApp?: boolean;
}
export const EMPTY_CATALOG: PackageCatalog = { hostApi: 1, modules: [], imports: [] };
export function parseSemver(version: string | null | undefined): [number, number, number] | null {
  if (!version) return null;
  const parts = version.split('.');
  if (parts.length !== 3) return null;
  const nums = parts.map((part) => (/^(0|[1-9]\d{0,8})$/.test(part) ? Number(part) : Number.NaN));
  return nums.every(Number.isFinite) ? [nums[0], nums[1], nums[2]] : null;
}
export function compareSemver(left: string, right: string): number {
  const a = parseSemver(left);
  const b = parseSemver(right);
  if (!a || !b) return left.localeCompare(right);
  return a[0] - b[0] || a[1] - b[1] || a[2] - b[2];
}
export function deriveSwitchCandidates(
  catalog: PackageCatalog,
  prioritizeIds: ReadonlySet<string> = new Set(),
): SwitchCandidate[] {
  const result: SwitchCandidate[] = [];
  for (const mod of catalog.modules) {
    const newer = mod.versions
      .filter((item) => item.compatible)
      .filter((item) => !mod.selectedVersion || compareSemver(item.version, mod.selectedVersion) > 0)
      .sort((a, b) => compareSemver(b.version, a.version) || b.digest.localeCompare(a.digest));
    if (!newer.length) continue;
    const latest = newer[0];
    result.push({
      moduleId: mod.id,
      label: mod.label,
      enabled: mod.enabled,
      recommended: mod.enabled || mod.selectedVersion === null || prioritizeIds.has(mod.id),
      currentVersion: mod.selectedVersion,
      currentDigest: mod.selectedDigest,
      latestVersion: latest.version,
      latestDigest: latest.digest,
      availableVersions: newer.map((item) => ({
        version: item.version,
        digest: item.digest,
        source: item.source,
        compatible: item.compatible,
      })),
    });
  }
  return result;
}
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
export function selectedPackage(module: InstalledModule): PackageVersion | undefined {
  return module.versions.find((version) => version.version === module.selectedVersion && version.digest === module.selectedDigest);
}
export function canOpenPackage(module: InstalledModule): boolean {
  return module.enabled && selectedPackage(module)?.compatible === true;
}
export function packageKey(module: InstalledModule): string {
  return `${module.id}:${module.selectedVersion ?? ''}:${module.selectedDigest ?? ''}:${module.uiRevision ?? 0}`;
}
export function packageSandbox(instance: Pick<PackageInstance, 'webApp'> | null): string {
  const base = 'allow-scripts allow-same-origin allow-downloads';
  return instance?.webApp === true
    ? `${base} allow-forms allow-modals allow-popups allow-popups-to-escape-sandbox`
    : base;
}
export function packagePermissions(instance: Pick<PackageInstance, 'webApp'> | null): string {
  return instance?.webApp === true ? 'clipboard-write' : '';
}
export function canSelectPackage(module: InstalledModule, version: PackageVersion): boolean {
  return version.compatible && !(module.selectedVersion === version.version && module.selectedDigest === version.digest);
}
export function safeRepositoryLink(value: string | null | undefined): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : undefined;
  } catch { return undefined; }
}

// ---------------------------------------------------------------------------
// Remote static plugin catalog & host update contracts
// ---------------------------------------------------------------------------

/** A zero interval allows manual checks only. Dispose both timers on each policy change. */
export function scheduleCatalogChecks(enabled: boolean, hours: number, check: () => void): () => void {
  if (!enabled || hours <= 0) return () => {};
  let active = true;
  const run = () => { if (active) check(); };
  let period: ReturnType<typeof setInterval> | undefined;
  const startup = setTimeout(() => {
    run();
    if (active) period = setInterval(run, hours * 3_600_000);
  }, 10_000);
  return () => {
    active = false;
    clearTimeout(startup);
    if (period !== undefined) clearInterval(period);
  };
}

export type RemoteSourceKind = 'catalog' | 'github-repo';

export interface RemotePluginSource {
  id: string;
  name: string;
  kind: RemoteSourceKind;
  url: string;
  enabled: boolean;
}

export interface CatalogAppAsset {
  kind: 'setup' | 'portable' | string;
  target: string;
  fileName: string;
  url: string;
  bytes: number;
  sha256: string;
}

export interface AppUpdateView {
  currentVersion: string;
  latestVersion: string;
  hasUpdate: boolean;
  dismissed: boolean;
  publishedAt: number;
  releaseUrl: string | null;
  changelog: string | null;
  assets: CatalogAppAsset[];
}

export interface CatalogVersionView {
  version: string;
  channel: 'stable' | 'beta' | string;
  publishedAt: number;
  hostApi: number;
  webApp: boolean;
  dataSchema: number;
  minHostVersion: string | null;
  target: string;
  fileName: string;
  bytes: number;
  hasSha256: boolean;
  sha256: string | null;
  releaseUrl: string | null;
  changelog: string | null;
  yanked: boolean;
  compatible: boolean;
  incompatibleReason: string | null;
  installed: boolean;
}

export interface CatalogModuleView {
  sourceId: string;
  sourceName: string;
  id: string;
  label: string;
  summary: string | null;
  author: string | null;
  category: string | null;
  homepage: string | null;
  repository: string | null;
  installedVersion: string | null;
  selectedVersion: string | null;
  installedOriginSourceId: string | null;
  sourceConflict: boolean;
  sourceConflictNote: string | null;
  recommendedVersion: string | null;
  status: 'installed' | 'update_available' | 'available' | 'incompatible' | 'source_conflict' | string;
  versions: CatalogVersionView[];
}

export interface SourceCatalogView {
  id: string;
  name: string;
  isOfficial: boolean;
  kind: RemoteSourceKind;
  url: string;
  enabled: boolean;
  title: string | null;
  description: string | null;
  fetchedAt: number | null;
  lastError: string | null;
  modules: CatalogModuleView[];
}

export interface RemoteUpdateSummary {
  sourceId: string;
  sourceName: string;
  isOfficial: boolean;
  moduleId: string;
  label: string;
  currentVersion: string;
  latestVersion: string;
  channel: string;
  bytes: number;
  hasSha256: boolean;
  changelog: string | null;
  releaseUrl: string | null;
  dismissed: boolean;
}

export interface CatalogCheckReport {
  checkedAt: number;
  remoteCheckEnabled: boolean;
  fromCache: boolean;
  appUpdate: AppUpdateView | null;
  sources: SourceCatalogView[];
  availableUpdates: RemoteUpdateSummary[];
}

export interface ProbeSourceResult {
  kind: RemoteSourceKind;
  normalizedUrl: string;
  suggestedName: string;
  title: string;
  moduleCount: number;
  hasAppInfo: boolean;
}

export interface DownloadProgressEvent {
  downloadId: string;
  targetKind: 'module' | 'app' | string;
  targetId: string;
  version: string;
  downloadedBytes: number;
  totalBytes: number | null;
  phase: 'downloading' | 'verifying' | 'installing' | 'done' | 'cancelled' | 'failed' | string;
}

export interface CatalogDownloadModuleResponse {
  catalog: PackageCatalog;
  receipt: PackageImport;
}

export interface AppAssetDownloadResult {
  version: string;
  kind: string;
  fileName: string;
  filePath: string;
  bytes: number;
  sha256: string;
}

export const CATALOG_CATEGORY_LABELS: Record<string, string> = {
  'ai-dev': 'AI 开发',
  media: '作品管理',
  companion: '桌面陪伴',
  'dev-tools': '开发工具',
  personal: '个人分享',
  general: '通用工具',
};

export function formatCatalogTimestamp(epochSecs: number | null | undefined): string {
  if (!epochSecs || !Number.isFinite(epochSecs)) return '尚未同步';
  return new Date(epochSecs * 1000).toLocaleString(undefined, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}
