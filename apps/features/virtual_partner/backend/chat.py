"""Streaming chat, cancellation and reply persistence."""
from __future__ import annotations

import sqlite3
import threading
from typing import TYPE_CHECKING

from opendesk_worker.protocol import ProtocolError

from . import cognition
from .provider import ProviderError
from .records import StoreError
from .jobs import ActiveReply

if TYPE_CHECKING:
    from .runtime import PartnerRuntime


class ChatExecutor:
    def __init__(self, runtime: PartnerRuntime):
        self.runtime = runtime
        self.brain = runtime.brain
        self.connection = runtime.connection

    def require_idle_chat(self) -> None:
        if self.runtime._chat_busy():
            raise ProtocolError("PARTNER_BUSY", "伙伴正在回复，请等待完成或先停止。")

    def require_chat_connection(self) -> None:
        config = self.connection.public()
        if config.get("source") == "shared" and not config.get("ready"):
            raise ProtocolError("CONNECTION_REQUIRED", config.get("sourceError") or "请在 MokuDesk 设置的「通用 AI」中配置可用连接。")
        if config.get("source") != "shared" and (not config.get("model") or not config.get("hasKey")):
            raise ProtocolError("CONNECTION_REQUIRED", "请先在「设定与连接」中配置可用模型连接。")

    # ---------- Chat Execution ----------

    def _save_reply_failure(self, active: ActiveReply) -> None:
        try:
            self.brain.finish_reply(active.id, "failed", active.error)
        except (StoreError, sqlite3.Error, OSError) as exc:
            active.failure_pending = True
            raise StoreError("CHAT_STORAGE", "本地存储仍不可写，请检查磁盘后重试。") from exc
        active.failure_pending = False

    def start_chat(self, topic_id: str, text: str, request_id: str, *, focus_episode_id: str | None = None,
                   select_topic: bool = True) -> dict:
        with self.runtime.lock:
            if self.runtime.closed:
                raise ProtocolError("PARTNER_CLOSED", "页签正在关闭。")
            if self.runtime.active_reply and self.runtime.active_reply.failure_pending:
                self._save_reply_failure(self.runtime.active_reply)
            if isinstance(text, str) and text.strip().startswith(("记住：", "记住:")):
                fact_text = text.strip()[3:].strip()
                res = self.brain.add_memory_command_turn(topic_id, text, request_id, fact_text)
                return {"id": res["replyId"], "status": "completed"}
            turn = self.brain.begin_chat(
                topic_id, text, request_id,
                focus_episode_id=focus_episode_id,
                check_connection=self.require_chat_connection,
                select_topic=select_topic,
            )
            if not turn["created"]:
                return {"id": turn["replyId"], "status": "existing"}
            active = ActiveReply(id=turn["replyId"], topic_id=topic_id)
            self.runtime.active_reply = active
            active.thread = threading.Thread(target=self._run_chat, args=(active,), daemon=True)
            active.thread.start()
            return {"id": active.id, "status": "running"}

    def _run_chat(self, active: ActiveReply) -> None:
        def on_delta(chunk: str):
            with self.runtime.lock:
                if not self.runtime.closed and not active.stop.is_set():
                    active.text += chunk

        refs: dict = {}
        try:
            ctx = self.brain.build_prompt_context(active.id)
            refs = {
                "factIds": [f["id"] for f in ctx["recalled"]["facts"]],
                "episodes": [{"id": e["id"], "title": e["title"], "kind": e["kind"]} for e in ctx["recalled"]["episodes"]],
            }
            full_text = cognition.stream_chat_reply(self.connection, ctx, on_delta, active.stop)
            status, error = "completed", ""
        except (ProviderError, StoreError) as exc:
            full_text, status, error = "", "failed", str(exc)
        except Exception:
            full_text, status, error = "", "failed", "本轮回复失败，请检查模型连接后重试。"
        with self.runtime.lock:
            if self.runtime.closed:
                return
            if active.stop.is_set():
                status, full_text, error = "cancelled", "", ""
            try:
                self.brain.finish_reply(active.id, status, error or full_text, refs=refs)
            except (StoreError, sqlite3.Error, OSError):
                active.status, active.text = "failed", ""
                active.storage_failure = True
                active.error = "本轮回复未能写入本地存储，请检查磁盘后重试。"
                try:
                    self._save_reply_failure(active)
                except StoreError as exc:
                    active.error = str(exc)
                return
            active.status, active.text, active.error, active.refs = status, full_text, error, refs
        if status == "completed" and not self.runtime.closed:
            self.runtime.scheduler._maybe_trigger_auto_consolidation()

    def poll_reply(self, reply_id: str) -> dict:
        with self.runtime.lock:
            if self.runtime.active_reply and self.runtime.active_reply.id == reply_id:
                return self.runtime.active_reply.view()
            row = self.brain.reply_record(reply_id)
            if not row:
                raise ProtocolError("NOT_FOUND", "找不到这条回复记录。")
            return {
                "id": row["id"],
                "topicId": row["topic_id"],
                "status": row["status"],
                "text": "" if row["status"] == "failed" else row["text"],
                "error": row["text"] if row["status"] == "failed" else "",
                "refs": {},
            }

    def cancel_reply(self, reply_id: str) -> dict:
        with self.runtime.lock:
            if self.runtime.active_reply and self.runtime.active_reply.id == reply_id and self.runtime.active_reply.status == "running":
                self.runtime.active_reply.status = "cancelling"
                self.runtime.active_reply.stop.set()
            return self.poll_reply(reply_id)
