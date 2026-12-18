"""Windows edition delivery. The build already supplies a Python 3.11+ venv."""
from contextlib import ExitStack
import ctypes as c
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import winreg
import zipfile


kernel = c.WinDLL('kernel32', use_last_error=True)
kernel.CreateFileW.restype = c.c_void_p
PRODUCT = 'MokuDesk'
ENTRY = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\MokuDesk'


def opened(path, access, share, *, temporary=False, directory=False):
    # Refuse reparse points on the open handle. Exclude delete sharing while
    # traversing each component and while checking/starting a binary.
    flags = 0x00200000 | (0x02000000 if directory else 0)
    if temporary:
        flags |= 0x04000000  # FILE_FLAG_DELETE_ON_CLOSE, active from CREATE_NEW.
    handle = c.c_void_p(kernel.CreateFileW(str(path), access, share, None, 1 if temporary else 3, flags, None))
    if handle.value == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        basic = query(handle, 0, 5)
        if basic[4] & 0x410 != (0x10 if directory else 0):
            raise ValueError(f'Redirected or unexpected file type: {path}')
        return handle
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def query(handle, kind, size):
    result = (c.c_int64 * size)()
    if not kernel.GetFileInformationByHandleEx(handle, kind, result, c.sizeof(result)):
        raise c.WinError(c.get_last_error())
    return result


def identity(handle):
    return 'v1:' + ':'.join(map(str, (*query(handle, 18, 3), query(handle, 0, 5)[0])))


def pin_directory(stack, directory, *, create=False):
    if not directory.is_absolute() or not re.fullmatch('[A-Za-z]:', directory.drive) or not directory.name:
        raise ValueError('An absolute local directory is required')
    path = Path(directory.anchor)
    for part in directory.parts[1:]:
        if part.endswith(('.', ' ')) or ':' in part:
            raise ValueError('Unsafe directory component')
        path /= part
        if create:
            path.mkdir(exist_ok=True)
        # FILE_LIST_DIRECTORY is required for share checks. Attribute-only
        # handles still permit the directory to be moved while we hold it.
        handle = opened(path, 0x81, 3, directory=True)
        stack.callback(kernel.CloseHandle, handle)
    return handle


def pin_file(stack, path):
    handle = opened(path, 0x80000000, 1)
    stack.callback(kernel.CloseHandle, handle)
    return handle


def checked(stack, path, expected):
    handle = pin_file(stack, path)
    with path.open('rb') as stream:
        info = os.fstat(stream.fileno())
        if (info.st_nlink != 1 or info.st_size != expected['bytes'] or
                hashlib.file_digest(stream, 'sha256').hexdigest() != expected['sha256']):
            raise ValueError(f'File conflict, original preserved: {path}')
    return handle


class RenameInfo(c.Structure):
    _fields_ = [('replace', c.c_uint32), ('root', c.c_void_p), ('size', c.c_uint32), ('name', c.c_wchar)]


def publish(handle, target):
    # FileRenameInfo, ReplaceIfExists = FALSE. A late arrival wins the name.
    name = str(target).encode('utf-16-le')
    info = c.create_string_buffer(c.sizeof(RenameInfo) + len(name))
    RenameInfo.from_buffer(info).size = len(name)
    c.memmove(c.addressof(info) + RenameInfo.name.offset, name, len(name))
    if not kernel.SetFileInformationByHandle(handle, 3, info, c.sizeof(info)):
        raise c.WinError(c.get_last_error())
    # FileDispositionInfoEx with ON_CLOSE only clears DELETE_ON_CLOSE on
    # this handle after publication. Fail closed on unsupported volumes.
    on_close = c.c_uint32(8)
    if not kernel.SetFileInformationByHandle(handle, 21, c.byref(on_close), c.sizeof(on_close)):
        raise c.WinError(c.get_last_error())


