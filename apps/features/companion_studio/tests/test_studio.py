"""Tests for Companion Studio imaging, matting, APNG encoding, providers, chunked uploads, and export."""
from __future__ import annotations

import base64
from hashlib import sha256
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from opendesk_worker.ai import ApiConnection
from opendesk_worker.ai_errors import AiError
from opendesk_worker.secrets import SecretStoreError, WindowsSecretStore

from apps.features.companion_studio.backend import providers
from apps.features.companion_studio.backend.imaging import (
    ImagingError,
    align_and_encode_apng,
    detect_ffmpeg,
    extract_video_frames,
    matte_frame,
    slice_sprite_sheet,
)
from apps.features.companion_studio.backend.providers import FreeProviderStore, StudioProviderError
from apps.features.companion_studio.backend.service import CompanionStudioService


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
        # Keep the production vault contract on every platform. Only Windows has DPAPI.
        if os.name != 'nt':
            def crypt(_vault, data, reference, *, decrypt):
                return base64.b64decode(data) if decrypt else base64.b64encode(data)
            self.enterContext(patch.object(WindowsSecretStore, '_crypt', autospec=True, side_effect=crypt))
        self.svc = CompanionStudioService(self.root)
        self.store = self.svc.free_store
        self.config = self.root / 'free_providers.json'
        self.index = self.root / 'projects.json'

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

    def test_project_creation_preserves_incompatible_or_damaged_index_and_existing_files(self):
        def create():
            upload = self._upload_bytes('character', 'ref.png', make_character_png())
            return self.svc.project_create({'label': '新项目', 'uploadId': upload})

        current = create()
        assets = self.root / 'projects'
        original = (assets / current['id'] / 'character.png').read_bytes()
        data = json.loads(self.index.read_bytes())
        project = data['projects'][0]
        for bad in [
            None, [], {}, {**data, 'schemaVersion': 2}, {**data, 'schemaVersion': True},
            {**data, 'schemaVersion': 1.0}, {'schemaVersion': 1}, {**data, 'projects': {}},
            {**data, 'projects': [project, project]}, {**data, 'projects': [None]},
            *({**data, 'projects': [{**project, **fields}]} for fields in (
                {'label': []}, {'id': '../bad'}, {'createdAt': False}, {'actions': []},
                {'actions': {'idle': {'matte': []}}}, {'characterFile': '../ref.png'},
            )),
            b'{"projects":',
        ]:
            with self.subTest(data=bad):
                raw = bad if isinstance(bad, bytes) else json.dumps(bad, indent=2).encode()
                self.index.write_bytes(raw)
                with self.assertRaisesRegex(StudioProviderError, r'projects\.json.*恢复'):
                    create()
                self.assertEqual(self.index.read_bytes(), raw)
                self.assertEqual([p.name for p in assets.iterdir()], [current['id']])
                self.assertEqual((assets / current['id'] / 'character.png').read_bytes(), original)

    def test_project_index_rechecked_at_commit_and_failed_creation_leaves_no_assets(self):
        upload = self._upload_bytes('character', 'ref.png', make_character_png())
        replacement = b'{"schemaVersion":2,"projects":[{"id":"existing"}]}'
        save_image = Image.Image.save

        def upgrade_during_save(image, *args, **kwargs):
            save_image(image, *args, **kwargs)
            self.index.write_bytes(replacement)

        with patch.object(Image.Image, 'save', upgrade_during_save), self.assertRaises(StudioProviderError):
            self.svc.project_create({'label': '新项目', 'uploadId': upload})
        self.assertEqual(self.index.read_bytes(), replacement)
        self.assertEqual(list((self.root / 'projects').glob('*')), [])

        valid = b'{"schemaVersion":1, "projects":[]}\n'
        self.index.write_bytes(valid)
        upload = self._upload_bytes('character', 'ref.png', make_character_png())
        with patch('opendesk_worker.ai_storage.os.replace', side_effect=OSError), self.assertRaises(AiError):
            self.svc.project_create({'label': '新项目', 'uploadId': upload})
        self.assertEqual(self.index.read_bytes(), valid)
        self.assertEqual(list((self.root / 'projects').glob('*')), [])

    def test_save_and_clear_preserve_incompatible_or_damaged_provider_file(self):
        self.store.save('custom', model='example')
        data = json.loads(self.config.read_bytes())
        for bad in [
            None, [], {}, {**data, 'schemaVersion': 2}, {**data, 'schemaVersion': True},
            {**data, 'schemaVersion': 1.0}, {'schemaVersion': 1}, {**data, 'configs': []},
            {**data, 'activePreset': []}, {**data, 'activePreset': 'unknown'},
            *({**data, 'configs': {'custom': entry}} for entry in (
                None, [], {}, {'baseUrl': 3, 'credentialRef': None}, {'model': [], 'credentialRef': None},
                {'credentialRef': 0}, {'credentialRef': 'bad'},
            )),
            {**data, 'configs': {preset: {'credentialRef': 'f' * 32} for preset in ('custom', 'zhipu')}},
            b'{"configs":',
        ]:
            for operation in (self.store.save, self.store.clear_key):
                with self.subTest(data=bad, operation=operation.__name__):
                    raw = bad if isinstance(bad, bytes) else json.dumps(bad, indent=2).encode()
                    self.config.write_bytes(raw)
                    with self.assertRaisesRegex(StudioProviderError, r'free_providers\.json.*恢复'):
                        operation('zhipu')
                    self.assertEqual(self.config.read_bytes(), raw)

    def test_vault_roundtrip_replace_clear_and_no_plaintext_in_config_or_logging(self):
        keys = ('fake-key-1', 'fake-key-2')
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), self.assertNoLogs(level='DEBUG'):
            for key in keys:
                public = self.svc.free_save({'presetId': 'zhipu', 'apiKey': key})
                self.assertTrue(public['configs']['zhipu']['hasKey'])
                raw = self.config.read_text(encoding='utf-8')
                ref = json.loads(raw)['configs']['zhipu']['credentialRef']
                self.assertEqual([p.stem for p in (self.root / 'credentials').glob('*.dpapi')], [ref])
                self.assertNotIn(key.encode(), (self.root / 'credentials' / f'{ref}.dpapi').read_bytes())
                self.assertNotIn(key, raw + json.dumps(public))
                self.store.save('zhipu', model='example')
                self.assertEqual(FreeProviderStore(self.root).resolve_runtime('zhipu')[1:], (key, 'example'))
            cleared = self.svc.free_clear({'presetId': 'zhipu'})
            self.assertFalse(cleared['configs']['zhipu']['hasKey'])
            self.assertFalse(list((self.root / 'credentials').glob('*.dpapi')))
            with self.assertRaises(StudioProviderError) as failed:
                self.store.resolve_runtime('zhipu')
            self.assertEqual(failed.exception.code, 'KEY_REQUIRED')
        for key in keys:
            self.assertNotIn(key, output.getvalue())

    def test_runtime_reads_existing_windows_vault_reference(self):
        vault = WindowsSecretStore(self.root / 'credentials', 'opendesk.companion-studio')
        ref = vault.put('fake-existing-key')
        data = {'schemaVersion': 1, 'activePreset': 'zhipu', 'configs': {'zhipu': {'credentialRef': ref}}}
        self.config.write_text(json.dumps(data), encoding='utf-8')
        self.assertEqual(self.store.resolve_runtime('zhipu')[1], 'fake-existing-key')

    def test_failed_provider_write_discards_only_the_new_credential(self):
        self.store.save('zhipu', api_key='fake-old')
        original = self.config.read_bytes()
        refs = list((self.root / 'credentials').glob('*.dpapi'))
        for operation in (lambda: self.store.save('zhipu', api_key='fake-new'),
                          lambda: self.store.clear_key('zhipu')):
            with patch('opendesk_worker.ai_storage.os.replace', side_effect=OSError), self.assertRaises(AiError):
                operation()
            self.assertEqual(self.config.read_bytes(), original)
            self.assertEqual(list((self.root / 'credentials').glob('*.dpapi')), refs)
            self.assertEqual(self.store.resolve_runtime('zhipu')[1], 'fake-old')

    def test_provider_rechecks_version_after_staging_key_and_discards_new_reference(self):
        replacement = b'{"schemaVersion":2,"configs":{"old":{}}}'
        put = WindowsSecretStore.put

        def upgraded(vault, key):
            ref = put(vault, key)
            self.config.write_bytes(replacement)
            return ref

        with patch.object(WindowsSecretStore, 'put', upgraded), self.assertRaises(StudioProviderError):
            self.store.save('zhipu', api_key='fake-key')
        self.assertEqual(self.config.read_bytes(), replacement)
        self.assertFalse(list((self.root / 'credentials').glob('*.dpapi')))

    def test_vault_errors_do_not_expose_secrets_and_distinguish_committed_changes(self):
        key = 'fake-key-to-redact'
        with patch.object(WindowsSecretStore, 'put', autospec=True, side_effect=SecretStoreError(key)), \
             self.assertRaises(StudioProviderError) as failed:
            self.store.save('zhipu', api_key=key)
        self.assertNotIn(key, str(failed.exception))
        self.assertFalse(self.config.exists())
        self.store.save('zhipu', api_key=key)
        with patch.object(WindowsSecretStore, 'get', autospec=True, side_effect=SecretStoreError(key)), \
             self.assertRaises(StudioProviderError) as failed:
            self.store.resolve_runtime('zhipu')
        self.assertNotIn(key, str(failed.exception))
        with patch.object(WindowsSecretStore, 'delete', autospec=True, side_effect=OSError(key)), \
             self.assertRaisesRegex(StudioProviderError, '已保存') as failed:
            self.store.save('zhipu', api_key='fake-new')
        self.assertNotIn(key, str(failed.exception))
        self.assertEqual(self.store.resolve_runtime('zhipu')[1], 'fake-new')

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

    def test_close_cancels_and_waits_for_active_work_then_refuses_new_jobs(self):
        pid = self.svc.project_create({'label': '关闭测试', 'uploadId': self._upload_bytes(
            'character', 'ref.png', make_character_png())})['id']
        p = {'projectId': pid, 'actionId': 'idle', 'engine': 'rematte'}
        entered, release = threading.Event(), threading.Event()

        def hold(params, *, job):
            entered.set()
            release.wait(5)
            raise StudioProviderError('CANCELLED', '取消')

        with patch.object(self.svc, 'action_rematte', side_effect=hold):
            task = self.svc.job_start(p)
            self.assertTrue(entered.wait(2))
            job = self.svc._jobs[task['jobId']]
            closing = threading.Thread(target=self.svc.close)
            closing.start()
            try:
                self.assertTrue(job.cancelled.wait(2))
                closing.join(0.1)
                self.assertTrue(closing.is_alive())
                with self.assertRaises(StudioProviderError):
                    self.svc.job_start(p)
            finally:
                release.set()
                closing.join(3)
                job.thread.join(3)
            self.assertFalse(closing.is_alive())
            self.assertEqual(job.status, 'cancelled')

    def test_stale_publication_record_cannot_discard_a_different_directory(self):
        pid = self.svc.project_create({'label': '保留目录', 'uploadId': self._upload_bytes(
            'character', 'ref.png', make_character_png())})['id']
        directory = self.root / 'projects' / pid / 'actions' / 'idle'
        directory.mkdir(parents=True)
        (directory / 'keep').write_bytes(b'keep')
        self.svc.close()
        journal = self.root / 'action-publication.json'
        journal.write_text(json.dumps({
            'schemaVersion': 1, 'action': 'idle', 'project': pid, 'token': 'a' * 32,
            'hadPrevious': False, 'edition': [0, 0],
        }), encoding='utf-8')
        with self.assertRaises(StudioProviderError):
            CompanionStudioService(self.root)
        self.assertEqual((directory / 'keep').read_bytes(), b'keep')
        self.assertTrue(journal.is_file())

    def test_interrupted_render_reclaims_only_owned_staging_on_next_open(self):
        pid = self.svc.project_create({'label': 'Recovery', 'uploadId': self._upload_bytes(
            'character', 'ref.png', make_character_png())})['id']
        ids = {'projectId': pid, 'actionId': 'idle'}
        job = self._wait_for(self.svc.job_start({
            **ids, 'engine': 'local_sprite', 'uploadId': self._upload_bytes(
                'sprite', 'sheet.png', make_chroma_sprite_sheet())}))
        self.assertEqual(job['status'], 'completed')
        before = self.index.read_bytes()
        legacy = self.root / 'projects' / pid / 'tmpabcdefgh'
        legacy.mkdir()
        (legacy / 'raw_sheet.png').write_bytes(b'unmarked')
        # Terminate while real staging is populated, bypassing context managers and atexit.
        script = """
from pathlib import Path
import base64, os, sys
from apps.features.companion_studio.backend.service import CompanionStudioService
root, pid, engine = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
s = CompanionStudioService(root)
def interrupt(*, stage, **kwargs):
    (stage / 'still.png').write_bytes(b'incomplete')
    print(stage.relative_to(root).as_posix(), flush=True)
    os._exit(0)
s._generator.matte = interrupt
opts = dict(projectId=pid, actionId='idle')
if engine == 'rematte':
    s.action_rematte(opts)
else:
    sheet = (root / 'projects' / pid / 'actions/idle/raw_sheet.png').read_bytes()
    u = s.upload_begin(dict(kind='sprite', totalBytes=len(sheet), fileName='sheet.png'))
    s.upload_chunk(dict(**u, dataBase64=base64.b64encode(sheet).decode()))
    s.upload_finish(u)
    started = s.job_start(dict(**opts, engine=engine, **u))
    s._jobs[started['jobId']].thread.join()
raise AssertionError('worker failed to reach the render stage')
"""
        for engine in ('local_sprite', 'rematte'):
            with self.subTest(engine=engine):
                child = subprocess.run(
                    [sys.executable, '-B', '-c', script, str(self.root), pid, engine],
                    timeout=30, check=True, stdout=subprocess.PIPE, text=True,
                    cwd=Path(__file__).resolve().parents[4])
                stage = self.root / child.stdout.strip()
                self.assertTrue((stage / 'still.png').is_file())
                CompanionStudioService(self.root).close()
                self.assertEqual(self.index.read_bytes(), before)
                self.assertEqual(self.svc.action_preview(ids)['previewRevision'], job['result']['previewRevision'])
                self.assertEqual((legacy / 'raw_sheet.png').read_bytes(), b'unmarked')
                self.assertFalse(stage.exists())

    def test_interrupted_action_publish_recovers_coherent_files_and_index_twice(self):
        pid = self.svc.project_create({'label': '恢复测试', 'uploadId': self._upload_bytes(
            'character', 'ref.png', make_character_png())})['id']
        ids = {'projectId': pid, 'actionId': 'idle'}
        result = self._wait_for(self.svc.job_start({
            **ids, 'engine': 'local_sprite', 'canvasSize': 512,
            'uploadId': self._upload_bytes('sprite', 'sheet.png', make_chroma_sprite_sheet())}))
        self.assertEqual(result['status'], 'completed', result)
        directory = self.root / 'projects' / pid / 'actions' / 'idle'
        def contents():
            return {p.name: sha256(p.read_bytes()).digest() for p in directory.iterdir() if p.is_file()}

        old = contents()
        before = self.index.read_bytes()
        with patch.object(self.svc, '_write_projects', side_effect=SystemExit('模拟索引提交前中断')):
            with self.assertRaises(SystemExit):
                self.svc.action_rematte({**ids, 'canvasSize': 768, 'fps': 10})
        self.svc.close()
        for _ in range(2):
            self.svc = CompanionStudioService(self.root)
            self.assertEqual(self.svc.action_preview(ids)['meta'], result['result']['meta'])
            self.assertEqual(self.index.read_bytes(), before)
            self.assertEqual(contents(), old)
            self.svc.close()

        self.svc = CompanionStudioService(self.root)
        commit = self.svc._write_projects

        def stop_after_index(state):
            commit(state)
            raise SystemExit('模拟索引提交后进程退出')

        with patch.object(self.svc, '_write_projects', side_effect=stop_after_index):
            with self.assertRaises(SystemExit):
                self.svc.action_rematte({**ids, 'canvasSize': 768, 'fps': 10})
        self.svc.close()
        new = contents()
        self.assertNotEqual(old, new)
        for _ in range(2):
            self.svc = CompanionStudioService(self.root)
            self.assertEqual(self.svc.action_preview(ids)['meta']['fps'], 10)
            self.assertEqual(contents(), new)
            self.svc.close()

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
        with patch('apps.features.companion_studio.backend.generation.load_shared_ai_connection', return_value=api), \
             patch('apps.features.companion_studio.backend.generation.generate_sprite_image', return_value=sheet_img) as generate:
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
