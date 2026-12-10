"""Pure-Pillow + optional ffmpeg image/video matting, baseline alignment, and transparent APNG encoder."""
from __future__ import annotations

import base64
from collections import deque
import io
from pathlib import Path
import shutil
import subprocess
from typing import Callable

from PIL import Image


ACTION_PRESETS: dict[str, dict[str, str]] = {
    'idle': {
        'label': '待机（Idle）',
        'short': '待机',
        'defaultHint': '站立轻柔呼吸、发丝与衣摆微微晃动、偶尔自然眨眼，保持可爱的日常待机循环',
        'defaultLoop': 'pingpong',
    },
    'walk': {
        'label': '行走 / 跑步（Walk）',
        'short': '行走',
        'defaultHint': '轻快原地迈步小跑循环，双臂自然前后摆动、双脚交替抬起落地，充满活力',
        'defaultLoop': 'cycle',
    },
    'wave': {
        'label': '挥手互动（Wave）',
        'short': '挥手',
        'defaultHint': '面带微笑抬起一只手左右轻轻挥手打招呼，身体随动作略微轻晃',
        'defaultLoop': 'pingpong',
    },
    'sleep': {
        'label': '打盹休息（Sleep）',
        'short': '休息',
        'defaultHint': '闭眼放松坐着或趴着轻轻打盹，肩膀随慢呼吸起伏',
        'defaultLoop': 'pingpong',
    },
    'thinking': {
        'label': '托腮思考（Thinking）',
        'short': '思考',
        'defaultHint': '一只手轻轻托住下巴歪头思考，眼神灵动微转、发丝轻动',
        'defaultLoop': 'pingpong',
    },
}

MATTE_MODES = ('auto', 'green', 'teal', 'purple', 'white', 'none')
VALID_ACTIONS = tuple(ACTION_PRESETS.keys())


class ImagingError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def detect_ffmpeg() -> str | None:
    return shutil.which('ffmpeg')


def _median_rgb(samples: list[tuple[int, int, int]]) -> tuple[int, int, int]:
    if not samples:
        return (0, 255, 0)
    rs = sorted(c[0] for c in samples)
    gs = sorted(c[1] for c in samples)
    bs = sorted(c[2] for c in samples)
    mid = len(samples) // 2
    return (rs[mid], gs[mid], bs[mid])


