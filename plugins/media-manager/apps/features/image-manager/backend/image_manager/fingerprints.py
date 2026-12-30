"""Page inventories live separately from the small, frequently read album records."""
from __future__ import annotations

import hashlib
import re

import yaml

from work_catalog_yaml.persistence import FileWrite, commit_file_writes, directory_write_transaction
from . import scan, service, yaml_store


_LIMIT = 12 * 1024**2


def content_id(pages):
    """A multiset of byte-exact pages. File names, sources and order can differ."""
    if not isinstance(pages, list) or not 1 <= len(pages) <= 10_000:
        raise ValueError("版本指纹须含 1 至 10000 张图片")
    seen = set()
    for item in pages:
        if not isinstance(item, dict):
            raise ValueError("图片指纹字段错误")
        name = item.get("name")
        if (not isinstance(name, str) or not name or len(name) > 1024 or "/" in name or "\\" in name
                or name in seen or item.get("format") not in scan._IMAGE_TYPES.values()
                or not all(type(item.get(k)) is int and item[k] >= 0 for k in ("bytes", "mtimeNs", "width", "height"))
                or not isinstance(item.get("sha256"), str) or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
                or not isinstance(item.get("md5"), str) or not re.fullmatch("[a-f0-9]{32}", item["md5"])
                or ("sameImageAs" in item and not re.fullmatch("[1-9][0-9]*", str(item["sameImageAs"])))):
            raise ValueError("图片指纹、文件名或格式错误")
        seen.add(name)
    return hashlib.sha256(b"".join(sorted(bytes.fromhex(p["sha256"]) for p in pages))).hexdigest()


def encode(album_id, version, pages):
    identity = content_id(pages)
    if "fileNames" in version and {p["name"] for p in pages} != set(version["fileNames"]):
        raise ValueError("共享散图文件与登记清单不符，请检查缺失或改名的图片")
    if len(pages) != version["imageCount"] or sum(p["bytes"] for p in pages) != version["sizeBytes"]:
        raise ValueError("指纹清单与版本统计不符")
    version.update(contentId=identity, fileCount=len(pages))
    payload = dict(schema_version=1, albumId=album_id, variantId=version["variantId"],
                   contentId=identity, pages=pages)
    raw = yaml.dump(payload, Dumper=yaml_store._Dumper, allow_unicode=True,
                    encoding="utf8", sort_keys=False, width=4096)
    if len(raw) > _LIMIT:
        raise ValueError("图集文件清单过大")
    return raw


def _path(catalog, variant):
    key = variant["variantId"]
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("版本 ID 无效")
    folder = catalog.parent / "files"
    yaml_store._check(folder, directory=True)
    path = folder / (key + ".yaml")
    yaml_store._check(path)
    return path


def read(catalog, album_id, version):
    if not version.get("contentId"):
        return {}
    path = _path(catalog, version)
    try:
        with path.open("rb") as stream:
            raw = stream.read(_LIMIT + 1)
        if len(raw) > _LIMIT:
            raise ValueError("图集文件清单过大")
        doc = yaml_store.load_document(raw.decode("utf8"))
        if (not isinstance(doc, dict) or type(doc.get("schema_version")) is not int or doc["schema_version"] != 1
                or doc.get("albumId") != album_id or doc.get("variantId") != version["variantId"]
                or doc.get("contentId") != version["contentId"] or content_id(doc.get("pages")) != version["contentId"]
                or len(doc["pages"]) != version["fileCount"]
                or "fileNames" in version and {p["name"] for p in doc["pages"]} != set(version["fileNames"])
                or sum(p["bytes"] for p in doc["pages"]) != version["sizeBytes"]):
            raise ValueError("指纹记录与收集版本不匹配")
        return {p["name"]: p for p in doc["pages"]}
    except (yaml.YAMLError, ValueError, OSError, RecursionError, OverflowError) as exc:
        raise ValueError(f"请检查或重建图集文件清单 {path.name}：{exc}") from exc


def index_version(album_id, variant_id, revision):
    """Explicit local indexing only. Changing a record never reads arbitrary media."""
    from . import reader

    state = service.list_albums({})
    if state["revision"] != revision:
        raise ValueError("图集已变更，请刷新后重试")
    row = next((a for a in state["albums"] if a["id"] == album_id), None)
    version = next((v for v in (row or {}).get("variants", []) if v.get("variantId") == variant_id), None)
    if not version or not variant_id:
        raise ValueError("图集或 YAML 版本不存在")
    catalog = service._path()
    target = _path(catalog, version)
    if target.exists() and target.stat().st_size > _LIMIT:
        raise ValueError("原图集文件清单过大")
    previous = target.read_bytes() if target.exists() else None
    pages, signatures = [], {}
    for path in reader.list_files(version):
        sig = reader._signature(path)
        sha = hashlib.sha256()
        md5 = hashlib.md5(usedforsecurity=False)
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(chunk)
                md5.update(chunk)
        fmt = scan._IMAGE_TYPES[path.suffix[1:].lower()]
        folder = scan.Folder(path.parent)
        scan._measure(folder, path, fmt)
        width, height = next(iter(folder.dimensions))
        page = dict(name=path.name, bytes=sig[2], mtimeNs=sig[3], md5=md5.hexdigest(),
                    sha256=sha.hexdigest(), format=fmt, width=width, height=height)
        match = scan._POST.search(path.name)
        if match and match[1] in version["yandePostIds"]:
            page["yandePostId"] = match[1]
        signatures[path] = sig
        pages.append(page)
    if previous:
        # Retain verified visual relationships only for unchanged bytes.
        try:
            prior = yaml_store.load_document(previous.decode("utf-8"))
        except (yaml.YAMLError, OverflowError, RecursionError) as exc:
            raise ValueError("原清单无法读取") from exc
        if (not isinstance(prior, dict) or prior.get("schema_version") != 1
                or prior.get("albumId") != album_id or prior.get("variantId") != variant_id
                or content_id(prior.get("pages")) != prior.get("contentId")):
            raise ValueError("原清单身份或指纹不符，请先核对")
        refs = {p["sha256"]: p["sameImageAs"] for p in prior["pages"] if "sameImageAs" in p}
        known = {p.get("yandePostId") for p in pages}
        for page in pages:
            anchor = refs.get(page["sha256"])
            if anchor and anchor in known:
                page["sameImageAs"] = anchor
        flagged = {p["sha256"]: p["status"] for p in prior["pages"] if p.get("status") == "truncated"}
        for page in pages:
            if page["sha256"] in flagged:
                page["status"] = flagged[page["sha256"]]
    version.update(imageCount=len(pages), sizeBytes=sum(p["bytes"] for p in pages))
    payload = encode(album_id, version, pages)
    with directory_write_transaction(catalog.parent):
        snapshot, _ = service._read(catalog)
        if not isinstance(snapshot, yaml_store.Snapshot) or revision != snapshot.revision():
            raise ValueError("图集已变更，请刷新后重试")
        if {p: reader._signature(p) for p in reader.list_files(version)} != signatures:
            raise ValueError("图片目录已发生变化，请重新核验")
        writes = [FileWrite(_path(catalog, version), payload, previous)] if payload != previous else []
        data = yaml_store.prepare(catalog, snapshot, [row], service._MAX_BYTES, writes)
        commit_file_writes(writes)
    return dict(revision=data.revision(), contentId=version["contentId"], fileCount=len(pages))
