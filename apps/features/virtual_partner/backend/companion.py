"""Host-owned companion extension v1. All data is projected from the existing worker."""
from __future__ import annotations

from collections import Counter
import json
import re
from time import monotonic

from opendesk_worker.protocol import ProtocolError

from .memory import MAX_ANSWER, MAX_QUESTION
from .records import _checked, _key
from .runtime import PartnerRuntime


_WEB_SOURCE = re.compile(
    r"https://www\.(?:bilibili\.com/(?:video/BV[a-zA-Z0-9]{10}/|read/cv[1-9][0-9]*)"
    r"|acfun\.cn/(?:v|a)/ac[1-9][0-9]*)"
)
_VERIFICATION = {
    "public": "已核验公开",
    "self_only": "仅自己可见",
    "not_found": "未找到",
    "submitted": "已提交，公开状态未确认",
    "unknown": "核验未知",
}
_LIVE_TITLES = {
    "bilibili_explore": "逛 B 站",
    "bilibili_followup": "追查念头",
    "bilibili_inbox": "查看 B 站消息",
    "acfun_explore": "逛 A 站",
    "memory_consolidate": "整理记忆",
}


def _bool(value) -> bool:
    if type(value) is not bool:
        raise ProtocolError("INVALID_PARAMS", "开关必须为布尔值。")
    return value


def _platform(behavior: str) -> dict:
    if behavior.startswith(("bilibili_", "acfun_")):
        return {"source": behavior.split("_", 1)[0]}
    return {}


def _summary(state: dict) -> str:
    items = [f"{i['title']}（每天最多 {i['dailyLimit']} 次）" for i in state["items"]
             if i["enabled"] and i["autoEnabled"]]
    start, end = state["quietStart"], state["quietEnd"]
    quiet = f"免打扰 {start}–{end}" if start and end and start != end else "未设置免打扰时段"
    return ("、".join(items) if items else "暂未启用自动行为") + " · " + quiet


def _live(job: dict | None) -> dict | None:
    if not job or job["behaviorId"] not in _LIVE_TITLES:
        return None
    behavior = job["behaviorId"]
    stage = job["stages"][job["stageIndex"]] if 0 <= job["stageIndex"] < len(job["stages"]) else "进行中"
    # Stage text is local. Never forward the raw action trace with private inbox names or draft text.
    if behavior in ("bilibili_explore", "acfun_explore") and job["stageIndex"] == 1:
        stage = "阅读中" if job["itemKind"] == "article" else "观看中"
    detail = stage
    if job["itemTitle"] and behavior in ("bilibili_explore", "acfun_explore"):
        detail += " · " + job["itemTitle"][:100]
        if job["itemAuthor"]:
            detail += " · " + job["itemAuthor"][:48]
    return {
        "id": job["logId"], "kind": "memory" if behavior == "memory_consolidate" else "outing",
        "title": _LIVE_TITLES[behavior], "stage": _LIVE_TITLES[behavior] + " · " + stage, "text": detail,
        "at": job["startedAt"], **_platform(behavior),
    }


def _receipt(meta: dict) -> str:
    actions = meta.get("remoteActions") or {}
    notes = []
    for key, label in (("liked", "已点赞"), ("favorited", "已收藏"), ("bananas", "已送香蕉"),
                       ("momentPost", "动态已提交")):
        if actions.get(key):
            notes.append(label)
    comments = Counter((c.get("verification") or {}).get("status") for c in actions.get("comments") or [])
    for status, count in comments.items():
        notes.append(f"{count} 条评论{_VERIFICATION.get(status, '核验未知')}")
    if actions.get("lastError"):
        notes.append("部分互动未完成，请在伙伴动态查看")
    return " · ".join(notes)


def _chat_message(row) -> dict:
    text = row["text"]
    kind = row["kind"]
    if kind == "proactive":
        refs = json.loads(row["refs_json"] or "{}")
        if refs.get("kind") == "reply_draft":
            text = "有一条未发送的回复草稿，请到伙伴动态查看。"
        elif refs.get("kind") == "reflection":
            text = "记忆整理已完成，请到虚拟伙伴查看。"
        elif refs.get("behaviorId") == "bilibili_inbox":
            text = "B 站消息巡检已完成，请到伙伴动态查看。"
    return {
        "id": row["id"], "role": row["role"], "text": text[:MAX_ANSWER],
        **({"kind": kind} if kind in ("reply", "proactive") else {}),
    }


