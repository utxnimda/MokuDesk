"""Exercise current-user registration using trusted local Tauri/NSIS artifacts on Windows x64."""
import argparse
import configparser
from contextlib import contextmanager
import ctypes
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
import winreg
import zipfile

from nsis_observations import (digest, observe_file, observe_tree, shortcut_paths, verify_isolated_manifest,
                               verify_receipt, windows_host_identity)


VIEWS = (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)
UNINSTALL = r'Software\Microsoft\Windows\CurrentVersion\Uninstall'
HOST_ID = 'MokuHostIdentity'
HOOKS = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'


def read(key, name='', view=VIEWS[0], *, root=winreg.HKEY_CURRENT_USER):
    try:
        with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as k:
            return winreg.QueryValueEx(k, name)[0]
    except FileNotFoundError:
        return None


def absent(key, *, root=winreg.HKEY_CURRENT_USER):
    for view in VIEWS:
        try:
            with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view):
                return False
        except FileNotFoundError:
            continue
    return True


def run(path, *args, cwd):
    # Solid compression of the two portable inputs can exceed two minutes on
    # a busy build machine. Keep the installer and uninstaller deadlines intact.
    timeout = 300 if Path(path).name.lower() == 'makensis.exe' else 120
    subprocess.run([str(path), *args], cwd=cwd, check=True, timeout=timeout,
                   env={**os.environ, 'TEMP': str(cwd), 'TMP': str(cwd)},
                   creationflags=subprocess.CREATE_NO_WINDOW)


def checked_template(template):
    """Tauri leaves conditional macro calls in the template even when hooks are disabled."""
    text = template.read_text('utf-8-sig')
    includes = re.findall(r'^[ \t]*!include "([^"\r\n]*installer-hooks\.nsh)"[ \t]*$', text, re.M)
    if len(includes) != 1:
        raise ValueError('Expected one installer-hooks.nsh include in the generated template')
    included = template.parent / includes[0]
    if not included.is_file() or included.read_text('utf-8-sig') != HOOKS.read_text('utf-8-sig'):
        raise ValueError('Missing or outdated installer-hooks.nsh, regenerate the NSIS template')
    for phase in ('PREINSTALL', 'POSTINSTALL', 'POSTUNINSTALL'):
        if not re.search(rf'^[ \t]*!insertmacro NSIS_HOOK_{phase}[ \t]*$', text, re.M):
            raise ValueError(f'Missing NSIS_HOOK_{phase} invocation')
    # The project overrides the Tauri macro after utils.nsh defines it.
    utils = re.findall(r'^[ \t]*!include "utils\.nsh"[ \t]*$', text, re.M)
    if len(utils) != 1 or text.index(utils[0]) > text.index(includes[0]):
        raise ValueError('Expected utils.nsh before the CheckIfAppIsRunning override')
    check = r'!insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"'
    pre_uninstall = '!insertmacro NSIS_HOOK_PREUNINSTALL'
    if sum(line.strip() == pre_uninstall for line in text.splitlines()) != 1:
        raise ValueError('Expected one NSIS_HOOK_PREUNINSTALL invocation')
    for phase, operation in (('Install', 'File "${MAINBINARYSRCPATH}"'),
                             ('Uninstall', r'Delete "$INSTDIR\${MAINBINARYNAME}.exe"')):
        body = text.partition(f'\nSection {phase}\n')[2].partition('\nSectionEnd')[0]
        lines = [line.strip() for line in body.splitlines()]
        if lines.count(check) != 1 or operation not in lines or lines.index(check) > lines.index(operation):
            raise ValueError(f'Expected CheckIfAppIsRunning before the {phase} host file operation')
        if phase == 'Uninstall' and pre_uninstall not in lines[:lines.index(check)]:
            raise ValueError('Expected NSIS_HOOK_PREUNINSTALL before the uninstall file check')
    return text


def file_fixture(text, path, template, bad_version):
    """Test only control flow on a machine that denies registry writes. Never a Windows pass."""
    def include_hooks(match):
        hooks = template.parent / match.group(1)
        return hooks.read_text('utf-8-sig')

    text = re.sub(r'^\s*!include "([^"]*installer-hooks\.nsh)"', include_hooks, text, flags=re.M)
    # The INI has no HKCU ACL. Keep the post-install validation against the same fixture.
    # Keep inventory collection in PREINSTALL. Skip only its registry permission probes.
    text, probes = re.subn(r'^\s*!insertmacro MokuCheckRegistrationKey "\${(?:MANUPRODUCTKEY|UNINSTKEY)}"$',
                           '\n    ; no HKCU access check in file fixture', text, flags=re.M)
    assert probes == 2
    text = text.replace('!insertmacro NSIS_HOOK_POSTUNINSTALL', '; observer checks the INI section instead')

    def substitute(match):
        command, dest, name = match.groups()
        action = 'ReadINIStr ' + dest.strip() if command == 'ReadRegStr' else 'WriteINIStr'
        return f'{action} "{path}" "{name}"'

    text = re.sub(r'(ReadRegStr|WriteRegStr|WriteRegDWORD) (\$\w+ )?SHCTX "(\${(?:UNINSTKEY|MANUPRODUCTKEY)})"',
                  substitute, text)
    for section in ('${MANUPRODUCTKEY}', '${UNINSTKEY}'):
        text = text.replace(f'"{section}" ""', f'"{section}" "Default"')
    # ReadINIStr removes a matching pair of outer quotes. Store another pair for
    # the actual quoted paths expected by the registration readback checks.
    text = re.sub(r'^( +WriteINIStr .* "(?:InstallLocation|UninstallString)" )(".*")$',
                  lambda m: m[1] + '"' + "'" + m[2][1:-1] + "'" + '"', text, flags=re.M)
    if bad_version:
        original = f'WriteINIStr "{path}" "${{UNINSTKEY}}" "DisplayVersion" "${{VERSION}}"'
        expected = '!insertmacro MokuExpect "DisplayVersion" "${VERSION}"'
        for operation in (expected, original):
            assert text.count(operation) == 1, 'Expected an announced DisplayVersion write'
            text = text.replace(operation, operation.replace('${VERSION}', '0.0.0'))
    text = re.sub(r'DeleteRegKey (?:HKCU|HKLM|SHCTX) "\${UNINSTKEY}"',
                  lambda _: f'DeleteINISec "{path}" "${{UNINSTKEY}}"', text)
    # The fixture has no autostart, language preference or system shortcuts to remove.
    text = re.sub(r'^ +DeleteReg(?:Value|Key) .*$', '', text, flags=re.M)
    assert not re.search(r'^ +WriteReg', text, flags=re.M)
    return text


