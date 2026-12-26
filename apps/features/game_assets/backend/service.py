"""The sole RPC entry point. Resources are never opened by association."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodRegistry, MethodResult

from .catalog import CATEGORIES, checked, destination, details, ignore, listing, validate_relative
from .companions import companions
from .index import Index
from .library import Library
from .mesh import mesh_preview
from .motions import motions
from .preview import media_chunk, preview, thumbnail
from .scene_input import scene_chunk
from .unreal import resolve_export, validate_motion

PAGE_SIZE = 48
METHODS = {
    'roots': set(),
    'add': {'path'},
    'remove': {'root'},
    'star': {'root', 'path', 'enabled'},
    'list': {'root', 'folder', 'mode', 'search', 'category', 'offset'},
    'destination': {'root', 'path'},
    'index.start': {'root'},
    'index.status': {'root'},
    'index.cancel': {'root'},
    'preview': {'root', 'path'},
    'scene.files': {'root', 'path'},
    'scene.motions': {'root', 'path', 'offset'},
    'scene.chunk': {'root', 'path', 'stamp', 'offset'},
    'thumbnail': {'root', 'path'},
    'media': {'root', 'path', 'stamp', 'offset'},
    'reveal': {'root', 'path'},
}


def _reveal(path: Path) -> dict:
    """Select a validated filesystem item in Explorer without running it."""
    if os.name != 'nt':
        raise ProtocolError('REVEAL_UNAVAILABLE', '请在 Windows 资源管理器中查看。')
    shell = ctypes.windll.shell32
    ole = ctypes.windll.ole32
    initialized = ole.CoInitialize(None) in (0, 1)
    pidl = ctypes.c_void_p()
    try:
        result = shell.SHParseDisplayName(str(path), None, ctypes.byref(pidl), 0, None)
        if result != 0 or shell.SHOpenFolderAndSelectItems(pidl, 0, None, 0) != 0:
            raise ProtocolError('REVEAL_FAILED', '无法在资源管理器中定位，请复制路径后手动查看。')
        return {'selected': True}
    finally:
        if pidl:
            ole.CoTaskMemFree(pidl)
        if initialized:
            ole.CoUninitialize()


class Assets:
    def __init__(self, directory: Path):
        if not directory.is_absolute():
            raise ProtocolError('DATA_DIRECTORY', '宿主未提供模块数据目录。')
        directory.mkdir(parents=True, exist_ok=True)
        self.library = Library(directory)
        self.index = Index(directory)

    def call(self, op: str, params: dict):
        if op not in METHODS or set(params) != METHODS[op]:
            raise ProtocolError('INVALID_PARAMS', '资源请求字段不匹配。')
        if op == 'roots':
            return self.library.roots
        if op == 'add':
            return self.library.add(params['path'])
        key = params['root']
        item = self.library.find(key)
        root = Path(item['path'])
        if op == 'remove':
            self.index.remove(key)
            self.library.save([row for row in self.library.roots if row is not item])
            return self.library.roots
        if op == 'index.status':
            return self.index.status(key)
        if op == 'index.cancel':
            return self.index.cancel(key)
        if op == 'index.start':
            checked(root, folder=True)
            return self.index.start(key, root)
        if op == 'list':
            folder = validate_relative(params['folder'], empty=True)
            search, category, offset = params['search'], params['category'], params['offset']
            if (not isinstance(search, str) or len(search) > 160 or (search and not search.isprintable())
                    or not isinstance(category, str) or (category and category not in CATEGORIES)
                    or type(offset) is not int or not 0 <= offset <= 2_000_000_000
                    or (folder and ignore(folder.split('/')[-1], True))):
                raise ProtocolError('INVALID_PARAMS', '请检查搜索词、分类和页码。')
            args = (search, category, offset, PAGE_SIZE)
            mode = params['mode']
            if mode == 'index':
                result = self.index.query(key, folder, *args)
            elif mode in ('live', 'stars'):
                result = listing(root, folder, item['stars'] if mode == 'stars' else None, *args)
            else:
                raise ProtocolError('INVALID_PARAMS', '未知的资源视图。')
            return {**result, 'limit': PAGE_SIZE}
        rel = validate_relative(params['path'])
        if op == 'destination':
            return destination(root, rel, self.library.roots)
        if op == 'star':
            return self.library.star(item, rel, params['enabled'])
        path = root / rel
        info = checked(path, folder=False)
        if op == 'scene.files':
            if path.suffix.lower() not in ('.fbx', '.obj', '.anim', '.psk', '.psa', '.uasset'):
                raise ProtocolError('INVALID_PARAMS', '请选择可预览的模型或动作。')
            scene = resolve_export(root, rel) if path.suffix.lower() == '.uasset' else rel
            return {**companions(root, scene, paged=True), 'scene': scene, 'entry': details(path, rel, info)}
        if op == 'scene.motions':
            return motions(root, rel, params['offset'])
        if op == 'scene.chunk':
            if params['offset'] == 0:
                validate_motion(root, rel)
            return scene_chunk(path, params['stamp'], params['offset'], info)
        if op == 'preview':
            content = mesh_preview(path) if path.suffix.lower() in ('.obj', '.fbx') else preview(path)
            return {'entry': details(path, rel, info), 'content': content}
        if op == 'thumbnail':
            return thumbnail(path)
        if op == 'media':
            return media_chunk(path, params['stamp'], params['offset'])
        if op == 'reveal':
            return _reveal(path)
        raise ProtocolError('METHOD_NOT_FOUND', '未注册的资源操作。')


def register(registry: MethodRegistry) -> None:
    service: Assets | None = None

    def handler(op: str):
        def invoke(params: dict) -> MethodResult:
            nonlocal service
            try:
                if service is None:
                    service = Assets(Path(os.environ.get('OPENDESK_MODULE_DATA_DIR', '')))
                return MethodResult(service.call(op, params))
            except OSError as exc:
                raise ProtocolError('RESOURCE_IO', f'无法访问资源或数据目录（{type(exc).__name__}），请检查路径和权限后刷新。') from exc
        return invoke

    for name in METHODS:
        registry.register('gameassets.' + name, handler(name))
