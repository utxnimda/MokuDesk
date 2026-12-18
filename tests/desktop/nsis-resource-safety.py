"""Exercise Windows NSIS ownership checks only with disposable packages and private hives."""
import _winapi
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import runpy
import secrets
import shutil
import subprocess
import sys
import time
import winreg
import zipfile

from nsis_observations import digest, observe_file, observe_tree, shortcut_paths


nsis = runpy.run_path(str(Path(__file__).with_name('nsis-registration.py')))
ROOT = Path(__file__).resolve().parents[2]
RESOURCES = {'worker': 'opendesk-worker.exe', 'runtime': '_internal/base_library.zip',
             'bundled': 'bundled-modules/app-manifest.json', 'uninstaller': 'uninstall.exe'}
REGISTRY_CASES = ('changed-publisher', 'foreign-value', 'foreign-subkey')
RECREATE = {'worker': 'worker', 'library': 'runtime', 'manifest': 'bundled', 'uninstaller': 'uninstaller'}


def validate_conflict(report):
    """A refusal must preserve the entire observed instance, not just the changed path."""
    name = report['case']
    if report['exitCode'] not in (77, 78, 79, 82, 83, 84, 85, 86) or report['successReceipt']:
        raise AssertionError(f'{name} did not refuse the conflict (exit {report["exitCode"]})')
    if report['before'] != report['after']:
        raise AssertionError(f'{name} changed the installation or registration before refusing')


def validate_recreation(before, after, path, incoming, code):
    """Retain both objects. Every unrelated file and registration must be restored."""
    assert code == 88, f'Expected incomplete rollback, got {code}'
    files = after['files']
    names = [name for name in files if name.startswith('.moku-backup-') and name.partition('/')[2] == path]
    assert len(names) == 1, f'Expected one backup of {path}'
    expected = {**before['files'], path: incoming, names[0]: before['files'][path]}
    assert after == dict(before, files=expected), f'Collision lost a file or registration at {path}'
    return names[0]


def validate_repair_location(stage, relative):
    lines = (stage / 'guard-errors.log').read_text('ascii', errors='replace').splitlines()
    folder, _, path = relative.partition('/')
    assert any(line.startswith('88 ') and folder in line and path.replace('/', '\\') in line.replace('/', '\\')
               for line in lines), f'No recovery path for {relative}'


