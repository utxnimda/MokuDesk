// Explicit opt-in for a trusted local release build. Always use a fresh data directory.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { sha256 } from '../../scripts/distribution.mjs';
import { root } from '../../scripts/environment.mjs';

const panelOnly = process.argv[3] === '--panel-only';
const companionOnly = panelOnly || process.argv[3] === '--companion-only';
if (process.platform !== 'win32' || !(companionOnly ? [6] : [4, 6]).includes(process.argv.length)) {
  throw new Error('Usage on Windows: node tests/desktop/smoke.mjs <packaged-exe> <directory-with-fixtures.json> [virtual-partner-version.ndpkg sha256]\n'
    + 'Or: node tests/desktop/smoke.mjs <packaged-exe> (--companion-only | --panel-only) <virtual-partner-version.ndpkg> <sha256>');
}
const executable = realpathSync(process.argv[2]);
const fixtures = companionOnly ? null : realpathSync(process.argv[3]);
if (fixtures) assert.ok(existsSync(join(fixtures, 'fixtures.json')));
const directory = mkdtempSync(join(root, '.cache', 'desktop-smoke-'));
console.log('Desktop test directory:', directory);
const defaults = JSON.parse(readFileSync(join(root, 'config/framework/defaults.json'), 'utf8'));
defaults.packageUpdates.remoteCheckEnabled = false;
defaults.packageUpdates.autoPrompt = false;
defaults.personalization.pet.modelId = 'amu-moon';

// Always execute the unmodified portable host. When a local companion provider
// is supplied, pass it explicitly so --companion-smoke imports and enables it
// through the regular module store without altering the pinned bundle catalog.
const partner = process.argv[4];
function prepareCompanion(data) {
  const packagePath = realpathSync(partner);
  const match = /^virtual-partner-(\d+\.\d+\.\d+)\.ndpkg$/.exec(basename(packagePath));
  assert.ok(match, 'Expected a versioned virtual-partner package');
  const digest = sha256(readFileSync(packagePath));
  assert.equal(digest, process.argv[5].toLowerCase(), 'Unexpected companion package');
  const provider = 'virtual-partner';
  const kinds = ['proactive', 'reply', 'assigned', 'outing', 'share', 'receipt', 'draft', 'thought', 'memory', 'error'];
  writeFileSync(join(data, 'config/framework/companion-feedback.json'), JSON.stringify({
    schemaVersion: 1, provider, settings: {
      enabled: true, paused: true, muteUntil: 0, privacy: false, fullscreen: false, unshared: false,
      ...(panelOnly ? { chatFrosted: true, chatOpacity: 77 } : {}),
      mutedSources: [], bubbleSeconds: 6, intervalMinutes: 0, levels: Object.fromEntries(kinds.map(k => [k, 'record'])),
    },
  }));
  return { packagePath, digest };
}

function exercise(mode, args, name) {
  const data = join(directory, mode);
  mkdirSync(join(data, 'config/framework'), { recursive: true });
  writeFileSync(join(data, 'config/framework/settings.json'), JSON.stringify(defaults));
  const env = { ...process.env, OPENDESK_DATA_DIR: data,
    WEBVIEW2_USER_DATA_FOLDER: join(data, 'webview'), TMP: data, TEMP: data };
  if (mode === 'modules') env.OPENDESK_MODULE_FIXTURES = fixtures;
  else delete env.OPENDESK_MODULE_FIXTURES;
  delete env.OPENDESK_COMPANION_PROVIDER_PACKAGE;
  delete env.OPENDESK_COMPANION_PROVIDER_SHA256;
  for (const key of ['OPENDESK_PYTHON', 'OPENDESK_WORKER_SOURCE', 'PYTHONPATH', 'PYTHONHOME']) delete env[key];
  if (mode === 'companion' && partner) {
    const provider = prepareCompanion(data);
    env.OPENDESK_COMPANION_PROVIDER_PACKAGE = provider.packagePath;
    env.OPENDESK_COMPANION_PROVIDER_SHA256 = provider.digest;
  }
  const result = spawnSync(executable, args, {
    env, cwd: data, windowsHide: true, encoding: 'utf8', timeout: mode === 'modules' ? 140000 : 65000,
  });
  if (result.error) throw result.error;
  const path = join(data, name);
  assert.ok(existsSync(path), mode + ' exited without a report, code ' + result.status);
  const report = JSON.parse(readFileSync(path, 'utf8'));
  console.log(mode, JSON.stringify(report));
  assert.equal(result.status, 0, report.error);
  assert.equal(report.status, 'passed');
  return report;
}

if (!companionOnly) {
  const core = exercise('core', ['--smoke-test'], 'smoke-result.json');
  assert.ok(core.frontendMounted && core.ipc && core.settingsRoundTrip);
  assert.equal(core.workerStopped, 'stopped');
  const modules = exercise('modules', ['--module-smoke'], 'module-smoke-result.json');
  assert.ok(modules.realIframeWorkerRoundTrip && modules.independentModuleUnchanged);
  assert.ok(modules.staleSessionRejected && modules.disabledExecutionRejected && modules.selectionPersisted);
  assert.equal(modules.recoveredAfterUiFailure.version, modules.baseline.version);
  assert.notEqual(modules.updated.pid, modules.newModule.pid);
  assert.ok(modules.moduleSurface.ownerSwitchClosesWindow && modules.moduleSurface.realIframeWorkerEcho);
}
const args = ['--companion-smoke', '--enable-companion'];
if (panelOnly) args.push('--panel-only');
const companion = exercise('companion', args, 'companion-smoke-result.json');
assert.ok(companion.companionImageReady);
if (panelOnly) {
  // Counting windows alone misses destruction followed by creation of a replacement.
  const hwnd = companion.panelTransitions?.[0]?.hwnd;
  assert.ok(Number.isSafeInteger(hwnd) && hwnd > 0, 'Missing smart panel HWND');
  assert.deepEqual(companion.panelTransitions, [
    { view: 'chat', visible: true, hwnd }, { view: 'chat', visible: false, hwnd },
    { view: 'feed', visible: true, hwnd }, { view: 'feed', visible: false, hwnd },
  ]);
  assert.ok(!('menuPanelReady' in companion), 'Panel test should not exercise the menu');
} else {
  assert.ok(companion.menuStaleGenerationRejected);
}
assert.equal(companion.smartPanelReadyAndReused, Boolean(partner));
