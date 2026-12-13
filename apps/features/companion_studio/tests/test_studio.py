"""Tests for Companion Studio imaging, matting, APNG encoding, providers, chunked uploads, and export."""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from opendesk_worker.ai import ApiConnection
from opendesk_worker.ai_errors import AiError

from apps.features.companion_studio.backend import providers
from apps.features.companion_studio.backend.imaging import (
    ImagingError,
    align_and_encode_apng,
    detect_ffmpeg,
    extract_video_frames,
    matte_frame,
    slice_sprite_sheet,
)
from apps.features.companion_studio.backend.providers import FreeProviderStore
from apps.features.companion_studio.backend.service import CompanionStudioService


class FakeVault:
    def __init__(self):
        self.data: dict[str, str] = {}

    def save(self, ref: str, value: str) -> None:
        self.data[ref] = value

    def load(self, ref: str) -> str:
        return self.data[ref]

    def has(self, ref: str | None) -> bool:
        return bool(ref and ref in self.data)

    def delete(self, ref: str) -> None:
        self.data.pop(ref, None)


def make_chroma_sprite_sheet(cols: int = 3, rows: int = 2, cell: int = 128) -> bytes:
    """Draw a character with green chroma background + green interior eye dot to test border-connected matting."""
    sheet = Image.new('RGB', (cols * cell, rows * cell), (0, 255, 0))
    draw = ImageDraw.Draw(sheet)
    for r in range(rows):
        for c in range(cols):
            idx = r * cols + c
            ox = c * cell
            oy = r * cell
            # Character body (pink/blue) with distinct limb offset per frame
            arm_dy = idx * 5
            draw.ellipse((ox + 38, oy + 24, ox + 90, oy + 72), fill=(255, 200, 190))
            draw.rectangle((ox + 44, oy + 70, ox + 84, oy + 114), fill=(90, 140, 230))
            # Interior green gem on chest — must NOT be erased by border flood fill!
            draw.rectangle((ox + 58, oy + 82, ox + 70, oy + 94), fill=(0, 255, 0))
            # Animated arm
            draw.line((ox + 84, oy + 78, ox + 108, oy + 62 + arm_dy), fill=(255, 200, 190), width=8)
    buf = io.BytesIO()
    sheet.save(buf, format='PNG')
    return buf.getvalue()


