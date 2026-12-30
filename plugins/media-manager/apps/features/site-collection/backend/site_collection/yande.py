"""Read-only yande.re site checks, independent of any download destination."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from image_manager import yande_sync
from image_manager.yande_local import inspect_local
from image_manager.yande_source import YandeSource


_MISSING = {"missing", "registered_missing", "variant_missing"}
_CONFLICT = {"duplicate", "conflict", "elsewhere"}


def _status(check, paths, expected, unbound_pool):
    status = check["status"]
    if status == "unverified":
        return "offline", check["reason"]
    if status in _CONFLICT:
        return status, check["reason"]
    if expected and check["path"]:
        # A registered root may point directly to a file or its parent folder.
        matched = Path(check["path"])
        if paths.get(matched, paths.get(matched.parent)) != expected:
            return "elsewhere", "原图或同编号版本在其他图集，请核对归属"
    if expected and check["albumIds"] and expected not in check["albumIds"]:
        return "conflict", "该编号已登记在其他图集，请先核对原位置"
    if unbound_pool and status == "present":
        return "unregistered", "已有原图，但未关联此 Pool，请核对图集归属"
    return status, check["reason"]


def _inspect(numbers, posts, albums, pool_id):
    # Apply the same public-source eligibility checks as the download preview.
    rejected = {n: yande_sync._eligibility(n, posts.get(n)) for n in numbers}
    eligible = [posts[n] for n in numbers if not rejected[n]]
    checks = inspect_local(albums, None, eligible, verify_quality=True, inventory=True)
    paths = {}
    for row in albums:
        for version in row["variants"]:
            path = Path(version["path"])
            if "fileNames" in version:
                paths.update((path / name, row["id"]) for name in version["fileNames"])
            else:
                paths[path] = row["id"]
    owners = {(s["kind"], s["externalId"]): row["id"] for row in albums for s in row["sources"]
              if s["platform"] == "yande.re"}
    pool_owner = owners.get(("pool", str(pool_id)))
    for number in numbers:
        post = posts.get(number)
        item = {"post_id": number}
        if not post or not post.get("status"):
            # A missing response row does not establish deletion or unavailability.
            yield dict(item, status="failed", reason="站点未返回该编号的有效记录，请重试")
            continue
        if rejected[number]:
            yield dict(item, status="unavailable", reason=rejected[number])
            continue
        post_owner = owners.get(("post", str(number)))
        if pool_owner and post_owner and pool_owner != post_owner:
            status, reason = "conflict", "单图来源与 Pool 的图集归属不同，请核对"
        else:
            status, reason = _status(checks[number], paths, pool_owner or post_owner,
                                     pool_id is not None and not pool_owner)
        item.update(status=status, width=post["width"], height=post["height"], format=post["file_ext"],
                    bytes=post["file_size"], md5=post["md5"])
        if status not in {"present", "missing"}:
            item["reason"] = reason
        if post.get("parent_id"):
            item["parent_id"] = post["parent_id"]
        if post.get("has_children"):
            item["has_children"] = True
        yield item


def _summary(number, title, items):
    counts = Counter(item["status"] for item in items)
    verified = counts["present"]
    missing = sum(counts[s] for s in _MISSING)
    # These are anchors to review, not confirmed alternative files. No related
    # posts are queried unless the user asks for a separate variant preview.
    variants = sum(1 for item in items if item["status"] == "variant_missing"
                   or item.get("parent_id") or item.get("has_children"))
    reason = ""
    if not items:
        state, reason = "unavailable", "该 Pool 当前没有可见图片"
    elif counts["failed"]:
        state = "failed"
    elif counts["offline"]:
        state = "offline"
    elif _CONFLICT.intersection(counts):
        state = "conflict"
    elif counts["unregistered"]:
        state = "unregistered"
    elif counts["unavailable"] == len(items):
        state = "unavailable"
    elif verified == len(items):
        state = "complete"
    elif missing == len(items):
        state = "missing"
    else:
        state = "partial"
    if not reason:
        reason = next((item["reason"] for item in items if "reason" in item and (
            item["status"] == state or state == "conflict" and item["status"] in _CONFLICT)), "")
    return dict(number=number, title=title, state=state, total=len(items), verified=verified,
                missing=missing, variants=variants, reason=reason, items=items)


def scan(kind: str, ids: list[int], albums: list[dict]) -> list[dict]:
    """Read a single Pool or 1–100 Posts. Transport errors propagate to the job."""
    if kind == "pool":
        if not isinstance(ids, list) or len(ids) != 1:
            raise ValueError("每次仅核对一个 Pool")
        pool_id = ids[0]
        selector = {"pool_id": pool_id}
    elif kind == "post":
        pool_id = None
        selector = {"post_ids": ids}
    else:
        raise ValueError("站点类型须为 pool 或 post")
    numbers, posts, title = yande_sync._request(selector, YandeSource())
    items = _inspect(numbers, posts, albums, pool_id)
    if pool_id is not None:
        return [_summary(pool_id, " ".join(title.split()), list(items))]
    return [_summary(item["post_id"], "", [item]) for item in items]
