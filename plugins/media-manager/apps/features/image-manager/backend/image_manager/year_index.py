"""Explicit, additive Windows year index derived from the registered albums.

Only a catalog revision crosses the write endpoint. Neither the output path
nor any link name/target can be set by the caller. Never follow or retire
another application's shortcuts, including legacy yearLink fields.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
import os
from pathlib import Path
import re
import stat
import struct
from tempfile import TemporaryDirectory

from work_catalog_yaml.layout import workspace_root
from work_catalog_yaml.persistence import directory_write_transaction
from work_catalog_yaml.storage.windows_shortcuts import stage_windows_shortcuts

from . import reader, scan, service


def _root():
    workspace = workspace_root()
    return (Path(workspace.anchor) if os.name == "nt" else workspace.parent) / "LinkImage"


def _check_root(root, albums):
    reader._check_local(root)
    if root.parent == root or workspace_root().is_relative_to(root) or root.is_relative_to(workspace_root()):
        raise ValueError("图集索引输出目录不能与作品管理工作区重叠")
    for row in albums:
        locations = [row.get("directory")]
        for variant in row["variants"]:
            locations.append(variant["path"])
            locations.extend(replica["path"] for replica in variant.get("replicas", []))
        for path in filter(None, locations):
            if Path(path).is_relative_to(root) or root.is_relative_to(path):
                raise ValueError("图集索引输出目录与图集或副本路径重叠，请检查收集资料")
    try:
        _directory(root)
    except FileNotFoundError:
        pass  # A preview must not initialize the destination.


def _directory(path):
    if not stat.S_ISDIR(reader._local_stat(path).st_mode):
        raise ValueError("目标不是普通目录")


def _stamp(value):
    match = re.fullmatch(r"([0-9]{4})(?:[-./]?([0-9]{2})(?:[-./]?([0-9]{2}))?)?", value)
    if match:
        try:
            date(*map(int, match.groups("01")))
        except ValueError:
            return ""
        return "".join(match.groups(""))
    return ""


def _destination(root, row, seen):
    stamp = _stamp(row["releaseDate"])
    year = stamp[:4] or "年份未知"
    title = row["title"]
    issue = row.get("issue", "")
    if issue and not title.endswith(issue):
        title += " " + ("#" if issue.isdecimal() else "") + issue
    name = (f"[{stamp}] " if stamp else "") + title
    name = re.sub(r'[<>:"/\\|?*]', "_", name).strip(" .")
    if not name or re.match(r"^(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\.|$)", name, re.I):
        name = "_" + name
    # Leave space for a disambiguator and .lnk even for very long CJK titles.
    name = name.encode("utf-16-le")[:320].decode("utf-16-le", "ignore").rstrip(" .")
    folder = root / f"[{year}]"
    path = folder / f"{name}.lnk"
    number = 1
    while str(path).casefold() in seen:
        number += 1
        path = folder / f"{name} ({number}).lnk"
    seen.add(str(path).casefold())
    return path


def _status(link, target, *, image=False):
    if not target:
        return "skipped", "尚未登记图集目录"
    try:
        if image:
            reader._signature(Path(target))
        else:
            _directory(Path(target))
    except (OSError, ValueError) as exc:
        return "skipped", ("图片不可用：" if image else "图集目录不可用：") + str(exc)
    try:
        _directory(link.parent)
        if (stat.S_ISREG(reader._local_stat(link).st_mode)
                and scan.local_link_target(link) == Path(target)):
            return "existing", ""
    except FileNotFoundError:
        return "pending", ""
    except (OSError, ValueError, struct.error) as exc:
        return "skipped", f"索引目录或同名文件不可用：{exc}"
    return "skipped", "同名文件已存在且目标不同，已保留原件"


def _summarize(plan):
    counts = Counter(row["status"] for row in plan["items"])
    return {**plan, "total": len(plan["items"]), **{k: counts[k] for k in ("pending", "existing", "skipped", "created")}}


def preview(body):
    if body != {}:
        raise ValueError("预览图集年份索引不接受其他参数")
    snapshot = service.list_albums({})
    root = _root()
    _check_root(root, snapshot["albums"])
    items, seen = [], set()
    for row in snapshot["albums"]:
        link = _destination(root, row, seen)
        target = row.get("directory", "")
        status, reason = _status(link, target)
        items.append(dict(title=row["title"], link=str(link), target=target, status=status, reason=reason))
    return _summarize(dict(root=str(root), revision=snapshot["revision"], items=items))


def _publish(row, temporary, error):
    if error:
        row.update(status="skipped", reason=f"创建快捷方式失败：{error}")
        return
    link = Path(row["link"])
    try:
        _directory(link.parent.parent)
        link.parent.mkdir(exist_ok=True)
        _directory(link.parent)
        _directory(Path(row["target"]))
        if not stat.S_ISREG(reader._local_stat(temporary).st_mode):
            raise ValueError("临时快捷方式不是普通文件")
        # On Windows rename is exclusive, even if another writer created the
        # destination between planning and publication.
        os.rename(temporary, link)
    except (OSError, ValueError) as exc:
        row.update(status="skipped", reason=f"未发布快捷方式：{exc}")
    else:
        row.update(status="created")


def generate(body):
    if not isinstance(body, dict) or set(body) != {"revision"} or not isinstance(body["revision"], str):
        raise ValueError("请先预览图集年份索引")
    if os.name != "nt":
        raise ValueError("图集年份快捷方式仅支持 Windows")
    plan = preview({})
    if plan["revision"] != body["revision"]:
        raise ValueError("图集资料已变更，请重新预览")
    pending = [row for row in plan["items"] if row["status"] == "pending"]
    if not pending:
        return plan
    root = Path(plan["root"])
    root.mkdir(exist_ok=True)
    _directory(root)
    # Same depth as each year directory, preserving relative link resolution.
    with TemporaryDirectory(dir=root, prefix=".links-") as temp:
        staged = stage_windows_shortcuts(Path(temp), [Path(row["target"]) for row in pending])
        with directory_write_transaction(service._path().parent):
            if service.list_albums({})["revision"] != plan["revision"]:
                raise ValueError("图集资料已变更，请重新预览")
            for row, (temporary, error) in zip(pending, staged, strict=True):
                _publish(row, temporary, error)
    return _summarize(plan)
