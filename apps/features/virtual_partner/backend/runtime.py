"""Partner runtime composition, model lookups and coordinated shutdown."""
from __future__ import annotations

import sqlite3
import threading

from opendesk_worker.protocol import ProtocolError

from .acfun_account import AcfunAccount
from .bilibili_account import BilibiliAccount
from .bilibili_media import BilibiliMediaProxy
from .jobs import ActiveBehavior, ActiveReply, ModelLookup
from .memory import PartnerBrain
from .provider import ProviderError
from .records import StoreError
from .chat import ChatExecutor
from .scheduler import BehaviorScheduler
from .behaviors import BehaviorExecutor
from .bilibili_actions import BilibiliActions
from .acfun_actions import AcfunActions


class PartnerRuntime:
    def __init__(
        self,
        brain: PartnerBrain,
        connection,
        bili_account: BilibiliAccount | None = None,
        acfun_account: AcfunAccount | None = None,
    ):
        self.brain = brain
        self.connection = connection
        self.bili_account = bili_account
        self.acfun_account = acfun_account
        self.media_proxy = BilibiliMediaProxy()
        self.lock = threading.RLock()
        self.active_reply: ActiveReply | None = None
        self.active_behavior: ActiveBehavior | None = None
        self.lookup: ModelLookup | None = None
        self._catalog_thread: threading.Thread | None = None
        self._queued_lookup: tuple[ModelLookup, dict] | None = None
        self._last_auto_consolidate_ms: int = 0
        self.desktop_enabled = False
        self.desktop_paused = False
        self.closed = False
        self.chat = ChatExecutor(self)
        self.scheduler = BehaviorScheduler(self)
        self.behaviors = BehaviorExecutor(self)
        self.bilibili_actions = BilibiliActions(self)
        self.acfun_actions = AcfunActions(self)

    def _chat_busy(self) -> bool:
        return bool(self.active_reply and self.active_reply.status in ("running", "cancelling"))

    def _behavior_busy(self) -> bool:
        return bool(self.active_behavior and self.active_behavior.thread and self.active_behavior.thread.is_alive())

    def _draft_target_safe(self):
        try:
            return self.connection.draft_target()
        except (ProviderError, OSError):
            return None

    # ---------- Model Catalog Async Lookup ----------

    def invalidate_lookup(self) -> None:
        if self.lookup:
            self.lookup.stop.set()
        self._queued_lookup = None

    def start_model_lookup(self, params: dict) -> dict:
        with self.lock:
            self.chat.require_idle_chat()
            if self.closed:
                raise ProtocolError("PARTNER_CLOSED", "页签正在关闭。")
            if self._catalog_thread and self.lookup and not self.lookup.stop.is_set():
                if "profileId" not in params:
                    raise ProtocolError("CATALOG_BUSY", "上一次读取还在进行，请稍后重试。")
                self.invalidate_lookup()
            job = ModelLookup()
            self.lookup = job
            if self._catalog_thread:
                job.thread = self._catalog_thread
                self._queued_lookup = (job, params)
                return {"id": job.id}
            job.thread = self._catalog_thread = threading.Thread(
                target=self._run_model_lookup, args=(job, params), daemon=True
            )
            job.thread.start()
            return {"id": job.id}

    def _run_model_lookup(self, job: ModelLookup, params: dict) -> None:
        while True:
            try:
                target = {"profile_id": params["profileId"]} if "profileId" in params else {}
                models = self.connection.list_models(
                    params["baseUrl"], params.get("apiKey"), cancelled=job.stop, **target
                )
                result = {"status": "ready", "models": models}
            except ProviderError as exc:
                result = {"status": "failed", "error": str(exc)}
            except Exception:
                result = {"status": "failed", "error": "读取模型列表失败，请检查连接后重试。"}
            with self.lock:
                if not job.stop.is_set() and self.lookup is job and not self.closed:
                    job.result = result
                if not self._queued_lookup or self.closed:
                    self._catalog_thread = None
                    return
                job, params = self._queued_lookup
                self._queued_lookup = None

    def model_lookup_result(self, lookup_id: str) -> dict:
        with self.lock:
            if not self.lookup or self.lookup.id != lookup_id or self.lookup.stop.is_set():
                raise ProtocolError("CATALOG_STALE", "模型目录已失效，请重新读取。")
            return dict(self.lookup.result)

    def close(self) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.invalidate_lookup()
            reply = self.active_reply
            behavior = self.active_behavior
            if reply and reply.status in ("running", "cancelling"):
                reply.stop.set()
                try:
                    self.brain.finish_reply(reply.id, "interrupted", "")
                except (StoreError, sqlite3.Error, OSError):
                    # Startup reconciliation handles any row whose update failed.
                    reply.status, reply.error = "failed", "关闭时未能写入本地存储。"
            if behavior:
                behavior.stop.set()
        if reply and reply.thread and reply.thread.is_alive():
            reply.thread.join(timeout=0.5)
        if behavior and behavior.thread and behavior.thread.is_alive():
            behavior.thread.join(timeout=0.5)
        self.media_proxy.close()
        remaining = [job.thread for job in (reply, behavior) if job and job.thread and job.thread.is_alive()]
        if not remaining:
            self.brain.close()
            return

        def release_after_exit():
            for thread in remaining:
                thread.join()
            self.brain.close()

        threading.Thread(target=release_after_exit, name="partner-drain", daemon=True).start()
