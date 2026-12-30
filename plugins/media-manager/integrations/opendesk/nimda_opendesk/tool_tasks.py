"""Bound each DSH RPC wait while the workspace queues own the work."""
from __future__ import annotations

import asyncio
from concurrent.futures import Future, wait
from dataclasses import dataclass
import logging
import re
import secrets
import time

from .protocol import ProtocolError


FIRST_WAIT = 1.0
POLL_WAIT = 2.0
RESULT_TTL = 15 * 60
MAX_TASKS = 64
_SITE_VIEW = "site_"
_SITE_PREVIEW = "preview_site_"

GET_TASK = {
    "contractVersion": 2, "name": "get_task", "method": "nimda.get.task",
    "title": "查询作品管理器任务", "description": "慢操作返回 pending 后，用同一个 job_id 查询。completed 的 result 是原操作结果，failed 表示出错。请勿重发保存。",
    "access": "read", "readOnly": True,
    "inputSchema": {
        "type": "object", "properties": {
            "job_id": {"type": "string", "description": "原操作回执中的任务编号", "minLength": 32, "maxLength": 32},
        }, "required": ["job_id"], "additionalProperties": False,
    },
}


def dsh_tools():
    """Fit the host's 16-tool, 12-property and string-array limits."""
    from media_manager_app.ai_tools import tool_descriptors

    tools = {tool["name"]: tool for tool in tool_descriptors()}
    # A shared archive always uses the same name for both fields. The colon is
    # not a legal Windows file-name character, so ordinary names cannot collide.
    archive = tools["preview_archive"]["inputSchema"]["properties"]
    del archive["shared_folder"]
    archive["folder_name"] = {"type": "string", "minLength": 1, "maxLength": 207,
                              "description": "作品总目录名。仅明确同意共用时传 shared:目录名，必须同时指定 target_root"}
    for original, extra in (("get_work_inventory", "inspect_yande_collection"),
                            ("get_plan", "preview_yande_sync")):
        schema = tools[original]["inputSchema"]
        arguments = tools.pop(extra)["inputSchema"]["properties"]
        # DSH allows 12 fields. Carry the reference in the existing Post selector.
        arguments.pop("variant_of", None)
        arguments["post_ids"] = {"type": "string", "description": "用英文逗号分隔的上传编号，最多 100 个",
                                 "minLength": 1, "maxLength": 500}
        schema["properties"].update(arguments)
        # The original and image variants have separate required fields.
        # Both calls are checked against the exact operation in ToolSession.
        schema["required"] = []
    # Keep the host's existing read/write methods. One scope contains either
    # a Pool or Post selector, never an arbitrary URL, path or JSON payload.
    inventory = tools["get_work_inventory"]
    views = tools.pop("inspect_site_collection")["inputSchema"]["properties"]
    preview = tools.pop("preview_site_change")["inputSchema"]["properties"]
    tools.pop("preview_album_layout")
    operations = ["inspect_yande_collection", "preview_album_layout", *(_SITE_VIEW + view for view in views["view"]["enum"]),
                  *(_SITE_PREVIEW + action for action in preview["action"]["enum"])]
    inventory["inputSchema"]["properties"].update({
        "operation": {"type": "string", "enum": operations, "description": "查图集、查询站点或预览站点变更"},
        "scope": {"type": "string", "minLength": 4, "maxLength": 26,
                  "description": "站点编号范围，如 pool、pool:42、post:101-120。进度视图的单个编号指定显示起点"},
        "state": views["state"], "decision": views["decision"],
        "query": {"type": "string", "minLength": 1, "maxLength": 200,
                  "description": "标题或编号，最多 120 字。preview_site_decision 时用作备注，最多 200 字"},
    })
    inventory["title"] = "核对作品、图集及站点收集"
    inventory["description"] += (
        "作品必填 work_key。查图集指定 operation=inspect_yande_collection，可按 pool_id、post_ids 或 query 筛选。"
        "预览图集分组目录用 operation=preview_album_layout，query 填已核实的主标题。"
        "站点操作先读 media-site-collection。site_ 查询本地记录，preview_site_ 只预览变更，"
        "其中 preview_site_scan 会联网核对一个 Pool 或最多 100 个 Post，不下载图片。")
    tools["get_plan"]["description"] += "有 plan_id 时仅看计划。预览 yande.re 补图时指定 pool_id、post_ids 或编号区间。查同图用 post_ids=variants:参照编号，可用逗号追加候选。"
    tools.pop("apply_yande_sync")
    tools.pop("apply_site_change")
    tools["apply_collection"]["description"] += "也用于按已确认的 yande_ 计划补图，或按 site_ 计划执行站点变更。"
    return [*tools.values(), GET_TASK]