def _estimate_bg_color(rgba: Image.Image, mode: str) -> tuple[int, int, int]:
    if mode == 'green':
        return (0, 255, 0)
    if mode == 'teal':
        return (0, 212, 180)
    if mode == 'purple':
        return (170, 0, 210)
    if mode == 'white':
        return (255, 255, 255)
    w, h = rgba.size
    px = rgba.load()
    samples: list[tuple[int, int, int]] = []
    step_x = max(1, w // 16)
    step_y = max(1, h // 16)
    for x in range(0, w, step_x):
        for y in (0, 1, h - 2, h - 1):
            if 0 <= y < h:
                r, g, b, a = px[x, y]
                if a > 200:
                    samples.append((r, g, b))
    for y in range(0, h, step_y):
        for x in (0, 1, w - 2, w - 1):
            if 0 <= x < w:
                r, g, b, a = px[x, y]
                if a > 200:
                    samples.append((r, g, b))
    return _median_rgb(samples)


def _already_transparent(rgba: Image.Image) -> bool:
    alpha = rgba.getchannel('A')
    hist = alpha.histogram()
    total = rgba.width * rgba.height
    if total <= 0:
        return False
    transparent = sum(hist[:24])
    return (transparent / total) >= 0.08


def _color_dist(r: int, g: int, b: int, br: int, bg: int, bb: int) -> int:
    # Fast perceptual-weighted Manhattan distance scaled to 0..255 range
    dr = abs(r - br)
    dg = abs(g - bg)
    db = abs(b - bb)
    return (dr * 3 + dg * 4 + db * 2) // 9


def matte_frame(
    img: Image.Image,
    *,
    mode: str = 'auto',
    tolerance: int = 46,
    feather: int = 20,
    despill: bool = True,
    remove_enclosed: bool = False,
    max_side: int = 512,
) -> Image.Image:
    """Remove background cleanly via border-connected flood fill + soft alpha ramp + de-spill."""
    if mode not in MATTE_MODES:
        raise ImagingError('INVALID_MATTE', f'不支持的去背景模式：{mode}')
    rgba = img.convert('RGBA')
    if max(rgba.size) > max_side:
        rgba.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    if mode == 'none':
        return rgba
    if mode == 'auto' and _already_transparent(rgba):
        return rgba

    tol = max(4, min(140, int(tolerance)))
    feath = max(0, min(80, int(feather)))
    hi = tol + feath

    # For chroma presets, adapt to the actual dominant border color if close to the preset hue
    bg_r, bg_g, bg_b = _estimate_bg_color(rgba, mode)
    if mode in ('green', 'teal', 'purple'):
        auto_r, auto_g, auto_b = _estimate_bg_color(rgba, 'auto')
        if _color_dist(auto_r, auto_g, auto_b, bg_r, bg_g, bg_b) <= 75:
            bg_r, bg_g, bg_b = auto_r, auto_g, auto_b

    w, h = rgba.size
    data = bytearray(rgba.tobytes())
    n = w * h
    visited = bytearray(n)
    bg_mask = bytearray(n)
    queue: deque[int] = deque()

    def try_seed(idx: int) -> None:
        if visited[idx]:
            return
        off = idx * 4
        a = data[off + 3]
        if a < 16 or _color_dist(data[off], data[off + 1], data[off + 2], bg_r, bg_g, bg_b) <= hi:
            visited[idx] = 1
            queue.append(idx)

    # Seed along all 4 image edges
    for x in range(w):
        try_seed(x)
        try_seed((h - 1) * w + x)
    for y in range(1, h - 1):
        try_seed(y * w)
        try_seed(y * w + (w - 1))

    # 4-connected BFS flood fill from exterior border
    while queue:
        idx = queue.popleft()
        off = idx * 4
        dist = _color_dist(data[off], data[off + 1], data[off + 2], bg_r, bg_g, bg_b)
        bg_mask[idx] = 1
        # Only propagate aggressively through pixels inside the hard tolerance (or near-transparent)
        if data[off + 3] >= 16 and dist > tol + (feath // 2):
            continue
        x = idx % w
        y = idx // w
        if x > 0:
            try_seed(idx - 1)
        if x + 1 < w:
            try_seed(idx + 1)
        if y > 0:
            try_seed(idx - w)
        if y + 1 < h:
            try_seed(idx + w)

    # Apply soft alpha ramp on exterior background pixels (and optional enclosed strong-chroma holes)
    enclosed_tol = max(8, tol - 8)
    for idx in range(n):
        off = idx * 4
        r, g, b, a = data[off], data[off + 1], data[off + 2], data[off + 3]
        if a == 0:
            continue
        dist = _color_dist(r, g, b, bg_r, bg_g, bg_b)
        is_bg = bool(bg_mask[idx]) or (remove_enclosed and dist <= enclosed_tol)
        if not is_bg:
            continue
        if dist <= tol:
            data[off + 3] = 0
        elif feath > 0 and dist < hi:
            ratio = (dist - tol) / feath
            new_a = int(a * ratio)
            data[off + 3] = new_a
            if despill and new_a > 0:
                # Pull residual chroma tint away from background on semi-transparent boundary pixels
                inv = 1.0 - ratio
                data[off] = max(0, min(255, int((r - bg_r * inv * 0.55) / max(0.45, 1.0 - inv * 0.55))))
                data[off + 1] = max(0, min(255, int((g - bg_g * inv * 0.55) / max(0.45, 1.0 - inv * 0.55))))
                data[off + 2] = max(0, min(255, int((b - bg_b * inv * 0.55) / max(0.45, 1.0 - inv * 0.55))))

    # Mild chroma de-spill on immediate 1-px opaque neighbors touching transparent pixels
    if despill and mode in ('green', 'teal', 'purple'):
        for y in range(1, h - 1):
            row = y * w
            for x in range(1, w - 1):
                idx = row + x
                off = idx * 4
                if data[off + 3] < 200:
                    continue
                if (
                    data[(idx - 1) * 4 + 3] < 80
                    or data[(idx + 1) * 4 + 3] < 80
                    or data[(idx - w) * 4 + 3] < 80
                    or data[(idx + w) * 4 + 3] < 80
                ):
                    r, g, b = data[off], data[off + 1], data[off + 2]
                    if mode == 'green' and g > r and g > b:
                        data[off + 1] = (r + b) // 2
                    elif mode == 'teal' and g > r and b > r:
                        cap = max(r + 24, (g + b) // 2 - 20)
                        data[off + 1] = min(g, cap)
                        data[off + 2] = min(b, cap)
                    elif mode == 'purple' and r > g and b > g:
                        cap = g + 24
                        data[off] = min(r, cap)
                        data[off + 2] = min(b, cap)

    return Image.frombytes('RGBA', (w, h), bytes(data))


def slice_sprite_sheet(sheet: Image.Image, cols: int, rows: int, *, trim_pct: float = 0.025) -> list[Image.Image]:
    cols = max(1, min(8, int(cols)))
    rows = max(1, min(8, int(rows)))
    rgba = sheet.convert('RGBA')
    w, h = rgba.size
    cell_w = w / cols
    cell_h = h / rows
    if cell_w < 32 or cell_h < 32:
        raise ImagingError('SPRITE_TOO_SMALL', '精灵表分辨率过小，无法切分清晰动作帧。')
    mx = int(cell_w * max(0.0, min(0.12, trim_pct)))
    my = int(cell_h * max(0.0, min(0.12, trim_pct)))
    frames: list[Image.Image] = []
    for r in range(rows):
        for c in range(cols):
            left = int(round(c * cell_w)) + mx
            top = int(round(r * cell_h)) + my
            right = int(round((c + 1) * cell_w)) - mx
            bottom = int(round((r + 1) * cell_h)) - my
            if right - left < 16 or bottom - top < 16:
                raise ImagingError('SPRITE_SLICE_INVALID', '切分参数导致单帧尺寸过小。')
            frames.append(rgba.crop((left, top, right, bottom)))
    return frames


def extract_video_frames(
    video_path: Path,
    work_dir: Path,
    *,
    fps: int = 10,
    max_frames: int = 36,
    start_sec: float = 0.0,
    duration_sec: float = 4.0,
    on_progress: Callable[[str], None] | None = None,
) -> list[Image.Image]:
    """Decode local MP4/WebM/MOV/GIF into bounded RGBA frames using ffmpeg (or Pillow for GIF/APNG)."""
    suffix = video_path.suffix.lower()
    if suffix in ('.gif', '.png', '.webp'):
        frames: list[Image.Image] = []
        with Image.open(video_path) as im:
            n_frames = getattr(im, 'n_frames', 1)
            step = max(1, n_frames // max_frames) if n_frames > max_frames else 1
            for idx in range(0, n_frames, step):
                if len(frames) >= max_frames:
                    break
                im.seek(idx)
                frames.append(im.convert('RGBA'))
        if not frames:
            raise ImagingError('VIDEO_EMPTY', '未从动图文件中读取到有效帧。')
        return frames

    ffmpeg = detect_ffmpeg()
    if not ffmpeg:
        raise ImagingError('FFMPEG_MISSING', '未在系统 PATH 中找到 ffmpeg，请先安装 ffmpeg 以转换视频文件。')

    fps = max(2, min(24, int(fps)))
    max_frames = max(2, min(60, int(max_frames)))
    start_sec = max(0.0, min(300.0, float(start_sec)))
    duration_sec = max(0.4, min(12.0, float(duration_sec)))

    out_dir = work_dir / 'decoded_frames'
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = out_dir / 'frame_%04d.png'

    if on_progress:
        on_progress(f'正在用 ffmpeg 提取参考视频帧（{fps} FPS，最多 {max_frames} 帧）…')

    cmd = [
        ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
        '-ss', f'{start_sec:.2f}', '-t', f'{duration_sec:.2f}',
        '-i', str(video_path),
        '-vf', f'fps={fps},scale=512:512:force_original_aspect_ratio=decrease',
        '-frames:v', str(max_frames),
        str(pattern),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    except subprocess.TimeoutExpired:
        raise ImagingError('FFMPEG_TIMEOUT', 'ffmpeg 解帧超时，请缩短视频截取时长后重试。') from None
    except OSError as exc:
        raise ImagingError('FFMPEG_FAILED', f'无法启动 ffmpeg：{exc}') from None
    if proc.returncode != 0:
        err = (proc.stderr or '').strip()[:200]
        raise ImagingError('FFMPEG_FAILED', f'ffmpeg 解帧失败：{err or "未知错误"}')

    files = sorted(out_dir.glob('frame_*.png'))
    if not files:
        raise ImagingError('VIDEO_EMPTY', '未能从该视频时间段提取出有效画面，请检查起始秒数或视频编码。')
    frames = []
    for f in files:
        with Image.open(f) as im:
            frames.append(im.convert('RGBA'))
    return frames


def align_and_encode_apng(
    frames: list[Image.Image],
    out_apng_path: Path,
    *,
    out_still_path: Path | None = None,
    canvas_size: int = 384,
    fps: int = 6,
    loop_mode: str = 'cycle',
) -> dict:
    """Align all frames to a shared union bounding box (stable foot baseline) and write transparent APNG."""
    if not frames:
        raise ImagingError('NO_FRAMES', '没有可用于合成桌宠动画的帧。')
    canvas_size = max(128, min(512, int(canvas_size)))
    fps = max(1, min(24, int(fps)))
    frame_ms = max(40, int(round(1000 / fps)))

    # Normalize all frames to same source coordinate space first (in case dimensions differ)
    base_w, base_h = frames[0].size
    norm: list[Image.Image] = []
    for im in frames:
        rgba = im.convert('RGBA')
        if rgba.size != (base_w, base_h):
            rgba = rgba.resize((base_w, base_h), Image.Resampling.LANCZOS)
        norm.append(rgba)

    # Compute union non-transparent bounding box across all frames so feet stay rock-solid
    min_x, min_y, max_x, max_y = base_w, base_h, 0, 0
    for im in norm:
        bbox = im.getbbox()
        if bbox:
            min_x = min(min_x, bbox[0])
            min_y = min(min_y, bbox[1])
            max_x = max(max_x, bbox[2])
            max_y = max(max_y, bbox[3])
    if max_x <= min_x or max_y <= min_y:
        # Fallback if matte removed everything — preserve original center crop
        min_x, min_y, max_x, max_y = 0, 0, base_w, base_h

    crop_w = max_x - min_x
    crop_h = max_y - min_y
    margin_x = int(canvas_size * 0.06)
    margin_top = int(canvas_size * 0.06)
    margin_bottom = int(canvas_size * 0.04)
    avail_w = canvas_size - margin_x * 2
    avail_h = canvas_size - margin_top - margin_bottom
    scale = min(avail_w / crop_w, avail_h / crop_h)
    target_w = max(1, int(round(crop_w * scale)))
    target_h = max(1, int(round(crop_h * scale)))
    paste_x = (canvas_size - target_w) // 2
    paste_y = canvas_size - margin_bottom - target_h

    aligned: list[Image.Image] = []
    for im in norm:
        cropped = im.crop((min_x, min_y, max_x, max_y))
        resized = cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)
        canvas = Image.new('RGBA', (canvas_size, canvas_size), (0, 0, 0, 0))
        canvas.paste(resized, (paste_x, paste_y), resized)
        aligned.append(canvas)

    sequence = list(aligned)
    if loop_mode == 'pingpong' and len(aligned) >= 3:
        sequence.extend(frame.copy() for frame in reversed(aligned[1:-1]))

    out_apng_path.parent.mkdir(parents=True, exist_ok=True)
    if len(sequence) == 1:
        sequence[0].save(out_apng_path, format='PNG')
    else:
        sequence[0].save(
            out_apng_path,
            format='PNG',
            save_all=True,
            append_images=sequence[1:],
            duration=frame_ms,
            loop=0,
            disposal=1,  # APNG_DISPOSE_OP_BACKGROUND: clear to transparent before next frame
            blend=0,     # APNG_BLEND_OP_SOURCE: replace canvas directly
        )

    if out_still_path is not None:
        out_still_path.parent.mkdir(parents=True, exist_ok=True)
        aligned[0].save(out_still_path, format='PNG')

    # Build small strip thumbnails (up to 8 keyframes) as data URLs for frame-by-frame UI inspection
    strip_urls: list[str] = []
    step = max(1, len(aligned) // 8) if len(aligned) > 8 else 1
    for idx in range(0, len(aligned), step):
        if len(strip_urls) >= 8:
            break
        thumb = aligned[idx].copy()
        thumb.thumbnail((96, 96), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        thumb.save(buf, format='PNG')
        strip_urls.append('data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii'))

    duration_ms = frame_ms * len(sequence)
    return {
        'canvasSize': canvas_size,
        'sourceFrames': len(aligned),
        'frameCount': len(sequence),
        'fps': fps,
        'durationMs': duration_ms,
        'loopMode': loop_mode,
        'fileSize': out_apng_path.stat().st_size,
        'frameThumbs': strip_urls,
    }


def file_to_data_url(path: Path, mime: str = 'image/png', max_bytes: int = 1_500_000) -> str:
    raw = path.read_bytes()
    if len(raw) > max_bytes:
        # Downscale preview safely if a very long APNG exceeds RPC frame budget; real file stays full-res on disk
        with Image.open(path) as im:
            im.seek(0)
            copy = im.convert('RGBA')
            copy.thumbnail((256, 256), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            copy.save(buf, format='PNG')
            raw = buf.getvalue()
    return f'data:{mime};base64,' + base64.b64encode(raw).decode('ascii')
