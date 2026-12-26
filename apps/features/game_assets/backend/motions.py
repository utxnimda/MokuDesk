"""Bounded, read-only discovery of motion sources for one character model."""
from __future__ import annotations

import json
from pathlib import Path
import re

from opendesk_worker.protocol import ProtocolError

from .catalog import checked, classify, validate_relative
from .companions import _MODEL_DIRS, _MOTION_DIRS, _Nearby, _STYLE, _TRUNCATED, _action_order, _locations

_MODELS = {'.psk', '.fbx', '.obj'}
_SOURCES = {'.fbx', '.anim', '.psa'}
_FOLDERS = {name.casefold() for name in _MOTION_DIRS}
_MESHES = {name.casefold() for name in _MODEL_DIRS}
_PAGE = 256
_ENTRIES = 16384
_DEPTH = 4
_PREFIX = re.compile(r'^(?:skm?|skel|as|anim|a)_')
_SKIN_VARIANT = re.compile(r'_(?:skin_?)?\d+(?:_low)?$|_low$')
_ACTION = re.compile(r'(?:idle|stand|walk|run|jump|attack|skill|hurt|death|dead|appear|leave|idol|magic|hit|roll|dance)'
                     r'(?:\d+|[_ .-].*)?$', re.I)


def _key(name: str) -> str:
    """Compare entire character identifiers. A match on the first token alone is unsafe."""
    name = _PREFIX.sub('', name.casefold().partition('@')[0])
    return _STYLE.sub('', name).removeprefix('h_')


def _loose_motion(path: Path, family: str) -> bool:
    # Some raw exports use Guy_Run.fbx next to Guy@Skin.fbx instead of Guy@Run.fbx.
    name = _PREFIX.sub('', path.stem.casefold()).removeprefix('h_')
    return bool(_ACTION.fullmatch(name) or
                family and name.startswith(family) and name[len(family):len(family) + 1] in ('_', ' ', '-', '.')
                and _ACTION.fullmatch(name[len(family) + 1:]))


def _is_export(path: Path) -> bool:
    parts = [part.casefold() for part in path.parts]
    return any(parts[i:i+3] == ['saved', 'mokudesk', 'ue'] for i in range(len(parts) - 3))