def package_sources(stack, edition, modules):
    pin_directory(stack, edition / 'packages')
    files = {}
    for item in modules:
        name = f"{item['id']}-{item['version']}.ndpkg"
        if (not re.fullmatch(r'[a-z0-9_-]+-[0-9]+\.[0-9]+\.[0-9]+\.ndpkg', name)
                or item['file'] != 'packages/' + name or name in files):
            raise ValueError('Invalid or duplicate edition package name')
        source = edition / 'packages' / name
        checked(stack, source, item)
        files[name] = (source, item)
    return files


def deliver(edition, modules, inbox, *, sources=None):
    with ExitStack() as stack:
        if sources is None:
            sources = package_sources(stack, edition, modules)
        pin_directory(stack, inbox, create=True)
        missing = []
        for name, (source, item) in sources.items():
            target = inbox / name
            try:
                checked(stack, target, item)
            except FileNotFoundError:
                missing.append((source, target, item))
            else:
                print(f'[packages] reused {target}', flush=True)

        # Finish copying and hashing the entire missing set before the first
        # rename. A partial publication remains resumable by name and digest.
        staged = []
        for source, target, item in missing:
            temp = inbox / (secrets.token_hex(16) + '.part')
            handle = opened(temp, 0xc0010000, 0, temporary=True)
            try:
                fd = msvcrt.open_osfhandle(handle.value, os.O_RDWR | os.O_BINARY)
            except BaseException:
                kernel.CloseHandle(handle)
                raise
            out = stack.enter_context(os.fdopen(fd, 'w+b'))
            with source.open('rb') as stream:
                shutil.copyfileobj(stream, out)
            out.flush()
            os.fsync(out.fileno())
            out.seek(0)
            if hashlib.file_digest(out, 'sha256').hexdigest() != item['sha256']:
                raise ValueError(f'Inbox copy failed digest verification: {target}')
            staged.append((handle, out, target, item))

        for handle, out, target, item in staged:
            original = identity(handle)
            publish(handle, target)
            out.close()
            if identity(checked(stack, target, item)) != original:
                raise ValueError(f'Inbox file replaced after publication: {target}')
            print(f'[packages] published {target}', flush=True)


def verified_host(stack, fields, build):
    version = build['version']
    root = Path(fields['InstallLocation'].strip('"'))
    root_id = identity(pin_directory(stack, root))
    host = root / 'opendesk.exe'
    expected = build['files'][0]
    actual = identity(checked(stack, host, expected))
    header = fields['MokuReceipt'].split('|')
    row = fields['MokuFile.0'].split('|')
    if (len(header) != 6 or header[0] != 'v1' or not header[1] or header[2:] != [
            build['manifestSha256'], version, str(len(build['files']) + 1), root_id] or
            fields['DisplayVersion'] != version or fields['MainBinaryName'] != host.name or
            fields['MokuHostIdentity'] != actual or expected['path'] != host.name or
            row[:-1] != [header[1], 'host', host.name, actual, expected['sha256']] or
            row[-1] not in ('existing', 'new')):
        raise ValueError('Current build and registered installation do not match')
    return host


def data_root(host):
    if 'OPENDESK_DATA_DIR' in os.environ:
        return Path(os.environ['OPENDESK_DATA_DIR'])
    try:
        (host.parent / 'opendesk.portable.json').lstat()
    except FileNotFoundError:
        roaming = c.create_unicode_buffer(260)
        if c.windll.shell32.SHGetFolderPathW(None, 26, None, 0, roaming):
            raise OSError('Cannot resolve Roaming AppData')
        return Path(roaming.value) / 'net.nimda.opendesk'
    raise ValueError('Portable data marker present. Please import edition packages from the application.')


def maintenance_directory():
    local = c.create_unicode_buffer(260)
    if c.windll.shell32.SHGetFolderPathW(None, 28, None, 0, local):
        raise OSError('Cannot resolve Local AppData')
    return Path(local.value) / '.moku-maintenance-MokuDesk'


