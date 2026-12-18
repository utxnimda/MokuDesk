import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { join } from 'node:path';
import { root } from '../../scripts/environment.mjs';

const read = (file) => readFileSync(join(root, file), 'utf8');
const frontend = 'apps/framework/frontend/src/';

test('Lumen retains shell and scroll rules without generating obsolete layout selectors', () => {
  const css = readdirSync(join(root, frontend)).filter(name => name.endsWith('.css'))
    .map(name => read(frontend + name)).join('\n');
  const layouts = [...css.matchAll(/\[data-(?:ui-style|style-preview)="([^"]+)"\]/g)].map(m => m[1]);
  assert.deepEqual([...new Set(layouts)], ['lumen']);
  for (const selector of ['.main-content.is-module-view', '.sidebar-scroll-wrap', '.workspace-module-card', '.companion-model-preview']) {
    assert.ok(css.includes(selector), selector);
  }
});

test('host authoring guides cover every SDK appearance', () => {
  const palette = read('apps/framework/module-sdk/src/index.ts').match(/SUPPORTED_APPEARANCES = \[(.*?)\]/)[1];
  const themes = [...palette.matchAll(/'([^']+)'/g)].map(m => m[1]);
  assert.ok(themes.includes('dusk'));
  for (const guide of ['AGENTS.md', 'docs/architecture.md', 'docs/module-packages.md']) {
    for (const theme of themes) assert.ok(read(guide).includes('`' + theme + '`'), guide + ' omits ' + theme);
  }
});

test('Python helper lists every supported mode before trying to find Python', () => {
  function invoke(arg) {
    return spawnSync(process.execPath, [join(root, 'scripts/python.mjs'), arg], {
      env: { ...process.env, OPENDESK_PYTHON: join(root, 'does-not-exist.py') }, encoding: 'utf8', windowsHide: true,
    });
  }
  const pkg = JSON.parse(read('package.json'));
  const modes = Object.values(pkg.scripts).map(value => value.match(/^node scripts\/python\.mjs (\S+)$/)?.[1]).filter(Boolean);
  const help = invoke('--help'), invalid = invoke('invalid');
  assert.equal(help.status, 0, help.stderr);
  assert.equal(invalid.status, 1, invalid.stderr);
  assert.equal(invalid.stderr.trim(), help.stdout.trim());
  assert.deepEqual(help.stdout.trim().split(' ').at(-1).split('|').sort(), [...new Set([...modes, 'bundle'])].sort());
});

test('the development example is opt-in and the framework no longer imports example features', () => {
  const main = read('apps/composition/frontend/main.ts');
  assert.ok(main.includes("import.meta.env.DEV && import.meta.env.VITE_ENABLE_EXAMPLE_MODULE === '1'"));
  assert.ok(main.includes("import('./dev-example')"));
  const example = read('apps/composition/frontend/dev-example.ts');
  assert.ok(example.includes('ModuleFrame'));
  assert.ok(example.includes('buildModuleRegistry'));
  assert.ok(!read('scripts/check-boundaries.mjs').includes("file !== composition"));
});

test('desktop smoke imports a companion provider instead of rewriting the pinned bundled catalog', () => {
  const smoke = read('tests/desktop/smoke.mjs');
  assert.ok(!smoke.includes('bundled-modules'), 'smoke.mjs must not stage or rewrite bundled-modules');
  assert.ok(!smoke.includes('app-manifest.json'), 'smoke.mjs must not rewrite app-manifest.json');
  assert.ok(smoke.includes('OPENDESK_COMPANION_PROVIDER_PACKAGE'));
  assert.ok(smoke.includes('OPENDESK_COMPANION_PROVIDER_SHA256'));
});
