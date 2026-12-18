import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = new URL('../../apps/framework/desktop/src-tauri/', import.meta.url);
const nsis = JSON.parse(readFileSync(new URL('tauri.conf.json', src), 'utf8')).bundle.windows.nsis;

function template() {
  assert.equal(nsis.template, 'installer.nsi', 'The stock maintenance page runs an unchecked uninstall command');
  assert.equal(nsis.installerHooks, 'installer-hooks.nsh');
  return readFileSync(new URL(nsis.template, src), 'utf8').replaceAll('\r', '');
}

function block(text, marker, terminator) {
  const parts = text.split('\n' + marker + '\n');
  assert.equal(parts.length, 2, marker);
  const body = parts[1].split('\n' + terminator);
  assert.ok(body.length > 1, terminator);
  return body[0];
}

function ordered(body, instructions) {
  let last = -1;
  for (const token of instructions) {
    const pos = body.indexOf(token);
    assert.ok(pos > last, 'Missing or misplaced ' + token);
    last = pos;
  }
}

test('maintenance never runs an old registered command and preserves mode selection', () => {
  const text = template();
  assert.doesNotMatch(text, /ReadRegStr .*"(?:UninstallString|MainBinaryName)"|ExecWait .*?\$R\d|reinst_uninstall|OldMainBinaryName/i);
  const init = block(text, 'Function .onInit', 'FunctionEnd');
  for (const mode of ['/P', '/NS', '/UPDATE']) assert.ok(init.includes('"' + mode + '"'));
  assert.match(init, /ReadRegStr .*"\$\{MANUPRODUCTKEY\}" ""/);
  assert.match(text, /!insertmacro MUI_PAGE_DIRECTORY/);
  assert.match(text, /!insertmacro MUI_PAGE_FINISH/);
  assert.match(text, /\$\{GetOptions\} \$CMDLINE "\/R"/);
  assert.match(text, /RequestExecutionLevel user/);
});

test('payload and uninstaller are staged before a single checked publication', () => {
  const install = block(template(), 'Section Install', 'SectionEnd');
  ordered(install, [
    '!insertmacro NSIS_HOOK_PREINSTALL', '!insertmacro CheckIfAppIsRunning',
    'InitPluginsDir', 'SetOutPath "$PLUGINSDIR\\payload"', 'File "${MAINBINARYSRCPATH}"',
    '    File /a "/oname=', '  ; Create file associations',
    'WriteUninstaller "$PLUGINSDIR\\payload\\uninstall.exe"', '!insertmacro MokuPublish',
    'WriteRegStr SHCTX "${MANUPRODUCTKEY}" "" $INSTDIR',
    'WriteRegStr SHCTX "${UNINSTKEY}" "Publisher" "${MANUFACTURER}"',
    '!insertmacro NSIS_HOOK_POSTINSTALL',
  ]);
  assert.doesNotMatch(install, /^\s*(?:Delete|Rename|RMDir)\b|(?:SetOutPath|CreateDirectory|WriteUninstaller|File).*?\$INSTDIR/im);
  assert.equal(install.match(/!insertmacro MokuPublish\b/g)?.length, 1);
});

test('uninstall delegates resource removal and protects app data, links and startup values', () => {
  const text = template();
  const uninstall = block(text, 'Section Uninstall', 'SectionEnd');
  ordered(uninstall, [
    '!insertmacro NSIS_HOOK_PREUNINSTALL', '!insertmacro CheckIfAppIsRunning',
    'Delete "$INSTDIR\\${MAINBINARYNAME}.exe"', '  ; Delete resources', '    ; MokuRemove "',
    '  ; Delete app associations', '!insertmacro MokuRemoveOwned', 'DeleteRegKey HKCU "${UNINSTKEY}"',
    '!insertmacro NSIS_HOOK_POSTUNINSTALL',
  ]);
  assert.deepEqual(text.match(/^[ \t]*Delete\s.*$/gmi)?.map(line => line.trim()), [
    'Delete "$INSTDIR\\${MAINBINARYNAME}.exe"',
  ]);
  assert.deepEqual(text.match(/^[ \t]*DeleteReg\w+\s.*$/gmi)?.map(line => line.trim()), [
    'DeleteRegKey HKCU "${UNINSTKEY}"',
  ]);
  assert.doesNotMatch(text, /^\s*RMDir\b|DeleteAppDataCheckbox|deleteAppData|UnpinShortcut|SetShortcutTarget/im);
});

