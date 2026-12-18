// Isolated input for the packaged host's --module-smoke. Never register these in distribution.json.
import { mkdirSync, mkdtempSync, renameSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { build } from 'vite';
import { pythonExecutable, root, run, worker } from '../../scripts/environment.mjs';
import { sha256 } from '../../scripts/distribution.mjs';
import { validateManifest } from '../../scripts/module-pack.mjs';

if (process.platform !== 'win32' || process.arch !== 'x64') throw new Error('Requires a Windows x64 build environment.');
const python = pythonExecutable();
const cache = join(root, '.cache');
mkdirSync(cache, { recursive: true });
const directory = mkdtempSync(join(cache, 'desktop-test-'));
const packages = [];

for (const [purpose, id, version] of [
  ['baseline', 'test-lab', '1.0.0'],
  ['compatible-update', 'test-lab', '1.1.0'],
  ['incompatible', 'test-lab', '2.0.0'],
  ['ui-failure', 'test-lab', '1.2.0'],
  ['new-module', 'test-extra', '1.0.0'],
]) {
  const stage = join(directory, purpose);
  const contents = join(stage, 'package');
  const frontend = join(contents, 'frontend');
  const compatible = purpose !== 'incompatible';
  mkdirSync(frontend, { recursive: true });
  const manifest = validateManifest({
    schemaVersion: 1, id, label: id, version, target: 'windows-x64', dataSchema: 1,
    hostApi: compatible ? 1 : 99, frontend: 'frontend/index.html',
    worker: compatible ? 'worker/module-worker.exe' : null, methods: compatible ? ['test.echo'] : [],
    source: { commit: null, dirty: true },
  }, { allowIncompatibleFixture: !compatible });
  writeFileSync(join(contents, 'manifest.json'), JSON.stringify(manifest));
  if (!compatible || purpose === 'ui-failure') {
    // Deliberately omit the SDK handshake for the valid but broken page.
    writeFileSync(join(frontend, 'index.html'), '<!doctype html><title>Unavailable</title>');
  } else {
    writeFileSync(join(stage, 'index.html'), '<!doctype html><title>Desktop test</title><script type="module" src="./main.ts"></script>');
    writeFileSync(join(stage, 'main.ts'), `
      import { createModuleBridge } from '@opendesk/module-sdk';
      const bridge = createModuleBridge({ visibility: true });
      bridge.ready.then(async identity => {
        const reply = await bridge.host.callWorker('test.echo', { text: identity.moduleId });
        document.body.textContent = reply.marker;
      }).catch(error => { document.body.textContent = String(error); });
    `);
    await build({
      configFile: false, root: stage, envDir: false, base: './', logLevel: 'error',
      resolve: { alias: { '@opendesk/module-sdk': join(root, 'apps/framework/module-sdk/src/index.ts') } },
      define: { __MODULE_ID__: JSON.stringify(id), __MODULE_VERSION__: JSON.stringify(version) },
      build: { outDir: frontend, target: 'es2022' },
    });
  }
  if (compatible) {
    // Freeze each identity separately. A single worker taking its identity from the
    // manifest would make the host version-switch assertions meaningless.
    const entry = join(stage, 'start.py');
    writeFileSync(entry, `import os
from opendesk_worker.__main__ import main
from opendesk_worker.registry import MethodResult

def configure(registry):
    registry.register("module.identity", lambda params: MethodResult(
        {"id": "${id}", "version": "${version}", "hostApi": 1}))
    registry.register("test.echo", lambda params: MethodResult(
        {"version": "${version}", "marker": "${purpose}", "pid": os.getpid(), "text": params.get("text")}))

if __name__ == "__main__":
    raise SystemExit(main(configure))
`);
    run(python, ['-X', 'utf8', '-m', 'PyInstaller', '--log-level', 'WARN', '--onedir',
      '--name', 'module-worker', '--distpath', stage, '--workpath', join(stage, 'work'),
      '--specpath', stage, '--paths', worker, entry], {
      env: { ...process.env, PYINSTALLER_CONFIG_DIR: join(stage, 'pyinstaller') },
    });
    renameSync(join(stage, 'module-worker'), join(contents, 'worker'));
  }
  const file = id + '-' + version + '.ndpkg';
  const archive = join(directory, file);
  run(python, [join(root, 'scripts/module-pack-archive.py'), contents, archive]);
  packages.push({ purpose, id, version, file, sha256: sha256(readFileSync(archive)) });
}
writeFileSync(join(directory, 'fixtures.json'), JSON.stringify({ schemaVersion: 1, testFixtures: true, packages }, null, 2));
console.log('OPENDESK_MODULE_FIXTURES=' + directory);