def maintenance_state(stack):
    """Return 'missing', 'ready' (held), or 'pending' (requires NSIS recovery)."""
    # Share reads with the installed host but exclude NSIS throughout delivery
    # and process creation. Never clear or repair a lock from this script.
    directory = maintenance_directory()
    try:
        pin_directory(stack, directory)
    except FileNotFoundError:
        return 'missing'
    lock = directory / 'lock'
    try:
        pin_file(stack, lock)
    except FileNotFoundError:
        state = 'missing'
    else:
        state = 'ready'
        meta = lock.stat()
        if meta.st_nlink != 1:
            raise ValueError(f'Invalid maintenance lock: {lock}')
        if meta.st_size:
            return 'pending'
    try:
        (directory / 'pending.bin').lstat()
    except FileNotFoundError:
        return state
    return 'pending'


def registration(build):
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, ENTRY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        return None
    with key:
        def field(name):
            value, kind = winreg.QueryValueEx(key, name)
            if kind != winreg.REG_SZ:
                raise ValueError(f'Invalid registry type: {name}')
            return value

        receipt = field('MokuReceipt')
        parts = receipt.split('|')
        if len(parts) != 6 or parts[0] != 'v1':
            raise ValueError('Incomplete installation receipt. Recover the original installation first.')
        if parts[2] != build['manifestSha256']:
            return {}
        names = ['InstallLocation', 'DisplayName', 'MainBinaryName', 'DisplayVersion', 'MokuHostIdentity',
                 'UninstallString', *(f'MokuFile.{i}' for i in range(len(build['files']) + 1))]
        return dict(MokuReceipt=receipt, **{name: field(name) for name in names})


def verified_installation(stack, fields, build):
    host = verified_host(stack, fields, build)
    root = host.parent
    generation = fields['MokuReceipt'].split('|')[1]
    if (fields['DisplayName'] != PRODUCT or fields['InstallLocation'] != f'"{root}"' or
            fields['UninstallString'] != f'"{root / "uninstall.exe"}"'):
        raise ValueError('Registered product or installation path mismatch')
    for index, item in enumerate([*build['files'][1:], dict(path='uninstall.exe', kind='uninstaller')], 1):
        name = item['path']
        row = fields[f'MokuFile.{index}'].split('|')
        if (not all(re.fullmatch(r'[\w.-]+', part) and not part.endswith('.') for part in name.split('/'))
                or len(row) != 6 or row[:3] != [generation, item['kind'], name]
                or row[5] not in ('new', 'existing') or not re.fullmatch('[0-9a-f]{64}', row[4])):
            raise ValueError(f'Invalid installed file receipt: {name}')
        path = root / name
        pin_directory(stack, path.parent)
        if index == len(build['files']):
            # NSIS generates this executable at install time.
            item = dict(bytes=path.lstat().st_size, sha256=row[4])
        if row[4] != item['sha256'] or identity(checked(stack, path, item)) != row[3]:
            raise ValueError(f'Installed file changed: {name}')
    return host


