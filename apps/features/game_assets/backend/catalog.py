"""Local, read-only resource discovery and live directory listing."""
from __future__ import annotations

from collections import Counter
import ctypes
import os
from pathlib import Path, PureWindowsPath
import re
import stat
from time import monotonic

from opendesk_worker.protocol import ProtocolError

EXTENSIONS = {
    'image': 'png tga jpg jpeg tiff tif exr hdr dds bmp gif webp ktx ktx2 astc pvr ico svg cube swatch avif',
    'art': 'psd psb ai kra clip sai sai2 xcf cdr',
    'model': 'fbx psk obj max blend ma mb dae gltf glb 3ds ztl zpr abc usd usda usdc usdz sbs sbsar spp mesh stl',
    'animation': 'anim psa controller overridecontroller mask bvh skel spine playable animset animation',
    'scene': 'unity lighting giparams ulevel umap terrainlayer',
    'prefab': 'prefab uasset',
    'material': 'mat physicmaterial physicsmaterial2d flare rendertexture shadervariants vfx shader shadergraph hlsl glsl cginc compute mtl',
    'engine': 'asset guiskin preset spriteatlas spriteatlasv2 atlas cubemap curves physmat',
    'audio': 'wav wave ogg oga mp3 aif aiff ac3 m4a flac wem bnk sf2 wwise mixer audiomixer aac opus',
    'video': 'mp4 mov m4v avi ogv webm mkv mpeg mpg bik',
    'font': 'ttf otf ttc woff woff2 fnt',
    'package': 'unity3d assetbundle unitypackage bundle pak manifest zip rar 7z',
    'data': 'json xml csv tsv xls xlsx bytes bin yaml yml txt lua',
    'meta': 'meta',
}
CATEGORIES = set(EXTENSIONS) | {'folder', 'other'}
_TYPES = {ext: key for key, extensions in EXTENSIONS.items() for ext in extensions.split()}
_MOTION = {'animation', 'animations', 'motion', 'motions', 'anim', 'anims', 'clips', '动作', '3d动作', '动画'}
_SKIP_DIRS = {'.git', '.svn', '_svn', '.hg', '.vs', '.idea', '.gradle', '__pycache__',
              'node_modules', 'library', 'temp', 'logs', 'obj', 'intermediate', 'deriveddatacache'}
_DEPOT = {'Project': '项目工程', 'Resources': '共享资源', 'Inbox': '待归属素材', 'Archives': '归档快照'}


def classify(path: str) -> str:
    parent, _, name = path.lower().rpartition('/')
    ext = name.rpartition('.')[2] if '.' in name else ''
    if (ext == 'fbx' and '/saved/mokudesk/ue/' in '/' + parent + '/'
            and parent.rpartition('/')[2] == name[:-4]):
        return 'model'
    if ext == 'fbx' and re.search(r'@skin(?:withweapon|\d+|[_-][\w-]+)?\.fbx$', name):
        return 'model'
    if ext == 'fbx' and ('@' in name or not _MOTION.isdisjoint(parent.split('/'))):
        return 'animation'
    if ext in ('bytes', 'json') and 'spine' in parent:
        return 'animation'
    return _TYPES.get(ext, 'other')


def ignore(name: str, is_dir: bool) -> bool:
    key = name.casefold()
    if is_dir:
        return key in _SKIP_DIRS
    return key in {'desktop.ini', 'thumbs.db', '.ds_store'} or key.endswith(('.lnk', '.url'))


def is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _junction(info: os.stat_result) -> bool:
    return (os.name == 'nt' and stat.S_ISDIR(info.st_mode)
            and getattr(info, 'st_reparse_tag', None) == stat.IO_REPARSE_TAG_MOUNT_POINT)


def valid_segment(part: str) -> bool:
    return (part not in ('', '.', '..') and part.isprintable() and not part.endswith((' ', '.'))
            and not re.search(r'[\\/:*?"<>|]', part)
            and not re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$)', part.split('.')[0].rstrip()))


