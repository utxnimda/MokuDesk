"""Execute behavior jobs, including reflection and proactive messages."""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING
from uuid import uuid4

from opendesk_worker.protocol import ProtocolError

from . import bilibili, cognition
from .acfun_account import AcfunAccountError
from .bilibili_account import BilibiliAccountError
from .provider import ProviderError
from .records import StoreError, _checked, _now
from .jobs import ActiveBehavior

if TYPE_CHECKING:
    from .runtime import PartnerRuntime


class BehaviorExecutor:
    def __init__(self, runtime: PartnerRuntime):
        self.runtime = runtime
        self.brain = runtime.brain
        self.connection = runtime.connection

    def _execute_behavior(self, job: ActiveBehavior, post_to_chat: bool, target_ref: str | None, target_kind: str | None) -> None:
        status, message, episode_id = "failed", "执行未完成。", None
        try:
            if job.behavior_id == "bilibili_explore":
                status, message, episode_id = self.runtime.bilibili_actions._do_bilibili_explore(job, post_to_chat, target_ref, target_kind)
            elif job.behavior_id == "bilibili_inbox":
                status, message, episode_id = self.runtime.bilibili_actions._do_bilibili_inbox(job, post_to_chat)
            elif job.behavior_id == "acfun_explore":
                status, message, episode_id = self.runtime.acfun_actions._do_acfun_explore(job, post_to_chat, target_ref, target_kind)
            elif job.behavior_id == "bilibili_followup":
                status, message, episode_id = self.runtime.bilibili_actions._do_bilibili_followup(job, post_to_chat)
            elif job.behavior_id == "memory_consolidate":
                status, message, episode_id = self._do_memory_consolidate(job, post_to_chat)
            elif job.behavior_id == "proactive_checkin":
                status, message, episode_id = self._do_proactive_checkin(job, post_to_chat)
        except (bilibili.BilibiliError, BilibiliAccountError, AcfunAccountError, ProviderError, StoreError) as exc:
            status, message = "failed", str(exc)
        except Exception as exc:
            status, message = "failed", f"行为执行异常（{type(exc).__name__}）。"
        finally:
            should_auto_consolidate = False
            with self.runtime.lock:
                if not self.runtime.closed:
                    self.brain.record_behavior_result(
                        job.behavior_id, job.trigger_source, status, message, episode_id=episode_id, log_id=job.log_id
                    )
                if self.runtime.active_behavior is job:
                    self.runtime.active_behavior = None
                if (not self.runtime.closed and status == "completed"
                        and job.behavior_id in ("bilibili_explore", "bilibili_inbox", "acfun_explore", "bilibili_followup")):
                    should_auto_consolidate = True
            if should_auto_consolidate:
                self.runtime.scheduler._maybe_trigger_auto_consolidation()

    def _do_memory_consolidate(self, job: ActiveBehavior, post_to_chat: bool) -> tuple[str, str, str | None]:
        ident = self.brain.identity()
        core = self.brain.core_blocks()
        recent_chat = self.brain.recent_chat_excerpt(12)
        unconsolidated = self.brain.unconsolidated_episodes(8)
        existing_facts = self.brain.list_facts()
        if not recent_chat and not unconsolidated:
            self.brain.update_mind_state(energy_delta=20)
            return "skipped", "近期没有新的对话或情景需要整理，精力已恢复。", None

        target = self.runtime._draft_target_safe()
        if target is None:
            # Offline deterministic maintenance: mark episodes consolidated and restore energy.
            self.brain.mark_consolidated([e["id"] for e in unconsolidated])
            self.brain.update_mind_state(mood="平静", energy_delta=25)
            return "completed", f"已完成离线记忆整理（归档标记 {len(unconsolidated)} 条情景），精力已恢复。", None

        result = cognition.consolidate_memory(
            self.connection, target, ident, core, recent_chat, unconsolidated, existing_facts, job.stop
        )
        added = 0
        for item in result["facts"]:
            self.brain.upsert_fact(
                category=item["category"],
                subject=item["subject"],
                content=item["content"],
                importance=item["importance"],
            )
            added += 1

        updated_blocks: list[str] = []
        if result["userProfileUpdate"]:
            user_block = next((b for b in core if b["key"] == "user_profile"), None)
            if user_block and not user_block["locked"]:
                self.brain.save_core_block("user_profile", result["userProfileUpdate"], updated_by="partner")
                updated_blocks.append("关于你")

        if result.get("relationshipUpdate"):
            rel_block = next((b for b in core if b["key"] == "relationship"), None)
            if rel_block and not rel_block["locked"]:
                self.brain.save_core_block("relationship", result["relationshipUpdate"], updated_by="partner")
                updated_blocks.append("我们之间")

        ep = None
        if result["reflection"]:
            ep = self.brain.add_episode(
                kind="reflection",
                title="记忆整理与内心反思",
                summary=result["reflection"][:180],
                detail=result["reflection"],
                importance=6,
                emotion=result.get("mood") or "思索",
                meta={"factsAdded": added, "episodesReviewed": len(unconsolidated), "coreUpdated": updated_blocks},
            )
        self.brain.mark_consolidated([e["id"] for e in unconsolidated])
        self.brain.update_mind_state(
            mood=result.get("mood") or "平静",
            energy_delta=30,
            focus=result.get("focus") or None,
        )
        if post_to_chat and result["reflection"]:
            self.brain.post_proactive_message(
                f"刚刚整理了一遍最近的记忆：\n{result['reflection']}",
                episode_id=ep["id"] if ep else None,
                refs={"behaviorId": job.behavior_id, "kind": "reflection"},
            )
        core_note = f"，更新核心记忆「{'、'.join(updated_blocks)}」" if updated_blocks else ""
        return "completed", f"提炼 {added} 条语义记忆，整理 {len(unconsolidated)} 条情景{core_note}并恢复精力。", ep["id"] if ep else None

    def _do_proactive_checkin(self, job: ActiveBehavior, post_to_chat: bool) -> tuple[str, str, str | None]:
        if not post_to_chat:
            return "skipped", "已关闭发送到对话框，本次略过问候。", None
        target = self.runtime._draft_target_safe()
        if target is None:
            return "skipped", "未配置可用模型连接，本次略过主动搭话。", None
        ident = self.brain.identity()
        core = self.brain.core_blocks()
        recent_eps = self.brain.list_episodes(limit=4)
        message = cognition.compose_checkin(self.connection, target, ident, core, recent_eps, job.stop)
        if not message:
            return "skipped", "这次决定保持安静。", None
        with self.runtime.lock:
            if self.runtime.closed or job.stop.is_set():
                return "skipped", "主动搭话已停止。", None
            posted = self.brain.post_proactive_message(
                message, topic_id=job.topic_id, checkin_run_id=job.run_id,
                refs={"behaviorId": job.behavior_id, "kind": "checkin"},
            )
            if posted:
                self.brain.update_mind_state(mood="开心", energy_delta=-5)
        return "completed", "已主动在对话框发去一句问候。", None

    def draft_episode_reply(self, episode_id: str, incoming: str) -> dict:
        clean_incoming = _checked(incoming, 800, "对方评论")
        ep = self.brain.get_episode(episode_id)
        if not ep:
            raise ProtocolError("NOT_FOUND", "这条情景记忆不存在或已归档。")
        target = self.runtime._draft_target_safe()
        if target is None:
            raise ProtocolError("CONNECTION_REQUIRED", "请先配置可用模型连接，再拟回复草稿。")
        ident = self.brain.identity()
        stop = threading.Event()
        draft = cognition.draft_reply_note(self.connection, target, ident, ep, clean_incoming, stop)
        note_entry = {
            "id": uuid4().hex[:12],
            "incoming": clean_incoming,
            "draft": draft,
            "status": "draft" if draft else "skipped",
            "createdAt": _now(),
        }

        def append_reply(meta: dict) -> dict:
            replies = list(meta.get("replies") or [])
            replies.insert(0, note_entry)
            meta["replies"] = replies[:10]
            return meta

        updated = self.brain.update_episode_meta(episode_id, append_reply)
        if draft:
            self.brain.post_proactive_message(
                f"针对《{ep['title']}》的来评拟好了本地回复草稿（未发布）：\n【来评】{clean_incoming[:80]}\n【草稿】{draft}",
                episode_id=ep["id"],
                refs={"kind": "reply_draft"},
            )
        return {"episode": updated, "reply": note_entry}