def _site_call(operation, params):
    change = operation.startswith(_SITE_PREVIEW)
    allowed = {"operation", "scope", "query", "decision"}
    if not change:
        allowed.update({"state", "page", "page_size"})
    if params.keys() - allowed:
        raise ValueError("请单独传入站点收集参数")
    body = {key: value for key, value in params.items() if key not in ("operation", "scope")}
    if change:
        body["action"] = operation.removeprefix(_SITE_PREVIEW)
        if "query" in body:
            body["note"] = body.pop("query")
    else:
        body["view"] = operation.removeprefix(_SITE_VIEW)
    if "scope" in params:
        scope = params["scope"]
        match = isinstance(scope, str) and re.fullmatch(r"(pool|post)(?::([0-9]{1,10})(?:-([0-9]{1,10}))?)?", scope)
        if not match:
            raise ValueError("站点范围格式应为 pool、post、pool:42 或 post:101-120")
        kind, first, last = match.groups()
        body["kind"] = kind
        if last:
            body.update(start_id=int(first), end_id=int(last))
        elif first and body.get("view") in ("pending", "resources"):
            body.update(start_id=int(first), end_id=int(first))
        elif first:
            body["start_id" if body.get("view") == "progress" else "number"] = int(first)
    # ToolSession validates the expanded schema before dispatching to the site.
    return ("preview_site_change" if change else "inspect_site_collection"), body


def _resolve_call(name, params):
    folder = params.get("folder_name")
    if name == "preview_archive" and isinstance(folder, str) and folder.startswith("shared:"):
        if "shared_folder" in params:
            raise ValueError("共用目录只需指定一次")
        folder = folder.removeprefix("shared:")
        return name, dict(params, folder_name=folder, shared_folder=folder)
    if name == "apply_collection" and str(params.get("plan_id", "")).startswith("yande_"):
        return "apply_yande_sync", params
    if name == "apply_collection" and str(params.get("plan_id", "")).startswith("site_"):
        return "apply_site_change", params
    operation = params.get("operation")
    if name == "get_work_inventory" and operation == "preview_album_layout":
        if set(params) != {"operation", "query"}:
            raise ValueError("预览图集分组目录只需用 query 指定主标题")
        return operation, {"title": params["query"]}
    if name == "get_work_inventory" and isinstance(operation, str) and operation.startswith((_SITE_VIEW, _SITE_PREVIEW)):
        return _site_call(operation, params)
    if name == "get_work_inventory" and params.get("operation") == "inspect_yande_collection":
        name = "inspect_yande_collection"
        params = {key: value for key, value in params.items() if key != "operation"}
    elif name == "get_plan" and "plan_id" not in params and params.keys() & {"pool_id", "post_ids", "start_id", "end_id"}:
        name = "preview_yande_sync"
    else:
        return name, params
    if "post_ids" in params:
        ids = params["post_ids"]
        if name == "preview_yande_sync" and isinstance(ids, str) and ids.startswith("variants:"):
            if len(ids) > 500 or not re.fullmatch(r"variants:[0-9]+(?: *, *[0-9]+)*", ids) or "variant_of" in params:
                raise ValueError("请使用 variants:参照编号，可用英文逗号追加候选编号")
            reference, _, ids = ids[9:].partition(",")
            params = dict(params, variant_of=int(reference))
            if not ids:
                del params["post_ids"]
                return name, params
            ids = ids.strip()
        if not isinstance(ids, str) or len(ids) > 500 or not re.fullmatch(r"[0-9]+(?: *, *[0-9]+)*", ids):
            raise ValueError("请用英文逗号分隔 yande.re 上传编号")
        params = dict(params, post_ids=[int(item) for item in ids.split(",")])
    return name, params


