"""Check only binary FBX record sizes and array streams before the renderer sees them."""
from __future__ import annotations

import struct
from time import monotonic
from typing import BinaryIO
import zlib

from opendesk_worker.protocol import ProtocolError

_SCALARS = {b'C': 1, b'Y': 2, b'I': 4, b'L': 8, b'F': 4, b'D': 8}
_ARRAYS = {b'b': 1, b'c': 1, b'i': 4, b'l': 8, b'f': 4, b'd': 8}
_MAX_BYTES = 128 * 1024**2
_MAX_ELEMENTS = 24 * 1024**2  # The renderer also creates JS arrays, including for one-byte values.
_MAX_NODES = 200_000
_BLOCK = 64 * 1024


def _check_time(deadline: float):
    if monotonic() >= deadline:
        raise ProtocolError('SCENE_LIMIT', 'FBX 数据检查超时，请使用简化版本。')


def _check_zlib(stream: BinaryIO, length: int, expected: int, deadline: float):
    # Bound both input and output per call. Never allocate the declared array
    # or use flush(), which could expand a malformed stream without a limit.
    decoder = zlib.decompressobj()
    while length:
        data = stream.read(min(_BLOCK, length))
        if not data:
            raise ValueError
        length -= len(data)
        while data:
            _check_time(deadline)
            expected -= len(decoder.decompress(data, min(_BLOCK, expected + 1)))
            if expected < 0 or decoder.unused_data:
                raise ValueError
            data = decoder.unconsumed_tail
    if not decoder.eof or expected:
        raise ValueError


def check_arrays(stream: BinaryIO, size: int, version: int) -> None:
    """Iterate headers without loading the tree. FBX 7.5 switched to 64-bit offsets."""
    header = struct.Struct('<QQQB' if version >= 7500 else '<IIIB')
    deadline = monotonic() + 3.5
    nodes = properties = elements = total = 0
    ends = [size]
    stream.seek(27)
    try:
        while ends:
            if stream.tell() == ends[-1]:
                ends.pop()
                continue
            _check_time(deadline)
            end, count, prop_size, name_size = header.unpack(stream.read(header.size))
            if not end:
                # A root null record is followed only by the 160-byte footer and
                # alignment padding. A child null record ends its parent's block.
                remaining = ends[-1] - stream.tell()
                if count or prop_size or name_size or not 0 <= remaining <= (176 if len(ends) == 1 else 0):
                    raise ValueError
                ends.pop()
                continue
            nodes += 1
            properties += count
            if nodes > _MAX_NODES or properties > 1_000_000 or len(ends) > 96:
                raise ProtocolError('SCENE_LIMIT', 'FBX 节点、属性或层级过多，请使用简化版本。')
            prop_end = stream.tell() + name_size + prop_size
            if prop_end > end or end > ends[-1]:
                raise ValueError
            stream.seek(name_size, 1)
            for i in range(count):
                if not i % 1024:
                    _check_time(deadline)
                tag = stream.read(1)
                if tag in _SCALARS:
                    length = _SCALARS[tag]
                elif tag in (b'R', b'S'):
                    length, = struct.unpack('<I', stream.read(4))
                elif tag in _ARRAYS:
                    n, encoding, length = struct.unpack('<III', stream.read(12))
                    expanded = n * _ARRAYS[tag]
                    elements += n
                    total += expanded
                    if total > _MAX_BYTES or elements > _MAX_ELEMENTS:
                        raise ProtocolError('SCENE_LIMIT', 'FBX 数组超过 128 MiB 或元素过多，请使用简化版本。')
                    if encoding == 1:
                        if stream.tell() + length > prop_end:
                            raise ValueError
                        _check_zlib(stream, length, expanded, deadline)
                        continue
                    if encoding != 0:
                        raise ValueError
                    length = expanded  # Uncompressed arrays are read by element count.
                else:
                    raise ValueError
                if stream.tell() + length > prop_end:
                    raise ValueError
                stream.seek(length, 1)
            if stream.tell() != prop_end:
                raise ValueError
            ends.append(end)
    except (ValueError, struct.error, zlib.error) as error:
        raise ProtocolError('SCENE_FORMAT', 'FBX 结构或数组数据不完整，请检查文件或重新导出。') from error
