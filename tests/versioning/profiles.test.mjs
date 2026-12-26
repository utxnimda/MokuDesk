import assert from 'node:assert/strict';
import test from 'node:test';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readDistribution } from '../../scripts/distribution.mjs';
import { readProfiles, validateProfiles } from '../../scripts/build-edition.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');

test('edition profiles match public distribution allowlist and define minimal & minimal-dsh', () => {
  const profiles = readProfiles(root);
  assert.equal(profiles.schemaVersion, 1);
  assert.equal(profiles.defaultProfile, 'minimal');
  assert.deepEqual(profiles.profiles.minimal.modules, ['virtual-partner', 'companion-studio']);
  assert.deepEqual(profiles.profiles['minimal-dsh'].modules, ['virtual-partner', 'companion-studio', 'deepseek-harness']);
  assert.deepEqual(profiles.profiles.full.modules, [
    'virtual-partner', 'companion-studio', 'deepseek-harness', 't3-code', 'nimda-workspace', 'ue-launcher', 'game-assets',
  ]);
  assert.deepEqual(new Set(profiles.profiles.full.modules), new Set(readDistribution(root).publicModules));
});

test('edition profile validation rejects test fixtures, duplicates, and unknown modules', () => {
  const distribution = readDistribution(root);
  const base = {
    schemaVersion: 1,
    defaultProfile: 'minimal',
    profiles: {
      minimal: { label: 'Minimal', description: 'Core', modules: ['virtual-partner'] },
    },
  };
  assert.doesNotThrow(() => validateProfiles(base, distribution));
  assert.throws(() => validateProfiles({
    ...base,
    profiles: { minimal: { label: 'Bad', description: 'Fixture', modules: ['test-lab'] } },
  }, distribution));
  assert.throws(() => validateProfiles({
    ...base,
    profiles: { minimal: { label: 'Bad', description: 'Dup', modules: ['virtual-partner', 'virtual-partner'] } },
  }, distribution));
  assert.throws(() => validateProfiles({
    ...base,
    profiles: { minimal: { label: 'Bad', description: 'Unknown', modules: ['private-unknown'] } },
  }, distribution));
});
