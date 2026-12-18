"""Synthetic profile delivery only. Never run quick-install, setup or an installed app."""
from contextlib import ExitStack, nullcontext, redirect_stdout
import io
import json
import os
import hashlib
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
import zipfile
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'


@unittest.skipUnless(sys.platform == 'win32', 'Windows edition delivery')
class QuickInstallTests(unittest.TestCase):
    def test_script_does_not_force_copy_or_adjust_integrity(self):
        text = (SCRIPTS / 'quick-install.ps1').read_text('utf-8-sig')
        self.assertNotIn('Copy-Item -Force', text)
        self.assertNotIn('icacls', text)
        self.assertNotIn(r"$env:LOCALAPPDATA 'MokuDesk\opendesk.exe'", text)
        self.assertIn('quick_install.py', text)

    def fixture(self):
        api = runpy.run_path(str(SCRIPTS / 'quick_install.py'))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        packages = root / 'edition/packages'
        inbox = root / 'data/module-packages/inbox'
        packages.mkdir(parents=True)
        inbox.mkdir(parents=True)
        name = 'demo-1.0.0.ndpkg'
        (packages / name).write_bytes(b'owned')
        item = {'id': 'demo', 'version': '1.0.0', 'file': 'packages/' + name, 'bytes': 5,
                'sha256': hashlib.sha256(b'owned').hexdigest()}
        return api, packages.parent, item, inbox / name

    def test_conflict_keeps_private_package_and_identical_copy_is_reused(self):
        api, edition, item, target = self.fixture()
        target.write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'conflict'):
            api['deliver'](edition, [item], target.parent)
        self.assertEqual(target.read_bytes(), b'other')
        target.write_bytes(b'owned')
        original = target.stat().st_ino
        api['deliver'](edition, [item], target.parent)
        self.assertEqual(target.stat().st_ino, original)
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_publishes_only_verified_declared_files(self):
        api, edition, item, target = self.fixture()
        for bad in [dict(item, sha256='0' * 64), dict(item, file='packages/../other.ndpkg')]:
            with self.assertRaises(ValueError):
                api['deliver'](edition, [bad], target.parent)
            self.assertFalse(target.exists())
        api['deliver'](edition, [item], target.parent)
        self.assertEqual(target.read_bytes(), b'owned')
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_file_created_between_preflight_and_publish_wins(self):
        api, edition, item, target = self.fixture()
        publish = api['publish']
        def collision(*args):
            target.write_bytes(b'private')
            publish(*args)
        with patch.dict(api['deliver'].__globals__, publish=collision), self.assertRaises(OSError):
            api['deliver'](edition, [item], target.parent)
        self.assertEqual(target.read_bytes(), b'private')
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_redirected_inbox_cannot_write_through_a_junction(self):
        api, edition, item, target = self.fixture()
        with ExitStack() as stack:
            api['pin_directory'](stack, target.parent)
            with self.assertRaises(OSError):
                target.parent.rename(edition.parent / 'renamed')
        target.parent.rmdir()
        outside = edition.parent / 'outside'
        outside.mkdir()
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                        'New-Item -ItemType Junction -Path $env:TEST_LINK -Target $env:TEST_OUTSIDE -ErrorAction Stop | Out-Null'],
                       check=True, env={**os.environ, 'TEST_LINK': str(target.parent), 'TEST_OUTSIDE': str(outside)},
                       creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            with self.assertRaises((OSError, ValueError)):
                api['deliver'](edition, [item], target.parent)
            self.assertEqual(list(outside.iterdir()), [])
        finally:
            target.parent.rmdir()

    def test_only_registered_root_and_current_host_identity_can_launch(self):
        api, edition, _, _ = self.fixture()
        host = edition / 'opendesk.exe'
        host.write_bytes(b'host')
        sha = hashlib.sha256(b'host').hexdigest()
        data = dict(manifestSha256='1' * 64, version='1.0.0', files=[
            dict(path='opendesk.exe', kind='host', bytes=4, sha256=sha)])
        with ExitStack() as stack:
            root_id = api['identity'](api['pin_directory'](stack, edition))
            host_id = api['identity'](api['pin_file'](stack, host))
        fields = {'InstallLocation': f'"{edition}"', 'DisplayVersion': '1.0.0', 'MainBinaryName': host.name,
                  'MokuHostIdentity': host_id,
                  'MokuReceipt': f'v1|generation|{"1" * 64}|1.0.0|2|{root_id}',
                  'MokuFile.0': f'generation|host|{host.name}|{host_id}|{sha}|new'}
        with ExitStack() as stack:
            self.assertEqual(api['verified_host'](stack, fields, data), host)
            with self.assertRaises(ValueError):
                api['verified_host'](stack, dict(fields, MokuReceipt='pending'), data)
            with self.assertRaises(OSError):
                host.rename(edition / 'renamed.exe')
        host.rename(edition / 'old.exe')
        host.write_bytes(b'host')
        with ExitStack() as stack, self.assertRaises(ValueError):
            api['verified_host'](stack, fields, data)

    def test_resume_uses_local_artifacts_before_any_checkout_or_rebuild(self):
        text = (SCRIPTS / 'quick-install.ps1').read_text('utf-8-sig')
        self.assertIn('[switch]$Resume', text)
        route = text[text.index('if ($Resume)'):text.index('# 1. Environment preflight')]
        self.assertIn('--resume', route)
        self.assertIn('return', route)
        self.assertNotIn('npm ', route)

    def test_offline_resume_passes_profile_and_version_to_local_helper(self):
        self.check_offline_resume('powershell.exe')

    @unittest.skipUnless(shutil.which('pwsh.exe'), 'PowerShell 7 unavailable')
    def test_offline_resume_powershell_7(self):
        self.check_offline_resume('pwsh.exe')

    def check_offline_resume(self, shell):
        # Exercise the local PowerShell entry with no checkout/build code and
        # only an argument recorder in place of the actual installer helper.
        script = (SCRIPTS / 'quick-install.ps1').read_text('utf-8-sig')
        prefix, marker, _ = script.partition('# 1. Environment preflight')
        self.assertTrue(marker)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / 'local checkout'
            scripts = repo / 'scripts'
            scripts.mkdir(parents=True)
            venv.EnvBuilder(with_pip=False).create(repo / '.venv')
            (repo / 'package.json').write_text('{"version":"1.0.0"}', encoding='utf-8')
            (scripts / 'quick_install.py').write_text(
                "import json, pathlib, sys\n"
                "pathlib.Path(__file__).with_name('args.json').write_text(json.dumps(sys.argv[1:]))\n",
                encoding='utf-8',
            )
            entry = scripts / 'quick-install.ps1'
            entry.write_text(prefix + "throw 'Unexpected preflight'\n", encoding='utf-8-sig')
            result = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-File', str(entry),
                                     '-Profile', 'minimal-dsh', '-Resume'], capture_output=True,
                                    timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
            if b'about_Execution_Policies' in result.stderr and b'UnauthorizedAccess' in result.stderr:
                self.skipTest('Local unsigned PowerShell scripts disabled by execution policy')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads((scripts / 'args.json').read_text('utf-8')),
                             ['minimal-dsh', '1.0.0', '--resume'])

    def test_copy_failure_in_second_package_does_not_publish_first(self):
        api, edition, item, target = self.fixture()
        second = dict(item, id='next', file='packages/next-1.0.0.ndpkg')
        (edition / second['file']).write_bytes(b'owned')
        copy = api['shutil'].copyfileobj
        def fail_late(src, dst):
            if Path(src.name).name.startswith('next'):
                raise OSError('second copy failed')
            return copy(src, dst)
        with patch.object(api['shutil'], 'copyfileobj', fail_late), self.assertRaises(OSError):
            api['deliver'](edition, [item, second], target.parent)
        self.assertEqual(list(target.parent.iterdir()), [])

    def test_exit_while_copying_leaves_no_partial_file_or_published_prefix(self):
        api, edition, item, target = self.fixture()
        second = dict(item, id='next', file='packages/next-1.0.0.ndpkg')
        (edition / second['file']).write_bytes(b'owned')
        # Terminate only this disposable delivery process. No setup, registry or launch.
        child = """import json, os, runpy, shutil, sys
from pathlib import Path
api = runpy.run_path(sys.argv[1])
original = shutil.copyfileobj
def stop(src, dst):
    if Path(src.name).name.startswith('next'):
        dst.write(b'x')
        dst.flush()
        os._exit(93)
    original(src, dst)
shutil.copyfileobj = stop
api['deliver'](Path(sys.argv[2]), json.loads(sys.argv[3]), Path(sys.argv[4]))
"""
        private = target.parent / 'private.part'
        private.write_bytes(b'unrelated')
        result = subprocess.run([sys.executable, '-I', '-B', '-c', child, str(SCRIPTS / 'quick_install.py'),
                                 str(edition), json.dumps([item, second]), str(target.parent)],
                                timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 93)
        self.assertEqual(list(target.parent.iterdir()), [private])
        api['deliver'](edition, [item, second], target.parent)
        self.assertEqual(private.read_bytes(), b'unrelated')
        self.assertEqual(target.read_bytes(), b'owned')

    def test_termination_just_before_rename_does_not_orphan_complete_staging(self):
        api, edition, item, target = self.fixture()
        # Stop inside the Windows call boundary after all package bytes passed validation.
        script = """import json, os, runpy, sys
from pathlib import Path
api = runpy.run_path(sys.argv[1])
kernel = api['kernel']
original = kernel.SetFileInformationByHandle
def stop(handle, kind, *args):
    if kind == 3:
        os._exit(93)
    return original(handle, kind, *args)
kernel.SetFileInformationByHandle = stop
api['deliver'](Path(sys.argv[2]), json.loads(sys.argv[3]), Path(sys.argv[4]))
"""
        result = subprocess.run([sys.executable, '-I', '-B', '-c', script, str(SCRIPTS / 'quick_install.py'),
                                 str(edition), json.dumps([item]), str(target.parent)],
                                timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 93)
        self.assertEqual(list(target.parent.iterdir()), [])

    def batch(self):
        api, old, _, target = self.fixture()
        base = old.parent
        root = base / 'custom install'
        root.mkdir()
        host = root / 'opendesk.exe'
        host.write_bytes(b'host')
        worker = root / 'opendesk-worker.exe'
        worker.write_bytes(b'worker')
        uninstall = root / 'uninstall.exe'
        uninstall.write_bytes(b'uninstall')
        edition = base / 'dist/editions/minimal/1.0.0'
        (edition / 'packages').mkdir(parents=True)
        (base / 'config').mkdir()
        lock = base / 'maintenance/lock'
        lock.parent.mkdir()
        lock.touch()

        def digest(path):
            return hashlib.sha256(path.read_bytes()).hexdigest()
        def entry(file, kind):
            return dict(path=file.name, kind=kind, bytes=file.stat().st_size, sha256=digest(file))
        def write(name, values):
            name.write_text(json.dumps(values), encoding='utf-8')
        setup = edition / 'MokuDesk_1.0.0_x64-setup.exe'
        setup.write_bytes(b'fake setup')
        installer = dict(file=setup.name, bytes=setup.stat().st_size, sha256=digest(setup))
        build = dict(schemaVersion=1, version='1.0.0', isolated=False, product='MokuDesk', mainBinary=host.name,
                     journalSha256='a' * 64,
                     files=[entry(host, 'host'), entry(worker, 'worker')])
        build['manifestSha256'] = hashlib.sha256(json.dumps(build, separators=(',', ':')).encode()).hexdigest()
        build['installerSha256'] = digest(setup)
        write(base / 'dist/app-build.json', dict(schemaVersion=2, version='1.0.0', installer=installer, installerBuild=build))
        ids = ['demo', 'next']
        write(base / 'config/profiles.json', dict(schemaVersion=1, profiles=dict(minimal=dict(modules=ids))))
        modules = []
        for name in ids:
            file = f'packages/{name}-1.0.0.ndpkg'
            path = edition / file
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('manifest.json', json.dumps(dict(id=name, version='1.0.0', schemaVersion=1)))
            modules.append(dict(id=name, version='1.0.0', file=file, sha256=digest(path), bytes=path.stat().st_size))
        manifest = edition / 'edition-manifest.json'
        write(manifest, dict(schemaVersion=1, profile='minimal', hostVersion='1.0.0', installer=installer, modules=modules))
        guide = edition / 'README-INSTALL.txt'
        guide.write_bytes(b'instructions')
        (edition / 'SHA256SUMS.txt').write_text(''.join(f"{item['sha256']}  {item['file']}\n"
            for item in [installer, *modules, dict(file=manifest.name, sha256=digest(manifest)),
                         dict(file=guide.name, sha256=digest(guide))]), encoding='utf-8')
        generation = '{55555555-1111-2222-3333-444444444444}'
        with ExitStack() as pins:
            folder = api['identity'](api['pin_directory'](pins, root))
            fields = dict(InstallLocation=f'"{root}"', DisplayVersion='1.0.0', MainBinaryName=host.name,
                          UninstallString=f'"{uninstall}"', DisplayName='MokuDesk',
                          MokuReceipt=f"v1|{generation}|{build['manifestSha256']}|1.0.0|3|{folder}")
            for i, item in enumerate([*build['files'], entry(uninstall, 'uninstaller')]):
                identity = api['identity'](api['pin_file'](pins, root / item['path']))
                fields['MokuFile.' + str(i)] = '|'.join(
                    [generation, item['kind'], item['path'], identity, item['sha256'], 'new'])
                if i == 0:
                    fields['MokuHostIdentity'] = identity
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch.dict(api['install'].__globals__, __file__=str(base / 'scripts/quick_install.py'),
                                         maintenance_directory=lambda: lock.parent))
        patches.enter_context(patch.dict(os.environ, OPENDESK_DATA_DIR=str(target.parents[2])))
        registry = api['winreg']
        patches.enter_context(patch.object(registry, 'OpenKey', return_value=nullcontext()))
        patches.enter_context(patch.object(registry, 'QueryValueEx', side_effect=lambda key, name:
                                           (fields[name], registry.REG_SZ)))
        run = patches.enter_context(patch.object(subprocess, 'run'))
        launch = patches.enter_context(patch.object(subprocess, 'Popen'))
        output = patches.enter_context(redirect_stdout(io.StringIO()))
        return api, edition, host, target, fields, lock, run, launch, output

    def test_damaged_later_package_rejected_before_running_setup(self):
        api, edition, _, target, _, _, run, launch, _ = self.batch()
        (edition / 'packages/next-1.0.0.ndpkg').write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0')
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_retry_pins_verified_nondefault_install_and_fills_only_missing_package(self):
        api, edition, host, target, fields, _, run, launch, output = self.batch()
        original = api['publish']
        second = target.with_name('next-1.0.0.ndpkg')
        def interrupt(handle, path):
            if path == second:
                raise OSError('synthetic interruption')
            original(handle, path)
        with patch.dict(api['deliver'].__globals__, publish=interrupt), self.assertRaises(OSError):
            api['install']('minimal', '1.0.0')
        self.assertTrue(target.exists())
        self.assertFalse(second.exists())
        self.assertIn('[host] reused', output.getvalue())
        self.assertIn('[packages] failed', output.getvalue())
        launch.assert_not_called()
        first = target.stat().st_ino
        api['install']('minimal', '1.0.0', resume=True)
        self.assertEqual(first, target.stat().st_ino)
        self.assertEqual(second.read_bytes(), (edition / 'packages' / second.name).read_bytes())
        run.assert_not_called()
        launch.assert_called_once_with([str(host)], cwd=host.parent)
        self.assertIn('[packages] reused', output.getvalue())

    def test_conflicting_worker_blocks_host_reuse_and_launch(self):
        api, _, host, target, _, _, run, launch, _ = self.batch()
        (host.parent / 'opendesk-worker.exe').write_bytes(b'edited')
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0')
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_resume_refuses_a_different_installed_build(self):
        api, _, _, target, fields, _, run, launch, _ = self.batch()
        fields['MokuReceipt'] = fields['MokuReceipt'].replace(fields['MokuReceipt'].split('|')[2], 'a' * 64)
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0', resume=True)
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_pending_maintenance_or_busy_lock_blocks_delivery(self):
        api, _, _, target, _, lock, run, launch, _ = self.batch()
        pending = lock.with_name('pending.bin')
        pending.write_bytes(b'unverified')
        with self.assertRaises((ValueError, OSError)):
            api['install']('minimal', '1.0.0')
        self.assertFalse(target.exists())
        self.assertFalse(launch.called)
        pending.unlink()
        with ExitStack() as pins:
            handle = api['opened'](lock, 0xc0000000, 0)
            pins.callback(api['kernel'].CloseHandle, handle)
            with self.assertRaises(OSError):
                api['install']('minimal', '1.0.0')
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_setup_exit_and_launch_error_are_distinct_from_delivery(self):
        api, edition, host, target, fields, _, run, launch, output = self.batch()
        api['winreg'].OpenKey.side_effect = [FileNotFoundError(), nullcontext()]
        run.side_effect = subprocess.CalledProcessError(90, ['test'])
        with self.assertRaises(subprocess.CalledProcessError):
            api['install']('minimal', '1.0.0')
        launch.assert_not_called()
        self.assertFalse(target.exists())
        self.assertIn('[host] failed', output.getvalue())
        run.side_effect = None
        launch.side_effect = OSError('launch failed')
        with self.assertRaises(OSError):
            api['install']('minimal', '1.0.0')
        self.assertTrue(target.exists())
        self.assertIn('[launch] failed', output.getvalue())

    def test_resume_or_launch_requires_shared_lock_for_registered_build(self):
        api, _, _, target, _, lock, run, launch, _ = self.batch()
        lock.unlink()
        with self.assertRaises((OSError, ValueError)):
            api['install']('minimal', '1.0.0', resume=True)
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_setup_is_rechecked_and_launch_uses_exact_registered_path(self):
        api, edition, host, target, _, lock, run, launch, output = self.batch()
        api['winreg'].OpenKey.side_effect = [FileNotFoundError(), nullcontext()]
        api['install']('minimal', '1.0.0')
        run.assert_called_once_with([str(edition / 'MokuDesk_1.0.0_x64-setup.exe'), '/S'],
                                    check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        launch.assert_called_once_with([str(host)], cwd=host.parent)
        self.assertIn('[host] installed', output.getvalue())
        self.assertTrue(target.is_file())

    def test_resume_preserves_replaced_uninstaller_and_runs_nothing(self):
        api, _, host, target, _, _, run, launch, _ = self.batch()
        uninstaller = host.with_name('uninstall.exe')
        uninstaller.rename(host.with_name('original.exe'))
        uninstaller.write_bytes(b'uninstall')
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0', resume=True)
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_recovery_handles_commit_without_reinstalling(self):
        api, edition, host, target, _, lock, run, launch, _ = self.batch()
        lock.write_bytes(b'tail')
        run.side_effect = lambda *args, **kwargs: lock.write_bytes(b'')
        api['install']('minimal', '1.0.0', resume=True)
        run.assert_called_once_with([str(edition / 'MokuDesk_1.0.0_x64-setup.exe'), '/S', '/NS', '/RECOVER'],
                                    check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        launch.assert_called_once_with([str(host)], cwd=host.parent)
        self.assertTrue(target.is_file())

    def test_batch_checksum_list_and_build_digest_are_verified(self):
        api, edition, _, target, _, _, run, launch, _ = self.batch()
        sums = edition / 'SHA256SUMS.txt'
        data = sums.read_bytes()
        sums.write_bytes(data + data)
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0', resume=True)
        sums.write_bytes(data)
        receipt = edition.parents[2] / 'app-build.json'
        receipt.write_text(receipt.read_text('utf-8').replace('opendesk-worker.exe', 'replaced.exe'), encoding='utf-8')
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0', resume=True)
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_resume_never_installs_when_recovery_leaves_no_registration(self):
        api, _, _, target, _, lock, run, launch, _ = self.batch()
        lock.write_bytes(b'tail')
        run.side_effect = lambda *args, **kwargs: lock.write_bytes(b'')
        api['winreg'].OpenKey.side_effect = FileNotFoundError()
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0', resume=True)
        self.assertEqual([call.args[0][1:] for call in run.call_args_list], [['/S', '/NS', '/RECOVER']])
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_resume_cannot_pass_recover_to_an_old_installer(self):
        api, edition, _, target, _, lock, run, launch, _ = self.batch()
        lock.write_bytes(b'tail')
        path = edition.parents[2] / 'app-build.json'
        receipt = json.loads(path.read_text('utf-8'))
        build = receipt['installerBuild']
        del build['journalSha256']
        payload = {k: v for k, v in build.items() if k not in ('manifestSha256', 'installerSha256')}
        build['manifestSha256'] = hashlib.sha256(json.dumps(payload, separators=(',', ':')).encode()).hexdigest()
        path.write_text(json.dumps(receipt), encoding='utf-8')
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0', resume=True)
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())

    def test_resume_rejects_package_identity_drift_even_when_archive_hash_is_updated(self):
        api, edition, _, target, _, _, run, launch, _ = self.batch()
        manifest = edition / 'edition-manifest.json'
        data = json.loads(manifest.read_text('utf-8'))
        item = data['modules'][1]
        path = edition / item['file']
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('manifest.json', '{"id":"other","version":"1.0.0","schemaVersion":1}')
        item.update(bytes=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        manifest.write_text(json.dumps(data), encoding='utf-8')
        guide = edition / 'README-INSTALL.txt'
        records = [data['installer'], *data['modules'],
                   dict(file=manifest.name, sha256=hashlib.sha256(manifest.read_bytes()).hexdigest()),
                   dict(file=guide.name, sha256=hashlib.sha256(guide.read_bytes()).hexdigest())]
        (edition / 'SHA256SUMS.txt').write_text(''.join(f"{record['sha256']}  {record['file']}\n"
                                                        for record in records), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'package identity mismatch'):
            api['install']('minimal', '1.0.0', resume=True)
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())


    def test_resume_requires_declared_edition_guide_and_no_unexpected_checksums(self):
        api, edition, _, target, _, _, run, launch, _ = self.batch()
        guide = edition / 'README-INSTALL.txt'
        saved = guide.read_bytes()
        guide.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0', resume=True)
        guide.write_bytes(saved)
        with (edition / 'SHA256SUMS.txt').open('a', encoding='utf-8') as sums:
            sums.write('a' * 64 + '  ../unexpected\n')
        with self.assertRaises(ValueError):
            api['install']('minimal', '1.0.0', resume=True)
        run.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(target.exists())
