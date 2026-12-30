"""One bounded, expiring preview/confirmation protocol for the UI, MCP and DSH."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import RLock
import secrets
import time

from image_manager.legacy import read_ledger
from image_manager.yande_catalog import integer, text
from work_catalog_yaml.persistence import directory_write_transaction

from . import index, ledger as log, query, yande

_TTL = 900
_DECISION_LABEL = dict(undecided="未决定", collect="想收集", follow="持续关注", later="暂缓", ignore="忽略")


@dataclass
class Proposal:
    stamp: tuple
    event: dict
    items: list
    expires: float
    legacy_hash: str = ""
    result: dict | None = None

    def describe(self, token, page=1):
        start = (page - 1) * 16
        event = self.event
        return dict(status="applied" if self.result else "ready", plan_id=token, site=log.SITE,
                    action=event["action"], kind=event["kind"], summary=event["summary"],
                    page=page, page_size=16, total=len(self.items), items=deepcopy(self.items[start:start + 16]),
                    **({"result": dict(self.result)} if self.result else {}))


def _range(body, limit):
    if "number" in body:
        if "start_id" in body or "end_id" in body:
            raise ValueError("请只提供一个编号或一组起止编号")
        n = integer(body["number"], "编号")
        return n, n
    a = integer(body.get("start_id"), "起始编号")
    b = integer(body.get("end_id"), "结束编号", low=a)
    if b - a >= limit:
        raise ValueError(f"每批最多处理 {limit} 个编号")
    return a, b


def _legacy():
    path = log.legacy_path()
    if not path.is_file():
        raise ValueError("工作区没有旧台账 data/source/Image/yande.re搜集情况.txt")
    raw = log.read(path)
    records = read_ledger(path)
    if len(records) > 10000 or raw != log.read(path):
        raise ValueError("旧台账超过 10000 条或已变化，请检查台账")
    # Keep original dates as data only. Old rows do not establish coverage or file ownership.
    rows = [dict(number=integer(int(r["code"]), "Pool"), title=log.compact(r["title"], 160),
                 date=r["date"], time=r["time"]) for r in records]
    return rows, log.digest(raw)


def _scan(kind, ids, albums):
    try:
        return yande.scan(kind, ids, albums)
    except (ValueError, OSError, RuntimeError) as exc:
        # Failed lookups are retryable facts. Never infer a deleted post or completed range.
        reason = log.compact(str(exc), 160) if isinstance(exc, ValueError) else type(exc).__name__
        return [dict(number=n, title="", state="failed", reason=f"核对失败，请重试。{reason}",
                     total=0, verified=0, missing=0, variants=0, items=[]) for n in ids]


def _preview(args):
    action = args.get("action")
    if action not in (*log.ACTIONS, "rebuild_index"):
        raise ValueError("请指定站点收集操作")
    allowed = {"site", "action", "kind"}
    if action not in ("import_legacy", "rebuild_index"):
        allowed.update(("number", "start_id", "end_id"))
    if action == "decision":
        allowed.update(("decision", "note"))
    kind = query.validate(args, allowed)
    label = kind.title()
    items, legacy_hash = [], ""
    time_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    event = dict(action=action, kind=kind, time=time_utc)
    with index._LOCK:
        idx = index.current()
        stamp = idx.stamp
        albums = idx.albums
        if action == "rebuild_index":
            summary = "从站点记录和当前图集全量重建 yande.re 查询索引，保留全部正式记录"
        elif action == "import_legacy":
            if kind != "pool":
                raise ValueError("旧台账仅包含 Pool 编号")
            rows, legacy_hash = _legacy()
            known = {r[0] for r in idx.db.execute("SELECT number FROM fact WHERE kind='pool' AND legacy!=''")}
            items = [dict(r, registered=("pool", r["number"]) in idx.owners)
                     for r in rows if r["number"] not in known]
            if not items:
                return None
            event["rows"] = items
            matched = sum(r["registered"] for r in items)
            summary = (f"导入 yande.re 旧台账 {len(items)} 条，已关联 {matched} 条，"
                       f"待确认 {len(items)-matched} 条。不新增图集，不标记已核对")
        else:
            limit = 1_000_000 if action.endswith("_checked") else 1 if action == "scan" and kind == "pool" else 100
            a, b = _range(args, limit)
            event.update(start=a, end=b)
            scope = f"yande.re {label} #{a}" + (f"–{b}" if a != b else "")
            if action in ("mark_checked", "reset_checked"):
                mark = action == "mark_checked"
                before = idx.manual[kind]
                if before == log.combine(before, a, b, remove=not mark):
                    return None
                summary = ("手动标记已核对 " if mark else "撤销人工核对标记 ") + scope + "，保留联网记录及文件状态"
            elif action == "decision":
                decision = args.get("decision")
                if decision not in log.DECISIONS:
                    raise ValueError("请选择收集决定")
                note = text(args["note"], "备注", 200) if args.get("note") != "" and "note" in args else ""
                event.update(decision=decision, note=note)
                current = {r["number"]: r for r in idx.db.execute(
                    "SELECT * FROM resources WHERE kind=? AND number BETWEEN ? AND ?", (kind, a, b))}
                items = [dict(number=n, title=log.compact(current[n]["title"], 96) if n in current else "",
                              decision=decision, note=note) for n in range(a, b+1)]
                summary = f"{scope} 共 {b-a+1} 项设为「{_DECISION_LABEL[decision]}」" + (
                    f"，备注「{note}」" if note else "，备注留空")
            else:
                ids = list(range(a, b+1))
    if action == "scan":
        # Do not hold a service, catalog or workspace lock while checking the network and media.
        rows = _scan(kind, ids, albums)
        event["rows"] = rows
        items = [{k: v for k, v in r.items() if k != "items"} for r in rows]
        failures = sum(r["state"] == "failed" for r in rows)
        summary = (f"保存 {scope} 的核对记录，共 {len(ids)} 项，失败待重试 {failures} 项，"
                   f"已核验原图 {sum(r['verified'] for r in rows)} 张，缺失 {sum(r['missing'] for r in rows)} 张。"
                   "不下载、不修改图集")
    event["summary"] = text(summary, "摘要", 320)
    return Proposal(stamp, event, items, time.monotonic() + _TTL, legacy_hash)


def _apply(plan):
    folder, _, _ = plan.stamp
    if folder != log.root():
        raise ValueError("工作区已切换，请重新预览")
    with index._LOCK:
        if plan.event["action"] == "rebuild_index":
            index.current(rebuild=True)
        else:
            folder.mkdir(parents=True, exist_ok=True)
            with directory_write_transaction(log.root()):
                idx = index.current(verify=True)
                if idx.stamp != plan.stamp:
                    raise ValueError("站点记录或图集已变更，请重新预览")
                if plan.legacy_hash and log.digest(log.read(log.legacy_path())) != plan.legacy_hash:
                    raise ValueError("旧台账已变更，请重新预览")
                log.append(folder, idx.hashes, plan.event)
        return dict(status="applied", action=plan.event["action"], summary=plan.event["summary"])


class SiteSession:
    def __init__(self):
        self.plans = OrderedDict()
        self.lock = RLock()

    def call(self, name, arguments):
        if not isinstance(arguments, dict):
            raise ValueError("请提供站点收集参数")
        if name == "inspect_site_collection":
            with index._LOCK:
                return query.inspect(index.current(), arguments)
        if name == "preview_site_change":
            proposal = _preview(arguments)
            if not proposal:
                return dict(status="no_changes", summary="当前范围没有需要变更的记录", total=0, items=[])
            with self.lock:
                if len(self.plans) >= 16:
                    self.plans.popitem(last=False)
                token = "site_" + secrets.token_hex(16)
                self.plans[token] = proposal
                return proposal.describe(token)
        if name not in ("apply_site_change", "get_plan"):
            raise ValueError("不支持的站点收集操作")
        detail = name == "get_plan"
        query.validate(arguments, {"plan_id", "page" if detail else "summary"})
        token = text(arguments.get("plan_id"), "计划编号", 80)
        with self.lock:
            plan = self.plans.get(token)
            if not plan or time.monotonic() >= plan.expires:
                self.plans.pop(token, None)
                raise ValueError("站点计划不存在、已过期或不属于此会话，请重新预览")
            if detail:
                return plan.describe(token, integer(arguments.get("page", 1), "页码"))
            if arguments.get("summary") != plan.event["summary"]:
                raise ValueError("站点计划确认摘要不匹配，请核对预览")
            if plan.result is None:
                plan.result = _apply(plan)
            return dict(plan.result)