@contextmanager
def registry_root(private_file, product):
    """Only the explicit private test uses a new application hive, never a mounted user hive."""
    if private_file is None:
        yield winreg.HKEY_CURRENT_USER
        return
    assert not private_file.exists() and private_file.parent.name == product
    handle = ctypes.c_void_p()
    load = ctypes.WinDLL('advapi32').RegLoadAppKeyW
    load.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32,
                     ctypes.c_uint32, ctypes.c_uint32]
    load.restype = ctypes.c_long
    error = load(str(private_file), ctypes.byref(handle), winreg.KEY_READ | winreg.KEY_WRITE, 0, 0)
    if error:
        raise ctypes.WinError(error)
    try:
        with winreg.CreateKeyEx(handle.value, UNINSTALL, 0, winreg.KEY_WRITE) as parent:
            winreg.SetValueEx(parent, 'TestOwner', 0, winreg.REG_SZ, product)
        assert read(UNINSTALL, 'TestOwner', root=handle.value) == product
        yield handle.value
        assert read(UNINSTALL, 'TestOwner', root=handle.value) == product
    finally:
        winreg.CloseKey(handle.value)


def isolate_test_registry(text, private_file):
    # Only these two disposable binaries see this mapping, until each process exits.
    # Keep Tauri's real registration commands, pre-install check and post-install readback.
    # Require the unique marker before either installer can touch files or registration.
    setup = r'''  Push $0
  Push $1
  System::Call 'advapi32::RegLoadAppKeyW(w "@HIVE@", *p .r0, i 0x2001f, i 0, i 0) i.r1'
  StrCmp $1 0 +3
    SetErrorLevel 75
    Abort
  System::Call 'advapi32::RegOverridePredefKey(p 0x80000001, p r0) i.r1'
  System::Call 'advapi32::RegCloseKey(p r0)'
  StrCmp $1 0 +3
    SetErrorLevel 75
    Abort
  ReadRegStr $1 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall" "TestOwner"
  StrCmp $1 "${PRODUCTNAME}" +3
    SetErrorLevel 75
    Abort
  Pop $1
  Pop $0
'''.replace('@HIVE@', str(private_file))
    for start in ('Function .onInit\n', 'Function un.onInit\n'):
        assert text.count(start) == 1
        text = text.replace(start, start + setup)
    return text


def test_compression(text, isolated):
    """Allow faster repacking only for explicit INI or private registry exercises."""
    if not isolated or os.environ.get('MOKU_TEST_FAST_NSIS') != '1':
        return text
    original = 'SetCompressor /SOLID "lzma"'
    if text.count(original) != 1:
        raise ValueError('Unexpected NSIS compressor')
    return text.replace(original, 'SetCompressor /SOLID "zlib"')


