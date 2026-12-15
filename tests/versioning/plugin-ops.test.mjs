import assert from 'node:assert/strict';
import test from 'node:test';
import { bumpSemver, parseFlags, resolveModuleId } from '../../scripts/plugin-ops.mjs';

test('plugin-ops parses CLI flags and module aliases deterministically', () => {
  const { flags, positionals } = parseFlags(['extra', '--id', 'dsh', '--type=minor', '--dry-run']);
  assert.deepEqual({ ...flags }, { id: 'dsh', type: 'minor', 'dry-run': true });
  assert.deepEqual(positionals, ['extra']);
  assert.equal(resolveModuleId('dsh'), 'deepseek-harness');
  assert.equal(resolveModuleId('t3'), 't3-code');
  assert.equal(resolveModuleId('t3code'), 't3-code');
  assert.equal(resolveModuleId('media-manager'), 'nimda-workspace');
  assert.equal(resolveModuleId('virtual-partner'), 'virtual-partner');
  assert.throws(() => resolveModuleId(''), /--id/);
});

test('plugin-ops bumps semantic versions cleanly and rejects invalid inputs', () => {
  assert.equal(bumpSemver('0.6.1', 'patch'), '0.6.2');
  assert.equal(bumpSemver('0.6.1', 'minor'), '0.7.0');
  assert.equal(bumpSemver('0.6.1', 'major'), '1.0.0');
  assert.throws(() => bumpSemver('0.6.1', 'weird'), /patch/);
  assert.throws(() => bumpSemver('v1.0', 'patch'), /语义版本/);
});
