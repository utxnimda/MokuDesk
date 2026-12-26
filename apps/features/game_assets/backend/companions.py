"""Discover nearby assets in a fixed set of local folders, never by following file references."""
from __future__ import annotations

import json
import math
import os
import re
import stat
import time
from pathlib import Path

from opendesk_worker.protocol import ProtocolError

from .catalog import checked, classify, ignore, is_link, valid_segment, validate_relative
from .preview import IMAGE_FORMATS

_MOTION_DIRS = ('Animation', 'Animations', 'Motion', 'Motions', 'Anim', 'Anims', 'Clips', '动作', '3D动作', '动画')
_MODEL_DIRS = ('Model', 'Models', 'Mesh', 'Meshes', 'SkeletalMeshes', '模型')
_MATERIAL_DIRS = ('Materials', 'Material', 'Textures', 'Texture', 'Maps')
_STYLE = re.compile(r'_style\d+(?:_\d+)?$', re.I)
_EXTENSIONS = {*IMAGE_FORMATS, '.fbx', '.obj', '.anim', '.psk', '.psa', '.mat', '.mtl'}
_GUID = re.compile(r'\bguid:\s*([0-9a-fA-F]{32})\b')
_SLOTS = {
    '_MainTex': 'main', '_BaseMap': 'main', '_BaseColorMap': 'main',
    '_BumpMap': 'normal', '_NormalMap': 'normal',
    '_EmissionMap': 'emissive', '_EmissiveColorMap': 'emissive',
}
_TRUNCATED = '附近资源较多，仅显示部分结果。可直接选择其他资源。'
_MISSING = '部分材质贴图未在附近找到，请手动选择贴图。'


class _Nearby:
    def __init__(self, root: Path, *, entries: int = 4096):
        self.root = root
        self.deadline = time.monotonic() + 3.5
        self.remaining = entries
        self.read_budget = 2 * 1024**2
        self.warnings = set()

    def files(self, folder: Path, *, children: list[Path] | None = None,
              extensions: set[str] = _EXTENSIONS) -> list[Path]:
        found = []
        if self.remaining <= 0 or time.monotonic() > self.deadline:
            self.warnings.add(_TRUNCATED)
            return found
        try:
            if folder.parts:
                validate_relative(folder.as_posix())
                if ignore(folder.name, True):
                    return found
            checked(self.root / folder, folder=True)
            with os.scandir(self.root / folder) as entries:
                for entry in entries:
                    if self.remaining <= 0 or time.monotonic() > self.deadline:
                        self.warnings.add(_TRUNCATED)
                        break
                    self.remaining -= 1
                    path = folder / entry.name
                    if not valid_segment(entry.name) or len(path.as_posix()) > 2048:
                        continue
                    if children is not None and entry.is_dir(follow_symlinks=False):
                        if not ignore(entry.name, True):
                            if is_link(entry.stat(follow_symlinks=False)):
                                self.warnings.add('部分关联目录不可访问或为链接，已跳过。')
                            else:
                                children.append(path)
                        continue
                    if path.suffix.lower() not in extensions:
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if not is_link(info) and stat.S_ISREG(info.st_mode):
                        found.append(path)
        except FileNotFoundError:
            return found  # Optional companion folder.
        except (OSError, ProtocolError):
            self.warnings.add('部分关联目录不可访问或为链接，已跳过。')
        return found

    def text(self, path: Path, limit: int = 64 * 1024) -> list[str]:
        # Only called for enumerated materials, the selected OBJ or sidecars
        # derived from validated assets. No value from file contents reaches open().
        if time.monotonic() > self.deadline or self.read_budget < limit:
            self.warnings.add(_TRUNCATED)
            return []
        try:
            validate_relative(path.as_posix())
            source = self.root / path
            before = checked(source, folder=False)
            with source.open('rb') as stream:
                if not os.path.samestat(before, os.fstat(stream.fileno())):
                    self.warnings.add('关联文件已变化，请刷新后重试。')
                    return []
                data = stream.read(limit)
            self.read_budget -= len(data)
            if b'\0' in data:
                self.warnings.add('二进制材质无法读取，已跳过。')
                return []
            if before.st_size > limit:
                data = data.rpartition(b'\n')[0]
                if path.suffix.lower() in ('.mat', '.mtl'):
                    self.warnings.add(_TRUNCATED)
            return [s.strip() for s in data.decode('utf-8-sig', 'replace').splitlines() if len(s) <= 4096]
        except FileNotFoundError:
            if path.suffix.lower() != '.meta':
                self.warnings.add('附近的材质已移除，请刷新后重试。')
        except (OSError, ProtocolError):
            self.warnings.add('部分材质或元数据无法读取，已跳过。')
        return []