def validate_relative(value: str, *, empty: bool = False) -> str:
    if empty and value == '':
        return value
    if (not isinstance(value, str) or len(value) > 2048 or not all(map(valid_segment, value.split('/')))
            or any(ignore(p, True) for p in value.split('/')[:-1])):
        raise ProtocolError('INVALID_PATH', '请选择资源库内的有效路径。')
    return value


def root_path(value: str) -> Path:
    if not isinstance(value, str) or not value or len(value) > 1024 or not value.isprintable():
        raise ProtocolError('INVALID_ROOT', '请输入本机文件夹的绝对路径。')
    path = Path(value)
    if (not path.is_absolute() or len(path.parts) < 2 or PureWindowsPath(value).drive.startswith('\\\\')
            or not all(valid_segment(p) and p.lower() not in {'.git', '.svn', '_svn', '.hg'} for p in path.parts[1:])):
        raise ProtocolError('INVALID_ROOT', '请选择本机资源文件夹，不能使用盘符根、缓存或网络路径。')
    return path


def _local(anchor: str) -> bool:
    return os.name != 'nt' or ctypes.windll.kernel32.GetDriveTypeW(anchor) in (2, 3)


def checked(path: Path, *, folder: bool | None) -> os.stat_result:
    """Check every component, including the registered root, again at time of use."""
    if not _local(path.anchor):
        raise ProtocolError('ROOT_OFFLINE', '仅支持本机磁盘，请检查磁盘是否已连接。')
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        info = current.lstat()
        if is_link(info) or (stat.S_ISREG(info.st_mode) and ignore(part, False)):
            raise ProtocolError('BLOCKED_PATH', '不能通过链接、联接或缓存访问资源，请选择实际资源目录。')
    if not ((folder is not False and stat.S_ISDIR(info.st_mode))
            or (folder is not True and stat.S_ISREG(info.st_mode))):
        raise ProtocolError('INVALID_ENTRY', '资源类型已变化，请刷新目录。')
    return info


def discover() -> list[tuple[str, Path]]:
    """Recognise existing local depots only. Never list network volumes."""
    if os.name != 'nt':
        return []
    found = []
    drives = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if not drives & (1 << i):
            continue
        drive = f'{chr(65 + i)}:\\'
        if ctypes.windll.kernel32.GetDriveTypeW(drive) != 3:
            continue
        depot = Path(drive) / 'DevDepot'
        try:
            checked(depot / 'Project', folder=True)
            checked(depot / 'Resources', folder=True)
        except (OSError, ProtocolError):
            continue  # Not an accessible depot on this volume.
        for child, label in _DEPOT.items():
            try:
                checked(depot / child, folder=True)
            except (OSError, ProtocolError):
                continue  # Optional section absent or inaccessible.
            found.append((label, depot / child))
    return found


def destination(root: Path, rel: str, roots: list[dict]) -> dict:
    """Resolve only a user-selected NTFS junction, never enumerate through it."""
    link = root / rel
    checked(link.parent, folder=True)
    if ignore(link.name, True) or not _junction(link.lstat()):
        raise ProtocolError('INVALID_ENTRY', '入口已变化，请刷新目录后重试。')
    raw = os.readlink(link)
    if re.match(r'^\\\\\?\\[a-zA-Z]:\\', raw):
        raw = raw[4:]
    target = root_path(raw)
    for location in sorted(roots, key=lambda item: len(item['path']), reverse=True):
        base = Path(location['path'])
        if target.is_relative_to(base):
            folder = '' if target == base else target.relative_to(base).as_posix()
            validate_relative(folder, empty=True)
            if folder and ignore(target.name, True):
                raise ProtocolError('BLOCKED_PATH', '此入口指向缓存目录。')
            checked(target, folder=True)
            return {'root': location['id'], 'folder': folder}
    raise ProtocolError('UNKNOWN_DESTINATION', '联接目标不在已添加的位置内，请直接添加实际资源目录。')


