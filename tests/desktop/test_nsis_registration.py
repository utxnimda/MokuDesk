"""Regression tests for the NSIS registration harness. No installation or registry access."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile


@unittest.skipUnless(sys.platform == 'win32', 'Windows NSIS test harness')
class RegistrationTemplateTests(unittest.TestCase):
    def setUp(self):
        self.harness = runpy.run_path(str(Path(__file__).with_name('nsis-registration.py')))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # Windows runners can supply an 8.3 TEMP alias (RUNNER~1). Start with
        # the real fixture root so the harness still detects redirected children.
        self.template = Path(directory.name).resolve(strict=True) / 'installer.nsi'
        self.hooks = self.template.with_name('installer-hooks.nsh')
        self.calls = ''.join(f'!ifmacrodef NSIS_HOOK_{phase}\n  !insertmacro NSIS_HOOK_{phase}\n!endif\n'
                             for phase in ('PREINSTALL', 'POSTINSTALL', 'POSTUNINSTALL'))
        self.include = f'!include "utils.nsh"\n!include "{self.hooks}"\n'
        for phase, operation in (('Install', 'File "${MAINBINARYSRCPATH}"'),
                                 ('Uninstall', 'Delete "$INSTDIR\\${MAINBINARYNAME}.exe"')):
            pre = '  !insertmacro NSIS_HOOK_PREUNINSTALL\n' if phase == 'Uninstall' else ''
            self.calls += (f'Section {phase}\n{pre}'
                           '  !insertmacro CheckIfAppIsRunning "$INSTDIR\\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"\n'
                           f'  {operation}\nSectionEnd\n')

    def test_conditional_calls_without_include_are_not_enough(self):
        self.template.write_text(self.calls, encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'installer-hooks.nsh'):
            self.harness['checked_template'](self.template)

    def test_stale_included_hooks_are_rejected(self):
        self.template.write_text(self.include + self.calls, encoding='utf-8')
        self.hooks.write_text('; previous build', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'installer-hooks.nsh'):
            self.harness['checked_template'](self.template)

    def test_current_hooks_and_postinstall_callback_are_required(self):
        current = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        self.hooks.write_bytes(current.read_bytes())
        self.template.write_text(self.include + self.calls, encoding='utf-8-sig')
        self.assertEqual(self.harness['checked_template'](self.template), self.include + self.calls)
        self.template.write_text(self.include + self.calls.replace('!insertmacro NSIS_HOOK_POSTINSTALL', ''),
                                 encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'POSTINSTALL'):
            self.harness['checked_template'](self.template)

    def test_template_cannot_skip_uninstall_check(self):
        current = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        self.hooks.write_bytes(current.read_bytes())
        self.template.write_text(self.include + self.calls.replace('!insertmacro NSIS_HOOK_POSTUNINSTALL', ''),
                                 encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'POSTUNINSTALL'):
            self.harness['checked_template'](self.template)

    def test_uninstall_guard_must_not_be_missing_late_or_in_install_section(self):
        current = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        self.hooks.write_bytes(current.read_bytes())
        pre = '  !insertmacro NSIS_HOOK_PREUNINSTALL\n'
        without = self.calls.replace(pre, '')
        for calls in (without, without.replace('  Delete ', pre + '  Delete '),
                      without.replace('Section Install\n', 'Section Install\n' + pre),
                      self.calls.replace('Section Install\n', 'Section Install\n' + pre)):
            self.template.write_text(self.include + calls, encoding='utf-8')
            with self.subTest(calls=calls), self.assertRaisesRegex(ValueError, 'PREUNINSTALL'):
                self.harness['checked_template'](self.template)

    def exercise_profile(self, *, private_faults=False, fail_on_close=False):
        root = self.template.parent
        previous = root / 'old.zip'
        with zipfile.ZipFile(previous, 'w') as archive:
            archive.writestr('MokuDesk.exe', b'old')
        current = root / 'MokuDesk.exe'
        current.write_bytes(b'new')
        digest = self.harness['digest']
        options = SimpleNamespace(template=self.template, current=root, previous=previous,
                                  current_sha256=digest(current), previous_sha256=digest(previous),
                                  fixture_ini=False, fixture_bad_version=False, expect_denied=False,
                                  private_hive=not private_faults, private_faults=private_faults)
        exercise = self.harness['exercise']
        calls = []

        def build(*args, **kwargs):
            calls.append(('build', args[3], args[8]) if private_faults else 'build')

        @contextmanager
        def profile(path, product):
            self.assertEqual(path.parent.name, product)
            calls.append('ready')
            yield None
            calls.append('closed')
            if fail_on_close:
                raise AssertionError('private marker lost')

        with patch.dict(exercise.__globals__, __file__=str(root / 'tests/desktop/runner.py'),
                        registry_root=profile, build=build, check_installations=lambda *args: calls.append('run'),
                        check_private_faults=lambda *args, **kw: calls.append(('faults', kw.get('fault')))):
            with patch('builtins.print') as output:
                if fail_on_close:
                    with self.assertRaisesRegex(AssertionError, 'private marker lost'):
                        exercise(options)
                    self.assertNotIn('PASSED', str(output.call_args_list))
                    return
                exercise(options)
        return calls

    def test_private_profile_ready_before_either_package_builds(self):
        self.assertEqual(self.exercise_profile(), ['ready', 'build', 'build', 'run', 'closed'])

    def test_fixture_keeps_the_preinstall_inventory_and_skips_only_hkcu_checks(self):
        hooks = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        self.hooks.write_bytes(hooks.read_bytes())
        text = self.harness['file_fixture'](self.include + self.calls, self.template.with_suffix('.ini'),
                                            self.template, False)
        self.assertIn('!insertmacro NSIS_HOOK_PREINSTALL', text)
        self.assertNotIn('!insertmacro MokuCheckRegistrationKey', text)
        self.assertNotIn('WriteRegStr SHCTX', text)
        self.assertIn('WriteINIStr', text)

    def test_old_package_without_a_receipt_is_not_claimed_by_name(self):
        self.assertEqual(self.harness['verify_receipt'](None, {}, {}, None)['status'], 'unknown')
        self.assertEqual(self.harness['verify_receipt'](self.sample_manifest(), {},
                                                        {'app.exe': {}}, None)['status'], 'unknown')

    def test_isolated_manifest_binds_renamed_host_and_every_input_to_packaged_installer(self):
        folder = self.template.parent
        setup = folder / 'setup.exe'
        source = folder / 'portable'
        source.mkdir()
        setup.write_bytes(b'test setup')
        product = 'MokuTest0123456789abcdef'
        files = []
        for path, kind in (('MokuDesk.exe', 'host'), ('_internal/test.dll', 'runtime'),
                           ('opendesk-worker.exe', 'worker'), ('bundled-modules/app-manifest.json', 'bundled')):
            file = source / path
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(path.encode('ascii'))
            files.append(dict(path=product+'.exe' if kind == 'host' else path, kind=kind,
                              bytes=file.stat().st_size, sha256=self.harness['digest'](file)))
        manifest = dict(self.sample_manifest(), mainBinary=product + '.exe', files=files, isolated=True)
        del manifest['manifestSha256']
        payload = json.dumps(manifest, separators=(',', ':')).encode()
        manifest.update(manifestSha256=hashlib.sha256(payload).hexdigest(), installerSha256=self.harness['digest'](setup))
        verify = self.harness['verify_isolated_manifest']
        verify(manifest, setup, source, product, '1.8.0')
        for altered in (dict(manifest, installerSha256='a' * 64), dict(manifest, mainBinary='MokuDesk.exe'),
                        dict(manifest, files=files[1:]), dict(manifest, files=files + files[:1]),
                        dict(manifest, files=[dict(files[0], kind='runtime'), *files[1:]])):
            with self.subTest(manifest=altered), self.assertRaises(ValueError):
                verify(altered, setup, source, product, '1.8.0')
        (source / '_internal/test.dll').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            verify(manifest, setup, source, product, '1.8.0')

    def test_isolated_manifest_must_bind_the_effective_payload_and_mode(self):
        folder = self.template.parent
        setup = folder / 'setup.exe'
        setup.touch()
        source = folder / 'portable'
        source.mkdir()
        (source / 'MokuDesk.exe').write_bytes(b'old')
        product = 'MokuTest0123456789abcdef'
        main = product + '.exe'
        files = [dict(path=main, kind='host', bytes=3, sha256=self.harness['digest'](source / 'MokuDesk.exe'))]
        for isolated in (False, True):
            payload = dict(schemaVersion=1, product=product, version='1.8.0', mainBinary=main,
                           files=files, isolated=isolated)
            checksum = hashlib.sha256(json.dumps(payload, separators=(',', ':')).encode()).hexdigest()
            # Both a correctly hashed non-test build and a changed header on an isolated build must fail.
            manifest = dict(payload, installerSha256=self.harness['digest'](setup),
                            manifestSha256='0' * 64 if isolated else checksum)
            with self.subTest(isolated=isolated), self.assertRaises(ValueError):
                self.harness['verify_isolated_manifest'](manifest, setup, source, product, '1.8.0')

    @staticmethod
    def sample_manifest():
        return dict(schemaVersion=1, product='MokuTest0123456789abcdef', version='1.8.0',
                    manifestSha256='a' * 64, files=[dict(path='app.exe', kind='host', bytes=3, sha256='b' * 64)])

    def test_receipt_must_match_manifest_generation_and_actual_file_identity(self):
        verify = self.harness['verify_receipt']
        manifest = self.sample_manifest()
        guid = '{ABC12345-6789-ABCD-ABCD-1234567890AA}'
        root = 'v1:1:2:3:4'
        records = {'MokuReceipt': f'v1|{guid}|{"a"*64}|1.8.0|2|{root}',
                   'MokuFile.0': f'{guid}|host|app.exe|v1:2:3:4:5|{"b"*64}|new',
                   'MokuFile.1': f'{guid}|uninstaller|uninstall.exe|v1:3:4:5:6|{"c"*64}|existing'}
        files = {'app.exe': dict(identity='v1:2:3:4:5', sha256='b' * 64, bytes=3),
                 'uninstall.exe': dict(identity='v1:3:4:5:6', sha256='c' * 64, bytes=2)}
        result = verify(manifest, records, files, root)
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(result['files']['uninstall.exe'], 'existing')
        self.assertEqual(verify(manifest, records, files, root, {'uninstall.exe'})['status'], 'verified')
        for before in (set(), {'app.exe', 'uninstall.exe'}):
            with self.subTest(before=before), self.assertRaises(ValueError):
                verify(manifest, records, files, root, before)
        for field, old, new in (('MokuReceipt', 'a' * 64, 'f' * 64), ('MokuReceipt', root, 'v1:0:1:2:3'),
                                ('MokuReceipt', '|2|', '|3|'), ('MokuFile.0', 'app.exe', 'wrong.exe'),
                                ('MokuFile.1', guid, guid.lower()), ('MokuFile.1', 'existing', 'invented'),
                                ('MokuFile.0', 'b' * 64, 'd' * 64)):
            changed = dict(records)
            changed[field] = changed[field].replace(old, new)
            with self.subTest(field=field, changed=old), self.assertRaises(ValueError):
                verify(manifest, changed, files, root)
        files['app.exe']['identity'] = 'v1:9:9:9:9'
        with self.assertRaises(ValueError):
            verify(manifest, records, files, root)

    def test_faults_cannot_report_success_before_private_profile_verification(self):
        self.exercise_profile(private_faults=True, fail_on_close=True)

    def test_private_faults_require_independent_clean_installations(self):
        calls = self.exercise_profile(private_faults=True)
        self.assertEqual([call if isinstance(call, str) else (call[0], call[-1]) for call in calls],
                         ['ready', ('build', 'publisher'), ('faults', 'publisher'), 'closed',
                          'ready', ('build', 'leftover'), ('faults', 'leftover'), 'closed'])
        self.assertNotEqual(calls[1][1], calls[5][1])

    def test_private_faults_require_a_clean_rollback_and_a_successful_retry(self):
        stage = self.template.parent
        product = 'MokuTest0123456789abcdef'
        setup = stage / 'setup.exe'
        setup.touch()
        check = self.harness['check_private_faults']
        package = (setup, '1.8.0', self.harness['digest'](setup))
        for fault, scenario in (('publisher', 'success'), ('publisher', 'file'), ('publisher', 'entry'),
                                ('publisher', 'memory'), ('publisher', 'retry'), ('leftover', 'success'),
                                ('leftover', 'tamper'), ('leftover', 'entry'), ('leftover', 'retry')):
            case = stage / f'{fault}-{scenario}'
            case.mkdir()
            target = case / 'installed'
            arm = case / 'registration-fault.arm'
            root = object()
            events = []
            keys = set()
            manufacturer = 'Software\\' + product
            entry = self.harness['UNINSTALL'] + '\\' + product
            receipt = case / 'uninstalled-1.8.0.ok'
            app, worker, uninstaller = target / (product + '.exe'), target / 'worker.exe', target / 'uninstall.exe'
            observer = SimpleNamespace(generation='{test}', manifests={'1.8.0': {}},
                                       registration=lambda *a: sorted(keys), capture=lambda *a, **kw: None)

            def run(path, *args, cwd):
                if path == setup:
                    events.append('setup')
                    if fault == 'publisher' and len(events) == 1:
                        if scenario == 'file':
                            target.mkdir()
                            worker.touch()
                        if scenario in ('entry', 'memory'):
                            keys.add(entry if scenario == 'entry' else manufacturer)
                        raise subprocess.CalledProcessError(74, path)
                    if fault == 'publisher' and scenario == 'retry':
                        raise subprocess.CalledProcessError(74, path)
                    target.mkdir()
                    for file in (app, uninstaller, worker):
                        file.touch()
                    keys.update((manufacturer, entry))
                else:
                    self.assertEqual(path, uninstaller)
                    events.append('uninstall')
                    if fault == 'leftover' and events.count('uninstall') == 1:
                        if scenario == 'tamper':
                            worker.write_bytes(b'changed')
                        if scenario == 'entry':
                            keys.remove(entry)
                        raise subprocess.CalledProcessError(76, path)
                    if fault == 'leftover' and scenario == 'retry':
                        raise subprocess.CalledProcessError(76, path)
                    app.unlink()
                    worker.unlink()
                    keys.remove(entry)
                    receipt.touch()

            def read(key, name='', *, root):
                if name == 'TestOwner':
                    return product
                if key == entry and key in keys:
                    return {'Publisher': product, 'DisplayName': product, 'MokuReceipt': 'v1|{test}|...'}.get(name)
                if key.endswith('\\' + product + '\\' + product) and manufacturer in keys:
                    return str(target)

            with self.subTest(fault=fault, scenario=scenario), patch.dict(
                    check.__globals__, run=run, read=read, absent=lambda key, **kw: not kw or key not in keys,
                    cleanup_registration=lambda *a: None, print=lambda *a, **kw: None):
                if scenario == 'success':
                    check(package, product, case, target, root, observer, fault=fault)
                    expected = ['setup', 'setup', 'uninstall'] if fault == 'publisher' else ['setup', 'uninstall', 'uninstall']
                    self.assertEqual(events, expected)
                    self.assertFalse(arm.exists())
                else:
                    with self.assertRaises(AssertionError):
                        check(package, product, case, target, root, observer, fault=fault)

    def test_rollback_snapshot_covers_icon_size_repair_flags_and_shortcut_claims(self):
        stage = self.template.parent
        observer = self.harness['PrivateObservations'](stage, stage / 'installed', 'MokuTest0123456789abcdef', object())
        names = {'DisplayIcon', 'EstimatedSize', 'NoModify', 'NoRepair', 'MokuLink.start', 'MokuLink.desktop'}
        def read(key, name='', view=None, *, root):
            return name.upper()
        with patch.dict(observer.registration.__globals__, read=read):
            snapshot = observer.registration(0, None)
            self.assertEqual({key: snapshot.get(key) for key in names}, {key: key.upper() for key in names})

    def test_fault_probe_cleans_location_if_key_was_unexpectedly_removed(self):
        stage = self.template.parent
        target = stage / 'installed'
        product = 'MokuTest0123456789abcdef'
        app = target / (product + '.exe')
        setup = stage / 'setup.exe'
        setup.touch()
        cleanup = []

        def run(path, *args, cwd):
            if path == setup:
                target.mkdir()
                app.touch()
                (target / 'uninstall.exe').touch()
                raise subprocess.CalledProcessError(74, path)
            app.unlink()

        def read(key, name='', *, root):
            return {'TestOwner': product, 'Publisher': 'WrongPublisher'}.get(name)

        root = object()
        check = self.harness['check_private_faults']
        package = (setup, '1.8.0', self.harness['digest'](setup))
        with patch.dict(check.__globals__, run=run, read=read, absent=lambda *a, **kw: True,
                        cleanup_registration=lambda *a: cleanup.append(a[0]), print=lambda *a, **kw: None):
            with self.assertRaises(AssertionError):
                check(package, product, stage, target, root)
        self.assertEqual(cleanup, [root])

    def run_lifecycle(self, *, receipt=True, lose_uninstaller=False, verify_list=False, replies=(),
                      same_binary=False, final_reads=None, child_error=None, private=False):
        """Drive the real assertions with disposable files and fake NSIS/registry calls."""
        stage = self.template.parent
        product = 'MokuTest0123456789abcdef'
        target = stage / 'installed'
        app = target / f'{product}.exe'
        uninstall = target / 'uninstall.exe'
        packages = []
        for version in ('1.7.0', '1.8.0'):
            source = stage / version
            source.write_text('1.7.0' if same_binary else version, encoding='ascii')
            packages.append((source, version, self.harness['digest'](source)))
        events = []

        def run(path, *args, cwd):
            if path == uninstall:
                events.append('uninstall')
                version = app.read_text('ascii')
                if child_error is not None:
                    (stage / f'uninstalled-{version}.failed').write_text(child_error, encoding='ascii')
                    return
                app.unlink()
                uninstall.unlink()
                if receipt:
                    (stage / f'uninstalled-{version}.ok').touch()
            else:
                events.append(path.name)
                target.mkdir(exist_ok=True)
                app.write_bytes(path.read_bytes())
                uninstall.touch()

        def read(key, name='', view=None, *, root):
            if name == 'TestOwner':
                return product
            if not app.exists():
                if final_reads is not None:
                    final_reads.append(key)
                return None
            version = app.read_text('ascii')
            if lose_uninstaller and version == '1.8.0' and name == 'UninstallString' and uninstall.exists():
                uninstall.unlink()
            return {'': str(target), 'DisplayName': product, 'DisplayVersion': version, 'Publisher': product,
                    'MokuHostIdentity': f'v1:1:{version.replace(".", "")}:0:100',
                    'MainBinaryName': app.name, 'InstallLocation': f'"{target}"',
                    'UninstallString': f'"{uninstall}"'}.get(name)

        answers = iter(replies)

        def observe(prompt):
            self.assertIn(product, prompt)
            answer = next(answers)
            events.append('list ' + answer)
            return answer

        options = SimpleNamespace(fixture_bad_version=False, private_hive=private, private_busy=False, expect_denied=False,
                                  verify_apps_list=verify_list)
        check = self.harness['check_installations']
        clock = SimpleNamespace(monotonic=iter([0, 31, 62, 93]).__next__, sleep=lambda _: None)
        with patch.dict(check.__globals__, read=read, absent=lambda *a, **kw: True, run=run, time=clock,
                        input=observe, print=lambda *a, **kw: None):
            root = object()
            if private:
                fake_link = stage / (product + '.lnk')
                fake_link.write_bytes(b'fake link')
                with patch.dict(check.__globals__, shortcut_paths=lambda product: {'desktop': fake_link}):
                    observer = self.harness['PrivateObservations'](stage, target, product, root)
                    check(options, packages, product, stage, target, stage / 'previous', None, root, observer)
            else:
                check(options, packages, product, stage, target, stage / 'previous', None, root)
        return events

    def snapshots(self):
        paths = sorted((self.template.parent / 'observations').glob('*.json'))
        return [json.loads(p.read_text('utf-8')) for p in paths]

    def test_private_snapshots_keep_files_registration_links_marker_and_child_receipt(self):
        self.run_lifecycle(private=True)
        snapshots = self.snapshots()
        self.assertEqual([s['phase'] for s in snapshots], ['before-install', 'after-install', 'before-upgrade',
                                                          'after-upgrade', 'before-uninstall', 'after-uninstall'])
        self.assertFalse(snapshots[0]['files'])
        self.assertFalse(snapshots[-1]['files'])
        host = 'MokuTest0123456789abcdef.exe'
        first = snapshots[1]['files'][host]
        self.assertTrue(first['identity'].startswith('v1:'))
        self.assertNotEqual(first['sha256'], snapshots[3]['files'][host]['sha256'])
        self.assertEqual(snapshots[1]['registration']['64']['DisplayVersion'], '1.7.0')
        self.assertEqual(snapshots[3]['registration']['32']['DisplayVersion'], '1.8.0')
        self.assertEqual(snapshots[3]['receipt']['status'], 'unknown')
        self.assertTrue(snapshots[0]['shortcuts']['desktop']['sha256'])
        self.assertEqual(snapshots[0]['dataMarker'], snapshots[-1]['dataMarker'])
        self.assertEqual(snapshots[-1]['child'], {'evidence': 'success-receipt', 'exitCode': None})

    def test_missing_child_receipt_is_recorded_as_unobserved_despite_parent_zero(self):
        with self.assertRaisesRegex(AssertionError, 'uninstalled-1.8.0.ok'):
            self.run_lifecycle(private=True, receipt=False)
        self.assertEqual(self.snapshots()[-1]['child'], {'evidence': 'unobserved', 'exitCode': None})

    def test_current_build_cannot_be_downgraded_to_unknown_when_disk_manifest_disappears(self):
        stage = self.template.parent
        product = 'MokuTest0123456789abcdef'
        observer = self.harness['PrivateObservations'](stage, stage / 'installed', product, object())
        version = '1.8.0'
        observer.manifests = {version: self.sample_manifest()}

        def read(key, name='', view=None, *, root):
            return product if name == 'TestOwner' else None

        with patch.dict(observer.capture.__globals__, read=read, shortcut_paths=lambda product: {}):
            observer.capture('before-install', version)
            with self.assertRaisesRegex(AssertionError, 'Missing installed MokuReceipt'):
                observer.capture('after-install', version, code=0)
        self.assertEqual(self.snapshots()[-1]['receipt']['status'], 'unknown')

    def test_private_observer_records_child_error_before_cleanup(self):
        with self.assertRaisesRegex(AssertionError, 'child.*77'):
            self.run_lifecycle(private=True, child_error='77')
        last = self.snapshots()[-1]
        self.assertEqual(last['child'], {'evidence': 'failure-receipt', 'exitCode': 77})
        self.assertIn('uninstall.exe', last['files'])

    def test_parent_zero_and_removed_files_need_uninstall_success_receipt(self):
        (self.template.parent / 'uninstalled-1.7.0.ok').touch()
        with self.assertRaisesRegex(AssertionError, 'uninstalled-1.8.0.ok'):
            self.run_lifecycle(receipt=False)

    def test_child_failure_reports_its_own_error_instead_of_a_receipt_timeout(self):
        with self.assertRaisesRegex(AssertionError, 'child.*77'):
            self.run_lifecycle(child_error='77')
        self.assertTrue((self.template.parent / 'installed/uninstall.exe').is_file())

    def test_stale_failure_receipt_cannot_be_attributed_to_current_child(self):
        (self.template.parent / 'uninstalled-1.8.0.failed').write_text('77', encoding='ascii')
        with self.assertRaisesRegex(AssertionError, 'Stale'):
            self.run_lifecycle()

    def test_delayed_child_must_observe_the_second_lock_before_release(self):
        check = self.harness['check_busy_host']
        stage = self.template.parent
        app, uninstall = stage / 'test.exe', stage / 'uninstall.exe'
        app.touch()
        uninstall.touch()
        receipt = stage / 'uninstalled-1.8.0.ok'
        failure = receipt.with_suffix('.failed')
        calls = []
        now = [0.]

        def advance(delay):
            now[0] += delay

        def run(path, *args, cwd):
            calls.append(path)
            if len(calls) == 1:
                (stage / 'host-busy.signal').touch()
                advance(4.1)
                failure.write_text('77', encoding='ascii')
            elif len(calls) == 2:
                (stage / 'uninstall-preflight.signal').touch(exist_ok=False)
                advance(4.1)
                failure.write_text('85', encoding='ascii')
            # The last launcher returned without its child observing the host lock.

        (stage / 'uninstall-preflight.signal').touch()  # Previous late-reader probe.
        clock = SimpleNamespace(monotonic=lambda: now[0], sleep=advance)
        with patch.dict(check.__globals__, run=run, time=clock, read=lambda *a, **kw: '1.8.0',
                        print=lambda *a, **kw: None):
            with self.assertRaisesRegex(AssertionError, 'second lock'):
                check(app, uninstall, stage, receipt, failure, 'test', object(), '1.8.0')
        self.assertEqual(calls, [uninstall, uninstall, uninstall])

    def test_tauri_must_load_our_file_check_before_calling_it_in_both_sections(self):
        current = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        self.hooks.write_bytes(current.read_bytes())
        call = '  !insertmacro CheckIfAppIsRunning "$INSTDIR\\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"\n'
        for text in (f'!include "{self.hooks}"\n!include "utils.nsh"\n' + self.calls,
                     self.include + self.calls.replace(call, '', 1),
                     self.include + self.calls.replace(call, '', 1).replace('SectionEnd', call + 'SectionEnd', 1)):
            self.template.write_text(text, encoding='utf-8')
            with self.subTest(template=text), self.assertRaisesRegex(ValueError, 'CheckIfAppIsRunning'):
                self.harness['checked_template'](self.template)

    def test_busy_mode_cannot_start_with_a_real_registry_root(self):
        options = SimpleNamespace(private_busy=True, private_hive=False)
        with self.assertRaisesRegex(ValueError, 'private'):
            self.harness['exercise'](options)

    def test_recreation_requires_private_registry(self):
        options = SimpleNamespace(private_recreate=True, private_hive=False)
        with self.assertRaisesRegex(ValueError, 'private'):
            self.harness['exercise'](options)

    def test_replacement_requires_private_registry(self):
        options = SimpleNamespace(private_replace=True, private_hive=False)
        with self.assertRaisesRegex(ValueError, 'private'):
            self.harness['exercise'](options)

    def test_rewrite_requires_private_registry(self):
        options = SimpleNamespace(private_rewrite=True, private_hive=False)
        with self.assertRaisesRegex(ValueError, 'private'):
            self.harness['exercise'](options)

    def test_build_pins_the_full_host_digest_and_rejects_missing_input(self):
        guard = (Path(__file__).resolve().parents[2] /
                 'apps/framework/desktop/src-tauri/check-uninstall.mjs')
        host = self.template.parent / 'sample host.exe'
        output = self.template.parent / 'digest.txt'
        self.template.write_text(self.calls, encoding='utf-8-sig')
        line = self.calls[:self.calls.index('  Delete ')].count('\n')
        args = ['node', str(guard), str(self.template), f'{line}.37', str(host), str(output)]
        for suffix in (b'A', b'B'):
            host.write_bytes(b'x' * 65536 + suffix)
            output.touch()
            subprocess.run(args, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(output.read_bytes(), self.harness['digest'](host).encode('ascii'))
        host.unlink()
        output.write_bytes(b'')
        result = subprocess.run(args, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output.read_bytes(), b'')

    def test_content_check_precedes_backup_on_same_handle(self):
        hooks = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        source = hooks.read_text('utf-8-sig')
        remove = source.split('!define MOKU_UNINSTALL_DELETE_CHECKED', 1)[1].split('!macroend', 1)[0]
        self.assertIn('SetErrorLevel 83', remove)
        retire = 'MokuGuard::RetireHost /NOUNLOAD "$2"'
        self.assertIn(retire, remove)
        self.assertLess(remove.index('!insertmacro MokuHashHost'), remove.index(retire))
        self.assertLess(remove.index(retire), remove.index('CloseHandle(p r2'))
        self.assertIn('ReadFile(p r2,', source)
        self.assertIn('BCryptFinishHash(', source)

    def test_host_removal_is_bound_to_the_verified_handle(self):
        hooks = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        source = hooks.read_text('utf-8-sig')
        self.assertNotIn('kernel32::DeleteFileW(', source)
        self.assertNotIn('FILE_FLAG_DELETE_ON_CLOSE', source)
        remove = source.split('!define MOKU_UNINSTALL_DELETE_CHECKED', 1)[1].split('!macroend', 1)[0]
        self.assertNotIn('SetFileInformationByHandle(p r2', remove)
        native = hooks.with_name('installer-guard.cpp').read_text('utf-8-sig')
        self.assertIn('DuplicateHandle(', native)
        self.assertIn('FileRenameInfo', native)
        self.assertIn('SetErrorLevel 82', remove)
        self.assertIn('GetFileInformationByHandleEx(', source)

    def test_host_identity_is_recorded_and_checked_in_both_registry_modes(self):
        hooks = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        self.hooks.write_bytes(hooks.read_bytes())
        name = '"' + self.harness['HOST_ID'] + '"'
        source = self.hooks.read_text('utf-8-sig')
        self.assertEqual(sum(name in s and 'WriteRegStr SHCTX' in s for s in source.splitlines()), 1)
        self.assertEqual(sum(name in s and 'ReadRegStr ' in s for s in source.splitlines()), 2)
        fixture = self.harness['file_fixture'](self.include, self.template.with_suffix('.ini'),
                                               self.template, False)
        operations = [line.strip() for line in fixture.splitlines() if name in line]
        self.assertEqual(operations[1], '!insertmacro MokuExpect "MokuHostIdentity" "$3"')
        self.assertEqual([line.split()[0] for line in operations],
                         ['ReadINIStr', '!insertmacro', 'WriteINIStr', 'ReadINIStr'])

    def test_uninstall_jump_requires_one_immediately_following_host_delete(self):
        guard = (Path(__file__).resolve().parents[2] /
                 'apps/framework/desktop/src-tauri/check-uninstall.mjs')
        delete = '  Delete "$INSTDIR\\${MAINBINARYNAME}.exe"\n'
        resource = '  Delete "$INSTDIR\\other.dll"\n'
        call_line = self.calls[:self.calls.index(delete)].count('\n')
        for body, offset, accepted in (
                ('\n  ; host\n' + delete + resource, 0, True),
                (resource + delete, 0, False),
                (resource, 0, False),
                (delete + resource + delete, 0, False),
                ('  ; continued \\\n' + delete + resource, 0, False),
                (delete + resource, -1, False)):
            with self.subTest(body=body, offset=offset):
                self.template.write_text(self.calls.replace(delete, body), encoding='utf-8-sig')
                result = subprocess.run(['node', str(guard), str(self.template), f'{call_line + offset}.37'],
                                        capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(result.returncode == 0, accepted, result.stderr)
                if not accepted:
                    self.assertIn(b'Uninstall', result.stderr)

    def test_recreation_requires_same_file_and_content_after_uninstall(self):
        marker = self.template.parent / 'replacement.bin'
        app = self.template.parent / 'app.exe'
        marker.write_bytes(b'unrelated')
        expected = marker.stat(), self.harness['digest'](marker)
        verify = self.harness['verify_replacement']
        with self.assertRaisesRegex(AssertionError, 'deleted'):
            verify(app, *expected)
        app.write_bytes(marker.read_bytes())
        with self.assertRaisesRegex(AssertionError, 'replaced'):
            verify(app, *expected)
        app.unlink()
        marker.rename(app)
        verify(app, *expected)
        resource = app.parent / 'first-resource.dll'
        resource.touch()
        with self.assertRaisesRegex(AssertionError, 'first-resource'):
            verify(app, *expected)
        resource.unlink()
        app.write_bytes(b'changed')
        with self.assertRaisesRegex(AssertionError, 'modified'):
            verify(app, *expected)

    def test_missing_tauri_macro_does_not_silently_enable_forced_shutdown(self):
        current = Path(__file__).resolve().parents[2] / 'apps/framework/desktop/src-tauri/installer-hooks.nsh'
        source = current.read_text('utf-8-sig')
        self.assertIn('!macroundef CheckIfAppIsRunning', source)
        self.assertRegex(source, r'!else\s+!error "Expected Tauri utils\.nsh')
        self.assertNotIn('RmShutdown(', source)

    def test_missing_uninstaller_cannot_skip_final_verification(self):
        with self.assertRaisesRegex(AssertionError, 'uninstall.exe'):
            self.run_lifecycle(lose_uninstaller=True)

    def test_same_binary_cannot_prove_replacement_or_identify_the_uninstaller(self):
        with self.assertRaisesRegex(AssertionError, 'distinct'):
            self.run_lifecycle(same_binary=True)
        self.assertFalse((self.template.parent / 'installed').exists())

    def test_missing_receipt_still_checks_remembered_location(self):
        final_reads = []
        with self.assertRaisesRegex(AssertionError, 'uninstalled-1.8.0.ok'):
            self.run_lifecycle(receipt=False, final_reads=final_reads)
        self.assertTrue(any(key.startswith('Software\\MokuTest') for key in final_reads))

    def test_partial_install_reports_leftovers_and_rechecks_real_user_without_masking_exit_code(self):
        stage = self.template.parent
        product = 'MokuTest0123456789abcdef'
        target = stage / 'installed'
        packages = [(stage / 'old', '1.7.0', 'old'), (stage / 'new', '1.8.0', 'new')]
        check = self.harness['check_installations']
        options = SimpleNamespace(fixture_bad_version=False, private_hive=True, expect_denied=False,
                                  verify_apps_list=False)
        private = object()
        checked = []

        def run(path, *args, cwd):
            target.mkdir()
            (target / f'{product}.exe').touch()
            raise subprocess.CalledProcessError(74, path)

        def absent(key, *, root=None):
            if target.exists():
                checked.append((root, key))
                return root is None
            return True

        with patch.dict(check.__globals__, run=run, absent=absent):
            with self.assertRaises(subprocess.CalledProcessError) as error:
                check(options, packages, product, stage, target, stage / 'previous', None, private)
        self.assertEqual(error.exception.returncode, 74)
        entry = self.harness['UNINSTALL'] + '\\' + product
        self.assertIn((private, entry), checked)
        self.assertIn((None, entry), checked)
        self.assertIn(entry, ' '.join(getattr(error.exception, '__notes__', [])))

    def test_default_mode_needs_no_manual_confirmation(self):
        self.assertEqual(self.run_lifecycle(), ['1.7.0', '1.8.0', 'uninstall'])

    def test_list_checks_surround_real_registration_steps(self):
        events = self.run_lifecycle(verify_list=True, replies=['absent', '1.7.0', '1.8.0', 'absent'])
        self.assertEqual(events, ['list absent', '1.7.0', 'list 1.7.0', '1.8.0', 'list 1.8.0',
                                  'uninstall', 'list absent'])

    def test_wrong_list_version_fails_and_uninstalls(self):
        with self.assertRaisesRegex(AssertionError, '1.7.0') as error:
            self.run_lifecycle(verify_list=True, replies=['absent', '9.9.9'])
        self.assertFalse(getattr(error.exception, '__notes__', []))
        self.assertFalse((self.template.parent / 'installed/uninstall.exe').exists())

    def test_nul_input_is_not_an_interactive_apps_list_observer(self):
        script = Path(__file__).with_name('nsis-registration.py')
        missing = str(self.template.parent / 'missing')
        result = subprocess.run([sys.executable, '-B', str(script), '--verify-apps-list',
                                 '--template', missing, '--previous', missing, '--previous-sha256', 'unused',
                                 '--current', missing, '--current-sha256', 'unused'],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn(b'interactive Windows terminal', result.stderr)

    def test_bad_ini_version_requires_clean_rollback_without_running_an_uninstaller(self):
        stage = self.template.parent
        product = 'MokuTest0123456789abcdef'
        setup = stage / 'setup.exe'
        setup.touch()
        check = self.harness['check_installations']
        options = SimpleNamespace(fixture_bad_version=True, private_hive=False, expect_denied=False,
                                  verify_apps_list=False)
        packages = [(setup, '1.8.0', self.harness['digest'](setup))]
        for case in ('clean', 'wrong-code', 'entry', 'memory', 'worker', 'missing-ini', 'success'):
            target = stage / case
            fixture = stage / f'{case}.ini'
            fixture.write_text('', encoding='utf-16')

            def run(path, *args, cwd):
                self.assertEqual(path, setup)
                if case in ('entry', 'memory'):
                    section = (self.harness['UNINSTALL'] + '\\' + product if case == 'entry'
                               else f'Software\\{product}\\{product}')
                    fixture.write_text(f'[{section}]\nDefault=x\n', encoding='utf-16')
                if case == 'missing-ini':
                    fixture.unlink()
                if case == 'worker':
                    target.mkdir()
                    (target / 'worker.exe').touch()
                if case != 'success':
                    raise subprocess.CalledProcessError(76 if case == 'wrong-code' else 74, path)

            with self.subTest(case=case), patch.dict(check.__globals__, run=run, print=lambda *a, **kw: None):
                if case == 'clean':
                    check(options, packages, product, stage, target, stage / 'previous', fixture, None)
                else:
                    with self.assertRaises(FileNotFoundError if case == 'missing-ini' else AssertionError):
                        check(options, packages, product, stage, target, stage / 'previous', fixture, None)


    def test_failure_callback_can_precede_release_of_guard_handles(self):
        check = self.harness['expect_host_refusal']
        stage = self.template.parent
        app, uninstall = stage / 'host.exe', stage / 'uninstall.exe'
        manifest = stage / 'bundled-modules/app-manifest.json'
        manifest.parent.mkdir()
        for path in (app, uninstall, manifest):
            path.write_bytes(b'original')
        expected = app.stat(), self.harness['digest'](app)
        original_open = Path.open
        for name in ('receipt', 'handle', 'persistent'):
            with self.subTest(name=name):
                receipt = stage / (name + '.ok')
                failure = receipt.with_suffix('.failed')
                blocked = failure if name == 'receipt' else uninstall
                delays = []

                def open_file(path, *args, **kwargs):
                    if failure.exists() and path == blocked and (not delays or name == 'persistent'):
                        raise PermissionError('test child is still exiting')
                    return original_open(path, *args, **kwargs)

                def run(*args, **kwargs):
                    failure.write_text('82', encoding='ascii')

                clock = SimpleNamespace(monotonic=lambda: sum(delays), sleep=delays.append)
                with patch.object(Path, 'open', open_file), patch.dict(check.__globals__, run=run,
                        time=clock, read=lambda *args, **kwargs: '1.8.0', print=lambda *args, **kwargs: None):
                    args = (app, uninstall, stage, receipt, failure, 'entry', object(), '1.8.0', 'case-' + name, expected, '82')
                    if name == 'persistent':
                        with self.assertRaises(PermissionError):
                            check(*args)
                        self.assertLessEqual(sum(delays), 6)
                    else:
                        check(*args)
                    self.assertTrue(delays)


    def test_fast_packaging_is_opt_in_for_private_registry_or_ini_only(self):
        compress = self.harness['test_compression']
        text = '  SetCompressor /SOLID "lzma"\n'
        with patch.dict('os.environ', MOKU_TEST_FAST_NSIS='0'):
            self.assertEqual(compress(text, True), text)
        with patch.dict('os.environ', MOKU_TEST_FAST_NSIS='1'):
            self.assertEqual(compress(text, False), text)
            self.assertEqual(compress(text, True), '  SetCompressor /SOLID "zlib"\n')
            with self.assertRaisesRegex(ValueError, 'compressor'):
                compress(text + text, True)


if __name__ == '__main__':
    unittest.main()