def _views(value) -> dict:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,15}", value):
        value = int(value)
    return {"views": value} if type(value) is int and 0 <= value < 10**15 else {}


def _media(episode: dict | None) -> dict:
    """Only a small descriptor crosses the polling bridge, never image data or a playable URL."""
    if not episode or episode["kind"] not in ("bilibili", "followup", "acfun"):
        return {}
    url = episode.get("sourceUrl") or ""
    if not _WEB_SOURCE.fullmatch(url):
        return {}
    meta = episode["meta"]
    acfun = episode["kind"] == "acfun"
    if acfun != url.startswith("https://www.acfun.cn/"):
        return {}
    video = "/video/" in url or "/v/" in url
    kind = "video" if video else "article"
    if meta.get("contentType", kind) != kind:
        return {}
    return {"media": {
        "episodeId": episode["id"], "type": kind, "inline": video and not acfun,
        "title": episode["title"][:120], "author": str(meta.get("author") or "")[:48],
        "source": "acfun" if acfun else "bilibili",
        "duration": str(meta.get("durationText") or "")[:20] if video else "",
        **(_views(meta.get("views")) if video else {}),
    }}


def _history(rows: list, episodes: dict) -> list:
    messages = []
    budget = 32_000
    for row in rows:
        msg = _chat_message(row)
        budget -= len(msg["text"])
        if budget < 0:
            break
        if row["kind"] == "proactive" and row["episode_id"]:
            refs = json.loads(row["refs_json"] or "{}")
            if refs.get("kind") in ("bilibili", "acfun", "followup") and refs.get("behaviorId") != "bilibili_inbox":
                msg.update(_media(episodes.get(row["episode_id"])))
        messages.append(msg)
    return messages[::-1]


def _log_event(log: dict, episode: dict | None) -> dict | None:
    behavior = log["behaviorId"]
    status = log["status"]
    assigned = log["triggerSource"] in ("target", "manual") and behavior in ("bilibili_explore", "acfun_explore")
    base = {"id": log["id"], "at": log["createdAt"], **_platform(behavior)}
    if status == "failed":
        return {**base, "kind": "error", "title": log["behaviorTitle"],
                "text": "执行未完成，请在虚拟伙伴的行为记录中检查原因。"}
    if status == "skipped":
        if log["message"].startswith(("未配置可用模型", "请先在「设定与连接", "无法读取模型连接")):
            return {**base, "kind": "error", "title": log["behaviorTitle"],
                    "text": "请在虚拟伙伴中检查平台登录和模型连接。"}
        if assigned:
            return {**base, "kind": "assigned", "title": "本次未阅读", "text": log["message"][:160]}
        return None
    if status != "completed" or behavior == "proactive_checkin":
        return None
    if episode:
        base["episodeId"] = episode["id"]
    if behavior == "memory_consolidate":
        return {**base, "kind": "memory", "title": "记忆整理", "text": "本次记忆整理已完成。"}
    if not episode:
        return None
    meta = episode["meta"]
    receipt = _receipt(meta)
    if behavior == "bilibili_inbox":
        count = sum(r.get("status") == "draft" for r in meta.get("replies") or [])
        if count:
            return {**base, "kind": "draft", "title": "待处理草稿",
                    "text": f"有 {count} 条回复草稿待查看，尚未发送。"}
        return {**base, "kind": "receipt", "title": "B 站消息巡检",
                "text": receipt or "巡检已结束，详情请到伙伴动态查看。"}
    if _WEB_SOURCE.fullmatch(episode["sourceUrl"] or ""):
        base["url"] = episode["sourceUrl"]
    kind = "assigned" if assigned else "thought" if behavior == "bilibili_followup" else "share"
    # A follow-up's raw summary embeds an internal goal. Only expose the public title.
    text = "追查念头时读到了这条新内容。" if kind == "thought" else episode["summary"][:240]
    if meta.get("author"):
        text += " · " + meta["author"][:48]
    if receipt:
        text += "\n" + receipt
    return {**base, **_media(episode), "kind": kind, "title": episode["title"][:120], "text": text[:480]}


