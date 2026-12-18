"""Exercise only isolated NSIS scratch files. The observer never cleans up a candidate."""
import argparse
import os
from pathlib import Path
import runpy
import secrets
import shutil
import stat
import sys
import uuid
import zipfile

from nsis_observations import digest, observe_file, observe_tree


harness = runpy.run_path(str(Path(__file__).with_name('nsis-interruption.py')))
nsis = harness['nsis']
ROOT = harness['ROOT']
DLLS = ('MokuGuard.dll', 'System.dll')


def plain(path, root):
    assert path.is_relative_to(root) and path.resolve(strict=True) == path
    assert not path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return path


def copy_new(source, target):
    with source.open('rb') as src, target.open('xb') as out:
        shutil.copyfileobj(src, out)
    assert digest(target) == digest(source)


class Scratch(harness['Interruption']):
    def __init__(self, stage, root):
        super().__init__(stage, root)
        self.retained = {}
        self.leftovers = []

    def keep(self, path):
        info = observe_file(plain(path, self.stage))
        assert info
        self.retained[path] = info

    def recover_checked(self, package, before, label, *, busy=None, gone=()):
        busy = busy or {}
        code = self.recover(package)
        harness['check_recovery'](before, self.snapshot(), code, self.pending.exists())
        observed = {path: observe_file(path) for path in (*busy, *gone, *self.retained)}
        self.record(label, files={str(p.relative_to(self.stage)): v for p, v in observed.items()},
                    expectedGone=[str(p.relative_to(self.stage)) for p in gone],
                    receipts=[p.name for p in self.pending.parent.glob('scratch-*.bin')])
        for path, info in self.retained.items():
            assert observed[path] == info, f'Unexpected change to {path}'
        for path, info in busy.items():
            assert observed[path] == info, f'Busy file changed: {path}'
        for path in gone:
            if observed[path] is not None:
                self.leftovers.append(f'{label}: {path.relative_to(self.stage)}')
        print('Verified recovery and preservation:', label, flush=True)

    def interrupted_pair(self, package, label, point):
        before = self.snapshot()
        existing = set(self.stage.glob('ns*.tmp'))
        stopped = self.crash(label, point, package)
        harness['check_phase'](point, before, stopped, self.product + '.exe', False)
        candidates = [plain(p, self.stage) for p in set(self.stage.glob('ns*.tmp')) - existing if p.is_dir()]
        directory, = [p for p in candidates if all((p / name).is_file() for name in DLLS)]
        pair = {plain(directory / name, self.stage): observe_file(directory / name) for name in DLLS}
        assert all(info and info['bytes'] for info in pair.values())
        self.record(label + '-scratch', files={str(p.relative_to(self.stage)): v for p, v in pair.items()})
        return before, pair

    def plugins(self, old, current):
        import _winapi
        before, pair = self.interrupted_pair(old, 'plain', 'intent')
        directory = next(iter(pair)).parent
        marker = directory / 'keep.txt'
        with marker.open('xb') as stream:
            stream.write(secrets.token_bytes(24))
        self.keep(marker)
        foreign = self.stage / 'nsaA123.tmp'
        foreign.mkdir()
        for path in pair:
            copy_new(path, foreign / path.name)
            self.keep(foreign / path.name)
        self.recover_checked(old, before, 'plain-recovered', gone=pair)

        before, pair = self.interrupted_pair(old, 'held', 'copy')
        guard, system = pair
        with guard.open('rb'), system.open('rb'):
            self.recover_checked(old, before, 'held-recovered', busy=pair)
        self.recover_checked(old, before, 'held-released', gone=pair)

        for reason in ('damaged', 'renamed', 'replayed'):
            self.invalid_receipt(current, reason)

        before, pair = self.interrupted_pair(current, 'changed', 'intent')
        guard, system = pair
        saved = self.backups / 'original-guard.dll'
        guard.rename(saved)
        copy_new(saved, guard)
        assert observe_file(guard)['identity'] != pair[guard]['identity']
        meta = system.stat()
        with system.open('r+b') as stream:
            old_byte = stream.read(1)
            stream.seek(0)
            stream.write(bytes([old_byte[0] ^ 1]))
        os.utime(system, ns=(meta.st_atime_ns, meta.st_mtime_ns))
        new = observe_file(system)
        assert new['identity'] == pair[system]['identity'] and new['sha256'] != pair[system]['sha256']
        for path in (saved, guard, system):
            self.keep(path)
        self.recover_checked(current, before, 'changed-recovered')

        before, pair = self.interrupted_pair(current, 'hardlink', 'copy')
        guard = next(iter(pair))
        alias = self.backups / 'other-name.dll'
        os.link(guard, alias)
        assert observe_file(alias) == pair[guard] and guard.stat().st_nlink == 2
        self.keep(guard)
        self.keep(alias)
        self.recover_checked(current, before, 'hardlink-recovered')

        # Neither file identity nor data changes. The parent object alone changes.
        before, pair = self.interrupted_pair(current, 'recreated-directory', 'copy')
        source = next(iter(pair)).parent
        old_id = observe_tree(source)[0]
        saved_dir = self.backups / 'original-directory'
        source.rename(saved_dir)
        source.mkdir()
        new_id = observe_tree(source)[0]
        assert new_id != old_id == observe_tree(saved_dir)[0]
        for path, info in pair.items():
            (saved_dir / path.name).rename(path)
            assert observe_file(path) == info
            self.keep(path)
        self.record('recreated-directory-identity', original=old_id, replacement=new_id)
        self.recover_checked(current, before, 'recreated-directory-recovered')
        assert observe_tree(source)[0] == new_id and observe_tree(saved_dir)[0] == old_id

        before, pair = self.interrupted_pair(current, 'redirect', 'intent')
        source = next(iter(pair)).parent
        moved = self.backups / 'moved-directory'
        source.rename(moved)
        _winapi.CreateJunction(str(moved), str(source))
        assert source.resolve() == moved
        for path in pair:
            self.keep(moved / path.name)
        self.recover_checked(current, before, 'redirect-recovered')
        assert source.resolve() == moved

    def invalid_receipt(self, package, reason):
        # Mutate only evidence from this interruption. A bad scratch receipt
        # must neither authorize deletion nor poison valid transaction recovery.
        existing = set(self.pending.parent.glob('scratch-*.bin'))
        before, pair = self.interrupted_pair(package, reason, 'intent')
        added = set(self.pending.parent.glob('scratch-*.bin')) - existing
        assert len(added) == len(pair), 'Expected a new receipt for each loaded DLL'
        for path in added:
            plain(path, self.stage)
            assert path.stat().st_nlink == 1
            if reason == 'damaged':
                with path.open('r+b') as stream:
                    middle = path.stat().st_size // 2
                    assert middle > 0
                    stream.seek(middle)
                    byte = stream.read(1)
                    stream.seek(middle)
                    stream.write(bytes([byte[0] ^ 1]))
            elif reason == 'renamed':
                name = 'scratch-{' + str(uuid.uuid4()).upper() + '}.bin'
                path = path.rename(path.with_name(name))
            else:
                # Same protected bytes and name, different receipt object.
                original = path.rename(self.backups / path.name)
                copy_new(original, path)
                self.keep(original)
                assert observe_file(path)['identity'] != self.retained[original]['identity']
            self.keep(path)
        for path in pair:
            self.keep(path)
        self.recover_checked(package, before, reason + '-recovered')

    def uninstall_and_observe(self, current, label):
        def images():
            folders = (plain(p, self.stage) for p in self.stage.glob('~nsu*.tmp') if p.is_dir())
            return {plain(p / 'Un.exe', self.stage) for p in folders if (p / 'Un.exe').is_file()}

        self.install(current)
        original = self.uninstaller
        existing = images()
        self.finish()
        harness['wait_for'](self.unlocked, 'Uninstaller lease not released')
        image, = images() - existing  # NSIS may reuse a now empty ~nsu1.tmp.
        info = observe_file(image)
        assert info['sha256'] == original['sha256'] and info['identity'] != original['identity']
        self.record(label, original=original, child=info, location=str(image.relative_to(self.stage)))
        return image, info

    def uninstaller_copy(self, current):
        image, info = self.uninstall_and_observe(current, 'uninstaller-copy')
        foreign = self.stage / '~nsu8.tmp'
        foreign.mkdir()
        copy_new(image, foreign / 'Un.exe')
        self.keep(foreign / 'Un.exe')
        before = self.snapshot()
        with image.open('rb'):
            self.recover_checked(current, before, 'uninstaller-held', busy={image: info})
        self.recover_checked(current, before, 'uninstaller-released', gone=[image])
        self.recover_checked(current, before, 'idempotent', gone=[image])
        # Last uninstall in the fixture. No NSIS launcher may reuse this path
        # between introducing the replacement and testing its preservation.
        self.archive(self.stage / f'uninstalled-{current[1]}.ok', 'first')
        image, info = self.uninstall_and_observe(current, 'uninstaller-original')
        saved = self.backups / 'original-uninstaller.exe'

        def retain_original():
            assert observe_file(image) == info
            try:
                image.rename(saved)
            except PermissionError:  # The receipt can precede child image release.
                return False
            return True

        harness['wait_for'](retain_original, 'Uninstaller child image remained in use')
        copy_new(saved, image)
        self.keep(saved)
        self.keep(image)
        assert self.retained[saved] == info and self.retained[image]['identity'] != info['identity']
        assert self.retained[image]['sha256'] == info['sha256']
        self.recover_checked(current, self.snapshot(), 'uninstaller-replacement')
        assert not self.leftovers, 'Confirmed, unused scratch files not reclaimed: ' + ', '.join(self.leftovers)


