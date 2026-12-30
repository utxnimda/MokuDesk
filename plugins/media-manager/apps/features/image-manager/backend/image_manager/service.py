"""Workspace-scoped album list and atomic, revision-checked single-album edits."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
import stat
from uuid import uuid4

from work_catalog_yaml.layout import feature_data_root
from work_catalog_yaml.persistence import FileWrite, commit_file_writes, directory_write_transaction

from . import album_layout, model, yaml_store
from .model import album, validate_unique

_MAX_BYTES = 32 * 1024**2


def _path():
    path = feature_data_root("image-manager") / "albums.json"
    for part in (*reversed(path.parents), path, path.with_name(".nimda-catalog.lock")):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"图集数据目录或文件不能使用链接或联接：{part}")
        if part.parent == path.parent and not stat.S_ISREG(info.st_mode):
            raise ValueError(f"图集数据或锁文件必须为普通文件：{part}")
    return path


def _unique_fields(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("图集数据含重复字段，请检查 albums.json")
    return value


def _marker(path: Path):
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(data) > _MAX_BYTES:
        raise ValueError("图集数据文件超过大小限制")
    return data


@lru_cache(maxsize=1)
def _manifest(data):
    try:
        state = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("图集数据无法解析，请检查 albums.json") from exc
    if not isinstance(state, dict) or type(state.get("schema_version")) is not int:
        raise ValueError("图集数据格式或版本不兼容，请检查 albums.json")
    if state["schema_version"] == 2:
        return yaml_store.ids(state), None
    if (set(state) != {"schema_version", "albums"} or state["schema_version"] != 1
            or not isinstance(state["albums"], list)):
        raise ValueError("图集数据格式或版本不兼容，请检查 albums.json")
    return None, state["albums"]


def _read(path: Path):
    data = _marker(path)
    if data is None:
        yaml_store.check_members(path, [])
        return None, []
    identities, legacy = _manifest(data)
    if identities is not None:
        return yaml_store.read(path, data, identities)
    yaml_store.check_members(path, [])
    albums = [album(record, stored=True) for record in legacy]
    if any("fileNames" in v for a in albums for v in a["variants"]):
        raise ValueError("共享散图文件清单须使用 YAML 图集库")
    validate_unique(albums)
    return data, albums


def _revision(data):
    if isinstance(data, yaml_store.Snapshot):
        return data.revision()
    return hashlib.sha256(data or b"").hexdigest()


def list_albums(body):
    if body != {}:
        raise ValueError("读取图集列表不接受其他参数")
    path = _path()
    if path.parent.is_dir() and (path.parent / ".nimda-catalog.lock").exists():
        with directory_write_transaction(path.parent):
            data, albums = _read(path)
    else:
        data, albums = _read(path)
    return {"revision": _revision(data), "albums": albums}


def migrate_to_yaml(revision, albums=None):
    """Explicit v1 migration for local administration, never invoked by listing.

    An optional replacement list can carry verified metadata/path changes from
    the same migration. It cannot add, remove, or reorder album identities.
    """
    path = _path()
    with directory_write_transaction(path.parent):
        previous, original = _read(path)
        if not isinstance(previous, bytes):
            raise ValueError("仅可迁移已有的 v1 图集库")
        if revision != _revision(previous):
            raise ValueError("图集列表已变更，请刷新后重试")
        rows = original if albums is None else [album(row, stored=True) for row in albums]
        if [row["id"] for row in rows] != [row["id"] for row in original]:
            raise ValueError("迁移必须保留图集 ID 和原有顺序")
        for row in rows:
            model.ensure_ids(row)
        validate_unique(rows)
        writes = []
        data = yaml_store.prepare(path, previous, rows, _MAX_BYTES, writes)
        commit_file_writes(writes)
        return {"revision": _revision(data), "albums": rows}


def _v1_compatible(record):
    """A v1 reader rejects even empty keys introduced by the newer editor."""
    error = "当前是 v1 图集库，这些资料需要先显式迁移到 YAML 图集库再保存"
    for key in model._EXTRA:
        if record.pop(key, None):
            raise ValueError(error)
    for version in record["variants"]:
        # The editor also presents a v1 sourceUrl as a linked source when
        # that exact URL is already in the album's source list.
        sources = version.get("sources", [])
        if len(sources) == 1 and version["sourceUrl"] and sources[0]["url"] == version["sourceUrl"]:
            del version["sources"]
        for key in model._COLLECTION:
            if version.pop(key, None):
                raise ValueError(error)


def _shared_home(record):
    """Infer only a shared album directory, without probing offline volumes."""
    from .scan import _IMAGE_TYPES

    homes = set()
    for version in record["variants"]:
        path = model._path_key(version["path"])
        directory = path.parent if path.suffix[1:].lower() in _IMAGE_TYPES else path
        home = album_layout.album_home(directory, record["title"])
        if home is None:
            return ""
        homes.add(home)
    return str(homes.pop()) if len(homes) == 1 else ""


def save(body, *, collected_sources=None):
    if (not isinstance(body, dict) or set(body) - {"coverDataUrl"} != {"revision", "album"}
            or not isinstance(body["revision"], str)):
        raise ValueError("请提供当前版本和一份图集记录")
    row = body["album"]
    record = album(row, stored=isinstance(row, dict) and bool(row.get("id")))
    # Reject malformed paths and duplicate variants before creating the data directory.
    validate_unique([record])
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with directory_write_transaction(path.parent):
        previous, albums = _read(path)
        if _revision(previous) != body["revision"]:
            raise ValueError("图集列表已变更，请刷新后重试")
        original_cover = ""
        previous_title = None
        use_yaml = previous is None or isinstance(previous, yaml_store.Snapshot)
        if record["id"]:
            for index, existing in enumerate(albums):
                if existing["id"] == record["id"]:
                    if use_yaml:
                        model.reconcile_versions(existing, record, collecting=collected_sources is not None)
                    original_cover = existing["coverUrl"]
                    previous_title = existing["title"]
                    albums[index] = record
                    break
            else:
                raise ValueError("待修改的图集不存在，请刷新后重试")
        else:
            record["id"] = uuid4().hex
            if use_yaml:
                model.reconcile_versions(None, record)
            albums.append(record)
        if use_yaml:
            if not record.get("directory") and (home := _shared_home(record)):
                record["directory"] = home
            home = model._path_key(record["directory"]) if record.get("directory") else None
            if (home and album_layout.library_root(home) and home.parent.name != album_layout.INCOMING
                    and record.get("archiveState") != "Loose" and not record["title"].startswith("散图 ")
                    and previous_title != record["title"]):
                album_layout.format_record(record)
            model.ensure_ids(record)
            if collected_sources is not None:
                # Local collection adapters can link their confirmed subset
                # of album sources under this same lock and revision check.
                variant_index, sources = collected_sources
                target = record["variants"][variant_index]["sources"]
                for source in sources:
                    if source not in record["sources"]:
                        raise ValueError("版本来源不在图集来源中")
                    if source not in target:
                        target.append(source.copy())
        else:
            _v1_compatible(record)
        validate_unique(albums)
        if record["coverUrl"] and record["coverUrl"] != original_cover:
            raise ValueError("不能直接指定图集封面地址，请选择本地图片")
        writes = []
        record["coverUrl"] = original_cover
        if "coverDataUrl" in body:
            # Browsing albums and editing metadata do not require image codecs.
            from . import covers
            record["coverUrl"], cover_write = covers.prepare(body["coverDataUrl"])
            if cover_write:
                writes.append(cover_write)
        if use_yaml:
            data = yaml_store.prepare(path, previous, [record], _MAX_BYTES, writes)
        else:
            # Existing v1 workspaces stay on their original format until explicit migration.
            state = {"schema_version": 1, "albums": [
                item if item["coverUrl"] else {k: v for k, v in item.items() if k != "coverUrl"}
                for item in albums
            ]}
            data = (json.dumps(state, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            if len(data) > _MAX_BYTES:
                raise ValueError("图集数据文件超过大小限制，未保存")
            if data != previous:
                writes.append(FileWrite(path, data, previous))
        if writes:
            commit_file_writes(writes)
        return {"revision": _revision(data), "albums": albums}
