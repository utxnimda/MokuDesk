"""Serialize local AI settings across worker processes and atomically replace one JSON file."""
from contextlib import contextmanager
import errno
import json
import os
import tempfile
import time
from pathlib import Path

from .ai_errors import AiError


@contextmanager
def config_lock(path):
    try:
        guard = path.open('a+b')
    except OSError:
        raise AiError('CONFIG_READ', '无法打开 AI 连接锁，请检查数据目录。') from None
    with guard:
        deadline = time.monotonic() + 2
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    guard.seek(0)
                    msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise AiError('CONFIG_READ', '无法锁定 AI 连接设置，请检查数据目录。') from None
                if time.monotonic() >= deadline:
                    raise AiError('CONFIG_BUSY', 'API 配置正在被其他操作使用，请重试。') from None
                time.sleep(.02)
        yield


def write_json(path, state):
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as stream:
            temp_path = Path(stream.name)
            json.dump(state, stream, ensure_ascii=False, separators=(',', ':'))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    except OSError:
        raise AiError('CONFIG_SAVE', '保存连接设置失败，请检查数据目录。') from None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


MISSING = object()


def read_json(path, limit):
    try:
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
    except FileNotFoundError:
        return MISSING
    except OSError:
        raise AiError('CONFIG_READ', f'无法读取连接文件 {path.name}，请检查数据目录。') from None

    def unique_fields(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    try:
        if len(raw) > limit:
            raise ValueError
        return json.loads(raw.decode('utf-8'), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise AiError('CONFIG_FORMAT', f'连接文件格式无效，请检查 {path.name}。') from None
