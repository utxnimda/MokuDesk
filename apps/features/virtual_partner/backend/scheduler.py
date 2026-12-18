"""Manual and automatic starts share one scheduler and one behavior slot."""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from opendesk_worker.protocol import ProtocolError

from . import bilibili
from .acfun_account import parse_acfun_target
from .bilibili_account import parse_article_id
from .provider import ProviderError
from .records import _now
from .jobs import ActiveBehavior

if TYPE_CHECKING:
    from .runtime import PartnerRuntime


class BehaviorScheduler:
    def __init__(self, runtime: PartnerRuntime):
        self.runtime = runtime
        self.brain = runtime.brain
        self.connection = runtime.connection

    def _behavior_eligible(self, behavior_id: str) -> tuple[bool, str]:
        if behavior_id == "bilibili_followup":
            if not self.brain.active_goals():
                return False, "当前记忆中没有待追查的念头，本次略过。"
        if behavior_id == "proactive_checkin":
            try:
                if self.connection.draft_target() is None:
                    return False, "未配置可用模型连接，无法主动搭话。"
            except (ProviderError, OSError):
                return False, "无法读取模型连接，本次略过。"
        return True, ""

    def run_behavior_manual(self, behavior_id: str, request_id: str, *, target_url: str | None = None) -> dict:
        with self.runtime.lock:
            if self.runtime.closed:
                raise ProtocolError("PARTNER_CLOSED", "页签正在关闭。")
            state = self.brain.behaviors_state()
            item = next((i for i in state["items"] if i["id"] == behavior_id), None)
            if item is None:
                raise ProtocolError("INVALID_PARAMS", "未知的伙伴行为项。")
            if not target_url and not item["enabled"]:
                raise ProtocolError("BEHAVIOR_DISABLED", "请先勾选启用该行为再执行。")
            if behavior_id == "proactive_checkin" and target_url is None:
                if self.brain.checkin_delivered(request_id):
                    return {"startedId": None, "status": "completed", "message": "这次问候已送达。", "behaviors": state}
                active = self.runtime.active_behavior
                if active and active.behavior_id == behavior_id and active.run_id == request_id:
                    return {"startedId": request_id, "status": "running", "message": "正在准备这次问候。", "behaviors": state}
            if self.runtime._behavior_busy():
                raise ProtocolError("BEHAVIOR_BUSY", "已有自主行为正在执行，请稍候。")

            target_ref = None
            target_kind = None
            if target_url is not None:
                if behavior_id == "bilibili_explore":
                    cvid = parse_article_id(target_url)
                    if cvid is not None:
                        target_ref, target_kind = f"cv{cvid}", "article"
                    else:
                        try:
                            target_ref, target_kind = bilibili.target_bvid(target_url), "video"
                        except bilibili.BilibiliError as exc:
                            raise ProtocolError(exc.code, "请填写有效的 BV 号 / 视频链接，或 cv 号 / 专栏文章链接。") from None
                elif behavior_id == "acfun_explore":
                    parsed_ac = parse_acfun_target(target_url)
                    if parsed_ac is None:
                        raise ProtocolError("INVALID_TARGET", "请填写有效的 AcFun 稿件 ac 号，或 https://www.acfun.cn/v/ac... / /a/ac... 链接。")
                    target_kind, ac_num = parsed_ac
                    target_ref = f"ac{ac_num}"
                else:
                    raise ProtocolError("INVALID_PARAMS", "仅「逛 B 站」与「逛 AcFun」支持指定稿件链接。")
                if self.brain.is_ref_seen(target_ref):
                    msg = "这条内容已在情景记忆或遗忘记录中，本次跳过。"
                    self.brain.record_behavior_result(behavior_id, "target", "skipped", msg)
                    return {"startedId": None, "status": "skipped", "message": msg, "behaviors": self.brain.behaviors_state()}
            else:
                ok, reason = self._behavior_eligible(behavior_id)
                if not ok:
                    self.brain.record_behavior_result(behavior_id, "manual", "skipped", reason)
                    return {"startedId": None, "status": "skipped", "message": reason, "behaviors": self.brain.behaviors_state()}

            trigger_src = "target" if target_ref else "manual"
            self.brain.record_behavior_result(behavior_id, trigger_src, "running", "正在执行…")
            self._launch_behavior(
                behavior_id, request_id, trigger_src,
                post_to_chat=item["postToChat"], target_ref=target_ref, target_kind=target_kind,
            )
            return {
                "startedId": request_id,
                "status": "running",
                "message": "已开始执行。",
                "behaviors": self.brain.behaviors_state(),
                "live": self.live_behavior(),
            }

    def live_behavior(self) -> dict | None:
        with self.runtime.lock:
            job = self.runtime.active_behavior
            if job is None or not (job.thread and job.thread.is_alive()):
                return None
            return job.view()

    def tick_behaviors(self, *, desktop: bool = False) -> dict:
        with self.runtime.lock:
            started_id = None
            started_behavior = None
            owns_clock = desktop == self.runtime.desktop_enabled and not (desktop and self.runtime.desktop_paused)
            if owns_clock and not self.runtime.closed and not self.runtime._chat_busy() and not self.runtime._behavior_busy():
                reserved = self.brain.reserve_due_behavior(self._behavior_eligible)
                if reserved is not None:
                    started_behavior, run_id = reserved
                    state = self.brain.behaviors_state()
                    item = next(i for i in state["items"] if i["id"] == started_behavior)
                    self._launch_behavior(started_behavior, run_id, "auto", post_to_chat=item["postToChat"])
                    started_id = run_id
            return {
                "behaviors": self.brain.behaviors_state(),
                "startedId": started_id,
                "startedBehaviorId": started_behavior,
            }

    def _launch_behavior(
        self,
        behavior_id: str,
        run_id: str,
        trigger_source: str,
        *,
        post_to_chat: bool,
        target_ref: str | None = None,
        target_kind: str | None = None,
    ) -> None:
        stages_map = {
            "bilibili_explore": ["选片/选文", "浏览内容", "评估拟稿", "点赞收藏与评论", "站方核验"],
            "bilibili_inbox": ["拉取消息", "合规防诱导筛查", "安全拟回复", "提交与核验"],
            "acfun_explore": ["选稿", "浏览内容", "评估拟稿", "送香蕉/回复/发帖", "站方核验"],
            "bilibili_followup": ["检索念头", "浏览内容", "评估互动", "整理记录"],
            "memory_consolidate": ["回顾记录", "提炼记忆", "写入反思"],
            "proactive_checkin": ["整理近况", "发送问候"],
        }
        job = ActiveBehavior(
            behavior_id=behavior_id,
            run_id=run_id,
            trigger_source=trigger_source,
            topic_id=self.brain.identity()["currentTopicId"] if behavior_id == "proactive_checkin" else None,
            stages=stages_map.get(behavior_id, ["执行中"]),
        )
        job.note(0, "正在启动任务…")
        self.runtime.active_behavior = job
        job.thread = threading.Thread(
            target=self.runtime.behaviors._execute_behavior,
            args=(job, post_to_chat, target_ref, target_kind),
            daemon=True,
        )
        job.thread.start()

    def _maybe_trigger_auto_consolidation(self, *, min_unconsolidated: int = 5, cooldown_ms: int = 10 * 60 * 1000) -> bool:
        """Automatically run silent memory consolidation once enough new episodes accumulate so Core Memory evolves."""
        with self.runtime.lock:
            # Desktop mode must respect the configured schedule/quiet hours even for consolidation.
            if self.runtime.desktop_enabled or self.runtime.closed or self.runtime._behavior_busy() or self.runtime._chat_busy():
                return False
            now = _now()
            if self.runtime._last_auto_consolidate_ms and (now - self.runtime._last_auto_consolidate_ms) < cooldown_ms:
                return False
            if self.runtime._draft_target_safe() is None:
                return False
            reserved = self.brain.reserve_due_behavior(consolidation_threshold=min_unconsolidated)
            if reserved is None:
                return False
            self.runtime._last_auto_consolidate_ms = now
            self._launch_behavior(*reserved, "auto", post_to_chat=False)
            return True
