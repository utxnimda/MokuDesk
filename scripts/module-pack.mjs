/** Build local, immutable-content .ndpkg artifacts. Never creates Git tags or publishes. */
import { createHash, randomUUID } from 'node:crypto';
import { cpSync, existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, realpathSync, writeFileSync } from 'node:fs';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';
import { readGitIdentity } from './build-version.mjs';
import { localConfig, pythonExecutable, root, run, worker } from './environment.mjs';
import { MODULE_DEFINITIONS as definitions, assertBundleDirectory, assertOutputDirectory, assertUnlinkedPath, moduleSourceDirectory, parseModulePackArgs, readDistribution, sha256, writeImmutableFiles } from './distribution.mjs';

function underRoot(...parts) {
  const path = resolve(root, ...parts);
  const suffix = relative(root, path);
  if (!suffix || suffix === '..' || suffix.startsWith('..' + sep) || isAbsolute(suffix)) throw new Error('Build output must stay inside the project root.');
  let cursor = root;
  for (const segment of suffix.split(sep)) {
    cursor = join(cursor, segment);
    const entry = lstatSync(cursor, { throwIfNoEntry: false });
    if (entry?.isSymbolicLink()) throw new Error('Refusing to use a linked build path: ' + cursor);
  }
  return path;
}

const windowsDevice = /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])$/i;

