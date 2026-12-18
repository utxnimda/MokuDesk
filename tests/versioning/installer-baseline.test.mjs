import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test } from 'node:test';

const sha256 = (data) => createHash('sha256').update(data).digest('hex');
const version = '1.8.0';
const setupName = `MokuDesk_${version}_x64-setup.exe`;
const tauri = 'apps/framework/desktop/src-tauri';
const setup = `${tauri}/target/release/bundle/nsis/${setupName}`;
const receipt = 'dist/app-build.json';
const manifest = `${tauri}/target/release/nsis/x64/installer-manifest.json`;

// Exercise the actual CLI wiring without compiling, installing, or using real Git/Windows state.
// This test supplies the result of the separately tested NSIS verifier.
function fixture(t) {
  const parent = realpathSync(tmpdir());
  const root = mkdtempSync(join(parent, 'moku-build-receipt-'));
  t.after(() => {
    assert.equal(dirname(realpathSync(root)), parent);
    rmSync(root, { recursive: true });
  });
  const path = (name) => join(root, name);
  const read = (name) => JSON.parse(readFileSync(path(name), 'utf8'));
  function write(name, data) {
    mkdirSync(dirname(path(name)), { recursive: true });
    writeFileSync(path(name), typeof data === 'string' ? data : JSON.stringify(data));
  }
  write('package.json', { type: 'module', version });
  write('config/module-sources.json', {});
  write('config/distribution.json', { schemaVersion: 1, bundledModules: [], publicModules: [] });
  write('config/profiles.json', { schemaVersion: 1, defaultProfile: 'test', profiles: {
    test: { label: 'Test', description: 'No package build', modules: [] },
  } });
  write('scripts/build-version.mjs', `export const readGitIdentity = () => ({
    commit: 'a'.repeat(40), shortCommit: 'a'.repeat(12), dirty: process.env.TEST_DIRTY === '1'
  });`);
  write('scripts/module-pack.mjs', 'export function validateManifest() { throw Error("unexpected module"); }');
  write('scripts/package-portable.mjs', '');
  for (const name of ['release-artifacts', 'build-edition', 'desktop', 'distribution', 'environment']) {
    copyFileSync(new URL(`../../scripts/${name}.mjs`, import.meta.url), path(`scripts/${name}.mjs`));
  }
  write(`${tauri}/installer-manifest.mjs`, `
    import { readFileSync } from 'node:fs';
    import { join } from 'node:path';
    export function verifyInstallerBuild(root, setup, version) {
      if (setup !== join(root, '${setup}') || version !== '${version}') throw Error('wrong build inputs');
      return JSON.parse(readFileSync(join(root, '${manifest}'), 'utf8'));
    }`);
  write('node_modules/@tauri-apps/cli/tauri.js', `
    const fs = require('node:fs');
    const file = require('node:path').resolve('../../..', '${manifest}');
    const data = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (!process.env.TEST_STALE && process.env.MOKU_INSTALLER_BUILD_ID) {
      data.buildId = process.env.MOKU_INSTALLER_BUILD_ID;
      fs.writeFileSync(file, JSON.stringify(data));
    }`);
  write(setup, 'setup');
  const files = [
    ['opendesk.exe', 'host', 'host'], ['opendesk-worker.exe', 'worker', 'worker'],
    ['_internal/test.dll', 'resource', 'resource'],
    ['bundled-modules/app-manifest.json', 'resource', JSON.stringify({ schemaVersion: 1, hostVersion: version, modules: [] })],
  ].map(([name, kind, contents]) => {
    write('dist/MokuDesk/' + (name === 'opendesk.exe' ? 'MokuDesk.exe' : name), contents);
    return { path: name, kind, bytes: contents.length, sha256: sha256(contents) };
  });
  write(manifest, { schemaVersion: 1, product: 'MokuDesk', version, mainBinary: 'opendesk.exe',
    buildId: randomUUID(), installerSha256: sha256('setup'), manifestSha256: sha256('manifest'),
    hooksSha256: sha256('hooks'), templateSha256: sha256('template'), files });

  function run(command, extra = {}) {
    const [script, ...args] = command.split(' ');
    const env = { ...process.env, OPENDESK_PYTHON: process.execPath, MOKU_INSTALLER_BUILD_ID: '', ...extra };
    const result = spawnSync(process.execPath, [path('scripts/' + script + '.mjs'), ...args],
      { cwd: root, env, windowsHide: true, encoding: 'utf8', timeout: 15000 });
    if (result.error) throw result.error;
    return result;
  }
  function succeeds(command, env) {
    const result = run(command, env);
    assert.equal(result.status, 0, result.stderr);
  }
  function fails(command, message, env) {
    const result = run(command, env);
    assert.notEqual(result.status, 0, command + ' accepted mismatched inputs');
    assert.match(result.stderr, message);
  }
  return { path, read, write, succeeds, fails };
}