def _locations(selected: Path) -> tuple[Path, set[Path]]:
    """Pair the raw character and its prefab animation directory within the same project."""
    parent = selected.parent
    motions = set()
    if parent.name.lower() in {s.lower() for s in _MOTION_DIRS}:
        motions.add(parent)
        parent = parent.parent
    parts = parent.parts
    lower = [s.lower() for s in parts]
    # PrefabRes/<group>/[SingleAvatar|NoAvatar/]Base/<role>/Animation
    prefab_source = False
    for length in (5, 4):
        if (len(parts) >= length and lower[-length] == 'prefabres' and lower[-2] == 'base'
                and (length == 4 or lower[-3] in ('singleavatar', 'noavatar'))):
            parent = Path(*parts[:-length], 'RawRes', 'Character', parts[-length + 1], parts[-1])
            prefab_source = True
            break
    if lower[-3:-1] == ['prefabres', 'herohd']:
        parent = Path(*parts[:-3], 'RawRes', 'Character', 'Hero', parts[-1])
        prefab_source = True
    if len(parent.parts) >= 4 and [s.lower() for s in parent.parts[-4:-2]] == ['rawres', 'character']:
        base = parent.parents[3]
        group, role = parent.parts[-2:]
        if group.lower() in ('hero', 'hero_exanim'):
            # Alternate costume folders keep only the skin. Base actions live
            # with the first style and the extra-animation export of that role.
            role = _STYLE.sub('', role)
            if not valid_segment(role):
                return parent, motions
            motions.add(base / 'RawRes' / 'Character' / 'Hero_ExAnim' / role)
            primary = base / 'RawRes' / 'Character' / 'Hero' / (role + '_Style1')
            if prefab_source or group.lower() == 'hero_exanim':
                parent = primary
            else:
                motions.add(primary)
            group = 'Hero'
            motions.add(base / 'PrefabRes' / 'HeroHD' / role / 'Animation')
        prefab = base / 'PrefabRes' / group
        motions.update((prefab / 'SingleAvatar' / 'Base' / role / 'Animation',
                        prefab / 'NoAvatar' / 'Base' / role / 'Animation',
                        prefab / 'Base' / role / 'Animation'))
    motions.update(parent / name for name in _MOTION_DIRS)
    motions.discard(parent)
    return parent, motions


def _family(path: Path) -> str:
    stem = path.stem.partition('@')[0].casefold()
    if path.parent.parent.name.lower() in ('hero', 'hero_exanim'):
        return _STYLE.sub('', stem).removeprefix('h_')
    return stem


def _action_order(path: Path) -> tuple:
    # Put short, commonly used locomotion clips ahead of variant takes when a
    # character has more exports than the response can hold.
    action = path.stem.rsplit('@', 1)[-1].casefold()
    return action not in ('stand', 'idle', 'run', 'walk'), action, path.as_posix()


def _numbers(parts: list[str]) -> list[float]:
    try:
        values = list(map(float, parts))
    except ValueError:
        return []
    if not all(math.isfinite(v) for v in values):
        return []
    return [max(0., min(1., v)) for v in values]


def _name(value: str) -> str:
    name = value.strip().strip('"\'')
    return name if name.isprintable() and len(name) <= 255 and not re.search(r'[/\\]', name) else ''


