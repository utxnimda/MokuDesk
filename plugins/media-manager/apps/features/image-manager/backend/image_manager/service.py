"""Workspace-scoped album list and atomic, revision-checked single-album edits."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
from uuid import uuid4

from work_catalog_yaml.layout import feature_data_root
from work_catalog_yaml.persistence import FileWrite, commit_file_writes, directory_write_transaction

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


def _read(path: Path):
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        return None, []
    if len(data) > _MAX_BYTES:
        raise ValueError("图集数据文件超过大小限制")
    try:
        state = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("图集数据无法解析，请检查 albums.json") from exc
    if (not isinstance(state, dict) or set(state) != {"schema_version", "albums"}
            or type(state["schema_version"]) is not int or state["schema_version"] != 1
            or not isinstance(state["albums"], list)):
        raise ValueError("图集数据格式或版本不兼容，请检查 albums.json")
    albums = [album(record, stored=True) for record in state["albums"]]
    validate_unique(albums)
    return data, albums


def _revision(data):
    return hashlib.sha256(data or b"").hexdigest()


def list_albums(body):
    if body != {}:
        raise ValueError("读取图集列表不接受其他参数")
    data, albums = _read(_path())
    return {"revision": _revision(data), "albums": albums}


def save(body):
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
        if record["id"]:
            for index, existing in enumerate(albums):
                if existing["id"] == record["id"]:
                    original_cover = existing["coverUrl"]
                    albums[index] = record
                    break
            else:
                raise ValueError("待修改的图集不存在，请刷新后重试")
        else:
            record["id"] = uuid4().hex
            albums.append(record)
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
        # Leave coverless v1 rows in their original shape in the data repository.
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