def build(template, stage, source, product, target, fixture, bad_version, private_file, inject_faults=False,
          observe_busy=False, observe_recreation=False, observe_replacement=False, *, observer=None,
          private_profile=None, probe_directory=False, probe_cleanup=False, measure=False):
    text = checked_template(template)
    # Validate the original, before replacing the two resource lists with portable inputs.
    run('node', HOOKS.with_name('installer-manifest.mjs'), 'check-template', template, cwd=stage)
    text = test_compression(text, private_file is not None or fixture is not None)
    text, count = re.subn(r'^([ \t]*!include "utils\.nsh"[ \t]*)$', r'\1\n!define MOKU_ISOLATED_BUILD 1',
                          text, flags=re.M)
    assert count == 1
    if private_file:
        assert private_file.parent == stage and private_file.is_file(), 'Prepare the private hive before packaging'
    version = json.loads((source / 'bundled-modules/app-manifest.json').read_text('utf-8'))['hostVersion']
    assert re.fullmatch(r'\d+\.\d+\.\d+', version)
    build_dir = stage / version
    build_dir.mkdir()
    for include in template.parent.glob('*.nsh'):
        shutil.copyfile(include, build_dir / include.name)
    main = build_dir / (product + '.exe')
    shutil.copyfile(source / 'MokuDesk.exe', main)
    output = build_dir / 'setup.exe'
    assert '!define INSTALLMODE "currentUser"' in text and '!define ARCH "x64"' in text
    for key, value in dict(PRODUCTNAME=product, MANUFACTURER=product, MAINBINARYNAME=product,
                           MAINBINARYSRCPATH=main, BUNDLEID='test.local.' + product.lower(),
                           VERSION=version, VERSIONWITHBUILD=version + '.0',
                           INSTALLWEBVIEW2MODE='skip', OUTFILE=output).items():
        text, count = re.subn('^!define ' + key + ' "[^"]*"', lambda _: f'!define {key} "{value}"',
                              text, flags=re.M)
        assert count == 1, key
    resources = sorted(str(p.relative_to(source)) for p in source.rglob('*')
                       if p.is_file() and p != source / 'MokuDesk.exe')
    assert all(re.fullmatch(r'[\w.\\-]+', name) and '..' not in name for name in resources)
    begin = text.index('    File /a "/oname=')
    end = text.index('  ; Create file associations', begin)
    text = text[:begin] + ''.join(f'    File /a "/oname={name}" "{source / name}"\n'
                                 for name in resources) + text[end:]
    begin = text.index('  ; Delete resources')
    end = text.index('  ; Delete app associations', begin)
    text = text[:begin] + ''.join(f'    ; MokuRemove "{name}"\n' for name in resources) + text[end:]
    assert 'net.nimda.opendesk' not in text and 'MokuDesk' not in text.replace(str(source), '')
    # Abort before any file operation if the installer ever resolves a different location.
    # The upgrade gets no /D, so Tauri must restore the original path from HKCU itself.
    guard = '  StrCmp "$INSTDIR" "' + str(target) + '" +3\n  SetErrorLevel 71\n  Abort\n'
    for instruction in ['Section Install\n', 'Section Uninstall\n']:
        assert text.count(instruction) == 1
        text = text.replace(instruction, instruction + guard)
    instrumented = observe_busy or observe_recreation or observe_replacement or private_profile is not None
    if fixture or instrumented:
        # Retain the original build tools when inlining the hook for test probes.
        text, count = re.subn(r'^[ \t]*!include "[^"\r\n]*installer-hooks\.nsh"[ \t]*$',
                              r'; MOKU_INLINE_BEGIN\n\g<0>\n; MOKU_INLINE_END', text, flags=re.M)
        assert count == 1
    if fixture:
        text = f'!define MOKU_INI_FILE "{fixture}"\n' + file_fixture(text, fixture, template, bad_version)
    if private_file:
        text = isolate_test_registry(text, private_file)
        text = f'!define MOKU_PRIVATE_GUARD_REPORT "{stage / "guard-errors.log"}"\n' + text
    if instrumented:
        assert private_file and not fixture
        source_text = HOOKS.read_text('utf-8-sig')
    if private_profile is not None:
        assert not (observe_busy or observe_recreation or observe_replacement or inject_faults)
        assert private_profile == stage / 'profile' and private_profile.resolve() == private_profile
        observed = source_text
        for macro, folder in (('$SMPROGRAMS', 'Programs'), ('$DESKTOP', 'Desktop'),
                              ('$LOCALAPPDATA', 'Local'), ('$APPDATA', 'Roaming')):
            location = private_profile / folder
            assert location.is_dir() and location.resolve() == location
            observed = observed.replace(macro, str(location))
            text = text.replace(macro, str(location))
            assert macro not in text and macro not in observed
    if measure:
        assert private_file and private_profile and not (fixture or probe_cleanup or probe_directory)
        from nsis_performance import instrument
        text, observed = instrument(text, observed, stage)
    if probe_cleanup:
        assert private_file and private_profile and not fixture and not probe_directory
        commit = '  !insertmacro MokuCommit\n'
        assert text.count(commit) == 2
        # Make only this fresh private installation's backup nonempty. Never
        # place an observer file where an original could be overwritten.
        text = text.replace(commit, r'''  FindFirst $0 $1 "$INSTDIR\.moku-backup-*"
  FindClose $0
  StrCmp $1 "" +3
    FileOpen $0 "$INSTDIR\$1\observer.ok" a
    FileClose $0
''' + commit, 1)
    if probe_directory:
        assert private_file and private_profile and not fixture
        # Exercise real non-silent page selection without sending input to the
        # desktop. Skip welcome, cancel before installation, leave /P intact.
        page = '!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive\n!insertmacro MUI_PAGE_DIRECTORY'
        assert text.count(page) == text.count('Function SkipIfPassive\n') == 1
        text = text.replace(page, page.replace('SkipIfPassive', 'ProbeDirectory'))
        text = text.replace('Function SkipIfPassive\n', r'''Function ProbeDirectory
  ${If} $PassiveMode = 1
    Call SkipIfPassive
  ${EndIf}
  FileOpen $0 "@CANCEL@" w
  FileClose $0
  SetErrorLevel 2
  Quit
FunctionEnd

Function SkipIfPassive
  ShowWindow $HWNDPARENT ${SW_HIDE}
  ${If} $PassiveMode != 1
    Abort
  ${EndIf}
'''.replace('@CANCEL@', str(stage / 'cancel-directory.ok')))
    if observe_busy:
        # Only the isolated package signals when its child actually observes contention.
        marker = stage / 'host-busy.signal'
        assert source_text.count('Sleep 100\n') == 1
        observed = source_text.replace('Sleep 100\n', f'''IfFileExists "{marker}" +3
        FileOpen $2 "{marker}" w
        FileClose $2
        Sleep 100
''')
        gate = '    !insertmacro MokuPreflight uninstall\n'
        assert observed.count(gate) == 1
        observed = observed.replace(gate, f'''    Push $0
    FileOpen $0 "{stage / 'uninstall-preflight.signal'}" w
    FileClose $0
    Pop $0
''' + gate)
        # Stop after the successful check, so the observer can open the main
        # binary before the first delete. Only this private test has the gate.
        after_check = '    Pop $4\n    Pop $3\n    Pop $2\n    Pop $1\n    Pop $0\n    Pop $R0\n'
        assert observed.count(after_check) == 1
        observed = observed.replace(after_check, f'''    ${{If}} ${{FileExists}} "{stage / 'late-reader.arm'}"
      FileOpen $2 "{stage / 'late-reader.ready'}" w
      FileClose $2
      StrCpy $1 0
      ${{DoUntil}} ${{FileExists}} "{stage / 'late-reader.locked'}"
        IntOp $1 $1 + 1
        ${{If}} $1 > 200
          SetErrorLevel 80
          Abort
        ${{EndIf}}
        Sleep 50
      ${{Loop}}
    ${{EndIf}}
''' + after_check)
    elif observe_recreation:
        # Publish a closed, unrelated file after confirmed removal, before control
        # returns to Tauri. Rename never overwrites an existing destination.
        after_delete = '    ${EndIf}\n    Pop $1\n    Pop $0\n'
        assert source_text.count(after_delete) == 1
        observed = source_text.replace(after_delete, after_delete + f'''    ClearErrors
    Rename "{stage / 'replacement.bin'}" "${{executablePath}}"
    IfErrors 0 +3
      SetErrorLevel 81
      Abort
''')
    elif observe_replacement:
        # Swap only after the uninstaller has passed its occupancy check.
        # A retry sees the replacement from the start, with no further injection.
        before_delete = '    !define MOKU_UNINSTALL_DELETE_CHECKED\n'
        assert source_text.count(before_delete) == 1
        observed = source_text.replace(before_delete, before_delete + f'''    ${{If}} ${{FileExists}} "{stage / 'incoming.bin'}"
      ClearErrors
      Rename "${{executablePath}}" "{stage / 'original.bin'}"
      Rename "{stage / 'incoming.bin'}" "${{executablePath}}"
      IfErrors 0 +3
        SetErrorLevel 81
        Abort
    ${{EndIf}}
''')
    if instrumented:
        text, count = re.subn(r'^[ \t]*!include "[^"\r\n]*installer-hooks\.nsh"[ \t]*$',
                              lambda _: observed, text, flags=re.M)
        assert count == 1
    if fixture or instrumented:
        for script in ('check-uninstall.mjs', 'installer-manifest.mjs'):
            text = text.replace('${__FILEDIR__}\\' + script, str(HOOKS.with_name(script)))
    if inject_faults:
        assert private_file and not fixture and inject_faults in ('publisher', 'leftover')
        marker = stage / 'registration-fault.arm'
        if inject_faults == 'publisher':
            # Declare the deliberately bad write to rollback too. An undeclared
            # value must be treated as an external conflict and preserved.
            field = '"Publisher" "${MANUFACTURER}"'
            write = 'WriteRegStr SHCTX "${UNINSTKEY}" ' + field
            expect = '!insertmacro MokuExpect ' + field
            pair = re.escape(expect) + r'\n[ \t]*' + re.escape(write)
            def conditional(match):
                correct = match.group(0)
                wrong = correct.replace('${MANUFACTURER}', 'WrongPublisher')
                return f'${{If}} ${{FileExists}} "{marker}"\n    {wrong}\n  ${{Else}}\n    {correct}\n  ${{EndIf}}'
            text, count = re.subn(pair, conditional, text)
            assert count == 1, 'Expected an announced Publisher write'
        else:
            remove = 'DeleteRegKey HKCU "${UNINSTKEY}"'
            assert text.count(remove) == 1
            text = text.replace(remove, f'IfFileExists "{marker}" +2\n  {remove}')
    # /S starts a separate uninstaller. Its parent can return 0 before the child fails.
    assert 'Function un.onUninstSuccess' not in text
    assert 'Function un.onUninstFailed' not in text
    receipt = stage / f'uninstalled-{version}.ok'
    failure = receipt.with_suffix('.failed')
    text += f'''
Function un.onUninstSuccess
  FileOpen $0 "{receipt}" w
  FileClose $0
FunctionEnd
Function un.onUninstFailed
  GetErrorLevel $0
  FileOpen $1 "{failure}.tmp" w
  FileWrite $1 "$0"
  FileClose $1
  Rename "{failure}.tmp" "{failure}"
FunctionEnd
'''
    (build_dir / 'installer.nsi').write_text(text, encoding='utf-8-sig')
    nsis = Path(os.environ['LOCALAPPDATA']) / 'tauri/NSIS/makensis.exe'
    run(nsis, '-V2', '-INPUTCHARSET', 'UTF8', 'installer.nsi', cwd=build_dir)
    manifest = json.loads((build_dir / 'installer-manifest.json').read_text('utf-8'))
    verify_isolated_manifest(manifest, output, source, product, version)
    if observer is not None:
        observer.manifests[version] = manifest
    print('Built', version, digest(main), flush=True)
    return output, version, digest(main)