def _events(data: dict) -> list[dict]:
    events, shares = [], {}
    for row in data["recent"]:
        base = {"id": row["id"], "messageId": row["id"], "topicId": row["topic_id"], "at": row["updated_at"]}
        if row["kind"] == "reply" and row["status"] in ("failed", "interrupted"):
            events.append({**base, "kind": "error", "title": "回答未完成", "text": "请检查模型连接后重试。"})
        elif row["status"] != "completed":
            continue
        elif row["kind"] == "reply":
            events.append({**base, "kind": "reply", "title": "回答", "text": row["text"]})
        elif row["kind"] == "proactive":
            refs = json.loads(row["refs_json"] or "{}")
            if refs.get("kind") == "reply_draft":
                events.append({**base, "kind": "draft", "title": "回复草稿", "text": "有一条新草稿，尚未发送。"})
            elif refs.get("kind") == "checkin" or (not row["episode_id"] and not refs):
                events.append({**base, "kind": "proactive", "title": "主动", "text": row["text"]})
            elif row["episode_id"]:
                shares[row["episode_id"]] = {"messageId": row["id"], "topicId": row["topic_id"]}
    for log in data["behaviors"]["logs"]:
        ep_id = log["episodeId"]
        event = _log_event(log, data["episodes"].get(ep_id))
        if event:
            if ep_id:
                event.update(shares.get(ep_id, {}))
                event["shared"] = ep_id in shares
            events.append(event)
    # SQL returns newest first, including events with the same timestamp.
    return sorted(reversed(events), key=lambda e: e["at"])[-20:]


