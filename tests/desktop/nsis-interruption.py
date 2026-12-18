"""Crash/recovery probes for disposable private Windows installations only."""
import argparse
import json
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import sys
import time
import zipfile

from nsis_observations import digest, observe_file, observe_tree, verify_receipt


rollback = runpy.run_path(str(Path(__file__).with_name('nsis-rollback.py')))
nsis = rollback['nsis']
ROOT = rollback['resources']['ROOT']


def check_payload_cleanup(stage):
    # No cleanup by the observer. Only inspect the isolated NSIS scratch tree.
    leftovers = [p for p in stage.glob('ns*.tmp/payload/**/*') if p.is_file()]
    if leftovers:
        raise AssertionError(f'{len(leftovers)} extracted payload files survived interruption')
    links = [p for p in stage.glob('ns*.tmp/*.lnk') if p.name in ('start.lnk', 'desktop.lnk')]
    if links:
        raise AssertionError(f'{len(links)} staged shortcuts survived interruption')


def check_retired_images(stage):
    """Observe only the disposable test TEMP. Never delete anything here."""
    images = [p for pattern in ('ns*.tmp/MokuGuard.dll', 'ns*.tmp/System.dll', '~nsu*.tmp/Un.exe')
              for p in stage.glob(pattern)]
    if images:
        raise AssertionError(f'{len(images)} loaded NSIS images survived recovery: {images[:3]}')


def check_recovery(expected, actual, code, pending):
    assert code == 0, f'/RECOVER failed with {code}'
    assert not pending, 'Successful recovery left an active journal'
    changed = [name for name in expected.keys() | actual.keys() if expected.get(name) != actual.get(name)]
    assert not changed, f'Recovery unexpectedly changed {changed}'


def strip_last_record(data):
    """Remove one whole length-prefixed ciphertext, leaving all preceding records intact."""
    offset = 0
    last = None
    while offset < len(data):
        assert offset + 4 <= len(data)
        length = int.from_bytes(data[offset:offset+4], 'little')
        assert length > 0 and offset + 4 + length <= len(data)
        last = offset
        offset += 4 + length
    assert last, 'A committed test journal must contain multiple records'
    return data[:last]


def check_crash(code, signalled, pending, receipt, uninstall):
    # 0 is only the /S uninstaller launcher's status. Its child must provide
    # independent evidence from inside the requested interruption point.
    assert code == (0 if uninstall else 92), f'Unexpected interruption status {code}'
    assert signalled and pending and pending['bytes'] > 0, 'Missing crash signal or journal'
    assert not receipt, 'A terminated operation emitted an exit receipt'


def check_phase(point, before, stopped, host, removing):
    # Check the actual filesystem and hive rather than trusting a marker alone.
    if point == 'copy':
        # The first partial write must be reclaimed by delete-on-close.
        assert stopped['files'] == before['files']
    elif point == 'retired':
        assert host not in stopped['files']
        assert [v for k, v in stopped['files'].items()
                if k.startswith('.moku-backup-') and k.partition('/')[2] == host] == [before['files'][host]]
    elif point == 'partial-registry':
        assert before['registration'] != stopped['registration']
    elif point == 'unregistered' or (point == 'before-commit' and removing):
        assert all(view[-1] is None for view in stopped['registration'].values())
        assert host not in stopped['files']
    elif point == 'before-commit':
        assert before['files'].get(host) != stopped['files'][host]
        assert before['registration'] != stopped['registration']


def check_conflict(code, pending, files, name, original, incoming):
    assert code == 91 and pending, 'Recovery ignored a conflicting replacement'
    assert files.get(name) == incoming, 'Recovery changed the new occupant'
    assert [info for key, info in files.items()
            if key.startswith('.moku-backup-') and key.partition('/')[2] == name] == [original]


def wait_for(predicate, reason, timeout=30):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(reason)
        time.sleep(.05)


