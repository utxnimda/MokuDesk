"""Tests for Companion Studio imaging, matting, APNG encoding, providers, chunked uploads, and export."""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from apps.features.companion_studio.backend.imaging import (
    align_and_encode_apng,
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
        with patch('apps.features.companion_studio.backend.service.load_shared_ai_connection', return_value=('https://api.example/v1', 'sk-test', 'gpt-image-1')), \
             patch('apps.features.companion_studio.backend.service.generate_sprite_image', return_value=sheet_img):
            started = self.svc.job_start({
                'projectId': pid,
                'actionId': 'idle',
                'engine': 'shared_sprite',
                'imageModel': 'gpt-image-1',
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

        # Export for OpenDesk Host CompanionStore installation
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