export function validateManifest(manifest, { allowIncompatibleFixture = false } = {}) {
  const keys = [
    'schemaVersion', 'id', 'label', 'version', 'hostApi', 'target', 'frontend', 'worker', 'methods', 'dataSchema', 'source',
    ...(Object.hasOwn(manifest ?? {}, 'webApp') ? ['webApp'] : []),
    ...(Object.hasOwn(manifest ?? {}, 'standalone') ? ['standalone'] : []),
    ...(Object.hasOwn(manifest ?? {}, 'mobile') ? ['mobile'] : []),
  ].sort();
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest) || Object.keys(manifest).sort().join('|') !== keys.join('|')) throw new Error('Unexpected module manifest fields.');
  if (manifest.schemaVersion !== 1 || typeof manifest.id !== 'string' || manifest.id.length > 64
    || !/^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/.test(manifest.id) || windowsDevice.test(manifest.id)
    || typeof manifest.label !== 'string' || !manifest.label.trim() || manifest.label.length > 100
    || Buffer.byteLength(manifest.label) > 160) throw new Error('Invalid module identity.');
  if (typeof manifest.version !== 'string' || !/^(?:0|[1-9]\d{0,8})(?:\.(?:0|[1-9]\d{0,8})){2}$/.test(manifest.version)) throw new Error('Module version must be a three-part semantic version.');
  if ((!allowIncompatibleFixture || manifest.hostApi !== 99) && ![1, 2].includes(manifest.hostApi) || manifest.target !== 'windows-x64' || manifest.frontend !== 'frontend/index.html' || ![null, 'worker/module-worker.exe'].includes(manifest.worker)) throw new Error('Unsupported package entry contract.');
  if ((Object.hasOwn(manifest, 'webApp') && typeof manifest.webApp !== 'boolean') || (manifest.webApp === true && (manifest.hostApi !== 2 || manifest.worker === null)) || (manifest.hostApi === 2 && manifest.webApp !== true)) throw new Error('Web applications require hostApi 2, webApp true and a worker.');
  if (!Number.isSafeInteger(manifest.dataSchema) || manifest.dataSchema < 1 || manifest.dataSchema > 0xffffffff || !Array.isArray(manifest.methods) || new Set(manifest.methods).size !== manifest.methods.length || manifest.methods.some((method) => typeof method !== 'string' || method.length > 128 || !/^[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*)+$/.test(method) || /^(runtime|module)\./.test(method))) throw new Error('Invalid data schema or business methods.');
  if (manifest.worker === null && manifest.methods.length) throw new Error('Frontend-only packages cannot declare worker methods.');
  if (Object.hasOwn(manifest, 'standalone')) {
    const entry = manifest.standalone;
    if (manifest.webApp !== true || !entry || typeof entry !== 'object' || Array.isArray(entry)
      || Object.keys(entry).sort().join('|') !== 'args|entry'
      || typeof entry.entry !== 'string' || !/^worker\/(?:[a-zA-Z0-9_-]+\/)*[a-zA-Z0-9_-]+\.exe$/.test(entry.entry)
      || entry.entry.length > 240 || entry.entry.split('/').some((s) => windowsDevice.test(s.split('.')[0])) || !Array.isArray(entry.args) || entry.args.length > 16
      || entry.args.some(arg => typeof arg !== 'string' || Buffer.byteLength(arg) > 2048 || /[\u0000-\u001f]/.test(arg))) {
      throw new Error('Invalid package standalone entry.');
    }
  }
  if (Object.hasOwn(manifest, 'mobile')) {
    const mobile = manifest.mobile;
    const allowedMobileKeys = ['supported', 'mode', ...(Object.hasOwn(mobile ?? {}, 'entry') ? ['entry'] : []), ...(Object.hasOwn(mobile ?? {}, 'methods') ? ['methods'] : [])].sort();
    if (!mobile || typeof mobile !== 'object' || Array.isArray(mobile) || Object.keys(mobile).sort().join('|') !== allowedMobileKeys.join('|')
      || typeof mobile.supported !== 'boolean' || !['dedicated', 'responsive', 'webapp-proxy'].includes(mobile.mode)) {
      throw new Error('Invalid package mobile contract.');
    }
    const mobileMethods = mobile.methods ?? [];
    if (!Array.isArray(mobileMethods) || new Set(mobileMethods).size !== mobileMethods.length
      || mobileMethods.some((m) => typeof m !== 'string' || !manifest.methods.includes(m))) {
      throw new Error('Mobile methods must be a unique subset of manifest.methods.');
    }
    if (mobile.entry !== undefined && (typeof mobile.entry !== 'string'
      || !/^frontend\/(?:[a-zA-Z0-9_-]+\/)*[a-zA-Z0-9_-]+\.html$/.test(mobile.entry)
      || mobile.entry.length > 240 || mobile.entry.split('/').some((s) => windowsDevice.test(s.split('.')[0])))) {
      throw new Error('Mobile entry must be an HTML file under frontend/.');
    }
    if (mobile.supported) {
      if (mobile.mode === 'dedicated' && !mobile.entry) throw new Error('Dedicated mobile mode requires a frontend/*.html entry.');
      if (mobile.mode !== 'dedicated' && mobile.entry !== undefined) throw new Error('Only dedicated mobile mode may declare a separate entry.');
      if (mobile.mode === 'webapp-proxy' && manifest.webApp !== true) throw new Error('webapp-proxy mobile mode requires hostApi 2 and webApp true.');
      if (mobile.mode !== 'webapp-proxy' && manifest.webApp === true) throw new Error('WebApp modules must use webapp-proxy mobile mode.');
    }
  }
  const source = manifest.source;
  if (!source || !['commit|dirty', 'commit|dirty|repository'].includes(Object.keys(source).sort().join('|')) || (source.commit !== null && !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(source.commit)) || typeof source.dirty !== 'boolean') throw new Error('Invalid source provenance.');
  if (source.repository != null && (typeof source.repository !== 'string' || Buffer.byteLength(source.repository) > 2048 || sanitizeRepository(source.repository) !== source.repository)) throw new Error('Repository URL must be a sanitized HTTPS URL.');
  return manifest;
}