class Interruption(rollback['Rollback']):
    def __init__(self, stage, root):
        super().__init__(stage, root)
        self.pending = stage / ('.moku-maintenance-' + self.product) / 'pending.bin'
        self.probe = stage / 'interrupt.arm'
        self.signal = stage / 'interrupted.ok'

    def trusted(self, package):
        self.guard()
        setup, version, _ = package
        assert digest(setup) == self.observer.manifests[version]['installerSha256']
        return setup

    def invoke(self, package, *options):
        setup = self.trusted(package)
        try:
            nsis['run'](setup, '/S', *options, cwd=self.stage)
        except subprocess.CalledProcessError as error:
            return error.returncode
        return 0

    def recover(self, package):
        return self.invoke(package, '/NS', '/RECOVER')

    def record(self, label, **details):
        with (self.observer.directory / (label + '.json')).open('x', encoding='utf-8') as stream:
            json.dump(details, stream, indent=2)

    def archive(self, path, label):
        assert path.parent == self.stage and path.resolve() == path
        path.rename(self.observer.directory / (label + '-' + path.name))

    def enable(self, point):
        self.guard()
        assert not self.signal.exists()
        with self.probe.open('xb') as stream:
            stream.write(point.encode('ascii'))

    def unlocked(self):
        try:
            with self.pending.with_name('lock').open('rb'):
                return True
        except FileNotFoundError:
            return True
        except PermissionError:
            return False

    def crash(self, label, point, package, *, uninstall=False):
        receipt = self.stage / f'uninstalled-{self.version}.ok'
        failure = receipt.with_suffix('.failed')
        assert not receipt.exists() and not failure.exists()
        self.enable(point)
        if point == 'rollback':
            with self.arm.open('xb') as stream:
                stream.write(b'publish')
        if uninstall:
            nsis['run'](self.checked_uninstaller(), '/S', cwd=self.stage)
            code = 0
            wait_for(lambda: self.signal.is_file() or receipt.exists() or failure.exists(),
                     f'No child signal at {label}')
        elif point in ('recovery', 'registry-recovery'):
            code = self.recover(package)
        else:
            options = ['/NS', '/UPDATE'] if self.version else ['/D=' + str(self.target)]
            code = self.invoke(package, *options)
        wait_for(self.unlocked, 'Maintenance lease not released')
        snapshot = self.snapshot()
        pending = observe_file(self.pending)
        self.record(label + '-interrupted', observed=snapshot, pending=pending, code=code, launcher=uninstall,
                    signalled=self.signal.is_file(), success=receipt.exists(), failure=failure.exists())
        check_crash(code, self.signal.is_file(), pending, receipt.exists() or failure.exists(), uninstall)
        check_payload_cleanup(self.stage)
        self.archive(self.probe, label)
        self.archive(self.signal, label)
        if point == 'rollback':
            self.archive(self.arm, label)
        return snapshot

    def corrupt(self, package, interrupted):
        assert self.pending.resolve() == self.pending
        original = self.pending.read_bytes()
        with self.pending.open('r+b') as stream:
            stream.seek(len(original) // 2)
            stream.write(bytes([original[len(original) // 2] ^ 1]))
        damaged = observe_file(self.pending)
        for options in (('/NS', '/RECOVER'), ('/NS', '/UPDATE')):
            assert self.invoke(package, *options) == 91, 'Damaged journal accepted'
            assert self.snapshot() == interrupted and observe_file(self.pending) == damaged
        self.record('damaged-journal-refused', damaged=damaged, after=self.snapshot())
        # Withdraw only the single test mutation. The installer must still recover.
        with self.pending.open('r+b') as stream:
            stream.seek(len(original) // 2)
            stream.write(original[len(original) // 2:len(original) // 2 + 1])
        assert self.pending.read_bytes() == original

    def lost_commit(self, package):
        """Use a separate installation. A damaged commit must never downgrade to rollback."""
        interrupted = self.crash('lost-commit', 'committed', package)
        assert self.pending.resolve() == self.pending
        full = self.pending.read_bytes()
        shortened = strip_last_record(full)
        with (self.observer.directory / 'commit-original.bin').open('xb') as stream:
            stream.write(full)
        with self.pending.open('r+b') as stream:
            stream.truncate(len(shortened))
        assert self.pending.read_bytes() == shortened
        damaged = observe_file(self.pending)
        code = self.recover(package)
        after = self.snapshot()
        self.record('lost-commit-refusal', code=code, before=interrupted, after=after, damaged=damaged,
                    pending=observe_file(self.pending))
        assert code == 91 and after == interrupted and observe_file(self.pending) == damaged, \
            'A missing complete commit record triggered a rollback or changed the installation'
        with self.pending.open('ab') as stream:
            stream.write(full[len(shortened):])
        assert self.pending.read_bytes() == full
        self.twice('restored-commit', package, interrupted)
        self.version = package[1]
        self.uninstaller = interrupted['files']['uninstall.exe']
        self.finish()
        wait_for(self.unlocked, 'Uninstall did not release the maintenance lock')
        before = self.snapshot()
        code = self.recover(package)
        after = self.snapshot()
        check_recovery(before, after, code, self.pending.exists())
        check_retired_images(self.stage)
        self.record('post-uninstall-recovery', code=code, before=before, after=after)
        print('PRIVATE MISSING COMMIT REFUSED', flush=True)

    def collision(self, package, before):
        name = self.product + '.exe'
        path = self.target / name
        assert self.target.resolve() == self.target
        with path.open('xb') as stream:
            stream.write(secrets.token_bytes(32))
        incoming = observe_file(path)
        code = self.recover(package)
        after = self.snapshot()
        self.record('recovery-conflict', code=code, incoming=incoming, after=after)
        check_conflict(code, self.pending.exists(), after['files'], name, before['files'][name], incoming)
        # Simulate the owner keeping their replacement separately after the refusal.
        path.rename(self.backups / 'retained.bin')
        assert observe_file(self.backups / 'retained.bin') == incoming
        self.retained = incoming

    def validate_installed(self, package, state):
        _, version, host = package
        manifest = self.observer.manifests[version]
        records = self.observer.registration(nsis['VIEWS'][0], manifest)
        assert records['rememberedLocation'] == str(self.target)
        assert records['DisplayVersion'] == version
        receipt = verify_receipt(manifest, records, state['files'], state['rootIdentity'])
        assert receipt['status'] == 'verified'
        assert state['files'][self.product + '.exe']['sha256'] == host
        assert set(state['files']) == set(receipt['files']) | {'private.txt'}
        self.version = version
        self.uninstaller = state['files']['uninstall.exe']

    def twice(self, label, package, expected):
        for i in (1, 2):
            code = self.recover(package)
            actual = self.snapshot()
            self.record(f'{label}-recover-{i}', code=code, observed=actual, pending=self.pending.exists())
            check_recovery(expected, actual, code, self.pending.exists())
            assert not list(self.target.glob('.moku-backup-*'))
            assert not list(self.profile.rglob('.moku-link-*'))
        check_retired_images(self.stage)
        self.passed += 1
        print('Verified', label, 'two recoveries', flush=True)

    def scenario(self, operation, point, package, *, extra=''):
        label = '-'.join(filter(None, (operation, point, extra)))
        before = self.snapshot()
        assert not self.pending.exists()
        self.record(label + '-before', observed=before)
        removing = operation == 'uninstall'
        interrupted = self.crash(label, point, package, uninstall=removing)
        check_phase(point, before, interrupted, self.product + '.exe', removing)
        if extra == 'damaged':
            self.corrupt(package, interrupted)
        elif extra == 'conflict':
            self.collision(package, before)
        elif extra in ('repeat', 'registry-recovery'):
            probe = 'recovery' if extra == 'repeat' else extra
            repeated = self.crash(label + '-again', probe, package)
            if extra == 'registry-recovery':
                assert repeated['registration'] != interrupted['registration']
        elif extra == 'automatic':
            # No /RECOVER. The new upgrade must first reconcile the interrupted one.
            code = self.invoke(package, '/NS', '/UPDATE')
            after = self.snapshot()
            self.record(label + '-automatic', code=code, observed=after)
            assert code == 0 and not self.pending.exists()
            self.validate_installed(package, after)
            assert after['profile'] == before['profile']
            self.twice(label, package, after)
            return
        expected = before
        if point in ('committed', 'cleanup'):
            # Only backup contents and shortcut backups may disappear after commit.
            files = {k: v for k, v in interrupted['files'].items() if not k.startswith('.moku-backup-')}
            profile_id, links = interrupted['profile']
            profile = profile_id, {k: v for k, v in links.items() if not Path(k).name.startswith('.moku-link-')}
            expected = dict(interrupted, files=files, profile=profile)
            assert expected['marker'] == before['marker']
            assert files['private.txt'] == before['files']['private.txt']
            if removing:
                assert profile == self.original_profile and set(files) == {'private.txt'}
                assert nsis['absent'](self.entry, root=self.root)
                assert nsis['read'](self.location, root=self.root) == str(self.target)
                self.version = self.uninstaller = None
            else:
                self.validate_installed(package, expected)
                if operation == 'upgrade':
                    assert profile == before['profile']
                else:
                    assert all(f'{folder}/{self.product}.lnk' in profile[1] for folder in ('Desktop', 'Programs'))
        self.twice(label, package, expected)
    def contention(self, package):
        """Run a second installer, direct uninstaller and repair against a paused upgrade."""
        before = self.snapshot()
        setup = self.trusted(package)
        uninstall = self.checked_uninstaller()
        self.enable('pause')
        owner = subprocess.Popen([str(setup), '/S', '/NS', '/UPDATE'], cwd=self.stage,
                                 env={**os.environ, 'TEMP': str(self.stage), 'TMP': str(self.stage)},
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            wait_for(lambda: owner.poll() is not None or self.signal.exists(), 'No paused installer')
            assert owner.poll() is None and self.signal.is_file() and not self.unlocked()
            results = [self.invoke(package, '/NS', '/UPDATE'), self.recover(package)]
            assert uninstall == self.checked_uninstaller()
            try:
                nsis['run'](uninstall, '/S', '_?=' + str(self.target), cwd=self.stage)
            except subprocess.CalledProcessError as error:
                results.append(error.returncode)
            else:
                results.append(0)
            after = self.snapshot()
            self.record('parallel', codes=results, before=before, after=after)
            assert results == [90, 90, 90] and owner.poll() is None and before == after
            assert not self.pending.exists()
        finally:
            self.archive(self.probe, 'parallel')
            owner.wait(timeout=120)
        assert owner.returncode == 0
        self.archive(self.signal, 'parallel')
        failure = self.stage / f'uninstalled-{self.version}.failed'
        if failure.is_file():
            assert nsis['read_failure'](failure) == '90'
            self.archive(failure, 'parallel')
        assert not (self.stage / f'uninstalled-{self.version}.ok').exists()
        state = self.snapshot()
        self.validate_installed(package, state)
        assert state['profile'] == before['profile']
        assert not self.pending.exists() and self.unlocked()
        self.passed += 1
        print('Verified parallel install, repair and uninstall refused', flush=True)

    def exercise(self, old, current):
        assert old[2] != current[2] and tuple(map(int, old[1].split('.'))) < tuple(map(int, current[1].split('.')))
        assert not self.target.exists()
        self.twice('empty', old, self.snapshot())
        before = self.snapshot()
        code = self.invoke(old, '/NS', '/RECOVER', '/D=' + str(self.target))
        check_recovery(before, self.snapshot(), code, self.pending.exists())
        self.scenario('fresh', 'intent', old)
        self.target.mkdir()
        private = self.target / 'private.txt'
        private.write_bytes(secrets.token_bytes(32))
        original = observe_file(private)
        self.scenario('fresh', 'partial-registry', old, extra='registry-recovery')
        for point in ('copy', 'partial-registry', 'before-commit', 'rollback', 'committed'):
            self.scenario('fresh', point, old)
        for point in ('intent', 'copy', 'retired', 'partial-registry', 'before-commit', 'rollback'):
            self.scenario('upgrade', point, current)
        self.scenario('upgrade', 'retired', current, extra='conflict')
        self.scenario('upgrade', 'partial-registry', current, extra='damaged')
        self.scenario('upgrade', 'partial-registry', current, extra='repeat')
        self.scenario('upgrade', 'committed', current)
        self.scenario('upgrade', 'partial-registry', current, extra='automatic')
        self.scenario('upgrade', 'cleanup', current)
        self.contention(current)
        for point in ('intent', 'retired', 'unregistered', 'before-commit'):
            self.scenario('uninstall', point, current)
        self.scenario('uninstall', 'unregistered', current, extra='repeat')
        self.scenario('uninstall', 'unregistered', current, extra='registry-recovery')
        self.scenario('uninstall', 'committed', current)
        self.install(current)
        self.scenario('uninstall', 'cleanup', current)
        assert observe_file(private) == original
        assert observe_file(self.backups / 'retained.bin') == self.retained
        nsis['cleanup_registration'](self.root, self.manufacturer, self.location, self.entry, self.target)
        print('PRIVATE INTERRUPTION CHECKS PASSED:', self.passed, flush=True)


def exercise(args, *, tail=False):
    assert digest(args.current / 'MokuDesk.exe') == args.current_sha256.lower()
    assert digest(args.previous) == args.previous_sha256.lower()
    stage = ROOT / '.cache' / ('MokuTest' + secrets.token_hex(8))
    assert not any(c in str(p) for p in (stage, args.current, args.template) for c in '"$\r\n')
    assert stage.resolve() == stage
    stage.mkdir()
    print('Private fixture', stage, flush=True)
    if tail:
        with nsis['registry_root'](stage / 'test-registry.dat', stage.name) as root:
            cases = Interruption(stage, root)
            cases.lost_commit(cases.build(args.template, args.current))
            assert nsis['absent'](cases.entry) and nsis['absent'](cases.manufacturer)
        return
    previous = stage / 'previous'
    with zipfile.ZipFile(args.previous) as archive:
        assert all((previous / name).resolve().is_relative_to(previous) and ':' not in name
                   for name in archive.namelist())
        archive.extractall(previous)
    with nsis['registry_root'](stage / 'test-registry.dat', stage.name) as root:
        cases = Interruption(stage, root)
        cases.exercise(cases.build(args.template, previous), cases.build(args.template, args.current))
        assert nsis['absent'](cases.entry) and nsis['absent'](cases.manufacturer)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--template', type=Path, required=True)
    parser.add_argument('--previous', type=Path, required=True)
    parser.add_argument('--previous-sha256', required=True)
    parser.add_argument('--current', type=Path, required=True)
    parser.add_argument('--current-sha256', required=True)
    parser.add_argument('--tail-only', action='store_true', help='Isolate complete commit record loss')
    options = parser.parse_args()
    if not __debug__ or sys.platform != 'win32':
        parser.error('Requires Windows Python with assertions enabled')
    options.template = options.template.resolve(strict=True)
    options.current = options.current.resolve(strict=True)
    if not options.tail_only:
        exercise(options)
    exercise(options, tail=True)
