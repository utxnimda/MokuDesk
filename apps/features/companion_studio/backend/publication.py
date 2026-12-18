"""Publish complete action editions and export companion manifests."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import shutil
import time
from uuid import uuid4

from PIL import Image

from opendesk_worker.ai_storage import config_lock, write_json

from .imaging import MASTER_SIZE, VALID_ACTIONS, ImagingError, file_to_data_url, matte_frame
from .storage import StudioProviderError, read_studio_file


INLINE_PREVIEW = 256 * 1024
_ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')


def _public_meta(meta: dict, directory: Path) -> dict:
    meta = {key: value for key, value in meta.items() if key != 'publicationId'}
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


class ActionPublisher:
    def __init__(self, root: Path, lock: Path, project_dir, read_projects, write_projects, project_public):
        self._publication = root / 'action-publication.json'
        self._projects_dir = root / 'projects'
        self._exports_dir = root / 'companion-exports'
        self._projects_lock = lock
        self._project_dir = project_dir
        self._read_projects = read_projects
        self._write_projects = write_projects
        self._project_public = project_public
        if self._publication.exists():
            with config_lock(lock):
                self.recover()

    def recover(self) -> None:
        """Under projects.lock the atomic index selects either the old or new edition."""
        if not self._publication.exists():
            return

        def valid(doc: dict) -> bool:
            return (isinstance(doc.get('project'), str) and bool(_ID_RE.fullmatch(doc['project']))
                    and isinstance(doc.get('action'), str) and doc['action'] in VALID_ACTIONS
                    and isinstance(doc.get('token'), str) and bool(re.fullmatch('[0-9a-f]{32}', doc['token']))
                    and isinstance(doc.get('edition'), list) and len(doc['edition']) == 2
                    and all(type(value) is int for value in doc['edition'])
                    and type(doc.get('hadPrevious')) is bool)

        record = read_studio_file(self._publication, 4096, {'schemaVersion': 1}, valid)
        pid, aid, token = record['project'], record['action'], record['token']
        adir = self._project_dir(pid) / 'actions' / aid
        backup = adir.with_name('.previous-' + token)
        project = next((p for p in self._read_projects()['projects'] if p['id'] == pid), None)
        if not project or not adir.parent.resolve().is_relative_to(self._projects_dir.resolve()):
            raise StudioProviderError('RECOVERY', '无法核对待恢复动作所在工程，请保留工程目录和恢复记录。')
        committed = project['actions'].get(aid, {}).get('publicationId') == token
        if adir.exists() and (committed or backup.exists() or not record['hadPrevious']):
            current = adir.lstat()
            if [current.st_dev, current.st_ino] != record['edition']:
                raise StudioProviderError('RECOVERY', '待恢复的动作目录已变化，请保留现有文件并核对恢复记录。')
        if committed:
            if not (adir / (aid + '.png')).is_file() or not (adir / 'still.png').is_file():
                raise StudioProviderError('RECOVERY', '已登记的动作不完整，请保留备份并检查工程目录。')
            if backup.exists():
                shutil.rmtree(backup)
        elif backup.exists() or not record['hadPrevious']:
            if adir.exists():
                shutil.rmtree(adir)
            if backup.exists():
                backup.replace(adir)
        elif not adir.exists():
            raise StudioProviderError('RECOVERY', '缺少上一版动作，请保留恢复记录并检查工程目录。')
        self._publication.unlink()

    @staticmethod
    def _preserve_asset(source, target):
        # Unchanged raw frames and large masters are immutable between editions.
        try:
            os.link(source, target)
        except OSError:
            shutil.copy2(source, target)

    def _publish_action(self, state: dict, meta: dict, adir: Path, stage: Path, updates: list[Path]) -> None:
        edition = stage / 'edition'
        edition.mkdir()
        if adir.exists():
            for old in adir.iterdir():
                if old in updates:
                    continue
                target = edition / old.name
                if old.is_dir():
                    shutil.copytree(old, target, copy_function=self._preserve_asset)
                else:
                    self._preserve_asset(old, target)
        for dest in updates:
            (stage / dest.name).replace(edition / dest.name)

        token = uuid4().hex
        meta['publicationId'] = token
        identity = edition.lstat()
        write_json(self._publication, {
            'schemaVersion': 1, 'project': adir.parent.parent.name, 'action': adir.name,
            'token': token, 'hadPrevious': adir.exists(),
            'edition': [identity.st_dev, identity.st_ino],
        })
        try:
            if adir.exists():
                adir.replace(adir.with_name('.previous-' + token))
            edition.replace(adir)
            self._write_projects(state)
        except Exception:
            self.recover()
            raise
        self.recover()

    def publish(self, project_id: str, action_id: str, meta: dict, stage: Path,
                updates: list[Path], thumbs: list, job) -> dict:
        """Re-read under projects.lock. Commit a complete edition or restore its predecessor."""
        adir = self._project_dir(project_id) / 'actions' / action_id
        with config_lock(self._projects_lock):
            self.recover()
            state = self._read_projects()
            proj = next((item for item in state.get('projects', []) if item['id'] == project_id), None)
            if not proj:
                raise StudioProviderError('PROJECT_NOT_FOUND', '桌宠工程已被删除。')
            if job and job.cancelled.is_set():
                raise ImagingError('CANCELLED', '已取消动作生成。')
            adir.parent.mkdir(parents=True, exist_ok=True)
            actions = dict(proj.get('actions') or {})
            actions[action_id] = meta
            proj['actions'] = actions
            if action_id in ('wave', 'thinking', 'walk') and not proj.get('primaryAction'):
                proj['primaryAction'] = action_id
            proj['updatedAt'] = meta['updatedAt']
            self._publish_action(state, meta, adir, stage, updates)
            pub_proj = self._project_public(proj)
            preview = _preview_payload(adir / (action_id + '.png'), adir / 'still.png')
            published_meta = _public_meta(meta, adir)

        return {
            'project': pub_proj,
            'actionId': action_id,
            **preview,
            'frameThumbs': thumbs,
            'meta': published_meta,
        }

    def export(self, p: dict) -> dict:
        project_id = str(p.get('projectId') or '')
        with config_lock(self._projects_lock):
            state = self._read_projects()
            proj = next((item for item in state.get('projects', []) if item['id'] == project_id), None)
            if not proj:
                raise StudioProviderError('PROJECT_NOT_FOUND', '找不到该桌宠工程。')
            return self._export_locked(proj, project_id)

    def _export_locked(self, proj: dict, project_id: str) -> dict:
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
