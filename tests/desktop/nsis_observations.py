"""Read-only comparisons of private NSIS test packages and their installed files."""
import ctypes
import hashlib
import json
import msvcrt
from pathlib import Path
import re
import stat


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def verify_isolated_manifest(manifest, setup, source, product, version):
    """Only the main binary is renamed. Reconstruct all other inputs independently of the template."""
    main = product + '.exe'
    # Reproduce the generator's compact JSON payload in insertion order, excluding the two enclosing digests.
    payload = {k: v for k, v in manifest.items() if k not in ('manifestSha256', 'installerSha256')}
    checksum = hashlib.sha256(json.dumps(payload, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    if (manifest.get('schemaVersion') != 1 or manifest.get('isolated') is not True or
            manifest.get('product') != product or
            manifest.get('version') != version or manifest.get('mainBinary') != main or
            manifest.get('manifestSha256') != checksum or
            manifest.get('installerSha256') != digest(setup)):
        raise ValueError('Wrong isolated package identity or installer digest')
    expected = {}
    for path in source.rglob('*'):
        if not path.is_file():
            continue
        name = path.relative_to(source).as_posix()
        if name == 'MokuDesk.exe':
            name, kind = main, 'host'
        elif name == 'opendesk-worker.exe':
            kind = 'worker'
        elif name.startswith('_internal/'):
            kind = 'runtime'
        elif name.startswith('bundled-modules/'):
            kind = 'bundled'
        else:
            raise ValueError(f'Unrecognized portable test input: {name}')
        expected[name] = kind, path.stat().st_size, digest(path)
    for item in manifest['files']:
        if expected.pop(item['path'], None) != (item['kind'], item['bytes'], item['sha256']):
            raise ValueError(f'Unexpected isolated payload: {item["path"]}')
    if expected:
        raise ValueError(f'Missing isolated payload: {list(expected)}')


def verify_receipt(manifest, records, files, root, prior_names=None):
    """A snapshot matches an installation only if all its observations agree, including the dynamic uninstaller."""
    header = records.get('MokuReceipt')
    if not header or not manifest:
        return {'status': 'unknown'}
    schema, generation, checksum, version, count, identity = header.split('|')
    entries = [*manifest['files'], dict(path='uninstall.exe', kind='uninstaller')]
    if (schema != 'v1' or not re.fullmatch(r'\{[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}\}', generation)
            or identity != root or checksum != manifest['manifestSha256']
            or count != str(len(entries)) or version != manifest['version']):
        raise ValueError('MokuReceipt differs from the installation root or manifest')
    statuses = {}
    for index, item in enumerate(entries):
        name = item['path']
        key = f'MokuFile.{index}'
        fields = (records.get(key) or '').split('|')
        observed = files.get(name)
        if (len(fields) != 6 or fields[:3] != [generation, item['kind'], name]
                or not observed or fields[3] != observed.get('identity') or fields[4] != observed.get('sha256')
                or fields[5] not in ('new', 'existing', 'unknown')
                or (item['kind'] != 'uninstaller' and
                    (fields[4] != item['sha256'] or observed.get('bytes') != item['bytes']))):
            raise ValueError(f'{key} differs from the manifest or installed file: {name}')
        if prior_names is not None and fields[5] != ('existing' if name in prior_names else 'new'):
            raise ValueError(f'{key} does not match pre-install observation: {name}')
        statuses[name] = fields[5]
    return dict(status='verified', generation=generation, files=statuses)


def _identity(handle):
    """Read the same fields in the same order and widths as MokuReadHostIdentity."""
    file_id = (ctypes.c_int64 * 3)()
    basic = (ctypes.c_int64 * 5)()
    query = ctypes.windll.kernel32.GetFileInformationByHandleEx
    for info_class, buffer in ((18, file_id), (0, basic)):
        if not query(handle, info_class, buffer, ctypes.sizeof(buffer)):
            raise ctypes.WinError()
    return 'v1:' + ':'.join(map(str, (*file_id, basic[0])))


def windows_host_identity(app):
    with app.open('rb') as stream:
        return _identity(ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno())))


def observe_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or not stat.S_ISREG(info.st_mode):
        raise ValueError(f'Unexpected redirected or non-file observation: {path}')
    with path.open('rb') as stream:
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
        return dict(identity=_identity(handle), bytes=info.st_size,
                    sha256=hashlib.file_digest(stream, 'sha256').hexdigest())


def observe_tree(target):
    if not target.exists():
        return None, {}
    if target.resolve() != target or target.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f'Redirected installation: {target}')
    kernel = ctypes.windll.kernel32
    open_dir = kernel.CreateFileW
    open_dir.restype = ctypes.c_void_p
    # Read attributes only, permit sharing, OPEN_EXISTING + BACKUP_SEMANTICS + OPEN_REPARSE_POINT.
    handle = ctypes.c_void_p(open_dir(str(target), 0x80, 7, None, 3, 0x02200000, None))
    if handle.value == ctypes.c_void_p(-1).value:
        raise ctypes.WinError()
    try:
        root = _identity(handle)
    finally:
        kernel.CloseHandle(handle)
    files = {}
    pending = [target]
    while pending:
        for path in pending.pop().iterdir():
            if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f'Redirected test payload: {path}')
            if path.is_dir():
                pending.append(path)
            else:
                files[path.relative_to(target).as_posix()] = observe_file(path)
    return root, files


def shortcut_paths(product):
    # Query only the random product's two links. Do not enumerate the user's shortcuts.
    for name, folder in (('desktop', 0x10), ('programs', 0x02)):
        buffer = ctypes.create_unicode_buffer(260)
        result = ctypes.windll.shell32.SHGetFolderPathW(None, folder, None, 0, buffer)
        if result != 0:
            raise OSError(f'Cannot resolve {name} for test shortcut observation: {result}')
        yield name, Path(buffer.value) / (product + '.lnk')
