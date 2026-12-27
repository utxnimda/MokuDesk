"""Resolve yande.re identities using album metadata. Never infer a target from a title."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import re

from work_catalog_yaml.layout import application_root, workspace_root

from . import model, service
from .scan import _IMAGE_TYPES, _skip
from .yande_local import validate_target


def integer(value, name, low=1, high=2_147_483_647):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} 须为 {low} 至 {high} 的整数")
    return value


def require_fields(body, allowed):
    if not isinstance(body, dict) or body.keys() - allowed:
        raise ValueError("请检查 yande.re 同步参数，不能传入站点、下载地址或其他字段")


def text(value, name, limit=120):
    if (not isinstance(value, str) or not 0 < len(value) <= limit or not value.strip()
            or re.search(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]", value)):
        raise ValueError(f"{name} 须为不含控制字符的 1 至 {limit} 字文本")
    return value.strip()


def post_list(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 100:
        raise ValueError("post_ids 须为 1 至 100 个上传编号")
    return list(dict.fromkeys(integer(item, "Post") for item in values))


def _sources(row, kind):
    return {s["externalId"] for s in row["sources"] if s["platform"] == "yande.re" and s["kind"] == kind}


def _registered(row):
    return {p for v in row["variants"] for p in v["yandePostIds"]}


def describe(row, wanted):
    return {
        "album_id": row["id"], "title": row["title"], "code": row["code"],
        "pool_ids": sorted(_sources(row, "pool"), key=int),
        "source_post_ids": sorted(_sources(row, "post"), key=int),
        "variants": [
            {"variant_index": i, "label": v["label"], "directory": v["path"],
             "format": v["format"], "image_count": v["imageCount"], "post_count": len(v["yandePostIds"]),
             "matched_ids": sorted(wanted.intersection(v["yandePostIds"]), key=int)}
            for i, v in enumerate(row["variants"])
        ],
    }


def inspect_collection(body):
    require_fields(body, {"pool_id", "post_ids", "query", "page", "page_size"})
    pool = str(integer(body["pool_id"], "Pool")) if "pool_id" in body else None
    wanted = set(map(str, post_list(body["post_ids"]))) if "post_ids" in body else set()
    query = text(body["query"], "query").casefold() if "query" in body else ""
    page = integer(body.get("page", 1), "page")
    size = integer(body.get("page_size", 10), "page_size", high=20)
    rows = service.list_albums({})["albums"]
    hits, pools, posts = [], set(), Counter()
    for row in rows:
        ids = _sources(row, "pool")
        pools.update(ids)
        for variant in row["variants"]:
            posts.update(variant["yandePostIds"])
        if pool and pool not in ids:
            continue
        if wanted and wanted.isdisjoint(_registered(row) | _sources(row, "post")):
            continue
        if query and not any(query in field.casefold() for field in (
                row["id"], row["title"], row["originalTitle"], row["code"], row["artist"])):
            continue
        hits.append(row)
    return {
        "status": "ok", "page": page, "page_size": size, "total": len(hits),
        "items": [describe(r, wanted) for r in hits[(page - 1) * size:page * size]],
        "stats": {"albums": len(rows), "pools": len(pools), "unique_posts": len(posts),
                  "duplicate_ids": sum(n > 1 for n in posts.values()),
                  "highest_recorded_post": max(posts, key=int, default=None)},
    }


def check_directory(path):
    validate_target(path)
    if any(path.is_relative_to(root) for root in (workspace_root(), application_root())):
        raise ValueError("不能把图集保存到作品管理器的程序或数据工作区")
    if any((parent / ".git").exists() for parent in (path, *path.parents)):
        raise ValueError("请选择 Git 工作树以外的图片目录")


@dataclass
class Target:
    row: dict
    index: int
    path: Path
    new_entries: list[str]
    new_source: bool
    new_variant: bool

    @property
    def variant(self):
        return self.row["variants"][self.index]


def resolve_target(body, rows, pool_id, pool_name, ids):
    """Return the exact target or a read-only selection prompt. No folders are created."""
    explicit = body.get("album_id")
    if "album_id" in body and not any(r["id"] == explicit for r in rows):
        raise ValueError("指定的图集 ID 不存在，请重新查询")
    directory = Path(text(body["directory"], "directory", 500)) if "directory" in body else None
    if directory:
        check_directory(directory)
    owners = {r["id"] for r in rows if pool_id and str(pool_id) in _sources(r, "pool")}
    if directory:
        owners.update(r["id"] for r in rows if any(Path(v["path"]) == directory for v in r["variants"]))
    if explicit:
        owners.add(explicit)
    if len(owners) > 1:
        raise ValueError("所选目录、图集与已登记的 Pool 归属不一致，未合并图集")
    candidates = [r for r in rows if not ids.isdisjoint(_registered(r) | _sources(r, "post"))]
    if not owners and not pool_id and not directory and len(candidates) == 1:
        only = candidates[0]
        if ids <= (_registered(only) | _sources(only, "post")):
            owners.add(only["id"])
    row = next((deepcopy(r) for r in rows if r["id"] in owners), None)
    index = integer(body["variant_index"], "variant_index", 0, 255) if "variant_index" in body else None
    title = text(body["title"], "title") if "title" in body else None
    label = text(body["variant_label"], "variant_label") if "variant_label" in body else None
    new_entries = []
    if row:
        if title and title != row["title"]:
            raise ValueError("同步不能改名，请核对已有图集")
        variants = row["variants"]
        if index is not None:
            if index >= len(variants) or (directory and directory != Path(variants[index]["path"])):
                raise ValueError("版本下标不存在或与指定目录不符")
        elif directory:
            index = next((i for i, v in enumerate(variants) if Path(v["path"]) == directory), None)
        elif len(variants) == 1:
            index = 0
        if index is not None:
            directory = Path(variants[index]["path"])
            check_directory(directory)
            if label and label != variants[index]["label"]:
                raise ValueError("同步不能改写已有版本名")
    elif index is not None:
        raise ValueError("请先指定已有图集，再选择版本下标")
    if not directory or (not row and not title and not pool_name):
        return None, {
            "reason": "请指定目标图集和版本，或提供独立目录及新图集名",
            "candidates": [describe(r, ids) for r in ([row] if row else candidates)[:10]],
            "candidate_count": 1 if row else len(candidates),
        }
    if not row:
        title = title or text(pool_name, "Pool 名称")
        row = model.album({"title": title})
        new_entries.append(f"图集《{title}》")
    new_variant = index is None
    if new_variant:
        index = len(row["variants"])
        row["variants"].append({"label": label or "yande.re 原图", "path": str(directory)})
        new_entries.append(f"收集版本 {row['variants'][index]['label']}")
    new_source = bool(pool_id and str(pool_id) not in _sources(row, "pool"))
    if new_source:
        row["sources"].append({"platform": "yande.re", "kind": "pool", "externalId": str(pool_id)})
        new_entries.append(f"来源 yande.re Pool {pool_id}")
    row = model.album(row)
    model.validate_unique([r for r in rows if r["id"] != row["id"]] + [row])
    return Target(row, index, directory, new_entries, new_source, new_variant), {}


def add_post_sources(target, post_ids):
    """Individual source links are bounded. The version always stores every verified ID."""
    row = target.row
    known = _sources(row, "post")
    pending = [str(n) for n in post_ids if str(n) not in known]
    room = 256 - len(row["sources"])
    for number in pending[:room]:
        row["sources"].append({"platform": "yande.re", "kind": "post", "externalId": number})
    if pending[:room]:
        target.new_entries.append("来源 yande.re Post " + ", ".join(pending[:room]))
        target.new_source = True
        target.row = model.album(row)
    return pending[room:]


def snapshot(directory):
    """Same one-level scope as the reader. Include identity to catch concurrent edits."""
    check_directory(directory)
    if not directory.exists():
        return None
    files = {}
    for path in directory.iterdir():
        suffix = path.suffix.lower()[1:]
        if suffix not in _IMAGE_TYPES:
            continue
        info = path.lstat()
        if _skip(info) or not path.is_file():
            raise ValueError("目标包含链接、脱机或非常规图片，请先检查目录")
        files[path.name] = (info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino)
        if len(files) > 10_000:
            raise ValueError("目录图片数超过阅读器上限，请分目录整理")
    return files


def register(target, revision, post_ids, files, *, bind_only):
    variant = target.variant
    variant["yandePostIds"] = list(dict.fromkeys([*variant["yandePostIds"], *map(str, post_ids)]))
    if not bind_only:
        variant["imageCount"] = len(files)
        variant["sizeBytes"] = sum(values[0] for values in files.values())
        if (not variant["format"] or target.new_variant
                or set(variant["format"].split(" + ")) <= set(_IMAGE_TYPES.values())):
            formats = {_IMAGE_TYPES[Path(name).suffix.lower()[1:]] for name in files}
            variant["format"] = " + ".join(sorted(formats))
    result = service.save({"revision": revision, "album": target.row})
    saved = next(row for row in result["albums"] if any(Path(v["path"]) == target.path for v in row["variants"]))
    return {"album_id": saved["id"], "variant_index": target.index, "revision": result["revision"],
            "image_count": variant["imageCount"], "size_bytes": variant["sizeBytes"]}