class Matrix:
    def __init__(self, stage, root):
        self.stage, self.root, self.product = stage, root, stage.name
        self.target = stage / 'installed'
        self.entry = nsis['UNINSTALL'] + '\\' + self.product
        self.manufacturer = 'Software\\' + self.product
        self.location = self.manufacturer + '\\' + self.product
        self.observer = nsis['PrivateObservations'](stage, self.target, self.product, root)
        self.guard()
        self.backups = stage / 'backups'
        self.backups.mkdir()
        self.version = self.uninstaller = None
        self.profile = None
        self.passed = 0

    def guard(self):
        assert self.root != winreg.HKEY_CURRENT_USER
        assert nsis['read'](nsis['UNINSTALL'], 'TestOwner', root=self.root) == self.product
        assert self.stage.resolve() == self.stage and self.stage.parent == ROOT / '.cache'

    def build(self, template, source):
        self.guard()
        setup, version, host = nsis['build'](template, self.stage, source, self.product, self.target, None,
                                             False, self.stage / 'test-registry.dat', observer=self.observer,
                                             private_profile=self.profile)
        assert digest(setup) == self.observer.manifests[version]['installerSha256']
        if self.profile:
            generated = (setup.parent / 'installer.nsi').read_text('utf-8-sig')
            assert all('$' + key not in generated for key in ('DESKTOP', 'SMPROGRAMS', 'APPDATA', 'LOCALAPPDATA'))
            for name in ('Desktop', 'Programs'):
                assert generated.count(f'"{self.profile / name}"') == 2
        return setup, version, host

    def install(self, package):
        self.guard()
        setup, version, host = package
        args = [] if self.profile else ['/NS']
        args.append('/UPDATE' if self.version else '/D=' + str(self.target))
        with nsis['observe'](self.observer, 'upgrade' if self.version else 'install', version):
            nsis['run'](setup, '/S', *args, cwd=self.stage)
        assert nsis['read'](self.entry, 'DisplayVersion', root=self.root) == version
        assert digest(self.target / (self.product + '.exe')) == host
        self.version = version
        self.uninstaller = observe_file(self.target / 'uninstall.exe')
        assert self.uninstaller
        print('Verified installation', version, flush=True)

    def checked_uninstaller(self):
        path = self.target / 'uninstall.exe'
        assert self.uninstaller and path.resolve() == path and observe_file(path) == self.uninstaller
        return path

    def state(self):
        self.guard()
        identity, files = observe_tree(self.target)
        manifest = self.observer.manifests[self.version] if self.version else None
        return dict(directory=identity, files=files,
                    registration=[self.observer.registration(view, manifest) for view in nsis['VIEWS']],
                    unknown=[nsis['read'](self.entry + suffix, 'UserValue', root=self.root)
                             for suffix in ('', '\\OtherApplication')],
                    marker=observe_file(self.observer.marker),
                    shortcuts={k: observe_file(p) for k, p in shortcut_paths(self.product)})

    def blocked(self, name, setup=None, redirect=None):
        before = self.state()
        if setup:
            path, version, _ = setup
            assert digest(path) == self.observer.manifests[version]['installerSha256']
            command = path, '/S', '/NS', '/UPDATE' if self.version else '/D=' + str(self.target)
        else:
            # Read the actual exit code in place. The .ok callback must not fire.
            command = self.checked_uninstaller(), '/S', '_?=' + str(self.target)
        receipt = self.stage / f'uninstalled-{self.version}.ok'
        failure = receipt.with_suffix('.failed')
        assert not receipt.exists() and not failure.exists()
        with self.redirect(redirect):
            try:
                nsis['run'](*command, cwd=self.stage)
                code = 0
            except subprocess.CalledProcessError as error:
                code = error.returncode
        report = dict(case=name, before=before, after=self.state(), exitCode=code, successReceipt=receipt.exists())
        with (self.observer.directory / (name + '.json')).open('x', encoding='utf-8') as stream:
            json.dump(report, stream, indent=2)
        validate_conflict(report)
        if failure.exists():
            assert int(nsis['read_failure'](failure)) == code
            failure.rename(self.backups / (name + '.failed'))
        self.passed += 1
        print('Protected', name, 'exit', code, flush=True)

    @contextmanager
    def redirect(self, directory):
        # Move an owned directory intact so every payload still has the expected ID and hash.
        # The only changed fact during the operation is a junction in a path component.
        if not directory:
            yield
            return
        external = self.stage / 'outside-install-tree'
        assert directory in (self.target, self.target / '_internal')
        assert directory.resolve() == directory and not external.exists()
        directory.rename(external)
        _winapi.CreateJunction(str(external), str(directory))
        assert directory.resolve() == external
        try:
            yield
        finally:
            assert directory.resolve() == external and directory.is_dir()
            directory.rmdir()  # unlink only this test junction
            external.rename(directory)

    def fresh(self, package, kinds):
        assert not self.target.exists()
        self.target.mkdir()
        for kind in kinds:
            foreign = self.target / RESOURCES[kind]
            if foreign.parent != self.target:
                foreign.parent.mkdir()
            with foreign.open('xb') as stream:
                stream.write(b'unrelated fixture file')
            self.blocked('first-' + kind, package)
            foreign.rename(self.backups / ('fresh-' + kind))
            if foreign.parent != self.target:
                foreign.parent.rmdir()
        assert nsis['absent'](self.entry, root=self.root)
        self.target.rmdir()

    def conflict_pair(self, label, upgrade):
        if upgrade:
            self.blocked('upgrade-' + label, upgrade)
        # Never execute an uninstaller under test for replacement, edits or occupied files.
        if not label.startswith('uninstaller-'):
            self.blocked('uninstall-' + label)

    def resource_conflicts(self, kind, upgrade):
        path = self.target / RESOURCES[kind]
        original = observe_file(path)
        assert original and path.resolve() == path
        if upgrade:
            for mode in ('replacement', 'identical'):
                saved = self.backups / (kind + '-original')
                path.rename(saved)
                if mode == 'identical':
                    shutil.copyfile(saved, path)
                else:
                    path.write_bytes(b'unrelated fixture file')
                assert observe_file(path)['identity'] != original['identity']
                self.conflict_pair(kind + '-' + mode, upgrade)
                path.rename(self.backups / (kind + '-' + mode))
                saved.rename(path)

        stamp = path.stat()
        with path.open('r+b') as stream:
            byte = stream.read(1)
            stream.seek(0)
            stream.write(bytes([byte[0] ^ 1]))
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        altered = observe_file(path)
        assert altered['identity'] == original['identity'] and altered['sha256'] != original['sha256']
        self.conflict_pair(kind + '-rewrite', upgrade)
        with path.open('r+b') as stream:
            stream.write(byte)
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        assert observe_file(path) == original
        if upgrade:
            with path.open('rb'):
                self.conflict_pair(kind + '-locked', upgrade)

    @contextmanager
    def change_value(self, key, name, value):
        self.guard()
        access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
        with winreg.OpenKey(self.root, key, 0, access) as handle:
            old, kind = winreg.QueryValueEx(handle, name)
            if value is None:
                winreg.DeleteValue(handle, name)
            else:
                winreg.SetValueEx(handle, name, 0, kind, value)
            yield
            winreg.SetValueEx(handle, name, 0, kind, old)

    def foreign_registration(self, cases, upgrade=None):
        for case in cases:
            if case == 'changed-publisher':
                with self.change_value(self.entry, 'Publisher', 'User Publisher'):
                    self.conflict_pair(case, upgrade)
                continue
            suffix = '\\OtherApplication' if case == 'foreign-subkey' else ''
            self.guard()
            path = self.entry + suffix
            if suffix:
                assert nsis['absent'](path, root=self.root)
            assert nsis['read'](path, 'UserValue', root=self.root) is None
            marker = secrets.token_hex(16)
            with winreg.CreateKeyEx(self.root, path, 0, winreg.KEY_WRITE) as handle:
                winreg.SetValueEx(handle, 'UserValue', 0, winreg.REG_SZ, marker)
            self.conflict_pair(case, upgrade)
            assert nsis['read'](path, 'UserValue', root=self.root) == marker
            with winreg.OpenKey(self.root, path, 0, winreg.KEY_SET_VALUE) as handle:
                winreg.DeleteValue(handle, 'UserValue')
            if suffix:
                winreg.DeleteKeyEx(self.root, path)

    def registration_conflicts(self, upgrade):
        self.foreign_registration(REGISTRY_CASES, upgrade)
        with self.change_value(self.entry, 'MokuReceipt', None):
            self.conflict_pair('no-receipt', upgrade)
        with self.change_value(self.entry, 'MainBinaryName', 'not-a-host.exe'):
            private = self.target / 'not-a-host.exe'
            private.write_bytes(b'unknown prior name')
            self.blocked('stale-main-name', upgrade)
            private.rename(self.backups / private.name)
        other = self.stage / 'installation-B'
        other.mkdir()
        sentinel = other / 'private.txt'
        sentinel.write_bytes(secrets.token_bytes(32))
        before = observe_file(sentinel)
        host = self.target / (self.product + '.exe')
        host.rename(self.backups / host.name)
        with self.change_value(self.location, '', str(other)), \
                self.change_value(self.entry, 'InstallLocation', f'"{other}"'), \
                self.change_value(self.entry, 'UninstallString', f'"{other / "uninstall.exe"}"'):
            self.blocked('stale-A-missing-host-B-registered')
            assert observe_file(sentinel) == before
        (self.backups / host.name).rename(host)

    def hardlink(self, upgrade):
        original = self.target / RESOURCES['worker']
        alias = self.backups / 'outside-worker'
        expected = observe_file(original)
        assert original.resolve() == original and original.stat().st_nlink == 1
        os.link(original, alias)
        assert alias.samefile(original) and alias.stat().st_nlink == 2
        self.conflict_pair('worker-hardlink', upgrade)
        assert alias.samefile(original) and observe_file(alias) == expected
        alias.unlink()
        assert original.stat().st_nlink == 1

    def profile_test(self, template, source):
        self.profile = self.stage / 'profile'
        for name in ('Desktop', 'Programs', 'Roaming', 'Local'):
            (self.profile / name).mkdir(parents=True)
        for area in ('Local', 'Roaming'):
            subtree = self.profile / area / ('test.local.' + self.product.lower()) / 'independent-plugin'
            subtree.mkdir(parents=True)
            (subtree / 'user-data.bin').write_bytes(secrets.token_bytes(32))
        _, original = observe_tree(self.profile)
        desktop = self.profile / 'Desktop' / (self.product + '.lnk')
        start = self.profile / 'Programs' / desktop.name
        setup = self.build(template, source)
        self.install(setup)
        for link, kind in [(desktop, 'desktop'), (start, 'start')]:
            info = observe_file(link)
            assert info and link.resolve() == link
            record = nsis['read'](self.entry, 'MokuLink.' + kind, root=self.root)
            assert record.split('|') == [observe_tree(self.target)[0], info['identity'], info['sha256']]
        with desktop.open('ab') as stream:
            stream.write(b'private edit')
        edited = observe_file(desktop)
        original[desktop.relative_to(self.profile).as_posix()] = edited
        before = observe_tree(self.profile)[1]
        self.finish()
        after = observe_tree(self.profile)[1]
        with (self.observer.directory / 'profile.json').open('x', encoding='utf-8') as stream:
            json.dump(dict(before=before, after=after, expected=original), stream, indent=2)
        assert after == original
        print('Removed owned Start menu link, preserved edited Desktop link and both private data roots', flush=True)
        self.passed += 1

    def recreate(self, resource):
        self.guard()
        receipt = self.stage / f'uninstalled-{self.version}.ok'
        failure = receipt.with_suffix('.failed')
        assert not receipt.exists() and not failure.exists()
        incoming = self.stage / 'resource-recreate.new'
        arm = self.stage / 'resource-recreate.arm'
        incoming.write_bytes(secrets.token_bytes(32))
        with arm.open('xb') as stream:
            stream.write(resource.encode('ascii'))
        before = self.state()
        expected = observe_file(incoming)
        path = self.target / RESOURCES[RECREATE[resource]]
        print('Injecting recreation of', resource, expected, flush=True)
        with nsis['observe'](self.observer, 'uninstall', self.version):
            nsis['run'](self.checked_uninstaller(), '/S', cwd=self.stage)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and not failure.exists() and not receipt.exists():
                time.sleep(.1)
            retained = (self.target / 'uninstall.exe',) if resource != 'uninstaller' else ()
            assert not receipt.exists() and failure.is_file()
            code = int(nsis['read_failure'](failure, *retained))
            assert not incoming.exists() and observe_file(path) == expected, f'Failed to preserve {resource}'
            backup = validate_recreation(before, self.state(), path.relative_to(self.target).as_posix(), expected, code)
            validate_repair_location(self.stage, backup)
            if resource != 'uninstaller':
                assert self.checked_uninstaller().is_file()
        print('Preserved both', resource, 'objects, restored all other originals and registration, child 88', flush=True)
        self.passed += 1

    def finish(self, *, in_place=False):
        self.guard()
        receipt = self.stage / f'uninstalled-{self.version}.ok'
        failure = receipt.with_suffix('.failed')
        assert not receipt.exists() and not failure.exists()
        with nsis['observe'](self.observer, 'uninstall', self.version, in_place=in_place):
            options = ['_?=' + str(self.target)] if in_place else []
            nsis['run'](self.checked_uninstaller(), '/S', *options, cwd=self.stage)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and not failure.exists() and (
                    not receipt.is_file() or (not in_place and (self.target / 'uninstall.exe').exists()) or
                    not nsis['absent'](self.entry, root=self.root)):
                time.sleep(.1)
            remaining = {'uninstall.exe': self.uninstaller} if in_place else {}
            assert receipt.is_file() and not failure.exists() and observe_tree(self.target)[1] == remaining
        nsis['cleanup_registration'](self.root, self.manufacturer, self.location, self.entry, self.target)
        if in_place:
            # A successful _?= control rules out a harness that fails every direct uninstall.
            self.target.rename(self.backups / 'completed-in-place')
            receipt.rename(self.backups / receipt.name)
            print('In-place control returned zero and retained only itself', flush=True)
        self.version = self.uninstaller = None