test('WebView2 uses private temporary storage and quotes the verified download path', () => {
  const web = block(template(), 'Section WebView2', 'SectionEnd');
  assert.doesNotMatch(web, /\$TEMP\b|^\s*Delete\b/im);
  ordered(web, ['InitPluginsDir', '$PLUGINSDIR\\', 'NSISdl::download', 'ExecWait \'"$']);
});

test('both shortcut paths honor /NS and /UPDATE and only publish staged .lnk files', () => {
  const text = template();
  assert.equal(text.match(/^[ \t]*CreateShortcut /gmi)?.length, 2);
  for (const [kind, folder] of [['start', '$SMPROGRAMS'], ['desktop', '$DESKTOP']]) {
    const fn = block(text, 'Function ' + (kind === 'start' ? 'CreateStartShortcut' : 'CreateDesktopShortcut'), 'FunctionEnd');
    ordered(fn, ['$NoShortcutMode', '$UpdateMode',
      'CreateShortcut "$PLUGINSDIR\\' + kind + '.lnk" "$INSTDIR\\${MAINBINARYNAME}.exe"',
      '!insertmacro MokuShortcut ' + kind + ' "' + folder + '"']);
  }
});

test('rollback remains possible through registration, shortcut, and uninstall readback', () => {
  const raw = template();
  ordered(block(raw, 'Section Install', 'SectionEnd'), [
    'WriteUninstaller', '!insertmacro MokuPublish', '!insertmacro MokuExpect',
    '!insertmacro NSIS_HOOK_POSTINSTALL', 'Call CreateStartShortcut', 'Call CreateDesktopShortcut',
    '!insertmacro MokuCommit',
  ]);
  ordered(block(raw, 'Section Uninstall', 'SectionEnd'), [
    '!insertmacro MokuRemoveOwned', '!insertmacro MokuBeforeUnregister',
    'DeleteRegKey HKCU', '!insertmacro NSIS_HOOK_POSTUNINSTALL', '!insertmacro MokuCommit',
  ]);
  const hooks = readFileSync(new URL('installer-hooks.nsh', src), 'utf8');
  for (const code of [74, 76, 79, 82, 83]) {
    assert.match(hooks, new RegExp('SetErrorLevel ' + code + '\\s+!insertmacro MokuUndo'));
  }
});

test('preflight validates volume and space and originals survive until commit', () => {
  const guard = readFileSync(new URL('installer-guard.cpp', src), 'utf8');
  assert.match(guard, /GetDiskFreeSpaceExW/);
  assert.match(guard, /FileRenameInfo/);
  assert.match(guard, /NSIS_ACTION\(Rollback\)/);
  assert.match(guard, /NSIS_ACTION\(Commit\)/);
  assert.doesNotMatch(guard.slice(guard.indexOf('void remove()'), guard.indexOf('State state;')), /dispose\(target.file\)/);
});

test('maintenance lock and recovery run before any previous location or maintenance action', () => {
  const text = template();
  ordered(block(text, 'Function .onInit', 'FunctionEnd'), ['!insertmacro SetContext', 'Call MokuAcquire', 'ReadRegStr']);
  assert.match(block(text, 'Function un.onInit', 'FunctionEnd'), /Call un\.MokuAcquire/);
  assert.match(text, /"\/RECOVER"/);
  assert.match(text, /MokuGuard::Acquire \/NOUNLOAD/);
  assert.doesNotMatch(text, /ExecWait.*(?:UninstallString|uninstall\.exe)/i);
});

