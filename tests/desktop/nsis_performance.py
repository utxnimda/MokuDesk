"""Measure a private NSIS lifecycle. Never flush the system cache or change machine settings."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import platform
import runpy
import secrets
import stat
import statistics
import subprocess
import sys
import time
import zipfile


def instrument(text, hooks, stage):
    """Timestamp the actual child, including the otherwise asynchronous /S uninstaller."""
    def once(source, old, new):
        if source.count(old) != 1:
            raise ValueError(f'Unexpected NSIS probe location: {old}')
        return source.replace(old, new)

    if text.count('advapi32::RegOverridePredefKey') != 2 or not stage.name.startswith('MokuTest'):
        raise ValueError('Timing probes require private registry redirection')
    begin = '!macro CheckIfAppIsRunning executablePath productName\n'
    hooks = once(hooks, begin, begin + '  !insertmacro Measure check\n')
    ready = "  ; Tauri's next Delete"
    hooks = once(hooks, ready, '  !insertmacro Measure ready\n' + ready)
    hooks = once(hooks, 'Sleep 100\n', r'''IfFileExists "@BUSY@" +3
        FileOpen $2 "@BUSY@" w
        FileClose $2
        Sleep 100
'''.replace('@BUSY@', str(stage / 'retry.signal')))
    done = '  StrCpy $MokuCommitted 1\n'
    hooks = once(hooks, done, done + '  !insertmacro Measure done\n')
    options = '  ${GetOptions} $CMDLINE "/RECOVER" $0'
    text = once(text, options, '  !insertmacro Measure lock\n' + options)
    # The macro restores scratch registers. Its output lives outside the measured trees.
    macro = r'''!macro Measure point
  Push $0
  Push $1
  Push $2
  Push $3
  System::Call 'kernel32::QueryPerformanceCounter(*l .r0)'
  System::Call 'kernel32::QueryPerformanceFrequency(*l .r1)'
  FileOpen $2 "@LOG@" a
  FileSeek $2 0 END
  FileWrite $2 "${point} $0 $1$\r$\n"
  !if "${point}" == "done"
    System::Alloc 48
    Pop $3
    System::Call 'kernel32::GetProcessIoCounters(p -1, p r3) i.r0'
    StrCmp $0 0 +3
    System::Call '*$3(l, l, l, l .r0, l .r1, l)'
    FileWrite $2 "io $0 $1$\r$\n"
    System::Free $3
  !endif
  FileClose $2
  Pop $3
  Pop $2
  Pop $1
  Pop $0
  ClearErrors
!macroend
'''.replace('@LOG@', str(stage / 'ticks.txt'))
    return text, macro + hooks


def measurements(lines, wall_ms):
    rows = [line.split() for line in lines]
    if [row[0] if len(row) == 3 else None for row in rows] != ['lock', 'check', 'ready', 'done', 'io']:
        raise ValueError('Missing, duplicate or misplaced child observations')
    ticks = [int(row[1]) for row in rows[:4]]
    frequencies = {int(row[2]) for row in rows[:4]}
    read, written = map(int, rows[4][1:])
    if len(frequencies) != 1 or min(frequencies) <= 0 or ticks != sorted(ticks) or min(read, written) <= 0:
        raise ValueError('Invalid process counters')
    frequency, = frequencies
    held = (ticks[3] - ticks[0]) * 1000 / frequency
    if held <= 0 or held > wall_ms:
        raise ValueError('Invalid maintenance duration')
    return dict(maintenanceMs=round(held, 3), checkMs=round((ticks[2] - ticks[1]) * 1000 / frequency, 3),
                readBytes=read, writeBytes=written)


def footprint(roots):
    """Sample simultaneous logical sizes. Do not open locked payloads or follow redirects."""
    # NSIS can mark a just-enumerated directory delete-pending. Windows
    # reports access denied briefly. Resample all roots or propagate the error.
    for attempt in range(5):
        try:
            return _sample(roots)
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(.01)


def _sample(roots):
    total = 0
    pending = list(roots)
    while pending:
        path = pending.pop()
        try:
            info = path.lstat() if isinstance(path, Path) else path.stat(follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError('Unexpected link in the isolated measurement directory')
            if stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as children:
                    pending.extend(children)
            else:
                total += info.st_size
        except FileNotFoundError:
            continue  # a move or cleanup finished between two samples
    return total


def observed_peak(peak, roots):
    # A rename from the live tree to its backup can be enumerated twice
    # during a scan. Only report an increase seen in two consecutive scans.
    size = footprint(roots)
    if size <= peak:
        return peak
    return max(peak, min(size, footprint(roots)))


def check_guard_cleanup(scratch):
    leftovers = list(scratch.glob('ns*.tmp/MokuGuard.dll'))
    if leftovers:
        raise AssertionError(f'{len(leftovers)} private NSIS guard DLLs survived process exit')


def run_case(case, nsis, package, operation, temperature, index, hold_ms):
    setup, version, _ = package
    removing = operation == 'uninstall'
    binary = case.checked_uninstaller() if removing else case.trusted(package)
    stage = case.stage
    scratch = stage / 'scratch'
    receipt = stage / f'uninstalled-{version}.ok'
    failure = receipt.with_suffix('.failed')
    ticks, retry = stage / 'ticks.txt', stage / 'retry.signal'
    assert not any(p.exists() for p in (ticks, retry, receipt, failure, case.pending))
    case.guard()
    if temperature != 'first':
        for path in [binary, *case.target.rglob('*')]:
            if path.is_file():
                nsis['digest'](path)
    args = [] if removing else ['/NS', '/UPDATE' if case.version else '/D=' + str(case.target)]
    roots = [case.target, case.pending.parent, scratch]
    baseline = peak = footprint(roots)
    samples = 0
    first_retry = None
    with ExitStack() as stack:
        if hold_ms:
            reader = stack.enter_context((case.target / (case.product + '.exe')).open('rb'))
        start = time.perf_counter()
        with subprocess.Popen([str(binary), '/S', *args], cwd=stage, creationflags=subprocess.CREATE_NO_WINDOW,
                              env={**os.environ, 'TEMP': str(scratch), 'TMP': str(scratch)}) as proc:
            while True:
                peak = observed_peak(peak, roots)
                samples += 1
                now = time.perf_counter()
                if hold_ms and not reader.closed and retry.is_file():
                    first_retry = first_retry or now
                    if (now - first_retry) * 1000 >= hold_ms:
                        reader.close()
                code = proc.poll()
                if code is not None and (code or not removing or failure.exists() or
                                         (receipt.exists() and case.unlocked())):
                    break
                if now - start > 120:
                    if code is None:
                        proc.kill()  # Only the private process created above.
                    raise TimeoutError(f'No completion evidence for {operation}')
                time.sleep(.01)
    wall = (time.perf_counter() - start) * 1000
    assert not code and not failure.exists() and receipt.exists() == removing
    assert not case.pending.exists() and case.unlocked() and case.pending.with_name('lock').stat().st_size == 0
    # An asynchronous uninstall can signal success before the NSIS epilogue.
    deadline = time.monotonic() + 2
    while removing and any(scratch.glob('ns*.tmp/MokuGuard.dll')) and time.monotonic() < deadline:
        time.sleep(.01)
    check_guard_cleanup(scratch)
    metrics = measurements(ticks.read_text('ascii').splitlines(), wall)
    if hold_ms:
        assert first_retry and metrics['checkMs'] >= hold_ms
    after = case.snapshot()
    if removing:
        assert not after['files'] and nsis['absent'](case.entry, root=case.root)
        assert after['profile'] == case.original_profile and after['marker'] == case.observer.original
        case.version = case.uninstaller = None
        case.archive(receipt, index)
    else:
        records = case.observer.registration(nsis['VIEWS'][0], case.observer.manifests[version])
        receipt_data = nsis['verify_receipt'](case.observer.manifests[version], records,
                                             after['files'], after['rootIdentity'])
        assert receipt_data['status'] == 'verified' and set(after['files']) == set(receipt_data['files'])
        assert records['DisplayVersion'] == version and records['rememberedLocation'] == str(case.target)
        case.version = version
        case.uninstaller = after['files']['uninstall.exe']
    case.archive(ticks, index)
    if retry.exists():
        case.archive(retry, index)
    result = dict(operation=operation, cache=temperature, version=version, wallMs=round(wall, 3),
                  startBytes=baseline, peakBytes=peak, additionalBytes=peak - baseline,
                  installedBytes=sum(x['bytes'] for x in after['files'].values()), samples=samples,
                  injectedWaitMs=hold_ms, **metrics)
    case.record(index, **result)
    print(index, result, flush=True)
    return result


def exercise(args):
    harness = runpy.run_path(str(Path(__file__).with_name('nsis-interruption.py')))
    nsis = harness['nsis']
    assert nsis['digest'](args.current / 'MokuDesk.exe') == args.current_sha256.lower()
    assert nsis['digest'](args.previous) == args.previous_sha256.lower()
    stage = harness['ROOT'] / '.cache' / ('MokuTest' + secrets.token_hex(8))
    assert stage.resolve() == stage and not any(c in str(p) for p in (stage, args.current, args.template)
                                                for c in '"$\r\n')
    stage.mkdir()
    print('Private performance fixture', stage, flush=True)
    (stage / 'scratch').mkdir()
    previous = stage / 'previous'
    with zipfile.ZipFile(args.previous) as archive:
        assert all((previous / name).resolve().is_relative_to(previous) and ':' not in name
                   for name in archive.namelist())
        archive.extractall(previous)

    with nsis['registry_root'](stage / 'test-registry.dat', stage.name) as root:
        case = harness['Interruption'](stage, root)
        case.guard()

        def build(source):
            return nsis['build'](args.template, stage, source, case.product, case.target, None, False,
                                 stage / 'test-registry.dat', observer=case.observer, private_profile=case.profile,
                                 measure=True)

        old, current = build(previous), build(args.current)
        assert old[2] != current[2] and tuple(map(int, old[1].split('.'))) < tuple(map(int, current[1].split('.')))
        operations = [('install', old), ('upgrade', current), ('uninstall', current)]
        rows = []
        for n in range(args.rounds + (1 if args.hold_ms else 0)):
            temperature = 'first' if n == 0 else 'warm' if n < args.rounds else 'contention'
            for action, package in operations:
                held = args.hold_ms if temperature == 'contention' and action == 'upgrade' else 0
                rows.append(run_case(case, nsis, package, action, temperature, f'{n:02}-{action}', held))
            nsis['cleanup_registration'](root, case.manufacturer, case.location, case.entry, case.target)
        assert nsis['absent'](case.entry) and nsis['absent'](case.manufacturer)
        # The running uninstaller cannot retire its own image. Exercise a
        # separate maintenance pass outside every timed interval.
        scratch = stage / 'scratch'
        before = case.snapshot()
        subprocess.run([str(case.trusted(current)), '/S', '/NS', '/RECOVER'], cwd=stage,
                       env={**os.environ, 'TEMP': str(scratch), 'TMP': str(scratch)},
                       timeout=120, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        harness['check_retired_images'](scratch)
        assert not case.pending.exists() and case.snapshot() == before
        print('Private post-uninstall image recovery verified', flush=True)
        warm = {}
        for action, _ in operations:
            samples = [x for x in rows if x['operation'] == action and x['cache'] == 'warm']
            warm[action] = {key: statistics.median(x[key] for x in samples)
                            for key in ('wallMs', 'maintenanceMs', 'checkMs', 'readBytes', 'writeBytes',
                                        'peakBytes', 'additionalBytes', 'installedBytes')}
        inputs = {v: dict(sha256=m['manifestSha256'], files=len(m['files']),
                          bytes=sum(f['bytes'] for f in m['files'])) for v, m in case.observer.manifests.items()}
        case.record('performance', schemaVersion=1, windows=platform.version(), cpu=platform.processor(),
                    python=platform.python_version(), sampleIntervalMs=10, systemCacheFlushed=False,
                    fastCompression=os.environ.get('MOKU_TEST_FAST_NSIS') == '1', inputs=inputs,
                    measurements=rows, warmMedians=warm)
        print('PRIVATE PERFORMANCE PASSED', json.dumps(warm), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('template', 'previous', 'current'):
        parser.add_argument('--' + option, type=Path, required=True)
    parser.add_argument('--previous-sha256', required=True)
    parser.add_argument('--current-sha256', required=True)
    parser.add_argument('--rounds', type=int, default=4, choices=range(2, 11))
    parser.add_argument('--hold-ms', type=int, default=350, choices=(0, 350, 700))
    options = parser.parse_args()
    if not __debug__ or sys.platform != 'win32':
        parser.error('Requires Windows Python with assertions enabled')
    options.template = options.template.resolve(strict=True)
    options.current = options.current.resolve(strict=True)
    exercise(options)
