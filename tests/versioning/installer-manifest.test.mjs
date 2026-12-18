import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const desktop = fileURLToPath(new URL('../../apps/framework/desktop/src-tauri/', import.meta.url));
const script = join(desktop, 'installer-manifest.mjs');
const hooks = join(desktop, 'installer-hooks.nsh');
const sha = data => createHash('sha256').update(data).digest('hex');
const check = '!insertmacro CheckIfAppIsRunning "$INSTDIR\\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"';
const worker = 'opendesk-worker.exe';
const entries = ['bundled-modules/app-manifest.json', '_internal/runtime.dll', worker];
function fixture(t) {
  const folder = mkdtempSync(join(tmpdir(), 'installer test '));
  t.after(() => rmSync(folder, { recursive: true, force: true }));
  const write = (path, data) => writeFileSync(join(folder, path), data);
  mkdirSync(join(folder, 'bundled-modules'));
  mkdirSync(join(folder, '_internal'));
  for (const file of ['opendesk.exe', ...entries]) write(file, 'bytes-' + file);
  const lines = [
    '!include "utils.nsh"', `!include "${hooks}"`, '!define VERSION "1.8.0"',
    '!define PRODUCTNAME "MokuDesk"', '!define INSTALLMODE "currentUser"', '!define ARCH "x64"',
    '!define MAINBINARYNAME "opendesk"', `!define MAINBINARYSRCPATH "${join(folder,'opendesk.exe')}"`,
    'Section Install', '!insertmacro NSIS_HOOK_PREINSTALL', check, 'SetOutPath "$PLUGINSDIR\\payload"',
    'File "${MAINBINARYSRCPATH}"', ...entries.map(file =>
      `File /a "/oname=${file.replaceAll('/', '\\')}" "${join(folder,file)}"`),
    'WriteUninstaller "$PLUGINSDIR\\payload\\uninstall.exe"', '!insertmacro MokuPublish',
    '!insertmacro NSIS_HOOK_POSTINSTALL','!insertmacro MokuCommit','SectionEnd',
    'Section Uninstall','!insertmacro NSIS_HOOK_PREUNINSTALL',check,
    'Delete "$INSTDIR\\${MAINBINARYNAME}.exe"',
    ...entries.map(file => `; MokuRemove "${file.replaceAll('/', '\\')}"`),
    '!insertmacro MokuRemoveOwned', '!insertmacro MokuBeforeUnregister','!insertmacro NSIS_HOOK_POSTUNINSTALL','!insertmacro MokuCommit','SectionEnd',
  ];
  return { folder, write, lines, input: lines.join('\r\n') };
}

test('existing uninstall guard cannot stand in for the build manifest guard', t => {
  const { folder, input, lines, write } = fixture(t);
  const path = join(folder, 'installer.nsi');
  write('installer.nsi', input.replace('!insertmacro MokuRemoveOwned', 'Delete "$INSTDIR\\other.dll"\n!insertmacro MokuRemoveOwned'));
  const result = spawnSync(process.execPath, [join(desktop, 'check-uninstall.mjs'), path, String(lines.lastIndexOf(check)+1)]);
  assert.notEqual(result.status, 0, 'a full installer with an extra deletion passed the packaging guard');
});

test('inventory hashes NSIS input bytes and keeps the generated uninstaller separate', async t => {
  const { collectPayload } = await import('../../apps/framework/desktop/src-tauri/installer-manifest.mjs');
  const { folder, input, write } = fixture(t);
  const manifest = () => collectPayload(input, folder);
  assert.deepEqual(manifest(), ['opendesk.exe', ...entries].map((path, i) => ({
    path, kind: ['host','bundled','runtime','worker'][i], bytes: ('bytes-' + path).length, sha256: sha('bytes-' + path),
  })));
  const before = manifest();
  write('_internal/runtime.dll', 'changed');
  assert.notDeepEqual(manifest(), before);
  assert.doesNotMatch(JSON.stringify(before), /installer test/);
});

test('layout drift, ambiguous names and unmatched install or removal operations fail closed', async t => {
  const { collectPayload } = await import('../../apps/framework/desktop/src-tauri/installer-manifest.mjs');
  const { input, folder, lines } = fixture(t);
  const del = '; MokuRemove "_internal\\runtime.dll"';
  const copy = lines.find(line => line.includes('/oname=_internal'));
  const cases = [
    input.replace(`!include "${hooks}"`, ''), input.replace('!include "utils.nsh"', ''),
    input.replace('NSIS_HOOK_POSTINSTALL', 'UNUSED'), input.replace('NSIS_HOOK_PREUNINSTALL', 'UNUSED'),
    input.replace(check, ''), input.replace('MAINBINARYNAME "opendesk"', 'MAINBINARYNAME "renamed"'),
    input.replace(del, ''), input.replace(copy, ''), input.replace(del, del+'\n'+del),
    input.replace(del, del+'\nDelete "$INSTDIR\\private.txt"'), input.replace(del, del+'\nDelete /REBOOTOK "$INSTDIR\\*.dll"'),
    input.replace(del, del+'\nRMDir /r "$INSTDIR"'), input.replace('WriteUninstaller', '; WriteUninstaller'),
    input.replace(copy, copy+'\n'+copy.replace('runtime.dll', 'Runtime.dll')),
    input.replaceAll('_internal\\runtime.dll', '_internal\\..\\user.txt'),
    input.replaceAll('_internal\\runtime.dll', '_internal\\CON.dll'),
    input.replaceAll('_internal\\runtime.dll', '_internal\\$0.dll'),
    input.replace('SetOutPath "$PLUGINSDIR\\payload"', 'SetOutPath $INSTDIR'),
    input.replace('!insertmacro MokuPublish', 'Delete "$INSTDIR\\$OldMainBinaryName"'),
    input.replace('!insertmacro MokuCommit', ''), input.replace('!insertmacro MokuBeforeUnregister', ''),
    input.replace('!insertmacro MokuRemoveOwned', 'Delete "$INSTDIR\\uninstall.exe"'), input.replace('File /a', 'File /r'),
    input.replace('Section Install', '!define MOKU_ISOLATED_BUILD 1\nSection Install'),
    input + '\nFunction .onInit\n' + del + '\nFunctionEnd',
    input + '\nSection WebView2\n' + copy + '\nSectionEnd',
    input.replace(del, del + '\nRMDir /REBOOTOK "$INSTDIR\\_internal\\private"'),
    input.replace(copy, 'CreateDirectory "$INSTDIR\\_internal\\extra"\n' + copy),
  ];
  for (const [i, sample] of cases.entries()) {
    assert.notEqual(input, sample);
    assert.throws(() => collectPayload(sample, folder), undefined, 'accepted mutation ' + i);
  }
});