test('intent precedes destructive operations and the commit decision precedes cleanup', () => {
  const body = readFileSync(new URL('installer-guard.cpp', src), 'utf8');
  ordered(body.slice(body.indexOf('void retire(Target')), ['journal.retire(', 'backups.back().moveTo(']);
  ordered(body.slice(body.indexOf('void commit()')), ['saved.verify()', 'journal.decide(', 'committed = true', 'dispose(item.file)']);
  ordered(body.slice(body.indexOf('NSIS_ACTION(Expect)')), ['state.saved.expect(', 'journal.expect(']);
  ordered(body.slice(body.indexOf('NSIS_ACTION(BeforeUnregister)')), ['markRemoval()', 'journal.unregister(']);
});

test('the checked build binds the journal implementation and isolated fault probes stay private', () => {
  const manifest = readFileSync(new URL('installer-manifest.mjs', src), 'utf8');
  assert.match(manifest, /journalSha256: sha\(read\(join\(here, 'installer-journal.h'/);
  const log = readFileSync(new URL('installer-journal.h', src), 'utf8');
  assert.match(log, /FlushFileBuffers/);
  assert.match(log, /#ifdef MOKU_PRIVATE_TEST[\s\S]*?ExitProcess\(92\)/);
});

test('loss of complete trailing frames cannot turn a committed cleanup into rollback', () => {
  const log = readFileSync(new URL('installer-journal.h', src), 'utf8');
  ordered(log.slice(log.indexOf('void append(Frame')), ['FlushFileBuffers(file.h)', 'sealTail()']);
  ordered(log.slice(log.indexOf('void Journal::recover')), ['checkTail(', 'if (committed) {', 'dispose(h)']);
  assert.match(log, /FlushFileBuffers\(lease.h\)/);
});

test('reuse checked digests only while pinned and still validate publication, undo and commit', () => {
  const source = readFileSync(new URL('installer-guard.cpp', src), 'utf8');
  const retire = source.slice(source.indexOf('void retire(Target'), source.indexOf('void retireHost'));
  assert.doesNotMatch(retire, /digest\(target\.file\)/);
  ordered(retire, ['identity(target.file, target.path)', 'target.hash', 'journal.retire(', 'moveTo(destination)']);
  const stage = source.slice(source.indexOf('void stage('), source.indexOf('void retire(Target'));
  ordered(stage, ['inspect(path, true)', 'digest(file)', 'hash == item.digest', 'FileDispositionInfo', 'prepare(bytes)']);
  assert.match(source, /publishTo\(path\)/);
  const copy = source.slice(source.indexOf('Handle publish('), source.indexOf('void relocate('));
  ordered(copy, ['ReadFile(source.h', 'WriteFile(target.h', 'FlushFileBuffers', 'digest(target)', 'rememberAddition(']);
  ordered(source.slice(source.indexOf('void pinForReadback()')), ['inspect(at, false)', 'validate();']);
  ordered(source.slice(source.indexOf('void undo()')), ['validate();', 'dispose(file)']);
  const commit = source.slice(source.indexOf('void commit()'));
  assert.match(commit, /for \(const auto& item : additions\)[\s\S]*?item\.validate\(\);[\s\S]*?for \(const auto& item : backups\)[\s\S]*?item\.validate\(\);[\s\S]*?journal\.decide\(\)/);
});

test('temporary images require loaded-module evidence, a protected receipt and an idle exclusive handle', () => {
  const manifest = readFileSync(new URL('installer-manifest.mjs', src), 'utf8');
  assert.ok(manifest.includes("scratchSha256: sha(read(join(here, 'installer-scratch.h'))"));
  const guard = readFileSync(new URL('installer-guard.cpp', src), 'utf8');
  ordered(guard.slice(guard.indexOf('NSIS_ACTION(Acquire)')), ['journal.acquire(', 'scratch::', 'journal.recover(']);
  const scratch = readFileSync(new URL('installer-scratch.h', src), 'utf8');
  for (const name of ['MokuGuard.dll', 'System.dll', 'Un.exe']) assert.ok(scratch.includes(name));
  assert.match(scratch, /GetMappedFileNameW/);
  assert.match(scratch, /WaitForSingleObject/);
  assert.match(scratch, /GENERIC_READ \| DELETE, 0/);
  assert.match(scratch, /\.protect\(/);
  assert.doesNotMatch(scratch, /DeleteFile|RemoveDirectory|MoveFile|TerminateProcess|ShellExecute|CreateProcess|\\\*\.tmp/);
});