@dataclass
class _Task:
    future: Future
    expires_at: float = float("inf")
    observed: bool = False


async def _execute(queue, session, name, params):
    from work_catalog_yaml.api_runtime import WorkQueueBusy, WorkQueueClosed

    try:
        name, params = _resolve_call(name, params)
        result = await queue.run(session.call, name, params)
        return {"status": "completed", "result": result}
    except WorkQueueClosed as error:
        code, message = "MODULE_STOPPING", str(error)
    except WorkQueueBusy as error:
        code, message = "MODULE_BUSY", str(error)
    except ValueError as error:
        code, message = "TOOL_REJECTED", str(error)[:1000]
    except Exception as error:
        logging.error("作品管理器 tool %s failed; category=%s", name, type(error).__name__)
        code, message = "INTERNAL_ERROR", "作品管理器未能完成请求，请先复查作品和收集记录再决定下一步。"
    return {"status": "failed", "error": {"code": code, "message": message}}


class DshToolTasks:
    def __init__(self, gate):
        self.gate = gate
        self.tasks: dict[str, _Task] = {}

    def _prune(self):
        now = time.monotonic()
        for job_id in [key for key, task in self.tasks.items() if task.expires_at <= now]:
            del self.tasks[job_id]

    def submit(self, name, params):
        gate = self.gate
        with gate.lock:
            if gate.draining:
                raise ProtocolError("MODULE_STOPPING", "作品管理器正在关闭。")
            if not gate.controller.configured or gate.target is None:
                raise ProtocolError("WORKSPACE_REQUIRED", "请先在作品管理器中连接数据工作区。")
            self._prune()
            if len(self.tasks) >= MAX_TASKS:
                # Reclaim a delivered result before rejecting new work. Keep
                # unobserved receipts intact even when the queue is saturated.
                observed = next((key for key, task in self.tasks.items() if task.observed), None)
                if observed is None:
                    raise ProtocolError("MODULE_BUSY", "任务回执已满，请先用 get_task 查询已有任务。")
                del self.tasks[observed]
            job_id = secrets.token_hex(16)
            state = gate.target.state
            remote_scan = name == "get_work_inventory" and params.get("operation") == "preview_site_scan"
            queue = state.api_network_queue if remote_scan else state.api_disk_queue
            work = _execute(queue, state.ai_tool_session, name, params)
            try:
                future = asyncio.run_coroutine_threadsafe(work, gate.loop)
            except RuntimeError:
                work.close()
                raise
            task = self.tasks[job_id] = _Task(future)
            gate.active += 1

            def finished(_future):
                with gate.lock:
                    task.expires_at = time.monotonic() + RESULT_TTL
                    gate.active -= 1

            future.add_done_callback(finished)
        if not wait([future], FIRST_WAIT).done:
            return self._pending(job_id)
        with gate.lock:
            self.tasks.pop(job_id, None)
        outcome = future.result()
        if outcome["status"] == "failed":
            raise ProtocolError(**outcome["error"])
        return outcome["result"]

    @staticmethod
    def _pending(job_id):
        return {"status": "pending", "job_id": job_id,
                "instructions": "请用 get_task 查询同一个 job_id。取得 completed 的 result 后再继续；请勿重发原操作。"}

    def poll(self, params):
        job_id = params.get("job_id")
        if set(params) != {"job_id"} or not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise ProtocolError("INVALID_PARAMS", "请使用原任务回执返回的 job_id。")
        with self.gate.lock:
            self._prune()
            task = self.tasks.get(job_id)
            if task is None:
                raise ProtocolError("TASK_UNKNOWN", "任务编号无效、回执已过期或工作区已重启。请先复查作品和收集记录。")
        if not wait([task.future], POLL_WAIT).done:
            return self._pending(job_id)
        outcome = task.future.result()
        with self.gate.lock:
            task.observed = True
        return {"job_id": job_id, **outcome}
