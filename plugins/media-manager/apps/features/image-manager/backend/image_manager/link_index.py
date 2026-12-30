"""Bounded, previewed projections of the album database to Windows shortcuts."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from work_catalog_yaml.operation_progress import report_progress
from work_catalog_yaml.persistence import directory_write_transaction
from work_catalog_yaml.storage.windows_shortcuts import stage_windows_shortcuts

from . import link_ownership as ownership
from . import link_views, service, year_index

DEFAULT_KINDS = link_views.DEFAULT_KINDS
_MAX_ITEMS = 20_000
_BATCH = 500
_CHANGED = "图集资料、索引选项或快捷方式已变更，请重新预览"


def _options(body):
    if (not isinstance(body, dict) or not isinstance(body.get("kinds"), list) or not body["kinds"]
            or any(k not in (*DEFAULT_KINDS, "Post") for k in body["kinds"])
            or len(set(body["kinds"])) != len(body["kinds"]) or body.get("mode", "add") not in ("add", "update")):
        raise ValueError("请选择有效且不重复的图集索引分类和生成模式")
    fields = {"kinds", "mode"}
    post_range = range(0)
    if "Post" in body["kinds"]:
        fields.update(("post_start", "post_end"))
        start, end = body.get("post_start"), body.get("post_end")
        if (type(start) is not int or type(end) is not int or not 1 <= start <= end <= 2147483647
                or end - start >= 1000):
            raise ValueError("请输入正序的 Post 起止编号，每次最多 1000 个编号")
        post_range = range(start, end + 1)
    if body.keys() - fields:
        raise ValueError("图集索引只接受分类、模式及所选 Post 范围")
    return body["kinds"], post_range


def _summarize(plan):
    counts = Counter(row["status"] for row in plan["items"])
    return {**plan, "total": len(plan["items"]),
            **{key: counts[key] for key in ("pending", "existing", "skipped", "created", "stale", "removed")}}


def _plan(body):
    kinds, post_range = _options(body)
    report_progress("读取已登记的图集资料")
    snapshot = service.list_albums({})
    root = year_index._root()
    year_index._check_root(root, snapshot["albums"])
    entries = ownership.read(root)
    taken, items, posts = set(), [], {}

    def append(item):
        if len(items) >= _MAX_ITEMS:
            raise ValueError(f"本次索引超过 {_MAX_ITEMS} 项，请分批选择分类或缩小 Post 范围")
        items.append(item)

    def add(album, kind, folders, title, target, post=None, error=""):
        link = link_views.destination(root, folders, title, taken)
        status, reason = ("skipped", error) if error else year_index._status(link, target, image=post is not None)
        if link in entries and status == "existing":
            try:
                ownership.verify(link, entries[link])
            except ownership.LINK_ERRORS as exc:
                status, reason = "skipped", f"已保留改动过的快捷方式：{exc}"
        if post is not None:
            posts[link] = post
        append(dict(kind=kind, title=album["title"], target=target, link=str(link), status=status, reason=reason))

    for position, album in enumerate(snapshot["albums"]):
        if position % 50 == 0:
            report_progress("核对图集目录与快捷方式", completed=position, total=len(snapshot["albums"]), unit="部")
        seen = set()
        for kind, folders, title in link_views.album_views(album, kinds):
            key = tuple(text.casefold() for text in (*folders, title))
            if key not in seen:
                seen.add(key)
                add(album, kind, folders, title, album.get("directory", ""))
        if post_range:
            for args in link_views.post_views(album, post_range):
                add(album, "Post", *args)
    if body.get("mode") == "update":
        report_progress("核对所选分类中过期链接的归属")
        blocked = {row["target"] for row in items if row["status"] == "skipped"}
        for row in ownership.stale(entries, taken, kinds, post_range):
            if row["status"] == "stale" and row["target"] in blocked:
                row.update(status="skipped", reason="同一目标存在索引冲突，已保留旧链接")
            append(row)

    # Bind confirmation to the selected dimensions, source revision, concrete
    # actions and ownership proofs. An additive preview cannot authorize cleanup.
    digest = sha256()
    for value in (str(root), snapshot["revision"], body, items, {str(k): v for k, v in entries.items()}):
        digest.update(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    plan = dict(root=str(root), revision=digest.hexdigest(), kinds=kinds, items=items)
    return plan, snapshot["revision"], entries, posts


def preview(body):
    return _summarize(_plan(body)[0])


def _publish(root, row, staged, entries, posts):
    temporary, error = staged
    link = Path(row["link"])
    if error:
        row.update(status="skipped", reason=f"创建快捷方式失败：{error}")
        return
    try:
        directory = root
        year_index._directory(directory)
        for part in link.parent.relative_to(root).parts:
            directory /= part
            directory.mkdir(exist_ok=True)
            year_index._directory(directory)
        target = row["target"]
        status, reason = year_index._status(link, target, image=link in posts)
        if status != "pending":
            raise ValueError(reason or "同名快捷方式已存在")
        proof = ownership.proof(temporary, target)
        # Windows rename never overwrites a racing writer.
        os.rename(temporary, link)
        if ownership.proof(link, target) != proof:
            raise ValueError("发布后链接被替换，未接管")
        entries[link] = dict(kind=row["kind"], title=row["title"], target=target, post=posts.get(link), proof=proof)
        row.update(status="created")
    except ownership.LINK_ERRORS as exc:
        row.update(status="skipped", reason=f"发布或复核快捷方式失败：{exc}")


def _retire(row, entries, blocked):
    link = Path(row["link"])
    if row["target"] in blocked:
        row.update(status="skipped", reason="同一目标有索引未成功生成，已保留旧链接")
        return
    try:
        ownership.retire(link, entries[link])
    except ownership.LINK_ERRORS as exc:
        row.update(status="skipped", reason=f"未移除旧链接：{exc}")
    else:
        del entries[link]
        row.update(status="removed", reason="")


def _stage(root, pending):
    for start in range(0, len(pending), _BATCH):
        report_progress("分批创建临时快捷方式", completed=start, total=len(pending), unit="个")
        directory = root / str(start)
        directory.mkdir()
        targets = [Path(row["target"]) for row in pending[start:start + _BATCH]]
        yield from stage_windows_shortcuts(directory, targets)


def generate(body):
    if not isinstance(body, dict) or not isinstance(body.get("revision"), str):
        raise ValueError("请先预览图集索引")
    if os.name != "nt":
        raise ValueError("图集快捷方式仅支持 Windows")
    params = body.copy()
    revision = params.pop("revision")
    plan, snapshot, entries, posts = _plan(params)
    if revision != plan["revision"]:
        raise ValueError(_CHANGED)
    pending = [row for row in plan["items"] if row["status"] == "pending"]
    stale = [row for row in plan["items"] if row["status"] == "stale"]
    if not pending and not stale:
        return _summarize(plan)

    root = Path(plan["root"])
    root.mkdir(exist_ok=True)
    year_index._directory(root)
    with TemporaryDirectory(dir=root, prefix=".links-") as temp:
        staged = list(_stage(Path(temp), pending))
        with directory_write_transaction(service._path().parent):
            if service.list_albums({})["revision"] != snapshot or ownership.read(root) != entries:
                raise ValueError(_CHANGED)
            original = entries.copy()
            for position, (row, pair) in enumerate(zip(pending, staged, strict=True)):
                if position % 100 == 0:
                    report_progress("发布并复核快捷方式", completed=position, total=len(pending), unit="个")
                _publish(root, row, pair, entries, posts)
            blocked = {row["target"] for row in pending if row["status"] == "skipped"}
            for position, row in enumerate(stale):
                if position % 100 == 0:
                    report_progress("复核并移除已确认的过期链接", completed=position, total=len(stale), unit="个")
                _retire(row, entries, blocked)
            if entries != original:
                report_progress("保存快捷方式归属记录")
                ownership.write(root, entries)
    return _summarize(plan)
