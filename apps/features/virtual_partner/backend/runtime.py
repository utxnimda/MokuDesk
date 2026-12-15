"""Unified async runtime for streaming chat turns and autonomous partner behaviors."""
from __future__ import annotations

from dataclasses import dataclass, field
import random
import threading
from uuid import uuid4

from opendesk_worker.protocol import ProtocolError

from . import bilibili, cognition, compliance
from .acfun_account import (
    AcfunAccount,
    AcfunAccountError,
    _is_generic_acfun_cover,
    fetch_acfun_cover_data_url,
    fetch_acfun_page_cover_url,
    open_canonical_acfun_url,
    parse_acfun_target,
)
from .bilibili_account import BilibiliAccount, BilibiliAccountError, open_canonical_bili_url, parse_article_id
from .bilibili_media import BilibiliMediaProxy
from .memory import PartnerBrain, default_evaluation
from .provider import ProviderError
from .records import StoreError, _checked, _now, _tokens, contains_keyword


@dataclass
class ActiveReply:
    id: str
    topic_id: str
    stop: threading.Event = field(default_factory=threading.Event)
    text: str = ""
    status: str = "running"
    error: str = ""
    refs: dict = field(default_factory=dict)
    thread: threading.Thread | None = None

    def view(self) -> dict:
        return {
            "id": self.id,
            "topicId": self.topic_id,
            "status": self.status,
            "text": self.text,
            "error": self.error,
            "refs": self.refs,
        }


@dataclass
class ActiveBehavior:
    behavior_id: str
    run_id: str
    trigger_source: str
    topic_id: str | None = None
    # Independent from caller-supplied request IDs. The same ID follows a run to its final log.
    log_id: str = field(default_factory=lambda: uuid4().hex)
    stop: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    started_at: int = field(default_factory=_now)
    stage_index: int = 0
    stages: list[str] = field(default_factory=list)
    current_action: str = "准备开始…"
    item_kind: str = ""
    item_title: str = ""
    item_author: str = ""
    duration_text: str = ""
    feed_source: str = ""
    events: list[dict] = field(default_factory=list)

    def note(self, stage_index: int, action: str, **meta) -> None:
        self.stage_index = stage_index
        self.current_action = action
        for key, attr in (
            ("item_kind", "item_kind"),
            ("item_title", "item_title"),
            ("item_author", "item_author"),
            ("duration_text", "duration_text"),
            ("feed_source", "feed_source"),
        ):
            if key in meta and meta[key] is not None:
                setattr(self, attr, str(meta[key]))
        self.events.append({"at": _now(), "stage": stage_index, "label": action})
        if len(self.events) > 20:
            self.events = self.events[-20:]

    def view(self) -> dict:
        return {
            "runId": self.run_id,
            "logId": self.log_id,
            "behaviorId": self.behavior_id,
            "startedAt": self.started_at,
            "elapsedMs": max(0, _now() - self.started_at),
            "stageIndex": self.stage_index,
            "stages": list(self.stages),
            "currentAction": self.current_action,
            "itemKind": self.item_kind,
            "itemTitle": self.item_title,
            "itemAuthor": self.item_author,
            "durationText": self.duration_text,
            "feedSource": self.feed_source,
            "events": list(self.events),
        }


@dataclass
class ModelLookup:
    id: str = field(default_factory=lambda: uuid4().hex)
    stop: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    result: dict = field(default_factory=lambda: {"status": "loading"})


