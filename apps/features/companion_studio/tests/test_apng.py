"""Round-trip, memory and output-limit checks for the streaming APNG encoder."""
from __future__ import annotations

from pathlib import Path
import random
import struct
import tempfile
import unittest
import weakref
import zlib

from PIL import Image

from apps.features.companion_studio.backend.apng import write_apng


class ApngTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'frame.tmp'

    def test_preserves_full_rgba_repeated_holds_and_variable_durations(self):
        first = Image.new('RGBA', (8, 8), (45, 132, 255, 128))
        last = Image.new('RGBA', (8, 8), (0, 0, 0, 0))
        last.putpixel((7, 6), (230, 66, 90, 1))
        frames = [first, first, last]
        durations = [83, 84, 125]
        write_apng(self.path, iter(frames), size=8, durations=durations, max_bytes=4096)
        with Image.open(self.path) as decoded:
            self.assertEqual(decoded.n_frames, 3)
            self.assertEqual(decoded.info['loop'], 0)
            for index, frame in enumerate(frames):
                decoded.seek(index)
                self.assertEqual(decoded.mode, 'RGBA')
                self.assertEqual(decoded.info['duration'], durations[index])
                self.assertEqual(decoded.info['disposal'], 1)
                self.assertEqual(decoded.info['blend'], 0)
                self.assertEqual(decoded.dispose_extent, (0, 0, 8, 8))
                self.assertEqual(decoded.tobytes(), frame.tobytes())

    def test_single_4096_frame_uses_the_same_stream_format(self):
        write_apng(self.path, [Image.new('RGBA', (4096, 4096))], size=4096,
                   durations=[100], max_bytes=1024 * 1024)
        with Image.open(self.path) as decoded:
            self.assertEqual(decoded.size, (4096, 4096))
            self.assertEqual(decoded.n_frames, 1)
            self.assertEqual(decoded.info['loop'], 0)
            self.assertEqual(decoded.info['duration'], 100)

    def test_multichunk_sequences_and_checksums(self):
        frame = Image.frombytes('RGBA', (256, 256), random.Random(5).randbytes(256 * 256 * 4))
        write_apng(self.path, [frame, frame], size=256, durations=[41, 42], max_bytes=1024 * 1024)
        with self.path.open('rb') as stream:
            stream.read(8)
            kinds = []
            sequence = 0
            while prefix := stream.read(8):
                size, kind = struct.unpack('>I4s', prefix)
                data = stream.read(size)
                kinds.append(kind)
                self.assertEqual(stream.read(4), struct.pack('>I', zlib.crc32(kind + data)))
                if kind in (b'fcTL', b'fdAT'):
                    self.assertEqual(struct.unpack_from('>I', data)[0], sequence)
                    sequence += 1
            self.assertGreater(kinds.count(b'IDAT'), 1)
            self.assertGreater(kinds.count(b'fdAT'), 1)
            self.assertEqual(kinds[-1], b'IEND')
        with Image.open(self.path) as decoded:
            decoded.seek(1)
            self.assertEqual(decoded.tobytes(), frame.tobytes())

    def test_previous_canvas_released_before_next_is_requested(self):
        def produce():
            for _ in range(60):
                canvas = Image.new('RGBA', (16, 16))
                previous = weakref.ref(canvas)
                yield canvas
                del canvas
                self.assertIsNone(previous())

        write_apng(self.path, produce(), size=16, durations=[50] * 60, max_bytes=16384)

    def test_exact_byte_limit_includes_iend_and_stops_generation_early(self):
        frame = Image.new('RGBA', (32, 32))
        write_apng(self.path, [frame], size=32, durations=[80], max_bytes=1024)
        length = self.path.stat().st_size
        write_apng(self.path, [frame], size=32, durations=[80], max_bytes=length)
        with self.assertRaises(OverflowError):
            write_apng(self.path, [frame], size=32, durations=[80], max_bytes=length - 1)
        self.assertLess(self.path.stat().st_size, length)

        def produce():
            yield frame
            self.fail('Read another frame after exceeding the limit')

        with self.assertRaises(OverflowError):
            write_apng(self.path, produce(), size=32, durations=[80, 80], max_bytes=length - 13)
        self.assertLessEqual(self.path.stat().st_size, length - 13)

    def test_rejects_invalid_frames_and_timing(self):
        frame = Image.new('RGBA', (16, 16))
        for frames, durations in (
            ([], []), ([], [80]), ([frame, frame], [80]), ([frame], [80, 80]),
            ([Image.new('RGB', (16, 16))], [80]), ([Image.new('RGBA', (16, 17))], [80]),
            ([frame], [0]), ([frame], [-1]), ([frame], [83.5]), ([frame], [65536]),
        ):
            with self.subTest(durations=durations, frames=len(frames)):
                with self.assertRaises(ValueError):
                    write_apng(self.path, frames, size=16, durations=durations, max_bytes=1024)
