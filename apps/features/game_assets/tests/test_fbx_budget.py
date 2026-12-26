import base64
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from opendesk_worker.protocol import ProtocolError

from apps.features.game_assets.backend import fbx_budget, scene_input
from apps.features.game_assets.backend.mesh import FBX_SIGNATURE


def binary(*props, version=7400):
    """Minimal nested FBX with the appropriate offset width and terminators."""
    head = struct.Struct('<QQQB' if version >= 7500 else '<IIIB')
    data = bytearray(FBX_SIGNATURE + struct.pack('<I', version))
    start = len(data)
    data.extend(bytes(head.size) + b'Objects')
    values = b''.join(props)
    end = len(data) + head.size + len(b'Vertices') + len(values)
    data.extend(head.pack(end, len(props), len(values), len(b'Vertices')))
    data.extend(b'Vertices' + values + bytes(head.size))
    head.pack_into(data, start, len(data), 0, 0, len(b'Objects'))
    data.extend(bytes(head.size + 160))
    return bytes(data)


def vector(tag, count, payload, encoding=1):
    return struct.pack('<cIII', tag, count, encoding, len(payload)) + payload


class BinaryBudgetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / 'preview.fbx'

    def load(self, data):
        self.file.write_bytes(data)
        return scene_input.scene_chunk(self.file, '', 0)

    def reject(self, data, code='SCENE_FORMAT'):
        with self.assertRaises(ProtocolError) as err:
            self.load(data)
        self.assertEqual(err.exception.code, code)

    def test_legacy_and_wide_offsets_with_many_small_zlib_windows(self):
        values = struct.pack('<9d', 0, 0, 0, 1, 0, 0, 0, 1, 0)
        for version in (7100, 7400, 7500, 7700):
            with self.subTest(version=version), patch.object(fbx_budget, '_BLOCK', 7):
                data = binary(vector(b'd', 9, zlib.compress(values)), version=version)
                self.assertEqual(base64.b64decode(self.load(data)['data']), data)

    def test_uncompressed_and_compressed_counts_share_one_budget(self):
        first = vector(b'f', 3, struct.pack('<3f', 1, 2, 3), encoding=0)
        second = vector(b'i', 3, zlib.compress(struct.pack('<3i', 0, 1, -3)))
        with patch.object(fbx_budget, '_MAX_BYTES', 24):
            self.load(binary(first, second))
            self.reject(binary(first, second, first), 'SCENE_LIMIT')
        with patch.object(fbx_budget, '_MAX_ELEMENTS', 5):
            self.reject(binary(first, second), 'SCENE_LIMIT')
        self.reject(binary(vector(b'd', 2**32 - 1, b'')), 'SCENE_LIMIT')

    def test_actual_decoded_length_and_zlib_framing_must_match(self):
        encoded = zlib.compress(bytes(128 * 1024))
        self.load(binary(vector(b'f', 32768, encoded)))
        for count, payload in (
            (2, encoded), (32769, encoded), (32768, encoded[:-1]),
            (32768, encoded + encoded), (32768, b'invalid'),
        ):
            with self.subTest(count=count, length=len(payload)):
                self.reject(binary(vector(b'f', count, payload)))
        self.reject(binary(vector(b'i', 2, bytes(8), encoding=3)))

    def test_preflight_covers_later_records_and_rejects_invalid_boundaries(self):
        blob = struct.pack('<cI', b'R', 800000) + bytes(800000)
        self.reject(binary(blob, vector(b'i', 2, zlib.compress(bytes(12)))))
        truncated = binary(vector(b'b', 5, b'12345', encoding=0))[:60]
        self.reject(truncated)
        self.reject(binary(b'S\xff\xff\xff\xff'))
        self.reject(binary(b'I' + bytes(4)) + bytes(64))
        with patch.object(fbx_budget, '_MAX_NODES', 1):
            self.reject(binary(blob), 'SCENE_LIMIT')
        with patch.object(fbx_budget, 'monotonic', side_effect=[0, 6]):
            self.reject(binary(blob), 'SCENE_LIMIT')
