"""Session-scoped catalog previews shared by the workbench and local MCP."""
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PureWindowsPath
import re
import secrets
from threading import RLock
import time

from collection_detail.catalog_repository import clean_relative_catalog_path
from collection_detail.save import catalog_relpath_for_new_work, catalog_write_transaction
from work_catalog_yaml.jp_tv.browse_settings import jp_tv_browse_merged_enum_bundle_for_api
from work_catalog_yaml.jp_tv.dates import normalize_air_date
from work_catalog_yaml.media_groups import normalized_press_group, resolve_press_group
from work_catalog_yaml.media_groups_naming import is_music_format
from work_catalog_yaml.paths import normalize_copied_path

from . import service


def _key(item):
    if item["record"].get("id"):
        return item["record"]["id"]
    # Old row offsets can be reused. Tie a legacy selection to its content.
    ref = item["work_key"] + "\0" + item["ref"]["record_sha256"]
    return "legacy_" + sha256(ref.encode("utf-8")).hexdigest()


def _aliases(item):
    meta = item["record"].get("metadata")
    values = meta.get("aliases") if isinstance(meta, dict) else None
    return [v for v in values if isinstance(v, str)] if isinstance(values, list) else []


def _sources(item):
    refs = item["record"].get("source_refs", [])
    return [r for r in refs if isinstance(r, dict) and r.get("provider") and r.get("external_id")] if isinstance(refs, list) else []


def _display(value, maximum=120):
    value = str(value)
    return value if len(value) <= maximum else value[:maximum - 1] + "…"


def _collection(record):
    attrs = record.get("attributes")
    for attr in attrs if isinstance(attrs, list) else []:
        if isinstance(attr, dict) and attr.get("type") == "collection-type" and isinstance(attr.get("data"), dict):
            return attr["data"]
    return None


def _card(item):
    collection = _collection(item["record"]) or {}
    raw_blocks = collection.get("continuations")
    blocks = [b for b in raw_blocks if isinstance(b, dict)] if isinstance(raw_blocks, list) else []
    sources = _sources(item)
    return {"work_key": _key(item), "title": _display(item["name"]), "start_date": item["begin_date"],
            "country": item["country"], "domain": item["domain"], "release_type": item["release_type"],
            "work_path": _display(item["path"], 240), "aliases": [_display(v) for v in _aliases(item)[:4]],
            "sources": [{"provider": _display(r["provider"]), "id": _display(r["external_id"]),
                         "scope": _display(r.get("scope", ""))} for r in sources[:4]],
            "press_count": len(item["press"]), "continuation_count": len(blocks),
            "continuations": [_display(b.get("title", "")) for b in blocks[:10]]}


def _existing(item):
    return {"status": "existing", "work_key": _key(item), "work": _card(item)}


def _names(item):
    return {service._normal(v) for v in [item["name"], *_aliases(item)]}


def _compact_name(name):
    return "".join(ch for ch in name if ch.isalnum())


def check_box_attachment(*labels):
    """Reserve standalone box labels for files, not additional catalog rows."""
    for label in labels:
        text = service._normal(label)
        if (re.fullmatch(r"bd[\s_‐‑–—-]*box(?:[\s_-]*\d+)?", text)
                or re.search(r"bd[\s_‐‑–—-]*box(?:[\s_-]*\d+)?[\s_-]*(?:共通|共同|共用)?特典$", text)):
            raise ValueError("BD Box 共通特典随正片保留，不单独建档、登记收集或生成快捷方式")


