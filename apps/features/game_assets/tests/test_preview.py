import base64
import io
import random
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from apps.features.game_assets.backend import preview as viewer
from opendesk_worker.protocol import ProtocolError, success_response, write_response


class PreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _asset(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_textures_and_flat_psd_are_read_only(self):
        for suffix in ('TGA', 'dds', 'png', 'psd'):
            with self.subTest(suffix=suffix):
                path = self.root / ('image.' + suffix)
                if suffix == 'psd':
                    # Single flattened 2x1 RGB composite, no metadata or layers.
                    header = struct.pack('>4sH6xHIIHH', b'8BPS', 1, 3, 1, 2, 8, 3)
                    path.write_bytes(header + bytes(14) + bytes([255, 100, 110, 120, 200, 10]))
                else:
                    Image.new('RGBA', (2, 1), (150, 120, 20, 64)).save(path)
                original = path.read_bytes()
                result = viewer.preview(path)
                self.assertEqual(result['kind'], 'image', result['message'])
                self.assertEqual(result['facts']['原始尺寸'], '2 × 1')
                for url in (result['dataUrl'], viewer.thumbnail(path)):
                    self.assertTrue(url.startswith('data:image/webp;base64,'))
                    with Image.open(io.BytesIO(base64.b64decode(url.split(',')[1]))) as decoded:
                        self.assertEqual(decoded.size, (2, 1))
                        if suffix == 'png':
                            self.assertEqual(decoded.getpixel((0, 0))[3], 64)
                self.assertEqual(path.read_bytes(), original)

    def test_noisy_images_are_resized_to_fit_transport(self):
        path = self.root / 'noise.png'
        rgba = random.Random(42).randbytes(1280 * 1280 * 4)
        Image.frombytes('RGBA', (1280, 1280), rgba).save(path)
        result = viewer.preview(path)
        self.assertEqual(result['kind'], 'image')
        write_response(io.BytesIO(), success_response('image', result))
        self.assertLessEqual(len(viewer.thumbnail(path)), 32 * 1024)

    def test_unsafe_images_are_skipped(self):
        path = self.root / 'large.png'
        Image.new('RGB', (20, 20)).save(path)
        with patch.object(viewer, 'MAX_PIXELS', 100):
            self.assertEqual(viewer.preview(path)['kind'], 'none')
            with self.assertRaises(ProtocolError):
                viewer.thumbnail(path)
        path.write_bytes(b'%!PS-Adobe-3.0 EPSF-3.0')
        self.assertEqual(viewer.preview(path)['kind'], 'none')
        with self.assertRaises(ProtocolError):
            viewer.thumbnail(path)

    def test_unity_yaml_summary_and_encodings(self):
        source = '%YAML 1.1\n--- !u!74 &1\nAnimationClip:\n  m_Name: 挥手\n  m_SampleRate: 30\n  m_LoopTime: 1'
        for encoding in ('utf-8-sig', 'utf-16', 'gb18030'):
            with self.subTest(encoding=encoding):
                result = viewer.preview(self._asset('hello.anim', source.encode(encoding)))
                self.assertEqual(result['text'], source)
                self.assertEqual(result['facts']['名称'], '挥手')
                self.assertEqual(result['facts']['采样率'], '30')
                self.assertEqual(result['facts']['首个对象'], 'AnimationClip')
        source = b'--- !u!1 &1\nGameObject:\n--- !u!4 &2\nTransform:\n'
        self.assertEqual(viewer.preview(self._asset('item.prefab', source))['facts']['对象数'], '2')

    def test_text_truncation_skips_incomplete_character(self):
        data = b'X' * (viewer.MAX_TEXT_BYTES - 1) + '测试'.encode()
        result = viewer.preview(self._asset('names.csv', data))
        self.assertEqual(len(result['text']), viewer.MAX_TEXT_BYTES - 1)
        self.assertIn('96 KiB', result['message'])

    def test_scripts_sensitive_text_and_binaries_are_hidden(self):
        for name, source in [('auth.json', 'example'), ('unit.txt', 'api_key=example'),
                             ('data.xml', '<password>example</password>'), ('data.asset', 'abc\0example'),
                             ('read.cs', 'example'), ('asset.svg', '<script>example</script>')]:
            path = self._asset(name, source.encode())
            result = viewer.preview(path)
            self.assertEqual(result['kind'], 'none')
            self.assertNotIn('example', str(result))
            with self.assertRaises(ProtocolError):
                viewer.media_chunk(path, 'guess', 0)

    def test_media_reconstructs_and_rejects_modified_files(self):
        path = self.root / 'silent.wav'
        with wave.open(str(path), 'wb') as handle:
            handle.setparams((1, 1, 8000, 0, 'NONE', 'not compressed'))
            handle.writeframes(bytes([128]) * viewer.CHUNK_BYTES)
        result = viewer.preview(path)
        self.assertEqual(result['kind'], 'audio')
        stamp = result['stamp']
        first = viewer.media_chunk(path, stamp, 0)
        write_response(io.BytesIO(), success_response('chunk', first))
        second = viewer.media_chunk(path, stamp, first['next'])
        self.assertEqual(second['next'], result['size'])
        self.assertEqual(base64.b64decode(first['data']) + base64.b64decode(second['data']), path.read_bytes())
        for offset in (-1, False, result['size'], 3.5):
            with self.assertRaises(ProtocolError):
                viewer.media_chunk(path, stamp, offset)
        path.write_bytes(path.read_bytes() + b'x')
        with self.assertRaises(ProtocolError) as error:
            viewer.media_chunk(path, stamp, 0)
        self.assertEqual(error.exception.code, 'MEDIA_CHANGED')

    def test_video_signature_and_limits(self):
        path = self._asset('intro.mp4', b'\x00\x00\x00\x18ftypisom')
        result = viewer.preview(path)
        self.assertEqual(result['kind'], 'video')
        self.assertEqual(result['mime'], 'video/mp4')
        with patch.object(viewer, 'MAX_MEDIA_BYTES', 10):
            self.assertEqual(viewer.preview(path)['kind'], 'none')
            with self.assertRaises(ProtocolError):
                viewer.media_chunk(path, result['stamp'], 0)
        path.write_bytes(b'not a media file')
        self.assertEqual(viewer.preview(path)['kind'], 'none')
        with self.assertRaises(ProtocolError):
            viewer.media_chunk(path, result['stamp'], 0)


if __name__ == '__main__':
    unittest.main()
