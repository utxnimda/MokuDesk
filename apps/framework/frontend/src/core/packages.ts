export interface PackageVersion {
  version: string;
  digest: string;
  source: 'bundled' | 'imported';
  compatible: boolean;
  webApp?: boolean;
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
