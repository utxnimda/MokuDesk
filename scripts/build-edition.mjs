/** Build self-contained local edition bundles (minimal / minimal-dsh / full). Never commits or uploads. */
import { createHash } from 'node:crypto';
import { copyFileSync, existsSync, lstatSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { readGitIdentity } from './build-version.mjs';
import { assertPublicModule, moduleSourceDirectory, readDistribution } from './distribution.mjs';
import { npm, root } from './environment.mjs';
import { appInstallerPath, assertInventory, verifyAppBuild } from './release-artifacts.mjs';

const PROFILE_ID = /^[a-z][a-z0-9-]{0,40}$/;

export function validateProfiles(value, distribution) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || value.schemaVersion !== 1) {
    throw new Error('config/profiles.json must use schemaVersion 1.');
  }
  if (!value.profiles || typeof value.profiles !== 'object' || Array.isArray(value.profiles)) {
    throw new Error('config/profiles.json requires a profiles object.');
  }
  const names = Object.keys(value.profiles);
  if (!names.length || !names.includes(value.defaultProfile)) {
    throw new Error('config/profiles.json defaultProfile must match a defined profile.');
  }
  const result = {};
  for (const name of names) {
    if (!PROFILE_ID.test(name)) throw new Error(`Invalid profile name: ${name}`);
    const entry = value.profiles[name];
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)
      || typeof entry.label !== 'string' || !entry.label.trim()
      || typeof entry.description !== 'string' || !entry.description.trim()
      || !Array.isArray(entry.modules)
      || new Set(entry.modules).size !== entry.modules.length) {
      throw new Error(`Invalid profile definition for ${name}.`);
    }
    for (const id of entry.modules) {
      assertPublicModule(distribution, id);
    }
    result[name] = Object.freeze({
      id: name,
      label: entry.label.trim(),
      description: entry.description.trim(),
      modules: Object.freeze([...entry.modules]),
    });
  }
  return Object.freeze({ schemaVersion: 1, defaultProfile: value.defaultProfile, profiles: Object.freeze(result) });
}

export function readProfiles(projectRoot = root) {
  const distribution = readDistribution(projectRoot);
  const raw = JSON.parse(readFileSync(join(projectRoot, 'config/profiles.json'), 'utf8'));
  return validateProfiles(raw, distribution);
}

function sha256File(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

function parseArgs(argv) {
  let profile = '';
  let skipHost = false;
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--profile' && argv[i + 1]) { profile = argv[++i]; continue; }
    if (arg === '--skip-host') { skipHost = true; continue; }
    if (!arg.startsWith('-') && !profile) { profile = arg; continue; }
    throw new Error('Usage: node scripts/build-edition.mjs [--profile minimal|minimal-dsh|full] [--skip-host]');
  }
  return { profile, skipHost };
}

async function main() {
  const catalog = readProfiles(root);
  const { profile: requested, skipHost } = parseArgs(process.argv.slice(2));
  const profileName = requested || catalog.defaultProfile;
  const profile = catalog.profiles[profileName];
  if (!profile) {
    throw new Error(`Unknown edition profile '${profileName}'. Available: ${Object.keys(catalog.profiles).join(', ')}`);
  }

  const appVersion = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8')).version;
  const setupPath = appInstallerPath(appVersion);

  if (!skipHost || !existsSync(setupPath)) {
    console.log(`\n[edition:${profileName}] Building MokuDesk host v${appVersion}...`);
    npm(['run', 'build']);
  }
  // Validate before building any modules or replacing an existing edition.
  const receipt = await verifyAppBuild(appVersion);
  if (skipHost) console.log(`\n[edition:${profileName}] Verified MokuDesk host installer v${appVersion} (--skip-host).`);

  const builtModules = [];
  for (const moduleId of profile.modules) {
    console.log(`\n[edition:${profileName}] Building module ${moduleId}...`);
    npm(['run', 'build:module', '--', moduleId]);
    const manifestPath = join(moduleSourceDirectory(root, moduleId), 'manifest.json');
    const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
    const ndpkgPath = join(root, 'dist/modules', moduleId, manifest.version, `${moduleId}-${manifest.version}.ndpkg`);
    if (!existsSync(ndpkgPath)) {
      throw new Error(`Missing built module artifact: ${ndpkgPath}`);
    }
    builtModules.push({ id: moduleId, label: manifest.label, version: manifest.version, path: ndpkgPath, fileName: `${moduleId}-${manifest.version}.ndpkg` });
  }

  const outDir = resolve(root, 'dist/editions', profileName, appVersion);
  const pkgDir = join(outDir, 'packages');
  if (existsSync(outDir)) rmSync(outDir, { recursive: true, force: true });
  mkdirSync(pkgDir, { recursive: true });

  const setupName = `MokuDesk_${appVersion}_x64-setup.exe`;
  copyFileSync(setupPath, join(outDir, setupName));
  const records = [
    { file: setupName, bytes: lstatSync(join(outDir, setupName)).size, sha256: sha256File(join(outDir, setupName)) },
  ];
  assertInventory(records, [receipt.installer]);

  const moduleEntries = [];
  for (const mod of builtModules) {
    const target = join(pkgDir, mod.fileName);
    copyFileSync(mod.path, target);
    const sha256 = sha256File(target);
    const bytes = lstatSync(target).size;
    records.push({ file: `packages/${mod.fileName}`, bytes, sha256 });
    moduleEntries.push({ id: mod.id, label: mod.label, version: mod.version, file: `packages/${mod.fileName}`, bytes, sha256 });
  }

  const installGuide = [
    `${profile.label} (MokuDesk v${appVersion})`,
    '='.repeat(48),
    profile.description,
    '',
    '安装步骤：',
    `1. 双击运行 ${setupName} 安装 MokuDesk 桌面端。`,
    '2. 打开 MokuDesk → 进入「设置 → 包体与更新」→ 点击「添加扫描目录」选择本目录下的 packages 文件夹（或将 packages/*.ndpkg 复制到 %AppData%\\net.nimda.opendesk\\module-packages\\inbox）。',
    '3. 点击「立即扫描更新」，在弹窗中一键安装并切换到全部包含的模块：',
    ...moduleEntries.map((m) => `   - ${m.label} (${m.id}) v${m.version}`),
    '',
  ].join('\n');
  writeFileSync(join(outDir, 'README-INSTALL.txt'), installGuide, 'utf8');

  const manifest = {
    schemaVersion: 1,
    profile: profileName,
    label: profile.label,
    description: profile.description,
    hostVersion: appVersion,
    source: readGitIdentity(root),
    installer: records[0],
    modules: moduleEntries,
  };
  writeFileSync(join(outDir, 'edition-manifest.json'), JSON.stringify(manifest, null, 2) + '\n', 'utf8');
  records.push({ file: 'edition-manifest.json', bytes: lstatSync(join(outDir, 'edition-manifest.json')).size, sha256: sha256File(join(outDir, 'edition-manifest.json')) });
  records.push({ file: 'README-INSTALL.txt', bytes: lstatSync(join(outDir, 'README-INSTALL.txt')).size, sha256: sha256File(join(outDir, 'README-INSTALL.txt')) });
  writeFileSync(join(outDir, 'SHA256SUMS.txt'), records.map((r) => `${r.sha256}  ${r.file}`).join('\n') + '\n', 'utf8');

  console.log(`\nEdition '${profileName}' ready at: ${outDir}`);
  console.log(JSON.stringify({ profile: profileName, hostVersion: appVersion, modules: moduleEntries.map((m) => `${m.id}@${m.version}`) }, null, 2));
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  await main();
}