def _match_work(items, args):
    names = {service._normal(v) for v in [args["title"], *args.get("aliases", [])]}
    compact = {_compact_name(v) for v in names} - {""}
    date = args["start_date"]
    choices = []
    exact = []
    for item in items:
        other_names = _names(item)
        same_name = not names.isdisjoint(other_names)
        if not same_name and compact.isdisjoint(_compact_name(n) for n in other_names):
            continue  # Only punctuation/spacing variants are fuzzy candidates during creation.
        if any(item[k] and service._normal(item[k]) != service._normal(args[k])
               for k in ("country", "domain", "release_type")):
            continue
        other = item["begin_date"]
        if date[:4].isdigit() and other[:4].isdigit() and date[:4] != other[:4]:
            continue
        choices.append(item)
        if same_name:
            exact.append(item)
    if len(choices) == len(exact) == 1:
        hit = exact[0]
        if (not date or date == hit["begin_date"]) and all(hit[k] for k in ("country", "domain", "release_type")):
            return _existing(hit)
    if choices:
        return {"status": "ambiguous", "total": len(choices), "items": [_card(i) for i in choices[:5]]}
    return None


def _absolute_root(value):
    root = normalize_copied_path(value).replace("\\", "/")
    win = PureWindowsPath(root)
    if (not win.is_absolute() or root.startswith(("//?/", "//./")) or ".." in root.split("/")
            or any(re.search(r'[<>:"|?*\x00-\x1f]', s) or s.endswith((" ", ".")) for s in win.parts[1:])):
        raise ValueError("作品根目录必须是普通的绝对目录")
    return root


def _press_path(value, root):
    raw = normalize_copied_path(value).replace("\\", "/")
    if ".." in raw.split("/") or "." in raw.split("/"):
        raise ValueError("资源目录包含非法路径片段")
    path = PureWindowsPath(raw)
    if path.is_absolute():
        try:
            raw = path.relative_to(PureWindowsPath(root)).as_posix()
        except ValueError as error:
            raise ValueError("资源目录必须位于作品根目录内") from error
    relative = clean_relative_catalog_path(raw, label="press_path")
    if (not relative or any(re.search(r'[<>:"|?*\x00-\x1f]', s) or s.endswith((" ", "."))
                            for s in relative.split("/"))):
        raise ValueError("请提供作品根目录内的有效资源子目录")
    return relative


def append_collection(coll, path, fmt, group, title):
    """Apply the same segment selection and duplicate check to a private draft."""
    block = coll
    if title:
        blocks = coll.setdefault("continuations", [])
        if not isinstance(blocks, list) or any(not isinstance(b, dict) for b in blocks):
            raise ValueError("已有补充收集的结构不完整，请先核对原记录")
        matches = [b for b in blocks if service._normal(b.get("title")) == service._normal(title)]
        if len(matches) > 1:
            raise ValueError("该作品有多个同名补充收集，无法唯一确定归属")
        if matches:
            block = matches[0]
        else:
            block = {"title": title, "collectioned": []}
            blocks.append(block)
    rows = block.setdefault("collectioned", [])
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("已有压制记录的结构不完整，请先核对原记录")
    for row in rows:
        old_path = normalize_copied_path(row.get("press_path")).replace("\\", "/").rstrip("/")
        if (old_path.casefold(), row.get("press_format", "").strip()) != (path.casefold(), fmt):
            continue
        old_group = row.get("press_group", "")
        try:
            previous_code = resolve_press_group(old_group)
        except ValueError:
            # Keep legacy values comparable without forcing unrelated registry repairs.
            previous_code = old_group
        if normalized_press_group(previous_code) == normalized_press_group(group):
            return False
    check_box_attachment(fmt, PureWindowsPath(path).name, title)
    rows.append({"press_path": path, "press_format": fmt, "press_group": group})
    return True


@dataclass
class _Plan:
    operation: str
    edit: dict
    details: dict
    summary: str
    expires: float
    match: dict | None
    group_input: str | None = None
    result: dict | None = None


