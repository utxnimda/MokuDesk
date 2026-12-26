"""Scene format, file identity and JSONL transport regressions."""
import base64
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from opendesk_worker.protocol import MAX_RESPONSE_BYTES, ProtocolError

from apps.features.game_assets.backend import catalog, library, scene_input, service
from apps.features.game_assets.backend.mesh import FBX_SIGNATURE


BLOCK = 768 * 1024
OBJ = b'# triangle\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
CLIP = b'%YAML 1.1\n--- !u!74 &7400000\nAnimationClip:\n  m_Name: Jump\n'


def fbx_header(size):
    """A single binary FBX record holding a raw payload, null record and footer."""
    name = b'UserData'
    end = size - 13 - 160
    prop_bytes = end - 27 - 13 - len(name)
    return (FBX_SIGNATURE + struct.pack('<I', 7400)
            + struct.pack('<IIIB', end, 1, prop_bytes, len(name))
            + name + struct.pack('<cI', b'R', prop_bytes - 5))


def fbx_blob(size, fill=b'\0'):
    return fbx_header(size).ljust(size - 173, fill) + bytes(173)


FBX = fbx_blob(256)


class SceneInputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'source'
        self.root.mkdir()
        self.data = Path(temp.name) / 'module'
        with patch.object(library, 'discover', return_value=[]):
            self.api = service.Assets(self.data)
        self.key = self.api.call('add', {'path': str(self.root)})['id']

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def reject(self, code, *args):
        with self.assertRaises(ProtocolError) as error:
            scene_input.scene_chunk(*args)
        self.assertEqual(error.exception.code, code)

    def test_recognizes_supported_signatures_and_rejects_disguised_files(self):
        for name, payload in (
            ('Rig.FBX', FBX), ('Run.fbx', b'FBXHeaderExtension: {\n FBXVersion: 7500\n}\n'),
            ('Mesh.OBJ', OBJ), ('Jump.anim', CLIP),
            ('Mesh.psk', b'ACTRHEAD' + bytes(24)), ('Idle.PSA', b'ANIMHEAD' + bytes(24)),
        ):
            with self.subTest(name=name):
                result = scene_input.scene_chunk(self.write(name, payload), '', 0)
                self.assertEqual(base64.b64decode(result['data'], validate=True), payload)
                self.assertEqual(result['size'], len(payload))
                self.assertTrue(result['stamp'])
        for name, payload in (
            ('Rig.fbx', b'FBXHeaderExtension: { FBXVersion: 6100 }'),
            ('Rig.fbx', b'FBXHeaderExtension: { FBXVersion: 7500 }\x00'),
            ('Rig.fbx', FBX_SIGNATURE + struct.pack('<I', 8000) + bytes(12)),
            ('Rig.fbx', FBX_SIGNATURE), ('Rig.fbx', OBJ),
            ('Mesh.obj', b'# v 0 0 0\n'), ('Mesh.obj', OBJ + b'\x00'), ('Mesh.obj', b'\n' * 8192),
            ('Jump.anim', CLIP.replace(b'AnimationClip', b'GameObject')),
            ('Jump.anim', CLIP.replace(b'!u!74', b'!u!740')),
            ('Jump.anim', CLIP.replace(b'!u!74', b'!u!1')), ('Jump.anim', CLIP + b'\0'),
            ('Mesh.psk', b'ANIMHEAD' + bytes(24)), ('Clip.psa', b'ANIMHEAD'),
        ):
            with self.subTest(name=name, payload=payload[:80]):
                self.reject('SCENE_FORMAT', self.write(name, payload), '', 0)
        self.reject('INVALID_PARAMS', self.write('Rig.txt', FBX), '', 0)

    def test_exact_limits_empty_and_oversized_files(self):
        for name, header, mib in [('a.fbx', FBX, 64), ('a.obj', OBJ, 24), ('a.anim', CLIP, 16)]:
            with self.subTest(name=name):
                source = self.write(name, b'')
                self.reject('SCENE_LIMIT', source, '', 0)
                size = mib * 1024**2
                with source.open('wb') as handle:
                    if name.endswith('.fbx'):
                        handle.write(fbx_header(size))
                        handle.truncate(size)
                    else:
                        handle.write(header.ljust(1024**2, b' '))
                        padding = b' ' * 1024**2
                        for _ in range(mib - 1):
                            handle.write(padding)
                first = scene_input.scene_chunk(source, '', 0)
                self.assertEqual(first['size'], size)
                with source.open('ab') as handle:
                    handle.write(b'x')
                self.reject('SCENE_LIMIT', source, '', 0)

    def test_chunk_order_stamp_and_range_validation(self):
        raw = fbx_blob(2 * BLOCK + 3, b'\x01')
        source = self.write('robot.fbx', raw)
        first = scene_input.scene_chunk(source, '', 0)
        stamp = first['stamp']
        for version, offset in (
            ('', -1), ('', False), ('', 0.0), (None, 0), (1, 0), (stamp, 0),
            ('', BLOCK), (stamp, BLOCK + 1), (stamp, 1), (stamp, '1'), (stamp, -BLOCK),
        ):
            with self.subTest(offset=offset, version=version):
                self.reject('INVALID_PARAMS', source, version, offset)
        self.reject('SCENE_CHANGED', source, 'wrong', BLOCK)
        self.reject('SCENE_CHANGED', source, stamp, 3 * BLOCK)
        with patch.object(scene_input, 'check_arrays', side_effect=AssertionError('duplicate preflight')):
            packets = [first] + [scene_input.scene_chunk(source, stamp, n * BLOCK) for n in (1, 2)]
        self.assertEqual({p['stamp'] for p in packets}, {stamp})
        self.assertEqual({p['size'] for p in packets}, {len(raw)})
        chunks = [base64.b64decode(packet['data'], validate=True) for packet in packets]
        self.assertEqual(list(map(len, chunks)), [BLOCK, BLOCK, 3])
        self.assertEqual(b''.join(chunks), raw)

    def test_replacements_same_size_and_timestamp_and_changes_during_read(self):
        source = self.write('actor.fbx', fbx_blob(BLOCK + 8))
        stamp = scene_input.scene_chunk(source, '', 0)['stamp']
        first = source.stat()
        updated = self.write('other.fbx', fbx_blob(BLOCK + 8, b'z'))
        os.utime(updated, ns=(first.st_atime_ns, first.st_mtime_ns))
        updated.replace(source)
        self.reject('SCENE_CHANGED', source, stamp, BLOCK)
        changed = self.write('altered.fbx', FBX).stat()
        with patch.object(scene_input.os, 'fstat', side_effect=[source.stat(), changed]):
            self.reject('SCENE_CHANGED', source, '', 0)

    def test_service_checks_open_handle_against_validated_identity(self):
        source = self.write('Actor.fbx', FBX)
        replacement = self.write('Other.fbx', FBX)

        def replace_after_check(path, *, folder):
            info = catalog.checked(path, folder=folder)
            replacement.replace(path)
            return info

        with patch.object(service, 'checked', replace_after_check), self.assertRaises(ProtocolError) as error:
            self.api.call('scene.chunk', dict(root=self.key, path=source.name, stamp='', offset=0))
        self.assertEqual(error.exception.code, 'SCENE_CHANGED')

    def test_links_are_rechecked_for_each_rpc_operation(self):
        path = self.write('Actor.FBX', fbx_blob(BLOCK + 1))
        args = dict(root=self.key, path=path.name)
        first = self.api.call('scene.chunk', dict(**args, stamp='', offset=0))
        with patch.object(catalog, 'is_link', return_value=True):
            for op, params in [('scene.files', args),
                               ('scene.chunk', dict(**args, stamp=first['stamp'], offset=BLOCK))]:
                with self.subTest(op=op), self.assertRaises(ProtocolError) as error:
                    self.api.call(op, params)
                self.assertEqual(error.exception.code, 'BLOCKED_PATH')

    def test_scene_methods_roundtrip_over_worker_stdio(self):
        """Exercise registration, correlation, root checks and the real JSONL writer."""
        model = self.write('角色@Skin.FBX', fbx_blob(BLOCK + 4))
        motion = self.write('角色@Jump.FBX', FBX)
        self.write('Other.txt', OBJ)
        args = dict(root=self.key, path=model.name)
        stamp = scene_input.scene_chunk(model, '', 0)['stamp']
        chunk = dict(**args, stamp='', offset=0)
        requests = [
            ('gameassets.scene.files', args),
            ('gameassets.scene.chunk', chunk),
            ('gameassets.scene.chunk', dict(**args, stamp=stamp, offset=BLOCK)),
            ('gameassets.scene.files', dict(args, root='missing')),
            ('gameassets.scene.chunk', dict(chunk, path='../model.fbx')),
            ('gameassets.scene.files', dict(args, path='Other.txt')),
            ('gameassets.scene.chunk', dict(chunk, path='Other.txt')),
            ('gameassets.scene.files', dict(args, extra=True)),
            ('gameassets.scene.chunk', args),
            ('gameassets.scene.chunk', dict(chunk, path='Missing.fbx')),
            ('runtime.shutdown', {}),
        ]
        frames = [json.dumps(dict(protocolVersion=1, id=str(i), method=method, params=params))
                  for i, (method, params) in enumerate(requests)]
        repo = Path(__file__).resolve().parents[4]
        env = dict(os.environ, OPENDESK_MODULE_DATA_DIR=str(self.data),
                   PYTHONPATH=str(repo / 'apps/framework/worker'))
        script = ('from opendesk_worker.__main__ import main; '
                  'from apps.features.game_assets.backend.service import register; '
                  'raise SystemExit(main(register))')
        result = subprocess.run(
            [sys.executable, '-B', '-c', script], cwd=repo, env=env, timeout=15,
            input=('\n'.join(frames) + '\n').encode(), capture_output=True, check=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), len(requests))
        self.assertLessEqual(max(map(len, lines)), MAX_RESPONSE_BYTES)
        replies = [json.loads(line) for line in lines]
        self.assertEqual([r['id'] for r in replies], [str(i) for i in range(len(requests))])
        self.assertEqual(replies[0]['result']['models'], [model.name])
        self.assertEqual(replies[0]['result']['motions'], [motion.name])
        self.assertEqual(replies[1]['result']['stamp'], stamp)
        self.assertEqual(b''.join(base64.b64decode(r['result']['data'], validate=True)
                                  for r in replies[1:3]), model.read_bytes())
        self.assertEqual([r['error']['code'] for r in replies[3:-1]],
                         ['UNKNOWN_ROOT', 'INVALID_PATH', 'INVALID_PARAMS', 'INVALID_PARAMS',
                          'INVALID_PARAMS', 'INVALID_PARAMS', 'RESOURCE_IO'])
        self.assertEqual(replies[-1]['result'], {'status': 'stopping'})
