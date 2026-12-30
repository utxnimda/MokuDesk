"""One editable YAML per album. The marker owns ID order, generation and format."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import stat
from urllib.parse import quote
from uuid import uuid4

import yaml

from work_catalog_yaml.persistence import FileWrite
from work_catalog_yaml.yaml_cache import YamlParseCache
from . import model


_MAX_DOCUMENT = 2 * 1024**2
_CACHE = YamlParseCache(max_entries=2048)


class _Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    def construct_mapping(self, node, deep=False):
        # SafeLoader alone silently replaces duplicate keys. This schema does
        # not use merge keys, aliases or non-string mapping keys.
        if not isinstance(node, yaml.MappingNode):
            raise ValueError("图集 YAML 字段格式不正确")
        for key, _ in node.value:
            if key.tag != "tag:yaml.org,2002:str":
                raise ValueError("图集 YAML 仅允许文本字段名")
        result = super().construct_mapping(node, deep=deep)
        if len(node.value) != len(result):
            raise ValueError("图集 YAML 含重复字段")
        return result


class _Dumper(getattr(yaml, "CSafeDumper", yaml.SafeDumper)):
    def ignore_aliases(self, data):
        # A source referenced by both the album and its version is not a YAML alias.
        return True

    def represent_scalar(self, tag, value, style=None):
        # The video catalog uses a YAML 1.2 reader. Keep e.g. 0008 and 4e31
        # textual even when the YAML 1.1 emitter would leave them unquoted.
        if tag == "tag:yaml.org,2002:str" and re.match(r"^[+-]?(?:\d|\.\d)", value):
            style = "'"
        return super().represent_scalar(tag, value, style)


def load_document(source):
    """Read a bounded YAML tree without aliases or duplicate keys."""
    depth = 0
    for event in yaml.parse(source, Loader=_Loader):
        if isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
            depth += 1
        if isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
            depth -= 1
        if depth > 16 or isinstance(event, yaml.AliasEvent):
            raise ValueError("图集 YAML 层级过深或包含别名")
    return yaml.load(source, Loader=_Loader)


def _source_ref(source):
    if source["externalId"]:
        return ":".join(quote(source[k], safe="") for k in ("platform", "kind", "externalId"))
    return source["url"]


def document(row):
    """Persist each URL once. Reordering the source list cannot change membership."""
    versions = []
    for version in row["variants"]:
        item = version.copy()
        item["sourceRefs"] = [_source_ref(s) for s in item.pop("sources", [])]
        versions.append(item)
    return {"schema_version": 2, "album": dict(row, variants=versions)}


def _parse(source):
    state = load_document(source)
    if (not isinstance(state, dict) or set(state) != {"schema_version", "album"}
            or type(state["schema_version"]) is not int or state["schema_version"] != 2):
        raise ValueError("图集 YAML 数据格式或版本不兼容")
    album = state["album"]
    if not isinstance(album, dict):
        raise ValueError("图集格式错误")
    sources = [model._source(s, stored=True) for s in model._rows(album.get("sources"), "来源", 2048)]
    by_ref = {_source_ref(s): s for s in sources}
    if len(by_ref) != len(sources):
        raise ValueError("图集来源键重复")
    for version in model._rows(album.get("variants"), "版本"):
        if not isinstance(version, dict) or "sources" in version:
            raise ValueError("收集版本须使用 sourceRefs 关联图集来源")
        refs = model._rows(version.pop("sourceRefs", None), "版本来源", 2048)
        if any(not isinstance(ref, str) or ref not in by_ref for ref in refs):
            raise ValueError("存在未登记的版本来源")
        version["sources"] = [by_ref[ref] for ref in refs]
    row = model.album(album, stored=True)
    if any(not v.get("variantId") for v in row["variants"]):
        raise ValueError("图集收集版本缺少稳定 ID")
    return row


def decode(raw: bytes, identity: str):
    try:
        source = raw.decode("utf-8")
        # Compare actual contents even for external edits with preserved mtime.
        row = _CACHE.parse(source, lambda: _parse(source))
        if row["id"] != identity:
            raise ValueError("图集 ID 与文件名不匹配")
        return row
    except (yaml.YAMLError, ValueError, RecursionError, OverflowError) as exc:
        raise ValueError(f"图集 {identity}.yaml 无法读取，请检查数据。{exc}") from exc


def ids(state):
    values = state.get("album_ids")
    if (set(state) != {"schema_version", "album_ids", "generation"} or not isinstance(values, list)
            or not isinstance(state["generation"], str) or not re.fullmatch("[a-f0-9]{32}", state["generation"])
            or any(not isinstance(i, str) or not re.fullmatch("[a-f0-9]{32}", i) for i in values)
            or len(set(values)) != len(values)):
        raise ValueError("图集 ID 清单不正确，请检查 albums.json")
    return values


def _check(path: Path, *, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise ValueError(f"图集 YAML 路径不能使用链接、联接或特殊文件：{path}")
    return True


def check_members(path, identities):
    folder = path.parent / "albums"
    expected = {f"{identity}.yaml" for identity in identities}
    found = ({p.name for p in folder.iterdir() if p.suffix.casefold() in (".yaml", ".yml")}
             if _check(folder, directory=True) else set())
    if expected != found:
        raise ValueError("图集清单与 YAML 文件不一致，请检查 albums.json 和 " + min(expected ^ found))


def _read_file(folder, identity):
    path = folder / f"{identity}.yaml"
    if not _check(path):
        raise ValueError(f"图集文件不存在：{path.name}")
    with path.open("rb") as stream:
        raw = stream.read(_MAX_DOCUMENT + 1)
    if len(raw) > _MAX_DOCUMENT:
        raise ValueError(f"图集 YAML 文件超过大小限制：{path.name}")
    return raw


def read_member(path, identity):
    """Reader hot path. Identity has already been checked against the manifest."""
    folder = path.parent / "albums"
    _check(folder, directory=True)
    return decode(_read_file(folder, identity), identity)


@dataclass(frozen=True)
class Snapshot:
    marker: bytes
    files: dict[str, bytes]

    def revision(self):
        digest = hashlib.sha256(self.marker)
        for raw in self.files.values():
            digest.update(hashlib.sha256(raw).digest())
        return digest.hexdigest()


def read(path, marker, identities):
    check_members(path, identities)
    files = {}
    rows = []
    for identity in identities:
        raw = _read_file(path.parent / "albums", identity)
        files[identity] = raw
        rows.append(decode(raw, identity))
    model.validate_unique(rows)
    return Snapshot(marker, files), rows


def prepare(path, previous, changed, limit, writes):
    """Prepare a batch. Publish the new membership only after its records."""
    if isinstance(previous, Snapshot):
        marker, files = previous.marker, previous.files.copy()
    else:
        marker, files = previous, {}
    modified = not isinstance(previous, Snapshot)
    for row in changed:
        identity = row["id"]
        if identity in files and row == decode(files[identity], identity):
            # Preserve user formatting and the revision on no-op edits.
            continue
        raw = yaml.dump(document(row), Dumper=_Dumper,
                        default_flow_style=False, sort_keys=False, allow_unicode=True,
                        width=4096, encoding="utf-8")
        if len(raw) > _MAX_DOCUMENT:
            raise ValueError("图集 YAML 文件超过大小限制，未保存")
        if decode(raw, identity) != row:
            raise ValueError(f"图集 {identity} YAML 回读不一致，未保存")
        if raw != files.get(identity):
            target = path.parent / "albums" / f"{identity}.yaml"
            writes.append(FileWrite(target, raw, files.get(identity)))
            files[identity] = raw
            modified = True
    if modified:
        # Existing thumbnail consumers watch the marker's file identity.
        state = {"schema_version": 2, "generation": uuid4().hex, "album_ids": list(files)}
        data = (json.dumps(state, indent=2) + "\n").encode("utf-8")
        if len(data) > limit:
            raise ValueError("图集清单超过大小限制，未保存")
        writes.append(FileWrite(path, data, marker))
        marker = data
    return Snapshot(marker, files)
