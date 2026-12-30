"""Resolve yande.re identities using album metadata. Never infer a target from a title."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import re

from work_catalog_yaml.layout import application_root, workspace_root

from . import album_layout, model, service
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
                row["id"], row["title"], row["originalTitle"], row["code"], row.get("legacyCode", ""), row["artist"])):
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
    pool_id: int | None = None

    @property
    def variant(self):
        return self.row["variants"][self.index]

    @property
    def shared(self):
        return album_layout.is_yande_dir(self.path)


def loose_title(number):
    first = int(number) // 1000 * 1000
    return f"散图 {first:07}–{first+999:07}"


def shared_match(version, number):
    """Match a full Post range, but never extend a mixed legacy membership by guessing."""
    known = version["yandePostIds"]
    return str(number) in known or bool(known and {int(n) // 1000 for n in known} == {int(number) // 1000})


def _shared_selection(directory, rows, row, ids, title, pool_id, explicit, index):
    if not ids or pool_id or len({loose_title(n) for n in ids}) != 1:
        raise ValueError("共享散图目录只接受同一千号段的 Post，Pool 请使用独立图集目录")
    number = int(next(iter(ids)))
    expected = loose_title(number)
    base = album_layout.yande_base(directory)
    root = base.parent.parent / "Albums"
    destination = album_layout.yande_folder(root, number)
    if directory != destination and not (row and directory == base):
        raise ValueError(f"该 Post 应归入 {destination.name} 万号段目录，旧平铺目录仅允许续收已登记号段")
    if not base.exists():
        if not album_layout.uses_groups(root, rows):
            raise ValueError("首次创建 Singles/Yande 需要已登记的分组图库")
        check_directory(root)
        if not root.is_dir():
            raise ValueError("分组图库离线，请先检查目录")
    if row:
        if (not explicit or index is None or "fileNames" not in row["variants"][index]
                or not all(shared_match(row["variants"][index], n) for n in ids)):
            raise ValueError("请用 album_id 明确指定同号段的已登记散图")
        if directory != base and any(loose_title(n) != expected for n in row["variants"][index]["yandePostIds"]):
            raise ValueError("已登记的散图包含其他千号段，请先核对归属")
    elif title != expected:
        raise ValueError(f"新增散图需指定《{expected}》，已有号段请提供 album_id")
    for other in rows:
        if other["id"] == explicit:
            continue
        for version in other["variants"]:
            if album_layout.yande_base(Path(version["path"])) == base and (
                    "fileNames" not in version or any(shared_match(version, n) for n in ids)):
                raise ValueError("共享目录已有相应号段或独占版本，请核对登记并提供 album_id")


def resolve_target(body, rows, pool_id, pool_name, ids):
    """Return the exact target or a read-only selection prompt. No folders are created."""
    explicit = body.get("album_id")
    if "album_id" in body and not any(r["id"] == explicit for r in rows):
        raise ValueError("指定的图集 ID 不存在，请重新查询")
    directory = Path(text(body["directory"], "directory", 500)) if "directory" in body else None
    if directory:
        check_directory(directory)
    owners = {r["id"] for r in rows if pool_id and str(pool_id) in _sources(r, "pool")}
    if directory and not album_layout.is_yande_dir(directory):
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
    shared = directory is not None and album_layout.is_yande_dir(directory)
    if shared:
        _shared_selection(directory, rows, row, ids, title, pool_id, explicit, index)
    elif row and any("fileNames" in v for v in row["variants"]):
        raise ValueError("非站点散图目录不能绑定 yande.re 下载")
    if not directory or (not row and not title and not pool_name):
        return None, {
            "reason": "请指定目标图集和版本，或提供独立目录及新图集名",
            "candidates": [describe(r, ids) for r in ([row] if row else candidates)[:10]],
            "candidate_count": 1 if row else len(candidates),
        }
    if not row:
        # A Pool label may be a whole release line, including artist, event and
        # source annotations. Retain it for lookup without claiming it as a title.
        draft = {"title": title or f"待核实 · Pool {pool_id:06}", "originalTitle": pool_name}
        if shared:
            draft.update(directory=str(directory), archiveState="Loose")
        if not title:
            draft["tags"] = ["资料待核实"]
        row = model.album(draft)
        title = row["title"]
        new_entries.append(f"图集《{title}》")
    new_variant = index is None
    if new_variant:
        # A legacy book named "A" may occupy a proposed group's directory.
        # Check before transferring, even if the registered versions are nested.
        home = album_layout.album_home(directory, row["title"])
        if home:
            root = album_layout.library_root(home)
            reserved = {home}
            if home.parent != root:
                reserved.update((home.parent, root / home.name))
            for other in rows:
                if other["id"] != row["id"] and other.get("directory"):
                    existing = Path(other["directory"])
                    if existing in reserved or existing.parent == home:
                        raise ValueError("图集目录或分组已被其他图集占用，请核对归属")
        index = len(row["variants"])
        row["variants"].append({"label": label or "yande.re 原图", "path": str(directory)})
        new_entries.append(f"收集版本 {row['variants'][index]['label']}")
    new_source = bool(pool_id and str(pool_id) not in _sources(row, "pool"))
    if new_source:
        row["sources"].append({"platform": "yande.re", "kind": "pool", "externalId": str(pool_id)})
        new_entries.append(f"来源 yande.re Pool {pool_id}")
    row = model.album(row)
    # A new shared range has no files until successful verification. Validate
    # again under the write lock with its exact nonempty fileNames below.
    if not (shared and new_variant):
        model.validate_unique([r for r in rows if r["id"] != row["id"]] + [row])
    return Target(row, index, directory, new_entries, new_source, new_variant, pool_id), {}


def add_post_sources(target, post_ids):
    """Individual source links are bounded. The version always stores every verified ID."""
    row = target.row
    known = _sources(row, "post")
    pending = [str(n) for n in post_ids if str(n) not in known]
    room = max(0, 256 - len(row["sources"]))
    for number in pending[:room]:
        row["sources"].append({"platform": "yande.re", "kind": "post", "externalId": number})
    if pending[:room]:
        target.new_entries.append("来源 yande.re Post " + ", ".join(pending[:room]))
        target.new_source = True
        target.row = model.album(row)
    return pending[room:]


def snapshot(directory, *, members=None):
    """Same one-level scope as the reader. Include identity to catch concurrent edits."""
    check_directory(directory)
    if not directory.exists():
        return None
    files = {}
    paths = directory.iterdir() if members is None else (directory / name for name in members)
    for path in paths:
        suffix = path.suffix.lower()[1:]
        if suffix not in _IMAGE_TYPES:
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            if members is not None:
                continue  # Caller checks the exact set, including any approved recovery.
            raise
        if _skip(info) or not path.is_file():
            raise ValueError("目标包含链接、脱机或非常规图片，请先检查目录")
        files[path.name] = (info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino)
        if len(files) > 10_000:
            raise ValueError("目录图片数超过阅读器上限，请分目录整理")
    return files


def register(target, revision, post_ids, files, *, bind_only):
    variant = target.variant
    variant["yandePostIds"] = list(dict.fromkeys([*variant["yandePostIds"], *map(str, post_ids)]))
    accepted = set(map(str, post_ids))
    sources = [s for s in target.row["sources"] if s["platform"] == "yande.re" and (
        (s["kind"] == "pool" and s["externalId"] == str(target.pool_id))
        or (s["kind"] == "post" and s["externalId"] in accepted)
    )]
    if not bind_only:
        if target.shared:
            old = variant.get("fileNames", [])
            if not set(old).issubset(files):
                raise ValueError("共享散图清单中的旧文件缺失，已保留原登记")
            variant["fileNames"] = [*old, *sorted(files.keys() - set(old))]
        variant["imageCount"] = len(files)
        variant["sizeBytes"] = sum(values[0] for values in files.values())
        if (not variant["format"] or target.new_variant
                or set(variant["format"].split(" + ")) <= set(_IMAGE_TYPES.values())):
            formats = {_IMAGE_TYPES[Path(name).suffix.lower()[1:]] for name in files}
            variant["format"] = " + ".join(sorted(formats))
    result = service.save({"revision": revision, "album": target.row},
                          collected_sources=(target.index, sources))
    saved = next(row for row in result["albums"] if any(
        Path(v["path"]) == target.path and (not target.shared or v.get("fileNames") == variant["fileNames"])
        for v in row["variants"]))
    return {"album_id": saved["id"], "variant_index": target.index, "revision": result["revision"],
            "image_count": variant["imageCount"], "size_bytes": variant["sizeBytes"]}
