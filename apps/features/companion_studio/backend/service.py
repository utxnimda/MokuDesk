"""Companion Studio worker service: character projects, chunked uploads, AI/free/local action generation, re-matting, and MokuDesk companion export."""
from __future__ import annotations

import atexit
import base64
from dataclasses import dataclass, field
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from uuid import uuid4

from PIL import Image

from opendesk_worker.ai import SharedAI
from opendesk_worker.ai_errors import AiError
from opendesk_worker.ai_storage import MISSING, config_lock, read_json, write_json
from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodRegistry, MethodResult

from .imaging import (
    ACTION_PRESETS,
    DEFAULT_CANVAS,
    MAX_ACTION_BYTES,
    MASTER_SIZE,
    FrameFiles,
    Frames,
    canvas_choice,
    MATTE_MODES,
    VALID_ACTIONS,
    ImagingError,
    align_and_encode_apng,
    detect_ffmpeg,
    extract_video_frames,
    file_to_data_url,
    matte_frame,
    sample_indices,
    slice_sprite_sheet,
    working_side,
)
from .providers import (
    FREE_PRESETS,
    FreeProviderStore,
    StudioProviderError,
    build_default_prompts,
    generate_free_video,
    generate_sprite_image,
    list_shared_ai_models,
    load_shared_ai_connection,
    plan_action_with_shared_ai,
)


INLINE_PREVIEW = 256 * 1024
PREVIEW_CHUNK = 512 * 1024
MAX_PROJECTS = 32
MAX_UPLOAD_IMAGE = 10 * 1024 * 1024
MAX_UPLOAD_VIDEO = 32 * 1024 * 1024
MAX_UPLOAD_4K = 512 * 1024 * 1024
MAX_CHUNK_B64 = 56 * 1024
_ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')
_EXT_BY_KIND = {
    'character': {'.png', '.jpg', '.jpeg', '.webp'},
    'sprite': {'.png', '.jpg', '.jpeg', '.webp'},
    'video': {'.mp4', '.webm', '.mov', '.gif', '.png', '.apng', '.webp'},
}


def _public_meta(meta: dict, directory: Path) -> dict:
    if meta.get('canvasSize') != MASTER_SIZE:
        return meta
    # Keep stored metadata portable across a data directory move.
    master = directory / 'master-4k.png'
    return {**meta, 'masterPath': str(master) if master.is_file() else ''}


def _revision(st: os.stat_result) -> str:
    return f'{st.st_ino:x}-{st.st_size:x}-{st.st_mtime_ns:x}'


def _preview_payload(apng: Path, still: Path) -> dict:
    # Keep the combined RPC (character, thumbnails, still, animation and metadata) under 2 MiB.
    with apng.open('rb') as stream:
        st = os.fstat(stream.fileno())
        url = ''
        if st.st_size <= INLINE_PREVIEW:
            url = 'data:image/png;base64,' + base64.b64encode(stream.read()).decode('ascii')
    return {
        'previewUrl': url, 'previewBytes': st.st_size, 'previewRevision': _revision(st),
        'stillUrl': file_to_data_url(still, max_bytes=INLINE_PREVIEW) if still.is_file() else '',
    }


def _now_ms() -> int:
    return int(time.time() * 1000)


def _slug_for_pet(raw_id: str) -> str:
    cleaned = re.sub(r'[^a-z0-9-]+', '-', raw_id.lower()).strip('-')
    if not cleaned:
        cleaned = uuid4().hex[:8]
    if not cleaned.startswith('custom-'):
        cleaned = f'custom-{cleaned}'
    return cleaned[:64].rstrip('-')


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