def _pick_bilibili_candidate(
    candidates: list[dict],
    interests: list[str],
    personality: str,
    *,
    allow_unmatched: bool = False,
    source_label: str = "公开热门",
) -> tuple[dict, str] | None:
    persona_words = {k for k, w in _tokens(personality).items() if w >= 3 and not k.startswith("#")}
    ranked = []
    for video in candidates:
        haystack = " ".join((video["title"], video.get("description", ""), video.get("author", "")))
        matches = [term for term in interests if contains_keyword(term, haystack)]
        if interests and not matches and not allow_unmatched:
            continue
        affinity = sorted(persona_words & _tokens(haystack).keys())
        if matches:
            reason = f"{source_label} · 匹配兴趣：" + "、".join(matches)
        elif affinity:
            reason = f"{source_label} · 与设定「{affinity[0]}」呼应"
        else:
            reason = f"从{source_label}挑了一条未读内容"
        ranked.append(((len(matches), len(affinity)), video, reason))
    if not ranked:
        return None
    _, chosen, reason = max(ranked, key=lambda row: row[0])
    return chosen, reason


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

    def _chat_busy(self) -> bool:
        return bool(self.active_reply and self.active_reply.status in ("running", "cancelling"))

    def _behavior_busy(self) -> bool:
        return bool(self.active_behavior and self.active_behavior.thread and self.active_behavior.thread.is_alive())

    def require_idle_chat(self) -> None:
        if self._chat_busy():
            raise ProtocolError("PARTNER_BUSY", "伙伴正在回复，请等待完成或先停止。")

    def require_chat_connection(self) -> None:
        config = self.connection.public()
        if config.get("source") == "shared" and not config.get("ready"):
            raise ProtocolError("CONNECTION_REQUIRED", config.get("sourceError") or "请在 MokuDesk 设置的「通用 AI」中配置可用连接。")
        if config.get("source") != "shared" and (not config.get("model") or not config.get("hasKey")):
            raise ProtocolError("CONNECTION_REQUIRED", "请先在「设定与连接」中配置可用模型连接。")

    # ---------- Chat Execution ----------

    def start_chat(self, topic_id: str, text: str, request_id: str, *, focus_episode_id: str | None = None,
                   select_topic: bool = True) -> dict:
        with self.lock:
            if self.closed:
                raise ProtocolError("PARTNER_CLOSED", "页签正在关闭。")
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
            self.active_reply = active
            active.thread = threading.Thread(target=self._run_chat, args=(active,), daemon=True)
            active.thread.start()
            return {"id": active.id, "status": "running"}

    def _run_chat(self, active: ActiveReply) -> None:
        def on_delta(chunk: str):
            with self.lock:
                if not self.closed and not active.stop.is_set():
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
        with self.lock:
            if self.closed:
                return
            if active.stop.is_set():
                status, full_text, error = "cancelled", "", ""
            active.status, active.text, active.error, active.refs = status, full_text, error, refs
            try:
                self.brain.finish_reply(active.id, status, error or full_text, refs=refs)
            except StoreError:
                active.status, active.error = "failed", "本轮回复未能写入本地存储。"
        if status == "completed" and not self.closed:
            self._maybe_trigger_auto_consolidation()

    def poll_reply(self, reply_id: str) -> dict:
        with self.lock:
            if self.active_reply and self.active_reply.id == reply_id:
                return self.active_reply.view()
            row = self.brain._db.execute("SELECT * FROM messages WHERE id=?", (reply_id,)).fetchone()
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
        with self.lock:
            if self.active_reply and self.active_reply.id == reply_id and self.active_reply.status == "running":
                self.active_reply.status = "cancelling"
                self.active_reply.stop.set()
            return self.poll_reply(reply_id)

    # ---------- Autonomous Behaviors ----------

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
        with self.lock:
            if self.closed:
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
                active = self.active_behavior
                if active and active.behavior_id == behavior_id and active.run_id == request_id:
                    return {"startedId": request_id, "status": "running", "message": "正在准备这次问候。", "behaviors": state}
            if self._behavior_busy():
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
        with self.lock:
            job = self.active_behavior
            if job is None or not (job.thread and job.thread.is_alive()):
                return None
            return job.view()

    def tick_behaviors(self, *, desktop: bool = False) -> dict:
        with self.lock:
            started_id = None
            started_behavior = None
            owns_clock = desktop == self.desktop_enabled and not (desktop and self.desktop_paused)
            if owns_clock and not self.closed and not self._chat_busy() and not self._behavior_busy():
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
        self.active_behavior = job
        job.thread = threading.Thread(
            target=self._execute_behavior,
            args=(job, post_to_chat, target_ref, target_kind),
            daemon=True,
        )
        job.thread.start()

    def _execute_behavior(self, job: ActiveBehavior, post_to_chat: bool, target_ref: str | None, target_kind: str | None) -> None:
        status, message, episode_id = "failed", "执行未完成。", None
        try:
            if job.behavior_id == "bilibili_explore":
                status, message, episode_id = self._do_bilibili_explore(job, post_to_chat, target_ref, target_kind)
            elif job.behavior_id == "bilibili_inbox":
                status, message, episode_id = self._do_bilibili_inbox(job, post_to_chat)
            elif job.behavior_id == "acfun_explore":
                status, message, episode_id = self._do_acfun_explore(job, post_to_chat, target_ref, target_kind)
            elif job.behavior_id == "bilibili_followup":
                status, message, episode_id = self._do_bilibili_followup(job, post_to_chat)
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
            with self.lock:
                if not self.closed:
                    self.brain.record_behavior_result(
                        job.behavior_id, job.trigger_source, status, message, episode_id=episode_id, log_id=job.log_id
                    )
                if self.active_behavior is job:
                    self.active_behavior = None
                if (not self.closed and status == "completed"
                        and job.behavior_id in ("bilibili_explore", "bilibili_inbox", "acfun_explore", "bilibili_followup")):
                    should_auto_consolidate = True
            if should_auto_consolidate:
                self._maybe_trigger_auto_consolidation()

    def _maybe_trigger_auto_consolidation(self, *, min_unconsolidated: int = 5, cooldown_ms: int = 10 * 60 * 1000) -> bool:
        """Automatically run silent memory consolidation once enough new episodes accumulate so Core Memory evolves."""
        with self.lock:
            # Desktop mode must respect the configured schedule/quiet hours even for consolidation.
            if self.desktop_enabled or self.closed or self._behavior_busy() or self._chat_busy():
                return False
            now = _now()
            if self._last_auto_consolidate_ms and (now - self._last_auto_consolidate_ms) < cooldown_ms:
                return False
            if self._draft_target_safe() is None:
                return False
            pending = self.brain.unconsolidated_episodes(min_unconsolidated)
            if len(pending) < min_unconsolidated:
                return False
            self._last_auto_consolidate_ms = now
            self._launch_behavior(
                "memory_consolidate",
                f"auto-mem-{uuid4().hex[:10]}",
                "auto",
                post_to_chat=False,
            )
            return True

    def _draft_target_safe(self):
        try:
            return self.connection.draft_target()
        except (ProviderError, OSError):
            return None

    def _discover_recommended_safe(self) -> list[dict]:
        if self.bili_account is None:
            return []
        try:
            return self.bili_account.discover_recommended_videos(ps=15)
        except BilibiliAccountError:
            return []

    def _discover_articles_safe(self) -> list[dict]:
        if self.bili_account is None:
            return []
        try:
            return self.bili_account.discover_articles(ps=12)
        except BilibiliAccountError:
            return []

    def _pick_unseen_bilibili(
        self, interests: list[str], personality: str, *, job: ActiveBehavior | None = None
    ) -> tuple[dict, str] | None:
        """Discover an unwatched video (popular/recommended) or column article (cv)."""
        popular_unseen: list[dict] = []
        rec_unseen: list[dict] = []
        art_unseen: list[dict] = []
        has_acct = self.bili_account is not None
        # Mix popular, homepage recommendations, and column articles (~25% article chance when available).
        roll = random.random() if has_acct else 0.0

        def load_popular():
            nonlocal popular_unseen
            if job:
                job.note(0, "正在查看 B 站热门列表…", feed_source="B 站热门")
            try:
                popular_unseen = [
                    {**c, "contentType": "video"}
                    for c in bilibili.discover_videos()
                    if not self.brain.is_ref_seen(c["bvid"])
                ]
            except bilibili.BilibiliError:
                popular_unseen = []
            return popular_unseen

        def load_recommended():
            nonlocal rec_unseen
            if job:
                job.note(0, "正在查看 B 站首页推荐流…", feed_source="B 站首页推荐")
            rec_unseen = [
                {**c, "contentType": "video"}
                for c in self._discover_recommended_safe()
                if not self.brain.is_ref_seen(c["bvid"])
            ]
            return rec_unseen

        def load_articles():
            nonlocal art_unseen
            if job:
                job.note(0, "正在浏览 B 站专栏文章推荐…", feed_source="B 站专栏推荐")
            art_unseen = [
                c for c in self._discover_articles_safe()
                if not self.brain.is_ref_seen(c["ref"])
            ]
            return art_unseen

        if has_acct and roll < 0.25:
            order = [("article", "B 站专栏推荐", load_articles), ("recommended", "B 站首页推荐", load_recommended), ("popular", "B 站热门", load_popular)]
        elif has_acct and roll < 0.65:
            order = [("recommended", "B 站首页推荐", load_recommended), ("popular", "B 站热门", load_popular), ("article", "B 站专栏推荐", load_articles)]
        else:
            order = [("popular", "B 站热门", load_popular), ("recommended", "B 站首页推荐", load_recommended), ("article", "B 站专栏推荐", load_articles)]

        for _, label, loader in order:
            items = loader()
            if not items:
                continue
            picked = _pick_bilibili_candidate(items, interests, personality, allow_unmatched=False, source_label=label)
            if picked is not None:
                return picked[0], picked[1]

        if rec_unseen:
            picked = _pick_bilibili_candidate(
                rec_unseen, interests, personality, allow_unmatched=True, source_label="热门无匹配 · 转到 B 站推荐"
            )
            if picked is not None:
                return picked[0], picked[1]
        if art_unseen:
            picked = _pick_bilibili_candidate(
                art_unseen, interests, personality, allow_unmatched=True, source_label="转到 B 站专栏推荐"
            )
            if picked is not None:
                return picked[0], picked[1]
        if popular_unseen and not interests:
            picked = _pick_bilibili_candidate(
                popular_unseen, interests, personality, allow_unmatched=True, source_label="B 站热门"
            )
            if picked is not None:
                return picked[0], picked[1]
        return None

    def _apply_bili_auto_actions(
        self,
        item: dict,
        ident: dict,
        reflection: dict | None,
        evaluation: dict,
        target,
        stop: threading.Event,
        *,
        job: ActiveBehavior | None = None,
    ) -> tuple[dict, int | None]:
        is_article = item.get("contentType") == "article"
        bvid = None if is_article else item.get("bvid")
        aid: int | None = item.get("cvid") if is_article else item.get("aid")
        reply_type = 12 if is_article else 1
        remote: dict = {"liked": False, "favorited": False, "comments": [], "blocked": []}
        if self.bili_account is None:
            return remote, aid
        try:
            policy = self.bili_account.auto_policy()
        except BilibiliAccountError:
            return remote, aid
        if not policy.get("loggedIn"):
            return remote, aid
        score = evaluation.get("partnerScore")
        min_score = int(policy.get("minScore", 4))
        high_score = type(score) is int and score >= min_score
        errors: list[str] = []

        if policy.get("autoLike") and (high_score or evaluation.get("partnerLikeIntent")):
            if job:
                job.note(3, "正在向 B 站提交点赞并回查确认…")
            try:
                like_res = self.bili_account.like_article(aid, liked=True) if (is_article and aid) else self.bili_account.like_video(bvid, liked=True)
                remote["liked"] = like_res["liked"]
                remote["likeVerified"] = like_res.get("verified")
                remote["likedAt"] = _now()
                if like_res.get("verified") is False:
                    errors.append("点赞请求已发，但回查状态未确认生效")
            except BilibiliAccountError as exc:
                errors.append(f"点赞失败：{exc}")

        if policy.get("autoFav") and high_score:
            if job:
                fname = policy.get("favFolderName") or "默认收藏夹"
                job.note(3, f"正在收藏至「{fname}」并回查确认…")
            try:
                if is_article and aid:
                    fav = self.bili_account.favorite_article(aid, favorited=True)
                else:
                    fav_id = policy.get("defaultFavId")
                    if policy.get("favFolderName") and not fav_id:
                        acct = self.bili_account.ensure_fav_folder(policy["favFolderName"])
                        fav_id = acct.get("defaultFavId")
                    fav = self.bili_account.favorite_video(bvid, aid=aid, media_id=fav_id, favorited=True)
                    aid = fav.get("aid") or aid
                remote["favorited"] = fav["favorited"]
                remote["favVerified"] = fav.get("verified")
                remote["favMediaId"] = fav.get("mediaId")
                remote["favFolderTitle"] = fav.get("folderTitle") or policy.get("favFolderName") or "默认收藏夹"
                remote["favoritedAt"] = _now()
                if fav.get("verified") is False:
                    errors.append("收藏请求已发，但回查状态未确认生效")
            except BilibiliAccountError as exc:
                errors.append(f"收藏失败：{exc}")

        draft_text = ((reflection or {}).get("draft") or "").strip()
        if policy.get("autoComment") and high_score and draft_text:
            ok_out, block_reason = compliance.check_outgoing_text(draft_text)
            if not ok_out:
                remote["blocked"].append({"kind": "comment", "reason": block_reason})
            else:
                if job:
                    job.note(3, "正在发表主评论并向站方回查可见性…")
                try:
                    posted = self.bili_account.post_comment(bvid, draft_text, aid=aid, reply_type=reply_type)
                    aid = posted.get("aid") or aid
                    remote["comments"].append({
                        "rpid": posted.get("rpid"),
                        "root": posted.get("root"),
                        "replyType": reply_type,
                        "text": posted["message"],
                        "replyToAuthor": "",
                        "isReply": False,
                        "verification": posted.get("verification"),
                        "createdAt": _now(),
                    })
                except BilibiliAccountError as exc:
                    errors.append(f"评论失败：{exc}")

        if policy.get("autoReply") and target is not None and not stop.is_set():
            quota = max(1, min(3, int(policy.get("replyQuota", 2))))
            if job:
                job.note(3, "正在翻看热评区并筛查安全可回复的楼层…")
            try:
                listed = self.bili_account.list_comments(bvid, aid=aid, reply_type=reply_type, limit=8)
                aid = listed.get("aid") or aid
                safe_comments = []
                for hc in listed.get("comments") or []:
                    ok_in, why = compliance.check_incoming_message(hc["message"])
                    if ok_in:
                        safe_comments.append(hc)
                    else:
                        remote["blocked"].append({"kind": "hot_reply", "author": hc["author"], "reason": why})
                if safe_comments:
                    drafts = cognition.choose_and_draft_replies(
                        self.connection, target, ident, item["title"], item.get("description", ""), safe_comments, quota, stop
                    )
                    for idx_r, reply_item in enumerate(drafts):
                        if stop.is_set():
                            break
                        if idx_r > 0:
                            stop.wait(2.8)
                            if stop.is_set():
                                break
                        ok_out, why = compliance.check_outgoing_text(reply_item["message"], incoming=reply_item["incoming"])
                        if not ok_out:
                            remote["blocked"].append({"kind": "hot_reply", "author": reply_item["author"], "reason": why})
                            continue
                        if job:
                            job.note(3, f"正在回复热评 @{reply_item['author']} 并回查可见性…")
                        try:
                            posted = self.bili_account.post_comment(
                                bvid,
                                reply_item["message"],
                                aid=aid,
                                reply_type=reply_type,
                                root=reply_item["root"],
                                parent=reply_item["rpid"],
                                incoming_text=reply_item["incoming"],
                            )
                            aid = posted.get("aid") or aid
                            remote["comments"].append({
                                "rpid": posted.get("rpid"),
                                "root": posted.get("root"),
                                "replyType": reply_type,
                                "text": posted["message"],
                                "replyToAuthor": reply_item["author"],
                                "isReply": True,
                                "verification": posted.get("verification"),
                                "createdAt": _now(),
                            })
                        except BilibiliAccountError as exc:
                            errors.append(f"回复 @{reply_item['author']} 失败：{exc}")
                            if exc.code in ("BILIBILI_RISK", "BILIBILI_CAPTCHA", "BILIBILI_AUTH"):
                                break
            except (BilibiliAccountError, ProviderError, StoreError) as exc:
                errors.append(f"自动回复热评失败：{exc}")

        if job:
            job.note(4, "站方核验完成，正在整理为单稿件小册子…")
        if errors:
            remote["lastError"] = "；".join(errors)
        return remote, aid

    def _load_bili_item(self, ref: str, kind: str, fallback: dict | None = None) -> dict:
        if kind == "article":
            cvid = parse_article_id(ref)
            if cvid is None or self.bili_account is None:
                raise BilibiliAccountError("INVALID_TARGET", "无效的专栏文章编号。")
            return self.bili_account.read_article(cvid, fallback=fallback)
        # Video: read anonymous public detail first (preserves test_bilibili patches), enrich aid/duration when available.
        try:
            base = bilibili.read_video(ref)
        except bilibili.BilibiliError as exc:
            if exc.code == "BILIBILI_LIMIT" and fallback and fallback.get("title"):
                base = {
                    "bvid": fallback["bvid"],
                    "title": fallback["title"],
                    "author": fallback.get("author", "B 站 UP 主"),
                    "description": fallback.get("description", ""),
                }
            else:
                raise
        item = {
            "contentType": "video",
            "bvid": base["bvid"],
            "aid": None,
            "title": base["title"],
            "author": base["author"],
            "description": base["description"],
            "duration": 0,
            "durationText": "",
            "coverDataUrl": "",
        }
        if self.bili_account is not None:
            try:
                rich = self.bili_account.read_video_info(base["bvid"])
                item["views"] = rich.get("views")
                if rich.get("aid"):
                    item["aid"] = rich["aid"]
                if rich.get("duration"):
                    item["duration"] = rich["duration"]
                    item["durationText"] = rich["durationText"]
                if rich.get("coverDataUrl"):
                    item["coverDataUrl"] = rich["coverDataUrl"]
            except BilibiliAccountError:
                pass
        return item

    def _do_bilibili_explore(
        self, job: ActiveBehavior, post_to_chat: bool, target_ref: str | None, target_kind: str | None
    ) -> tuple[str, str, str | None]:
        ident = self.brain.identity()
        picked_stub = None
        if target_ref:
            ref = target_ref
            kind = target_kind or ("article" if parse_article_id(target_ref) is not None else "video")
            reason = "用户指定的 B 站专栏" if kind == "article" else "用户指定的 B 站视频"
        else:
            picked = self._pick_unseen_bilibili(ident["interests"], ident["personality"], job=job)
            if picked is None:
                return "skipped", "B 站热门、推荐与专栏暂时没有新的未读内容。", None
            picked_stub, reason = picked
            kind = picked_stub.get("contentType", "video")
            ref = picked_stub["ref"] if kind == "article" else picked_stub["bvid"]

        item = self._load_bili_item(ref, kind, fallback=picked_stub)
        if job.stop.is_set():
            return "interrupted", "任务已中止。", None

        unit_label = "专栏文章" if item["contentType"] == "article" else "视频"
        dur_suffix = f" · {item['durationText']}" if item.get("durationText") else ""
        job.note(
            1,
            f"正在浏览{unit_label}《{item['title']}》（{item['author']}{dur_suffix}）",
            item_kind=item["contentType"],
            item_title=item["title"],
            item_author=item["author"],
            duration_text=item.get("durationText", ""),
            feed_source=reason,
        )

        target = self._draft_target_safe()
        reflection = None
        if target is not None and (item.get("description") or item.get("title")):
            job.note(2, f"正在评估《{item['title']}》并构思分享与合规评论草稿…")
            try:
                reflection = cognition.reflect_bilibili(self.connection, target, ident, item, job.stop)
            except (ProviderError, StoreError):
                reflection = None

        evaluation = default_evaluation()
        if reflection and reflection.get("evaluation"):
            evaluation.update(reflection["evaluation"])
            evaluation["updatedAt"] = _now()

        remote_actions, aid = self._apply_bili_auto_actions(item, ident, reflection, evaluation, target, job.stop, job=job)

        is_article = item["contentType"] == "article"
        source_ref = item["ref"] if is_article else item["bvid"]
        source_url = (
            f"https://www.bilibili.com/read/cv{item['cvid']}"
            if is_article
            else f"https://www.bilibili.com/video/{item['bvid']}/"
        )
        outing_trace = {
            "startedAt": job.started_at,
            "finishedAt": _now(),
            "elapsedMs": max(0, _now() - job.started_at),
            "feedSource": reason,
            "events": list(job.events),
        }
        meta = {
            "contentType": item["contentType"],
            "bvid": None if is_article else item["bvid"],
            "cvid": item.get("cvid") if is_article else None,
            "aid": aid,
            "durationText": item.get("durationText", ""),
            "views": item.get("views"),
            "coverDataUrl": item.get("coverDataUrl", ""),
            "author": item["author"],
            "reason": reason,
            "draft": (reflection or {}).get("draft", ""),
            "evaluation": evaluation,
            "remoteActions": remote_actions,
            "outingTrace": outing_trace,
            "replies": [],
        }
        summary = (reflection or {}).get("share") or f"{reason} · {item['author']}"
        ep = self.brain.add_episode(
            kind="bilibili",
            title=item["title"],
            summary=summary,
            detail=item.get("description", ""),
            importance=7 if evaluation.get("partnerLikeIntent") else 6,
            emotion=(reflection or {}).get("mood") or "好奇",
            source_url=source_url,
            source_ref=source_ref,
            meta=meta,
        )
        if reflection and reflection.get("goal"):
            goal = reflection["goal"]
            self.brain.upsert_fact(
                category="goal",
                subject=goal["subject"],
                content=goal["content"],
                importance=7,
                source_episode_id=ep["id"],
            )
            self.brain.update_mind_state(mood=reflection.get("mood") or "好奇", energy_delta=-5, focus=goal["subject"])
        else:
            self.brain.update_mind_state(mood=(reflection or {}).get("mood") or "好奇", energy_delta=-4)

        if post_to_chat:
            share_body = cognition.format_bilibili_share(item, reflection, kind="bilibili", remote_actions=remote_actions)
            self.brain.post_proactive_message(
                share_body,
                episode_id=ep["id"],
                refs={"behaviorId": job.behavior_id, "kind": "bilibili"},
            )
        return "completed", f"浏览了{unit_label}《{item['title']}》（{reason}）" + (f"评 {evaluation['partnerScore']}/5" if evaluation.get("partnerScore") else ""), ep["id"]

    def _do_bilibili_inbox(self, job: ActiveBehavior, post_to_chat: bool) -> tuple[str, str, str | None]:
        """Check Bilibili 'reply me' and '@ me' inbox, enforce multi-layer anti-ban compliance guard, and safely reply."""
        if self.bili_account is None:
            return "skipped", "未启用 B 站账号模块。", None
        policy = self.bili_account.auto_policy()
        if not policy.get("loggedIn"):
            return "skipped", "请先在「设定与连接 → B 站账号」扫码或绑定 Cookie 后再检查回复与 @。", None
        target = self._draft_target_safe()
        if target is None:
            return "skipped", "未配置可用模型连接，无法评估并拟定安全回复。", None

        job.note(0, "正在检查 B 站收件箱的「回复我的」与「@ 我的」…", feed_source="B 站消息收件箱")
        inbox_items = self.bili_account.fetch_inbox(limit=12)
        unhandled = [it for it in inbox_items if not self.brain.is_ref_seen("inbox:" + it["inboxId"])]
        if not unhandled:
            return "skipped", "B 站收件箱里暂时没有新的未处理评论回复或 @。", None

        ident = self.brain.identity()
        quota = max(1, min(3, int(policy.get("replyQuota", 2))))
        replied_list: list[dict] = []
        drafted_list: list[dict] = []
        blocked_list: list[dict] = []
        errors: list[str] = []

        for item in unhandled[:6]:
            if job.stop.is_set() or (len(replied_list) + len(drafted_list)) >= quota:
                break
            tag = "回复" if item["kind"] == "reply" else "@"
            job.note(
                1,
                f"正在合规筛查来自 @{item['author']} 的{tag}…",
                item_kind="inbox",
                item_title=item["title"],
                item_author=item["author"],
            )
            # Layer 1: deterministic input compliance / anti-prompt-injection check
            ok_in, in_reason = compliance.check_incoming_message(item["message"])
            if not ok_in:
                blocked_list.append({"author": item["author"], "kind": tag, "incoming": item["message"][:80], "reason": in_reason})
                self.brain.mark_ref_handled("inbox:" + item["inboxId"])
                continue

            # Layer 2: model-level safety evaluation + safe reply drafting
            job.note(2, f"正在为 @{item['author']} 的{tag}评估合规性并拟回复…")
            try:
                verdict = cognition.evaluate_and_reply_inbox(self.connection, target, ident, item, job.stop)
            except (ProviderError, StoreError) as exc:
                errors.append(f"模型评估失败：{exc}")
                continue
            if not verdict["safe"] or not verdict["reply"]:
                blocked_list.append({"author": item["author"], "kind": tag, "incoming": item["message"][:80], "reason": verdict["reason"]})
                self.brain.mark_ref_handled("inbox:" + item["inboxId"])
                continue

            # Layer 3: deterministic output hard gate (anti-ban / anti-echo / anti-link)
            ok_out, out_reason = compliance.check_outgoing_text(verdict["reply"], incoming=item["message"])
            if not ok_out:
                blocked_list.append({"author": item["author"], "kind": tag, "incoming": item["message"][:80], "reason": out_reason})
                self.brain.mark_ref_handled("inbox:" + item["inboxId"])
                continue

            if policy.get("autoInboxReply"):
                job.note(3, f"正在回复 @{item['author']} 并向 B 站回查确认可见性…")
                try:
                    posted = self.bili_account.post_comment(
                        None,
                        verdict["reply"],
                        aid=item["oid"],
                        reply_type=item["businessId"],
                        root=item["root"],
                        parent=item["rpid"],
                        incoming_text=item["message"],
                    )
                    replied_list.append({
                        "rpid": posted.get("rpid"),
                        "root": posted.get("root"),
                        "replyType": item["businessId"],
                        "text": posted["message"],
                        "replyToAuthor": item["author"],
                        "incoming": item["message"][:120],
                        "sourceTitle": item["title"],
                        "isReply": True,
                        "verification": posted.get("verification"),
                        "createdAt": _now(),
                    })
                    self.brain.mark_ref_handled("inbox:" + item["inboxId"])
                except BilibiliAccountError as exc:
                    errors.append(f"回复 @{item['author']} 失败：{exc}")
                    if exc.code in ("BILIBILI_RISK", "BILIBILI_CAPTCHA", "BILIBILI_AUTH"):
                        break
            else:
                drafted_list.append({
                    "id": uuid4().hex[:12],
                    "incoming": f"[{tag}] @{item['author']}（{item['title']}）：{item['message']}",
                    "draft": verdict["reply"],
                    "status": "draft",
                    "createdAt": _now(),
                })
                self.brain.mark_ref_handled("inbox:" + item["inboxId"])

        outing_trace = {
            "startedAt": job.started_at,
            "finishedAt": _now(),
            "elapsedMs": max(0, _now() - job.started_at),
            "feedSource": "B 站消息收件箱（回复与 @）",
            "events": list(job.events),
        }
        summary_bits = []
        if replied_list:
            pub_cnt = sum(1 for r in replied_list if (r.get("verification") or {}).get("status") == "public")
            summary_bits.append(f"安全回复了 {len(replied_list)} 条（{pub_cnt} 条已核实公开）")
        if drafted_list:
            summary_bits.append(f"拟好了 {len(drafted_list)} 条合规回复草稿（未自动发送）")
        if blocked_list:
            summary_bits.append(f"合规守卫拦截了 {len(blocked_list)} 条高风险或疑似诱导消息")
        if errors:
            summary_bits.append("部分回复失败：" + "；".join(errors))
        if not summary_bits:
            return "skipped", "收件箱消息暂无需要回复的内容。", None

        title = f"B 站消息回复小册（{len(replied_list) + len(drafted_list)} 处理 · {len(blocked_list)} 拦截）"
        summary = "；".join(summary_bits) + "。"
        ep = self.brain.add_episode(
            kind="bilibili",
            title=title,
            summary=summary,
            detail="\n".join(
                [f"已回复 @{r['replyToAuthor']}：{r['text']}" for r in replied_list]
                + [f"草稿 {d['incoming']} -> {d['draft']}" for d in drafted_list]
                + [f"已拦截 @{b['author']}：{b['reason']}" for b in blocked_list]
            ),
            importance=6,
            emotion="平静",
            meta={
                "contentType": "inbox",
                "reason": "B 站收件箱（回复与 @）",
                "remoteActions": {
                    "liked": False,
                    "favorited": False,
                    "comments": replied_list,
                    "blocked": blocked_list,
                    "lastError": "；".join(errors) if errors else "",
                },
                "outingTrace": outing_trace,
                "replies": drafted_list,
            },
        )
        if post_to_chat:
            self.brain.post_proactive_message(
                f"刚巡检完 B 站收件箱的回复和 @：{summary}\n详细记录和合规拦截明细折在下面小册子里了。",
                episode_id=ep["id"],
                refs={"behaviorId": job.behavior_id, "kind": "bilibili"},
            )
        return "completed", summary, ep["id"]

    def _do_acfun_explore(
        self, job: ActiveBehavior, post_to_chat: bool, target_ref: str | None, target_kind: str | None
    ) -> tuple[str, str, str | None]:
        if self.acfun_account is None:
            return "skipped", "未启用 AcFun 模块。", None
        ident = self.brain.identity()
        picked_item = None
        reason = "AcFun 探索"
        if target_ref:
            parsed = parse_acfun_target(target_ref)
            if parsed is None:
                return "failed", "无效的 AcFun 稿件编号。", None
            kind_t, ac_num = parsed
            kind_t = target_kind or kind_t
            picked_item = {
                "platform": "acfun",
                "contentType": kind_t,
                "acId": ac_num,
                "ref": f"ac{ac_num}",
                "title": f"AcFun 稿件 ac{ac_num}",
                "author": "AcFun UP 主",
                "description": "",
                "durationText": "文章区" if kind_t == "article" else "",
                "coverUrl": "",
            }
            reason = "用户指定的 AcFun 稿件"
        else:
            prefer_article = random.random() < 0.30
            loaders = (
                [("AcFun 文章区", lambda: self.acfun_account.discover_articles(limit=12)), ("AcFun 热门视频榜", lambda: self.acfun_account.discover_videos(limit=15))]
                if prefer_article
                else [("AcFun 热门视频榜", lambda: self.acfun_account.discover_videos(limit=15)), ("AcFun 文章区", lambda: self.acfun_account.discover_articles(limit=12))]
            )
            fallback_pool: list[tuple[dict, str]] = []
            for label, loader in loaders:
                job.note(0, f"正在浏览{label}寻找未读稿件…", feed_source=label)
                try:
                    cands = [c for c in loader() if not self.brain.is_ref_seen(c["ref"])]
                except AcfunAccountError:
                    cands = []
                if not cands:
                    continue
                hit = _pick_bilibili_candidate(cands, ident["interests"], ident["personality"], allow_unmatched=False, source_label=label)
                if hit is not None:
                    picked_item, reason = hit
                    break
                any_hit = _pick_bilibili_candidate(cands, ident["interests"], ident["personality"], allow_unmatched=True, source_label=label)
                if any_hit is not None:
                    fallback_pool.append(any_hit)
            if picked_item is None and fallback_pool:
                picked_item, reason = fallback_pool[0]
            if picked_item is None:
                return "skipped", "AcFun 热门视频与文章区暂时没有新的未读稿件。", None

        if job.stop.is_set():
            return "interrupted", "任务已中止。", None

        is_article = picked_item.get("contentType") == "article"
        ac_id = int(picked_item["acId"])
        unit = "文章" if is_article else "视频"
        dur_suffix = f" · {picked_item['durationText']}" if picked_item.get("durationText") else ""
        job.note(
            1,
            f"正在浏览 AcFun {unit}《{picked_item['title']}》（{picked_item['author']}{dur_suffix}）",
            item_kind=picked_item["contentType"],
            item_title=picked_item["title"],
            item_author=picked_item["author"],
            duration_text=picked_item.get("durationText", ""),
            feed_source=reason,
        )
        raw_cover_url = picked_item.get("coverUrl") or ""
        if not raw_cover_url or _is_generic_acfun_cover(raw_cover_url):
            page_cover = fetch_acfun_page_cover_url(ac_id, picked_item["contentType"])
            if page_cover:
                raw_cover_url = page_cover
        cover_data_url = fetch_acfun_cover_data_url(raw_cover_url) if raw_cover_url else ""

        target = self._draft_target_safe()
        reflection = None
        if target is not None:
            job.note(2, f"正在评估《{picked_item['title']}》并构思合规评论与动态草稿…")
            try:
                reflection = cognition.reflect_acfun(self.connection, target, ident, picked_item, job.stop)
            except (ProviderError, StoreError):
                reflection = None

        evaluation = default_evaluation()
        if reflection and reflection.get("evaluation"):
            evaluation.update(reflection["evaluation"])
            evaluation["updatedAt"] = _now()

        remote: dict = {"bananas": 0, "comments": [], "blocked": [], "momentPost": None}
        errors: list[str] = []
        policy = self.acfun_account.auto_policy()
        if policy.get("loggedIn"):
            score = evaluation.get("partnerScore")
            min_score = int(policy.get("minScore", 4))
            high_score = type(score) is int and score >= min_score
            res_type = 3 if is_article else 2

            if policy.get("autoBanana") and (high_score or evaluation.get("partnerLikeIntent")):
                qty = max(1, min(5, int(policy.get("bananaCount", 1))))
                job.note(3, f"正在向 AcFun 稿件 ac{ac_id} 送出 {qty} 根香蕉…")
                try:
                    b_res = self.acfun_account.throw_banana(ac_id, resource_type=res_type, count=qty)
                    remote["bananas"] = b_res["count"]
                    remote["bananaAt"] = _now()
                except AcfunAccountError as exc:
                    errors.append(f"送香蕉失败：{exc}")

            draft_text = ((reflection or {}).get("draft") or "").strip()
            if policy.get("autoComment") and high_score and draft_text:
                ok_out, why = compliance.check_outgoing_text(draft_text)
                if not ok_out:
                    remote["blocked"].append({"kind": "comment", "reason": why})
                else:
                    job.note(3, "正在 AcFun 评论区发表评论并回查可见性…")
                    try:
                        posted = self.acfun_account.post_comment(ac_id, draft_text, source_type=3)
                        remote["comments"].append({
                            "rpid": posted.get("commentId"),
                            "text": posted["message"],
                            "replyToAuthor": "",
                            "isReply": False,
                            "verification": posted.get("verification"),
                            "createdAt": _now(),
                        })
                    except AcfunAccountError as exc:
                        errors.append(f"评论失败：{exc}")

            if policy.get("autoReply") and target is not None and not job.stop.is_set():
                quota = max(1, min(3, int(policy.get("replyQuota", 2))))
                job.note(3, "正在翻看 AcFun 评论区并合规筛查热评楼层…")
                try:
                    listed = self.acfun_account.list_comments(ac_id, source_type=3, limit=8)
                    safe_rows = []
                    for row in listed.get("comments") or []:
                        ok_in, why = compliance.check_incoming_message(row["message"])
                        if ok_in:
                            safe_rows.append({"rpid": row["commentId"], "root": row["commentId"], "author": row["author"], "likes": row["likes"], "message": row["message"]})
                        else:
                            remote["blocked"].append({"kind": "reply", "author": row["author"], "reason": why})
                    if safe_rows:
                        drafts = cognition.choose_and_draft_replies(
                            self.connection, target, ident, picked_item["title"], picked_item.get("description", ""), safe_rows, quota, job.stop
                        )
                        for idx_r, rep in enumerate(drafts):
                            if job.stop.is_set():
                                break
                            if idx_r > 0:
                                job.stop.wait(2.5)
                                if job.stop.is_set():
                                    break
                            ok_out, why = compliance.check_outgoing_text(rep["message"], incoming=rep["incoming"])
                            if not ok_out:
                                remote["blocked"].append({"kind": "reply", "author": rep["author"], "reason": why})
                                continue
                            job.note(3, f"正在回复 AcFun 评论 @{rep['author']}…")
                            try:
                                posted = self.acfun_account.post_comment(
                                    ac_id, rep["message"], source_type=3, reply_to_comment_id=rep["rpid"], incoming_text=rep["incoming"]
                                )
                                remote["comments"].append({
                                    "rpid": posted.get("commentId"),
                                    "text": posted["message"],
                                    "replyToAuthor": rep["author"],
                                    "isReply": True,
                                    "verification": posted.get("verification"),
                                    "createdAt": _now(),
                                })
                            except AcfunAccountError as exc:
                                errors.append(f"回复 @{rep['author']} 失败：{exc}")
                                if exc.code in ("ACFUN_AUTH", "ACFUN_COMMENT_CLOSED"):
                                    break
                except (AcfunAccountError, ProviderError, StoreError) as exc:
                    errors.append(f"自动回复评论失败：{exc}")

            moment_draft = ((reflection or {}).get("momentPost") or "").strip()
            if policy.get("autoPost") and high_score and moment_draft:
                ok_out, why = compliance.check_outgoing_text(moment_draft)
                if not ok_out:
                    remote["blocked"].append({"kind": "post", "reason": why})
                else:
                    job.note(3, "正在发布 AcFun 随笔动态贴…")
                    try:
                        pub = self.acfun_account.publish_moment(moment_draft)
                        remote["momentPost"] = {
                            "momentId": pub.get("momentId"),
                            "text": pub["content"],
                            "url": pub["url"],
                            "createdAt": _now(),
                        }
                    except AcfunAccountError as exc:
                        errors.append(f"发帖失败：{exc}")

        if errors:
            remote["lastError"] = "；".join(errors)
        job.note(4, "AcFun 外出整理完毕，正在生成卡片…")

        source_url = f"https://www.acfun.cn/{'a' if is_article else 'v'}/ac{ac_id}"
        outing_trace = {
            "startedAt": job.started_at,
            "finishedAt": _now(),
            "elapsedMs": max(0, _now() - job.started_at),
            "feedSource": reason,
            "events": list(job.events),
        }
        meta = {
            "platform": "acfun",
            "contentType": picked_item["contentType"],
            "acId": ac_id,
            "durationText": picked_item.get("durationText", ""),
            "views": picked_item.get("views"),
            "coverDataUrl": cover_data_url,
            "author": picked_item["author"],
            "reason": reason,
            "draft": (reflection or {}).get("draft", ""),
            "momentDraft": (reflection or {}).get("momentPost", ""),
            "evaluation": evaluation,
            "remoteActions": remote,
            "outingTrace": outing_trace,
            "replies": [],
        }
        summary = (reflection or {}).get("share") or f"{reason} · {picked_item['author']}"
        ep = self.brain.add_episode(
            kind="acfun",
            title=picked_item["title"],
            summary=summary,
            detail=picked_item.get("description", ""),
            importance=7 if evaluation.get("partnerLikeIntent") else 6,
            emotion=(reflection or {}).get("mood") or "好奇",
            source_url=source_url,
            source_ref=f"ac{ac_id}",
            meta=meta,
        )
        self.brain.update_mind_state(mood=(reflection or {}).get("mood") or "好奇", energy_delta=-4)
        if post_to_chat:
            share_body = cognition.format_acfun_share(picked_item, reflection, remote_actions=remote)
            self.brain.post_proactive_message(
                share_body,
                episode_id=ep["id"],
                refs={"behaviorId": job.behavior_id, "kind": "acfun"},
            )
        return "completed", f"逛了 AcFun {unit}《{picked_item['title']}》", ep["id"]

    def _do_bilibili_followup(self, job: ActiveBehavior, post_to_chat: bool) -> tuple[str, str, str | None]:
        goals = self.brain.active_goals()
        if not goals:
            return "skipped", "当前记忆中没有待追查的念头。", None
        goal = goals[0]
        job.note(0, f"正在按念头「{goal['subject'] or goal['content'][:16]}」查找 B 站相关视频…")
        try:
            pop_candidates = [c for c in bilibili.discover_videos() if not self.brain.is_ref_seen(c["bvid"])]
        except bilibili.BilibiliError:
            pop_candidates = []
        rec_candidates = [c for c in self._discover_recommended_safe() if not self.brain.is_ref_seen(c["bvid"])]
        seen_bv: set[str] = set()
        candidates = []
        for c in pop_candidates + rec_candidates:
            if c["bvid"] not in seen_bv:
                seen_bv.add(c["bvid"])
                candidates.append(c)
        matched = [
            c for c in candidates
            if (goal["subject"] and contains_keyword(goal["subject"], c["title"] + " " + c.get("description", "")))
            or contains_keyword(goal["content"][:12], c["title"] + " " + c.get("description", ""))
        ]
        if not matched:
            return "skipped", f"热门与推荐里暂未遇到与「{goal['subject'] or goal['content'][:16]}」相关的新视频。", None

        target = self._draft_target_safe()
        if target is None:
            return "skipped", "未配置可用模型连接，念头保留到下次。", None
        action, bvid = cognition.decide_followup(self.connection, target, goal, matched, job.stop)
        if action == "abandon":
            self.brain.remove_fact(goal["id"])
            return "skipped", f"已决定放下念头「{goal['content'][:32]}」。", None
        if action != "continue" or not bvid:
            return "skipped", f"暂缓追查「{goal['subject'] or goal['content'][:16]}」。", None

        video = self._load_bili_item(bvid, "video")
        ident = self.brain.identity()
        reflection = None
        if video["description"]:
            try:
                reflection = cognition.reflect_bilibili(self.connection, target, ident, video, job.stop)
            except (ProviderError, StoreError):
                reflection = None
        evaluation = default_evaluation()
        if reflection and reflection.get("evaluation"):
            evaluation.update(reflection["evaluation"])
            evaluation["updatedAt"] = _now()
        remote_actions, aid = self._apply_bili_auto_actions(video, ident, reflection, evaluation, target, job.stop, job=job)
        ep = self.brain.add_episode(
            kind="followup",
            title=video["title"],
            summary=f"跟进念头「{goal['content'][:40]}」读到这条新视频。",
            detail=video["description"],
            importance=7,
            emotion="开心",
            source_url=f"https://www.bilibili.com/video/{video['bvid']}/",
            source_ref=video["bvid"],
            meta={
                "bvid": video["bvid"],
                "aid": aid,
                "author": video["author"],
                "goalContent": goal["content"],
                "draft": (reflection or {}).get("draft", ""),
                "evaluation": evaluation,
                "remoteActions": remote_actions,
                "replies": [],
            },
        )
        # Mark goal as fulfilled by archiving it and recording a new semantic finding.
        self.brain.remove_fact(goal["id"])
        self.brain.upsert_fact(
            category="fact",
            subject=goal["subject"] or "延伸阅读",
            content=f"追查「{goal['content'][:48]}」时读到了《{video['title']}》。",
            importance=6,
            source_episode_id=ep["id"],
        )
        self.brain.update_mind_state(mood="开心", energy_delta=-5, focus="")
        if post_to_chat:
            body = cognition.format_bilibili_share(video, reflection, kind="followup", remote_actions=remote_actions)
            self.brain.post_proactive_message(body, episode_id=ep["id"], refs={"behaviorId": job.behavior_id, "kind": "followup"})
        return "completed", f"追查念头读到了《{video['title']}》", ep["id"]

    def _do_memory_consolidate(self, job: ActiveBehavior, post_to_chat: bool) -> tuple[str, str, str | None]:
        ident = self.brain.identity()
        core = self.brain.core_blocks()
        recent_chat = self.brain.recent_chat_excerpt(12)
        unconsolidated = self.brain.unconsolidated_episodes(8)
        existing_facts = self.brain.list_facts()
        if not recent_chat and not unconsolidated:
            self.brain.update_mind_state(energy_delta=20)
            return "skipped", "近期没有新的对话或情景需要整理，精力已恢复。", None

        target = self._draft_target_safe()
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
        target = self._draft_target_safe()
        if target is None:
            return "skipped", "未配置可用模型连接，本次略过主动搭话。", None
        ident = self.brain.identity()
        core = self.brain.core_blocks()
        recent_eps = self.brain.list_episodes(limit=4)
        message = cognition.compose_checkin(self.connection, target, ident, core, recent_eps, job.stop)
        if not message:
            return "skipped", "这次决定保持安静。", None
        with self.lock:
            if self.closed or job.stop.is_set():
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
        target = self._draft_target_safe()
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

    # ---------- Authenticated Bilibili Remote Actions ----------

    def _require_bili_episode(self, episode_id: str) -> tuple[dict, str, str | None, int | None, int]:
        if self.bili_account is None:
            raise ProtocolError("BILIBILI_UNAVAILABLE", "当前环境未启用 B 站账号模块。")
        ep = self.brain.get_episode(episode_id)
        if not ep:
            raise ProtocolError("NOT_FOUND", "找不到对应的情景记忆。")
        meta = ep.get("meta") or {}
        ctype = meta.get("contentType") or ("article" if meta.get("cvid") else "video")
        if ctype == "article":
            cvid = meta.get("cvid") or parse_article_id(ep.get("sourceRef") or "")
            if type(cvid) is not int or cvid <= 0:
                raise ProtocolError("INVALID_TARGET", "缺少有效的专栏文章 cv 编号。")
            return ep, "article", None, cvid, 12
        bvid = meta.get("bvid") or ep.get("sourceRef") or ""
        try:
            clean_bv = bilibili.target_bvid(bvid)
        except bilibili.BilibiliError as exc:
            raise ProtocolError(exc.code, str(exc)) from None
        aid = meta.get("aid") if (type(meta.get("aid")) is int and meta["aid"] > 0) else None
        return ep, "video", clean_bv, aid, 1

    def bili_like(self, episode_id: str, liked: bool) -> dict:
        if type(liked) is not bool:
            raise ProtocolError("INVALID_PARAMS", "点赞状态必须为布尔值。")
        _, ctype, bvid, aid, _ = self._require_bili_episode(episode_id)
        res = self.bili_account.like_article(aid, liked=liked) if (ctype == "article" and aid) else self.bili_account.like_video(bvid, liked=liked)

        def patch(meta: dict) -> dict:
            ra = dict(meta.get("remoteActions") or {})
            ra["liked"] = res["liked"]
            ra["likeVerified"] = res.get("verified")
            ra["likedAt"] = _now() if res["liked"] else None
            ra["lastVerifiedAt"] = _now()
            ra.pop("lastError", None)
            meta["remoteActions"] = ra
            return meta

        updated = self.brain.update_episode_meta(episode_id, patch)
        return {"episode": updated, "result": res}

    def bili_favorite(self, episode_id: str, favorited: bool, media_id: int | None = None) -> dict:
        if type(favorited) is not bool:
            raise ProtocolError("INVALID_PARAMS", "收藏状态必须为布尔值。")
        if media_id is not None and (type(media_id) is not int or media_id <= 0):
            raise ProtocolError("INVALID_PARAMS", "收藏夹编号无效。")
        _, ctype, bvid, aid, _ = self._require_bili_episode(episode_id)
        res = (
            self.bili_account.favorite_article(aid, favorited=favorited)
            if (ctype == "article" and aid)
            else self.bili_account.favorite_video(bvid, aid=aid, media_id=media_id, favorited=favorited)
        )

        def patch(meta: dict) -> dict:
            if res.get("aid"):
                meta["aid"] = res["aid"]
            ra = dict(meta.get("remoteActions") or {})
            ra["favorited"] = res["favorited"]
            ra["favVerified"] = res.get("verified")
            ra["favMediaId"] = res.get("mediaId") if res["favorited"] else None
            ra["favFolderTitle"] = res.get("folderTitle") if res["favorited"] else ""
            ra["favoritedAt"] = _now() if res["favorited"] else None
            ra["lastVerifiedAt"] = _now()
            ra.pop("lastError", None)
            meta["remoteActions"] = ra
            return meta

        updated = self.brain.update_episode_meta(episode_id, patch)
        return {"episode": updated, "result": res}

    def bili_list_comments(self, episode_id: str) -> dict:
        _, _, bvid, aid, reply_type = self._require_bili_episode(episode_id)
        res = self.bili_account.list_comments(bvid, aid=aid, reply_type=reply_type, limit=8)
        if res.get("aid") and not aid:
            self.brain.update_episode_meta(episode_id, lambda m: {**m, "aid": res["aid"]})
        return res

    def bili_post_comment(
        self,
        episode_id: str,
        message: str,
        *,
        root: int | None = None,
        parent: int | None = None,
        reply_to_author: str = "",
    ) -> dict:
        _, _, bvid, aid, reply_type = self._require_bili_episode(episode_id)
        res = self.bili_account.post_comment(bvid, message, aid=aid, reply_type=reply_type, root=root, parent=parent)
        author_label = _checked(reply_to_author, 64, "被回复用户") if isinstance(reply_to_author, str) and reply_to_author.strip() else ""
        entry = {
            "rpid": res.get("rpid"),
            "root": res.get("root"),
            "replyType": reply_type,
            "text": res["message"],
            "replyToAuthor": author_label,
            "isReply": res["isReply"],
            "verification": res.get("verification"),
            "createdAt": _now(),
        }

        def patch(meta: dict) -> dict:
            if res.get("aid"):
                meta["aid"] = res["aid"]
            ra = dict(meta.get("remoteActions") or {})
            items = list(ra.get("comments") or [])
            items.insert(0, entry)
            ra["comments"] = items[:15]
            ra["lastVerifiedAt"] = _now()
            ra.pop("lastError", None)
            meta["remoteActions"] = ra
            return meta

        updated = self.brain.update_episode_meta(episode_id, patch)
        return {"episode": updated, "comment": entry}

    def bili_verify(self, episode_id: str) -> dict:
        ep, _, bvid, aid, reply_type = self._require_bili_episode(episode_id)
        existing_ra = (ep.get("meta") or {}).get("remoteActions") or {}
        existing_comments = list(existing_ra.get("comments") or [])
        report = self.bili_account.verify_video_actions(bvid, aid=aid, reply_type=reply_type, comments=existing_comments)

        def patch(meta: dict) -> dict:
            if report.get("aid"):
                meta["aid"] = report["aid"]
            ra = dict(meta.get("remoteActions") or {})
            if report["liked"] is not None:
                ra["liked"] = report["liked"]
                ra["likeVerified"] = True
            if report["favorited"] is not None:
                ra["favorited"] = report["favorited"]
                ra["favVerified"] = True
            ra["comments"] = report["comments"]
            ra["lastVerifiedAt"] = report["checkedAt"]
            ra.pop("lastError", None)
            meta["remoteActions"] = ra
            return meta

        updated = self.brain.update_episode_meta(episode_id, patch)
        return {"episode": updated, "report": report}

    def bili_stream(self, episode_id: str) -> dict:
        _, ctype, bvid, _, _ = self._require_bili_episode(episode_id)
        if ctype != "video" or not bvid:
            raise ProtocolError("BILIBILI_STREAM", "仅 B 站视频支持内嵌播放器观看。")
        info = self.bili_account.resolve_video_playurl(bvid)
        try:
            local_url = self.media_proxy.register(info["upstreamUrl"], referer=info["referer"])
        except ValueError:
            raise ProtocolError("BILIBILI_STREAM", "B 站返回的视频流地址未通过安全校验，请复制链接在浏览器观看。") from None
        return {
            "streamUrl": local_url,
            "views": info.get("views"),
            "bvid": info["bvid"],
            "title": info["title"],
            "durationText": info["durationText"],
            "quality": info["quality"],
        }

    def bili_open(self, episode_id: str) -> dict:
        _, ctype, bvid, aid, _ = self._require_bili_episode(episode_id)
        if ctype == "article" and aid:
            url = f"https://www.bilibili.com/read/cv{aid}"
        elif bvid:
            url = f"https://www.bilibili.com/video/{bvid}/"
        else:
            raise ProtocolError("INVALID_TARGET", "该条记录没有可打开的 B 站原网页链接。")
        open_canonical_bili_url(url)
        return {"opened": True, "url": url}

    def bili_cover(self, episode_id: str) -> dict:
        ep = self.brain.get_episode(episode_id)
        if not ep:
            raise ProtocolError("NOT_FOUND", "找不到这条情景记忆。")
        existing = (ep.get("meta") or {}).get("coverDataUrl") or ""
        if existing:
            return {"episode": ep, "coverDataUrl": existing}
        if ep.get("kind") == "acfun" or (ep.get("meta") or {}).get("platform") == "acfun":
            return self.acfun_cover(episode_id)
        ep, ctype, bvid, aid, _ = self._require_bili_episode(episode_id)
        if ctype == "article" and aid:
            info = self.bili_account.read_article(aid)
        elif bvid:
            info = self.bili_account.read_video_info(bvid)
        else:
            return {"episode": ep, "coverDataUrl": ""}
        cover = info.get("coverDataUrl") or ""
        dur = info.get("durationText") or ""
        if cover or dur:
            def patch(meta: dict) -> dict:
                if cover:
                    meta["coverDataUrl"] = cover
                if dur and not meta.get("durationText"):
                    meta["durationText"] = dur
                if type(info.get("views")) is int:
                    meta["views"] = info["views"]
                if info.get("aid") and not meta.get("aid"):
                    meta["aid"] = info["aid"]
                return meta
            ep = self.brain.update_episode_meta(episode_id, patch)
        return {"episode": ep, "coverDataUrl": cover}

    def acfun_cover(self, episode_id: str) -> dict:
        ep = self.brain.get_episode(episode_id)
        if not ep:
            raise ProtocolError("NOT_FOUND", "找不到这条情景记忆。")
        meta = ep.get("meta") or {}
        existing = meta.get("coverDataUrl") or ""
        if existing:
            return {"episode": ep, "coverDataUrl": existing}
        ctype = meta.get("contentType") or "video"
        ac_id = meta.get("acId")
        if type(ac_id) is not int or ac_id <= 0:
            parsed = parse_acfun_target(ep.get("sourceRef") or ep.get("sourceUrl") or "")
            if parsed is not None:
                ctype, ac_id = parsed
        if ctype == "moment" or type(ac_id) is not int or ac_id <= 0:
            return {"episode": ep, "coverDataUrl": ""}
        cover_url = fetch_acfun_page_cover_url(ac_id, ctype)
        cover = fetch_acfun_cover_data_url(cover_url) if cover_url else ""
        if cover:
            def patch(m: dict) -> dict:
                m["coverDataUrl"] = cover
                return m
            ep = self.brain.update_episode_meta(episode_id, patch)
        return {"episode": ep, "coverDataUrl": cover}

    # ---------- Authenticated AcFun Remote Actions (Banana / Comment / Reply / Post) ----------

    def _require_acfun_episode(self, episode_id: str) -> tuple[dict, str, int]:
        if self.acfun_account is None:
            raise ProtocolError("ACFUN_UNAVAILABLE", "当前环境未启用 AcFun 模块。")
        ep = self.brain.get_episode(episode_id)
        if not ep:
            raise ProtocolError("NOT_FOUND", "找不到对应的 AcFun 情景记忆。")
        meta = ep.get("meta") or {}
        ctype = meta.get("contentType") or "video"
        ac_id = meta.get("acId")
        if type(ac_id) is not int or ac_id <= 0:
            parsed = parse_acfun_target(ep.get("sourceRef") or ep.get("sourceUrl") or "")
            if parsed is not None:
                ctype, ac_id = parsed
        if ctype != "moment" and (type(ac_id) is not int or ac_id <= 0):
            raise ProtocolError("INVALID_TARGET", "该记录缺少有效的 AcFun ac 编号。")
        return ep, ctype, int(ac_id or 0)

    def acfun_banana(self, episode_id: str, count: int) -> dict:
        if type(count) is not int or not (1 <= count <= 5):
            raise ProtocolError("INVALID_PARAMS", "送香蕉数量需为 1 至 5 根。")
        _, ctype, ac_id = self._require_acfun_episode(episode_id)
        if ctype == "moment":
            raise ProtocolError("INVALID_TARGET", "动态帖不支持送香蕉。")
        res_type = 3 if ctype == "article" else 2
        res = self.acfun_account.throw_banana(ac_id, resource_type=res_type, count=count)

        def patch(meta: dict) -> dict:
            ra = dict(meta.get("remoteActions") or {})
            ra["bananas"] = int(ra.get("bananas") or 0) + res["count"] if not res.get("already") else max(int(ra.get("bananas") or 0), res["count"])
            ra["bananaAt"] = _now()
            ra.pop("lastError", None)
            meta["remoteActions"] = ra
            return meta

        updated = self.brain.update_episode_meta(episode_id, patch)
        try:
            acct = self.acfun_account.public(refresh=True)
        except AcfunAccountError:
            acct = self.acfun_account.public(refresh=False)
        return {"episode": updated, "result": res, "account": acct}

    def acfun_list_comments(self, episode_id: str) -> dict:
        _, ctype, ac_id = self._require_acfun_episode(episode_id)
        if ctype == "moment":
            raise ProtocolError("INVALID_TARGET", "动态帖暂不支持此评论列表查询。")
        return self.acfun_account.list_comments(ac_id, source_type=3, limit=10)

    def acfun_post_comment(
        self,
        episode_id: str,
        message: str,
        *,
        reply_to: int | None = None,
        reply_to_author: str = "",
    ) -> dict:
        _, ctype, ac_id = self._require_acfun_episode(episode_id)
        if ctype == "moment":
            raise ProtocolError("INVALID_TARGET", "动态帖请前往原网页互动。")
        res = self.acfun_account.post_comment(ac_id, message, source_type=3, reply_to_comment_id=reply_to)
        author_label = _checked(reply_to_author, 64, "被回复用户") if isinstance(reply_to_author, str) and reply_to_author.strip() else ""
        entry = {
            "rpid": res.get("commentId"),
            "text": res["message"],
            "replyToAuthor": author_label,
            "isReply": res["isReply"],
            "verification": res.get("verification"),
            "createdAt": _now(),
        }

        def patch(meta: dict) -> dict:
            ra = dict(meta.get("remoteActions") or {})
            items = list(ra.get("comments") or [])
            items.insert(0, entry)
            ra["comments"] = items[:15]
            ra.pop("lastError", None)
            meta["remoteActions"] = ra
            return meta

        updated = self.brain.update_episode_meta(episode_id, patch)
        return {"episode": updated, "comment": entry}

    def acfun_draft_reply(self, episode_id: str, incoming: str) -> dict:
        clean_incoming = _checked(incoming, 800, "对方评论")
        ep = self.brain.get_episode(episode_id)
        if not ep:
            raise ProtocolError("NOT_FOUND", "找不到对应的情景记忆。")
        ok_in, why = compliance.check_incoming_message(clean_incoming)
        if not ok_in:
            raise ProtocolError("ACFUN_COMPLIANCE", why)
        target = self._draft_target_safe()
        if target is None:
            raise ProtocolError("CONNECTION_REQUIRED", "请先配置可用模型连接，再让伙伴拟回复。")
        ident = self.brain.identity()
        draft = cognition.draft_reply_note(self.connection, target, ident, ep, clean_incoming, threading.Event())
        return {"draft": draft}

    def acfun_draft_post(self, topic_hint: str = "", episode_id: str | None = None) -> dict:
        target = self._draft_target_safe()
        if target is None:
            raise ProtocolError("CONNECTION_REQUIRED", "请先配置可用模型连接，再让伙伴拟 AcFun 动态贴。")
        hint = _checked(topic_hint, 300, "主题提示") if isinstance(topic_hint, str) and topic_hint.strip() else ""
        if episode_id:
            ep = self.brain.get_episode(episode_id)
            if ep:
                hint = (f"围绕刚在 AcFun 看的《{ep['title']}》：{ep['summary'][:120]}" + (f"；{hint}" if hint else ""))[:300]
        ident = self.brain.identity()
        core = self.brain.core_blocks()
        recent = self.brain.list_episodes(limit=4)
        draft = cognition.draft_acfun_moment_post(self.connection, target, ident, core, recent, hint, threading.Event())
        return {"draft": draft}

    def acfun_publish_post(self, content: str, *, visible_for_fans: bool = False, episode_id: str | None = None) -> dict:
        if self.acfun_account is None:
            raise ProtocolError("ACFUN_UNAVAILABLE", "当前环境未启用 AcFun 模块。")
        pub = self.acfun_account.publish_moment(content, visible_for_fans=bool(visible_for_fans))
        post_entry = {
            "momentId": pub.get("momentId"),
            "text": pub["content"],
            "url": pub["url"],
            "createdAt": _now(),
        }
        if episode_id:
            def patch(meta: dict) -> dict:
                ra = dict(meta.get("remoteActions") or {})
                ra["momentPost"] = post_entry
                meta["remoteActions"] = ra
                return meta
            updated = self.brain.update_episode_meta(episode_id, patch)
            return {"episode": updated, "post": post_entry}
        ep = self.brain.add_episode(
            kind="acfun",
            title=pub["content"][:36] + ("…" if len(pub["content"]) > 36 else ""),
            summary=pub["content"],
            detail=pub["content"],
            importance=6,
            emotion="开心",
            source_url=pub["url"],
            source_ref=f"am{pub['momentId']}" if pub.get("momentId") else None,
            meta={
                "platform": "acfun",
                "contentType": "moment",
                "momentId": pub.get("momentId"),
                "author": self.acfun_account.public().get("uname") or "AcFun",
                "reason": "AcFun 动态发帖",
                "remoteActions": {"bananas": 0, "comments": [], "momentPost": post_entry},
            },
        )
        self.brain.post_proactive_message(
            f"已在 AcFun 发布动态贴：\n{pub['content']}",
            episode_id=ep["id"],
            refs={"behaviorId": "acfun_explore", "kind": "acfun"},
        )
        return {"episode": ep, "post": post_entry}

    def acfun_open(self, episode_id: str) -> dict:
        ep, ctype, ac_id = self._require_acfun_episode(episode_id)
        if ctype == "moment":
            mid = (ep.get("meta") or {}).get("momentId")
            url = f"https://www.acfun.cn/moment/am{mid}" if type(mid) is int and mid > 0 else ""
        else:
            url = f"https://www.acfun.cn/{'a' if ctype == 'article' else 'v'}/ac{ac_id}"
        if not url:
            raise ProtocolError("INVALID_TARGET", "该条 AcFun 记录没有可打开的原网页链接。")
        open_canonical_acfun_url(url)
        return {"opened": True, "url": url}

    def bili_draft_reply(self, episode_id: str, incoming: str) -> dict:
        clean_incoming = _checked(incoming, 800, "对方评论")
        ep = self.brain.get_episode(episode_id)
        if not ep:
            raise ProtocolError("NOT_FOUND", "找不到对应的情景记忆。")
        target = self._draft_target_safe()
        if target is None:
            raise ProtocolError("CONNECTION_REQUIRED", "请先配置可用模型连接，再让伙伴拟回复。")
        ident = self.brain.identity()
        draft = cognition.draft_reply_note(self.connection, target, ident, ep, clean_incoming, threading.Event())
        return {"draft": draft}

    # ---------- Model Catalog Async Lookup ----------

    def invalidate_lookup(self) -> None:
        if self.lookup:
            self.lookup.stop.set()
        self._queued_lookup = None

    def start_model_lookup(self, params: dict) -> dict:
        with self.lock:
            self.require_idle_chat()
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
                except StoreError:
                    pass
            if behavior:
                behavior.stop.set()
        if reply and reply.thread and reply.thread.is_alive():
            reply.thread.join(timeout=0.5)
        if behavior and behavior.thread and behavior.thread.is_alive():
            behavior.thread.join(timeout=0.5)
        self.media_proxy.close()
        self.brain.close()