export function sanitizeRepository(value) {
  try {
    if (typeof value !== 'string') return null;
    const scp = /^git@([a-zA-Z0-9.-]+):([^?#]+)$/.exec(value.trim());
    const url = new URL(scp ? `https://${scp[1]}/${scp[2]}` : value.trim());
    if (url.protocol !== 'https:' || !url.hostname || url.pathname === '/') return null;
    url.username = ''; url.password = ''; url.search = ''; url.hash = '';
    return url.href;
  } catch { return null; }
}

function provenance() {
  const sourceRoot = process.env.OPENDESK_SOURCE_ROOT ? resolve(process.env.OPENDESK_SOURCE_ROOT) : root;
  const identity = readGitIdentity(sourceRoot);
  const copiedBuild = realpathSync(sourceRoot).toLowerCase() !== realpathSync(root).toLowerCase();
  const env = { ...process.env };
  for (const key of ['GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR']) delete env[key];
  const origin = spawnSync('git', ['remote', 'get-url', 'origin'], { cwd: sourceRoot, env, encoding: 'utf8', windowsHide: true, timeout: 5000 });
  const repository = origin.status === 0 ? sanitizeRepository(origin.stdout.trim()) : null;
  // An alternate Git root establishes the baseline commit, not equality with a
  // staged source tree. Mark it dirty conservatively instead of claiming clean.
  return { commit: identity.commit, dirty: copiedBuild || identity.dirty !== false, repository };
}

let toolIdentity;
function buildFingerprint(source, manifest, marker, pythonPath) {
  const hash = createHash('sha256');
  const add = (name, content) => hash.update(name + '\0').update(content).update('\0');
  const visit = (directory) => {
    for (const entry of readdirSync(directory, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      if (['__pycache__', 'node_modules', 'dist', '.cache'].includes(entry.name)) continue;
      const path = join(directory, entry.name);
      if (entry.isSymbolicLink()) throw new Error('Linked source inputs are not supported.');
      if (entry.isDirectory()) visit(path);
      else if (entry.isFile() && !/\.py[cod]$/.test(entry.name)) add(relative(root, path).replaceAll('\\', '/'), readFileSync(path));
    }
  };
  for (const directory of [source, worker, underRoot('apps/framework/module-sdk')]) visit(directory);
  if (pythonPath) visit(underRoot(pythonPath));
  for (const file of ['apps/framework/frontend/src/styles.css', 'apps/framework/frontend/src/themes.css', 'apps/framework/frontend/src/workbench-styles.css', 'apps/framework/frontend/src/personalization.css', 'scripts/module-pack.mjs', 'scripts/distribution.mjs', 'scripts/module-pack-archive.py', 'packaging/requirements-build.txt', 'packaging/requirements-runtime.txt']) add(file, readFileSync(join(root, file)));
  const lock = JSON.parse(readFileSync(join(root, 'package-lock.json'), 'utf8'));
  delete lock.version;
  if (lock.packages?.['']) delete lock.packages[''].version;
  add('dependency-lock', JSON.stringify(lock));
  if (!toolIdentity) {
    const result = spawnSync(pythonExecutable(), ['-X', 'utf8', '-c', "import sys,json,platform,importlib.metadata as m; print(json.dumps({'python':sys.version,'platform':platform.platform(),'packages':{name:m.version(name) for name in ['pyinstaller','pyinstaller-hooks-contrib','Pillow']}}))"], { encoding: 'utf8', windowsHide: true });
    if (result.error || result.status !== 0) throw new Error('Could not identify the selected module build toolchain.');
    toolIdentity = JSON.stringify({ node: process.version, python: JSON.parse(result.stdout), epoch: '1577836800' });
  }
  add('module-definition', JSON.stringify(definitions[manifest.id]));
  const { source: _provenance, ...identity } = manifest;
  add('package-identity', JSON.stringify({ identity, marker }));
  add('toolchain', toolIdentity);
  return hash.digest('hex');
}

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, JSON.stringify(value, null, 2) + '\n', 'utf8');
}

/** Only explicitly listed, ordinary module files enter the frozen worker. */
export function workerDataArguments(projectRoot, source, files = []) {
  if (!Array.isArray(files)) throw new Error('workerData must be an explicit list of files.');
  const seen = new Set();
  const args = [];
  for (const file of files) {
    if (typeof file !== 'string' || !file || file.split('/').some((part) => !/^[a-zA-Z0-9_.-]+$/.test(part) || part === '.' || part === '..')) throw new Error('Invalid worker resource path.');
    const path = resolve(source, file);
    const withinSource = relative(resolve(source), path);
    const withinProject = relative(resolve(projectRoot), path);
    if (!withinSource || withinSource.startsWith('..') || isAbsolute(withinSource) || !withinProject || withinProject.startsWith('..') || isAbsolute(withinProject)) throw new Error('Worker resource must belong to this module.');
    assertUnlinkedPath(path);
    if (!lstatSync(path).isFile()) throw new Error('Worker resource must be an ordinary file.');
    const key = withinProject.replaceAll('\\', '/').toLowerCase();
    if (seen.has(key)) throw new Error('Duplicate worker resource.');
    seen.add(key);
    args.push('--add-data', path + (process.platform === 'win32' ? ';' : ':') + dirname(withinProject).replaceAll('\\', '/'));
  }
  return args;
}

function workerEntry(definition, manifest) {
  return [
    '"""Generated build composition. Identity is baked into this executable."""',
    'from opendesk_worker.__main__ import main',
    'from opendesk_worker.protocol import ProtocolError',
    'from opendesk_worker.registry import MethodResult',
    `from ${definition.backend} import register`,
    '',
    'def configure(registry):',
    '    register(registry)',
    '    def identity(params):',
    '        if params:',
    '            raise ProtocolError("INVALID_PARAMS", "module.identity accepts an empty object.")',
    `        return MethodResult({"id": ${JSON.stringify(manifest.id)}, "version": ${JSON.stringify(manifest.version)}, "hostApi": ${manifest.webApp ? 2 : 1}})`,
    '    registry.register("module.identity", identity)',
    '',
    'if __name__ == "__main__":',
    '    raise SystemExit(main(configure))',
    '',
  ].join('\n');
}

function verifyFrozenWorker(executable, manifest, dataDirectory) {
  const requests = [
    { protocolVersion: 1, id: 'identity', method: 'module.identity', params: {} },
    ...(manifest.webApp ? [
      { protocolVersion: 1, id: 'capabilities', method: 'runtime.hello', params: {} },
      { protocolVersion: 1, id: 'webapp', method: 'module.webapp', params: {} },
      { protocolVersion: 1, id: 'prepare', method: 'module.prepareShutdown', params: {} },
    ] : []),
    { protocolVersion: 1, id: 'stop', method: 'runtime.shutdown', params: {} },
  ];
  const env = { ...process.env };
  if (manifest.webApp) env.OPENDESK_MODULE_DATA_DIR = dataDirectory;
  for (const key of ['PYTHONPATH', 'PYTHONHOME', 'OPENDESK_PYTHON', 'OPENDESK_WORKER_SOURCE']) delete env[key];
  const result = spawnSync(executable, [], { input: requests.map((request) => JSON.stringify(request)).join('\n') + '\n', encoding: 'utf8', timeout: 30_000, windowsHide: true, cwd: dirname(executable), env, maxBuffer: 4 * 1024 * 1024 });
  if (result.error || result.status !== 0) throw new Error('Frozen module worker failed: ' + (result.error?.message ?? result.stderr));
  const messages = result.stdout.trim().split(/\r?\n/).map((line) => JSON.parse(line));
  if (messages.length !== requests.length || messages.some((message, index) => message.id !== requests[index].id || message.protocolVersion !== 1)) throw new Error('Frozen worker response correlation failed.');
  const identity = messages[0].result;
  if (identity?.id !== manifest.id || identity.version !== manifest.version || identity.hostApi !== (manifest.webApp ? 2 : 1)) throw new Error('Frozen worker identity does not match the package.');
  if (manifest.webApp) {
    const expected = [...manifest.methods, 'module.identity', 'module.webapp', 'module.prepareShutdown', 'runtime.hello', 'runtime.ping', 'runtime.shutdown'].sort();
    if (JSON.stringify(messages[1].result?.capabilities?.sort()) !== JSON.stringify(expected) ||
        !/^http:\/\/127\.0\.0\.1:\d+\//.test(messages[2].result?.url) || messages[3].result?.ready !== true) {
      throw new Error('Frozen web app capabilities, origin or shutdown handshake failed.');
    }
  }
  if (messages.at(-1).result?.status !== 'stopping') throw new Error('Frozen worker did not acknowledge shutdown.');
}

async function buildPackage(sourceId, destination, override = {}) {
  const definition = definitions[sourceId];
  if (!definition) throw new Error('Unknown build source module.');
  const source = underRoot(moduleSourceDirectory(root, sourceId));
  const original = sourceManifest(sourceId);
  if (definition.externalBuilder) {
    if (Object.keys(override).length) throw new Error('External builders do not accept fixture overrides.');
    return buildExternalPackage(sourceId, destination, original);
  }
  const { marker = definition.marker, filename, ...fields } = override;
  const manifest = validateManifest({ ...original, ...fields, source: provenance() });
  const archive = join(destination, filename ?? `${manifest.id}-${manifest.version}.ndpkg`);
  const fingerprint = buildFingerprint(source, manifest, marker, definition.pythonPath);
  const cache = underRoot('.cache/module-package-cache');
  const cacheArchive = underRoot('.cache/module-package-cache', `${fingerprint}.ndpkg`);
  const cacheMetadata = underRoot('.cache/module-package-cache', `${fingerprint}.json`);
  if (existsSync(cacheArchive) !== existsSync(cacheMetadata)) throw new Error('Cached module artifact is incomplete; preserve and review the cache entry before rebuilding.');
  if (existsSync(cacheArchive) && existsSync(cacheMetadata)) {
    const saved = JSON.parse(readFileSync(cacheMetadata, 'utf8'));
    const bytes = readFileSync(cacheArchive);
    const cached = validateCachedPackage(fingerprint, manifest, saved, bytes);
    writeImmutableFiles(destination, { [basename(archive)]: bytes });
    console.log(`Reused unchanged ${manifest.id}@${manifest.version}; original source identity retained, sha256=${cached.sha256}`);
    return { entry: { id: manifest.id, version: manifest.version, file: basename(archive), sha256: cached.sha256 }, manifest: cached.manifest };
  }
  const frontend = underRoot('dist/module-build', manifest.id, manifest.version, 'frontend');
  if (!existsSync(join(source, 'frontend/index.html'))) throw new Error('Module frontend entry is missing: ' + manifest.id);
  const mobileEntry = manifest.mobile?.supported && manifest.mobile.mode === 'dedicated' ? manifest.mobile.entry : null;
  if (mobileEntry && !existsSync(join(source, mobileEntry))) throw new Error('Module dedicated mobile entry is missing: ' + mobileEntry);
  const { build } = await import('vite');
  const { default: vue } = await import('@vitejs/plugin-vue');
  const rollupInput = mobileEntry
    ? { main: join(source, 'frontend/index.html'), mobile: join(source, mobileEntry) }
    : undefined;
  await build({
    configFile: false, root: join(source, 'frontend'), base: './', plugins: [vue()], envDir: false,
    resolve: { alias: { '@opendesk/module-sdk': underRoot('apps/framework/module-sdk/src/index.ts') } },
    define: { __MODULE_ID__: JSON.stringify(manifest.id), __MODULE_VERSION__: JSON.stringify(manifest.version), __MODULE_MARKER__: JSON.stringify(marker) },
    build: { outDir: frontend, emptyOutDir: true, target: 'es2022', sourcemap: false, ...(rollupInput ? { rollupOptions: { input: rollupInput } } : {}) },
  });
  // Keep paths short enough for Windows DLL-copy APIs even in a long staging root.
  const temporary = underRoot('.cache/mp', randomUUID().replaceAll('-', '').slice(0, 12));
  const packageRoot = join(temporary, 'package');
  mkdirSync(packageRoot, { recursive: true });
  cpSync(frontend, join(packageRoot, 'frontend'), { recursive: true, dereference: false, errorOnExist: true });
  if (manifest.worker) {
    const python = pythonExecutable();
    const entry = join(temporary, 'freeze_entry.py');
    writeFileSync(entry, workerEntry(definition, manifest), 'utf8');
    const pyDist = join(temporary, 'd');
    run(python, ['-X', 'utf8', '-m', 'PyInstaller', '--noconfirm', '--clean', '--onedir', '--contents-directory', '_internal', '--name', 'module-worker',
      '--distpath', pyDist, '--workpath', join(temporary, 'w'), '--specpath', temporary,
      '--paths', root, '--paths', worker, ...(definition.pythonPath ? ['--paths', underRoot(definition.pythonPath)] : []),
      ...workerDataArguments(root, source, definition.workerData), entry], { env: { ...process.env, PYINSTALLER_CONFIG_DIR: join(temporary, 'c'), SOURCE_DATE_EPOCH: '1577836800', PYTHONHASHSEED: '0' } });
    const frozen = join(pyDist, 'module-worker');
    if (!existsSync(join(frozen, 'module-worker.exe')) || !existsSync(join(frozen, '_internal/base_library.zip'))) throw new Error('Frozen worker output is incomplete.');
    verifyFrozenWorker(join(frozen, 'module-worker.exe'), manifest, join(temporary, 'verification-data'));
    cpSync(frozen, join(packageRoot, 'worker'), { recursive: true, dereference: false, errorOnExist: true });
  }
  writeJson(join(packageRoot, 'manifest.json'), manifest);
  const stagedArchive = join(temporary, 'artifact.ndpkg');
  run(pythonExecutable(), ['-X', 'utf8', join(root, 'scripts/module-pack-archive.py'), packageRoot, stagedArchive]);
  const bytes = readFileSync(stagedArchive);
  const digest = sha256(bytes);
  writeImmutableFiles(destination, { [basename(archive)]: bytes });
  writeImmutableFiles(cache, { [basename(cacheArchive)]: bytes, [basename(cacheMetadata)]: JSON.stringify({ fingerprint, sha256: digest, manifest }, null, 2) + '\n' });
  console.log(`Built ${manifest.id}@${manifest.version}, source=${manifest.source.commit ?? 'unknown'}, dirty=${manifest.source.dirty}`);
  return { entry: { id: manifest.id, version: manifest.version, file: basename(archive), sha256: digest }, manifest };
}

function sourceManifest(id) {
  const definition = definitions[id];
  if (!definition) throw new Error('Unknown build source module.');
  const manifest = validateManifest(JSON.parse(readFileSync(underRoot(moduleSourceDirectory(root, id), 'manifest.json'), 'utf8')));
  if (manifest.id !== id) throw new Error('Source manifest does not match its registered module ID: ' + id);
  return manifest;
}

export function externalPython(definition, env = process.env, config = localConfig()) {
  const builder = definition?.externalBuilder;
  if (!builder) throw new Error('Module does not use an external builder.');
  // Environment overrides configuration; within each source the current name
  // wins over compatibility aliases. A present but invalid value never falls back.
  const candidates = [
    ...[builder.pythonEnv, ...(builder.pythonEnvAliases ?? [])].map((key) => [env, key]),
    ...[builder.pythonConfig, ...(builder.pythonConfigAliases ?? [])].map((key) => [config, key]),
  ];
  const selected = candidates.find(([values, key]) => Object.hasOwn(values, key));
  const python = selected?.[0][selected[1]];
  if (typeof python !== 'string' || !isAbsolute(python) || !existsSync(python) || !lstatSync(python).isFile()) throw new Error(`Configure an absolute build Python in ${builder.pythonEnv} or .local/dev.json ${builder.pythonConfig}.${selected ? ' Invalid setting: ' + selected[1] + '.' : ''}`);
  return python;
}

export function externalBuildArguments(projectRoot, id, python, output) {
  if (!Object.hasOwn(definitions, id) || !definitions[id].externalBuilder) throw new Error('Module does not use an external builder.');
  const definition = definitions[id];
  const builder = definition.externalBuilder;
  return [join(moduleSourceDirectory(projectRoot, id), builder.script), '--opendesk', projectRoot,
    '--project', join(projectRoot, builder.projectPath), '--python', python, '--output', output,
    '--work', join(projectRoot, builder.workDirectory)];
}

function buildExternalPackage(id, destination, requested) {
  const definition = definitions[id];
  const python = externalPython(definition);
  const args = externalBuildArguments(root, id, python, destination);
  underRoot(args[0]);
  underRoot(root, definition.externalBuilder.projectPath);
  run(process.execPath, args);
  const file = `${id}-${requested.version}.ndpkg`;
  assertOutputDirectory(destination, [file, 'manifest.json', 'SHA256SUMS']);
  const archive = join(destination, file);
  const checked = spawnSync(python, ['-X', 'utf8', join(root, 'scripts/release-archive.py'), 'inspect-module', archive], { encoding: 'utf8', windowsHide: true, timeout: 180_000, maxBuffer: 4 * 1024 * 1024 });
  if (checked.error || checked.status !== 0) throw new Error('External module archive verification failed: ' + (checked.error?.message ?? checked.stderr));
  const manifest = validateManifest(JSON.parse(checked.stdout));
  for (const key of new Set([...Object.keys(requested), ...Object.keys(manifest)])) {
    if (key !== 'source' && JSON.stringify(requested[key]) !== JSON.stringify(manifest[key])) throw new Error('External module identity differs from its source manifest.');
  }
  if (JSON.stringify(JSON.parse(readFileSync(join(destination, 'manifest.json'), 'utf8'))) !== JSON.stringify(manifest)) throw new Error('External module manifest sidecar differs from the archive.');
  const bytes = readFileSync(archive);
  if (bytes.length > 128 * 1024 * 1024) throw new Error('External module exceeds the host package size limit.');
  const digest = sha256(bytes);
  if (readFileSync(join(destination, 'SHA256SUMS'), 'utf8').trim() !== `${digest}  ${file}`) throw new Error('External module checksum sidecar differs from the archive.');
  return { entry: { id, version: manifest.version, file, sha256: digest }, manifest };
}

export function validateCachedPackage(fingerprint, requested, saved, bytes) {
  if (!saved || saved.fingerprint !== fingerprint || saved.sha256 !== sha256(bytes)) throw new Error('Cached module artifact failed integrity checking; do not reuse it.');
  validateManifest(saved.manifest);
  const { source: _requestedSource, ...requestedIdentity } = validateManifest(requested);
  const { source: _savedSource, ...savedIdentity } = saved.manifest;
  if (JSON.stringify(requestedIdentity) !== JSON.stringify(savedIdentity)) throw new Error('Cached module identity does not match the requested build.');
  return { sha256: saved.sha256, manifest: saved.manifest };
}

async function main() {
  const distribution = readDistribution(root);
  const { mode, moduleId } = parseModulePackArgs(process.argv.slice(2), distribution);
  const selected = mode !== 'bundled' ? sourceManifest(moduleId) : null;
  const destination = selected
    ? underRoot(mode === 'local' ? '.cache/local-modules' : 'dist/modules', selected.id, selected.version)
    : underRoot('dist/bundled-modules');
  if (mode === 'bundled') {
    const names = distribution.bundledModules.map((id) => { const manifest = sourceManifest(id); return `${id}-${manifest.version}.ndpkg`; });
    assertOutputDirectory(destination, ['app-manifest.json', ...names]);
    if (existsSync(join(destination, 'app-manifest.json'))) {
      const previous = JSON.parse(readFileSync(join(destination, 'app-manifest.json'), 'utf8'));
      assertBundleDirectory(root, destination, previous.hostVersion);
    }
  } else {
    assertOutputDirectory(destination, [`${selected.id}-${selected.version}.ndpkg`, 'manifest.json', 'SHA256SUMS']);
  }
  if (process.platform !== 'win32' || process.arch !== 'x64') throw new Error('Module packages currently target Windows x64.');
  const python = selected && definitions[moduleId].externalBuilder ? externalPython(definitions[moduleId]) : pythonExecutable();
  run(python, ['-X', 'utf8', '-c', "import platform, struct, sys; assert sys.platform == 'win32' and struct.calcsize('P') == 8 and platform.machine().lower() in ('amd64','x86_64') and sys.version_info >= (3,11), 'Windows x64 Python 3.11+ required'"]);
  mkdirSync(destination, { recursive: true });
  if (mode === 'bundled') {
    const modules = [];
    for (const id of distribution.bundledModules) modules.push({ ...(await buildPackage(id, destination)).entry, defaultEnabled: true });
    const hostVersion = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8')).version;
    writeJson(join(destination, 'app-manifest.json'), { schemaVersion: 1, hostVersion, modules });
    assertBundleDirectory(root, destination, hostVersion);
  } else {
    const result = await buildPackage(moduleId, destination);
    writeImmutableFiles(destination, {
      'manifest.json': JSON.stringify(result.manifest, null, 2) + '\n',
      SHA256SUMS: `${result.entry.sha256}  ${result.entry.file}\n`,
    });
    console.log((mode === 'local' ? 'Local module artifact: ' : 'Public module artifact: ') + join(destination, result.entry.file));
  }
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  main().catch((error) => { console.error('Module package build failed: ' + error.message); process.exitCode = 1; });
}
