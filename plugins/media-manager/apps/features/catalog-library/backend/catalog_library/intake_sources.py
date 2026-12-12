"""Session-scoped, signed source previews for the media intake workflow."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from pathlib import PureWindowsPath
import re
import secrets
from threading import RLock
import time

from collection_detail.save import catalog_write_transaction
from people_catalog.repository import PeopleRepository
from work_catalog_yaml.persistence import directory_write_transaction

from . import providers, service, source_bindings, source_sync
from .ai_operations import _display, _key, _sources


def _brief(value):
    if isinstance(value, list):
        return {"count": len(value), "sample": [_display(item, 120) for item in value[:3]]}
    if isinstance(value, dict):
        return {"available": bool(value)}
    return _display(value, 350) if isinstance(value, str) else value


def _summary_fields(row):
    return {key: _brief(row[key]) for key in ("id", "name", "name_cn", "type", "date", "source_url") if key in row}


def _search(args, settings):
    if set(args) - {"query", "provider", "offset"}:
        raise ValueError("搜索只传 provider、query 和可选 offset。选中条目后另传 work_key 和 subject_id 预览")
    query = args["query"].strip()
    if PureWindowsPath(query).anchor or re.search(r"(?<![A-Za-z])[A-Za-z]:[/\\]|\\\\", query):
        raise ValueError("请仅提供作品检索词，不能向站点发送本地目录")
    body = dict(args, query=query)
    if args["provider"] == "bangumi":
        body["type"] = 2  # Animation only, excluding same-name books and games.
    result = providers.search_provider(body, settings=settings)
    return {"status": "candidates", "provider": result["provider"], "total": result["total"],
            "offset": result["offset"], "limit": result["limit"],
            "warnings": [_display(w, 200) for w in result.get("warnings", [])[:10]],
            "results": [_summary_fields(row) for row in result["results"]]}


def _check_binding(settings, work_key, identity):
    """Do not silently replace a season, revive a removed source or duplicate a binding."""
    item = None
    provider = identity[0]
    for candidate in service._records(settings):
        if _key(candidate) == work_key:
            item = candidate
        elif any(source_bindings.identity(row) == identity for row in _sources(candidate)):
            raise ValueError(f"来源已关联《{candidate['name']}》，请先用 find_work 核对作品和季")
    if item is None:
        raise ValueError("作品不存在或记录已变化，请重新查找作品")
    record = item["record"]
    refs = [row for row in source_bindings.normalized_refs(record) if row.get("provider") == provider]
    match = next((row for row in refs if source_bindings.identity(row) == identity), None)
    if match and not match["enabled"]:
        raise ValueError("这项来源已停用，请先在作品管理器中核对")
    if refs and not match:
        raise ValueError("作品已有不同的同站条目或季，请先在作品管理器中核对来源")
    policy = source_bindings.source_policy(record)
    if not refs and policy["reason"] == "custom" and provider not in policy["missing_providers"]:
        raise ValueError("该站点不在作品已选来源中，请先核对手动设置")
    fallback = "supplement" if provider in providers.SUPPLEMENT_PROVIDERS else "primary"
    role = match["role"] if match else next(
        (target["role"] for target in policy["targets"] if target["provider"] == provider), fallback)
    return item, role


def _selection(diff, record, role, requested):
    for row in diff:
        field = row["field"]
        if field != "metadata.aliases" and source_sync._locally_modified(record, field):
            row["locally_modified"] = True
        if role == "supplement" and field in source_sync._PRIMARY_ONLY:
            row["default_selected"] = False
            row["reason"] = "补充来源不自动覆盖主标题、章节或封面。" + row["reason"]
    fields = requested if requested is not None else [
        row["field"] for row in diff if row["default_selected"] and not row["locally_modified"]]
    if "name" in fields:
        for row in diff:
            if row["field"] == "metadata.aliases":
                row["after"] = row["after_when_name_selected"]
                row["selectable"] = bool(row["after"])
                row["changed"] = row["after"] != row["before"]
    selectable = {row["field"] for row in diff if row["selectable"]}
    if len(fields) != len(set(fields)) or set(fields) - selectable:
        raise ValueError("请选择预览中可用且不重复的字段")
    return list(fields)


@dataclass
class _SourcePlan:
    public: dict
    request: dict
    identity: tuple[str, str, str]
    people_previewed: bool
    expires: float
    result: dict | None = None


class SourceSession:
    """The client gets a short handle. The original signed proposal stays local."""

    def __init__(self, settings, *, source_root=None, assets_root=None, people_root=None, data_root=None):
        self.settings = settings
        self.roots = dict(source_root=source_root, assets_root=assets_root, people_root=people_root)
        self.data_root = data_root
        self.plans = OrderedDict()
        self.lock = RLock()

    def call(self, name, args):
        with self.lock:
            while self.plans and next(iter(self.plans.values())).expires <= time.monotonic():
                self.plans.popitem(last=False)
            if name == "lookup_source":
                if args["provider"] not in ("bangumi", "tmdb", "wikipedia"):
                    raise ValueError("请选择 bangumi、tmdb 或 wikipedia")
                if "query" in args:
                    return _search(args, self.settings)
                return self._preview(args)
            plan = self.plans.get(args.get("plan_id"))
            if not plan:
                raise ValueError("来源计划已过期或不属于此会话，请重新预览")
            if name == "get_plan":
                return {**deepcopy(plan.public), "result": deepcopy(plan.result)}
            if name != "apply_source" or args.get("summary") != plan.public["summary"]:
                raise ValueError("来源计划的操作或摘要不匹配")
            if plan.result is None:
                plan.result = self._apply(plan)
                plan.public.update(status="applied", new_entries=[])
            return deepcopy(plan.result)

    def _preview(self, args):
        if "offset" in args or not args.get("work_key") or "subject_id" not in args:
            raise ValueError("检索时传 query。预览导入时传 work_key 和 subject_id")
        provider = args["provider"]
        if provider == "tmdb" and "season_number" not in args:
            raise ValueError("请选择 TMDB 季编号 season_number，特别篇用 0")
        body = {key: args[key] for key in ("provider", "subject_id", "season_number") if key in args}
        if "episode_start" in args or "episode_end" in args:
            body["episode_range"] = providers._episode_range(
                {"start": args.get("episode_start"), "end": args.get("episode_end")})
        scope = providers._source_scope(body.get("episode_range"), provider=provider, season_number=body.get("season_number"))
        identity = (provider, str(args["subject_id"]), scope)
        item, role = _check_binding(self.settings, args["work_key"], identity)
        body["binding_role"] = role
        preview = providers.preview_provider_import({**body, "ref": item["ref"]}, settings=self.settings, **self.roots)
        if provider == "bangumi" and preview["subject"].get("type") != 2:
            raise ValueError("请选择 Bangumi 动画条目")
        # Wikipedia redirects can change the identity returned by the provider.
        if preview["subject_id"] != args["subject_id"]:
            identity = (provider, str(preview["subject_id"]), scope)
            _check_binding(self.settings, args["work_key"], identity)
        diff = preview["diff"]
        fields = _selection(diff, item["record"], role, args.get("fields"))
        request = {key: preview[key] for key in ("provider", "ref", "snapshot_id", "preview_token")}
        request["selected_fields"] = list(fields)
        automatic = [] if "name" in fields else preview["automatic_aliases"]
        labels = [row["label"] for row in diff if row["field"] in fields]
        if automatic and "metadata.aliases" not in fields:
            labels.append("来源别名")
        new_binding = not any(source_bindings.identity(row) == identity
                              for row in source_bindings.normalized_refs(item["record"]))
        action = "新增来源关联" if new_binding else "更新来源资料"
        summary = (f"《{_display(item['name'], 72)}》{action} {provider} {identity[1]} {scope} "
                   f"《{_display(preview['subject'].get('name', ''), 72)}》，采用字段：{'、'.join(labels) or '无'}")
        plan_id = "src_" + secrets.token_hex(16)
        public = {"status": "ready", "plan_id": plan_id, "summary": _display(" ".join(summary.split()), 320),
                  "new_entries": ["来源关联"] if new_binding else [],
                  "work_key": args["work_key"], "provider": provider, "subject_id": preview["subject_id"],
                  "scope": scope, "role": role, "subject": _summary_fields(preview["subject"]),
                  "episode_counts": preview["episode_counts"], "selected_fields": list(fields),
                  "automatic_aliases": _brief(automatic),
                  "warnings": [_display(w, 200) for w in preview["warnings"][:10]],
                  "diff": [{key: _brief(row[key]) for key in
                            ("field", "label", "before", "after", "changed", "selectable", "locally_modified", "reason")}
                           for row in diff]}
        if len(self.plans) >= 32:
            self.plans.popitem(last=False)
        self.plans[plan_id] = _SourcePlan(public, request, identity, preview["people_preview"] is not None,
                                          time.monotonic() + 900)
        return deepcopy(public)

    def _apply(self, plan):
        # Keep the same lock order as people_import.apply_proposals while
        # rechecking exclusive ownership of a source across the entire catalog.
        with ExitStack() as locks:
            if plan.people_previewed:
                repo = PeopleRepository(self.roots["people_root"])
                locks.enter_context(directory_write_transaction(repo.root))
            locks.enter_context(catalog_write_transaction(self.settings.filesystem_root))
            _check_binding(self.settings, plan.public["work_key"], plan.identity)
            saved = providers.apply_provider_import(plan.request, settings=self.settings, data_root=self.data_root,
                                                    **self.roots)
        if not saved.get("db_committed"):
            raise ValueError("来源写入状态未确认，请先重新查询作品")
        records = saved.get("records", [])
        return {"status": "applied", "db_committed": True, "work_key": _key(records[0]) if records else None,
                "provider": plan.identity[0], "subject_id": plan.public["subject_id"],
                "applied_fields": saved["applied_fields"], "people_updated": saved.get("people_updated", False),
                "shortcut_review_recommended": saved.get("shortcut_review_recommended", False),
                "issues": saved.get("issues", []), "warnings": [_display(w, 200) for w in saved.get("warnings", [])[:10]]}