class CatalogOperations:
    """One instance belongs to one client session in one configured workspace."""

    def __init__(self, settings, *, data_root=None):
        self.settings = settings
        self.data_root = data_root
        self.plans = OrderedDict()
        self.lock = RLock()

    def call(self, name, arguments):
        with self.lock:
            while self.plans and next(iter(self.plans.values())).expires <= time.monotonic():
                self.plans.popitem(last=False)
            if name == "find_work":
                return self._find(arguments)
            if name == "preview_add_work":
                return self._preview_work(arguments)
            if name == "preview_add_collection":
                return self._preview_collection(arguments)
            if name in ("get_plan", "apply_work", "apply_collection"):
                plan = self.plans.get(arguments.get("plan_id"))
                if plan is None:
                    raise ValueError("计划不存在或已过期，请在同一会话重新预览")
                if name == "get_plan":
                    return {**self._description(arguments["plan_id"], plan), "result": deepcopy(plan.result)}
                if name != plan.operation or arguments.get("summary") != plan.summary:
                    raise ValueError("计划的操作或摘要不匹配，请重新查看预览")
                return self._apply(plan)
            raise ValueError("未知作品库操作")

    def _find(self, args):
        query = service._normal(args["query"])
        if not query:
            raise ValueError("检索条件不能为空")
        page = args.get("page", 1)
        if type(page) is not int or page < 1:
            raise ValueError("页码必须是正整数")
        hits = []
        selected = None
        compact = _compact_name(query)
        for item in service._records(self.settings):
            if "year" in args and str(args["year"]) != item["begin_date"][:4]:
                continue
            names = _names(item)
            key = service._normal(_key(item))
            if key == query:
                selected = item
                break
            ids = set()
            for source in _sources(item):
                ext = service._normal(source["external_id"])
                ids.update([ext, service._normal(source["provider"]) + ":" + ext])
            if query in ids or query in names:
                hits.append((0, item))
            elif any(query in n or (compact and compact in _compact_name(n)) for n in names):
                hits.append((1, item))
        if selected is not None:
            resources = selected["press"]
            resource_page = args.get("resource_page", 1)
            if type(resource_page) is not int or resource_page < 1:
                raise ValueError("资源页码必须是正整数")
            start = (resource_page - 1) * 8
            rows = [{k: (_display(row.get(k), 500) if isinstance(row.get(k), str) else row.get(k))
                     for k in ("press_path", "press_group", "press_format", "segment", "continuation_index", "continuation_title")}
                    for row in resources[start:start + 8]]
            return {"items": [_card(selected)], "total": 1, "page": 1, "page_size": 5,
                    "resources": rows, "resource_total": len(resources),
                    "resource_page": resource_page, "resource_page_size": 8}
        if "resource_page" in args:
            raise ValueError("资源分页需要有效 work_key，请重新查找作品")
        hits.sort(key=lambda pair: (pair[0], pair[1]["name"], pair[1]["begin_date"], pair[1]["work_key"]))
        start = (page - 1) * 5
        return {"items": [_card(item) for _, item in hits[start:start + 5]], "total": len(hits), "page": page, "page_size": 5}

    def _preview_work(self, args):
        args = dict(args)
        for k in ("title", "country", "domain", "release_type"):
            args[k] = args[k].strip()
            if not args[k]:
                raise ValueError(k + " 不能为空")
        args["start_date"] = normalize_air_date(args.get("start_date"), validate_calendar=True)
        catalog_relpath_for_new_work(args["country"], args["start_date"])
        options, _, _ = jp_tv_browse_merged_enum_bundle_for_api(self.settings)
        for k in ("domain", "release_type"):
            allowed = options.get(k, [])
            if allowed and args[k] not in allowed:
                raise ValueError(f"{k} 不在当前作品库选项中，可选 {'、'.join(allowed[:32])}")
        if found := _match_work(service._records(self.settings), args):
            return found
        check_box_attachment(args["title"])
        root = _absolute_root(args["work_path"]) if args.get("work_path") else ""
        record = {"attributes": [
            {"type": "name", "data": args["title"]}, {"type": "country", "data": args["country"]},
            {"type": "date", "data": {"start": args["start_date"], "end": ""}},
            {"type": "collection-type", "data": {"domain": args["domain"], "release_type": args["release_type"],
                                                  "path": root, "collectioned": []}}]}
        aliases = list(dict.fromkeys(v.strip() for v in args.get("aliases", []) if v.strip()))
        if aliases:
            record["metadata"] = {"aliases": aliases}
        summary = f"新增《{args['title']}》 {args['country']} / {args['domain']} / {args['release_type']}，首播 {args['start_date'] or '未知'}"
        if root:
            summary += f"，作品根目录 {root}"
        if aliases:
            summary += "，别名 " + "、".join(aliases)
        return self._plan("apply_work", {"record": record}, args, summary, args)

    def _preview_collection(self, args):
        item = next((i for i in service._records(self.settings) if _key(i) == args["work_key"]), None)
        if item is None:
            raise ValueError("作品已变化或不存在，请重新查找作品")
        record = deepcopy(item["record"])
        coll = _collection(record)
        if coll is None:
            raise ValueError("作品缺少有效收集结构，请先核对原记录")
        root = item["path"]
        if args.get("work_path"):
            supplied = _absolute_root(args["work_path"])
            if root and PureWindowsPath(root) != PureWindowsPath(supplied):
                raise ValueError("作品已有不同根目录，追加版本不能更换根目录")
            if not root:
                coll["path"] = root = supplied
        if not root:
            raise ValueError("此作品尚无根目录，请提供 work_path")
        path = _press_path(args["press_path"], root)
        fmt = args["press_format"].strip()
        if is_music_format(fmt):
            raise ValueError("音乐包暂不登记收集，请用 media-intake 的 cd_press_path 暂存至视频版本的 CD 目录")
        group = resolve_press_group(args.get("press_group"))
        if not fmt:
            raise ValueError("压制格式不能为空")
        title = args.get("continuation_title", "").strip()
        if not append_collection(coll, path, fmt, group, title):
            return _existing(item)
        details = {"work_key": args["work_key"], "title": item["name"], "work_path": root,
                   "press_path": path, "press_format": fmt, "press_group": group, "continuation_title": title}
        summary = f"《{item['name']}》追加{('补充收集「' + title + '」') if title else '主收集'}：{fmt} / {group or '未填组'}，目录 {root} → {path}"
        return self._plan("apply_collection", {"ref": item["ref"], "record": record}, details, summary, None,
                          group_input=args.get("press_group"))

    @staticmethod
    def _description(plan_id, plan):
        kind = "作品"
        if plan.operation == "apply_collection":
            kind = "补充收集" if plan.details["continuation_title"] else "主收集"
        return {"status": "applied" if plan.result else "ready", "plan_id": plan_id,
                "new_entries": [] if plan.result else [kind],
                "summary": plan.summary, "changes": deepcopy(plan.details)}

    def _plan(self, operation, edit, details, summary, match, *, group_input=None):
        preview = service.preview_edits({"edits": [edit]}, settings=self.settings, data_root=self.data_root)
        if not preview["ok"]:
            raise ValueError(preview["issues"][0]["message"])
        if len(self.plans) >= 32:
            self.plans.popitem(last=False)
        plan_id = secrets.token_hex(16)
        plan = _Plan(operation, preview["edits"][0], deepcopy(details), _display(" ".join(summary.split()), 320),
                     time.monotonic() + 900, deepcopy(match), group_input=group_input)
        self.plans[plan_id] = plan
        return self._description(plan_id, plan)

    def _apply(self, plan):
        if plan.result is not None:
            return deepcopy(plan.result)
        if self.settings.filesystem_root is None:
            raise ValueError("未配置作品数据库目录")
        with catalog_write_transaction(self.settings.filesystem_root):
            if plan.operation == "apply_collection" and resolve_press_group(plan.group_input) != plan.details["press_group"]:
                raise ValueError("组简称映射已变化，请重新预览后再保存")
            if plan.match is not None:
                found = _match_work(service._records(self.settings), plan.match)
                if found:
                    if found["status"] == "ambiguous":
                        raise ValueError("作品候选已变化，请重新查找并预览")
                    plan.result = found
                    return deepcopy(found)
            applied = service.apply_edits({"edits": [plan.edit]}, settings=self.settings, data_root=self.data_root)
            plan.result = {"status": "applied", "db_committed": applied["db_committed"],
                           "work_key": plan.edit["record"]["id"], "issues": applied["issues"]}
            return deepcopy(plan.result)
