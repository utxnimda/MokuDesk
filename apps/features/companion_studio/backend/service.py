"""Companion Studio worker service: character projects, chunked uploads, AI/free/local action generation, re-matting, and MokuDesk companion export."""
from __future__ import annotations

import atexit
import base64
import io
import os
from pathlib import Path
import re
import shutil
import threading
import time
from uuid import uuid4

from PIL import Image

from opendesk_worker.ai import SharedAI
from opendesk_worker.ai_errors import AiError
from opendesk_worker.ai_storage import config_lock, write_json
from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodRegistry, MethodResult

from .generation import ActionGenerator, ActiveJob
from .imaging import (
    ACTION_PRESETS, DEFAULT_CANVAS, MAX_ACTION_BYTES, MATTE_MODES, VALID_ACTIONS,
    FrameFiles, Frames, ImagingError, canvas_choice, detect_ffmpeg,
    file_to_data_url, sample_indices, slice_sprite_sheet,
)
from .publication import ActionPublisher, _preview_payload, _public_meta, _revision
from .providers import FreeProviderStore, build_default_prompts, list_shared_ai_models, plan_action_with_shared_ai
from .storage import StudioProviderError, read_studio_file
from .uploads import UploadSessions


PREVIEW_CHUNK = 512 * 1024
MAX_PROJECTS = 32
_ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')


def _valid_action(meta: dict) -> bool:
    if not isinstance(meta, dict):
        return False
    text = ('sourceKind', 'rawSourceFile', 'engine', 'prompt', 'loopMode')
    numbers = ('cols', 'rows', 'canvasSize', 'sourceWidth', 'sourceHeight', 'subjectWidth', 'subjectHeight',
               'sourceFrames', 'frameCount', 'fps', 'durationMs', 'fileSize', 'desktopSize', 'masterBytes', 'updatedAt')
    if (any(not isinstance(meta[field], str) for field in text if field in meta)
            or any(type(meta[field]) is not int for field in numbers if field in meta)):
        return False
    source = meta.get('rawSourceFile', '')
    matte = meta.get('matte', {})
    return (not source or Path(source).name == source and source != '..') and (
        isinstance(matte, dict) and isinstance(matte.get('mode', ''), str)
        and all(type(matte[k]) is int for k in ('tolerance', 'feather') if k in matte)
        and all(type(matte[k]) is bool for k in ('despill', 'removeEnclosed') if k in matte)
    )


def _valid_projects(state: dict) -> bool:
    projects = state.get('projects')
    if not isinstance(projects, list):
        return False
    ids = set()
    for project in projects:
        if not isinstance(project, dict):
            return False
        pid, pet, label = project.get('id'), project.get('petId'), project.get('label')
        actions, primary = project.get('actions'), project.get('primaryAction')
        if (not isinstance(pid, str) or not _ID_RE.fullmatch(pid) or pid in ids
                or not isinstance(pet, str) or not _ID_RE.fullmatch(pet)
                or not isinstance(label, str) or not label.strip()
                or not isinstance(project.get('description', ''), str)
                or project.get('characterFile') != 'character.png'
                or any(type(project[k]) is not int for k in ('createdAt', 'updatedAt') if k in project)
                or not isinstance(actions, dict)
                or any(key not in VALID_ACTIONS or not _valid_action(meta) for key, meta in actions.items())
                or (primary is not None and (primary not in ('walk', 'wave', 'thinking') or primary not in actions))):
            return False
        ids.add(pid)
    return True


def _now_ms() -> int:
    return int(time.time() * 1000)


def _slug_for_pet(raw_id: str) -> str:
    cleaned = re.sub(r'[^a-z0-9-]+', '-', raw_id.lower()).strip('-')
    if not cleaned:
        cleaned = uuid4().hex[:8]
    if not cleaned.startswith('custom-'):
        cleaned = f'custom-{cleaned}'
    return cleaned[:64].rstrip('-')



