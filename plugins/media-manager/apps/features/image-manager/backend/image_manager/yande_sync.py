"""Plan an explicit, additive yande.re sync. Only apply() may download or register files."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from work_catalog_yaml.layout import workspace_root

from . import album_layout, service
from .yande_catalog import (
    Target, add_post_sources, check_directory, inspect_collection, integer, post_list, register, require_fields,
    resolve_target, snapshot, text,
)
from .yande_local import inspect_local
from .yande_source import RATING_RESTRICTION, YandeSource

__all__ = ["inspect_collection", "preview", "apply"]

_BATCH_BYTES = 512 * 1024**2
_DOWNLOAD = {"missing", "registered_missing", "variant_missing"}
_ACTIONABLE = _DOWNLOAD | {"unregistered"}
_FIELDS = {"pool_id", "post_ids", "start_id", "end_id", "album_id", "variant_index", "title",
           "variant_label", "directory", "limit", "variant_of"}


@dataclass
class _Plan:
    workspace: Path
    revision: str
    target: Target
    files: dict | None
    posts: list[dict]
    checks: dict
    downloads: dict[int, str]
    size: int
    bind_only: bool
    references: dict[int, Path]
    anchor: tuple[dict, dict] | None
    create_groups: tuple[Path, ...]


def _request(body, source):
    selectors = body.keys() & {"pool_id", "post_ids", "start_id", "end_id"}
    if selectors == {"pool_id"}:
        pool_id = integer(body["pool_id"], "pool_id")
        pool = source.pool(pool_id)
        if pool["id"] != pool_id:
            raise ValueError("返回的 Pool 编号与请求不一致")
        posts = {item["id"]: item for item in pool["posts"]}
        if len(posts) != len(pool["posts"]):
            raise ValueError("Pool 中有重复的 Post 编号，请检查站点结果")
        name = re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", pool["name"]).strip()[:120]
        return list(posts), posts, name
    if selectors == {"start_id", "end_id"}:
        start, end = (integer(body[k], k) for k in ("start_id", "end_id"))
        if not 0 <= end - start < 100:
            raise ValueError("请按升序提供不超过 100 个上传编号的闭区间")
        ids = list(range(start, end + 1))
    elif selectors == {"post_ids"}:
        ids = post_list(body["post_ids"])
    else:
        raise ValueError("请选择一种来源：pool_id、post_ids 或 start_id 和 end_id")
    return ids, source.posts(ids), ""


def _reference_check(target, anchor):
    # Only the chosen file is read as comparison input. Identical references in
    # backup versions are harmless. All actual downloads still check every album.
    local = {"id": target.row["id"], "variants": [target.variant]}
    return inspect_local([local], target.path, [anchor], verify_quality=True,
                         target_album_id=target.row["id"])[anchor["id"]]


def _variants(body, rows, source):
    """A reference must be a real file in the chosen existing version, never a user-supplied path."""
    require_fields(body, {"variant_of", "post_ids", "album_id", "variant_index", "limit"})
    number = integer(body["variant_of"], "variant_of")
    ids = post_list(body["post_ids"]) if "post_ids" in body else None
    target, _ = resolve_target(body, rows, None, "", {str(number)})
    if not target or target.new_variant or str(number) not in target.variant["yandePostIds"]:
        raise ValueError("请指定已收录参照图的图集和版本")
    records = source.posts(list(dict.fromkeys([number, *(ids or [])])))
    anchor = records.get(number)
    if (not anchor or anchor["id"] != number or anchor["status"] != "active"
            or anchor.get("rating") not in {"s", "q", "e"}
            or (anchor.get("unavailable") and anchor["unavailable"] != RATING_RESTRICTION)
            or not re.fullmatch("[a-f0-9]{32}", anchor["md5"])
            or not 0 < anchor["file_size"] <= 128 * 1024**2):
        raise ValueError("参照图编号或校验信息不可用")
    check = _reference_check(target, anchor)
    # A local reference is never fetched. For a restricted reference only an
    # already registered exact digest may identify a local file.
    if check["status"] != "present" and not (check["status"] == "variant_missing" and not _eligibility(number, anchor)):
        raise ValueError("参照图缺失、重复或存在冲突，请核对本地原件")
    # A user may also specify exact candidate IDs when the site has no link.
    # In either mode, publication still requires an actual image comparison.
    if ids is None:
        records = {p["id"]: p for p in source.related([anchor])}
        ids = list(records)
    return target, ids, records, (anchor, check)


def _eligibility(number, post):
    if not post:
        return "未找到公开记录"
    if post["id"] != number:
        raise ValueError("返回的 Post 编号与请求不一致")
    if post.get("rating") != "s":
        return "仅处理站点明确标记为安全的原图"
    if post.get("unavailable"):
        return post["unavailable"]
    if (post.get("status") != "active" or post.get("file_ext") not in {"jpg", "jpeg", "png", "gif", "webp"}
            or not re.fullmatch("[a-f0-9]{32}", post.get("md5", ""))
            or not 0 < post.get("file_size", 0) <= 128 * 1024**2):
        return "原图不可用或元数据不完整"
    return ""


def _summary(target, pool_id, posts, downloads, size, deferred, existing):
    source = f"Pool {pool_id}" if pool_id else "Post " + ",".join(str(p["id"]) for p in posts[:4])
    if not pool_id and len(posts) > 4:
        source += f" 等 {len(posts)} 张"
    folder = str(target.path)
    if len(folder) > 94:
        folder = folder[:28] + "…" + folder[-65:]
    entries = "新建图集，" if not target.row["id"] else ""
    if target.new_variant:
        entries += f"新增收集版本（目录已有 {existing} 张），"
    if target.new_source:
        entries += "关联来源，"
    adopted = sum(p["id"] not in downloads for p in posts)
    return (f"yande.re {source}，{entries}《{target.row['title'][:32]}》版本 {target.index + 1}，"
            f"下载 {len(downloads)} 张（{size} 字节），补登记 {adopted} 张，待下批 {deferred} 张，目录 {folder}")


def _missing_groups(target):
    """List only the derived parent directories covered by confirmation, in creation order."""
    parent = target.path.parent
    if os.path.lexists(parent):
        return ()
    if target.shared:
        base = album_layout.yande_base(target.path)
        parents = (base.parent, base) if base != target.path else (base.parent,)
        return tuple(part for part in parents if not os.path.lexists(part))
    title = target.row["title"]
    if (album_layout.library_root(target.path) != parent.parent
            or (parent.name == album_layout.INCOMING and
                (not target.pool_id or target.path.name != f"Pool {target.pool_id:06}"))
            or (parent.name != album_layout.INCOMING and parent.name != album_layout.bucket(title))):
        raise ValueError("缺少目标父目录，请核对 Albums 分组与图集标题或待核实 Pool 编号")
    return (parent,)


def preview(body, *, source=None, member_ids=None):
    require_fields(body, _FIELDS)
    limit = integer(body.get("limit", 50), "limit", high=100)
    listing = service.list_albums({})
    rows = listing["albums"]
    source = source or YandeSource()
    pool_id = body.get("pool_id")
    anchor = None
    if "variant_of" in body:
        target, ids, remote, anchor = _variants(body, rows, source)
        name, prompt = "", {"variant_of": body["variant_of"]}
    else:
        ids, remote, name = _request(body, source)
        # The manager queue commits one file at a time. IDs may only narrow a
        # publicly fetched Pool, never substitute posts or URLs from a client.
        if member_ids is not None:
            if not pool_id or not set(member_ids) <= set(ids):
                raise ValueError("待收录的图片与 Pool 成员不一致")
            ids = [number for number in ids if number in member_ids]
        target, prompt = resolve_target(body, rows, pool_id, name, set(map(str, ids)))
    directory = target.path if target else None
    members = set(target.variant.get("fileNames", [])) if target and target.shared else None
    before = snapshot(directory) if directory and members is None else None
    create_groups = _missing_groups(target) if target else ()
    skipped = {n: _eligibility(n, remote.get(n)) for n in ids}
    if anchor and target.shared:
        for number in ids:
            if number // 1000 != body["variant_of"] // 1000:
                skipped[number] = "候选图片属于其他千号段，请在对应散图号段中单独核对"
    usable = [remote[n] for n in ids if not skipped[n]]
    checks = inspect_local(rows, directory, usable, verify_quality=True,
                           target_album_id=target.row["id"] if target else None)
    references = {}
    owners = {s["externalId"]: r["id"] for r in rows for s in r["sources"]
              if s["platform"] == "yande.re" and s["kind"] == "post"}
    items, selected, downloads, hashes = [], [], {}, set()
    size = 0
    for number in ids:
        if skipped[number]:
            items.append({"post_id": number, "status": "unavailable", "reason": skipped[number], "action": "skip",
                          "parent_id": (remote.get(number) or {}).get("parent_id"),
                          "has_children": (remote.get(number) or {}).get("has_children", False)})
            continue
        post = remote[number]
        check = checks[number]
        item = {"post_id": number, **check, "bytes": post["file_size"], "action": "skip",
                "width": post.get("width"), "height": post.get("height"), "format": post["file_ext"],
                "parent_id": post.get("parent_id"), "has_children": post.get("has_children", False)}
        items.append(item)
        if check["status"] not in _ACTIONABLE or not target:
            continue
        if (anchor and check["status"] == "variant_missing"
                and Path(check["path"]) != Path(anchor[1]["path"])):
            item.update(status="conflict", reason="目标目录还有不同的同号旧图，请先用该编号单独核验")
            continue
        owner = owners.get(str(number))
        if owner and owner != target.row["id"]:
            item.update(status="conflict", reason="单图来源已属于其他图集，请核对归属", albumIds=[owner])
            continue
        if post["md5"] in hashes:
            item.update(status="duplicate", reason="本批已有相同内容的原图")
            continue
        need = check["status"] in _DOWNLOAD
        if len(selected) >= limit or (need and size + post["file_size"] > _BATCH_BYTES):
            item["action"] = "defer"
            continue
        selected.append(post)
        hashes.add(post["md5"])
        if anchor or check["status"] == "variant_missing":
            reference = Path(anchor[1]["path"] if anchor else check["path"])
            references[number] = reference
            item.update(reference_path=str(reference), variant_of=body.get("variant_of", number))
        if need:
            filename = album_layout.yande_filename(number, post["file_ext"])
            if number in references and (not target.shared or os.path.lexists(directory / filename)):
                suffix = f" [{post['width']}x{post['height']}-{post['md5'][:10]}]"
                filename = f"yande.re {number}{suffix}.{post['file_ext']}"
            if os.path.lexists(directory / filename):
                raise ValueError("下载文件名已被占用，请检查原件")
            item.update(action="download", path=str(directory / filename))
            downloads[number] = filename
            size += post["file_size"]
        else:
            item["action"] = "register"
            if members is not None:
                members.add(Path(check["path"]).name)

    counts = Counter(item["status"] for item in items)
    deferred = sum(item["action"] == "defer" for item in items)
    public = {
        "pool_id": pool_id, "pool_name": name, "items": items, "counts": dict(counts),
        "downloads": len(downloads), "download_bytes": size, "register_only": len(selected) - len(downloads),
        "deferred": deferred, "new_entries": [], "summary": "", **prompt,
    }
    if members is not None:
        # Capture only the current shard and exact verified recoveries, never
        # the files of another range living in this same directory.
        before = snapshot(directory, members=members)
        if not members.issubset(set(before or {}) | set(downloads.values())):
            raise ValueError("当前散图号段有登记文件缺失，请先核对或补齐原件")
    if target:
        public.update(album_id=target.row["id"], title=target.row["title"], variant_index=target.index,
                      directory=str(directory), existing_images=len(before or {}), create_directory=before is None)
    if not target and (counts["missing"] or prompt.get("candidate_count")):
        return {**public, "status": "needs_target"}, None
    # An already managed version may bind its verified Pool without downloading again.
    bind_only = bool(target and target.new_source and counts["present"] and not selected)
    if not selected and not bind_only:
        blocked = any(counts[k] for k in ("unverified", "conflict", "unavailable", "duplicate"))
        return {**public, "status": "blocked" if blocked else "no_changes"}, None
    if len(before or {}) + len(downloads) > 10_000:
        raise ValueError("写入后将超过单版本 10000 张上限，请另选目录")
    if bind_only:
        selected = [p for p in usable if checks[p["id"]]["status"] == "present"]
    if not pool_id and not anchor:
        public["version_only_ids"] = add_post_sources(target, [p["id"] for p in selected])
    public.update(status="ready", new_entries=target.new_entries,
                  summary=_summary(target, pool_id, [] if bind_only else selected,
                                   downloads, size, deferred, len(before or {})))
    if create_groups:
        public["create_group"] = str(directory.parent)
        public["create_groups"] = list(map(str, create_groups))
        public["summary"] += "，新建分组 " + "/".join(part.name for part in create_groups)
    if references:
        label = f"参照 Post {body['variant_of']}" if anchor else "同编号"
        public["summary"] += f"，{label}核对 {len(references)} 张，仅保留同图版本"
    text(public["summary"], "summary", 320)
    private = _Plan(workspace_root(), listing["revision"], target, before, selected,
                    {p["id"]: checks[p["id"]] for p in selected}, downloads, size, bind_only, references, anchor,
                    create_groups)
    return public, private


def _unchanged(plan):
    if workspace_root() != plan.workspace:
        raise ValueError("工作区已切换，请重新预览")
    state = service.list_albums({})
    members = set(plan.files or {}) if plan.target.shared else None
    if (state["revision"] != plan.revision or snapshot(plan.target.path, members=members) != plan.files
            or any(os.path.lexists(plan.target.path / name) for name in plan.downloads.values())
            or _missing_groups(plan.target) != plan.create_groups):
        raise ValueError("图集或目录已变更，请重新预览")
    checks = inspect_local(state["albums"], plan.target.path, plan.posts, verify_quality=True,
                           target_album_id=plan.target.row["id"])
    if plan.anchor:
        anchor, previous = plan.anchor
        if _reference_check(plan.target, anchor) != previous:
            raise ValueError("参照图已变更，请重新预览")
    if checks != plan.checks:
        raise ValueError("其他版本或本地文件已变更，请重新预览")
    return state["albums"]


def _publish(source, destination):
    # Atomic, no replace. rename() on POSIX could replace an existing file.
    if os.name == "nt":
        os.rename(source, destination)
    else:
        os.link(source, destination)


def apply(plan, *, source=None):
    if not isinstance(plan, _Plan):
        raise ValueError("需要当前会话中已核对的预览计划")
    rows = _unchanged(plan)
    target, downloads = plan.target, dict(plan.downloads)
    path = target.path
    written = []
    rejected, verified = [], []
    if downloads or plan.references:
        staging_root = path if plan.files is not None else path.parent
        if plan.create_groups:
            staging_root = plan.create_groups[0].parent
        if shutil.disk_usage(staging_root).free < plan.size:
            raise ValueError("目标磁盘可用空间不足")
        source = source or YandeSource()
        with TemporaryDirectory(dir=staging_root, prefix=".yande-sync-") as temp:
            for post in plan.posts:
                filename = downloads.get(post["id"])
                if filename:
                    source.download(post, Path(temp) / filename)
                reference = plan.references.get(post["id"])
                if reference:
                    from .yande_compare import compare_images
                    image = Path(temp) / filename if filename else Path(plan.checks[post["id"]]["path"])
                    same, reason = compare_images(reference, image)
                    if not same:
                        rejected.append({"post_id": post["id"], "reason": reason})
                        downloads.pop(post["id"], None)
                        continue
                verified.append(post)
            rows = _unchanged(plan)
            if not verified:
                return {"status": "no_matches", "directory": str(path), "downloaded_ids": [], "verified_ids": [],
                        "download_bytes": 0, "transfer_bytes": plan.size, "rejected": rejected}
            if plan.files is None:
                for group in plan.create_groups:
                    check_directory(group)
                    group.mkdir()
                check_directory(path)
                path.mkdir()
            try:
                for number, filename in downloads.items():
                    check_directory(path)
                    _publish(Path(temp) / filename, path / filename)
                    written.append(number)
            except (OSError, ValueError) as exc:
                raise ValueError(f"文件落地中断，已保留 {len(written)} 张原图，未写库。请重新预览") from exc
    else:
        verified = plan.posts

    try:
        expected = set(plan.files or {}) | set(downloads.values())
        files = snapshot(path, members=expected if target.shared else None)
        if not files or set(files) != expected or any(
                files.get(k) != v for k, v in (plan.files or {}).items()):
            raise ValueError("目标目录已变动")
        checks = inspect_local(rows, path, verified, verify_quality=True, target_album_id=target.row["id"])
        if any(item["status"] not in {"present", "unregistered"} for item in checks.values()):
            raise ValueError("落地原图复核失败，或其他目录有相同内容")
        ids = [post["id"] for post in verified]
        if target.shared:
            # Never adopt rejected visual comparisons or unrelated files.
            accepted = set(target.variant.get("fileNames", []))
            accepted.update(Path(checks[n]["path"]).name for n in ids)
            files = {k: v for k, v in files.items() if k in accepted}
        if rejected and not plan.anchor:
            # Only individual Post previews can add these links. Preserve old ones.
            old = next((r for r in rows if r["id"] == target.row["id"]), None)
            original = old["sources"] if old else []
            target.row["sources"] = [s for s in target.row["sources"] if s in original or
                                     s["platform"] != "yande.re" or s["kind"] != "post" or
                                     s["externalId"] in set(map(str, ids))]
        saved = register(target, plan.revision, ids, files, bind_only=plan.bind_only)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"图集保存未确认，已保留 {len(written)} 张新下载的原图，请回查后重新预览。{exc}") from exc
    return {"status": "applied", "directory": str(path), "downloaded_ids": written,
            "verified_ids": ids, "rejected": rejected, "transfer_bytes": plan.size,
            "download_bytes": sum(p["file_size"] for p in verified if p["id"] in downloads), **saved}
