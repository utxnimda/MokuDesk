/**
 * Deterministic, parameter-driven CLI for MokuDesk plugin lifecycle operations.
 * Designed so humans can run every step manually from any terminal AND AI Skills
 * can orchestrate workflows cleanly without duplicating business logic.
 *
 * Subcommands:
 *   list                                           List registered public modules & build status
 *   register --id <id> [--folder <snake>] [--source-path <rel>] [--backend <py>] [--profile <name>]
 *   bump     --id <id> (--type patch|minor|major | --version <x.y.z>)
 *   doctor   --id <id>                             Validate manifest, SDK contract & architecture boundaries
 *   build    --id <id>                             Build verified .ndpkg with isolated TEMP
 *   import   (--file <path.ndpkg> | --id <id> [--version <x.y.z>]) [--inbox <dir>]
 *   export   --id <id> [--version <x.y.z>] --out <dir>
 *   stage    --target app|module [--id <id>]       Stage clean release artifacts & SHA256SUMS
 */
import { createHash } from 'node:crypto';
import { copyFileSync, existsSync, lstatSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { basename, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { assertPublicModule, MODULE_BUILD_ALIASES, MODULE_DEFINITIONS, moduleSourceDirectory, readDistribution } from './distribution.mjs';
import { npm, root } from './environment.mjs';

const SEMVER_RE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;
const MODULE_ID_RE = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;

export function parseFlags(argv) {
  const flags = Object.create(null);
  const positionals = [];
  for (let i = 0; i < argv.length; i++) {
    const token = argv[i];
    if (token.startsWith('--')) {
      const eq = token.indexOf('=');
      if (eq > 2) {
        flags[token.slice(2, eq)] = token.slice(eq + 1);
      } else {
        const key = token.slice(2);
        const next = argv[i + 1];
        if (next !== undefined && !next.startsWith('--')) {
          flags[key] = next;
          i++;
        } else {
          flags[key] = true;
        }
      }
    } else {
      positionals.push(token);
    }
  }
  return { flags, positionals };
}

export function resolveModuleId(raw) {
  if (typeof raw !== 'string' || !raw.trim()) throw new Error('必须通过 --id 指定模块 ID。');
  const trimmed = raw.trim();
  return Object.hasOwn(MODULE_BUILD_ALIASES, trimmed) ? MODULE_BUILD_ALIASES[trimmed] : trimmed;
}

export function bumpSemver(current, kind) {
  const match = SEMVER_RE.exec(current);
  if (!match) throw new Error(`无效的语义版本：${current}`);
  let [major, minor, patch] = match.slice(1).map(Number);
  if (kind === 'major') { major++; minor = 0; patch = 0; }
  else if (kind === 'minor') { minor++; patch = 0; }
  else if (kind === 'patch') { patch++; }
  else throw new Error('bump 类型仅支持 patch、minor 或 major。');
  return `${major}.${minor}.${patch}`;
}

function sha256File(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

function isolatedEnv() {
  const tmpDir = join(root, '.cache', 'tmp');
  mkdirSync(tmpDir, { recursive: true });
  const env = { ...process.env, TEMP: tmpDir, TMP: tmpDir };
  delete env.CARGO_TARGET_DIR;
  return env;
}

function readModuleManifest(projectRoot, id) {
  const dir = moduleSourceDirectory(projectRoot, id);
  const path = join(dir, 'manifest.json');
  if (!existsSync(path)) throw new Error(`未找到模块 manifest.json：${path}`);
  return { dir, path, manifest: JSON.parse(readFileSync(path, 'utf8')) };
}

function defaultInboxDir() {
  const appData = process.env.APPDATA;
  if (!appData) throw new Error('未检测到 APPDATA 环境变量，请通过 --inbox 显式指定导入目录。');
  return join(appData, 'net.nimda.opendesk', 'module-packages', 'inbox');
}

function cmdList() {
  const distribution = readDistribution(root);
  const rows = distribution.publicModules.map((id) => {
    const { dir, manifest } = readModuleManifest(root, id);
    const ndpkg = join(root, 'dist', 'modules', id, manifest.version, `${id}-${manifest.version}.ndpkg`);
    const staged = join(root, 'dist', 'releases', 'modules', id, manifest.version, `${id}-${manifest.version}.ndpkg`);
    return {
      id,
      label: manifest.label,
      version: manifest.version,
      hostApi: manifest.hostApi,
      webApp: Boolean(manifest.webApp),
      standalone: Boolean(manifest.standalone),
      sourceDir: dir.replace(root + '\\', '').replace(root + '/', '').replaceAll('\\', '/'),
      built: existsSync(ndpkg),
      staged: existsSync(staged),
    };
  });
  console.log(JSON.stringify({ publicModules: rows }, null, 2));
}

function cmdBump(flags) {
  const distribution = readDistribution(root);
  const id = resolveModuleId(flags.id);
  assertPublicModule(distribution, id);
  const { path, manifest } = readModuleManifest(root, id);
  const nextVersion = flags.version
    ? (SEMVER_RE.test(flags.version) ? flags.version : (() => { throw new Error(`无效版本号：${flags.version}`); })())
    : bumpSemver(manifest.version, flags.type || 'patch');
  if (nextVersion === manifest.version) throw new Error(`新版本与当前版本相同：${nextVersion}`);
  const prevVersion = manifest.version;
  manifest.version = nextVersion;
  writeFileSync(path, JSON.stringify(manifest, null, 2) + '\n', 'utf8');
  console.log(JSON.stringify({ id, previousVersion: prevVersion, version: nextVersion, manifest: path }, null, 2));
}

function cmdRegister(flags) {
  const id = String(flags.id || '').trim();
  if (!MODULE_ID_RE.test(id) || id.length > 64) {
    throw new Error('模块 ID 必须是小写字母、数字和连字符（例如 my-tool）。');
  }
  const distJsonPath = join(root, 'config', 'distribution.json');
  const distJson = JSON.parse(readFileSync(distJsonPath, 'utf8'));
  const distMjsPath = join(root, 'scripts', 'distribution.mjs');
  let distMjs = readFileSync(distMjsPath, 'utf8');

  if (!Object.hasOwn(MODULE_DEFINITIONS, id)) {
    const folder = flags.folder ? String(flags.folder).trim() : id.replaceAll('-', '_');
    const sourcePath = flags['source-path'] ? String(flags['source-path']).trim().replaceAll('\\', '/') : '';
    const backend = flags.backend ? String(flags.backend).trim() : `apps.features.${folder}.backend.service`;
    const entryLine = sourcePath
      ? `  '${id}': Object.freeze({ sourcePath: '${sourcePath}', pythonPath: '${flags['python-path'] || ''}', backend: '${backend}', marker: '${id}', testFixture: false }),\n`
      : `  '${id}': Object.freeze({ folder: '${folder}', backend: '${backend}', marker: '${id}', testFixture: false }),\n`;
    const anchor = 'export const MODULE_DEFINITIONS = Object.freeze({\n';
    const pos = distMjs.indexOf(anchor);
    if (pos < 0) throw new Error('无法定位 scripts/distribution.mjs 中的 MODULE_DEFINITIONS。');
    distMjs = distMjs.slice(0, pos + anchor.length) + entryLine + distMjs.slice(pos + anchor.length);
    writeFileSync(distMjsPath, distMjs, 'utf8');
  }

  if (!distJson.publicModules.includes(id)) {
    distJson.publicModules.push(id);
    writeFileSync(distJsonPath, JSON.stringify(distJson, null, 2) + '\n', 'utf8');
  }

  if (flags.profile && typeof flags.profile === 'string') {
    const profilesPath = join(root, 'config', 'profiles.json');
    const profiles = JSON.parse(readFileSync(profilesPath, 'utf8'));
    const target = profiles.profiles?.[flags.profile];
    if (!target) throw new Error(`未知发行档位：${flags.profile}`);
    if (!target.modules.includes(id)) {
      target.modules.push(id);
      writeFileSync(profilesPath, JSON.stringify(profiles, null, 2) + '\n', 'utf8');
    }
  }
  console.log(JSON.stringify({ registered: id, publicModules: distJson.publicModules }, null, 2));
}

function cmdDoctor(flags) {
  const distribution = readDistribution(root);
  const id = resolveModuleId(flags.id);
  assertPublicModule(distribution, id);
  const { dir, manifest } = readModuleManifest(root, id);
  const issues = [];
  const mainTs = join(dir, 'frontend', 'main.ts');
  const styleCss = join(dir, 'frontend', 'style.css');
  if (!existsSync(join(dir, 'frontend', 'index.html'))) issues.push('缺少 frontend/index.html');
  if (!existsSync(mainTs)) issues.push('缺少 frontend/main.ts');
  else {
    const src = readFileSync(mainTs, 'utf8');
    if (!src.includes('createModuleBridge')) issues.push('frontend/main.ts 未调用 createModuleBridge()');
  }
  let usesLumenKit = false;
  for (const file of [mainTs, styleCss]) {
    if (existsSync(file) && readFileSync(file, 'utf8').includes('lumen-kit.css')) usesLumenKit = true;
  }
  const env = isolatedEnv();
  npm(['run', 'test:architecture'], { env });
  npm(['run', 'typecheck'], { env });
  console.log(JSON.stringify({
    id,
    version: manifest.version,
    hostApi: manifest.hostApi,
    webApp: Boolean(manifest.webApp),
    usesLumenKit,
    issues,
    ok: issues.length === 0,
  }, null, 2));
  if (issues.length) process.exitCode = 1;
}

function cmdBuild(flags) {
  const distribution = readDistribution(root);
  const id = resolveModuleId(flags.id);
  assertPublicModule(distribution, id);
  npm(['run', 'build:module', '--', id], { env: isolatedEnv() });
}

function resolvePackageFile(flags) {
  if (flags.file) {
    const file = resolve(String(flags.file));
    if (!existsSync(file) || !lstatSync(file).isFile() || !file.endsWith('.ndpkg')) {
      throw new Error(`未找到有效的 .ndpkg 文件：${file}`);
    }
    return file;
  }
  const distribution = readDistribution(root);
  const id = resolveModuleId(flags.id);
  assertPublicModule(distribution, id);
  const version = flags.version ? String(flags.version) : readModuleManifest(root, id).manifest.version;
  const file = join(root, 'dist', 'modules', id, version, `${id}-${version}.ndpkg`);
  if (!existsSync(file)) throw new Error(`尚未构建该版本包体：${file}。请先运行 npm run plugin:ops -- build --id ${id}`);
  return file;
}

function cmdImport(flags) {
  const src = resolvePackageFile(flags);
  const inbox = flags.inbox ? resolve(String(flags.inbox)) : defaultInboxDir();
  mkdirSync(inbox, { recursive: true });
  const dst = join(inbox, basename(src));
  const srcHash = sha256File(src);
  if (existsSync(dst)) {
    const existingHash = sha256File(dst);
    if (existingHash !== srcHash) {
      throw new Error(`目标 inbox 已存在同名不同摘要的包体：${dst}。请提升版本号后重新打包，避免冲突。`);
    }
    console.log(JSON.stringify({ status: 'already-present', file: dst, sha256: srcHash }, null, 2));
    return;
  }
  copyFileSync(src, dst);
  console.log(JSON.stringify({
    status: 'imported-to-inbox',
    file: dst,
    sha256: srcHash,
    nextStep: '切回 MokuDesk 或在「功能管理」点击「扫描更新」即可一键安装并切换。',
  }, null, 2));
}

function cmdExport(flags) {
  if (!flags.out || typeof flags.out !== 'string') throw new Error('必须通过 --out <目录> 指定导出目标目录。');
  const distribution = readDistribution(root);
  const id = resolveModuleId(flags.id);
  assertPublicModule(distribution, id);
  const { manifest } = readModuleManifest(root, id);
  const version = flags.version ? String(flags.version) : manifest.version;
  const srcDir = join(root, 'dist', 'modules', id, version);
  const ndpkgName = `${id}-${version}.ndpkg`;
  const ndpkgSrc = join(srcDir, ndpkgName);
  if (!existsSync(ndpkgSrc)) throw new Error(`未找到已构建产物：${ndpkgSrc}。请先运行 build。`);
  const outDir = resolve(flags.out);
  mkdirSync(outDir, { recursive: true });
  copyFileSync(ndpkgSrc, join(outDir, ndpkgName));
  const hash = sha256File(ndpkgSrc);
  if (existsSync(join(srcDir, 'manifest.json'))) {
    copyFileSync(join(srcDir, 'manifest.json'), join(outDir, 'manifest.json'));
  }
  writeFileSync(join(outDir, 'SHA256SUMS.txt'), `${hash}  ${ndpkgName}\n`, 'utf8');
  writeFileSync(
    join(outDir, 'README-IMPORT.txt'),
    [
      `${manifest.label} (${id}) v${version}`,
      '='.repeat(40),
      '导入方式（任选其一）：',
      `1. 打开 MokuDesk → 功能管理 → 点击「导入 .ndpkg」选择 ${ndpkgName}。`,
      `2. 将 ${ndpkgName} 复制到 %AppData%\\net.nimda.opendesk\\module-packages\\inbox\\，切回 MokuDesk 自动弹出安装与切换提示。`,
      '',
      `SHA-256: ${hash}`,
      '',
    ].join('\n'),
    'utf8',
  );
  console.log(JSON.stringify({ exported: join(outDir, ndpkgName), sha256: hash, outDir }, null, 2));
}

function cmdStage(flags) {
  const target = String(flags.target || '').trim();
  const env = isolatedEnv();
  if (target === 'app') {
    npm(['run', 'release:stage', '--', 'app'], { env });
    return;
  }
  if (target === 'module') {
    const id = resolveModuleId(flags.id);
    npm(['run', 'release:stage', '--', 'module', id], { env });
    return;
  }
  throw new Error('stage 需指定 --target app 或 --target module --id <module-id>。');
}

function printHelp() {
  console.log(`MokuDesk Plugin Lifecycle CLI (scripts/plugin-ops.mjs)

用法：
  npm run plugin:ops -- list
  npm run plugin:ops -- register --id <id> [--folder <snake>] [--source-path <path>] [--profile minimal|minimal-dsh|full]
  npm run plugin:ops -- bump     --id <id> (--type patch|minor|major | --version <x.y.z>)
  npm run plugin:ops -- doctor   --id <id>
  npm run plugin:ops -- build    --id <id>
  npm run plugin:ops -- import   (--id <id> [--version <x.y.z>] | --file <path.ndpkg>) [--inbox <dir>]
  npm run plugin:ops -- export   --id <id> [--version <x.y.z>] --out <dir>
  npm run plugin:ops -- stage    --target app | --target module --id <id>`);
}

function main() {
  const [command, ...rest] = process.argv.slice(2);
  if (!command || command === '--help' || command === '-h' || command === 'help') {
    printHelp();
    return;
  }
  const { flags } = parseFlags(rest);
  switch (command) {
    case 'list': cmdList(); break;
    case 'register': cmdRegister(flags); break;
    case 'bump': cmdBump(flags); break;
    case 'doctor': cmdDoctor(flags); break;
    case 'build': cmdBuild(flags); break;
    case 'import': cmdImport(flags); break;
    case 'export': cmdExport(flags); break;
    case 'stage': cmdStage(flags); break;
    default:
      throw new Error(`未知子命令：${command}。运行 --help 查看全部可用命令。`);
  }
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    main();
  } catch (error) {
    console.error('plugin-ops 执行失败：' + error.message);
    process.exitCode = 1;
  }
}