class CompanionStudioService:
    def __init__(self, data_dir: Path, *, free_store: FreeProviderStore | None = None):
        if not data_dir.is_absolute():
            raise StudioProviderError('DATA_DIR', '桌宠工坊数据目录必须是绝对路径。')
        data_dir.mkdir(parents=True, exist_ok=True)
        self.root = data_dir
        self._projects_file = data_dir / 'projects.json'
        self._projects_lock = data_dir / 'projects.lock'
        self._projects_dir = data_dir / 'projects'
        self.free_store = free_store if free_store is not None else FreeProviderStore(data_dir)
        self._mem_lock = threading.RLock()
        self._jobs: dict[str, ActiveJob] = {}
        self._closed = False
        self._publisher = ActionPublisher(
            data_dir, self._projects_lock, self._project_dir, self._read_projects,
            lambda state: self._write_projects(state), self._project_public,
        )
        self._generator = ActionGenerator(self._project_dir, self.free_store, self._publisher.publish)
        self.uploads = UploadSessions(data_dir / 'uploads')

    def close(self) -> None:
        with self._mem_lock:
            self._closed = True
            for job in self._jobs.values():
                job.cancelled.set()
            threads = [job.thread for job in self._jobs.values() if job.thread]
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join()
        self.uploads.close()

    # ---------- Project persistence ----------

    def _read_projects(self) -> dict:
        return read_studio_file(self._projects_file, 2 * 1024 * 1024, {'schemaVersion': 1, 'projects': []},
                                _valid_projects)

    def _write_projects(self, state: dict) -> None:
        # Recheck the on-disk version under projects.lock after preparing any assets.
        self._read_projects()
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
        return self.uploads.begin(p)

    def upload_chunk(self, p: dict) -> dict:
        return self.uploads.chunk(p)

    def upload_finish(self, p: dict) -> dict:
        return self.uploads.finish(p)

    def upload_abort(self, p: dict) -> dict:
        return self.uploads.abort(p)

    def _consume_upload(self, upload_id: str, expected_kind: str) -> Path:
        return self.uploads.consume(upload_id, expected_kind)

    # ---------- Project CRUD ----------

    def project_create(self, p: dict) -> dict:
        label = str(p.get('label') or '').strip()
        if not label or len(label) > 48:
            raise StudioProviderError('INVALID_LABEL', '请输入 1–48 字的角色名称。')
        description = str(p.get('description') or '由单张立绘生成动作的自定义桌宠。').strip()[:240]
        upload_id = str(p.get('uploadId') or '')
        with config_lock(self._projects_lock):
            self._read_projects()
        src_path = self._consume_upload(upload_id, 'character')

        project_id = 'proj_' + uuid4().hex[:10]
        pet_id = _slug_for_pet(str(p.get('petId') or f'pet-{uuid4().hex[:6]}'))
        pdir = self._project_dir(project_id)

        # Normalize outside the index lock. Publish only after reloading the current index.
        character = io.BytesIO()
        try:
            with Image.open(src_path) as im:
                rgba = im.convert('RGBA')
                if max(rgba.size) > 1024:
                    rgba.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                rgba.save(character, format='PNG')
        finally:
            self.uploads.release(src_path)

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
            pdir.mkdir(parents=True, exist_ok=False)
            char_out = pdir / 'character.png'
            try:
                char_out.write_bytes(character.getbuffer())
                self._write_projects(state)
            except Exception:
                char_out.unlink(missing_ok=True)
                pdir.rmdir()
                raise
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
        with self._mem_lock:
            if self._closed:
                raise StudioProviderError('STUDIO_CLOSED', '桌宠工坊正在关闭，无法启动新任务。')
            return self._start_job_locked(p)

    def _start_job_locked(self, p: dict) -> dict:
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
                    with self.uploads.render_stage() as stage:
                        result = self._execute_job(job, params_copy, local_upload_path, stage)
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
                    self.uploads.release(local_upload_path)

        thread = threading.Thread(target=runner, name=f'studio-{job_id}', daemon=True)
        job.thread = thread
        with self._mem_lock:
            # Prune old finished jobs
            if len(self._jobs) > 24:
                done_ids = [k for k, v in self._jobs.items() if v.thread and not v.thread.is_alive()]
                for old_id in done_ids[:-12]:
                    self._jobs.pop(old_id, None)
            self._jobs[job_id] = job
        try:
            thread.start()
        except Exception:
            self._jobs.pop(job_id, None)
            if local_upload_path is not None:
                self.uploads.release(local_upload_path)
            raise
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

    def _execute_job(self, job: ActiveJob, p: dict, local_upload: Path | None, adir: Path) -> dict:
        return self._generator.execute(job, p, local_upload, adir)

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
        with self.uploads.render_stage() as stage:
            return self._generator.matte(
                stage=stage, job=job, cache_frames=recut,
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
        with config_lock(self._projects_lock):
            return self._preview_locked(p)

    def _preview_locked(self, p: dict) -> dict:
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
        with config_lock(self._projects_lock):
            return self._chunk_locked(p)

    def _chunk_locked(self, p: dict) -> dict:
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
        return self._publisher.export(p)

METHODS = {
    'studio.bootstrap': (CompanionStudioService.bootstrap, (), ()),
    'studio.models.shared': (CompanionStudioService.models_shared, (), ()),
    'studio.free.save': (CompanionStudioService.free_save, ('presetId',), ('baseUrl', 'model', 'apiKey')),
    'studio.free.clear': (CompanionStudioService.free_clear, ('presetId',), ()),
    'studio.upload.begin': (CompanionStudioService.upload_begin, ('kind', 'fileName', 'totalBytes'), ('canvasSize',)),
    'studio.upload.chunk': (CompanionStudioService.upload_chunk, ('uploadId', 'dataBase64'), ()),
    'studio.upload.finish': (CompanionStudioService.upload_finish, ('uploadId',), ()),
    'studio.upload.abort': (CompanionStudioService.upload_abort, ('uploadId',), ()),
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