@contextmanager
def on_exit(check):
    """Run each check even if a preceding step failed. Keep the original error and its exit code."""
    try:
        yield
    except BaseException as failure:
        try:
            check()
        except Exception as extra:
            failure.add_note(f'{check.__name__}: {extra}')
        raise
    else:
        check()


def cleanup_registration(root, manufacturer, location, entry, target):
    # Never delete the uninstall entry here. Only the installer's location memory is ours to clean.
    assert absent(entry, root=root), f'Uninstall entry remains: {entry}, inspect {target}'
    remembered = read(location, root=root)
    if remembered == str(target):
        with winreg.OpenKey(root, location) as key:
            assert winreg.QueryInfoKey(key)[:2] == (0, 1), f'Unexpected contents: {location}'
        winreg.DeleteKeyEx(root, location)
        with winreg.OpenKey(root, manufacturer) as key:
            assert winreg.QueryInfoKey(key)[:2] == (0, 0), f'Unexpected contents: {manufacturer}'
        winreg.DeleteKeyEx(root, manufacturer)
        print('Test cleanup removed the remembered install location', flush=True)
    assert absent(manufacturer, root=root), f'Unexpected publisher key: {manufacturer}'
    print('Test registration absent in both views', flush=True)


class PrivateObservations:
    """Save the state before the test harness can clean up, including partial failures."""

    def __init__(self, stage, target, product, root):
        assert root != winreg.HKEY_CURRENT_USER and re.fullmatch('MokuTest[0-9a-f]{16}', product)
        self.stage, self.target, self.product, self.root = stage, target, product, root
        self.directory = stage / 'observations'
        self.directory.mkdir()
        self.marker = self.directory / 'synthetic-data.bin'
        with self.marker.open('xb') as stream:
            stream.write(secrets.token_bytes(32))
        self.original = observe_file(self.marker)
        self.index = 0
        self.generation = None
        self.prior_names = None
        self.manifests = {}

    def registration(self, view, manifest):
        entry = UNINSTALL + '\\' + self.product
        location = 'Software\\' + self.product + '\\' + self.product
        names = ['DisplayName', 'DisplayVersion', 'Publisher', 'MainBinaryName', 'InstallLocation',
                 'DisplayIcon', 'EstimatedSize', 'NoModify', 'NoRepair', 'URLInfoAbout', 'URLUpdateInfo',
                 'HelpLink', 'UninstallString', HOST_ID, 'MokuReceipt', 'MokuLink.desktop', 'MokuLink.start']
        if manifest:
            # Bound the number of reads by the local manifest, never by untrusted header data.
            names.extend(f'MokuFile.{i}' for i in range(len(manifest['files']) + 1))
        fields = {key: read(entry, key, view, root=self.root) for key in names}
        fields['rememberedLocation'] = read(location, '', view, root=self.root)
        fields['run'] = read(r'Software\Microsoft\Windows\CurrentVersion\Run', self.product, view, root=self.root)
        return fields

    def child_result(self, version, in_place, code):
        if in_place:
            return dict(evidence='in-place' if code is not None else 'unobserved', exitCode=code)
        success = self.stage / f'uninstalled-{version}.ok'
        failure = success.with_suffix('.failed')
        if failure.is_file():
            return dict(evidence='failure-receipt', exitCode=int(read_failure(failure)))
        # The ordinary /S launcher can exit before its child. Never infer a zero exit code.
        return dict(evidence='success-receipt' if success.is_file() else 'unobserved', exitCode=None)

    def capture(self, phase, version, *, code=None, in_place=False):
        assert read(UNINSTALL, 'TestOwner', root=self.root) == self.product
        root_id, files = observe_tree(self.target)
        # A removed or replaced sidecar cannot turn a checked build into an unverified legacy package.
        manifest = self.manifests.get(version)
        registration = {key: self.registration(view, manifest) for key, view in zip(('64', '32'), VIEWS)}
        snapshot = dict(schemaVersion=1, phase=phase, product=self.product, version=version, rootIdentity=root_id,
                        files=files, registration=registration, dataMarker=observe_file(self.marker),
                        shortcuts={k: observe_file(p) for k, p in dict(shortcut_paths(self.product)).items()})
        if phase == 'after-uninstall':
            snapshot['child'] = self.child_result(version, in_place, code)
        elif code is not None:
            snapshot['installerExitCode'] = code
        self.index += 1
        path = self.directory / f'{self.index:02}-{phase}.json'

        def save():
            with path.open('x', encoding='utf-8') as stream:
                json.dump(snapshot, stream, ensure_ascii=False, indent=2)
                stream.write('\n')

        with on_exit(save):
            assert snapshot['dataMarker'] == self.original, 'Synthetic data marker changed'
            if phase in ('before-install', 'before-upgrade'):
                self.prior_names = set(files)
            if phase in ('after-install', 'after-upgrade') and code == 0:
                receipt = verify_receipt(manifest, registration['64'], files, root_id, self.prior_names)
                snapshot['receipt'] = receipt
                if manifest:
                    assert receipt['status'] == 'verified', 'Missing installed MokuReceipt'
                    assert self.generation != receipt['generation'], 'Upgrade reused a generation'
                    self.generation = receipt['generation']


@contextmanager
def observe(observer, operation, version, *, in_place=False):
    if observer is None:
        yield
        return
    observer.capture('before-' + operation, version)
    code = None

    def after():
        observer.capture('after-' + operation, version, code=code, in_place=in_place)

    with on_exit(after):
        try:
            yield
            code = 0
        except subprocess.CalledProcessError as failure:
            code = failure.returncode
            raise


