"""Render jobs into private staging directories, then hand the finished action to publication."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil
import threading
import time

from PIL import Image

from .imaging import (
    ACTION_PRESETS, DEFAULT_CANVAS, MASTER_SIZE, MATTE_MODES, FrameFiles, Frames,
    ImagingError, align_and_encode_apng, canvas_choice, extract_video_frames,
    matte_frame, slice_sprite_sheet, working_side,
)
from .providers import (
    FreeProviderStore, build_default_prompts, generate_free_video, generate_sprite_image,
    load_shared_ai_connection, plan_action_with_shared_ai,
)
from .storage import StudioProviderError
from .uploads import MAX_UPLOAD_VIDEO


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class ActiveJob:
    job_id: str
    project_id: str
    action_id: str
    engine: str
    status: str = 'running'  # running | completed | failed | cancelled
    step: str = '准备中…'
    progress: int = 5
    error: str = ''
    result: dict | None = None
    cancelled: threading.Event = field(default_factory=threading.Event)
    started_at: int = field(default_factory=_now_ms)
    finished_at: int | None = None
    thread: threading.Thread | None = None

    def view(self) -> dict:
        return {
            'jobId': self.job_id,
            'projectId': self.project_id,
            'actionId': self.action_id,
            'engine': self.engine,
            'status': self.status,
            'step': self.step,
            'progress': self.progress,
            'error': self.error,
            'result': self.result,
            'elapsedMs': (self.finished_at or _now_ms()) - self.started_at,
        }

class ActionGenerator:
    def __init__(self, project_dir, free_store: FreeProviderStore, publish):
        self._project_dir = project_dir
        self.free_store = free_store
        self._publish = publish

    def matte(
        self,
        *,
        project_id: str,
        action_id: str,
        raw_frames: Frames,
        source_kind: str,
        raw_source_file: str,
        matte_mode: str,
        tolerance: int,
        feather: int,
        despill: bool,
        remove_enclosed: bool,
        fps: int,
        loop_mode: str,
        canvas_size: int,
        cols: int = 3,
        rows: int = 2,
        prompt_used: str = '',
        engine_used: str,
        stage: Path,
        job: ActiveJob | None = None,
        cache_frames: bool = True,
    ) -> dict:
        pdir = self._project_dir(project_id)
        adir = pdir / 'actions' / action_id
        side = working_side(canvas_size, len(raw_frames), raw_frames[0].size)
        master = canvas_size == MASTER_SIZE
        matted: Frames = FrameFiles([]) if master else []
        raw_dir = stage / 'raw_frames'
        if cache_frames:
            raw_dir.mkdir(exist_ok=True)
        if master:
            (stage / 'matted').mkdir()

        def progress(step: str, percent: int) -> None:
            if job:
                if job.cancelled.is_set():
                    raise ImagingError('CANCELLED', '已取消动作生成。')
                job.progress = max(job.progress, percent)
                job.step = step

        for idx in range(len(raw_frames)):
            progress(f'正在处理原始帧 {idx + 1}/{len(raw_frames)}…', 75 + idx * 10 // len(raw_frames))
            if isinstance(matted, FrameFiles) and isinstance(raw_frames, FrameFiles) and matte_mode == 'none':
                # Already transparent; use cached pixels directly without another full-size copy.
                matted.paths.append(raw_frames.paths[idx])
                continue
            im = raw_frames[idx]
            if cache_frames and not isinstance(raw_frames, FrameFiles):
                im.save(raw_dir / f'f_{idx:03d}.png', format='PNG', compress_level=2)
            frame = matte_frame(
                im, mode=matte_mode, tolerance=tolerance, feather=feather,
                despill=despill, remove_enclosed=remove_enclosed, max_side=side,
            )
            if isinstance(matted, FrameFiles):
                path = stage / 'matted' / f'f_{idx:03d}.png'
                frame.save(path, compress_level=2)
                matted.paths.append(path)
                del frame
            else:
                matted.append(frame)
        progress('正在对齐并编码透明动图…', 86)
        apng_path = adir / f'{action_id}.png'
        still_path = adir / 'still.png'
        stats = align_and_encode_apng(
            matted,
            stage / apng_path.name,
            out_still_path=stage / still_path.name,
            on_frame=lambda i, n: progress(f'正在编码 4K 母版 {i + 1}/{n}…', 88 + i * 11 // n),
            canvas_size=canvas_size,
            fps=fps,
            loop_mode=loop_mode,
        )
        now = _now_ms()
        meta = {
            'sourceKind': source_kind,
            'rawSourceFile': raw_source_file,
            'engine': engine_used,
            'prompt': prompt_used[:1500],
            'cols': cols,
            'rows': rows,
            'matte': {
                'mode': matte_mode,
                'tolerance': int(tolerance),
                'feather': int(feather),
                'despill': bool(despill),
                'removeEnclosed': bool(remove_enclosed),
            },
            **{key: value for key, value in stats.items() if key != 'frameThumbs'},
            'updatedAt': now,
        }
        updates = [apng_path, still_path]
        if master:
            updates.append(adir / 'master-4k.png')
        if cache_frames:
            updates.append(adir / 'raw_frames')
        if job and job.engine != 'rematte':
            updates.append(adir / raw_source_file)
        return self._publish(project_id, action_id, meta, stage, updates, stats['frameThumbs'], job)

    def execute(self, job: ActiveJob, p: dict, local_upload: Path | None, adir: Path) -> dict:
        project_id = job.project_id
        action_id = job.action_id
        engine = job.engine
        pdir = self._project_dir(project_id)
        char_path = pdir / 'character.png'

        cols = max(2, min(6, int(p.get('cols') or 3)))
        rows = max(1, min(4, int(p.get('rows') or 2)))
        matte_mode = str(p.get('matteMode') or ('green' if engine in ('shared_sprite', 'free_image') else 'auto'))
        if matte_mode not in MATTE_MODES:
            matte_mode = 'auto'
        tolerance = max(4, min(140, int(p.get('tolerance') or 46)))
        feather = max(0, min(80, int(p.get('feather', 20))))
        despill = bool(p.get('despill', True))
        remove_enclosed = bool(p.get('removeEnclosed', False))
        fps = max(1, min(24, int(p.get('fps') or (12 if engine in ('free_video', 'local_video') else 6))))
        loop_mode = str(p.get('loopMode') or ACTION_PRESETS[action_id]['defaultLoop'])
        if loop_mode not in ('cycle', 'pingpong'):
            loop_mode = 'cycle'
        canvas_size = canvas_choice(int(p.get('canvasSize') or DEFAULT_CANVAS))
        action_hint = str(p.get('actionHint') or '').strip()
        custom_prompt = str(p.get('customPrompt') or '').strip()
        text_model = str(p.get('textModel') or '').strip()
        use_ai_plan = bool(p.get('useAiPlan', True))

        def set_step(msg: str, pct: int) -> None:
            job.step = msg
            job.progress = pct

        if engine == 'local_sprite':
            assert local_upload is not None
            set_step('正在切分精灵表动作帧…', 30)
            saved_sheet = adir / 'raw_sheet.png'
            with Image.open(local_upload) as im:
                sheet = im.convert('RGBA')
                sheet.save(saved_sheet, format='PNG')
            frames = slice_sprite_sheet(sheet, cols, rows)
            set_step(f'正在智能去背景并对齐 {len(frames)} 帧脚底基线…', 70)
            return self.matte(stage=adir, job=job,
                project_id=project_id, action_id=action_id, raw_frames=frames,
                source_kind='sprite', raw_source_file='raw_sheet.png',
                matte_mode=matte_mode, tolerance=tolerance, feather=feather,
                despill=despill, remove_enclosed=remove_enclosed,
                fps=fps, loop_mode=loop_mode, canvas_size=canvas_size,
                cols=cols, rows=rows, engine_used='local_sprite',
            )

        if engine == 'local_video':
            assert local_upload is not None
            saved_vid = adir / f'raw_video{local_upload.suffix.lower() or ".mp4"}'
            if local_upload.stat().st_size > MAX_UPLOAD_VIDEO and canvas_size != MASTER_SIZE:
                raise StudioProviderError('UPLOAD_TOO_LARGE', '超过 32 MiB 的视频请使用 4K 母版模式。')
            shutil.copyfile(local_upload, saved_vid)
            set_step('正在解析本地参考视频帧…', 25)
            frames = extract_video_frames(
                saved_vid, adir,
                fps=fps,
                canvas_size=canvas_size, max_frames=max(4, min(48, int(p.get('maxFrames') or 48))),
                start_sec=float(p.get('startSec') or 0.0),
                duration_sec=float(p.get('durationSec') or 4.0),
                on_progress=lambda m: set_step(m, 45),
            )
            set_step(f'正在对 {len(frames)} 帧视频画面透明抠图并封装 APNG…', 75)
            return self.matte(stage=adir, job=job,
                project_id=project_id, action_id=action_id, raw_frames=frames,
                source_kind='video', raw_source_file=saved_vid.name,
                matte_mode=matte_mode, tolerance=tolerance, feather=feather,
                despill=despill, remove_enclosed=remove_enclosed,
                fps=fps, loop_mode=loop_mode, canvas_size=canvas_size,
                engine_used='local_video',
            )

        # Build or AI-plan the prompt
        prompt = custom_prompt
        if not prompt:
            if use_ai_plan and text_model:
                set_step(f'正在调用 MokuDesk 通用 AI（{text_model}）分析角色并编排动作分镜…', 18)
                plan = plan_action_with_shared_ai(char_path, action_id, action_hint, cols, rows, matte_mode, text_model, job.cancelled)
            else:
                plan = build_default_prompts(action_id, action_hint, cols, rows, matte_mode)
            prompt = plan['videoPrompt'] if engine == 'free_video' else plan['spritePrompt']

        if engine == 'shared_sprite':
            api = load_shared_ai_connection()
            image_model = str(p.get('imageModel') or api.model or '').strip()
            if not image_model:
                raise StudioProviderError('IMAGE_MODEL_REQUIRED', '请先选择或填写用于生成动作精灵表的图像模型 ID（如 gpt-image-1 / gemini-2.5-flash-image）。')
            api_mode = str(p.get('apiMode') or 'edits')
            if api_mode not in ('edits', 'chat_image', 'generations'):
                api_mode = 'edits'
            sheet = generate_sprite_image(
                base_url=api.base_url, api_key=api.api_key, model=image_model, proxy_url=api.proxy_url,
                image_size=str(p.get('imageSize') or '1024x1024'),
                image_path=char_path, prompt=prompt, api_mode=api_mode,
                cancelled=job.cancelled, on_progress=lambda m: set_step(m, 45),
            )
            saved_sheet = adir / 'raw_sheet.png'
            sheet.save(saved_sheet, format='PNG')
            set_step(f'正在切分 {cols}×{rows} 精灵表并抠图对齐…', 75)
            frames = slice_sprite_sheet(sheet, cols, rows)
            return self.matte(stage=adir, job=job,
                project_id=project_id, action_id=action_id, raw_frames=frames,
                source_kind='sprite', raw_source_file='raw_sheet.png',
                matte_mode=matte_mode, tolerance=tolerance, feather=feather,
                despill=despill, remove_enclosed=remove_enclosed,
                fps=fps, loop_mode=loop_mode, canvas_size=canvas_size,
                cols=cols, rows=rows, prompt_used=prompt,
                engine_used=f'shared:{image_model}',
            )

        if engine == 'free_image':
            preset_id = str(p.get('presetId') or 'siliconflow')
            model_override = str(p.get('freeModel') or '').strip() or None
            base_url, api_key, model = self.free_store.resolve_runtime(preset_id, model_override)
            api_mode = str(p.get('apiMode') or 'generations')
            if api_mode not in ('edits', 'chat_image', 'generations'):
                api_mode = 'generations'
            sheet = generate_sprite_image(
                base_url=base_url, api_key=api_key, model=model,
                image_path=char_path, prompt=prompt, api_mode=api_mode,
                cancelled=job.cancelled, on_progress=lambda m: set_step(m, 45),
            )
            saved_sheet = adir / 'raw_sheet.png'
            sheet.save(saved_sheet, format='PNG')
            set_step(f'正在切分 {cols}×{rows} 精灵表并透明抠图…', 75)
            frames = slice_sprite_sheet(sheet, cols, rows)
            return self.matte(stage=adir, job=job,
                project_id=project_id, action_id=action_id, raw_frames=frames,
                source_kind='sprite', raw_source_file='raw_sheet.png',
                matte_mode=matte_mode, tolerance=tolerance, feather=feather,
                despill=despill, remove_enclosed=remove_enclosed,
                fps=fps, loop_mode=loop_mode, canvas_size=canvas_size,
                cols=cols, rows=rows, prompt_used=prompt,
                engine_used=f'{preset_id}:{model}',
            )

        # engine == 'free_video' (Zhipu cogvideox-flash / SiliconFlow Wan2.1-I2V)
        preset_id = str(p.get('presetId') or 'zhipu')
        model_override = str(p.get('freeModel') or '').strip() or None
        base_url, api_key, model = self.free_store.resolve_runtime(preset_id, model_override)
        saved_vid = adir / 'raw_video.mp4'
        generate_free_video(
            preset_id=preset_id, base_url=base_url, api_key=api_key, model=model,
            image_path=char_path, prompt=prompt, out_video_path=saved_vid,
            cancelled=job.cancelled, on_progress=lambda m: set_step(m, 45),
        )
        set_step('参考视频已下载，正在用 ffmpeg 解帧…', 68)
        frames = extract_video_frames(
            saved_vid, adir,
            fps=fps,
            canvas_size=canvas_size, max_frames=max(4, min(48, int(p.get('maxFrames') or 48))),
            start_sec=float(p.get('startSec') or 0.0),
            duration_sec=float(p.get('durationSec') or 4.0),
            on_progress=lambda m: set_step(m, 76),
        )
        set_step(f'正在对 {len(frames)} 帧参考视频透明抠图并合成 APNG…', 88)
        return self.matte(stage=adir, job=job,
            project_id=project_id, action_id=action_id, raw_frames=frames,
            source_kind='video', raw_source_file='raw_video.mp4',
            matte_mode=matte_mode, tolerance=tolerance, feather=feather,
            despill=despill, remove_enclosed=remove_enclosed,
            fps=fps, loop_mode=loop_mode, canvas_size=canvas_size,
            prompt_used=prompt, engine_used=f'{preset_id}:{model}',
        )
