// The installer, verification CLI and release tools use the same NSIS input model.
// Isolated registration uses these same build scripts and product sources.
import { createHash, randomUUID } from 'node:crypto';
import { lstatSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

import { buildGuard } from '../../../../scripts/build-installer-guard.mjs';

const script = fileURLToPath(import.meta.url);
const here = dirname(script);
const sha = value => createHash('sha256').update(value).digest('hex');
const read = path => {
  if (!lstatSync(path).isFile()) throw new Error('Expected regular installer input: ' + path);
  return readFileSync(path);
};
function requireCondition(condition, reason) {
  if (!condition) throw new Error('NSIS build baseline: ' + reason);
}
function one(lines, pattern) {
  const matches = lines.filter(line => pattern.test(line));
  requireCondition(matches.length === 1, 'expected exactly one ' + pattern);
  return matches[0].match(pattern)[1];
}
function define(lines, key) {
  return one(lines, new RegExp('^!define ' + key + ' "([^"]+)"$'));
}
function section(lines, name) {
  const start = lines.indexOf('Section ' + name);
  const end = lines.indexOf('SectionEnd', start);
  requireCondition(start >= 0 && lines.lastIndexOf('Section ' + name) === start && end > start, name + ' section');
  return lines.slice(start + 1, end);
}
function ordered(lines, expected) {
  let prior = -1;
  for (const line of expected) {
    const index = lines.indexOf(line);
    requireCondition(index > prior && lines.lastIndexOf(line) === index, 'missing, repeated or misplaced ' + line);
    prior = index;
  }
}
export function layout(text, isolated) {
  requireCondition(!/\\\r?$/m.test(text), 'unexpected continued line');
  const lines = text.replace(/^\uFEFF/, '').split(/\r?\n/).map(line => line.trim())
    .filter(line => line && (!line.startsWith(';') || line.startsWith('; MokuRemove ')));
  const product = define(lines, 'PRODUCTNAME');
  const version = define(lines, 'VERSION');
  const name = define(lines, 'MAINBINARYNAME');
  requireCondition(define(lines, 'ARCH') === 'x64' && define(lines, 'INSTALLMODE') === 'currentUser'
    && /^\d+\.\d+\.\d+$/.test(version), 'unsupported architecture, mode or version');
  const marked = lines.includes('!define MOKU_ISOLATED_BUILD 1');
  requireCondition(isolated === marked, 'incorrect test mode');
  if (isolated) {
    requireCondition(/^MokuTest[a-f0-9]{16}$/.test(product) && name === product &&
      define(lines, 'MANUFACTURER') === product && define(lines, 'BUNDLEID') === 'test.local.' + product.toLowerCase()
      && define(lines, 'INSTALLWEBVIEW2MODE') === 'skip', 'unexpected isolated substitutions');
  } else {
    requireCondition(product === 'MokuDesk' && name === 'opendesk', 'unexpected product or main binary');
    const include = one(lines, /^!include "([^"]*installer-hooks\.nsh)"$/);
    requireCondition(resolve(include) === join(here, 'installer-hooks.nsh'), 'wrong installer hooks');
    ordered(lines, ['!include "utils.nsh"', `!include "${include}"`, 'Section Install', 'Section Uninstall']);
  }
  const install = section(lines, 'Install');
  const remove = section(lines, 'Uninstall');
  const check = '!insertmacro CheckIfAppIsRunning "$INSTDIR\\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"';
  const host = 'File "${MAINBINARYSRCPATH}"';
  const stage = 'SetOutPath "$PLUGINSDIR\\payload"';
  const uninstaller = 'WriteUninstaller "$PLUGINSDIR\\payload\\uninstall.exe"';
  const publish = '!insertmacro MokuPublish';
  const deleteHost = 'Delete "$INSTDIR\\${MAINBINARYNAME}.exe"';
  const removeOwned = '!insertmacro MokuRemoveOwned';
  ordered(install, ['!insertmacro NSIS_HOOK_PREINSTALL', check, stage, host,
    uninstaller, publish, '!insertmacro NSIS_HOOK_POSTINSTALL', '!insertmacro MokuCommit']);
  ordered(remove, ['!insertmacro NSIS_HOOK_PREUNINSTALL', check, deleteHost, removeOwned,
    '!insertmacro MokuBeforeUnregister', '!insertmacro MokuCommit']);
  if (!isolated || !text.includes('; observer checks the INI section instead')) {
    ordered(remove, ['!insertmacro MokuBeforeUnregister', '!insertmacro NSIS_HOOK_POSTUNINSTALL', '!insertmacro MokuCommit']);
  }
  const probes = new Set();
  if (isolated) {
    const dir = dirname(dirname(define(lines, 'MAINBINARYSRCPATH')));
    const failure = join(dir, 'uninstalled-' + version + '.failed');
    probes.add(`Rename "${failure}.tmp" "${failure}"`);
    probes.add(`Rename "${join(dir, 'replacement.bin')}" "\${executablePath}"`);
    probes.add(`Rename "\${executablePath}" "${join(dir, 'original.bin')}"`);
    probes.add(`Rename "${join(dir, 'incoming.bin')}" "\${executablePath}"`);
  }
  requireCondition(lines.every(line => line === deleteHost || probes.has(line) ||
    !/^(?:Delete|RMDir|Rename|CopyFiles)\b/i.test(line)), 'unguarded file operation');
  requireCondition(lines.filter(line => line === deleteHost).length === 1, 'duplicate host delete');
  const mainBinary = name + '.exe';
  const main = define(lines, 'MAINBINARYSRCPATH');
  requireCondition(basename(main) === mainBinary, 'main source name mismatch');
  const inputs = [{ path: mainBinary, kind: 'host', source: main }];
  const keys = new Set([mainBinary.toLowerCase(), 'uninstall.exe']);
  for (const [i, line] of install.entries()) {
    if ([host, uninstaller, stage].includes(line)) continue;
    if (!/^(?:File|Delete|WriteUninstaller|SetOutPath|RMDir|Rename)\b/i.test(line)) continue;
    const match = /^File \/a "\/oname=([^"]+)" "([^"]+)"$/.exec(line);
    requireCondition(match && i > install.indexOf(host) && i < install.indexOf(uninstaller), line);
    const path = match[1].replaceAll('\\', '/');
    // These names are also emitted as quoted NSIS literals and stored in bounded REG_SZ values.
    requireCondition(path.length <= 380 && !keys.has(path.toLowerCase()) &&
      path.split('/').every(part => /^[\w.-]+$/.test(part) && !part.endsWith('.') &&
        !/^(?:con|aux|prn|nul|com\d|lpt\d)(?:\.|$)/i.test(part)), 'invalid or duplicate target ' + path);
    keys.add(path.toLowerCase());
    const kind = path === 'opendesk-worker.exe' ? 'worker' : path.startsWith('_internal/') ? 'runtime'
      : path.startsWith('bundled-modules/') ? 'bundled' : null;
    requireCondition(kind, 'unexpected resource ' + path);
    inputs.push({ path, kind, source: match[2] });
  }
  requireCondition(keys.has('opendesk-worker.exe') && keys.has('bundled-modules/app-manifest.json')
    && inputs.some(input => input.kind === 'runtime'), 'incomplete worker or bundled payload');
  const removals = remove.filter(line => line.startsWith('; MokuRemove '));
  const expected = inputs.slice(1).map(({path}) => `; MokuRemove "${path.replaceAll('/', '\\')}"`);
  requireCondition(isDeepStrictEqual(removals, expected), 'Uninstall operations do not match the payload');
  // Strip only validated resource operations, in the section owning that instruction.
  // An identical Delete in .onInit, for example, must not disappear from the baseline.
  const parents = new Set();
  for (const {path} of inputs) {
    const parts = path.split('/');
    while (parts.length > 1) {
      parts.pop();
      parents.add(parts.join('\\'));
    }
  }
  const variable = new Map();
  for (const line of install.filter(line => line.startsWith('File /a '))) variable.set(line, 'Install');
  for (const line of expected) variable.set(line, 'Uninstall');
  for (const dir of parents) {
    variable.set(`CreateDirectory "$PLUGINSDIR\\payload\\${dir}"`, 'Install');
  }
  const seen = new Set();
  const fixed = [];
  let current;
  for (const line of lines) {
    if (line.startsWith('Section ')) current = line.slice(8);
    if (line === 'SectionEnd') current = undefined;
    if (variable.has(line)) {
      requireCondition(current === variable.get(line) && !seen.has(line), 'unexpected resource operation ' + line);
      seen.add(line);
    } else {
      requireCondition(!/^(?:File \/a |CreateDirectory |; MokuRemove )/i.test(line),
        'undeclared resource operation ' + line);
      fixed.push(line);
    }
  }
  return { lines, fixed, inputs, version, product, mainBinary };
}

