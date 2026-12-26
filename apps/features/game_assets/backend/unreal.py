"""Resolve a saved UE project model to its local, versioned preview."""
from __future__ import annotations

import json
import os
from pathlib import Path

from opendesk_worker.protocol import ProtocolError

from .catalog import checked, validate_relative

_MAX_MANIFEST = 4 * 1024**2
_EXPORT = '请在 UE 编辑器选中骨骼网格体并运行 export_unreal.py。'


def _stamp(info: os.stat_result) -> list[int]:
    return [info.st_size, info.st_mtime_ns]


def resolve_export(root: Path, rel: str) -> str:
    """Only derive paths from the chosen .uasset, never from manifest contents."""
    source = Path(validate_relative(rel))
    if not root.is_absolute() or source.suffix.casefold() != '.uasset':
        raise ProtocolError('INVALID_ENTRY', '请选择 UE 工程 Content 下的骨骼网格体。')
    parts = source.parts
    index = next((i for i, part in enumerate(parts[:-1]) if part.casefold() == 'content'), None)
    if index is None:
        raise ProtocolError('UE_PROJECT', '请将含 Content 与 Saved 的 UE 工程文件夹添加到资源库。')
    package = source.relative_to(Path(*parts[:index+1])).with_suffix('')
    validate_relative(package.as_posix())
    return _verify(root, Path(*parts[:index]), package)


def validate_motion(root: Path, rel: str) -> None:
    """Recheck one exported clip just before playback. Detached FBX folders need no project."""
    path = Path(validate_relative(rel))
    if not root.is_absolute():
        raise ProtocolError('INVALID_ROOT', '请选择资源库内的 UE 工程。')
    if path.suffix.casefold() != '.fbx':
        return
    parts = path.parts
    lower = [part.casefold() for part in parts]
    start = next((i for i in range(len(parts)-5)
                  if lower[i:i+3] == ['saved', 'mokudesk', 'ue']), None)
    if start is None:
        return
    if path.stem.casefold() == path.parent.name.casefold():
        # A model package itself can be called Animations.
        try:
            checked(root / path.parent / 'MokuDesk.ue.json', folder=False)
        except FileNotFoundError:
            pass  # A clip can also share the folder's name.
        except OSError as exc:
            raise ProtocolError('UE_IO', '无法读取 UE 预览清单，请检查目录权限后重试。') from exc
        else:
            return
    # Match the four subdirectory levels allowed by motion discovery.
    for depth in range(2, min(6, len(parts)) + 1):
        if lower[-depth] == 'animations' and len(parts) - depth > start + 3:
            package = Path(*parts[start+3:-depth])
            _verify(root, Path(*parts[:start]), package, path)
            return


def _verify(root: Path, project: Path, package: Path, motion: Path | None = None) -> str:
    folder = project / 'Saved' / 'MokuDesk' / 'UE' / package
    target = folder / (package.name + '.fbx')
    source = project / 'Content' / package.parent / (package.name + '.uasset')
    manifest = folder / 'MokuDesk.ue.json'
    validate_relative(source.as_posix())
    validate_relative(target.as_posix())
    validate_relative(manifest.as_posix())
    try:
        original = checked(root / source, folder=False)
        expected = checked(root / manifest, folder=False)
        if not 0 < expected.st_size <= _MAX_MANIFEST:
            raise ValueError
        with (root / manifest).open('rb') as stream:
            if not os.path.samestat(expected, os.fstat(stream.fileno())):
                raise ValueError
            data = stream.read(_MAX_MANIFEST + 1)
            if len(data) != expected.st_size or _stamp(os.fstat(stream.fileno())) != _stamp(expected):
                raise ValueError
        record = json.loads(data.decode('utf-8'))
        if (not isinstance(record, dict) or type(record.get('schemaVersion')) is not int
                or record['schemaVersion'] != 1 or record.get('package') != '/Game/' + package.as_posix()
                or record.get('output') != target.name or not isinstance(record.get('motions'), list)):
            raise ValueError
        exported = checked(root / target, folder=False)
        if (original.st_size == 0 or exported.st_size == 0 or record.get('sourceStamp') != _stamp(original)
                or record.get('outputStamp') != _stamp(exported)):
            raise ProtocolError('UE_STALE', 'UE 模型或预览已变化。' + _EXPORT)
        if motion:
            name = motion.relative_to(folder).as_posix()
            matches = [item for item in record['motions'] if isinstance(item, dict) and item.get('output') == name]
            if len(matches) != 1:
                raise ValueError
            item = matches[0]
            origin = item.get('package')
            if not isinstance(origin, str) or not origin.startswith('/Game/') or '.' in origin:
                raise ValueError
            # Only stat a .uasset in this same Content tree. Never open a path from JSON.
            clip = Path(validate_relative(origin[6:]))
            if clip.name != motion.stem:
                raise ValueError
            original_path = project / 'Content' / clip.with_suffix('.uasset')
            validate_relative(original_path.as_posix())
            before = checked(root / original_path, folder=False)
            after = checked(root / motion, folder=False)
            if _stamp(before) != item.get('sourceStamp') or _stamp(after) != item.get('outputStamp'):
                raise ProtocolError('UE_STALE', 'UE 动作或预览已变化。' + _EXPORT)
    except FileNotFoundError as exc:
        raise ProtocolError('UE_MISSING', '未找到 UE 原件或完整预览。' + _EXPORT) from exc
    except (ValueError, RecursionError) as exc:
        raise ProtocolError('UE_MANIFEST', 'UE 预览清单损坏或版本不兼容。' + _EXPORT) from exc
    except OSError as exc:
        raise ProtocolError('UE_IO', '无法读取 UE 预览，请检查目录权限后重试。') from exc
    return target.as_posix()