test('desktop build records the current NSIS run and a matching dirty checkout can reuse it', (t) => {
  const { read, succeeds } = fixture(t);
  const previousId = read(manifest).buildId;
  const env = { TEST_DIRTY: '1' };
  succeeds('desktop build', env);
  assert.notEqual(read(manifest).buildId, previousId);
  assert.deepEqual(read(receipt).installerBuild, read(manifest));
  succeeds('build-edition --skip-host', env);
  assert.equal(read(`dist/editions/test/${version}/edition-manifest.json`).installer.sha256, sha256('setup'));
});

test('portable comparison uses the separately verified Tauri host digest only for the host', (t) => {
  const { read, write, succeeds, fails } = fixture(t);
  const data = read(manifest);
  data.files[0].portableSha256 = data.files[0].sha256;
  data.files[0].sha256 = sha256('nsis');
  write(manifest, data);
  succeeds('desktop build');
  succeeds('build-edition --skip-host');
  data.files[1].portableSha256 = data.files[1].sha256;
  data.files[1].sha256 = sha256('other');
  write(manifest, data);
  fails('desktop build', /NSIS.*portable/i);
});

test('missing fresh NSIS output cannot be relabelled as a new desktop build', (t) => {
  const { path, fails } = fixture(t);
  fails('desktop build', /build ID|current NSIS/i, { TEST_STALE: '1' });
  fails('release-artifacts record', /build ID|current NSIS/i);
  assert.equal(existsSync(path(receipt)), false);
});

test('record checks host, Worker, and resource digests against the portable payload', (t) => {
  const { path, write, fails } = fixture(t);
  for (const [file, original] of [['MokuDesk.exe', 'host'], ['opendesk-worker.exe', 'worker'], ['_internal/test.dll', 'resource']]) {
    write('dist/MokuDesk/' + file, 'x'.repeat(original.length));
    fails('desktop build', /portable.*NSIS|NSIS.*portable/i);
    write('dist/MokuDesk/' + file, original);
  }
  assert.equal(existsSync(path(receipt)), false);
});

test('edition reuse refuses absent, legacy, and mismatched build receipts before touching previous output', (t) => {
  const { path, write, read, fails, succeeds } = fixture(t);
  const marker = 'dist/editions/test/' + version + '/previous.json';
  write(marker, { previous: true });
  fails('build-edition --skip-host', /app-build.json|build receipt/i);
  succeeds('desktop build');
  const saved = read(receipt);
  for (const invalid of [{ ...saved, schemaVersion: 1 }, { ...saved, installerBuild: undefined },
    { ...saved, source: undefined }, { ...saved, version: '1.7.0' },
    { ...saved, source: { ...saved.source, commit: 'b'.repeat(40) } }]) {
    write(receipt, invalid);
    fails('build-edition --skip-host', /build receipt|rebuild/i);
  }
  assert.equal(existsSync(path(marker)), true);
});

for (const command of ['build-edition --skip-host', 'release-artifacts app']) {
  test(command + ' checks NSIS evidence even for an unchanged setup digest', (t) => {
    const { path, read, write, succeeds, fails } = fixture(t);
    succeeds('desktop build');
    const data = read(manifest);
    for (const change of [{ hooksSha256: sha256('changed') }, { templateSha256: sha256('changed') },
      { buildId: randomUUID() }, { files: data.files.slice(1) }]) {
      write(manifest, { ...data, ...change });
      fails(command, /NSIS.*(changed|mismatch|rebuild)/i);
    }
    assert.equal(existsSync(path('dist/releases')), false);
    assert.equal(existsSync(path('dist/editions')), false);
  });
}

test('record refuses a package whose digest differs from the freshly finalized installer', (t) => {
  const { path, read, write, fails } = fixture(t);
  write(manifest, { ...read(manifest), installerSha256: sha256('other') });
  fails('desktop build', /NSIS.*(changed|mismatch|rebuild)/i);
  assert.equal(existsSync(path(receipt)), false);
});

test('same-version setup replacement and a dirty release both stop before staging', (t) => {
  const { write, succeeds, fails } = fixture(t);
  succeeds('desktop build');
  fails('release-artifacts app', /clean working tree/i, { TEST_DIRTY: '1' });
  write(setup, 'other');
  for (const command of ['build-edition --skip-host', 'release-artifacts app']) {
    fails(command, /content changed|NSIS.*mismatch/i);
  }
});