def _guid(line: str) -> str:
    match = _GUID.search(line)
    return match[1].lower() if match else ''


def _meta(path: Path) -> Path:
    return path.with_name(path.name + '.meta')


def _aliases(lines: list[str], by_guid: dict) -> dict:
    # Unity ModelImporter.externalObjects maps a named embedded material to a .mat GUID.
    result = {}
    material = False
    name = ''
    for line in lines:
        if line.startswith('- first:'):
            material = False
            name = ''
        elif line == 'type: UnityEngine:Material':
            material = True
        elif material and line.startswith('name:'):
            name = _name(line[5:])
        elif material and line.startswith('second:'):
            target = by_guid.get(_guid(line))
            if target and name:
                result.setdefault(target, []).append(name)
            material = False
    return result


def _unity(near: _Nearby, model: Path, files: list[Path], textures: list[Path]) -> list[dict]:
    by_guid = {}
    for path in [*files, *textures]:
        guid = next((_guid(s) for s in near.text(_meta(path), 4096) if s.startswith('guid:')), '')
        if guid:
            by_guid[guid] = None if guid in by_guid else path
    aliases = _aliases(near.text(_meta(model)), by_guid)
    result = []
    for path in files:
        item = {'name': path.stem}
        slot = ''
        for line in near.text(path):
            if line.startswith('m_Name:'):
                item['name'] = _name(line[7:]) or path.stem
            elif line.startswith('- '):
                key, _, value = line[2:].partition(':')
                slot = _SLOTS.get(key, '')
                if key in ('_Color', '_BaseColor'):
                    color = _numbers(re.findall(r'\b[rgba]:\s*([^\s,}]+)', value))
                    if len(color) == 4 and (key == '_BaseColor' or 'color' not in item):
                        item['color'] = color
            elif slot and line.startswith('m_Texture:'):
                guid = _guid(line)
                texture = by_guid.get(guid)
                if texture in textures:
                    item[slot] = texture.as_posix()
                elif slot == 'main' and guid and guid not in by_guid:
                    # Old exports sometimes retain the pre-rename texture GUID.
                    # Only infer a base map for a unique, matching file stem.
                    stem = path.stem.casefold().removeprefix('the ')
                    candidates = [p for p in textures
                                  if p.stem.casefold().removeprefix('txt_').removeprefix('the ') == stem]
                    if len(candidates) == 1:
                        item['main'] = candidates[0].as_posix()
                        near.warnings.add('部分材质的主贴图引用已失效，已按文件名推测。')
                    else:
                        near.warnings.add(_MISSING)
                elif guid:
                    near.warnings.add(_MISSING)
                slot = ''
        item['aliases'] = list(dict.fromkeys([path.stem, item['name'], *aliases.get(path, [])]))[:16]
        result.append(item)
    return result


def _match(reference: str, candidates: list[Path]) -> Path | None:
    # References are labels. Even an existing absolute path or traversal is never opened.
    value = reference.strip().strip('"\'').replace('\\', '/').removeprefix('./')
    if not value or not all(valid_segment(part) for part in value.split('/')):
        return None
    name = value.rsplit('/', 1)[-1].casefold()
    matches = [p for p in candidates if p.name.casefold() == name]
    return matches[0] if len(matches) == 1 else None


