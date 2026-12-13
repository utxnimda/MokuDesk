"""Pure-Pillow + optional ffmpeg image/video matting, baseline alignment, and transparent APNG encoder."""
from __future__ import annotations

import base64
from math import ceil, isqrt
import io
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Callable

from PIL import Image, ImageChops, ImageFilter

from .apng import write_apng


MAX_ACTION_BYTES = 32 * 1024 * 1024
DEFAULT_CANVAS = 512
MAX_CANVAS = 768
MASTER_SIZE = 4096
MAX_MASTER_BYTES = 1024 * 1024 * 1024


def canvas_choice(value: int) -> int:
    return MASTER_SIZE if value == MASTER_SIZE else max(128, min(MAX_CANVAS, value))


class FrameFiles:
    """Decode one cached image at a time. Never keep a 4K sequence in memory."""

    def __init__(self, paths: list[Path]):
        self.paths = paths

    def __len__(self) -> int:
        return len(self.paths)

    def __getitem__(self, index: int) -> Image.Image:
        with Image.open(self.paths[index]) as im:
            return im.convert('RGBA')


Frames = list[Image.Image] | FrameFiles


def _frame_budget(canvas_size: int, count: int) -> int:
    """Area per frame before the common crop, bounding the decoded batch at ~256 MiB."""
    return min(max(768, min(canvas_size, MAX_CANVAS) * 2) ** 2, 64 * 1024 * 1024 // max(1, count))


def working_side(canvas_size: int, count: int, size: tuple[int, int]) -> int:
    if canvas_size == MASTER_SIZE:
        return MASTER_SIZE
    pixels = _frame_budget(canvas_size, count)
    return min(isqrt(pixels) * 3 // 2, isqrt(pixels * max(size) // min(size)))


def _exterior(mask: Image.Image) -> Image.Image:
    """Flood 4-connected runs from the top and sides. A bust can touch the bottom edge."""
    w, h = mask.size
    pending = [(0, w)]
    for start in range(w, w * h, w):
        pending.extend(((start, start + 1), (start + w - 1, start + w)))
    remaining = bytearray(mask.tobytes())
    while pending:
        start, end = pending.pop()
        while (x := remaining.find(b'\xff', start, end)) >= 0:
            row = x // w * w
            left = remaining.rfind(b'\0', row, x) + 1
            left = max(row, left)
            right = remaining.find(b'\0', x, row + w)
            if right < 0:
                right = row + w
            remaining[left:right] = bytes(right - left)
            if row:
                pending.append((left - w, right - w))
            if row + w < w * h:
                pending.append((left + w, right + w))
            start = right
    return ImageChops.subtract(mask, Image.frombytes('L', mask.size, bytes(remaining)))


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
    # The lower edges can be almost entirely clothing on a half-length portrait.
    for x in range(0, w, step_x):
        for y in (0, 1):
            if 0 <= y < h:
                r, g, b, a = px[x, y]
                if a > 200:
                    samples.append((r, g, b))
    for y in range(0, max(1, h // 2), step_y):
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
    max_side: int = 1024,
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

    # Pillow computes the distance and alpha in native loops, even on HD video.
    bg = Image.new('RGB', rgba.size, (bg_r, bg_g, bg_b))
    distance = ImageChops.difference(rgba.convert('RGB'), bg).convert('L', (3 / 9, 4 / 9, 2 / 9, 0))
    alpha = rgba.getchannel('A')
    passable = ImageChops.lighter(
        distance.point(lambda d: 255 if d <= tol + feath // 2 else 0),
        alpha.point(lambda a: 255 if a < 16 else 0),
    )
    outside = _exterior(passable)
    # Include one soft boundary pixel, without tunnelling into enclosed ornaments.
    band = outside.filter(ImageFilter.MaxFilter(3))
    if remove_enclosed:
        band = ImageChops.lighter(band, distance.point(lambda d: 255 if d <= max(8, tol - 8) else 0))
    ramp = distance.point(lambda d: 0 if d <= tol else 255 if d >= hi else round(255 * (d - tol) / feath))
    coverage = ImageChops.lighter(ramp, ImageChops.invert(band))
    rgba.putalpha(ImageChops.multiply(alpha, coverage))

    if despill:
        # Operate only on the narrow edge, keeping the opaque interior unchanged.
        edge = ImageChops.subtract(band, coverage.point(lambda c: 255 if not c else 0))
        if mode not in ('green', 'teal', 'purple'):
            edge = ImageChops.multiply(edge, coverage.point(lambda c: 255 if c < 255 else 0))
        pixels, cov = rgba.load(), coverage.load()
        width = rgba.width
        for run in re.finditer(b'\xff+', edge.tobytes()):
            for idx in range(run.start(), run.end()):
                pos = idx % width, idx // width
                r, g, b, a = pixels[pos]
                if not a:
                    continue
                inv = (1 - cov[pos] / 255) * 0.55
                if inv:
                    r, g, b = (max(0, min(255, round((c - key * inv) / (1 - inv))))
                               for c, key in zip((r, g, b), (bg_r, bg_g, bg_b)))
                if mode == 'green' and g > max(r, b):
                    g = max(r, b)
                elif mode == 'teal' and min(g, b) > r:
                    cap = max(r + 24, (g + b) // 2 - 20)
                    g, b = min(g, cap), min(b, cap)
                elif mode == 'purple' and min(r, b) > g:
                    r, b = min(r, g + 24), min(b, g + 24)
                pixels[pos] = r, g, b, a
    return rgba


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
    fps: int = 12,
    max_frames: int = 48,
    canvas_size: int = DEFAULT_CANVAS,
    start_sec: float = 0.0,
    duration_sec: float = 4.0,
    on_progress: Callable[[str], None] | None = None,
) -> Frames:
    """Decode local MP4/WebM/MOV/GIF into bounded RGBA frames using ffmpeg (or Pillow for GIF/APNG)."""
    fps = max(1, min(24, int(fps)))
    max_frames = max(2, min(60, int(max_frames)))
    start_sec = max(0.0, min(300.0, float(start_sec)))
    duration_sec = max(0.4, min(12.0, float(duration_sec)))
    count = min(max_frames, ceil(duration_sec * fps))
    master = canvas_size == MASTER_SIZE
    out_dir = work_dir / ('raw_frames' if master else 'decoded_frames')
    if master:
        out_dir.mkdir(parents=True)
    suffix = video_path.suffix.lower()
    if suffix in ('.gif', '.png', '.apng', '.webp'):
        # Follow the source time line (including uneven holds), skipping an APNG poster.
        frames: Frames = FrameFiles([]) if master else []
        with Image.open(video_path) as im:
            side = working_side(canvas_size, count, im.size)
            t = 0.0
            for idx in range(int(bool(im.info.get('default_image'))), getattr(im, 'n_frames', 1)):
                im.seek(idx)
                im.load()  # WebP exposes the frame duration after decoding.
                t += (im.info.get('duration') or 1000 / fps) / 1000
                while len(frames) < max_frames and len(frames) / fps < duration_sec:
                    if start_sec + len(frames) / fps >= t - 1e-8:
                        break
                    frame = im.convert('RGBA')
                    frame.thumbnail((side, side), Image.Resampling.LANCZOS)
                    if isinstance(frames, FrameFiles):
                        output = out_dir / f'f_{len(frames):04d}.png'
                        frame.save(output, compress_level=2)
                        frames.paths.append(output)
                    else:
                        frames.append(frame)
                if len(frames) == max_frames or len(frames) / fps >= duration_sec:
                    break
        if not frames:
            raise ImagingError('VIDEO_EMPTY', '指定时间段没有动图帧，请检查起始秒数。')
        return frames

    ffmpeg = detect_ffmpeg()
    if not ffmpeg:
        raise ImagingError('FFMPEG_MISSING', '未在系统 PATH 中找到 ffmpeg，请先安装 ffmpeg 以转换视频文件。')

    if not master and out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = out_dir / 'f_%04d.png'

    if on_progress:
        on_progress(f'正在用 ffmpeg 提取参考视频帧（{fps} FPS，最多 {max_frames} 帧）…')

    # The same area limit allows a 1280×720 frame through at 512px output.
    # Fit both axes by one scale factor. Keep small sources at their native size.
    pixels = MASTER_SIZE ** 2 if master else _frame_budget(canvas_size, count)
    cap = MASTER_SIZE if master else isqrt(pixels) * 3 // 2
    scale = f'min(1,min({cap}/max(iw,ih),sqrt({pixels}/(iw*ih))))'
    cmd = [
        ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
        '-ss', f'{start_sec:.2f}', '-t', f'{duration_sec:.2f}',
        '-i', str(video_path),
        '-vf', f"fps={fps},scale='max(1,trunc(iw*{scale}))':'max(1,trunc(ih*{scale}))':flags=lanczos",
        '-frames:v', str(max_frames), '-compression_level', '2',
        str(pattern),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180 if master else 60, check=False)
    except subprocess.TimeoutExpired:
        raise ImagingError('FFMPEG_TIMEOUT', 'ffmpeg 解帧超时，请缩短视频截取时长后重试。') from None
    except OSError as exc:
        raise ImagingError('FFMPEG_FAILED', f'无法启动 ffmpeg：{exc}') from None
    if proc.returncode != 0:
        err = (proc.stderr or '').strip()[:200]
        raise ImagingError('FFMPEG_FAILED', f'ffmpeg 解帧失败：{err or "未知错误"}')

    files = sorted(out_dir.glob('f_*.png'))
    if not files:
        raise ImagingError('VIDEO_EMPTY', '未能从该视频时间段提取出有效画面，请检查起始秒数或视频编码。')
    if master:
        return FrameFiles(files)
    frames = []
    for f in files:
        with Image.open(f) as im:
            frames.append(im.convert('RGBA'))
    return frames


def align_and_encode_apng(
    frames: Frames,
    out_apng_path: Path,
    *,
    out_still_path: Path | None = None,
    canvas_size: int = DEFAULT_CANVAS,
    fps: int = 6,
    loop_mode: str = 'cycle',
    on_frame: Callable[[int, int], None] | None = None,
) -> dict:
    """Align all frames to a shared union bounding box (stable foot baseline) and write transparent APNG."""
    if not frames:
        raise ImagingError('NO_FRAMES', '没有可用于合成桌宠动画的帧。')
    canvas_size = canvas_choice(int(canvas_size))
    fps = max(1, min(24, int(fps)))
    base_w, base_h = frames[0].size

    def source(index: int) -> Image.Image:
        im = frames[index]
        rgba = im if im.mode == 'RGBA' else im.convert('RGBA')
        if rgba.size != (base_w, base_h):
            return rgba.resize((base_w, base_h), Image.Resampling.LANCZOS)
        return rgba

    # One crop across the full loop. Only the bounds survive the first pass.
    min_x, min_y, max_x, max_y = base_w, base_h, 0, 0
    for index in range(len(frames)):
        bbox = source(index).getchannel('A').getbbox()
        if bbox:
            min_x = min(min_x, bbox[0])
            min_y = min(min_y, bbox[1])
            max_x = max(max_x, bbox[2])
            max_y = max(max_y, bbox[3])
    if max_x <= min_x or max_y <= min_y:
        raise ImagingError('EMPTY_MATTE', '去背景后主体完全透明，请降低容差或切换去背景模式。')

    crop_w = max_x - min_x
    crop_h = max_y - min_y

    def align(index: int, size: int) -> Image.Image:
        # Preserve a full-resolution, already framed bust exactly, including its soft edges.
        if size == MASTER_SIZE == base_w == base_h == max_y and crop_h >= size * .94:
            return source(index)
        # Bust portraits end at the source edge and must stay flush with the desktop baseline.
        margin = int(size * 0.06)
        bottom = 0 if max_y == base_h else int(size * 0.04)
        scale = min((size - margin * 2) / crop_w, (size - margin - bottom) / crop_h)
        w, h = max(1, round(crop_w * scale)), max(1, round(crop_h * scale))
        crop = source(index).crop((min_x, min_y, max_x, max_y))
        canvas = Image.new('RGBA', (size, size))
        # Already straight alpha. A second mask would square the opacity.
        canvas.paste(crop.resize((w, h), Image.Resampling.LANCZOS), ((size - w) // 2, size - bottom - h))
        return canvas

    order = list(range(len(frames)))
    if loop_mode == 'pingpong' and len(order) >= 3:
        order.extend(reversed(order[1:-1]))
    ticks = [round(i * 1000 / fps) for i in range(len(order) + 1)]
    delays = [b - a for a, b in zip(ticks, ticks[1:])]
    if ticks[-1] > 60_000:
        raise ImagingError('ACTION_TOO_LONG', '动作超过 60 秒，请提高帧率或减少帧数。')
    out_apng_path.parent.mkdir(parents=True, exist_ok=True)
    master = canvas_size == MASTER_SIZE
    desktop_size = min(MAX_CANVAS, canvas_size)
    extra = {}
    with tempfile.TemporaryDirectory(dir=out_apng_path.parent) as temp:
        output = Path(temp) / 'animation.png'
        master_file = Path(temp) / 'master-4k.png'
        aligned: list[Image.Image] = []
        if master:
            def render():
                for step, index in enumerate(order):
                    if on_frame:
                        on_frame(step, len(order))
                    full = align(index, MASTER_SIZE)
                    if step < len(frames):
                        aligned.append(full.resize((desktop_size, desktop_size), Image.Resampling.LANCZOS))
                    yield full
                    del full

            try:
                write_apng(master_file, render(), size=MASTER_SIZE, durations=delays, max_bytes=MAX_MASTER_BYTES)
            except OverflowError as exc:
                raise ImagingError('MASTER_TOO_LARGE', '4K 母版超过 1 GiB，请缩短动作或减少帧数。') from exc
            extra['masterBytes'] = master_file.stat().st_size
        else:
            aligned = [align(i, desktop_size) for i in range(len(frames))]

        # Only the desktop copy is size-limited by the host. Never shrink the requested master.
        while True:
            if len(order) == 1:
                aligned[0].save(output, format='PNG')
            else:
                aligned[0].save(
                    output, format='PNG', save_all=True, append_images=[aligned[i] for i in order[1:]],
                    duration=delays.copy(), loop=0, disposal=1, blend=0,
                )
            if output.stat().st_size <= MAX_ACTION_BYTES:
                break
            if not master or desktop_size <= 256:
                raise ImagingError('ACTION_TOO_LARGE', '动作超过 32 MiB，请减小画布、缩短截取时间或改用顺序循环。')
            desktop_size = {768: 512, 512: 384, 384: 256}[desktop_size]
            aligned = [im.resize((desktop_size, desktop_size), Image.Resampling.LANCZOS) for im in aligned]

        if out_still_path is not None:
            out_still_path.parent.mkdir(parents=True, exist_ok=True)
            aligned[0].save(out_still_path, format='PNG')
        if master:
            extra['desktopSize'] = desktop_size
            master_file.replace(out_apng_path.with_name(master_file.name))
        output.replace(out_apng_path)

    # Build small strip thumbnails (up to 8 keyframes) as data URLs for frame-by-frame UI inspection
    strip_urls: list[str] = []
    for idx in sample_indices(len(aligned)):
        thumb = aligned[idx].copy()
        thumb.thumbnail((96, 96), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        thumb.save(buf, format='PNG')
        strip_urls.append('data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii'))

    duration_ms = ticks[-1]
    return {
        **extra,
        'canvasSize': canvas_size,
        'sourceWidth': base_w, 'sourceHeight': base_h,
        'subjectWidth': crop_w, 'subjectHeight': crop_h,
        'sourceFrames': len(aligned),
        'frameCount': len(order),
        'fps': fps,
        'durationMs': duration_ms,
        'loopMode': loop_mode,
        'fileSize': out_apng_path.stat().st_size,
        'frameThumbs': strip_urls,
    }


def sample_indices(count: int) -> list[int]:
    if count <= 8:
        return list(range(count))
    return [round(i * (count - 1) / 7) for i in range(8)]


def file_to_data_url(path: Path, *, max_bytes: int, preview_size: int = 256) -> str:
    """Static thumbnails only. Animations are delivered as their original bytes."""
    if path.stat().st_size > max_bytes:
        with Image.open(path) as im:
            im.seek(0)
            copy = im.convert('RGBA')
            copy.thumbnail((preview_size, preview_size), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            copy.save(buf, format='PNG')
            raw = buf.getvalue()
    else:
        raw = path.read_bytes()
    return 'data:image/png;base64,' + base64.b64encode(raw).decode('ascii')
