"""Exercise rollback and retry only inside a private Windows app hive and test profile."""
import argparse
from contextlib import ExitStack
import ctypes
import json
import msvcrt
from pathlib import Path
import runpy
import secrets
import subprocess
import sys
import time
import uuid
import winreg
import zipfile

from nsis_observations import digest, observe_file, observe_tree


resources = runpy.run_path(str(Path(__file__).with_name('nsis-resource-safety.py')))
nsis = resources['nsis']
WORKER = 'opendesk-worker.exe'


def validate_rollback(before, after, expected, actual, success):
    if actual != expected or success:
        raise AssertionError(f'Expected refusal {expected}, observed {actual} with success receipt {success}')
    changed = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
    if changed:
        raise AssertionError(f'Exit {actual} did not restore {changed}')


def resolve_collision(target, archive, previous, relative, incoming):
    """Simulate a user setting aside the foreign object after the 88 snapshot was saved."""
    assert sys.platform == 'win32' and target.resolve() == target and archive.resolve() == archive
    assert archive.parent == target.parent and archive.name == 'backups' and target.name == 'installed'
    folder, separator, name = relative.partition('/')
    assert separator and folder.startswith('.moku-backup-') and name == WORKER
    directory = target / folder
    private_copy = archive / 'user-worker.bin'
    worker = target / WORKER
    directory_id, files = observe_tree(directory)
    assert directory_id and files == {WORKER: previous}
    assert observe_file(worker) == incoming and not private_copy.exists()
    def move_private_file(source, destination, expected):
        # Both names can have an NTFS tunnel entry. In this private recovery
        # simulation, retain each file's *own* creation time across the move.
        # Never overwrite a contender, or accept a changed ID or payload.
        source.rename(destination)
        with destination.open('r+b') as stream:
            observed = observe_file(destination)
            if observed != expected:
                file_id, created = expected['identity'].rsplit(':', 1)
                assert observed['identity'].rsplit(':', 1)[0] == file_id
                assert observed['bytes'] == expected['bytes'] and observed['sha256'] == expected['sha256']
                handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
                stamp = ctypes.c_int64(int(created))
                if not ctypes.windll.kernel32.SetFileTime(handle, ctypes.byref(stamp), None, None):
                    raise ctypes.WinError()
        assert observe_file(destination) == expected

    move_private_file(worker, private_copy, incoming)
    assert observe_file(directory / WORKER) == previous
    move_private_file(directory / WORKER, worker, previous)
    assert observe_file(worker) == previous and observe_tree(directory) == (directory_id, {})
    directory.rmdir()
    return private_copy


def registry_values(root, key, view):
    """Keep key absence distinct from an empty key and record every value's type."""
    try:
        with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as handle:
            children, values, _ = winreg.QueryInfoKey(handle)
            return {'children': sorted(winreg.EnumKey(handle, i) for i in range(children)),
                    'values': sorted(winreg.EnumValue(handle, i) for i in range(values))}
    except FileNotFoundError:
        return None