def _obj(near: _Nearby, model: Path, files: list[Path], textures: list[Path]) -> list[dict]:
    sources = [path for path in files if path.stem.casefold() == model.stem.casefold()]
    for line in near.text(model, 32 * 1024):
        if line.lower().startswith('mtllib '):
            match = _match(line[7:], files)
            if match is None:
                near.warnings.add('OBJ 引用的材质库在附近缺失或有歧义。')
            elif match not in sources:
                sources.append(match)
    result = []
    for path in sources:
        current = None
        for line in near.text(path):
            if not line or line.startswith('#'):
                continue
            tokens = line.split(None, 1)
            if len(tokens) != 2:
                continue
            key, value = tokens[0].lower(), tokens[1]
            if key == 'newmtl':
                if len(result) >= 24:
                    near.warnings.add(_TRUNCATED)
                    return result
                name = _name(value) or path.stem
                current = dict(name=name, aliases=[name])
                result.append(current)
            elif current is not None:
                if key == 'kd':
                    rgb = _numbers(value.split())
                    if len(rgb) == 3:
                        current['color'] = [*rgb, 1.]
                elif key in ('d', 'tr'):
                    opacity = _numbers([value])
                    if opacity:
                        current['opacity'] = 1 - opacity[0] if key == 'tr' else opacity[0]
                elif key in ('map_kd', 'map_bump', 'bump', 'norm', 'map_ke'):
                    texture = _match(value, textures)
                    if texture:
                        slot = {'map_kd': 'main', 'map_ke': 'emissive'}.get(key, 'normal')
                        current[slot] = texture.as_posix()
                    else:
                        near.warnings.add(_MISSING)
    return result


def companions(root: Path, rel: str, *, paged: bool = False) -> dict:
    selected = Path(validate_relative(rel))
    if not root.is_absolute() or selected.suffix.lower() not in ('.obj', '.fbx', '.anim', '.psk', '.psa'):
        raise ProtocolError('INVALID_ENTRY', '请选择 FBX、OBJ、PSK 模型或支持的动作。')
    checked(root / selected, folder=False)
    near = _Nearby(root)
    parent, motion_dirs = _locations(selected)
    files = set(near.files(parent))
    files.add(selected)
    # The new viewer pages through the complete motion catalog separately.
    # Retain same-folder hints for opening a motion directly and older callers.
    if not paged:
        for folder in sorted(motion_dirs):
            files.update(path for path in near.files(folder)
                         if path.suffix.lower() in ('.anim', '.psa') or classify(path.as_posix()) == 'animation')
    family = _family(selected)
    loose = selected.suffix.lower() in ('.anim', '.psa') or (selected.parent != parent and '@' not in selected.name)
    models, motions = [], []
    for path in files:
        ext = path.suffix.lower()
        if ext in ('.anim', '.psa'):
            motions.append(path)
        elif ext in ('.obj', '.fbx', '.psk') and (loose or _family(path) == family):
            (motions if classify(path.as_posix()) == 'animation' else models).append(path)
    # An animation may sit beside separate weapon exports and static OBJ props.
    # Prefer the full FBX skin while always respecting an explicitly opened model.
    models.sort(key=lambda p: (
        p != selected, p.suffix.lower() != ('.psk' if selected.suffix.lower() == '.psa' else '.fbx'), _family(p) != family,
        not p.stem.casefold().endswith('@skin'), 'weapon' in p.stem.casefold(), p.name.casefold(),
    ))
    motions.sort(key=lambda p: (p != selected, _action_order(p)))
    for name in _MATERIAL_DIRS:
        files.update(near.files(parent / name))
    model = models[0] if models else selected
    is_obj = model.suffix.lower() == '.obj'
    materials = sorted(p for p in files if p.suffix.lower() == ('.mtl' if is_obj else '.mat'))
    textures = sorted(p for p in files if p.suffix.lower() in IMAGE_FORMATS)
    if len(models) > 16 or (not paged and len(motions) > 128) or len(materials) > 24 or len(textures) > 64:
        near.warnings.add(_TRUNCATED)
    textures = textures[:64]
    parse = _obj if is_obj else _unity
    result = dict(models=[p.as_posix() for p in models[:16]], motions=[p.as_posix() for p in motions[:128]],
                  textures=[p.as_posix() for p in textures],
                  materials=parse(near, model, materials[:24], textures) if is_obj or materials else [])
    # Even unusually long Unicode names must leave room for the protocol envelope.
    for key, items in result.items():
        while len(json.dumps(items)) > 256 * 1024:
            if key != 'motions' or not paged:
                near.warnings.add(_TRUNCATED)
            del items[len(items) // 2:]
    return {**result, 'warnings': sorted(near.warnings)}