class _Search:
    def __init__(self, root: Path, model: Path):
        self.model = model
        self.near = _Nearby(root, entries=_ENTRIES)
        self.results: dict[Path, str] = {}
        self.visited: set[Path] = set()
        self.export = _is_export(root / model.parent)
        self.family = _key(model.stem)
        self.aliases = {self.family} - {''}
        self.others: set[str] = set()

    def _read(self, folder: Path, extensions: set[str]) -> tuple[list[Path], list[Path]]:
        if folder in self.visited:
            return [], []
        if len(self.visited) >= 256:
            self.near.warnings.add(_TRUNCATED)
            return [], []
        self.visited.add(folder)
        children: list[Path] = []
        files = self.near.files(folder, children=children, extensions=extensions)
        return files, sorted(children)

    def _owner(self, name: str) -> str:
        # Exact owner and longest delimited prefix win, e.g. Hero_2 before Hero.
        for key in dict.fromkeys((name.casefold(), _key(name))):
            if key in self.aliases or key in self.others:
                return key
            for match in reversed(list(re.finditer(r'[_ .-]', key))):
                owner = key[:match.start()]
                if owner in self.aliases or owner in self.others:
                    return owner
        return ''

    def _collect(self, files: list[Path], reason: str, *, dedicated: bool, scoped: bool = False,
                 legacy_export: bool = False):
        # An extension directory may use a historical FBX rig name. Only accept
        # this alias when its corresponding Unity take is present alongside it.
        alternate = {p.stem.casefold() for p in files if p.suffix.lower() == '.anim'} if legacy_export else set()
        for path in files:
            ext = path.suffix.lower()
            if path == self.model or ext not in _SOURCES:
                continue
            if self.export and dedicated:
                if ext == '.fbx':
                    self.results[path] = 'UE Skeleton'
                continue
            if ext == '.fbx':
                if '@' in path.stem and classify(path.as_posix()) == 'model':
                    continue
                if not dedicated and '@' not in path.stem and not _loose_motion(path, self.family):
                    continue
            if '@' in path.stem:
                if (_key(path.stem) not in self.aliases
                        and not (ext == '.fbx' and path.stem.partition('@')[2].casefold() in alternate)):
                    continue
            else:
                owner = self._owner(path.stem)
                if owner in self.others or (not owner and self.others and not scoped):
                    continue
            self.results[path] = reason

    def _tree(self, folder: Path, reason: str, *, depth: int = 0, scoped: bool = False):
        files, children = self._read(folder, _SOURCES)
        self._collect(files, reason, dedicated=True, scoped=scoped)
        if depth >= _DEPTH:
            if children:
                self.near.warnings.add(_TRUNCATED)
            return
        for child in children:
            owner = self._owner(child.name)
            if not self.export and owner in self.others:
                continue
            self._tree(child, reason, depth=depth + 1, scoped=scoped or owner in self.aliases)

    def _subfolders(self, children: list[Path], reason: str):
        for child in children:
            if child.name.casefold() in _FOLDERS:
                self._tree(child, reason)

    def _parallel(self, parent: Path):
        # Models/<role>/... next to Animations/<role>/.... Never descend into
        # unrelated character folders, even if this Model folder has only one mesh.
        _, siblings = self._read(parent.parent.parent, set())
        roles = self.aliases | {_key(parent.name)}
        for folder in siblings:
            if folder.name.casefold() not in _FOLDERS:
                continue
            files, children = self._read(folder, _SOURCES)
            direct = [p for p in files if self._owner(p.stem) in self.aliases]
            self._collect(direct, '相邻动作目录', dedicated=True)
            for child in children:
                if _key(child.name) in roles:
                    self._tree(child, '角色目录', depth=1, scoped=True)

    def run(self):
        parent = self.model.parent
        files, children = self._read(parent, _MODELS | _SOURCES)
        if self.export:
            # The editor groups one mesh and its Skeleton-compatible takes in
            # one package. A neighbouring package may itself be named Models.
            for child in children:
                if child.name.casefold() == 'animations':
                    self._tree(child, 'UE Skeleton')
            return
        peers = {_key(path.stem) for path in files
                 if path.suffix.lower() in _MODELS and classify(path.as_posix()) == 'model'
                 and not _loose_motion(path, self.family) and 'weapon' not in path.stem.casefold()}
        raw = [part.casefold() for part in parent.parts[-4:-2]] == ['rawres', 'character']
        role = _key(parent.name)
        # Costume filenames may carry historical names. The directory is authoritative
        # unless a second, distinct skin in the same folder actually owns that role.
        if raw and role and (role not in peers or role == self.family):
            self.aliases.add(role)
        if raw and parent.parent.name.casefold() == 'player':
            player = role.removeprefix('p_')
            if _SKIN_VARIANT.sub('', self.family) == player:
                self.aliases.add(player)
        self.others = peers - self.aliases - {''}
        self._collect(files, '同目录', dedicated=False, scoped=raw and role in self.aliases)
        self._subfolders(children, '动作目录')
        if parent.name.casefold() in _MESHES:
            _, siblings = self._read(parent.parent, set())
            self._subfolders(siblings, '相邻动作目录')
        elif parent.parent.name.casefold() in _MESHES:
            self._parallel(parent)
        if not raw or role not in self.aliases:
            return
        # Stay within this project's RawRes/PrefabRes pair. Never search another
        # version of the project for a character with the same name.
        _, folders = _locations(self.model)
        for folder in sorted(folders):
            if folder.parent == parent:
                continue
            if folder.name.casefold() == 'animation':
                reason = '高清预制体' if folder.parents[1].name.casefold() == 'herohd' else '预制体'
                self._tree(folder, reason, scoped=True)
            else:
                extra = folder.parent.name.casefold() == 'hero_exanim'
                reason = '扩展动作' if extra else '基础套装'
                files, children = self._read(folder, _SOURCES)
                self._collect(files, reason, dedicated=False, scoped=True, legacy_export=extra)
                self._subfolders(children, reason)


def motions(root: Path, rel: str, offset: int) -> dict:
    """Resolve afresh on every page; do not persist a second copy of the asset index."""
    model = Path(validate_relative(rel))
    if not root.is_absolute() or model.suffix.lower() not in _MODELS:
        raise ProtocolError('INVALID_ENTRY', '请选择 FBX、PSK 或 OBJ 模型。')
    if type(offset) is not int or not 0 <= offset <= _ENTRIES:
        raise ProtocolError('INVALID_PARAMS', '请检查动作列表页码。')
    checked(root / model, folder=False)
    search = _Search(root, model)
    search.run()
    paths = sorted(search.results, key=_action_order)
    items = []
    size = 0
    for path in paths[offset:offset + _PAGE]:
        item = {'path': path.as_posix(), 'reason': search.results[path]}
        size += len(json.dumps(item)) + 2
        if size > 1024**2:
            break
        items.append(item)
    end = offset + len(items)
    return {'items': items, 'next': end if end < len(paths) else None,
            'total': len(paths), 'warnings': sorted(search.near.warnings)}