// Tauri temporarily tags the PE for NSIS and restores UNK after makensis.
// Reconstruct only this exact transition in memory and hash both whole files.
export function hostDigests(data, restored = false) {
  const tagged = '__TAURI_BUNDLE_TYPE_VAR_NSS';
  const plain = '__TAURI_BUNDLE_TYPE_VAR_UNK';
  const from = restored ? plain : tagged;
  const to = restored ? tagged : plain;
  const offset = data.indexOf(from);
  if (!restored && offset < 0) return { sha256: sha(data) };
  requireCondition(offset >= 0 && data.lastIndexOf(from) === offset && !data.includes(to),
    'missing or ambiguous Tauri bundle marker');
  const other = Buffer.from(data);
  other.write(to, offset, 'ascii');
  return restored ? { sha256: sha(other), portableSha256: sha(data) }
    : { sha256: sha(data), portableSha256: sha(other) };
}

function hashPayload(inputs, folder, restored = false) {
  return inputs.map(({path, kind, source}) => {
    const data = read(resolve(folder, source));
    const digests = kind === 'host' ? hostDigests(data, restored) : { sha256: sha(data) };
    return { path, kind, bytes: data.length, ...digests };
  });
}
export function collectPayload(text, folder) {
  return hashPayload(layout(text, false).inputs, folder);
}
// Pin the reviewed Tauri control flow independently of per-build paths and resource lists.
// When Tauri changes, compare the generated installer.nsi before updating this fingerprint.
function skeleton(lines) {
  return lines.map(line => line.replace(/^(!define (?:VERSION|VERSIONWITHBUILD|ESTIMATEDSIZE|MAINBINARYSRCPATH|ADDITIONALPLUGINSPATH)) .+$/, '$1')
      .replace(/^!include "[^"]*\\(installer-hooks|English)\.nsh"$/, '!include "$1.nsh"'))
    .join('\n');
}

function checkedLayout(text) {
  const info = layout(text, false);
  const digest = sha(skeleton(info.fixed));
  requireCondition(digest === '43d8c1a81b1184b71c168414783cb504da319251566dd320073d592d3ec1edb6',
    'review changed Tauri control flow ' + digest);
  return info;
}

function distributionInputs(info, folder) {
  // Check against both resource trees independently of the generated File/Delete pairs.
  const src = resolve(folder, '../../../..');
  const dist = resolve(src, '../../../../dist');
  const expected = new Map([
    [info.mainBinary, join(src, 'target/release', info.mainBinary)],
    ['opendesk-worker.exe', join(src, 'binaries/opendesk-worker-x86_64-pc-windows-msvc.exe')],
  ]);
  function tree(dir, prefix) {
    requireCondition(lstatSync(dir).isDirectory(), 'unexpected resource root ' + prefix);
    for (const entry of readdirSync(dir, {withFileTypes: true})) {
      const path = join(dir, entry.name);
      const key = prefix + '/' + entry.name;
      if (entry.isDirectory()) tree(path, key);
      else {
        requireCondition(entry.isFile(), 'unexpected resource type ' + key);
        expected.set(key, path);
      }
    }
  }
  tree(join(dist, 'worker/opendesk-worker/_internal'), '_internal');
  tree(join(dist, 'bundled-modules'), 'bundled-modules');
  for (const {path, source} of info.inputs) {
    requireCondition(expected.get(path) === resolve(folder, source), 'unexpected source for ' + path);
    expected.delete(path);
  }
  requireCondition(!expected.size, 'missing resource ' + expected.keys().next().value);
}

function inventory(template, buildId, isolated, restored = false) {
  const folder = dirname(template);
  const raw = read(template);
  const text = raw.toString('utf8');
  const info = isolated ? layout(text, true) : checkedLayout(text);
  const { version, product, mainBinary, inputs } = info;
  requireCondition(/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(buildId), 'invalid build ID');
  if (isolated) {
    const stage = dirname(folder);
    const guard = `StrCmp "$INSTDIR" "${join(stage, 'installed')}" +3`;
    requireCondition(basename(stage) === product && basename(folder) === version &&
      define(info.lines, 'OUTFILE') === join(folder, 'setup.exe') &&
      ['Install','Uninstall'].every(name => section(info.lines, name).slice(0, 3).join('\n')
        === [guard, 'SetErrorLevel 71', 'Abort'].join('\n')), 'unguarded isolated package');
  } else {
    distributionInputs(info, folder);
  }
  const includes = Object.fromEntries(['English.nsh', 'FileAssociation.nsh', 'utils.nsh'].map(name =>
    [name, sha(read(join(folder, name)))]));
  const inlined = text.match(/; MOKU_INLINE_BEGIN\r?\n([\s\S]*?)\r?\n; MOKU_INLINE_END/);
  const hooksSha256 = isolated && inlined && !inlined[1].trim().startsWith('!include')
    ? sha(inlined[1]) : sha(read(join(here, 'installer-hooks.nsh')));
  const payload = {
    schemaVersion: 1, buildId, isolated, product, version, mainBinary, templateSha256: sha(raw),
    includes, hooksSha256, nativeSha256: sha(read(join(here, 'installer-guard.cpp'))),
    scratchSha256: sha(read(join(here, 'installer-scratch.h'))),
    journalSha256: sha(read(join(here, 'installer-journal.h'))),
    registrySha256: sha(read(join(here, 'installer-registry.h'))),
    compilerSha256: sha(read(resolve(here, '../../../../scripts/build-installer-guard.mjs'))),
    generatorSha256: sha(read(script)), guardSha256: sha(read(join(here, 'check-uninstall.mjs'))),
    files: hashPayload(inputs, folder, restored),
  };
  return { ...payload, manifestSha256: sha(JSON.stringify(payload)) };
}

const recordPath = template => join(dirname(template), 'installer-manifest.json');
export function verifyInstallerBuild(root, setupPath, version) {
  const template = join(root, 'apps/framework/desktop/src-tauri/target/release/nsis/x64/installer.nsi');
  const saved = JSON.parse(read(recordPath(template)));
  const actual = inventory(template, saved.buildId, false, !!saved.files?.[0]?.portableSha256);
  requireCondition(version === actual.version && isDeepStrictEqual(saved, {
    ...actual, installerSha256: sha(read(setupPath)),
  }), 'installer, build inputs or manifest changed. Rebuild the Windows host.');
  return saved;
}

// Only fixed instructions and validated relative names enter the generated include.
// The dynamic uninstaller has no pre-built digest and is recorded as an observation.
function emitMacros(manifest, plugin) {
  const files = [...manifest.files, { path: 'uninstall.exe', kind: 'uninstaller', sha256: '' }];
  return [
    `!addplugindir /x86-unicode "${plugin}"`,
    `!define MOKU_BUILD_ID "${manifest.buildId}"`,
    `!define MOKU_MANIFEST_SHA "${manifest.manifestSha256}"`,
    `!define MOKU_FILE_COUNT ${files.length}`,
    '!macro MokuCapturePrior',
    ...files.map(({path}, i) => `  !insertmacro MokuPrior ${i} "${path.replaceAll('/', '\\')}"`),
    '!macroend',
    '!macro MokuRecordFiles',
    ...files.map(({path, kind, sha256}, i) =>
      `  !insertmacro MokuRecord ${i} "${kind}" "${path}" "${path.replaceAll('/', '\\')}" "${sha256}"`),
    '!macroend', '',
  ].join('\n');
}

if (process.argv[1] && resolve(process.argv[1]) === script) {
  const [, , action, input, output, mode, buildId, expected] = process.argv;
  const template = resolve(input);
  if (action === 'check-template') {
    checkedLayout(read(template).toString('utf8'));
  } else if (action === 'prepare') {
    const manifest = inventory(template, process.env.MOKU_INSTALLER_BUILD_ID || randomUUID(), mode === 'isolated');
    const plugin = buildGuard(template, manifest);
    writeFileSync(output, emitMacros(manifest, plugin));
  } else if (action === 'finalize') {
    const manifest = inventory(template, buildId, mode === 'isolated');
    requireCondition(manifest.manifestSha256 === expected, 'inputs changed while packaging');
    const record = { ...manifest, installerSha256: sha(read(output)) };
    writeFileSync(recordPath(template), JSON.stringify(record, null, 2) + '\n');
  } else {
    throw new Error('Unknown installer manifest operation');
  }
}
