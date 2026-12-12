"""Bound each DSH RPC wait while the workspace's existing disk queue owns the work."""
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


@dataclass
class _Task:
    future: Future
    expires_at: float = float("inf")
    observed: bool = False


async def _execute(queue, session, name, params):
    from work_catalog_yaml.api_runtime import WorkQueueBusy, WorkQueueClosed

    try:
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
            work = _execute(state.api_disk_queue, state.ai_tool_session, name, params)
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
