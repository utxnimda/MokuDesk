/**
 * Official & personal static plugin catalog generator and strict schema v1 validator.
 * Aggregates published GitHub Releases (app + publicModules allowlist) into catalog.json
 * without downloading binary archives (only tiny JSON/SHA256SUMS metadata sidecars).
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readDistribution } from './distribution.mjs';

export const DEFAULT_OFFICIAL_REPO = 'utxnimda/MokuDesk';
export const DEFAULT_OFFICIAL_CATALOG_URL = 'https://utxnimda.github.io/MokuDesk/catalog.json';

const SEMVER_RE = /^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$/;
const SHA256_RE = /^[a-f0-9]{64}$/;
const MODULE_ID_RE = /^(?=.{1,64}$)(?!(?:con|prn|aux|nul|com[1-9]|lpt[1-9])$)[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;
const PACKAGE_VERSION_RE = /^(?:0|[1-9]\d{0,8})(?:\.(?:0|[1-9]\d{0,8})){2}$/;
const APP_TAG_RE = /^v((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?)$/;
const MODULE_TAG_RE = /^modules\/([a-z][a-z0-9-]*)\/v((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?)$/;

export const OFFICIAL_MODULE_METADATA = Object.freeze({
  't3-code': Object.freeze({
    summary: '开源多 Coding Agent 控制面，支持本地源码仓一键编译、全量 CLI 探测、宿主主题融合与跨页签 MCP 桥接。',
    category: 'ai-dev',
    author: 'MokuDesk',
    homepage: 'https://github.com/utxnimda/MokuDesk/blob/main/docs/t3-code.md',
  }),
  'deepseek-harness': Object.freeze({
    summary: '本地托管并反向代理 DeepSeek Harness（DSH），提供宿主风格融合、独立窗口与跨页签 MCP 协同。',
    category: 'ai-dev',
    author: 'MokuDesk',
    homepage: 'https://github.com/utxnimda/MokuDesk/blob/main/docs/deepseek-harness.md',
  }),
  'nimda-workspace': Object.freeze({
    summary: '本地作品资料与媒体归档管理器，支持多版本收录、查重核对与 AI 工作流协同。',
    category: 'media',
    author: 'MokuDesk',
    homepage: 'https://github.com/utxnimda/MokuDesk/blob/main/docs/media-manager.md',
  }),
  'virtual-partner': Object.freeze({
    summary: '支持记忆体系、日常聊天、外出见闻与桌面智能陪伴联动的虚拟伙伴页签。',
    category: 'companion',
    author: 'MokuDesk',
    homepage: 'https://github.com/utxnimda/MokuDesk/blob/main/docs/virtual-partner.md',
  }),
  'companion-studio': Object.freeze({
    summary: '桌面宠物资源工坊，支持参考图/视频扣像、透明循环动效导出与自定义桌宠管理。',
    category: 'companion',
    author: 'MokuDesk',
    homepage: 'https://github.com/utxnimda/MokuDesk/blob/main/docs/companion-assets.md',
  }),
  'ue-launcher': Object.freeze({
    summary: 'Unreal Engine 工程与 Perforce 工作区启动器，支持版本发现、流映射核对与一键拉起。',
    category: 'dev-tools',
    author: 'MokuDesk',
    homepage: 'https://github.com/utxnimda/MokuDesk/blob/main/plugins/ue-launcher/README.md',
  }),
  'game-assets': Object.freeze({
    summary: '浏览本地游戏资源，预览模型材质与贴图，自动关联并切换播放 FBX、Unity .anim 和 ActorX 动作。',
    category: 'dev-tools',
    author: 'MokuDesk',
    homepage: 'https://github.com/utxnimda/MokuDesk/blob/main/docs/game-assets.md',
  }),
});

export function parseSemverParts(version) {
  if (typeof version !== 'string') return null;
  const [core, pre = ''] = version.split('-', 2);
  const parts = core.split('.');
  if (parts.length !== 3) return null;
  const nums = parts.map((p) => (/^(?:0|[1-9]\d{0,8})$/.test(p) ? Number(p) : Number.NaN));
  if (!nums.every(Number.isFinite)) return null;
  return { major: nums[0], minor: nums[1], patch: nums[2], pre };
}

export function compareSemverDesc(a, b) {
  const pa = parseSemverParts(a);
  const pb = parseSemverParts(b);
  if (!pa || !pb) return String(b).localeCompare(String(a));
  if (pb.major !== pa.major) return pb.major - pa.major;
  if (pb.minor !== pa.minor) return pb.minor - pa.minor;
  if (pb.patch !== pa.patch) return pb.patch - pa.patch;
  // Stable releases sort ahead of prereleases of the same core version
  if (!pa.pre && pb.pre) return -1;
  if (pa.pre && !pb.pre) return 1;
  return pb.pre.localeCompare(pa.pre);
}

export function parseSha256Sums(text) {
  const map = new Map();
  if (typeof text !== 'string') return map;
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    const match = /^([a-fA-F0-9]{64})\s+\*?(.+)$/.exec(line);
    if (!match) continue;
    map.set(match[2].trim(), match[1].toLowerCase());
  }
  return map;
}

export function summarizeReleaseBody(body, maxLength = 420) {
  if (typeof body !== 'string') return '';
  const cleaned = body
    .replace(/\r\n/g, '\n')
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith('![') && !/^https?:\/\/\S+$/.test(line))
    .join('\n')
    .trim();
  if (cleaned.length <= maxLength) return cleaned;
  return `${cleaned.slice(0, maxLength - 1).trimEnd()}…`;
}

function isSafeCatalogUrl(raw) {
  if (typeof raw !== 'string' || !raw.trim() || raw.length > 2048) return false;
  try {
    const url = new URL(raw);
    if (url.username || url.password || url.hash) return false;
    if (url.protocol === 'https:') return true;
    if (url.protocol === 'http:' && ['127.0.0.1', 'localhost', '::1'].includes(url.hostname)) return true;
    return false;
  } catch {
    return false;
  }
}

export function validateCatalog(doc) {
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
    throw new Error('Catalog root must be a JSON object.');
  }
  if (doc.schemaVersion !== 1) {
    throw new Error(`Unsupported catalog schemaVersion: ${String(doc.schemaVersion)}`);
  }
  if (typeof doc.catalogId !== 'string' || !/^[a-z0-9][a-z0-9._-]{0,63}$/i.test(doc.catalogId)) {
    throw new Error('Catalog requires a valid catalogId.');
  }
  if (typeof doc.title !== 'string' || !doc.title.trim()) {
    throw new Error('Catalog requires a non-empty title.');
  }
  if (!Number.isInteger(doc.generatedAt) || doc.generatedAt < 0) {
    throw new Error('Catalog generatedAt must be a non-negative Unix timestamp in seconds.');
  }
  if (doc.app !== undefined && doc.app !== null) {
    if (typeof doc.app !== 'object' || Array.isArray(doc.app)) throw new Error('Catalog app must be an object.');
    if (typeof doc.app.latest !== 'string' || !SEMVER_RE.test(doc.app.latest)) {
      throw new Error(`Invalid app.latest version: ${String(doc.app.latest)}`);
    }
    if (!Number.isInteger(doc.app.publishedAt) || doc.app.publishedAt < 0) {
      throw new Error('app.publishedAt must be a non-negative Unix timestamp.');
    }
    if (doc.app.releaseUrl && !isSafeCatalogUrl(doc.app.releaseUrl)) {
      throw new Error(`Invalid app.releaseUrl: ${String(doc.app.releaseUrl)}`);
    }
    if (!Array.isArray(doc.app.assets)) throw new Error('app.assets must be an array.');
    for (const asset of doc.app.assets) {
      if (!asset || typeof asset !== 'object') throw new Error('Invalid app asset entry.');
      if (!['setup', 'portable'].includes(asset.kind)) throw new Error(`Invalid app asset kind: ${String(asset.kind)}`);
      if (typeof asset.target !== 'string' || !asset.target.trim()) throw new Error('Invalid app asset target.');
      if (typeof asset.fileName !== 'string' || !asset.fileName.trim()) throw new Error('Invalid app asset fileName.');
      if (!isSafeCatalogUrl(asset.url)) throw new Error(`Invalid app asset url: ${String(asset.url)}`);
      if (!Number.isInteger(asset.bytes) || asset.bytes <= 0) throw new Error('Invalid app asset bytes.');
      if (typeof asset.sha256 !== 'string' || !SHA256_RE.test(asset.sha256)) {
        throw new Error(`Invalid app asset sha256 for ${asset.fileName}`);
      }
    }
  }
  if (!Array.isArray(doc.modules)) {
    throw new Error('Catalog modules must be an array.');
  }
  const seenModules = new Set();
  for (const mod of doc.modules) {
    if (!mod || typeof mod !== 'object' || Array.isArray(mod)) throw new Error('Invalid module entry.');
    if (typeof mod.id !== 'string' || !MODULE_ID_RE.test(mod.id)) {
      throw new Error(`Invalid module id: ${String(mod.id)}`);
    }
    if (seenModules.has(mod.id)) throw new Error(`Duplicate module id in catalog: ${mod.id}`);
    seenModules.add(mod.id);
    if (typeof mod.label !== 'string' || !mod.label.trim()) throw new Error(`Module ${mod.id} requires label.`);
    if (mod.homepage && !isSafeCatalogUrl(mod.homepage)) throw new Error(`Invalid homepage for ${mod.id}`);
    if (mod.repository && !isSafeCatalogUrl(mod.repository)) throw new Error(`Invalid repository for ${mod.id}`);
    if (!Array.isArray(mod.versions) || mod.versions.length === 0) {
      throw new Error(`Module ${mod.id} must list at least one version.`);
    }
    const seenVersions = new Set();
    for (const ver of mod.versions) {
      if (!ver || typeof ver !== 'object' || Array.isArray(ver)) throw new Error(`Invalid version entry for ${mod.id}`);
      if (typeof ver.version !== 'string' || !PACKAGE_VERSION_RE.test(ver.version)) {
        throw new Error(`Invalid version ${String(ver.version)} for ${mod.id}`);
      }
      if (seenVersions.has(ver.version)) throw new Error(`Duplicate version ${ver.version} for ${mod.id}`);
      seenVersions.add(ver.version);
      if (!['stable', 'beta'].includes(ver.channel)) throw new Error(`Invalid channel for ${mod.id}@${ver.version}`);
      if (!Number.isInteger(ver.publishedAt) || ver.publishedAt < 0) {
        throw new Error(`Invalid publishedAt for ${mod.id}@${ver.version}`);
      }
      if (!Number.isInteger(ver.hostApi) || ver.hostApi < 1) {
        throw new Error(`Invalid hostApi for ${mod.id}@${ver.version}`);
      }
      if (!Number.isInteger(ver.dataSchema) || ver.dataSchema < 1) {
        throw new Error(`Invalid dataSchema for ${mod.id}@${ver.version}`);
      }
      if (typeof ver.target !== 'string' || !ver.target.trim()) {
        throw new Error(`Invalid target for ${mod.id}@${ver.version}`);
      }
      if (ver.minHostVersion && (typeof ver.minHostVersion !== 'string' || !SEMVER_RE.test(ver.minHostVersion))) {
        throw new Error(`Invalid minHostVersion for ${mod.id}@${ver.version}`);
      }
      if (typeof ver.fileName !== 'string' || !ver.fileName.endsWith('.ndpkg')) {
        throw new Error(`Invalid fileName for ${mod.id}@${ver.version}`);
      }
      if (!isSafeCatalogUrl(ver.downloadUrl)) {
        throw new Error(`Invalid downloadUrl for ${mod.id}@${ver.version}`);
      }
      if (!Number.isInteger(ver.bytes) || ver.bytes <= 0 || ver.bytes > 128 * 1024 * 1024) {
        throw new Error(`Invalid bytes for ${mod.id}@${ver.version}`);
      }
      if (typeof ver.sha256 !== 'string' || !SHA256_RE.test(ver.sha256)) {
        throw new Error(`Invalid sha256 for ${mod.id}@${ver.version}`);
      }
      if (ver.releaseUrl && !isSafeCatalogUrl(ver.releaseUrl)) {
        throw new Error(`Invalid releaseUrl for ${mod.id}@${ver.version}`);
      }
    }
  }
  return doc;
}

/**
 * Pure builder from normalized GitHub release records + downloaded sidecars.
 * Each item in `releases` may carry optional pre-fetched `sidecars`:
 *   { manifest?: object, releaseManifest?: object, sha256Sums?: string }
 */
