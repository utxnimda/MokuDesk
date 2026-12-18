import assert from 'node:assert/strict';
import { test } from 'node:test';
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { root, pythonExecutable } from '../../scripts/environment.mjs';

function project(t) {
  const base = join(root, '.cache');
  mkdirSync(base, { recursive: true });
  const dir = mkdtempSync(join(base, 'tpl-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const p of ['scripts', 'config']) cpSync(join(root, p), join(dir, p), { recursive: true });
  const run = (...args) => spawnSync(process.execPath, args, { cwd: dir, encoding: 'utf8', windowsHide: true,
    env: { ...process.env, OPENDESK_PYTHON: pythonExecutable() } });
  const read = path => readFileSync(join(dir, path), 'utf8');
  const snapshot = () => ['scripts/distribution.mjs', 'config/distribution.json', 'config/profiles.json', 'config/module-sources.json']
    .map(path => existsSync(join(dir, path)) ? read(path) : null);
  function ok(...args) {
    const p = run(...args);
    assert.equal(p.status, 0, p.error?.message ?? p.stderr + p.stdout);
  }
  return { dir, run, ok, read, snapshot };
}

const register = ['scripts/plugin-ops.mjs', 'register', '--id', 'fixture-only'];
test('register validates every input and restores all config bytes on failure', t => {
  const { dir, run, ok, snapshot } = project(t);
  ok('scripts/new-plugin.mjs', 'fixture-only');
  const before = snapshot();
  for (const args of [['--public', '--profile', 'missing'], ['--profile', 'full'], ['--source-path', '../outside'],
    ['--backend', 'missing.service'], ['--id', 'dsh'], ['--id', 'missing']]) {
    assert.notEqual(run(...register, ...args).status, 0);
    assert.deepEqual(snapshot(), before, args.join(' '));
  }
  writeFileSync(join(dir, 'fault.cjs'), `
const fs = require('node:fs'), original = fs.renameSync;
fs.renameSync = (from, to) => {
  if (to.endsWith('profiles.json')) throw new Error('injected profile write failure');
  return original(from, to);
};
require('node:module').syncBuiltinESMExports();`);
  const publish = [...register, '--public', '--profile', 'full'];
  const result = run('--require', './fault.cjs', ...publish);
  assert.match(result.stderr, /injected profile write failure/);
  assert.deepEqual(snapshot(), before);
  ok(...publish);
  const after = snapshot();
  assert.equal(JSON.parse(after[1]).publicModules.filter(x => x === 'fixture-only').length, 1);
  assert.equal(JSON.parse(after[2]).profiles.full.modules.filter(x => x === 'fixture-only').length, 1);
  ok(...publish);
  assert.deepEqual(snapshot(), after);
});

test('unbuildable templates do not leave a directory behind', t => {
  const { run, dir } = project(t);
  for (const [id,label] of [['module', '示例'], ['runtime','保留方法'], ['long-label','示'.repeat(54)], ['con', '设备名称']]) {
    assert.notEqual(run('scripts/new-plugin.mjs', id, label).status, 0, id);
    assert.equal(existsSync(join(dir, 'apps/features', id.replaceAll('-', '_'))), false);
  }
});

test('scaffolding reserves shell routes without invalidating existing packages', t => {
  const { run } = project(t);
  for (const id of ['workspace', 'diagnostics', 'settings', 'version', 'packages']) {
    assert.notEqual(run('scripts/new-plugin.mjs', id).status, 0, id);
    assert.notEqual(run(...register, '--id', id).status, 0, id);
  }
});

for (const type of ['external', 'internal']) test(type + ' template registers privately and supports its worker contract', t => {
  const { dir, read, snapshot, ok } = project(t);
  const before = snapshot();
  ok('scripts/new-plugin.mjs', 'fixture-only', '示例', '--type', type);
  const external = type === 'external';
  const src = external ? 'plugins/fixture-only/integrations/opendesk' : 'apps/features/fixture_only';
  const backend = external ? 'fixture_only.service' : 'apps.features.fixture_only.backend.service';
  const manifest = JSON.parse(read(src + '/manifest.json'));
  assert.equal(manifest.hostApi, external ? 2 : 1);
  assert.ok(manifest.methods.every(name => !/^(module|runtime)\./.test(name)));
  const probe = spawnSync(pythonExecutable(), ['-X','utf8','-c', `
import sys, json, urllib.request
sys.path[:0] = sys.argv[1:3]
from opendesk_worker.registry import MethodRegistry
from opendesk_worker.protocol import Request
from ${backend} import register
registry = MethodRegistry()
register(registry)
methods = json.loads(sys.argv[3])
if sys.argv[4] == "external":
    methods += ['module.webapp', 'module.prepareShutdown']
    assert registry.capabilities == sorted(methods), registry.capabilities
    def call(method): return registry.dispatch(Request("fixture", method, {})).value
    url = call('module.webapp')['url']
    assert url.startswith('http://127.0.0.1:') and call('module.webapp')['url'] == url
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=3) as response:
        assert response.status == 200 and b'<html' in response.read()
    assert call('module.prepareShutdown')['ready']
    assert call('module.prepareShutdown')['ready']
assert registry.capabilities == sorted(methods)
`, join(root,'apps/framework/worker'), join(dir,'plugins/fixture-only/backend'), JSON.stringify(manifest.methods), type],
    { cwd:dir, encoding:'utf8', windowsHide:true, timeout:15000, env: { ...process.env, OPENDESK_MODULE_DATA_DIR: join(dir, 'data') } });
  assert.equal(probe.status, 0, probe.error?.message ?? probe.stderr);
  const args = external ? ['--source-path',src,'--python-path','plugins/fixture-only/backend','--backend',backend] : [];
  ok(...register,...args);
  const after = snapshot();
  assert.deepEqual(after.slice(0,3), before.slice(0,3));
  assert.equal(JSON.parse(after[3])[manifest.id].backend, backend);
  ok(...register,...args);
  assert.deepEqual(snapshot(), after);
  if (process.env.OPENDESK_TEST_FREEZE === '1') {
    for (const p of ['apps/framework/worker','apps/framework/module-sdk','apps/framework/frontend/src','package-lock.json','packaging'])
      cpSync(join(root,p),join(dir,p),{recursive:true});
    ok('scripts/module-pack.mjs','local',manifest.id);
    assert.ok(existsSync(join(dir,'.cache/local-modules',manifest.id,manifest.version,manifest.id+'-'+manifest.version+'.ndpkg')));
    assert.deepEqual(snapshot(), after);
  }
});