def check_private_faults(package, product, stage, target, root, observer=None, *, fault='publisher'):
    """Require failures from NSIS itself, independently of the observer's readback."""
    assert root != winreg.HKEY_CURRENT_USER and read(UNINSTALL, 'TestOwner', root=root) == product
    assert fault in ('publisher', 'leftover')
    setup, version, expected = package
    manufacturer = 'Software\\' + product
    entry = UNINSTALL + '\\' + product
    app = target / (product + '.exe')
    uninstall = target / 'uninstall.exe'
    assert not target.exists() and absent(manufacturer) and absent(entry)

    def exit_code(path, *args):
        try:
            with observe(observer, 'install' if path == setup else 'uninstall', version, in_place=path == uninstall):
                run(path, '/S', *args, cwd=stage)
        except subprocess.CalledProcessError as error:
            if getattr(error, '__notes__', None):
                raise  # Do not mistake a failed observation for an expected exit.
            return error.returncode
        return 0

    def verify_real_user():
        assert absent(manufacturer) and absent(entry), 'Unexpected real-user registration'

    def verify_private_cleanup():
        cleanup_registration(root, manufacturer, manufacturer + '\\' + product, entry, target)

    with on_exit(verify_real_user), on_exit(verify_private_cleanup):
        arm = stage / 'registration-fault.arm'
        success = stage / f'uninstalled-{version}.ok'
        failure = success.with_suffix('.failed')
        assert absent(manufacturer, root=root) and absent(entry, root=root)
        assert not success.exists() and not failure.exists()
        arm.touch(exist_ok=False)
        install_code = exit_code(setup, '/NS', '/D=' + str(target))
        print('Private fault:', fault, 'installer exit:', install_code, flush=True)
        if fault == 'publisher':
            assert install_code == 74, install_code
            assert not observe_tree(target)[1], 'First install left payload files after rollback'
            assert absent(entry, root=root), 'First install left an uninstall entry'
            assert absent(manufacturer, root=root), 'First install left the location or publisher key'
            arm.unlink()
            install_code = exit_code(setup, '/NS', '/D=' + str(target))
            print('Publisher fault withdrawn, installer retry:', install_code, flush=True)
        assert install_code == 0, install_code
        assert target.resolve() == target and digest(app) == expected
        assert uninstall.is_file() and uninstall.resolve() == uninstall
        assert read(entry, 'Publisher', root=root) == product
        assert observer and observer.generation
        assert read(entry, 'MokuReceipt', root=root).startswith('v1|' + observer.generation + '|')
        before = observe_tree(target)
        if fault == 'leftover':
            fields = [observer.registration(view, observer.manifests[version]) for view in VIEWS]
            code = exit_code(uninstall, '_?=' + str(target))
            print('Injected uninstall failure:', code, 'success receipt:', success.exists(), flush=True)
            assert code == 76 and not success.exists(), code
            assert observe_tree(target) == before, 'Uninstall rollback changed original files'
            assert fields == [observer.registration(view, observer.manifests[version]) for view in VIEWS]
            if failure.exists():
                assert read_failure(failure) == '76'
                failure.rename(stage / 'injected-76.failed')
            arm.unlink()
        # In-place execution observes the actual exit and intentionally leaves
        # the running uninstaller itself behind.
        code = exit_code(uninstall, '_?=' + str(target))
        print('Uninstaller without fault:', code, 'success receipt:', success.exists(), flush=True)
        assert code == 0 and success.is_file() and not failure.exists(), code
        assert absent(entry, root=root)
        assert observe_tree(target)[1] == {'uninstall.exe': before[1]['uninstall.exe']}


def exercise(args):
    if getattr(args, 'private_faults', False):
        # An incomplete installation must not be reused to exercise post-uninstall checks.
        for fault in ('publisher', 'leftover'):
            exercise_profile(args, fault)
        print('PRIVATE FAULT CHECKS PASSED')
        return
    exercise_profile(args)


def exercise_profile(args, fault=None):
    if getattr(args, 'private_rewrite', False) and not args.private_hive:
        raise ValueError('A host rewrite test requires a private registry')
    if getattr(args, 'private_replace', False) and not args.private_hive:
        raise ValueError('A host replacement test requires a private registry')
    if getattr(args, 'private_busy', False) and not args.private_hive:
        raise ValueError('A busy host test requires a private registry')
    if getattr(args, 'private_recreate', False) and not args.private_hive:
        raise ValueError('A host recreation test requires a private registry')
    product = 'MokuTest' + secrets.token_hex(8)
    stage = Path(__file__).resolve().parents[2] / '.cache' / product
    assert not any(c in str(p) for p in [stage, args.current, args.template] for c in '"$\r\n')
    stage.mkdir(parents=True)
    assert stage.resolve() == stage
    print('Test directory', stage, flush=True)
    target = stage / 'installed'
    previous = stage / 'previous'
    with args.previous.open('rb') as file:
        assert hashlib.file_digest(file, 'sha256').hexdigest() == args.previous_sha256.lower()
        with zipfile.ZipFile(file) as archive:
            assert all((previous / name).resolve().is_relative_to(previous) and ':' not in name
                       for name in archive.namelist())
            archive.extractall(previous)
    assert digest(args.current / 'MokuDesk.exe') == args.current_sha256.lower()
    fixture = stage / 'fixture.ini' if args.fixture_ini or args.fixture_bad_version else None
    if fixture:
        print('CONTROL FLOW ONLY: INI fixture, no Windows registration test', flush=True)
        # Windows writes a CRLF even if it removes the final INI section.
        # Preserve a real unrelated section and require byte-for-byte rollback.
        fixture.write_text(f'[Control]\nTestOwner={product}\n', encoding='utf-16')
    private_file = stage / 'test-registry.dat' if args.private_hive or args.private_faults else None
    if private_file:
        print('PRIVATE WINDOWS HIVE: no entry in the real user uninstall list', flush=True)
    sources = [args.current] if args.expect_denied or args.fixture_bad_version else [previous, args.current]
    # Prepare the test profile before packaging. Creating it immediately before setup
    # reproduced a first-uninstall failure with a fresh hive and the same binaries.
    with registry_root(private_file, product) as root:
        observer = PrivateObservations(stage, target, product, root) if private_file else None
        if args.private_faults:
            package = build(args.template, stage, args.current, product, target, None, False, private_file, fault,
                            observer=observer)
            check_private_faults(package, product, stage, target, root, observer, fault=fault)
        else:
            packages = [build(args.template, stage, source, product, target, fixture, args.fixture_bad_version,
                              private_file, False, getattr(args, 'private_busy', False),
                              getattr(args, 'private_recreate', False) and source == args.current,
                              getattr(args, 'private_replace', False) and source == args.current,
                              observer=observer) for source in sources]
            check_installations(args, packages, product, stage, target, previous, fixture, root, observer)
    if args.private_faults:
        return
    elif private_file:
        print('PRIVATE HIVE PASSED (not the Windows user uninstall list)')
    elif args.verify_apps_list:
        print('REGISTRATION PASSED, Installed apps list manually confirmed')
    elif not args.expect_denied and not args.fixture_bad_version:
        print('INI CONTROL FLOW PASSED (not Windows registration)' if fixture else 'REGISTRATION PASSED (HKCU only)')