export function buildCatalogFromReleases({
  repo = DEFAULT_OFFICIAL_REPO,
  catalogId = 'mokudesk-official',
  title = 'MokuDesk 官方插件库',
  description = '主仓库自动发布的 MokuDesk 宿主与公开页签插件',
  releases = [],
  publicModules,
  moduleMetadata = OFFICIAL_MODULE_METADATA,
  generatedAt = Math.floor(Date.now() / 1000),
}) {
  const allowedModules = publicModules ? new Set(publicModules) : null;
  const appCandidates = [];
  const moduleGroups = new Map();

  for (const rel of releases) {
    if (!rel || rel.draft) continue;
    const tag = String(rel.tag_name ?? '').trim();
    const assets = Array.isArray(rel.assets) ? rel.assets : [];
    const sidecars = rel.sidecars ?? {};
    const shaMap = new Map();
    if (typeof sidecars.sha256Sums === 'string') {
      for (const [k, v] of parseSha256Sums(sidecars.sha256Sums)) shaMap.set(k, v);
    }
    if (Array.isArray(sidecars.releaseManifest?.artifacts)) {
      for (const art of sidecars.releaseManifest.artifacts) {
        if (typeof art?.file === 'string' && typeof art?.sha256 === 'string' && SHA256_RE.test(art.sha256)) {
          shaMap.set(art.file, art.sha256.toLowerCase());
        }
      }
    }
    const publishedMs = Date.parse(rel.published_at || rel.created_at || '');
    const publishedAt = Number.isFinite(publishedMs) ? Math.floor(publishedMs / 1000) : generatedAt;
    const releaseUrl = typeof rel.html_url === 'string' && isSafeCatalogUrl(rel.html_url) ? rel.html_url : undefined;
    const changelog = summarizeReleaseBody(rel.body);

    const appMatch = APP_TAG_RE.exec(tag);
    if (appMatch && !rel.prerelease) {
      const version = appMatch[1];
      const resolvedAssets = [];
      for (const asset of assets) {
        const name = String(asset.name ?? '');
        const url = String(asset.browser_download_url ?? '');
        const bytes = Number(asset.size ?? 0);
        const sha256 = shaMap.get(name);
        if (!sha256 || !isSafeCatalogUrl(url) || !Number.isInteger(bytes) || bytes <= 0) continue;
        if (/^MokuDesk_.*_x64-setup\.exe$/i.test(name)) {
          resolvedAssets.push({ kind: 'setup', target: 'windows-x64', fileName: name, url, bytes, sha256 });
        } else if (/^MokuDesk_.*_windows-x64_portable\.zip$/i.test(name)) {
          resolvedAssets.push({ kind: 'portable', target: 'windows-x64', fileName: name, url, bytes, sha256 });
        }
      }
      if (resolvedAssets.length > 0) {
        appCandidates.push({
          version,
          publishedAt,
          releaseUrl,
          changelog,
          assets: resolvedAssets.sort((a, b) => a.kind.localeCompare(b.kind)),
        });
      }
      continue;
    }

    const modMatch = MODULE_TAG_RE.exec(tag);
    if (modMatch) {
      const [, moduleId, version] = modMatch;
      if (!MODULE_ID_RE.test(moduleId) || !PACKAGE_VERSION_RE.test(version)) continue;
      if (allowedModules && !allowedModules.has(moduleId)) continue;
      const expectedName = `${moduleId}-${version}.ndpkg`;
      const pkgAsset =
        assets.find((a) => a.name === expectedName) ??
        assets.find((a) => typeof a.name === 'string' && a.name.endsWith('.ndpkg'));
      if (!pkgAsset) continue;
      const fileName = String(pkgAsset.name);
      const downloadUrl = String(pkgAsset.browser_download_url ?? '');
      const bytes = Number(pkgAsset.size ?? 0);
      const sha256 = shaMap.get(fileName);
      if (!sha256 || !isSafeCatalogUrl(downloadUrl) || !Number.isInteger(bytes) || bytes <= 0) continue;

      const manifest = sidecars.manifest && typeof sidecars.manifest === 'object' ? sidecars.manifest : null;
      if (manifest && (manifest.id !== moduleId || manifest.version !== version)) {
        continue;
      }
      const label =
        (typeof manifest?.label === 'string' && manifest.label.trim()) ||
        moduleId;
      const hostApi = Number.isInteger(manifest?.hostApi) && manifest.hostApi >= 1 ? manifest.hostApi : 1;
      const webApp = manifest?.webApp === true;
      const dataSchema = Number.isInteger(manifest?.dataSchema) && manifest.dataSchema >= 1 ? manifest.dataSchema : 1;
      const target =
        (typeof manifest?.target === 'string' && manifest.target.trim()) || 'windows-x64';
      const channel = rel.prerelease ? 'beta' : 'stable';

      if (!moduleGroups.has(moduleId)) {
        moduleGroups.set(moduleId, { id: moduleId, label, versions: [] });
      }
      const group = moduleGroups.get(moduleId);
      if (!group.versions.some((v) => v.version === version)) {
        group.versions.push({
          version,
          channel,
          publishedAt,
          hostApi,
          webApp,
          dataSchema,
          target,
          fileName,
          downloadUrl,
          bytes,
          sha256,
          ...(releaseUrl ? { releaseUrl } : {}),
          ...(changelog ? { changelog } : {}),
          yanked: false,
          _label: label,
          _repository:
            typeof manifest?.source?.repository === 'string' && isSafeCatalogUrl(manifest.source.repository)
              ? manifest.source.repository
              : undefined,
        });
      }
    }
  }

  appCandidates.sort((a, b) => compareSemverDesc(a.version, b.version));
  const latestApp = appCandidates[0]
    ? {
        latest: appCandidates[0].version,
        publishedAt: appCandidates[0].publishedAt,
        ...(appCandidates[0].releaseUrl ? { releaseUrl: appCandidates[0].releaseUrl } : {}),
        ...(appCandidates[0].changelog ? { changelog: appCandidates[0].changelog } : {}),
        assets: appCandidates[0].assets,
      }
    : null;

  const order = publicModules ? [...publicModules] : [...moduleGroups.keys()].sort();
  const modules = [];
  for (const id of order) {
    const group = moduleGroups.get(id);
    if (!group || group.versions.length === 0) continue;
    group.versions.sort((a, b) => compareSemverDesc(a.version, b.version));
    const latestVer = group.versions[0];
    const meta = moduleMetadata?.[id] ?? {};
    const repository =
      latestVer._repository ??
      (repo ? `https://github.com/${repo}` : undefined);
    const cleanedVersions = group.versions.map(({ _label, _repository, ...rest }) => rest);
    modules.push({
      id,
      label: latestVer._label || group.label || id,
      summary: meta.summary ?? `${latestVer._label || id} 模块`,
      author: meta.author ?? 'MokuDesk',
      category: meta.category ?? 'general',
      ...(meta.homepage ? { homepage: meta.homepage } : {}),
      ...(repository && isSafeCatalogUrl(repository) ? { repository } : {}),
      versions: cleanedVersions,
    });
  }

  const catalog = {
    schemaVersion: 1,
    catalogId,
    title,
    description,
    generatedAt,
    ...(latestApp ? { app: latestApp } : {}),
    modules,
  };
  return validateCatalog(catalog);
}