def exercise(args):
    assert digest(args.current / 'MokuDesk.exe') == args.current_sha256.lower()
    assert digest(args.previous) == args.previous_sha256.lower()
    stage = ROOT / '.cache' / ('MokuTest' + secrets.token_hex(8))
    assert stage.resolve() == stage and not any(c in str(p) for p in (stage, args.current, args.template)
                                                for c in '"$\r\n')
    stage.mkdir()
    print('Private scratch fixture', stage, flush=True)
    previous = stage / 'previous'
    with zipfile.ZipFile(args.previous) as archive:
        assert all((previous / name).resolve().is_relative_to(previous) and ':' not in name
                   for name in archive.namelist())
        archive.extractall(previous)
    with nsis['registry_root'](stage / 'test-registry.dat', stage.name) as root:
        case = Scratch(stage, root)
        assert nsis['absent'](case.entry) and nsis['absent'](case.manufacturer)
        try:
            old, current = case.build(args.template, previous), case.build(args.template, args.current)
            assert old[2] != current[2] and tuple(map(int, old[1].split('.'))) < tuple(map(int, current[1].split('.')))
            case.plugins(old, current)
            case.uninstaller_copy(current)
            assert nsis['absent'](case.entry, root=root) and nsis['absent'](case.manufacturer, root=root)
        finally:
            assert nsis['absent'](case.entry) and nsis['absent'](case.manufacturer)
    print('PRIVATE SCRATCH CHECKS PASSED', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('template', 'previous', 'current'):
        parser.add_argument('--' + option, type=Path, required=True)
    parser.add_argument('--previous-sha256', required=True)
    parser.add_argument('--current-sha256', required=True)
    options = parser.parse_args()
    if not __debug__ or sys.platform != 'win32':
        parser.error('Requires Windows Python with assertions enabled')
    options.template = options.template.resolve(strict=True)
    options.current = options.current.resolve(strict=True)
    exercise(options)
