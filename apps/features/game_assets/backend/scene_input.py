"""Bounded reads for the local model renderer. Never follow paths supplied by a model."""
from __future__ import annotations

import base64
import os
from pathlib import Path
import re
import struct

from opendesk_worker.protocol import ProtocolError

from .fbx_budget import check_arrays
from .mesh import FBX_SIGNATURE

_LIMITS = {'.fbx': 64, '.obj': 24, '.anim': 16, '.psk': 32, '.psa': 32}
_CHUNK = 768 * 1024


def _stamp(info: os.stat_result) -> str:
    return f'{info.st_dev:x}-{info.st_ino:x}-{info.st_size:x}-{info.st_mtime_ns:x}'


def _check_format(ext: str, raw: bytes):
    if ext == '.fbx':
        if raw.startswith(FBX_SIGNATURE) and len(raw) > 27:
            version, = struct.unpack_from('<I', raw, len(FBX_SIGNATURE))
            valid = 7000 <= version < 8000
        else:
            valid = b'\0' not in raw and b'FBXHeaderExtension:' in raw and re.search(rb'FBXVersion:\s*7\d{3}\b', raw)
    elif ext == '.obj':
        valid = b'\0' not in raw and re.search(rb'(?m)^[ \t]*v[ \t]+[-+.\d]', raw)
    elif ext in ('.psk', '.psa'):
        signature = b'ACTRHEAD' if ext == '.psk' else b'ANIMHEAD'
        valid = len(raw) >= 32 and raw[:20].partition(b'\0')[0] == signature
    else:
        valid = b'AnimationClip:' in raw and b'\0' not in raw and re.search(rb'!u!74\b', raw)
    if not valid:
        raise ProtocolError('SCENE_FORMAT', '无法识别数据。请使用 FBX 7.x、文本 OBJ、Unity 文本 AnimationClip 或 ActorX PSK / PSA。')


def scene_chunk(path: Path, stamp: str, offset: int, expected: os.stat_result | None = None) -> dict:
    """The service checks the registered root and the entire path before each read."""
    ext = path.suffix.lower()
    if (ext not in _LIMITS or type(offset) is not int or offset < 0 or offset % _CHUNK
            or not isinstance(stamp, str) or bool(offset) != bool(stamp)):
        raise ProtocolError('INVALID_PARAMS', '模型或动作的格式、版本或分块位置不正确。')
    with path.open('rb') as stream:
        info = os.fstat(stream.fileno())
        if expected and not os.path.samestat(info, expected):
            raise ProtocolError('SCENE_CHANGED', '文件已被替换，请重新打开。')
        version = _stamp(info)
        if not 0 < info.st_size <= _LIMITS[ext] * 1024**2:
            raise ProtocolError('SCENE_LIMIT', f'仅支持非空且不超过 {_LIMITS[ext]} MiB 的 {ext} 文件。')
        if offset >= info.st_size or (offset and stamp != version):
            raise ProtocolError('SCENE_CHANGED', '文件已更新，请重新打开模型或动作。')
        header = stream.read(65536)
        _check_format(ext, header)
        if not offset and ext == '.fbx' and header.startswith(FBX_SIGNATURE):
            check_arrays(stream, info.st_size, struct.unpack_from('<I', header, len(FBX_SIGNATURE))[0])
        stream.seek(offset)
        length = min(_CHUNK, info.st_size - offset)
        chunk = stream.read(length)
        if len(chunk) != length or _stamp(os.fstat(stream.fileno())) != version:
            raise ProtocolError('SCENE_CHANGED', '读取时文件发生变化，请重新打开。')
        return {'size': info.st_size, 'stamp': version, 'data': base64.b64encode(chunk).decode('ascii')}
