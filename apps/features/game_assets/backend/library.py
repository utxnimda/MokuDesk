"""Versioned roots and favourites, owned by the single module worker."""
from __future__ import annotations

import json
from pathlib import Path
import re
from uuid import uuid4

from opendesk_worker.ai_errors import AiError
from opendesk_worker.ai_storage import MISSING, read_json, write_json
from opendesk_worker.protocol import ProtocolError

from .catalog import checked, discover, root_path, validate_relative

_LIMIT = 256 * 1024


def _new(name: str, path: Path) -> dict:
    return dict(id=uuid4().hex, name=name, path=str(path), stars=[])


def _validate(raw: dict) -> list[dict]:
    valid = isinstance(raw, dict) and set(raw) == {'schemaVersion', 'roots'}
    if not valid or type(raw['schemaVersion']) is not int or raw['schemaVersion'] != 1:
        raise ValueError
    roots = raw['roots']
    if type(roots) is not list or len(roots) > 32:
        raise ValueError
    ids, paths = set(), set()
    for item in roots:
        if not isinstance(item, dict) or set(item) != {'id', 'path', 'name', 'stars'}:
            raise ValueError
        path = root_path(item['path'])
        if (not re.fullmatch('[0-9a-f]{32}', item['id']) or item['id'] in ids or path in paths
                or not isinstance(item['name'], str) or not 1 <= len(item['name']) <= 255
                or not isinstance(item['stars'], list) or len(item['stars']) > 500):
            raise ValueError
        paths.add(path)
        ids.add(item['id'])
        for rel in item['stars']:
            validate_relative(rel)
    return roots


class Library:
    def __init__(self, directory: Path):
        self.file = directory / 'library.json'
        try:
            raw = read_json(self.file, _LIMIT)
            if raw is MISSING:
                self.save([_new(name, path) for name, path in discover()][:32])
            else:
                self.roots = _validate(raw)
        except (AiError, ValueError, TypeError, ProtocolError) as error:
            raise ProtocolError('LIBRARY_READ', '资源库配置无法读取或版本不兼容，请检查数据目录中的 library.json 和权限。') from error

    def save(self, roots: list[dict]) -> None:
        data = dict(schemaVersion=1, roots=roots)
        if len(json.dumps(data, ensure_ascii=False).encode('utf-8')) > _LIMIT:
            raise ProtocolError('LIBRARY_LIMIT', '收藏路径已达配置容量上限，请先精简收藏。')
        try:
            write_json(self.file, data)
        except AiError as error:
            raise ProtocolError('LIBRARY_SAVE', '无法保存资源库设置，请检查数据目录的权限和剩余空间。') from error
        self.roots = roots

    def find(self, key: str) -> dict:
        for root in self.roots:
            if key == root['id']:
                return root
        raise ProtocolError('UNKNOWN_ROOT', '资源位置不存在，请重新选择。')

    def add(self, value: str) -> dict:
        path = root_path(value)
        checked(path, folder=True)
        if len(self.roots) >= 32:
            raise ProtocolError('LIBRARY_LIMIT', '最多可添加 32 个位置。')
        if any(Path(root['path']) == path for root in self.roots):
            raise ProtocolError('DUPLICATE_ROOT', '此位置已存在，请在左侧选择。')
        if path.is_relative_to(self.file.parent) or self.file.parent.is_relative_to(path):
            raise ProtocolError('INVALID_ROOT', '请将资源与插件数据目录分开存放。')
        item = _new(path.name, path)
        self.save([*self.roots, item])
        return item

    def star(self, root: dict, rel: str, enabled: bool) -> list[str]:
        if type(enabled) is not bool:
            raise ProtocolError('INVALID_PARAMS', '请选择收藏或取消收藏。')
        stars = [p for p in root['stars'] if p != rel]
        if enabled:
            checked(Path(root['path']) / rel, folder=None)
            if len(stars) >= 500:
                raise ProtocolError('LIBRARY_LIMIT', '此位置已有 500 项收藏，请先精简收藏。')
            stars.insert(0, rel)
        self.save([dict(item, stars=stars) if item is root else item for item in self.roots])
        return stars