export function renderCatalogLandingHtml(catalog, repo = DEFAULT_OFFICIAL_REPO) {
  const esc = (s) =>
    String(s ?? '')
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;');
  const updated = new Date(catalog.generatedAt * 1000).toISOString();
  const rows = catalog.modules
    .map((m) => {
      const latest = m.versions.find((v) => v.channel === 'stable' && !v.yanked) ?? m.versions[0];
      return `<tr><td><strong>${esc(m.label)}</strong><br><code>${esc(m.id)}</code></td><td><code>v${esc(latest.version)}</code></td><td><code>hostApi: ${latest.hostApi}</code></td><td>${esc(m.summary)}</td><td><a href="${esc(latest.downloadUrl)}">.ndpkg</a></td></tr>`;
    })
    .join('\n');
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(catalog.title)}</title>
<style>
  body { font-family: system-ui, -apple-system, Segoe UI, sans-serif; max-width: 960px; margin: 40px auto; padding: 0 20px; background: #141926; color: #e8eef8; line-height: 1.6; }
  a { color: #7cc4ff; }
  code { background: rgba(255,255,255,.08); padding: 2px 6px; border-radius: 4px; font-size: .9em; }
  .card { background: rgba(255,255,255,.05); border: 1px solid rgba(255,255,255,.12); border-radius: 12px; padding: 18px 20px; margin: 18px 0; }
  table { width: 100%; border-collapse: collapse; margin-top: 10px; }
  th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid rgba(255,255,255,.1); vertical-align: top; }
  th { color: #9fb0ca; font-weight: 600; font-size: .88rem; }
</style>
</head>
<body>
  <h1>${esc(catalog.title)}</h1>
  <p>${esc(catalog.description)}</p>
  <div class="card">
    <div><strong>静态索引地址：</strong><a href="./catalog.json"><code>catalog.json</code></a></div>
    <div><strong>最新宿主版本：</strong>${catalog.app ? `<code>v${esc(catalog.app.latest)}</code> · <a href="${esc(catalog.app.releaseUrl ?? `https://github.com/${repo}/releases`)}">Release 说明</a>` : '暂无'}</div>
    <div><strong>索引生成时间：</strong><code>${esc(updated)}</code> · <a href="https://github.com/${esc(repo)}">GitHub 源码仓</a></div>
  </div>
  <div class="card">
    <h2>公开插件模块 (${catalog.modules.length})</h2>
    <table>
      <thead><tr><th>模块</th><th>最新版本</th><th>契约</th><th>说明</th><th>下载</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
  </div>
</body>
</html>
`;
}

async function fetchJson(url, headers) {
  const res = await fetch(url, { headers, redirect: 'follow' });
  if (!res.ok) throw new Error(`HTTP ${res.status} fetching ${url}`);
  return res.json();
}

async function fetchText(url, headers) {
  const res = await fetch(url, { headers, redirect: 'follow' });
  if (!res.ok) throw new Error(`HTTP ${res.status} fetching ${url}`);
  return res.text();
}

export async function fetchGitHubReleases(repo, token = '') {
  const headers = {
    Accept: 'application/vnd.github+json',
    'User-Agent': 'MokuDesk-Catalog-Generator/1',
    'X-GitHub-Api-Version': '2022-11-28',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
  const all = [];
  for (let page = 1; page <= 10; page++) {
    const url = `https://api.github.com/repos/${repo}/releases?per_page=100&page=${page}`;
    const chunk = await fetchJson(url, headers);
    if (!Array.isArray(chunk) || chunk.length === 0) break;
    all.push(...chunk);
    if (chunk.length < 100) break;
  }

  // Enrich matching app/module releases with bounded concurrency (6) so CI finishes quickly.
  const candidates = all.filter((rel) => {
    if (rel.draft) return false;
    const tag = String(rel.tag_name ?? '');
    return APP_TAG_RE.test(tag) || MODULE_TAG_RE.test(tag);
  });
  const assetHeaders = {
    'User-Agent': 'MokuDesk-Catalog-Generator/1',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
  const enriched = new Array(candidates.length);
  let cursor = 0;
  const workerCount = Math.min(6, Math.max(1, candidates.length));
  await Promise.all(
    Array.from({ length: workerCount }, async () => {
      while (true) {
        const idx = cursor++;
        if (idx >= candidates.length) break;
        const rel = candidates[idx];
        const tag = String(rel.tag_name ?? '');
        const assets = Array.isArray(rel.assets) ? rel.assets : [];
        const fetchSidecar = async (name, parser) => {
          const found = assets.find((a) => a.name === name && Number(a.size ?? 0) > 0 && Number(a.size ?? 0) <= 512 * 1024);
          if (!found?.browser_download_url) return undefined;
          try {
            const text = await fetchText(found.browser_download_url, assetHeaders);
            return parser(text);
          } catch {
            return undefined;
          }
        };
        const [sha256Sums, releaseManifest, manifest] = await Promise.all([
          fetchSidecar('SHA256SUMS.txt', (t) => t),
          fetchSidecar('release-manifest.json', (t) => JSON.parse(t)),
          MODULE_TAG_RE.test(tag) ? fetchSidecar('manifest.json', (t) => JSON.parse(t)) : Promise.resolve(undefined),
        ]);
        enriched[idx] = { ...rel, sidecars: { sha256Sums, releaseManifest, manifest } };
      }
    }),
  );
  return enriched;
}

function parseCliArgs(argv) {
  const [command = 'build', ...rest] = argv;
  const opts = {};
  const positional = [];
  for (let i = 0; i < rest.length; i++) {
    const arg = rest[i];
    if (arg.startsWith('--')) {
      const key = arg.slice(2);
      const next = rest[i + 1];
      if (!next || next.startsWith('--')) opts[key] = true;
      else {
        opts[key] = next;
        i++;
      }
    } else {
      positional.push(arg);
    }
  }
  return { command, opts, positional };
}

async function runCli() {
  const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
  const { command, opts, positional } = parseCliArgs(process.argv.slice(2));

  if (command === 'verify') {
    const target = positional[0] ?? opts.file;
    if (!target || !existsSync(target)) {
      throw new Error('Usage: node scripts/catalog.mjs verify <catalog.json>');
    }
    const parsed = JSON.parse(readFileSync(target, 'utf8'));
    validateCatalog(parsed);
    console.log(
      JSON.stringify(
        {
          status: 'valid',
          catalogId: parsed.catalogId,
          appLatest: parsed.app?.latest ?? null,
          modules: parsed.modules.map((m) => ({
            id: m.id,
            latest: m.versions[0]?.version,
            versions: m.versions.length,
          })),
        },
        null,
        2,
      ),
    );
    return;
  }

  if (command === 'build') {
    const repo = typeof opts.repo === 'string' ? opts.repo : DEFAULT_OFFICIAL_REPO;
    const outPath = resolve(projectRoot, typeof opts.out === 'string' ? opts.out : join('.cache', 'catalog-site', 'catalog.json'));
    const htmlPath = opts.html ? resolve(projectRoot, String(opts.html)) : null;
    const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN || '';
    const distribution = readDistribution(projectRoot);
    const releases = await fetchGitHubReleases(repo, token);
    const catalog = buildCatalogFromReleases({
      repo,
      releases,
      publicModules: distribution.publicModules,
    });
    mkdirSync(dirname(outPath), { recursive: true });
    writeFileSync(outPath, `${JSON.stringify(catalog, null, 2)}\n`, 'utf8');
    if (htmlPath) {
      mkdirSync(dirname(htmlPath), { recursive: true });
      writeFileSync(htmlPath, renderCatalogLandingHtml(catalog, repo), 'utf8');
    }
    console.log(
      JSON.stringify(
        {
          status: 'built',
          outPath,
          htmlPath,
          appLatest: catalog.app?.latest ?? null,
          moduleCount: catalog.modules.length,
          modules: catalog.modules.map((m) => `${m.id}@${m.versions[0]?.version}`),
        },
        null,
        2,
      ),
    );
    return;
  }

  throw new Error(`Unknown catalog command: ${command}. Expected build or verify.`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  runCli().catch((error) => {
    console.error(error?.stack || String(error));
    process.exitCode = 1;
  });
}
