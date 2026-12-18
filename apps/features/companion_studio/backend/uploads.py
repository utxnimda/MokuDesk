"""Transient uploads and render staging share the worker's OS lease."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
import errno
import os
from pathlib import Path
import re
import shutil
import threading
import time
from uuid import uuid4

from PIL import Image

from opendesk_worker.ai_storage import config_lock

from .imaging import MASTER_SIZE
from .storage import StudioProviderError

MAX_UPLOAD_IMAGE = 10 * 1024 * 1024
MAX_UPLOAD_VIDEO = 32 * 1024 * 1024
MAX_UPLOAD_4K = 512 * 1024 * 1024
MAX_CHUNK_B64 = 56 * 1024
_EXT_BY_KIND = {
    'character': {'.png', '.jpg', '.jpeg', '.webp'},
    'sprite': {'.png', '.jpg', '.jpeg', '.webp'},
    'video': {'.mp4', '.webm', '.mov', '.gif', '.png', '.apng', '.webp'},
}
_IDLE_SECONDS = 30 * 60
_UPLOAD_NAME = re.compile(r'up_[0-9a-f]{16}\.[a-z0-9]+')
_OWNER_NAME = re.compile(r'worker-[0-9a-f]{32}')
_STAGE_NAME = re.compile(r'stage-[0-9a-f]{32}')


def _try_claim(guard) -> bool:
    """Non-blocking process ownership. A crashed worker releases its OS lock automatically."""
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise


def _clear_abandoned(root: Path):
    # Unmarked legacy files may still belong to another version. Never delete them by age.
    for folder in root.iterdir():
        if not _OWNER_NAME.fullmatch(folder.name) or not folder.is_dir() or folder.resolve() != root.resolve() / folder.name:
            continue
        guard_path = folder / '.lease'
        if folder.is_symlink() or not guard_path.is_file() or guard_path.is_symlink():
            continue
        with guard_path.open('r+b') as guard:
            if not _try_claim(guard):
                continue
            for path in folder.iterdir():
                if _UPLOAD_NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink():
                    path.unlink()
                elif (_STAGE_NAME.fullmatch(path.name) and path.is_dir() and not path.is_symlink()
                      and path.resolve() == folder.resolve() / path.name):
                    shutil.rmtree(path)
        guard_path.unlink()
        if not any(folder.iterdir()):
            folder.rmdir()


@dataclass
class Upload:
    kind: str
    path: Path
    total: int
    written: int = 0
    state: str = 'receiving'
    touched: float = field(default_factory=lambda: time.monotonic())


class UploadSessions:
    """A validated finish is required before one job can take ownership of an upload."""

    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self._gate = root / 'owners.lock'
        self._folder = root / ('worker-' + uuid4().hex)
        self._lock = threading.RLock()
        self._pending: dict[str, Upload] = {}
        self._claimed: set[Path] = set()
        self._closed = False
        with config_lock(self._gate):
            _clear_abandoned(root)
            self._folder.mkdir()
            self._lease = (self._folder / '.lease').open('x+b')
            if not _try_claim(self._lease):
                self._lease.close()
                raise StudioProviderError('UPLOAD_BUSY', '无法锁定临时上传目录，请重新打开工坊。')

    def _retire(self, uid: str, state: str) -> None:
        item = self._pending[uid]
        item.path.unlink(missing_ok=True)
        item.state = state
        del self._pending[uid]

    def _expire(self):
        now = time.monotonic()
        for uid, item in list(self._pending.items()):
            if now - item.touched >= _IDLE_SECONDS:
                self._retire(uid, 'expired')

    def _require(self, uid: str, state: str | None = None) -> Upload:
        self._expire()
        item = self._pending.get(uid)
        if not item:
            raise StudioProviderError('UPLOAD_NOT_FOUND', '上传已过期、已被使用或已中止，请重新上传。')
        if state and item.state != state:
            raise StudioProviderError('UPLOAD_STATE', '当前上传状态不支持该操作，请先确认上传进度。')
        return item

    def begin(self, p: dict) -> dict:
        kind = str(p.get('kind') or '')
        if kind not in _EXT_BY_KIND:
            raise StudioProviderError('INVALID_UPLOAD_KIND', '不支持的上传类型。')
        file_name = Path(str(p.get('fileName') or 'upload.png')).name
        ext = Path(file_name).suffix.lower() or '.png'
        if ext not in _EXT_BY_KIND[kind]:
            raise StudioProviderError('INVALID_FILE_TYPE', f'不支持的文件格式：{ext}')
        total_bytes = p.get('totalBytes')
        limit = MAX_UPLOAD_IMAGE
        if kind == 'video':
            limit = MAX_UPLOAD_4K if p.get('canvasSize') == MASTER_SIZE else MAX_UPLOAD_VIDEO
        if type(total_bytes) is not int or total_bytes <= 0 or total_bytes > limit:
            raise StudioProviderError('UPLOAD_TOO_LARGE', f'文件大小超出上限（最大 {limit // (1024 * 1024)} MB）。')
        with self._lock:
            if self._closed:
                raise StudioProviderError('STUDIO_CLOSED', '工坊正在关闭，无法上传。')
            self._expire()
            uid = 'up_' + uuid4().hex[:16]
            path = self._folder / f'{uid}{ext}'
            path.touch(exist_ok=False)
            self._pending[uid] = Upload(kind, path, total_bytes)
            return {'uploadId': uid}

    def chunk(self, p: dict) -> dict:
        upload_id = str(p.get('uploadId') or '')
        chunk_b64 = str(p.get('dataBase64') or '')
        if len(chunk_b64) > MAX_CHUNK_B64:
            raise StudioProviderError('CHUNK_TOO_LARGE', '单个上传分片过大。')
        with self._lock:
            item = self._require(upload_id, 'receiving')
            try:
                raw = base64.b64decode(chunk_b64, validate=True)
            except ValueError:
                raise StudioProviderError('INVALID_CHUNK', '上传分片 Base64 编码无效。') from None
            if not raw or item.written + len(raw) > item.total:
                raise StudioProviderError('UPLOAD_SIZE', '上传分片为空或超出声明的文件长度。')
            with item.path.open('r+b') as stream:
                if stream.seek(0, os.SEEK_END) != item.written or stream.write(raw) != len(raw):
                    raise StudioProviderError('UPLOAD_SIZE', '临时文件长度异常，请重新上传。')
            item.written += len(raw)
            item.touched = time.monotonic()
            return {'uploadId': upload_id, 'written': item.written}

    def finish(self, p: dict) -> dict:
        uid = str(p.get('uploadId') or '')
        with self._lock:
            item = self._require(uid, 'receiving')
            if item.written != item.total or item.path.stat().st_size != item.total:
                raise StudioProviderError('UPLOAD_SIZE', '上传长度与声明不一致，请完成所有分片后重试。')
            if item.kind in ('character', 'sprite'):
                try:
                    with Image.open(item.path) as im:
                        im.verify()
                except Exception:
                    self._retire(uid, 'aborted')
                    raise StudioProviderError('INVALID_IMAGE', '上传的图片文件损坏或不受支持。') from None
            item.state = 'finished'
            item.touched = time.monotonic()
            return {'uploadId': uid, 'kind': item.kind, 'bytes': item.total}

    def abort(self, p: dict) -> dict:
        uid = str(p.get('uploadId') or '')
        with self._lock:
            self._require(uid)
            self._retire(uid, 'aborted')
            return {'uploadId': uid, 'state': 'aborted'}

    def consume(self, uid: str, expected_kind: str) -> Path:
        with self._lock:
            item = self._require(uid, 'finished')
            if item.kind != expected_kind or not item.path.is_file() or item.path.stat().st_size != item.total:
                raise StudioProviderError('UPLOAD_INVALID', '临时文件与请求不匹配，请重新上传。')
            item.state = 'consumed'
            self._claimed.add(item.path)
            del self._pending[uid]
            return item.path

    @contextmanager
    def render_stage(self):
        """Keep intermediate frames private and recoverable even if the process is killed."""
        with self._lock:
            if self._closed:
                raise StudioProviderError('STUDIO_CLOSED', '桌宠工坊正在关闭，无法启动新任务。')
            stage = self._folder / ('stage-' + uuid4().hex)
            stage.mkdir()
            self._claimed.add(stage)
        try:
            yield stage
        finally:
            try:
                shutil.rmtree(stage)
            finally:
                with self._lock:
                    self._claimed.remove(stage)
                    if self._closed:
                        self.close()

    def release(self, path: Path):
        with self._lock:
            if path in self._claimed:
                path.unlink(missing_ok=True)
                self._claimed.remove(path)
                if self._closed:
                    self.close()

    def close(self):
        with self._lock:
            self._closed = True
            for uid in list(self._pending):
                self._retire(uid, 'aborted')
            if self._claimed or self._lease.closed:
                return
            with config_lock(self._gate):
                self._lease.close()
                (self._folder / '.lease').unlink()
                if not any(self._folder.iterdir()):
                    self._folder.rmdir()
