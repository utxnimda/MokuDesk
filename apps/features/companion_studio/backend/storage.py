"""Read versioned Studio documents without replacing incompatible user data."""
from collections.abc import Callable
from pathlib import Path

from opendesk_worker.ai_errors import AiError
from opendesk_worker.ai_storage import MISSING, read_json


class StudioProviderError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def read_studio_file(path: Path, limit: int, initial: dict, valid: Callable[[dict], bool]) -> dict:
    try:
        data = read_json(path, limit)
    except AiError as exc:
        if exc.code != 'CONFIG_FORMAT':
            raise
    else:
        if data is MISSING:
            return initial
        if (isinstance(data, dict) and type(data.get('schemaVersion')) is int
                and data['schemaVersion'] == initial['schemaVersion'] and valid(data)):
            return data
    raise StudioProviderError(
        'CONFIG_FORMAT', f'{path.name} 格式无效或版本不兼容，原文件已保留。请使用兼容版本打开或从备份恢复。'
    )