def has_console_input():
    # Windows also reports the NUL device as a TTY. Check the actual input handle.
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
    mode = ctypes.c_uint32()
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def confirm_apps_list(product, expected):
    answer = input(f'Refresh Windows Settings > Apps > Installed apps. Search for {product}.\n'
                   'Enter the single displayed version, or "absent" if no entry is shown > ').strip()
    assert answer == expected, f'Installed apps: expected {expected}, observation did not match'
    print('Manually confirmed in Installed apps:', product, expected, flush=True)


def verify_same_file(app, original_stat, expected_digest):
    assert app.is_file(), f'Uninstall deleted the recreated file {app}'
    assert os.path.samestat(original_stat, app.stat()), f'Recreated file was replaced: {app}'
    assert digest(app) == expected_digest, f'Recreated file was modified: {app}'


def verify_replacement(app, original_stat, expected_digest):
    verify_same_file(app, original_stat, expected_digest)
    leftovers = [p.relative_to(app.parent) for p in app.parent.rglob('*') if p != app and p.is_file()]
    assert not leftovers, f'Uninstall left other files in the isolated installation: {leftovers}'


def check_installations(args, packages, product, stage, target, previous, fixture, root, observer=None):
    manufacturer = 'Software\\' + product
    location = manufacturer + '\\' + product
    entry = UNINSTALL + '\\' + product
    app = target / (product + '.exe')
    uninstall = target / 'uninstall.exe'

    def read_fixture():
        ini = configparser.RawConfigParser()
        with fixture.open(encoding='utf-16') as stream:
            ini.read_file(stream)
        return ini

    def value_of(key, name=''):
        if not fixture:
            return read(key, name, root=root)
        value = read_fixture().get(key, name or 'Default', fallback=None)
        return value.strip("'") if value else value

    assert not target.exists()
    if not fixture:
        assert absent(manufacturer) and absent(entry)
        assert absent(manufacturer, root=root) and absent(entry, root=root)
    if args.expect_denied:
        target.mkdir()
        shutil.copyfile(previous / 'MokuDesk.exe', app)
        original = digest(app)
        assert original != packages[0][2]
    elif not args.fixture_bad_version:
        assert tuple(map(int, packages[0][1].split('.'))) < tuple(map(int, packages[1][1].split('.')))
        assert packages[0][2] != packages[1][2], 'Upgrade check requires distinct host binaries'
    if args.verify_apps_list:
        confirm_apps_list(product, 'absent')
    installed = False

    def uninstall_test_package():
        if args.fixture_bad_version:
            return  # A rollback test must never remove the evidence via an uninstall.
        if installed or (uninstall.is_file() and app.is_file()):
            assert uninstall.is_file(), f'Missing test uninstaller {uninstall}'
            assert app.is_file(), f'Missing test host {app}'
            assert target.resolve() == target and uninstall.resolve() == uninstall
            version_by_digest = {sha: version for _, version, sha in packages}
            host_digest = digest(app)
            assert host_digest in version_by_digest, f'Unexpected test host {app}'
            installed_version = version_by_digest[host_digest]
            receipt = stage / f'uninstalled-{installed_version}.ok'
            failure = receipt.with_suffix('.failed')
            assert not receipt.exists() and not failure.exists(), f'Stale uninstall receipt for {receipt}'
            with observe(observer, 'uninstall', installed_version):
                uninstall_and_wait(installed_version, receipt, failure)

    def uninstall_and_wait(installed_version, receipt, failure):
        replacement = None
        if getattr(args, 'private_busy', False) and installed_version == packages[-1][1]:
            assert args.private_hive and read(UNINSTALL, 'TestOwner', root=root) == product
            check_late_reader(app, uninstall, stage, receipt, failure, entry, root, installed_version)
            check_busy_host(app, uninstall, stage, receipt, failure, entry, root, installed_version)
        else:
            if getattr(args, 'private_rewrite', False) and installed_version == packages[-1][1]:
                assert args.private_hive and root != winreg.HKEY_CURRENT_USER
                assert read(UNINSTALL, 'TestOwner', root=root) == product
                check_host_rewrite(app, uninstall, stage, receipt, failure, entry, root, installed_version)
            if getattr(args, 'private_replace', False) and installed_version == packages[-1][1]:
                assert args.private_hive and root != winreg.HKEY_CURRENT_USER
                assert read(UNINSTALL, 'TestOwner', root=root) == product
                check_host_replacement(app, uninstall, stage, receipt, failure, entry, root, installed_version)
            if getattr(args, 'private_recreate', False) and installed_version == packages[-1][1]:
                assert args.private_hive and root != winreg.HKEY_CURRENT_USER
                assert read(UNINSTALL, 'TestOwner', root=root) == product
                marker = stage / 'replacement.bin'
                with marker.open('xb') as stream:
                    stream.write(b'Unrelated test data ' + secrets.token_bytes(32))
                replacement = marker.stat(), digest(marker)
                assert (target / 'bundled-modules/app-manifest.json').is_file()
                print('Replacement file ID and SHA-256:', replacement[0].st_ino, replacement[1], flush=True)
            run(uninstall, '/S', cwd=stage)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not failure.is_file() and (
                not receipt.is_file() or uninstall.exists() or (replacement is None and app.exists()) or
                (not fixture and not absent(entry, root=root))):
            time.sleep(.1)
        if failure.is_file():
            raise AssertionError(f'Uninstall child reported error {read_failure(failure)}, inspect {target}')
        assert receipt.is_file(), f'No child success receipt {receipt}, inspect {target} and {entry}'
        assert not uninstall.exists(), f'Uninstall left {uninstall}'
        if replacement is None:
            assert not app.exists(), f'Uninstall left {app}'
        else:
            assert not marker.exists(), 'Uninstall did not publish the replacement'
            verify_replacement(app, *replacement)
            print('Recreated file preserved with original ID and SHA-256, other files removed', flush=True)
        if fixture:
            assert not read_fixture().has_section(entry), f'Uninstall left INI section {entry}'
            assert value_of(location) == str(target)
        else:
            assert absent(entry, root=root), f'Uninstall left {entry}'
        print('NSIS child confirmed uninstall, original executable and entry removed:', receipt.name, flush=True)

    def verify_registration():
        if not fixture:
            cleanup_registration(root, manufacturer, location, entry, target)

    def verify_real_user():
        if args.private_hive:
            assert absent(manufacturer) and absent(entry), 'Unexpected real-user registration'

    with on_exit(verify_real_user), on_exit(verify_registration), on_exit(uninstall_test_package):
        for i, (setup, version, expected) in enumerate(packages):
            if args.expect_denied:
                try:
                    run(setup, '/S', '/NS', '/UPDATE', '/D=' + str(target), cwd=stage)
                except subprocess.CalledProcessError as error:
                    assert error.returncode == 73, error.returncode
                else:
                    raise AssertionError('Registry access denied, but setup returned success')
                assert absent(manufacturer) and absent(entry)
                assert list(target.iterdir()) == [app] and digest(app) == original
                print('DENIED AS EXPECTED (73), previous binary preserved, no registration')
                return
            if args.fixture_bad_version:
                prior = fixture.read_bytes()
                try:
                    run(setup, '/S', '/NS', '/D=' + str(target), cwd=stage)
                except subprocess.CalledProcessError as error:
                    assert error.returncode == 74, error.returncode
                else:
                    raise AssertionError('Incorrect DisplayVersion, but setup returned success')
                assert fixture.read_bytes() == prior, 'INI registration not restored'
                assert not observe_tree(target)[1], 'Files remain after initial installation rollback'
                print('Incorrect INI DisplayVersion rejected (74), original INI and empty target verified')
                return
            prior_id = value_of(entry, HOST_ID).split(':') if i and args.private_hive else None
            with observe(observer, 'upgrade' if i else 'install', version):
                run(setup, '/S', '/NS', '/UPDATE' if i else '/D=' + str(target), cwd=stage)
            assert digest(app) == expected and uninstall.is_file()
            installed = True
            if prior_id is not None:
                current_id = value_of(entry, HOST_ID).split(':')
                assert len(current_id) == len(prior_id) == 5
                assert current_id[2:4] != prior_id[2:4], 'Upgrade reused the original file ID'
                assert current_id[4] == prior_id[4], 'Creation time changed during same-path upgrade'
            print('Installed', version, 'Recorded location', value_of(location), flush=True)
            if not fixture:
                versions = [read(entry, 'DisplayVersion', v, root=root) for v in VIEWS]
                print('DisplayVersion (64,32)', versions, flush=True)
                assert versions[0] == version and versions[1] in (None, version)
                if args.private_hive:
                    assert absent(manufacturer) and absent(entry)
            for key, value in dict(DisplayVersion=version, DisplayName=product, Publisher=product,
                                   MainBinaryName=app.name, InstallLocation=f'"{target}"',
                                   UninstallString=f'"{uninstall}"').items():
                assert value_of(entry, key) == value, (key, value_of(entry, key), value)
            assert value_of(location) == str(target)
            if getattr(args, 'private_replace', False):
                assert value_of(entry, HOST_ID) == windows_host_identity(app), 'Wrong installed file identity'
                print('Registration matches Windows file identity for', version, flush=True)
            if args.verify_apps_list:
                confirm_apps_list(product, version)
    if args.verify_apps_list:
        confirm_apps_list(product, 'absent')