test('receipt is populated from the checked payload and completed after registration readback', () => {
  const source = readFileSync(hooks, 'utf8');
  assert.match(source, /!finalize .*finalize /);
  assert.match(source, /!insertmacro MokuCapturePrior/);
  const post = source.split('!macro NSIS_HOOK_POSTINSTALL')[1].split('!macroend')[0];
  assert.ok(post.indexOf('!insertmacro MokuRecordFiles') > post.indexOf('moku_registration_ok:'));
  assert.match(source, /WriteRegStr SHCTX ".*" "MokuFile\./);
  assert.match(source, /ReadRegStr .* "MokuReceipt"/);
  assert.doesNotMatch(source.split('!macro NSIS_HOOK_PREUNINSTALL')[1], /MokuFile\.|MokuReceipt/);
});

test('reinstall invalidates a prior complete receipt after occupancy checks and before copying', () => {
  const source = readFileSync(hooks, 'utf8');
  const check = source.split('!macro CheckIfAppIsRunning')[1].split('!macroend')[0];
  const installOnly = source.split('!macro MokuPublish')[1].split('!macroend')[0];
  assert.match(installOnly, /MokuGuard::Stage[\s\S]*ReadRegStr .*"MokuReceipt"[\s\S]*"v1\|"[\s\S]*WriteRegStr .*"MokuReceipt" "pending"/);
  assert.ok(check.split('Goto +2')[1].includes('!insertmacro MokuCapturePrior'));
  assert.ok(installOnly.indexOf('MokuGuard::Publish') > installOnly.indexOf('"pending"'));
  assert.doesNotMatch(check.split('Goto +2')[0], /MokuReceipt/);
});

test('directory identity compares the numeric directory mask with the decimal IntOp result', () => {
  const source = readFileSync(hooks, 'utf8');
  const directory = source.split('!ifdef MOKU_RECORD_DIRECTORY')[1].split('!else')[0];
  // LogicLib == is StrCmp. It rejects "16" when the operand is written as "0x10".
  assert.match(directory, /\$\{If\}\s+\$6\s+(?:=\s+0x10|==?\s+16)\s*$/);
});

test('Tauri NSIS and restored host digests differ only by the single bundle tag', async () => {
  const { hostDigests } = await import('../../apps/framework/desktop/src-tauri/installer-manifest.mjs');
  const built = Buffer.from('start__TAURI_BUNDLE_TYPE_VAR_NSSend');
  const restored = Buffer.from('start__TAURI_BUNDLE_TYPE_VAR_UNKend');
  const expected = { sha256: sha(built), portableSha256: sha(restored) };
  assert.deepEqual(hostDigests(built), expected);
  assert.deepEqual(hostDigests(restored, true), expected);
  assert.notDeepEqual(hostDigests(Buffer.from(restored.toString() + '!'), true), expected);
  assert.throws(() => hostDigests(Buffer.concat([restored, restored]), true));
  assert.throws(() => hostDigests(Buffer.from('no tag'), true));
  assert.deepEqual(hostDigests(Buffer.from('no tag')), {sha256: sha('no tag')});
});

test('legacy or malformed build receipts cannot authorize reuse', async t => {
  const { verifyInstallerBuild } = await import('../../apps/framework/desktop/src-tauri/installer-manifest.mjs');
  const { folder, write } = fixture(t);
  write('setup.exe', 'unknown');
  assert.throws(() => verifyInstallerBuild(folder, join(folder,'setup.exe'), '1.8.0'));
  const target = 'apps/framework/desktop/src-tauri/target/release/nsis/x64';
  mkdirSync(join(folder,target), {recursive:true});
  write(target + '/installer-manifest.json', JSON.stringify({schemaVersion:1, installerSha256: sha('unknown')}));
  assert.throws(() => verifyInstallerBuild(folder, join(folder,'setup.exe'), '1.8.0'));
});


test('guard pins resources before host deletion and receipt invalidation', () => {
  const macro = readFileSync(hooks, 'utf8').split('!macro CheckIfAppIsRunning')[1].split('!macroend')[0];
  const [remove, install] = macro.split('Goto +2');
  assert.match(remove, /!insertmacro MokuPreflight uninstall[\s\S]*MokuGuard::RetireHost/);
  assert.match(install, /!insertmacro MokuPreflight install[\s\S]*MokuCapturePrior/);
});