class Rollback(resources['Matrix']):
    def __init__(self, stage, root):
        super().__init__(stage, root)
        self.profile = stage / 'profile'
        for directory in ('Desktop', 'Programs', 'Local', 'Roaming'):
            (self.profile / directory).mkdir(parents=True)
        for directory in ('Local', 'Roaming'):
            folder = self.profile / directory / ('test.local.' + self.product.lower()) / 'independent-plugin'
            folder.mkdir(parents=True)
            (folder / 'private.bin').write_bytes(secrets.token_bytes(32))
        self.original_profile = observe_tree(self.profile)
        self.arm = stage / 'rollback-test.arm'

    def snapshot(self):
        self.guard()
        root, files = observe_tree(self.target)
        keys = (self.manufacturer, self.location, self.entry)
        registry = {view: [registry_values(self.root, key, view) for key in keys] for view in nsis['VIEWS']}
        return dict(rootIdentity=root, files=files, registration=registry, profile=observe_tree(self.profile),
                    marker=observe_file(self.observer.marker))

    def failure(self, label, probe, expected, package=None, *, passive=False, explicit=False):
        before = self.snapshot()
        file = self.observer.directory / (label + '.json')
        if probe == 'conflict':
            incoming = self.stage / 'rollback-test.new'
            with incoming.open('xb') as stream:
                stream.write(secrets.token_bytes(32))
            foreign = observe_file(incoming)
        if probe:
            with self.arm.open('xb') as stream:
                stream.write(probe.encode('ascii'))
        receipt = self.stage / f'uninstalled-{self.version}.ok'
        failure = receipt.with_suffix('.failed')
        assert not receipt.exists() and not failure.exists()
        if package:
            setup, version, _ = package
            assert digest(setup) == self.observer.manifests[version]['installerSha256']
            args = ['/P', '/NS'] if passive else []
            if explicit:
                args.extend(['/NS', '/D=' + str(self.target)])
            else:
                args.extend(['/NS', '/UPDATE'] if self.version else ['/D=' + str(self.target)])
            try:
                nsis['run'](setup, '/S', *args, cwd=self.stage)
                code = 0
            except subprocess.CalledProcessError as error:
                code = error.returncode
        else:
            # A silent uninstall launcher may report 0 before the real child starts.
            uninstall = self.checked_uninstaller()
            nsis['run'](uninstall, '/S', cwd=self.stage)
            deadline = time.monotonic() + 30
            while not receipt.exists() and not failure.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            code = int(nsis['read_failure'](failure, uninstall)) if failure.is_file() else None

        after = self.snapshot()
        report = dict(case=label, probe=probe, expected=expected, exitCode=code, before=before, after=after,
                      successReceipt=receipt.exists())
        with file.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, indent=2)
        if probe == 'conflict':
            assert code == expected and not receipt.exists() and not incoming.exists()
            backup = resources['validate_recreation'](before, after, WORKER, foreign, code)
            resources['validate_repair_location'](self.stage, backup)
        else:
            validate_rollback(before, after, expected, code, receipt.exists())
            if self.target.exists():
                assert not list(self.target.glob('.moku-backup-*')), 'Rollback left a backup directory'
        # Archive test controls only after the independently observed state passes.
        if failure.is_file():
            failure.rename(file.with_suffix('.failed'))
        if probe:
            self.arm.rename(file.with_suffix('.arm'))
        self.passed += 1
        print('Verified', label, 'error', code, flush=True)
        if probe == 'conflict':
            retained = resolve_collision(self.target, self.backups, before['files'][WORKER], backup, foreign)
            assert self.snapshot() == before
            return retained, foreign

    def reject_move(self, current):
        # The test package is allowed to write only to its original target. Move
        # the disposable installation away first, keeping the original file IDs.
        self.guard()
        prior = self.snapshot()
        moved = self.stage / 'prior-install'
        assert not moved.exists() and self.target.resolve() == self.target
        self.target.rename(moved)
        original = observe_tree(moved)
        assert original == (prior['rootIdentity'], prior['files'])
        with ExitStack() as stack:
            for key, name, value in (
                (self.location, '', str(moved)),
                (self.entry, 'InstallLocation', f'"{moved}"'),
                (self.entry, 'DisplayIcon', f'"{moved / (self.product + ".exe")}"'),
                (self.entry, 'UninstallString', f'"{moved / "uninstall.exe"}"'),
            ):
                stack.enter_context(self.change_value(key, name, value))
            self.failure('move-directory', None, 84, current, explicit=True)
            assert observe_tree(moved) == original and not self.target.exists()
        moved.rename(self.target)
        assert self.snapshot() == prior

    def reject_wix(self, package):
        self.guard()
        key = nsis['UNINSTALL'] + '\\{' + str(uuid.uuid4()).upper() + '}'
        assert nsis['absent'](key, root=self.root) and nsis['absent'](key)
        with winreg.CreateKeyEx(self.root, key, 0, winreg.KEY_WRITE | nsis['VIEWS'][0]) as handle:
            for name in ('DisplayName', 'Publisher'):
                winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, self.product)
            winreg.SetValueEx(handle, 'WindowsInstaller', 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(handle, 'UninstallString', 0, winreg.REG_SZ,
                              f'"{self.stage / "nonexistent-wix-command.invalid"}"')
        before = [registry_values(self.root, key, view) for view in nsis['VIEWS']]
        assert before[0]
        try:
            self.failure('wix-registration', None, 84, package)
        finally:
            after = [registry_values(self.root, key, view) for view in nsis['VIEWS']]
            with (self.observer.directory / 'wix-key.json').open('x', encoding='utf-8') as stream:
                json.dump(dict(key=key, before=before, after=after), stream, indent=2)
            assert after == before and nsis['absent'](key)
        winreg.DeleteKeyEx(self.root, key)

    def cleanup_conflict(self, template, source):
        """A nonempty backup must not turn a committed install into a rollback."""
        self.guard()
        assert not self.target.exists()
        setup, version, host = nsis['build'](
            template, self.stage, source, self.product, self.target, None, False,
            self.stage / 'test-registry.dat', observer=self.observer, private_profile=self.profile,
            probe_cleanup=True)
        assert digest(setup) == self.observer.manifests[version]['installerSha256']
        try:
            with nsis['observe'](self.observer, 'cleanup-conflict', version):
                nsis['run'](setup, '/S', '/NS', '/D=' + str(self.target), cwd=self.stage)
        except subprocess.CalledProcessError as error:
            assert error.returncode == 89
        else:
            raise AssertionError('Cleanup of a nonempty backup reported success')
        extra, = self.target.glob('.moku-backup-*/observer.ok')
        assert extra.is_file() and extra.resolve() == extra
        assert nsis['read'](self.entry, 'DisplayVersion', root=self.root) == version
        assert digest(self.target / (self.product + '.exe')) == host
        self.version = version
        self.uninstaller = observe_file(self.target / 'uninstall.exe')
        assert self.uninstaller
        self.retry_uninstall(extra, observe_file(extra), 'after-cleanup-failure')
        nsis['cleanup_registration'](self.root, self.manufacturer, self.location, self.entry, self.target)
        print('PRIVATE POST-COMMIT CLEANUP CONFLICT PASSED', flush=True)

    def wizard(self, old, template, source):
        """Cancel at the directory page, then upgrade through /P without /S."""
        self.install(old)
        self.guard()
        setup, version, host = nsis['build'](
            template, self.stage, source, self.product, self.target, None, False,
            self.stage / 'test-registry.dat', observer=self.observer, private_profile=self.profile,
            probe_directory=True)
        assert digest(setup) == self.observer.manifests[version]['installerSha256']
        marker = self.stage / 'cancel-directory.ok'
        assert not marker.exists()
        before = self.snapshot()
        try:
            nsis['run'](setup, '/NS', cwd=self.stage)
        except subprocess.CalledProcessError as error:
            assert error.returncode == 2 and marker.is_file()
        else:
            raise AssertionError('Directory-page cancellation was not reached')
        assert before == self.snapshot()
        assert digest(setup) == self.observer.manifests[version]['installerSha256']
        with nsis['observe'](self.observer, 'passive-upgrade', version):
            nsis['run'](setup, '/P', '/NS', '/UPDATE', cwd=self.stage)
        assert nsis['read'](self.entry, 'DisplayVersion', root=self.root) == version
        assert digest(self.target / (self.product + '.exe')) == host
        self.version = version
        self.uninstaller = observe_file(self.target / 'uninstall.exe')
        assert self.uninstaller
        self.finish()
        assert observe_tree(self.profile) == self.original_profile
        print('PRIVATE DIRECTORY CANCEL AND PASSIVE UPGRADE PASSED', flush=True)

    def exercise(self, old, current):
        assert old[2] != current[2] and tuple(map(int, old[1].split('.'))) < tuple(map(int, current[1].split('.')))
        assert not self.target.exists()
        self.reject_wix(old)
        for probe, code in [('denied', 73), ('dependency', 1), ('space', 87), ('volume', 87),
                            ('publish', 86), ('registration', 74)]:
            self.failure('fresh-' + probe, probe, code, old)
        self.target.mkdir()
        self.failure('empty-shortcut', 'shortcut', 86, old)
        private = self.target / 'private.txt'
        private.write_bytes(secrets.token_bytes(32))
        original = observe_file(private)
        self.failure('nonempty-registration', 'registration', 74, old, passive=True)
        self.install(old)
        for folder in ('Programs', 'Desktop'):
            assert observe_file(self.profile / folder / (self.product + '.lnk'))
        self.failure('reinstall-publish', 'publish', 86, old)
        self.install(old)
        self.reject_move(current)
        for probe, code in [('denied', 73), ('space', 87), ('volume', 87), ('publish', 86), ('registration', 74)]:
            self.failure('upgrade-' + probe, probe, code, current)
        self.install(current)
        self.failure('downgrade', None, 84, old)
        self.failure('uninstall-remove', 'remove', 86)
        self.failure('uninstall-unregistered', 'unregistered', 76)
        assert observe_file(private) == original
        self.retry_uninstall(private, original, 'after-removal-failure')
        self.install(old)
        retained, foreign = self.failure('upgrade-conflict', 'conflict', 88, current)
        self.install(current)
        self.retry_uninstall(private, original, 'after-conflict-repair')
        assert observe_file(retained) == foreign
        nsis['cleanup_registration'](self.root, self.manufacturer, self.location, self.entry, self.target)
        print('PRIVATE ROLLBACK CHECKS PASSED:', self.passed, 'including conflict and clean retries', flush=True)

    def retry_uninstall(self, private, original, label):
        # Clean retry with the restored uninstaller. Keep the foreign file in place.
        receipt = self.stage / f'uninstalled-{self.version}.ok'
        nsis['run'](self.checked_uninstaller(), '/S', cwd=self.stage)
        deadline = time.monotonic() + 30
        while not receipt.exists() and not receipt.with_suffix('.failed').exists() and time.monotonic() < deadline:
            time.sleep(.05)
        assert receipt.exists() and not receipt.with_suffix('.failed').exists()
        assert observe_tree(self.target)[1] == {private.relative_to(self.target).as_posix(): original}
        assert observe_tree(self.profile) == self.original_profile
        assert nsis['absent'](self.entry, root=self.root)
        receipt.rename(self.backups / (label + '.ok'))
        self.version = self.uninstaller = None


def exercise(args):
    assert digest(args.current / 'MokuDesk.exe') == args.current_sha256.lower()
    assert digest(args.previous) == args.previous_sha256.lower()
    stage = resources['ROOT'] / '.cache' / ('MokuTest' + secrets.token_hex(8))
    assert not any(c in str(p) for p in (stage, args.current, args.template) for c in '"$\r\n')
    assert stage.resolve() == stage
    stage.mkdir()
    print('Private fixture', stage, flush=True)
    previous = stage / 'previous'
    with zipfile.ZipFile(args.previous) as archive:
        assert all((previous / name).resolve().is_relative_to(previous) and ':' not in name
                   for name in archive.namelist())
        archive.extractall(previous)
    with nsis['registry_root'](stage / 'test-registry.dat', stage.name) as root:
        cases = Rollback(stage, root)
        if args.cleanup_only:
            cases.cleanup_conflict(args.template, args.current)
        elif args.wizard:
            cases.wizard(cases.build(args.template, previous), args.template, args.current)
        elif args.wix_only:
            cases.reject_wix(cases.build(args.template, previous))
        elif args.unregister_only:
            cases.install(cases.build(args.template, args.current))
            cases.failure('uninstall-unregistered', 'unregistered', 76)
            cases.finish()
        else:
            cases.exercise(cases.build(args.template, previous), cases.build(args.template, args.current))
        assert nsis['absent'](cases.entry) and nsis['absent'](cases.manufacturer)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--template', type=Path, required=True)
    parser.add_argument('--previous', type=Path, required=True)
    parser.add_argument('--previous-sha256', required=True)
    parser.add_argument('--current', type=Path, required=True)
    parser.add_argument('--current-sha256', required=True)
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument('--cleanup-only', action='store_true', help='Protect foreign content during backup cleanup')
    cases.add_argument('--wizard', action='store_true', help='Cancel at directory selection then test /P')
    cases.add_argument('--wix-only', action='store_true', help='Run only the private WiX registration case')
    cases.add_argument('--unregister-only', action='store_true', help='Fail after unregistering a complete installation')
    options = parser.parse_args()
    if not __debug__ or sys.platform != 'win32':
        parser.error('Requires Windows Python with assertions enabled')
    options.template = options.template.resolve(strict=True)
    options.current = options.current.resolve(strict=True)
    exercise(options)