class CompanionBridge:
    """One scheduler per worker. The host reasserts its preference after a restart."""

    def __init__(self, runtime: PartnerRuntime):
        self.runtime = runtime
        self._next_tick = 0.0
        self._reading_until = 0.0
        self._reading_topic = None
        self._revision = None
        self._cache = {}

    def control(self, p: dict) -> dict:
        enabled, paused = _bool(p["enabled"]), _bool(p["paused"])
        with self.runtime.lock:
            self.runtime.desktop_enabled = enabled
            self.runtime.desktop_paused = enabled and paused
            if not enabled:
                self._revision = self._reading_topic = None
                self._cache = {}
            return {"v": 1, "enabled": enabled, "paused": self.runtime.desktop_paused}

    def presence(self, p: dict) -> dict:
        topic_id, reading = _key(p["topicId"]), _bool(p["reading"])
        with self.runtime.lock:
            if not self.runtime.desktop_enabled:
                return {"enabled": False}
            self._reading_topic = topic_id if reading else None
            self._reading_until = monotonic() + 5
            live = self.runtime.scheduler.live_behavior()
            return {"enabled": True, "runId": live["runId"] if live else None,
                    **self.runtime.brain.desktop_presence(topic_id)}

    def snapshot(self, p: dict) -> dict:
        tick = _bool(p["tick"])
        topic_id = _key(p["topicId"]) if "topicId" in p else None
        runtime = self.runtime
        with runtime.lock:
            if not runtime.desktop_enabled:
                # The opt-in preview is metadata only. It cannot read conversations or start jobs.
                ident = runtime.brain.identity()
                return {"v": 1, "name": ident["name"], "topicId": ident["currentTopicId"],
                        "summary": _summary(runtime.brain.behaviors_state()), "topics": [], "messages": [], "events": []}
            now = monotonic()
            data = runtime.brain.desktop_timeline(topic_id, self._revision)
            if data is not None:
                self._cache = {
                    "v": 1, "name": data["name"], "summary": _summary(data["behaviors"]),
                    "topicId": data["topicId"], "topics": data["topics"],
                    "messages": _history(data["history"], data["episodes"]), "events": _events(data),
                }
                self._revision = data["revision"]
            # Validate the topic and capture prior history before the first automatic run.
            if tick and not runtime.desktop_paused and now >= self._next_tick:
                self._next_tick = now + 60
                runtime.scheduler.tick_behaviors(desktop=True)
            reply = None
            active = runtime.active_reply
            if active and active.topic_id == self._cache["topicId"]:
                if active.status in ("running", "cancelling"):
                    reply = {"status": active.status, "text": active.text[:MAX_ANSWER]}
                elif active.status == "failed":
                    error = ("本轮回答未能写入本地存储，请检查磁盘后重试。" if active.storage_failure
                             else "本轮回答未完成，请检查模型连接后重试。")
                    reply = {"status": "failed", "text": "", "error": error}
            return {**self._cache, "reply": reply, "live": _live(runtime.scheduler.live_behavior()),
                    "readingTopicId": self._reading_topic if now < self._reading_until else None}

    def _require_enabled(self) -> None:
        if not self.runtime.desktop_enabled:
            raise ProtocolError("COMPANION_DISABLED", "请先开启智能陪伴。")

    def send(self, p: dict) -> dict:
        with self.runtime.lock:
            self._require_enabled()
            return self.runtime.chat.start_chat(
                _key(p["topicId"]), _checked(p["text"], MAX_QUESTION, "消息"), _key(p["requestId"]),
                focus_episode_id=_key(p["focusEpisodeId"]) if "focusEpisodeId" in p else None,
                select_topic=False,
            )

    def media(self, p: dict) -> dict:
        episode_id = _key(p["episodeId"])
        action = p["action"]
        with self.runtime.lock:
            self._require_enabled()
            # Recheck both the last published scope and the local record. A
            # card may have expired or been archived since it was rendered.
            visible = any(row.get("media", {}).get("episodeId") == episode_id
                          for group in ("messages", "events") for row in self._cache.get(group, []))
            episode = self.runtime.brain.get_episode(episode_id) if visible else None
            media = _media(episode).get("media")
            if not media:
                raise ProtocolError("INVALID_TARGET", "这条见闻已失效，请刷新后再试。")
        acfun = media["source"] == "acfun"
        if action == "open":
            result = (self.runtime.acfun_actions.acfun_open if acfun else self.runtime.bilibili_actions.bili_open)(episode_id)
            return {"opened": result["opened"]}
        if action == "cover":
            cover = episode["meta"].get("coverDataUrl") or ""
            if not cover:
                result = (self.runtime.acfun_actions.acfun_cover if acfun else self.runtime.bilibili_actions.bili_cover)(episode_id)
                cover = result["coverDataUrl"]
                media = _media(result["episode"]).get("media", media)
            if not isinstance(cover, str) or len(cover) > 246_000 or (
                cover and not re.fullmatch(r"data:image/(?:jpeg|png|webp|gif);base64,[A-Za-z0-9+/]+=*", cover)
            ):
                raise ProtocolError("INVALID_COVER", "封面格式无效，可直接打开原网页。")
            return {"coverDataUrl": cover, "duration": media["duration"], **_views(media.get("views"))}
        if action == "stream" and media["inline"]:
            result = self.runtime.bilibili_actions.bili_stream(episode_id)
            return {"streamUrl": result["streamUrl"], "quality": result["quality"],
                    **_views(result.get("views"))}
        raise ProtocolError("INVALID_PARAMS", "此见闻不支持该操作。")

    def source(self, p: dict) -> dict:
        with self.runtime.lock:
            self._require_enabled()
            url = _checked(p["url"], 256, "原文链接")
            # Never pass a caller-provided URL to a browser. Existing handlers reconstruct from local records.
            params = {"tick": False}
            if self._cache.get("topicId"):
                params["topicId"] = self._cache["topicId"]
            for event in self.snapshot(params)["events"]:
                if event.get("url") == url:
                    if event["source"] == "bilibili":
                        return self.runtime.bilibili_actions.bili_open(event["episodeId"])
                    if event["source"] == "acfun":
                        return self.runtime.acfun_actions.acfun_open(event["episodeId"])
            raise ProtocolError("INVALID_TARGET", "请从最近见闻中选择可打开的原文。")
