"""Keep yande.re download proposals and their receipts inside one tool session."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import secrets
from threading import RLock
import time

from image_manager import yande_sync
from site_collection.originals import workspace_source


_PAGE_SIZE = 16
_TTL = 900


@dataclass
class _Plan:
    public: dict
    proposal: object | None
    expires: float
    result: dict | None = None

    def describe(self, plan_id, page):
        start = (page - 1) * _PAGE_SIZE
        rows = self.public.get("items", [])
        info = dict(self.public, plan_id=plan_id, page=page, page_size=_PAGE_SIZE,
                    total=len(rows), items=rows[start:start + _PAGE_SIZE])
        if self.result is not None:
            info.update(status=self.result["status"], result=self.result, new_entries=[])
        return deepcopy(info)


class YandeSession:
    def __init__(self):
        self.plans: OrderedDict[str, _Plan] = OrderedDict()
        self.lock = RLock()

    def call(self, name, args):
        with self.lock:
            now = time.monotonic()
            for key in [key for key, plan in self.plans.items() if plan.expires <= now]:
                del self.plans[key]
            try:
                if name == "inspect_yande_collection":
                    return yande_sync.inspect_collection(args)
                if name == "preview_yande_sync":
                    public, proposal = yande_sync.preview(args, source=workspace_source())
                    if len(self.plans) >= 16:
                        self.plans.popitem(last=False)
                    plan_id = "yande_" + secrets.token_hex(16)
                    plan = self.plans[plan_id] = _Plan(public, proposal, time.monotonic() + _TTL)
                    return plan.describe(plan_id, 1)
                return self._use_plan(name, args)
            except (OSError, RuntimeError) as error:
                raise ValueError(f"yande.re 收集操作失败，请核对本地文件及登记后重新预览。{error}") from error

    def _use_plan(self, name, args):
        plan_id = args["plan_id"]
        plan = self.plans.get(plan_id)
        if plan is None:
            raise ValueError("图集计划已过期或不属于此会话，请重新预览")
        if name == "get_plan":
            return plan.describe(plan_id, args.get("page", 1))
        if name != "apply_yande_sync" or args.get("summary") != plan.public.get("summary"):
            raise ValueError("图集计划的操作或摘要不匹配")
        if plan.result is None:
            if plan.public["status"] != "ready" or plan.proposal is None:
                raise ValueError("此图集预览不可执行，请先核对收集情况及目标目录")
            # A failed call can have published files. Never retry an ambiguous write.
            del self.plans[plan_id]
            plan.result = yande_sync.apply(plan.proposal, source=workspace_source())
            plan.proposal = None
            plan.expires = time.monotonic() + _TTL
            self.plans[plan_id] = plan
        return deepcopy(plan.result)
