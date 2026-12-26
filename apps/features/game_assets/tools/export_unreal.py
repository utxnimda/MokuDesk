"""Run explicitly in the Unreal Editor with one Skeletal Mesh selected."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import stat
import tempfile
import uuid


_MANIFEST = 'MokuDesk.ue.json'
_MAX_MANIFEST = 4 * 1024**2


def _package_path(package: str) -> Path:
    if not package.startswith('/Game/'):
        raise ValueError(f'只支持项目 Content 内的资源，收到 {package}')
    parts = package[6:].split('/')
    for name in parts:
        if (not name or not name.isprintable() or name.endswith(' ') or re.search(r'[.\\:*?"<>|]', name)
                or re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$)', name)):
            raise ValueError(f'无效的资源包路径 {package}')
    return Path(*parts)


def _check(path: Path, *, directory: bool, create: bool = False):
    """Refuse symlinks and junctions before reading or creating anything below them."""
    if not path.is_absolute():
        raise ValueError('需要工程绝对路径')
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        if create:
            current.mkdir(exist_ok=True)
        info = current.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f'请使用实际目录，无法通过链接导出 {current}')
        if directory or current != path:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f'不是目录 {current}')
        elif not stat.S_ISREG(info.st_mode) or not info.st_size:
            raise ValueError(f'找不到非空文件 {current}')
    return info


def _stamp(path: Path) -> list[int]:
    info = _check(path, directory=False)
    return [info.st_size, info.st_mtime_ns]


def _export(ue, project: Path, stage: Path, asset, relative: Path, *, animation: bool) -> dict:
    package = asset.get_path_name().split('.', 1)[0]
    source = project / 'Content' / _package_path(package).with_suffix('.uasset')
    before = _stamp(source)
    target = stage / relative
    _check(target.parent, directory=True, create=True)
    if target.exists():
        raise ValueError(f'动作文件名冲突 {relative}')
    options = ue.FbxExportOption()
    options.set_editor_property('ascii', False)
    options.set_editor_property('level_of_detail', False)
    options.set_editor_property('export_preview_mesh', False)
    task = ue.AssetExportTask()
    task.object = asset
    task.exporter = ue.AnimSequenceExporterFBX() if animation else ue.SkeletalMeshExporterFBX()
    task.filename = str(target)
    task.options = options
    task.automated = True
    task.prompt = False
    task.replace_identical = False
    if not ue.Exporter.run_asset_export_task(task) or task.errors:
        raise RuntimeError(f'UE 导出失败 {package}。{", ".join(map(str, task.errors))}')
    result = _stamp(target)
    if result[0] > 64 * 1024**2:
        raise ValueError(f'导出文件超过查看器的 64 MiB 限制 {package}')
    if before != _stamp(source):
        raise RuntimeError(f'导出时原件已变化，请重新导出 {package}')
    return dict(package=package, sourceStamp=before, output=relative.as_posix(), outputStamp=result)


def _publish(stage: Path, destination: Path, base: Path, package: str):
    """Swap only a complete preview. Keep previous exports out of action discovery."""
    try:
        _check(destination, directory=True)
    except FileNotFoundError:
        stage.rename(destination)
        return
    marker = destination / _MANIFEST
    conflict = ValueError(f'目标包含其他文件或被修改，请先移走原目录 {destination}')
    try:
        if _stamp(marker)[0] > _MAX_MANIFEST:
            raise ValueError
        old = json.loads(marker.read_text(encoding='utf-8'))
        if (not isinstance(old, dict) or type(old.get('schemaVersion')) is not int
                or old['schemaVersion'] != 1 or old.get('package') != package
                or old.get('output') != destination.name + '.fbx' or not isinstance(old.get('motions'), list)):
            raise ValueError
        # Inspect actual names only. No path read from the manifest is ever opened.
        expected = {item['output']: item['outputStamp'] for item in [old, *old['motions']]}
        if len(expected) != len(old['motions']) + 1 or any(
                not name.endswith('.fbx') or name.count('/') > 2 for name in expected):
            raise ValueError
        folders = {p.as_posix() for name in expected for p in Path(name).parents if p.parts}
    except (FileNotFoundError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise conflict from exc
    pending = [destination]
    while pending:
        for path in pending.pop().iterdir():
            name = path.relative_to(destination).as_posix()
            if name in folders:
                _check(path, directory=True)
                pending.append(path)
            elif name != _MANIFEST and (name not in expected or expected.pop(name) != _stamp(path)):
                raise conflict
    if expected:
        raise conflict
    history = base / 'History'
    _check(history, directory=True, create=True)
    backup = history / uuid.uuid4().hex
    destination.rename(backup)
    try:
        stage.rename(destination)
    except OSError:
        backup.rename(destination)
        raise
    return backup


def _animations(ue, skeleton: str):
    registry = ue.AssetRegistryHelpers.get_asset_registry()
    registry.wait_for_completion()
    kind = ue.TopLevelAssetPath('/Script/Engine', 'AnimSequence')
    entries = registry.get_assets_by_class(kind, True)
    if entries is None:
        raise RuntimeError('读取 UE 动作注册表失败，请等待工程加载完成再试。')
    for item in entries:
        package = str(item.package_name)
        if not package.startswith('/Game/'):
            continue
        # Skip clear mismatches without loading other characters' bulk assets.
        # Missing tags and unfamiliar tag formats still undergo the object check.
        tag = item.get_tag_value('Skeleton') or ''
        match = re.fullmatch(r"(?:[^']*')?(/[^']+\.[^']+)'?", tag)
        if match and match[1].casefold() != skeleton.casefold():
            continue
        asset = item.get_asset()
        if not isinstance(asset, ue.AnimSequence):
            raise RuntimeError(f'无法加载动作 {package}，请检查工程资源。')
        rig = asset.get_editor_property('skeleton')
        if rig and rig.get_path_name() == skeleton:
            yield package, item


def run(ue):
    selected = ue.EditorUtilityLibrary.get_selected_assets()
    if len(selected) != 1 or not isinstance(selected[0], ue.SkeletalMesh):
        raise ValueError('请在内容浏览器仅选中一个 Skeletal Mesh，再执行导出。')
    mesh = selected[0]
    rig = mesh.get_editor_property('skeleton')
    if not rig:
        raise ValueError('所选模型缺少 Skeleton。')
    skeleton = rig.get_path_name()
    package = mesh.get_path_name().split('.', 1)[0]
    model = _package_path(package)
    project = Path(ue.Paths.convert_relative_path_to_full(ue.Paths.project_dir()))
    base = project / 'Saved' / 'MokuDesk'
    destination = base / 'UE' / model
    clips = sorted(_animations(ue, skeleton), key=lambda item: item[0])
    involved = {package, skeleton.split('.', 1)[0], *(name for name, _ in clips)}
    dirty = {p.get_path_name() for p in ue.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    if involved & dirty:
        raise ValueError('请先保存模型、骨架和关联动作再导出。')
    names = Counter(_package_path(name).name.casefold() for name, _ in clips)
    _check(destination.parent, directory=True, create=True)
    with tempfile.TemporaryDirectory(prefix='Export-', dir=base) as temp:
        stage = Path(temp)
        record = _export(ue, project, stage, mesh, Path(model.name + '.fbx'), animation=False)
        record.update(schemaVersion=1, skeleton=skeleton, motions=[])
        with ue.ScopedSlowTask(max(1, len(clips)), '导出角色动作') as progress:
            progress.make_dialog(True)
            for name, item in clips:
                if progress.should_cancel():
                    raise RuntimeError('已取消导出，未切换预览。')
                progress.enter_progress_frame(1, name)
                filename = _package_path(name).name
                folder = Path('Animations')
                if names[filename.casefold()] > 1:
                    parent = name.rpartition('/')[0]
                    folder /= hashlib.sha256(parent.encode('utf-8')).hexdigest()[:12]
                record['motions'].append(_export(ue, project, stage, item.get_asset(),
                                                 folder / (filename + '.fbx'), animation=True))
        raw = json.dumps(record, ensure_ascii=False, indent=2).encode('utf-8')
        if len(raw) > _MAX_MANIFEST:
            raise ValueError('动作清单超过 4 MiB，无法生成完整预览。')
        (stage / _MANIFEST).write_bytes(raw)
        backup = _publish(stage, destination, base, package)
    if backup:
        ue.log(f'旧版预览已保留在 {backup}')
    ue.log(f'MokuDesk 已导出 {package} 和 {len(clips)} 个动作到 {destination}')


if __name__ == '__main__':
    import unreal
    run(unreal)