def prepare_host(stack, setup, build, resume):
    locks = stack.enter_context(ExitStack())
    state = maintenance_state(locks)
    if state == 'pending':
        locks.close()
        print('[host] recovering interrupted maintenance', flush=True)
        subprocess.run([str(setup), '/S', '/NS', '/RECOVER'], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        locks = stack.enter_context(ExitStack())
        state = maintenance_state(locks)
        if state == 'pending':
            raise ValueError('Maintenance remains pending. Preserve the journal and use the original setup /RECOVER.')
    fields = registration(build)
    if fields:
        if state != 'ready':
            raise ValueError('Registered build has no maintenance lock. Verify the installation before resuming.')
        result = 'reused'
    else:
        if resume:
            raise ValueError('No matching installed build to resume. Verify the original installation first.')
        locks.close()
        subprocess.run([str(setup), '/S'], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        print('[host] setup exited 0, verifying installed files', flush=True)
        if maintenance_state(stack) != 'ready':
            raise ValueError('Maintenance incomplete after setup')
        fields = registration(build)
        if not fields:
            raise ValueError('Current build missing from the registered installation')
        result = 'installed'
    host = verified_installation(stack, fields, build)
    print(f'[host] {result} {host}', flush=True)
    return host


def verify_edition(stack, edition, manifest):
    sources = package_sources(stack, edition, manifest['modules'])
    manifest_path = edition / 'edition-manifest.json'
    sums = edition / 'SHA256SUMS.txt'
    pin_file(stack, sums)
    records = dict()
    for line in sums.read_text('utf-8').splitlines():
        digest, name = line.split('  ', 1)
        if name in records:
            raise ValueError(f'Duplicate edition checksum: {name}')
        records[name] = digest
    guide = edition / 'README-INSTALL.txt'
    pin_file(stack, guide)
    for path in (manifest_path, guide):
        with path.open('rb') as stream:
            if records.pop(path.name, None) != hashlib.file_digest(stream, 'sha256').hexdigest():
                raise ValueError(f'Edition checksum mismatch: {path.name}')
    for item in (manifest['installer'], *manifest['modules']):
        if records.pop(item['file'], None) != item['sha256']:
            raise ValueError(f"Edition checksum mismatch: {item['file']}")
    if records:
        raise ValueError('Unexpected file in edition checksum list')
    for source, item in sources.values():
        with zipfile.ZipFile(source) as archive:
            info = archive.getinfo('manifest.json')
            if info.file_size > 1024 * 1024 or archive.namelist().count(info.filename) != 1:
                raise ValueError(f'Invalid package manifest: {source}')
            package = json.loads(archive.read(info))
            if package['id'] != item['id'] or package['version'] != item['version']:
                raise ValueError(f'Edition package identity mismatch: {source}')
    return sources


def install(profile, version, *, resume=False):
    root = Path(__file__).parent.parent
    edition = root / 'dist/editions' / profile / version
    stage = 'edition'
    try:
        with ExitStack() as stack:
            if not re.fullmatch(r'[a-z][a-z0-9-]{0,40}', profile) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version):
                raise ValueError('Invalid edition profile or version')
            pin_directory(stack, edition)
            receipt = json.loads((root / 'dist/app-build.json').read_text('utf-8'))
            pin_file(stack, edition / 'edition-manifest.json')
            manifest = json.loads((edition / 'edition-manifest.json').read_text('utf-8'))
            profiles = json.loads((root / 'config/profiles.json').read_text('utf-8'))
            build = receipt['installerBuild']
            payload = {k: v for k, v in build.items() if k not in ('manifestSha256', 'installerSha256')}
            checksum = hashlib.sha256(json.dumps(payload, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
            setup = edition / f'MokuDesk_{version}_x64-setup.exe'
            if (receipt['schemaVersion'] != 2 or receipt['version'] != version or build['schemaVersion'] != 1 or
                    build['isolated'] is not False or build['product'] != PRODUCT or build['mainBinary'] != 'opendesk.exe' or
                    not re.fullmatch(r'[0-9a-f]{64}', build.get('journalSha256', '')) or
                    build['manifestSha256'] != checksum or build['version'] != version or manifest['schemaVersion'] != 1 or
                    manifest['profile'] != profile or manifest['hostVersion'] != version or
                    manifest['installer'] != receipt['installer'] or manifest['installer']['file'] != setup.name or
                    manifest['installer']['sha256'] != build['installerSha256'] or profiles['schemaVersion'] != 1 or
                    [m['id'] for m in manifest['modules']] != profiles['profiles'][profile]['modules']):
                raise ValueError('Edition or installer receipt mismatch')
            checked(stack, setup, receipt['installer'])
            sources = verify_edition(stack, edition, manifest)
            stage = 'host'
            host = prepare_host(stack, setup, build, resume)
            stage = 'packages'
            inbox = data_root(host) / 'module-packages/inbox'
            deliver(edition, manifest['modules'], inbox, sources=sources)
            print(f'[packages] verified {len(sources)} package(s) in {inbox}', flush=True)
            stage = 'launch'
            subprocess.Popen([str(host)], cwd=host.parent)
            print(f'[launch] requested {host}', flush=True)
    except Exception as error:
        print(f'[{stage}] failed: {error}', flush=True)
        raise


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile')
    parser.add_argument('version')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    install(args.profile, args.version, resume=args.resume)