def make_character_png() -> bytes:
    img = Image.new('RGBA', (160, 160), (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((45, 20, 115, 85), fill=(255, 210, 195, 255))
    draw.rectangle((55, 85, 105, 145), fill=(80, 130, 220, 255))
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


class CompanionStudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = FakeVault()
        self.free_store = FreeProviderStore(self.root, vault=self.vault)
        self.svc = CompanionStudioService(self.root, free_store=self.free_store)

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def _upload_bytes(self, kind: str, name: str, raw: bytes) -> str:
        up = self.svc.upload_begin({'kind': kind, 'fileName': name, 'totalBytes': len(raw)})
        uid = up['uploadId']
        # Upload in small chunks to verify chunking works well under 64 KiB
        step = 4096
        for i in range(0, len(raw), step):
            b64 = base64.b64encode(raw[i:i + step]).decode('ascii')
            self.svc.upload_chunk({'uploadId': uid, 'dataBase64': b64})
        fin = self.svc.upload_finish({'uploadId': uid})
        self.assertEqual(fin['bytes'], len(raw))
        return uid

    def test_shared_proxy_reaches_catalog_planning_image_and_credential_free_download(self):
        api = ApiConnection('https://model.invalid/v1', 'fake-secret', 'test-model', 'http://localhost:7890')
        image = self.root / 'test.png'
        image.write_bytes(make_chroma_sprite_sheet())
        stop = threading.Event()
        url = 'https://cdn.invalid/image.png'
        with patch.dict(os.environ, {'OPENDESK_AI_CONFIG_DIR': str(self.root / 'shared')}), \
             patch.object(providers.SharedAI, 'api_snapshot', return_value=api), \
             patch.object(providers, 'list_models_http', return_value=['test-model']) as catalog, \
             patch.object(providers, '_http_request', side_effect=[
                 (200, 'application/json', b'{"choices":[{"message":{"content":"{}"}}]}'),
                 (200, 'application/json', json.dumps({'data': [{'url': url}]}).encode()),
                 (200, 'image/png', image.read_bytes()),
             ]) as request:
            self.assertEqual(providers.list_shared_ai_models()['models'], ['test-model'])
            self.assertEqual(catalog.call_args.kwargs['proxy_url'], api.proxy_url)
            providers.plan_action_with_shared_ai(image, 'idle', '', 3, 2, 'green', '', stop)
            providers.generate_sprite_image(base_url=api.base_url, api_key=api.api_key, model=api.model,
                                            proxy_url=api.proxy_url, image_path=image, prompt='test',
                                            api_mode='generations', image_size='1536x1024', cancelled=stop)
            self.assertEqual(json.loads(request.call_args_list[1].args[4])['size'], '1536x1024')
            self.assertEqual([call.args[2] for call in request.call_args_list],
                             ['/chat/completions', '/images/generations', '/image.png'])
            for call in request.call_args_list:
                self.assertEqual(call.kwargs['proxy_url'], api.proxy_url)
            self.assertNotIn('Authorization', request.call_args.args[3])

    def test_proxy_failure_does_not_silently_replace_planning_with_a_template(self):
        api = ApiConnection('https://model.invalid', 'fake', 'test', 'socks5://localhost:1080')
        image = self.root / 'test.png'
        image.write_bytes(make_chroma_sprite_sheet())
        with patch.object(providers, 'load_shared_ai_connection', return_value=api), \
             patch.object(providers, 'api_connection', side_effect=AiError('API_PROXY', 'proxy failed')) as connect, \
             self.assertRaises(providers.StudioProviderError) as failed:
            providers.plan_action_with_shared_ai(image, 'idle', '', 3, 2, 'green', '', threading.Event())
        self.assertEqual(failed.exception.code, 'API_PROXY')
        connect.assert_called_once()
        self.assertEqual(connect.call_args.kwargs['proxy_url'], api.proxy_url)

    def test_border_flood_fill_matting_preserves_interior_and_encodes_transparent_apng(self):
        sheet_bytes = make_chroma_sprite_sheet(3, 2, 128)
        with Image.open(io.BytesIO(sheet_bytes)) as sheet:
            frames = slice_sprite_sheet(sheet, 3, 2)
        self.assertEqual(len(frames), 6)
        matted = [matte_frame(f, mode='green', tolerance=42, feather=16, despill=True, remove_enclosed=False) for f in frames]

        # Corner exterior pixels must be fully transparent
        self.assertEqual(matted[0].getpixel((2, 2))[3], 0)
        # Character body center must remain opaque (interior green gem preserved!)
        cx, cy = matted[0].width // 2, int(matted[0].height * 0.68)
        self.assertGreater(matted[0].getpixel((cx, cy))[3], 200)

        out_apng = self.root / 'idle.png'
        out_still = self.root / 'still.png'
        stats = align_and_encode_apng(matted, out_apng, out_still_path=out_still, canvas_size=256, fps=6, loop_mode='pingpong')
        self.assertEqual(stats['sourceFrames'], 6)
        self.assertEqual(stats['frameCount'], 10)  # 6 + 4 reverse middle frames
        self.assertTrue(out_still.is_file())
        with Image.open(out_apng) as apng:
            self.assertEqual(apng.size, (256, 256))
            self.assertTrue(getattr(apng, 'is_animated', False))
            self.assertEqual(apng.n_frames, 10)

    def test_bottom_clothing_alpha_and_cumulative_frame_timing_survive_hd_encoding(self):
        portrait = Image.new('RGB', (100, 100), (0, 255, 0))
        portrait.paste((47, 50, 53), (0, 40, 100, 100))
        self.assertEqual(matte_frame(portrait).getbbox(), (0, 40, 100, 100))
        source = Image.new('RGB', (640, 700), 'green')
        draw = ImageDraw.Draw(source)
        draw.rectangle((40, 80, 600, 699), fill='navy')
        draw.rectangle((260, 580, 320, 699), fill='green')
        keyed = matte_frame(source, mode='green', feather=0)
        self.assertEqual(keyed.getpixel((280, 699))[3], 255)
        self.assertEqual(keyed.getpixel((20, 699))[3], 0)
        keyed.paste((255, 0, 0, 128), (100, 100, 500, 500))
        frames = []
        for idx in range(4):
            frame = keyed.copy()
            frame.paste((10, idx * 60, 85, 255), (120, 520, 140, 540))
            frames.append(frame)
        target = self.root / 'hd.png'
        stats = align_and_encode_apng(frames, target, canvas_size=768, fps=12, loop_mode='pingpong')
        self.assertEqual((stats['sourceWidth'], stats['sourceHeight']), (640, 700))
        self.assertEqual((stats['subjectWidth'], stats['subjectHeight']), (561, 620))
        self.assertEqual(stats['durationMs'], 500)
        with Image.open(target) as apng:
            self.assertEqual(apng.size, (768, 768))
            self.assertEqual(apng.n_frames, 6)
            self.assertEqual(apng.info['loop'], 0)
            total = 0
            for n in range(apng.n_frames):
                apng.seek(n)
                total += apng.info['duration']
                self.assertEqual((apng.info['disposal'], apng.info['blend']), (1, 0))
                self.assertEqual(apng.getpixel((384, 384)), (255, 0, 0, 128))
                self.assertEqual(apng.getpixel((384, 767))[3], 255)
            self.assertEqual(total, 500)
        with self.assertRaisesRegex(ImagingError, '完全透明'):
            align_and_encode_apng([Image.new('RGBA', (16, 16))], target)

    @unittest.skipUnless(detect_ffmpeg(), 'ffmpeg not installed')
    def test_ffmpeg_keeps_detail_before_foreground_crop_and_never_upscales(self):
        for width in (320, 960, 1920):
            clip = self.root / f'test-{width}.mp4'
            subprocess.run([detect_ffmpeg(), '-loglevel', 'error', '-f', 'lavfi', '-i',
                            f'color=green:size={width}x{width // 2}:rate=12', '-frames:v', '3',
                            '-c:v', 'mpeg4', str(clip)], check=True, timeout=20)
            frames = extract_video_frames(clip, self.root)
            self.assertEqual(len(frames), 3)
            self.assertEqual(frames[0].size, (min(1448, width), min(724, width // 2)))

    def test_animation_time_window_and_poster(self):
        clip = self.root / 'timed.apng'
        colors = [Image.new('RGBA', (64, 64), (n, 0, 0, 255)) for n in range(11)]
        colors[0].save(clip, format='PNG', save_all=True, default_image=True, append_images=colors[1:],
                       duration=100, loop=0, disposal=1, blend=0)
        frames = extract_video_frames(clip, self.root, start_sec=0.2, duration_sec=0.6, fps=5)
        self.assertEqual([im.getpixel((0, 0))[0] for im in frames], [3, 5, 7])

    def _wait_for(self, started: dict) -> dict:
        for _ in range(300):
            job = self.svc.job_poll({'jobId': started['jobId']})
            if job['status'] != 'running':
                return job
            time.sleep(0.05)
        self.fail('Studio job timed out')

    def test_original_preview_roundtrip_stale_revision_and_preserving_last_good_cache(self):
        pid = self.svc.project_create({'label': '高清', 'uploadId': self._upload_bytes(
            'character', 'ref.png', make_character_png())})['id']
        ids = {'projectId': pid, 'actionId': 'idle'}
        data = io.BytesIO()
        Image.effect_noise((1320, 660), 80).save(data, format='PNG')
        started = self.svc.job_start({**ids, 'engine': 'local_sprite', 'cols': 2, 'rows': 1,
                                      'matteMode': 'none', 'canvasSize': 768, 'feather': 0,
                                      'uploadId': self._upload_bytes('sprite', 'noise.png', data.getvalue())})
        result = self._wait_for(started)
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertLess(len(json.dumps(result).encode()), 2 * 1024 * 1024)
        first = result['result']
        self.assertFalse(first['previewUrl'])
        self.assertEqual(first['meta']['matte']['feather'], 0)
        self.assertGreater(first['meta']['subjectWidth'], 512)
        preview = self.svc.action_preview(ids)
        self.assertEqual(preview['previewRevision'], first['previewRevision'])
        self.assertEqual(preview['meta'], first['meta'])
        payload = {**ids, 'revision': preview['previewRevision']}
        adir = self.svc._project_dir(pid) / 'actions' / 'idle'
        raw = (adir / 'raw_sheet.png').read_bytes()
        content = bytearray()
        count = 0
        while len(content) < preview['previewBytes']:
            part = self.svc.action_preview_chunk({**payload, 'offset': len(content)})
            content.extend(base64.b64decode(part['data'], validate=True))
            self.assertEqual(part['nextOffset'], len(content))
            self.assertEqual(part['total'], preview['previewBytes'])
            count += 1
        self.assertGreater(count, 1)
        self.assertEqual(content, (adir / 'idle.png').read_bytes())
        for invalid in ({'offset': -1}, {'offset': True}, {'offset': len(content)},
                        {'offset': 0, 'projectId': '..'}, {'offset': 0, 'actionId': '../idle'}):
            with self.assertRaises(providers.StudioProviderError):
                self.svc.action_preview_chunk({**payload, **invalid})
        with patch('apps.features.companion_studio.backend.imaging.MAX_ACTION_BYTES', 100):
            bad = self._wait_for(self.svc.job_start({**ids, 'engine': 'local_sprite', 'uploadId':
                self._upload_bytes('sprite', 'other.png', make_chroma_sprite_sheet())}))
        self.assertEqual(bad['status'], 'failed')
        self.assertIn('32 MiB', bad['error'])
        self.assertEqual((adir / 'idle.png').read_bytes(), content)
        self.assertEqual((adir / 'raw_sheet.png').read_bytes(), raw)
        other = self._wait_for(self.svc.job_start({**ids, 'engine': 'rematte', 'canvasSize': 384}))
        self.assertEqual(other['status'], 'completed', other.get('error'))
        self.assertEqual(other['result']['meta']['canvasSize'], 384)
        self.assertEqual(other['result']['meta']['sourceWidth'], first['meta']['sourceWidth'])
        with self.assertRaisesRegex(providers.StudioProviderError, '已更新'):
            self.svc.action_preview_chunk({**payload, 'offset': 0})

    def test_4k_video_master_separate_desktop_export_and_rematte_rollback(self):
        pid = self.svc.project_create({'label': '精细画布', 'uploadId': self._upload_bytes(
            'character', 'ref.png', make_character_png())})['id']
        ids = {'projectId': pid, 'actionId': 'idle'}
        data = io.BytesIO()
        frames = [Image.new('RGBA', (1440, 900), color) for color in ('navy', 'tan')]
        frames[0].save(data, format='PNG', save_all=True, append_images=frames[1:], duration=100,
                       disposal=1, blend=0, loop=0)
        result = self._wait_for(self.svc.job_start({
            **ids, 'engine': 'local_video', 'matteMode': 'none', 'loopMode': 'cycle', 'fps': 10,
            'canvasSize': 4096, 'uploadId': self._upload_bytes('video', 'source.apng', data.getvalue())}))
        self.assertEqual(result['status'], 'completed', result.get('error'))
        meta = result['result']['meta']
        self.assertEqual((meta['sourceWidth'], meta['sourceHeight']), (1440, 900))
        self.assertEqual(meta['canvasSize'], 4096)
        self.assertEqual(meta['desktopSize'], 768)
        master = Path(meta['masterPath'])
        self.assertTrue(master.is_absolute())
        self.assertEqual(meta['masterBytes'], master.stat().st_size)
        self.assertNotIn('masterPath', self.svc._projects_file.read_text(encoding='utf-8'))
        self.assertEqual(self.svc.action_preview(ids)['meta'], meta)
        with Image.open(master) as im:
            self.assertEqual((im.width, im.height, im.n_frames), (4096, 4096, 2))
            self.assertEqual(im.getpixel((0, 0))[3], 0)
            im.seek(1)
            self.assertEqual(im.getpixel((2048, 2048)), (210, 180, 140, 255))
        export = self.root / 'companion-exports' / self.svc.pet_export(ids)['exportId']
        self.assertEqual({p.name for p in export.iterdir()}, {'idle.png', 'still.png', 'manifest.json'})
        with Image.open(export / 'idle.png') as im:
            self.assertEqual((im.width, im.height, im.n_frames), (768, 768, 2))
        prior = master.read_bytes()
        with patch('apps.features.companion_studio.backend.imaging.MAX_MASTER_BYTES', 100):
            failed = self._wait_for(self.svc.job_start({**ids, 'engine': 'rematte'}))
            self.assertEqual(failed['status'], 'failed')
            self.assertIn('1 GiB', failed['error'])
        self.assertEqual(self.svc.action_preview(ids)['meta'], meta)
        ordinary = self.svc.action_rematte({**ids, 'canvasSize': 512})
        self.assertNotIn('masterPath', ordinary['meta'])
        self.assertEqual(master.read_bytes(), prior)

    def test_4k_upload_limits_apply_only_to_video(self):
        video = {'fileName': 'luna.mov', 'kind': 'video', 'totalBytes': 512 * 1024 * 1024}
        self.assertTrue(self.svc.upload_begin({**video, 'canvasSize': 4096})['uploadId'])
        for invalid in [video, {**video, 'canvasSize': 4096, 'totalBytes': video['totalBytes'] + 1},
                        {**video, 'canvasSize': 4096, 'kind': 'sprite', 'fileName': 'sprite.png'}]:
            with self.assertRaises(providers.StudioProviderError):
                self.svc.upload_begin(invalid)

    def test_full_studio_lifecycle_chunk_upload_shared_sprite_rematte_and_host_export(self):
        char_up = self._upload_bytes('character', 'hero.png', make_character_png())
        proj = self.svc.project_create({'label': '测试小宠', 'description': '测试立绘', 'uploadId': char_up})
        pid = proj['id']
        self.assertTrue(proj['petId'].startswith('custom-'))
        self.assertTrue(proj['hasCharacter'])

        # Test free provider secret isolation (saved only in vault, never in JSON file)
        free_pub = self.svc.free_save({'presetId': 'zhipu', 'model': 'cogvideox-flash', 'apiKey': 'secret-zhipu-key'})
        self.assertTrue(free_pub['configs']['zhipu']['hasKey'])
        self.assertNotIn('secret-zhipu-key', (self.root / 'free_providers.json').read_text(encoding='utf-8'))

        # Mock Shared AI sprite-sheet generation -> run async job -> poll to completion
        sheet_img = Image.open(io.BytesIO(make_chroma_sprite_sheet(3, 2, 128))).convert('RGBA')
        api = ApiConnection('https://api.example/v1', 'sk-test', 'gpt-image-1', 'http://localhost:7890')
        with patch('apps.features.companion_studio.backend.service.load_shared_ai_connection', return_value=api), \
             patch('apps.features.companion_studio.backend.service.generate_sprite_image', return_value=sheet_img) as generate:
            started = self.svc.job_start({
                'projectId': pid,
                'actionId': 'idle',
                'engine': 'shared_sprite',
                'imageModel': 'gpt-image-1',
                'imageSize': '1536x1024',
                'apiMode': 'edits',
                'useAiPlan': False,
                'cols': 3,
                'rows': 2,
                'matteMode': 'green',
                'fps': 6,
                'loopMode': 'pingpong',
            })
            self.assertEqual(started['status'], 'running')
            for _ in range(50):
                polled = self.svc.job_poll({'jobId': started['jobId']})
                if polled['status'] != 'running':
                    break
                time.sleep(0.05)
            self.assertEqual(polled['status'], 'completed', polled.get('error'))
            self.assertEqual(generate.call_args.kwargs['proxy_url'], api.proxy_url)
            self.assertEqual(generate.call_args.kwargs['image_size'], '1536x1024')
            self.assertEqual(polled['result']['meta']['canvasSize'], 512)
            self.assertEqual(polled['result']['meta']['frameCount'], 10)

        # Also generate a second action ('wave') via local sprite sheet upload
        sprite_up = self._upload_bytes('sprite', 'wave_sheet.png', make_chroma_sprite_sheet(2, 2, 128))
        started_w = self.svc.job_start({
            'projectId': pid,
            'actionId': 'wave',
            'engine': 'local_sprite',
            'uploadId': sprite_up,
            'cols': 2,
            'rows': 2,
            'matteMode': 'green',
            'fps': 5,
            'loopMode': 'cycle',
        })
        for _ in range(50):
            polled_w = self.svc.job_poll({'jobId': started_w['jobId']})
            if polled_w['status'] != 'running':
                break
            time.sleep(0.05)
        self.assertEqual(polled_w['status'], 'completed', polled_w.get('error'))

        # Zero-cost re-matting with different FPS and tolerance without calling AI again
        rematted = self.svc.action_rematte({
            'projectId': pid,
            'actionId': 'idle',
            'matteMode': 'green',
            'tolerance': 55,
            'fps': 8,
            'loopMode': 'cycle',
        })
        self.assertEqual(rematted['meta']['fps'], 8)
        self.assertEqual(rematted['meta']['frameCount'], 6)

        # Export for MokuDesk Host CompanionStore installation
        exported = self.svc.pet_export({'projectId': pid})
        export_dir = self.root / 'companion-exports' / exported['exportId']
        self.assertTrue((export_dir / 'manifest.json').is_file())
        self.assertTrue((export_dir / 'still.png').is_file())
        self.assertTrue((export_dir / 'idle.png').is_file())
        self.assertTrue((export_dir / 'wave.png').is_file())
        manifest = json.loads((export_dir / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['schemaVersion'], 1)
        self.assertEqual(manifest['id'], proj['petId'])
        self.assertEqual(manifest['primaryAction'], 'wave')
        self.assertEqual(manifest['actions']['idle']['file'], 'idle.png')
        self.assertEqual(manifest['actions']['wave']['file'], 'wave.png')


if __name__ == '__main__':
    unittest.main()