def expect_host_refusal(app, uninstall, stage, receipt, failure, entry, root, version, case, expected, error):
    manifest = app.parent / 'bundled-modules/app-manifest.json'
    before = digest(uninstall), digest(manifest)
    assert not receipt.exists() and not failure.exists()
    run(uninstall, '/S', cwd=stage)
    deadline = time.monotonic() + 20
    while not failure.exists() and not receipt.exists() and time.monotonic() < deadline:
        time.sleep(.05)
    code = read_failure(failure, uninstall, manifest) if failure.is_file() else None
    registered = read(entry, 'DisplayVersion', root=root)
    print(case, 'child error', code, 'success receipt', receipt.exists(), 'host', app.exists(),
          'uninstaller', uninstall.exists(), 'registration', registered, flush=True)
    verify_same_file(app, *expected)
    assert code == error and not receipt.exists(), f'Expected refusal {error} for {case}'
    assert (digest(uninstall), digest(manifest)) == before and registered == version
    failure.rename(stage / f'{case}.failed')


def check_host_rewrite(app, uninstall, stage, receipt, failure, entry, root, version):
    """Change only one byte in the isolated host and preserve all observed metadata."""
    identity = windows_host_identity(app)
    original = app.stat(), digest(app)
    assert read(entry, HOST_ID, root=root) == identity and original[0].st_size > 0
    for case, offset in (('rewrite-middle', original[0].st_size // 2), ('rewrite-last', -1)):
        with app.open('r+b') as file:
            file.seek(offset, os.SEEK_END if offset == -1 else os.SEEK_SET)
            saved = file.read(1)
            file.seek(-1, os.SEEK_CUR)
            file.write(bytes([saved[0] ^ 1]))
        os.utime(app, ns=(original[0].st_atime_ns, original[0].st_mtime_ns))
        rewritten = app.stat(), digest(app)
        assert windows_host_identity(app) == identity and rewritten[1] != original[1]
        assert rewritten[0].st_size == original[0].st_size and rewritten[0].st_mtime_ns == original[0].st_mtime_ns
        print(case, 'same identity, creation time, size and mtime, SHA-256 changed', flush=True)
        expect_host_refusal(app, uninstall, stage, receipt, failure, entry, root, version, case, rewritten, '83')
        assert windows_host_identity(app) == read(entry, HOST_ID, root=root) == identity
        with app.open('r+b') as file:
            file.seek(offset, os.SEEK_END if offset == -1 else os.SEEK_SET)
            file.write(saved)
        verify_same_file(app, *original)
    print('Original bytes restored in place for normal retry', flush=True)


def check_host_replacement(app, uninstall, stage, receipt, failure, entry, root, version):
    """Only a private package swaps files. Never retry deletion of an unverified path."""
    saved, incoming = stage / 'original.bin', stage / 'incoming.bin'
    original = app.stat(), digest(app)
    identity = read(entry, HOST_ID, root=root)

    def expect_refusal(case, expected):
        expect_host_refusal(app, uninstall, stage, receipt, failure, entry, root, version, case, expected, '82')

    assert not saved.exists() and not incoming.exists()
    with incoming.open('xb') as stream:
        stream.write(b'Unrelated file ' + secrets.token_bytes(32))
    replacement = incoming.stat(), digest(incoming)
    expect_refusal('post-check-swap', replacement)
    verify_same_file(saved, *original)
    assert not incoming.exists() and identity and read(entry, HOST_ID, root=root) == identity
    app.rename(stage / 'preserved.bin')
    with saved.open('rb') as source, app.open('xb') as dest:
        shutil.copyfileobj(source, dest)
    assert not os.path.samestat(app.stat(), original[0])
    expect_refusal('identical-copy', (app.stat(), original[1]))
    app.rename(stage / 'preserved-copy.bin')
    saved.rename(app)
    verify_same_file(app, *original)
    with winreg.OpenKey(root, entry, 0, winreg.KEY_SET_VALUE | VIEWS[0]) as key:
        winreg.DeleteValue(key, HOST_ID)
        try:
            expect_refusal('missing-identity', original)
            winreg.SetValueEx(key, HOST_ID, 0, winreg.REG_SZ, 'v1:invalid')
            expect_refusal('invalid-identity', original)
        finally:
            winreg.SetValueEx(key, HOST_ID, 0, winreg.REG_SZ, identity)
    print('Original host and registration restored for normal retry', flush=True)


def check_late_reader(app, uninstall, stage, receipt, failure, entry, root, version):
    """Reproduce a reader arriving between the last successful check and Delete."""
    arm, ready, locked = (stage / f'late-reader.{suffix}' for suffix in ('arm', 'ready', 'locked'))
    assert not any(p.exists() for p in (arm, ready, locked, receipt, failure))
    before = digest(app), digest(uninstall)
    arm.touch(exist_ok=False)
    try:
        run(uninstall, '/S', cwd=stage)
        deadline = time.monotonic() + 20
        while not ready.exists() and not failure.exists() and not receipt.exists() and time.monotonic() < deadline:
            time.sleep(.05)
        assert ready.is_file(), 'Child did not reach the post-check gate'
        with app.open('rb'):
            locked.touch(exist_ok=False)
            while not failure.exists() and not receipt.exists() and time.monotonic() < deadline:
                time.sleep(.05)
    finally:
        arm.unlink()
    code = read_failure(failure, uninstall) if failure.is_file() else None
    registered = read(entry, 'DisplayVersion', root=root)
    print('Post-check reader: child error', code, 'success receipt', receipt.exists(),
          'host', app.exists(), 'uninstaller', uninstall.exists(), 'registration', registered, flush=True)
    assert code == '79' and not receipt.exists(), 'A post-check reader must prevent successful removal'
    assert (digest(app), digest(uninstall)) == before and registered == version
    failure.rename(stage / 'late-reader.failed')


def check_busy_host(app, uninstall, stage, receipt, failure, entry, root, version):
    """Hold the private executable across one blocked attempt and part of a second one."""
    before = digest(app)
    signal = stage / 'host-busy.signal'
    if signal.exists():
        signal.rename(stage / 'upgrade-busy.signal')
    with app.open('rb'):
        start = time.monotonic()
        run(uninstall, '/S', cwd=stage)
        while not failure.is_file() and not receipt.exists() and time.monotonic() - start < 20:
            time.sleep(.05)
    assert failure.is_file() and read_failure(failure, uninstall) == '77', 'Expected child error 77 for the open host'
    assert signal.is_file(), 'No evidence the child observed the first lock'
    assert time.monotonic() - start >= 3.9, 'Persistent file use did not wait for release'
    assert not receipt.exists() and digest(app) == before and uninstall.is_file()
    assert read(entry, 'DisplayVersion', root=root) == version
    print('Persistent use rejected (77), host, uninstaller and registration preserved', flush=True)
    failure.rename(stage / 'persistent-use.failed')
    signal.rename(stage / 'persistent-use.signal')
    preflight = stage / 'uninstall-preflight.signal'
    preflight.rename(stage / 'late-reader-preflight.signal')
    original = observe_file(uninstall)
    with uninstall.open('rb'):
        run(uninstall, '/S', cwd=stage)
        deadline = time.monotonic() + 15
        while not failure.exists() and not receipt.exists() and time.monotonic() < deadline:
            time.sleep(.05)
        assert preflight.is_file() and failure.is_file() and read_failure(failure) == '85'
    assert not receipt.exists() and digest(app) == before and observe_file(uninstall) == original
    assert read(entry, 'DisplayVersion', root=root) == version
    failure.rename(stage / 'uninstaller-busy.failed')
    preflight.rename(stage / 'uninstaller-busy.signal')
    print('Persistent uninstaller reader refused (85), original retained', flush=True)

    with uninstall.open('rb'):
        with app.open('rb'):
            run(uninstall, '/S', cwd=stage)
            deadline = time.monotonic() + 10
            while not signal.is_file() and not failure.exists() and not receipt.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            assert signal.is_file(), 'Child did not observe the second lock'
            time.sleep(.7)
            assert not failure.exists() and not receipt.exists() and uninstall.is_file() and app.is_file()
        while not preflight.exists() and not failure.exists() and time.monotonic() < deadline:
            time.sleep(.05)
        assert preflight.is_file(), 'Child did not reach resource preflight'
        time.sleep(1.8)
        assert not receipt.exists()
        if failure.exists():
            raise AssertionError('Brief uninstaller reader blocked removal: ' + read_failure(failure))
    print('Brief host and uninstaller use released, awaiting the same child without another uninstall', flush=True)


def read_failure(receipt, *retained):
    """The failure callback runs before the child's NSIS plug-ins release their handles."""
    for attempt in range(101):
        try:
            code = receipt.read_text('ascii')
            for path in retained:
                with path.open('rb'):
                    pass
            return code
        except PermissionError:
            if attempt == 100:
                raise
            time.sleep(.05)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--template', type=Path, required=True, help='Trusted generated x64 installer.nsi')
    parser.add_argument('--previous', type=Path, required=True, help='Previous portable archive')
    parser.add_argument('--previous-sha256', required=True)
    parser.add_argument('--current', type=Path, required=True, help='Current trusted portable directory')
    parser.add_argument('--current-sha256', required=True, help='Expected MokuDesk.exe SHA-256')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--verify-apps-list', action='store_true',
                       help='Real HKCU only. Pause for manual Installed apps observations at each step')
    modes.add_argument('--private-hive', action='store_true', help='Run against an isolated Windows application hive')
    modes.add_argument('--private-busy', action='store_true',
                       help='Test persistent and brief executable use in a private Windows hive')
    modes.add_argument('--private-recreate', action='store_true',
                       help='Recreate the host path immediately after checked deletion in a private Windows hive')
    modes.add_argument('--private-replace', action='store_true',
                       help='Swap the installed host before the first deletion in a private Windows hive')
    modes.add_argument('--private-rewrite', action='store_true',
                       help='Change the installed host in place while preserving identity in a private hive')
    modes.add_argument('--private-faults', action='store_true',
                       help='Require rejection of a wrong Publisher and a leftover uninstall key in a private hive')
    modes.add_argument('--fixture-ini', action='store_true', help='Test only NSIS control flow using a local INI')
    modes.add_argument('--fixture-bad-version', action='store_true', help='Expect rejection of an incorrect INI version')
    modes.add_argument('--expect-denied', action='store_true', help='Expect fail-fast in a restricted environment')
    options = parser.parse_args()
    if options.private_busy or options.private_recreate or options.private_replace or options.private_rewrite:
        options.private_hive = True
    if not __debug__:
        parser.error('Python assertions are required')
    if options.verify_apps_list and not has_console_input():
        parser.error('--verify-apps-list requires an interactive Windows terminal')
    options.current = options.current.resolve(strict=True)
    options.template = options.template.resolve(strict=True)
    exercise(options)