def exercise(args, resource=None):
    assert digest(args.current / 'MokuDesk.exe') == args.current_sha256.lower()
    product = 'MokuTest' + secrets.token_hex(8)
    stage = ROOT / '.cache' / product
    assert not any(c in str(p) for p in [stage, args.current, args.template] for c in '"$\r\n')
    assert stage.resolve() == stage
    stage.mkdir()
    print('Private fixture', stage, flush=True)
    previous = stage / 'previous'
    if args.case == 'matrix':
        assert digest(args.previous) == args.previous_sha256.lower()
        with zipfile.ZipFile(args.previous) as archive:
            assert all((previous / name).resolve().is_relative_to(previous) and ':' not in name
                       for name in archive.namelist())
            archive.extractall(previous)
    with nsis['registry_root'](stage / 'test-registry.dat', product) as root:
        cases = Matrix(stage, root)
        if args.case == 'matrix':
            initial = cases.build(args.template, previous)
            current = cases.build(args.template, args.current)
            assert initial[2] != current[2] and tuple(map(int, initial[1].split('.'))) < tuple(map(int, current[1].split('.')))
            cases.fresh(initial, RESOURCES)
            cases.install(initial)
            for kind in RESOURCES:
                cases.resource_conflicts(kind, current)
            cases.hardlink(current)
            cases.registration_conflicts(current)
            cases.blocked('upgrade-root-junction', current, cases.target)
            cases.blocked('upgrade-parent-junction', current, cases.target / '_internal')
            cases.blocked('uninstall-parent-junction', redirect=cases.target / '_internal')
            cases.finish(in_place=True)
            cases.install(initial)
            cases.install(current)
            cases.finish()
        elif args.case == 'fresh':
            cases.fresh(cases.build(args.template, args.current), ['worker'])
        elif args.case == 'profile':
            cases.profile_test(args.template, args.current)
        else:
            cases.install(cases.build(args.template, args.current))
            if args.case == 'recreate':
                cases.recreate(resource)
            elif args.case in REGISTRY_CASES:
                cases.foreign_registration([args.case])
                cases.finish()
            else:
                cases.resource_conflicts('worker', None)
                cases.finish()
    print('PRIVATE RESOURCE CHECKS PASSED:', cases.passed)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--template', type=Path, required=True)
    parser.add_argument('--current', type=Path, required=True)
    parser.add_argument('--current-sha256', required=True)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--previous-sha256')
    parser.add_argument('--case', choices=['fresh', 'uninstall', 'matrix', 'recreate', 'profile', *REGISTRY_CASES],
                        default='matrix')
    parser.add_argument('--resource', choices=RECREATE, help='Run only this --case recreate probe')
    options = parser.parse_args()
    if not __debug__ or sys.platform != 'win32':
        parser.error('Requires Windows Python with assertions enabled')
    if options.case == 'matrix' and not (options.previous and options.previous_sha256):
        parser.error('The full matrix also requires --previous and --previous-sha256')
    if options.resource and options.case != 'recreate':
        parser.error('--resource requires --case recreate')
    options.template = options.template.resolve(strict=True)
    options.current = options.current.resolve(strict=True)
    if options.case == 'recreate' and not options.resource:
        for name in RECREATE:
            exercise(options, name)
    else:
        exercise(options, options.resource)
