import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from apps.features.game_assets.backend.mesh import FBX_SIGNATURE, MAX_LINES, mesh_preview


def fbx(version, objects, connections=()):
    data = bytearray(FBX_SIGNATURE + struct.pack('<I', version))
    header = struct.Struct('<QQQB' if version >= 7500 else '<IIIB')
    null = bytes(header.size)

    def node(name, props=b'', children=()):
        start = len(data)
        data.extend(null + name + props)
        for entry in children:
            node(*entry)
        if children:
            data.extend(null)
        header.pack_into(data, start, len(data), int(bool(props)), len(props), len(name))

    node(b'Objects', children=objects)
    node(b'Connections', children=connections)
    return data + null


def numbers(tag, values, compressed=False, count=None):
    payload = struct.pack(f'<{len(values)}{tag}', *values)
    if compressed:
        payload = zlib.compress(payload)
    return struct.pack('<cIII', tag.encode(), count or len(values), compressed, len(payload)) + payload


def geometry(vertices):
    return (b'Geometry', b'', [
        (b'Vertices', vertices),
        (b'PolygonVertexIndex', numbers('i', [0, 1, ~2])),
    ])


def bone(key, vector):
    prop = b'S\x0f\0\0\0Lcl Translation' + b''.join(struct.pack('<cd', b'D', v) for v in vector)
    return b'Model', struct.pack('<cq', b'L', key) + b'S\x08\0\0\0LimbNode', [
        (b'Properties70', b'', [(b'P', prop)])
    ]


def link(child, parent):
    return b'C', b'S\x02\0\0\0OO' + struct.pack('<cqcq', b'L', child, b'L', parent)


class MeshTests(unittest.TestCase):
    def load(self, data, suffix='.fbx'):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / ('test' + suffix)
            path.write_bytes(data)
            result = mesh_preview(path)
            self.assertLess(len(json.dumps(result, allow_nan=False)), 2 * 1024 * 1024)
            self.assertEqual(path.read_bytes(), data)
            return result

    def test_obj_face_indices_and_closing_edge(self):
        obj = b'mtllib missing.mtl\nv 0 0 0\nv 0 1 0\nv 0 0 2\nf 1/1/1 2//2 -1 # test'
        result = self.load(obj, '.OBJ')
        self.assertEqual(result['lines'], [0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 2, 0, 0, 2, 0, 0, 0])

    def test_obj_rejects_invalid_indices_nonfinite_and_large_lines(self):
        for data in (b'v 1 2 3\nf 1 2 3', b'v nan 1 2\nf 1 1 1', b'v 1 2 3\nf 0 1 1', b'x' * 65537):
            result = self.load(data, '.obj')
            self.assertFalse(result['lines'])
            self.assertTrue(result['message'])

    def test_obj_samples_large_mesh(self):
        result = self.load(b'v 1 2 3\nv 4 5 6\nv 7 8 9\n' + b'f 1 2 3\n' * 12000, '.obj')
        self.assertTrue(0 < len(result['lines']) <= 6 * MAX_LINES)
        self.assertEqual(result['facts']['多边形'], '12,000')

    def test_fbx_header_width_and_compressed_arrays(self):
        for version, tag in ((7400, 'd'), (7500, 'f')):
            mesh = geometry(numbers(tag, [0, 0, 0, 1, 0, 0, 0, 2, 0], compressed=True))
            result = self.load(fbx(version, [mesh, (b'AnimationStack',), (b'AnimationCurve',)]))
            self.assertEqual(result['lines'][-6:], [0, 2, 0, 0, 0, 0])
            self.assertEqual(result['facts']['动画栈'], '1')
            self.assertEqual(result['facts']['动画曲线'], '1')

    def test_fbx_bones_skip_collection_links_and_reject_cycles(self):
        models = [bone(1, (0, 0, 0)), bone(2, (1, 2, 3))]
        result = self.load(fbx(7400, models, [link(2, 1), link(2, 99)]))
        self.assertEqual(result['lines'], [1, 2, 3, 0, 0, 0])
        self.assertEqual(result['facts']['骨骼节点'], '2')
        result = self.load(fbx(7400, models, [link(2, 1), link(1, 2)]))
        self.assertFalse(result['lines'])
        self.assertIn('循环', result['message'])

    def test_fbx_invalid_offsets_and_decompression_overflow(self):
        compressed = geometry(numbers('d', [1] * 50000, compressed=True, count=9))
        for data in (b'ASCII', FBX_SIGNATURE, fbx(7400, [compressed]), fbx(7500, [compressed])[:70]):
            result = self.load(data)
            self.assertFalse(result['lines'])
            self.assertTrue(result['message'])