class CompanionStudioService:
    def __init__(self, data_dir: Path, *, free_store: FreeProviderStore | None = None):
        if not data_dir.is_absolute():
            raise StudioProviderError('DATA_DIR', '桌宠工坊数据目录必须是绝对路径。')
        data_dir.mkdir(parents=True, exist_ok=True)
        self.root = data_dir
        self._projects_file = data_dir / 'projects.json'
        self._projects_lock = data_dir / 'projects.lock'
        self._uploads_dir = data_dir / 'uploads'
        self._projects_dir = data_dir / 'projects'
        self._exports_dir = data_dir / 'companion-exports'
        self.free_store = free_store if free_store is not None else FreeProviderStore(data_dir)
        self._mem_lock = threading.RLock()
        self._uploads: dict[str, dict] = {}
        self._jobs: dict[str, ActiveJob] = {}
        self._closed = False

    def close(self) -> None:
        with self._mem_lock:
            self._closed = True
            for job in self._jobs.values():
                job.cancelled.set()

    # ---------- Project persistence ----------

    def _read_projects(self) -> dict:
        data = read_json(self._projects_file, 2 * 1024 * 1024)
        if data is MISSING or not isinstance(data, dict) or data.get('schemaVersion') != 1:
            return {'schemaVersion': 1, 'projects': []}
        return data

    def _write_projects(self, state: dict) -> None:
        write_json(self._projects_file, state)

    def _project_dir(self, project_id: str) -> Path:
        if not _ID_RE.match(project_id):
            raise StudioProviderError('INVALID_PROJECT', '无效的桌宠工程 ID。')
        return self._projects_dir / project_id

    def _project_public(self, proj: dict, *, compact: bool = False) -> dict:
        pdir = self._project_dir(proj['id'])
        char_file = proj.get('characterFile')
        char_url = ''
        preview_error = ''
        if char_file and (pdir / char_file).is_file():
            try:
                char_url = file_to_data_url(
                    pdir / char_file, max_bytes=16_000 if compact else 450_000,
                    preview_size=64 if compact else 256,
                )
            except OSError:
                preview_error = '无法加载角色缩略图，请检查角色原图。'
        actions_out = {}
        for act_id, meta in (proj.get('actions') or {}).items():
            apng = pdir / 'actions' / act_id / f'{act_id}.png'
            if apng.is_file():
                actions_out[act_id] = {
                    **_public_meta(meta, apng.parent),
                    'actionId': act_id,
                    'ready': True,
                    'hasRawSource': bool(meta.get('rawSourceFile') and (pdir / 'actions' / act_id / meta['rawSourceFile']).exists()),
                }
        return {
            'id': proj['id'],
            'petId': proj['petId'],
            'label': proj['label'],
            'description': proj.get('description', ''),
            'primaryAction': proj.get('primaryAction'),
            'characterPreviewUrl': char_url,
            'characterPreviewError': preview_error,
            'hasCharacter': bool(char_url),
            'actions': actions_out,
            'createdAt': proj.get('createdAt', 0),
            'updatedAt': proj.get('updatedAt', 0),
        }

    def _shared_ai_summary(self) -> dict:
        try:
            pub = SharedAI().public()
            return {
                'provider': pub.get('provider', 'api'),
                'baseUrl': pub.get('baseUrl', ''),
                'model': pub.get('model', ''),
                'configured': bool(pub.get('provider') == 'api' and pub.get('configured')),
            }
        except AiError as exc:
            return {'provider': 'api', 'baseUrl': '', 'model': '', 'configured': False, 'error': str(exc)}

    def bootstrap(self, _params: dict) -> dict:
        with config_lock(self._projects_lock):
            state = self._read_projects()
            projects = [self._project_public(p, compact=True) for p in state.get('projects', [])]
        return {
            'sharedAi': self._shared_ai_summary(),
            'freeProviders': self.free_store.public(),
            'ffmpegAvailable': bool(detect_ffmpeg()),
            'actionPresets': ACTION_PRESETS,
            'matteModes': list(MATTE_MODES),
            'projects': projects,
        }

    def models_shared(self, _params: dict) -> dict:
        return list_shared_ai_models()

    def free_save(self, p: dict) -> dict:
        return self.free_store.save(
            str(p['presetId']),
            base_url=p.get('baseUrl'),
            model=p.get('model'),
            api_key=p.get('apiKey'),
        )

    def free_clear(self, p: dict) -> dict:
        return self.free_store.clear_key(str(p['presetId']))

    # ---------- Chunked uploads (fits safely within 64 KiB RPC frame limit) ----------

    def upload_begin(self, p: dict) -> dict:
        kind = str(p.get('kind') or '')
        if kind not in _EXT_BY_KIND:
            raise StudioProviderError('INVALID_UPLOAD_KIND', '不支持的上传类型。')
        file_name = Path(str(p.get('fileName') or 'upload.png')).name
        ext = Path(file_name).suffix.lower() or '.png'
        if ext not in _EXT_BY_KIND[kind]:
            raise StudioProviderError('INVALID_FILE_TYPE', f'不支持的文件格式：{ext}')
        total_bytes = int(p.get('totalBytes') or 0)
        limit = MAX_UPLOAD_IMAGE
        if kind == 'video':
            limit = MAX_UPLOAD_4K if p.get('canvasSize') == MASTER_SIZE else MAX_UPLOAD_VIDEO
        if total_bytes <= 0 or total_bytes > limit:
            raise StudioProviderError('UPLOAD_TOO_LARGE', f'文件大小超出上限（最大 {limit // (1024 * 1024)} MB）。')
        upload_id = 'up_' + uuid4().hex[:16]
        self._uploads_dir.mkdir(parents=True, exist_ok=True)
        path = self._uploads_dir / f'{upload_id}{ext}'
        path.write_bytes(b'')
        with self._mem_lock:
            self._uploads[upload_id] = {
                'id': upload_id,
                'kind': kind,
                'ext': ext,
                'path': path,
                'limit': limit,
                'written': 0,
            }
        return {'uploadId': upload_id}

    def upload_chunk(self, p: dict) -> dict:
        upload_id = str(p.get('uploadId') or '')
        chunk_b64 = str(p.get('dataBase64') or '')
        if len(chunk_b64) > MAX_CHUNK_B64:
            raise StudioProviderError('CHUNK_TOO_LARGE', '单个上传分片过大。')
        with self._mem_lock:
            meta = self._uploads.get(upload_id)
            if not meta:
                raise StudioProviderError('UPLOAD_NOT_FOUND', '上传会话不存在或已结束。')
            try:
                raw = base64.b64decode(chunk_b64, validate=True)
            except Exception:
                raise StudioProviderError('INVALID_CHUNK', '上传分片 Base64 编码无效。') from None
            if meta['written'] + len(raw) > meta['limit']:
                raise StudioProviderError('UPLOAD_TOO_LARGE', '文件总大小超出限制。')
            with open(meta['path'], 'ab') as fh:
                fh.write(raw)
            meta['written'] += len(raw)
            return {'uploadId': upload_id, 'written': meta['written']}

    def upload_finish(self, p: dict) -> dict:
        upload_id = str(p.get('uploadId') or '')
        with self._mem_lock:
            meta = self._uploads.get(upload_id)
            if not meta:
                raise StudioProviderError('UPLOAD_NOT_FOUND', '上传会话不存在。')
            path: Path = meta['path']
            kind = meta['kind']
        if kind in ('character', 'sprite'):
            try:
                with Image.open(path) as im:
                    im.verify()
            except Exception:
                path.unlink(missing_ok=True)
                with self._mem_lock:
                    self._uploads.pop(upload_id, None)
                raise StudioProviderError('INVALID_IMAGE', '上传的图片文件损坏或不受支持。') from None
        return {'uploadId': upload_id, 'kind': kind, 'bytes': path.stat().st_size}

    def _consume_upload(self, upload_id: str, expected_kind: str) -> Path:
        with self._mem_lock:
            meta = self._uploads.pop(upload_id, None)
        if not meta or meta['kind'] != expected_kind or not Path(meta['path']).is_file():
            raise StudioProviderError('UPLOAD_NOT_FOUND', '找不到已上传的临时文件，请重新上传。')
        return Path(meta['path'])

    # ---------- Project CRUD ----------

    def project_create(self, p: dict) -> dict:
        label = str(p.get('label') or '').strip()
        if not label or len(label) > 48:
            raise StudioProviderError('INVALID_LABEL', '请输入 1–48 字的角色名称。')
        description = str(p.get('description') or '由单张立绘生成动作的自定义桌宠。').strip()[:240]
        upload_id = str(p.get('uploadId') or '')
        src_path = self._consume_upload(upload_id, 'character')

        project_id = 'proj_' + uuid4().hex[:10]
        pet_id = _slug_for_pet(str(p.get('petId') or f'pet-{uuid4().hex[:6]}'))
        pdir = self._project_dir(project_id)
        pdir.mkdir(parents=True, exist_ok=True)

        # Normalize character reference to clean PNG <= 1024px
        char_out = pdir / 'character.png'
        with Image.open(src_path) as im:
            rgba = im.convert('RGBA')
            if max(rgba.size) > 1024:
                rgba.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            rgba.save(char_out, format='PNG')
        src_path.unlink(missing_ok=True)

        now = _now_ms()
        entry = {
            'id': project_id,
            'petId': pet_id,
            'label': label,
            'description': description,
            'characterFile': 'character.png',
            'primaryAction': None,
            'actions': {},
            'createdAt': now,
            'updatedAt': now,
        }
        with config_lock(self._projects_lock):
            state = self._read_projects()
            projects = list(state.get('projects') or [])
            if len(projects) >= MAX_PROJECTS:
                raise StudioProviderError('PROJECT_LIMIT', f'最多保留 {MAX_PROJECTS} 个桌宠工程，请先删除旧工程。')
            projects.insert(0, entry)
            state['projects'] = projects
            self._write_projects(state)
        return self._project_public(entry)

    def project_update(self, p: dict) -> dict:
        project_id = str(p.get('projectId') or '')
        with config_lock(self._projects_lock):
            state = self._read_projects()
            proj = next((item for item in state.get('projects', []) if item['id'] == project_id), None)
            if not proj:
                raise StudioProviderError('PROJECT_NOT_FOUND', '找不到该桌宠工程。')
            if 'label' in p:
                label = str(p['label'] or '').strip()
                if not label or len(label) > 48:
                    raise StudioProviderError('INVALID_LABEL', '角色名称需为 1–48 字。')
                proj['label'] = label
            if 'description' in p:
                proj['description'] = str(p['description'] or '').strip()[:240]
            if 'primaryAction' in p:
                pa = p['primaryAction']
                if pa is None or pa == '':
                    proj['primaryAction'] = None
                elif pa in ('walk', 'wave', 'thinking') and pa in (proj.get('actions') or {}):
                    proj['primaryAction'] = pa
                else:
                    raise StudioProviderError('INVALID_PRIMARY', '主点击动作必须为已生成的行走/挥手/思考动作。')
            proj['updatedAt'] = _now_ms()
            self._write_projects(state)
            return self._project_public(proj)

    def project_delete(self, p: dict) -> dict:
        project_id = str(p.get('projectId') or '')
        with config_lock(self._projects_lock):
            state = self._read_projects()
            before = len(state.get('projects', []))
            state['projects'] = [item for item in state.get('projects', []) if item['id'] != project_id]
            if len(state['projects']) == before:
                raise StudioProviderError('PROJECT_NOT_FOUND', '找不到该桌宠工程。')
            self._write_projects(state)
        shutil.rmtree(self._project_dir(project_id), ignore_errors=True)
        return {'deleted': project_id}

    # ---------- AI Action Prompt Blueprint ----------

    def plan_prompt(self, p: dict) -> dict:
        project_id = str(p.get('projectId') or '')
        action_id = str(p.get('actionId') or 'idle')
        if action_id not in VALID_ACTIONS:
            raise StudioProviderError('INVALID_ACTION', '不支持的动作类型。')
        cols = max(2, min(6, int(p.get('cols') or 3)))
        rows = max(1, min(4, int(p.get('rows') or 2)))
        bg_mode = str(p.get('matteMode') or 'green')
        action_hint = str(p.get('actionHint') or '').strip()
        text_model = str(p.get('textModel') or '').strip()
        use_ai = bool(p.get('useSharedAi', True))

        pdir = self._project_dir(project_id)
        char_path = pdir / 'character.png'
        if not char_path.is_file():
            raise StudioProviderError('CHARACTER_MISSING', '找不到该工程的角色参考图。')
        if not use_ai:
            return build_default_prompts(action_id, action_hint, cols, rows, bg_mode)
        return plan_action_with_shared_ai(char_path, action_id, action_hint, cols, rows, bg_mode, text_model, threading.Event())

    # ---------- Async Generation Jobs ----------

    def job_start(self, p: dict) -> dict:
        project_id = str(p.get('projectId') or '')
        action_id = str(p.get('actionId') or 'idle')
        engine = str(p.get('engine') or '')
        if action_id not in VALID_ACTIONS:
            raise StudioProviderError('INVALID_ACTION', '不支持的动作类型。')
        if engine not in ('shared_sprite', 'free_image', 'free_video', 'local_video', 'local_sprite', 'rematte'):
            raise StudioProviderError('INVALID_ENGINE', f'不支持的生成引擎：{engine}')

        pdir = self._project_dir(project_id)
        if not (pdir / 'character.png').is_file():
            raise StudioProviderError('PROJECT_NOT_FOUND', '找不到该工程或角色原图。')

        # Consume any local upload synchronously on start so validation errors surface immediately
        local_upload_path: Path | None = None
        if engine == 'local_video':
            local_upload_path = self._consume_upload(str(p.get('uploadId') or ''), 'video')
        elif engine == 'local_sprite':
            local_upload_path = self._consume_upload(str(p.get('uploadId') or ''), 'sprite')

        job_id = 'job_' + uuid4().hex[:12]
        job = ActiveJob(job_id=job_id, project_id=project_id, action_id=action_id, engine=engine)
        params_copy = dict(p)

        def runner() -> None:
            try:
                if engine == 'rematte':
                    job.step = '正在读取原始帧并重新抠图…'
                    job.progress = 25
                    result = self.action_rematte(params_copy, job=job)
                else:
                    with tempfile.TemporaryDirectory(dir=pdir) as stage:
                        result = self._execute_job(job, params_copy, local_upload_path, Path(stage))
                job.result = result
                job.progress = 100
                job.step = '动作已生成并完成透明封装'
                job.status = 'completed'
            except (StudioProviderError, ImagingError, AiError) as exc:
                if job.cancelled.is_set():
                    job.status = 'cancelled'
                    job.step = '已取消生成'
                else:
                    job.status = 'failed'
                    job.error = str(exc)
                    job.step = '生成失败'
            except OSError as exc:
                job.status = 'failed'
                job.error = f'素材读写失败（{type(exc).__name__}），请检查文件、可用空间和读写权限。'
                job.step = '生成失败'
            except Exception as exc:
                job.status = 'failed'
                job.error = f'生成过程异常（{type(exc).__name__}）。'
                job.step = '生成失败'
            finally:
                job.finished_at = _now_ms()
                if local_upload_path is not None:
                    local_upload_path.unlink(missing_ok=True)

        thread = threading.Thread(target=runner, name=f'studio-{job_id}', daemon=True)
        job.thread = thread
        with self._mem_lock:
            # Prune old finished jobs
            if len(self._jobs) > 24:
                done_ids = [k for k, v in self._jobs.items() if v.status != 'running']
                for old_id in done_ids[:-12]:
                    self._jobs.pop(old_id, None)
            self._jobs[job_id] = job
        thread.start()
        return job.view()

    def job_poll(self, p: dict) -> dict:
        job_id = str(p.get('jobId') or '')
        with self._mem_lock:
            job = self._jobs.get(job_id)
            if not job:
                raise StudioProviderError('JOB_NOT_FOUND', '找不到该生成任务。')
            return job.view()

    def job_cancel(self, p: dict) -> dict:
        job_id = str(p.get('jobId') or '')
        with self._mem_lock:
            job = self._jobs.get(job_id)
            if not job:
                raise StudioProviderError('JOB_NOT_FOUND', '找不到该生成任务。')
            job.cancelled.set()
            if job.status == 'running':
                job.step = '正在取消…'
            return job.view()

    def _matte_and_commit_action(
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
        with config_lock(self._projects_lock):
            state = self._read_projects()
            proj = next((item for item in state.get('projects', []) if item['id'] == project_id), None)
            if not proj:
                raise StudioProviderError('PROJECT_NOT_FOUND', '桌宠工程已被删除。')
            if job and job.cancelled.is_set():
                raise ImagingError('CANCELLED', '已取消动作生成。')
            adir.mkdir(parents=True, exist_ok=True)
            # Only publish a completely encoded, size-checked action. Preserve the prior
            # raw source and frame cache on rejected output, cancellation or write error.
            updates = [apng_path, still_path]
            if master:
                updates.append(adir / 'master-4k.png')
            if cache_frames:
                updates.append(adir / 'raw_frames')
            if job and job.engine != 'rematte':
                updates.append(adir / raw_source_file)
            backups = stage / 'previous'
            backups.mkdir()
            actions = dict(proj.get('actions') or {})
            actions[action_id] = meta
            proj['actions'] = actions
            if action_id in ('wave', 'thinking', 'walk') and not proj.get('primaryAction'):
                proj['primaryAction'] = action_id
            proj['updatedAt'] = now
            published: list[Path] = []
            try:
                for dest in updates:
                    if dest.exists():
                        dest.replace(backups / dest.name)
                    (stage / dest.name).replace(dest)
                    published.append(dest)
                self._write_projects(state)
            except Exception:
                for dest in reversed(published):
                    dest.replace(stage / dest.name)
                for backup in backups.iterdir():
                    backup.replace(adir / backup.name)
                raise
            pub_proj = self._project_public(proj)

        return {
            'project': pub_proj,
            'actionId': action_id,
            **_preview_payload(apng_path, still_path),
            'frameThumbs': stats['frameThumbs'],
            'meta': _public_meta(meta, adir),
        }

    def _execute_job(self, job: ActiveJob, p: dict, local_upload: Path | None, adir: Path) -> dict:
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
            return self._matte_and_commit_action(stage=adir, job=job,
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
            return self._matte_and_commit_action(stage=adir, job=job,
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
            return self._matte_and_commit_action(stage=adir, job=job,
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
            return self._matte_and_commit_action(stage=adir, job=job,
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
        return self._matte_and_commit_action(stage=adir, job=job,
            project_id=project_id, action_id=action_id, raw_frames=frames,
            source_kind='video', raw_source_file='raw_video.mp4',
            matte_mode=matte_mode, tolerance=tolerance, feather=feather,
            despill=despill, remove_enclosed=remove_enclosed,
            fps=fps, loop_mode=loop_mode, canvas_size=canvas_size,
            prompt_used=prompt, engine_used=f'{preset_id}:{model}',
        )

    # ---------- Zero-Cost Re-Matte & Preview ----------

    def action_rematte(self, p: dict, *, job: ActiveJob | None = None) -> dict:
        project_id = str(p.get('projectId') or '')
        action_id = str(p.get('actionId') or '')
        if action_id not in VALID_ACTIONS:
            raise StudioProviderError('INVALID_ACTION', '不支持的动作类型。')
        pdir = self._project_dir(project_id)
        adir = pdir / 'actions' / action_id
        with config_lock(self._projects_lock):
            state = self._read_projects()
            proj = next((item for item in state.get('projects', []) if item['id'] == project_id), None)
            if not proj or action_id not in (proj.get('actions') or {}):
                raise StudioProviderError('ACTION_NOT_FOUND', '该动作尚未生成，无法重新抠图。')
            old = dict(proj['actions'][action_id])

        raw_dir = adir / 'raw_frames'
        raw_sheet = adir / 'raw_sheet.png'
        cols = max(2, min(6, int(p.get('cols') or old.get('cols') or 3)))
        rows = max(1, min(4, int(p.get('rows') or old.get('rows') or 2)))

        if old.get('sourceKind') == 'sprite' and raw_sheet.is_file() and ('cols' in p or 'rows' in p):
            with Image.open(raw_sheet) as im:
                raw_frames = slice_sprite_sheet(im.convert('RGBA'), cols, rows)
            recut = True
        else:
            recut = False
            files = sorted(raw_dir.glob('f_*.png')) if raw_dir.exists() else []
            if not files:
                raise StudioProviderError('RAW_MISSING', '找不到原始帧缓存，请重新生成该动作。')
            raw_frames = FrameFiles(files)

        old_matte = old.get('matte') or {}
        with tempfile.TemporaryDirectory(dir=pdir) as stage:
            return self._matte_and_commit_action(
                stage=Path(stage), job=job, cache_frames=recut,
                project_id=project_id,
                action_id=action_id,
                raw_frames=raw_frames,
                source_kind=old.get('sourceKind', 'sprite'),
                raw_source_file=old.get('rawSourceFile', ''),
                matte_mode=str(p.get('matteMode') or old_matte.get('mode') or 'auto'),
                tolerance=max(4, min(140, int(p.get('tolerance') if p.get('tolerance') is not None else old_matte.get('tolerance', 46)))),
                feather=max(0, min(80, int(p.get('feather') if p.get('feather') is not None else old_matte.get('feather', 20)))),
                despill=bool(p.get('despill') if p.get('despill') is not None else old_matte.get('despill', True)),
                remove_enclosed=bool(p.get('removeEnclosed') if p.get('removeEnclosed') is not None else old_matte.get('removeEnclosed', False)),
                fps=max(1, min(24, int(p.get('fps') or old.get('fps') or 6))),
                loop_mode=str(p.get('loopMode') or old.get('loopMode') or 'cycle'),
                canvas_size=canvas_choice(int(p.get('canvasSize') or old.get('canvasSize') or DEFAULT_CANVAS)),
                cols=cols,
                rows=rows,
                prompt_used=old.get('prompt', ''),
                engine_used=old.get('engine', ''),
            )

    def action_preview(self, p: dict) -> dict:
        project_id = str(p.get('projectId') or '')
        action_id = str(p.get('actionId') or '')
        if action_id not in VALID_ACTIONS:
            raise StudioProviderError('INVALID_ACTION', '不支持的动作类型。')
        pdir = self._project_dir(project_id)
        adir = pdir / 'actions' / action_id
        apng = adir / f'{action_id}.png'
        still = adir / 'still.png'
        if not apng.is_file():
            raise StudioProviderError('ACTION_NOT_FOUND', '该动作尚未生成。')
        thumbs: list[str] = []
        raw_dir = adir / 'raw_frames'
        if raw_dir.exists():
            raw_files = sorted(raw_dir.glob('f_*.png'))
            for idx in sample_indices(len(raw_files)):
                with Image.open(raw_files[idx]) as im:
                    cp = im.convert('RGBA')
                    cp.thumbnail((84, 84), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    cp.save(buf, format='PNG')
                    thumbs.append('data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii'))
        with config_lock(self._projects_lock):
            proj = next((v for v in self._read_projects()['projects'] if v['id'] == project_id), None)
            if not proj or action_id not in proj.get('actions', {}):
                raise StudioProviderError('ACTION_NOT_FOUND', '该动作尚未生成。')
            meta = proj['actions'][action_id]
        return {
            'projectId': project_id,
            'actionId': action_id,
            'meta': _public_meta(meta, adir),
            **_preview_payload(apng, still),
            'frameThumbs': thumbs,
        }

    def action_preview_chunk(self, p: dict) -> dict:
        action = p.get('actionId')
        offset = p.get('offset')
        if action not in VALID_ACTIONS or type(offset) is not int or offset < 0:
            raise StudioProviderError('INVALID_PREVIEW', '预览动作或分片偏移量无效。')
        path = self._project_dir(str(p.get('projectId') or '')) / 'actions' / action / f'{action}.png'
        with path.open('rb') as stream:
            st = os.fstat(stream.fileno())
            if p.get('revision') != _revision(st):
                raise StudioProviderError('PREVIEW_CHANGED', '动作已更新，请刷新预览。')
            if not offset < st.st_size <= MAX_ACTION_BYTES:
                raise StudioProviderError('INVALID_PREVIEW', '动图大小或预览偏移量超出限制。')
            stream.seek(offset)
            chunk = stream.read(PREVIEW_CHUNK)
            if not chunk or _revision(os.fstat(stream.fileno())) != p['revision']:
                raise StudioProviderError('PREVIEW_CHANGED', '动作已更新，请刷新预览。')
            return {
                'data': base64.b64encode(chunk).decode('ascii'),
                'nextOffset': offset + len(chunk), 'total': st.st_size,
            }

    def action_delete(self, p: dict) -> dict:
        project_id = str(p.get('projectId') or '')
        action_id = str(p.get('actionId') or '')
        if action_id not in VALID_ACTIONS:
            raise StudioProviderError('INVALID_ACTION', '不支持的动作类型。')
        with config_lock(self._projects_lock):
            state = self._read_projects()
            proj = next((item for item in state.get('projects', []) if item['id'] == project_id), None)
            if not proj:
                raise StudioProviderError('PROJECT_NOT_FOUND', '找不到该桌宠工程。')
            actions = dict(proj.get('actions') or {})
            actions.pop(action_id, None)
            proj['actions'] = actions
            if proj.get('primaryAction') == action_id:
                proj['primaryAction'] = None
            proj['updatedAt'] = _now_ms()
            self._write_projects(state)
            pub = self._project_public(proj)
        shutil.rmtree(self._project_dir(project_id) / 'actions' / action_id, ignore_errors=True)
        return {'project': pub}

    # ---------- Export into <module_data>/companion-exports/<exportId> for Host Install ----------

    def pet_export(self, p: dict) -> dict:
        project_id = str(p.get('projectId') or '')
        with config_lock(self._projects_lock):
            state = self._read_projects()
            proj = next((item for item in state.get('projects', []) if item['id'] == project_id), None)
            if not proj:
                raise StudioProviderError('PROJECT_NOT_FOUND', '找不到该桌宠工程。')
            proj = dict(proj)

        actions = proj.get('actions') or {}
        if 'idle' not in actions:
            raise StudioProviderError('IDLE_REQUIRED', '至少需要先生成「待机（idle）」动作，才能注册为 MokuDesk 桌宠。')

        pdir = self._project_dir(project_id)
        export_id = re.sub(r'[^a-z0-9_-]+', '-', proj['petId'].lower())[:64]
        edir = self._exports_dir / export_id
        if edir.exists():
            shutil.rmtree(edir, ignore_errors=True)
        edir.mkdir(parents=True, exist_ok=True)

        # Copy still.png (prefer idle's aligned transparent still.png, fallback to matted character)
        idle_still = pdir / 'actions' / 'idle' / 'still.png'
        if idle_still.is_file():
            shutil.copyfile(idle_still, edir / 'still.png')
        else:
            with Image.open(pdir / 'character.png') as im:
                matte_frame(im, mode='auto').save(edir / 'still.png', format='PNG')

        manifest_actions = {}
        for act_id, meta in actions.items():
            if act_id not in VALID_ACTIONS:
                continue
            src_file = pdir / 'actions' / act_id / f'{act_id}.png'
            if not src_file.is_file():
                continue
            dst_name = f'{act_id}.png'
            shutil.copyfile(src_file, edir / dst_name)
            spec: dict = {'file': dst_name, 'mediaType': 'image'}
            if meta.get('durationMs'):
                spec['durationMs'] = int(meta['durationMs'])
            if meta.get('frameCount'):
                spec['frameCount'] = int(meta['frameCount'])
            if meta.get('fps'):
                spec['fps'] = int(meta['fps'])
            manifest_actions[act_id] = spec

        primary = proj.get('primaryAction')
        if primary not in ('walk', 'wave', 'thinking') or primary not in manifest_actions:
            primary = next((a for a in ('wave', 'thinking', 'walk') if a in manifest_actions), None)

        manifest = {
            'schemaVersion': 1,
            'id': proj['petId'],
            'label': proj['label'],
            'description': proj.get('description') or '由桌宠工坊从单张立绘生成',
            'still': 'still.png',
            'actions': manifest_actions,
            'updatedAt': _now_ms(),
        }
        if primary:
            manifest['primaryAction'] = primary

        (edir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        return {
            'exportId': export_id,
            'petId': proj['petId'],
            'label': proj['label'],
            'actions': list(manifest_actions.keys()),
        }


METHODS = {
    'studio.bootstrap': (CompanionStudioService.bootstrap, (), ()),
    'studio.models.shared': (CompanionStudioService.models_shared, (), ()),
    'studio.free.save': (CompanionStudioService.free_save, ('presetId',), ('baseUrl', 'model', 'apiKey')),
    'studio.free.clear': (CompanionStudioService.free_clear, ('presetId',), ()),
    'studio.upload.begin': (CompanionStudioService.upload_begin, ('kind', 'fileName', 'totalBytes'), ('canvasSize',)),
    'studio.upload.chunk': (CompanionStudioService.upload_chunk, ('uploadId', 'dataBase64'), ()),
    'studio.upload.finish': (CompanionStudioService.upload_finish, ('uploadId',), ()),
    'studio.project.create': (CompanionStudioService.project_create, ('label', 'uploadId'), ('description', 'petId')),
    'studio.project.update': (CompanionStudioService.project_update, ('projectId',), ('label', 'description', 'primaryAction')),
    'studio.project.delete': (CompanionStudioService.project_delete, ('projectId',), ()),
    'studio.plan.prompt': (CompanionStudioService.plan_prompt, ('projectId', 'actionId'), ('cols', 'rows', 'matteMode', 'actionHint', 'textModel', 'useSharedAi')),
    'studio.job.start': (
        CompanionStudioService.job_start,
        ('projectId', 'actionId', 'engine'),
        (
            'cols', 'rows', 'matteMode', 'tolerance', 'feather', 'despill', 'removeEnclosed',
            'fps', 'loopMode', 'canvasSize', 'actionHint', 'customPrompt', 'textModel', 'useAiPlan',
            'imageModel', 'imageSize', 'apiMode', 'presetId', 'freeModel', 'uploadId', 'maxFrames', 'startSec', 'durationSec',
        ),
    ),
    'studio.job.poll': (CompanionStudioService.job_poll, ('jobId',), ()),
    'studio.job.cancel': (CompanionStudioService.job_cancel, ('jobId',), ()),
    'studio.action.rematte': (
        CompanionStudioService.action_rematte,
        ('projectId', 'actionId'),
        ('matteMode', 'tolerance', 'feather', 'despill', 'removeEnclosed', 'fps', 'loopMode', 'canvasSize', 'cols', 'rows'),
    ),
    'studio.action.preview.chunk': (CompanionStudioService.action_preview_chunk, ('projectId', 'actionId', 'offset', 'revision'), ()),
    'studio.action.preview': (CompanionStudioService.action_preview, ('projectId', 'actionId'), ()),
    'studio.action.delete': (CompanionStudioService.action_delete, ('projectId', 'actionId'), ()),
    'studio.pet.export': (CompanionStudioService.pet_export, ('projectId',), ()),
}


def register(registry: MethodRegistry) -> None:
    service: CompanionStudioService | None = None

    def make_handler(fn, required, optional):
        def invoke(params):
            nonlocal service
            if set(required) - params.keys() or params.keys() - set(required + optional):
                raise ProtocolError('INVALID_PARAMS', '桌宠工坊请求字段不匹配。')
            try:
                if service is None:
                    directory = Path(os.environ.get('OPENDESK_MODULE_DATA_DIR', ''))
                    if not directory.is_absolute():
                        raise ProtocolError('DATA_DIRECTORY', '宿主未提供桌宠工坊数据目录。')
                    service = CompanionStudioService(directory)
                    atexit.register(service.close)
                return MethodResult(fn(service, params))
            except (StudioProviderError, ImagingError, AiError) as exc:
                raise ProtocolError(getattr(exc, 'code', 'STUDIO_ERROR'), str(exc)) from None
            except OSError as exc:
                raise ProtocolError('STUDIO_IO', f'无法读写本地桌宠素材文件：{exc}') from None
        return invoke

    for name, spec in METHODS.items():
        registry.register(name, make_handler(*spec))
