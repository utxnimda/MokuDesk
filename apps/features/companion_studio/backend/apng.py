"""Lossless APNG writer for full-canvas RGBA frames, including 4096 px masters."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from io import RawIOBase
from pathlib import Path
import struct
import zlib

from PIL import Image


def _chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body))


class _FrameSink(RawIOBase):
    """Forward Pillow's compressed PNG chunks without buffering a whole encoded frame."""

    def __init__(self, header: bytes, emit: Callable[[bytes], None]):
        self.header = header
        self.emit = emit
        self.pending = bytearray()
        self.has_pixels = False
        self.ended = False

    def writable(self) -> bool:
        return True

    def write(self, data: bytes) -> int:
        # PNG chunk boundaries need not coincide with calls to write().
        buf = self.pending
        buf.extend(data)
        if self.header:
            if len(buf) < len(self.header):
                return len(data)
            if not buf.startswith(self.header):
                raise ValueError('Unexpected PNG header for RGBA frame')
            del buf[:len(self.header)]
            self.header = b''
        while len(buf) >= 12:
            length, kind = struct.unpack_from('>I4s', buf)
            if len(buf) < length + 12:
                break
            if kind == b'IDAT':
                self.emit(bytes(buf[8:8 + length]))
                self.has_pixels = True
            elif kind == b'IEND':
                self.ended = True
            del buf[:length + 12]
        return len(data)


def write_apng(
    output: Path, frames: Iterable[Image.Image], *, size: int, durations: list[int], max_bytes: int,
) -> None:
    """Stream an infinite APNG into a caller-owned temporary path. Delays are in ms."""
    if type(size) is not int or not 1 <= size <= 4096:
        raise ValueError('Expected a canvas size between 1 and 4096')
    if not durations or any(type(ms) is not int or not 1 <= ms <= 65535 for ms in durations):
        raise ValueError('Expected frame durations in whole milliseconds (1–65535)')
    if type(max_bytes) is not int or max_bytes < 0:
        raise ValueError('Expected a non-negative byte limit')

    header = b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0))
    sequence = 0
    source = iter(frames)
    with output.open('wb') as stream:
        def write(data: bytes) -> None:
            if stream.tell() + len(data) > max_bytes:
                raise OverflowError('APNG exceeds the output byte limit')
            stream.write(data)

        def emit(data: bytes) -> None:
            nonlocal sequence
            if sequence == 1:  # First frame uses ordinary IDAT, without a sequence number.
                write(_chunk(b'IDAT', data))
            else:
                write(_chunk(b'fdAT', struct.pack('>I', sequence) + data))
                sequence += 1

        write(header)
        write(_chunk(b'acTL', struct.pack('>II', len(durations), 0)))
        for index, ms in enumerate(durations):
            frame = next(source, None)
            if not isinstance(frame, Image.Image) or frame.mode != 'RGBA' or frame.size != (size, size):
                raise ValueError(f'Expected a {size}x{size} RGBA image at frame {index}')
            # Full-frame SOURCE, then clear the canvas. Never merge repeated holds.
            write(_chunk(b'fcTL', struct.pack('>IIIIIHHBB', sequence, size, size, 0, 0, ms, 1000, 1, 0)))
            sequence += 1
            with _FrameSink(header, emit) as sink:
                frame.save(sink, format='PNG', compress_level=3, icc_profile=None, transparency=None)
                if not sink.has_pixels or not sink.ended or sink.pending:
                    raise OSError(f'Incomplete PNG at frame {index}')
            del frame  # Release this canvas before asking the producer to allocate another.
        for _ in source:
            raise ValueError('More frames than frame durations')
        write(_chunk(b'IEND', b''))