def describe(rel: str, info: os.stat_result) -> dict:
    directory = stat.S_ISDIR(info.st_mode)
    return {'path': rel, 'category': 'folder' if directory else classify(rel),
            'size': 0 if directory else info.st_size, 'mtime': info.st_mtime_ns // 1_000_000}


def _shortcuts(directory: Path, prefix: str) -> list[str]:
    """Offer shallow jumps through a single wrapper folder, e.g. a project series."""
    children = []
    try:
        checked(directory, folder=True)
        with os.scandir(directory) as entries:
            for index, entry in enumerate(entries):
                if index >= 64 or len(children) >= 12:
                    break
                rel = prefix + '/' + entry.name
                info = entry.stat(follow_symlinks=False)
                if (stat.S_ISDIR(info.st_mode) and not is_link(info) and not ignore(entry.name, True)
                        and len(rel) <= 2048 and valid_segment(entry.name)):
                    children.append(rel)
    except (ProtocolError, OSError):
        # The parent listing remains usable. Entering the directory reports the actual access error.
        return []
    return sorted(children, key=str.casefold)


def details(path: Path, rel: str, info: os.stat_result) -> dict:
    meta = path.with_name(path.name + '.meta')
    guid = ''
    try:
        checked(meta, folder=False)
        with meta.open('rb') as stream:
            match = re.search(rb'(?m)^guid: *([0-9a-fA-F]{32})\s*$', stream.read(4096))
        if match:
            guid = match[1].decode('ascii')
        state = '已配对' if guid else '未识别 GUID'
    except FileNotFoundError:
        state = ''
    except (OSError, ProtocolError):
        state = '无法读取'
    return {**describe(rel, info), 'links': info.st_nlink, 'guid': guid, 'meta': state,
            'readonly': bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY)
                        or not (info.st_mode & stat.S_IWUSR)}


def listing(root: Path, folder: str, stars: list[str] | None, search: str,
            category: str, offset: int, limit: int) -> dict:
    """Only immediate children. Keep folders distinct from recursive index results."""
    skipped = 0
    rows = []
    deadline = monotonic() + 4
    needle = search.casefold()
    if stars is not None:
        for rel in stars:
            if needle not in rel.casefold():
                continue
            path = root / rel
            try:
                info = checked(path, folder=None)
                rows.append(describe(rel, info))
            except (OSError, ProtocolError):
                rows.append({'path': rel, 'category': 'other', 'size': 0, 'mtime': 0, 'missing': True})
    else:
        directory = root / folder
        checked(directory, folder=True)
        prefix = folder + '/' if folder else ''
        with os.scandir(directory) as items:
            for entry in items:
                if monotonic() > deadline or len(rows) > 120_000:
                    raise ProtocolError('LARGE_FOLDER', '此目录较大，请建立索引后在“含子目录”中查询。')
                if needle not in entry.name.casefold():
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                    is_dir = stat.S_ISDIR(info.st_mode)
                    rel = prefix + entry.name
                    if ((is_link(info) and not _junction(info)) or ignore(entry.name, is_dir) or not (is_dir or stat.S_ISREG(info.st_mode))
                            or len(rel) > 2048 or not valid_segment(entry.name)):
                        skipped += 1
                        continue
                    row = describe(rel, info)
                    if _junction(info):
                        row['junction'] = True
                    rows.append(row)
                except OSError:
                    skipped += 1
    counts = Counter(row['category'] for row in rows)
    shortcuts = []
    if (stars is None and not (category or search or offset) and len(rows) == 1
            and counts['folder'] and not rows[0].get('junction')):
        child = rows[0]['path']
        shortcuts = _shortcuts(root / child, child)
    if category:
        rows = [row for row in rows if row['category'] == category]
    rows.sort(key=lambda item: (item['category'] != 'folder', item['path'].casefold()))
    return {'entries': rows[offset:offset + limit], 'counts': dict(counts), 'total': len(rows),
            'skipped': skipped, 'shortcuts': shortcuts}
