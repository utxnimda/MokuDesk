"""RPC entrypoints for Virtual Partner and the optional desktop companion extension."""
from __future__ import annotations

import atexit
import os
from pathlib import Path
import sqlite3

from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodRegistry, MethodResult

from .acfun_account import AcfunAccount, AcfunAccountError
from .bilibili_account import BilibiliAccount, BilibiliAccountError
from .companion import CompanionBridge
from .memory import PartnerBrain
from .provider import Connection, ProviderError
from .records import StoreError
from .runtime import PartnerRuntime


class PartnerService:
    def __init__(
        self,
        brain: PartnerBrain,
        connection: Connection,
        bili_account: BilibiliAccount | None = None,
        acfun_account: AcfunAccount | None = None,
    ):
        self.brain = brain
        self.connection = connection
        self.bili_account = bili_account
        self.acfun_account = acfun_account
        self.runtime = PartnerRuntime(brain, connection, bili_account=bili_account, acfun_account=acfun_account)
        self.companion = CompanionBridge(self.runtime)

    def _acfun_public(self, *, refresh: bool = False) -> dict:
        if self.acfun_account is None:
            return {
                "loggedIn": False, "uid": None, "uname": "", "level": 0, "banana": 0, "bananaGold": 0,
                "autoActions": {"autoBanana": False, "bananaCount": 1, "autoComment": False, "autoReply": False, "autoPost": False, "replyQuota": 2, "minScore": 4},
            }
        return self.acfun_account.public(refresh=refresh)

    def _bili_public(self, *, refresh: bool = False) -> dict:
        if self.bili_account is None:
            return {
                "loggedIn": False, "mid": None, "uname": "", "defaultFavId": None, "favFolderName": "", "favFolders": [],
                "autoActions": {"autoLike": False, "autoFav": False, "autoComment": False, "autoReply": False, "autoInboxReply": False, "replyQuota": 2, "minScore": 4},
            }
        return self.bili_account.public(refresh=refresh)

    def bootstrap(self, p: dict) -> dict:
        topic_id = p.get("topicId")
        with self.runtime.lock:
            page = self.brain.messages_page(topic_id)
            active = self.runtime.active_reply
            if active and active.failure_pending:
                # A refresh during a storage outage must not resurrect a reply
                # which polling already reported as failed.
                for message in page["messages"]:
                    if message["id"] == active.id and message["status"] == "running":
                        message.update(status="failed", text=active.error)
            active_view = (active.view() if active and active.topic_id == page["topicId"]
                           and active.status in ("running", "cancelling") else None)
        return {
            "identity": self.brain.identity(),
            "desktopEnabled": self.runtime.desktop_enabled,
            "coreBlocks": self.brain.core_blocks(),
            "topics": self.brain.list_topics(),
            "currentTopicId": page["topicId"],
            "messages": page["messages"],
            "hasOlder": page["hasOlder"],
            "oldestSeq": page["oldestSeq"],
            "activeReply": active_view,
            "liveBehavior": self.runtime.scheduler.live_behavior(),
            "behaviors": self.brain.behaviors_state(),
            "memoryStats": self.brain.memory_stats(),
            "recentFacts": self.brain.list_facts()[:6],
            "connection": self.connection.public(),
            "bilibiliAccount": self._bili_public(refresh=False),
            "acfunAccount": self._acfun_public(refresh=False),
        }

    # ---------- Topics & Chat ----------

    def companion_control(self, p: dict) -> dict:
        return self.companion.control(p)

    def companion_snapshot(self, p: dict) -> dict:
        return self.companion.snapshot(p)

    def companion_send(self, p: dict) -> dict:
        return self.companion.send(p)

    def companion_source(self, p: dict) -> dict:
        return self.companion.source(p)

    def companion_media(self, p: dict) -> dict:
        return self.companion.media(p)

    def desktop_presence(self, p: dict) -> dict:
        return self.companion.presence(p)

    def topic_create(self, p: dict) -> dict:
        self.runtime.chat.require_idle_chat()
        return self.brain.create_topic(p["title"])

    def topic_switch(self, p: dict) -> dict:
        self.runtime.chat.require_idle_chat()
        self.brain.switch_topic(p["topicId"])
        return self.bootstrap({"topicId": p["topicId"]})

    def chat_send(self, p: dict) -> dict:
        return self.runtime.chat.start_chat(
            p["topicId"], p["text"], p["requestId"], focus_episode_id=p.get("focusEpisodeId")
        )

    def chat_poll(self, p: dict) -> dict:
        return self.runtime.chat.poll_reply(p["id"])

    def chat_cancel(self, p: dict) -> dict:
        return self.runtime.chat.cancel_reply(p["id"])

    def chat_earlier(self, p: dict) -> dict:
        return self.brain.messages_page(p["topicId"], before_seq=p["beforeSeq"])

    def chat_dismiss(self, p: dict) -> dict:
        self.brain.dismiss_proactive_message(p["id"])
        return {"dismissed": True}

    # ---------- Three-Tier Memory ----------

    def memory_overview(self, p: dict) -> dict:
        return {
            "coreBlocks": self.brain.core_blocks(),
            "facts": self.brain.list_facts(category=p.get("factCategory", ""), search=p.get("search", "")),
            "episodes": self.brain.list_episodes(kind=p.get("episodeKind", ""), search=p.get("search", "")),
            "stats": self.brain.memory_stats(),
        }

    def memory_core_save(self, p: dict) -> dict:
        block = self.brain.save_core_block(
            p["key"], p["content"], locked=p.get("locked"), updated_by="user"
        )
        return {"block": block, "identity": self.brain.identity()}

    def memory_fact_upsert(self, p: dict) -> dict:
        fact = self.brain.upsert_fact(
            fact_id=p.get("id"),
            category=p.get("category", "fact"),
            subject=p.get("subject", ""),
            content=p["content"],
            importance=p.get("importance", 6),
            pinned=p.get("pinned", False),
        )
        return {"fact": fact, "stats": self.brain.memory_stats()}

    def memory_fact_remove(self, p: dict) -> dict:
        self.brain.remove_fact(p["id"])
        return {"removed": True, "stats": self.brain.memory_stats()}

    def memory_episode_create(self, p: dict) -> dict:
        ep = self.brain.add_episode(
            kind=p.get("kind", "note"),
            title=p["title"],
            summary=p["summary"],
            detail=p.get("detail", ""),
            importance=p.get("importance", 6),
            emotion=p.get("emotion", ""),
            source_url=p.get("sourceUrl", ""),
        )
        return {"episode": ep, "stats": self.brain.memory_stats()}

    def memory_episode_archive(self, p: dict) -> dict:
        self.brain.archive_episode(p["id"])
        return {"archived": True, "stats": self.brain.memory_stats()}

    def memory_episode_evaluate(self, p: dict) -> dict:
        kwargs = {}
        if "liked" in p:
            kwargs["liked"] = p["liked"]
        if "score" in p:
            kwargs["score"] = p["score"]
        if "note" in p:
            kwargs["note"] = p["note"]
        ep = self.brain.evaluate_episode(p["id"], **kwargs)
        return {"episode": ep}

    def memory_episode_reply(self, p: dict) -> dict:
        return self.runtime.behaviors.draft_episode_reply(p["id"], p["incoming"])

    # ---------- Autonomous Behaviors ----------

    def behaviors_state(self, _p: dict) -> dict:
        return self.brain.behaviors_state()

    def behaviors_configure(self, p: dict) -> dict:
        return self.brain.configure_behavior(
            p["id"],
            enabled=p["enabled"],
            auto_enabled=p["autoEnabled"],
            post_to_chat=p["postToChat"],
            trigger_mode=p["triggerMode"],
            interval_minutes=p["intervalMinutes"],
            random_min_minutes=p["randomMinMinutes"],
            random_max_minutes=p["randomMaxMinutes"],
            daily_times=p["dailyTimes"],
            daily_limit=p["dailyLimit"],
        )

    def behaviors_run(self, p: dict) -> dict:
        return self.runtime.scheduler.run_behavior_manual(
            p["id"], p["requestId"], target_url=p.get("target")
        )

    def behaviors_tick(self, _p: dict) -> dict:
        return self.runtime.scheduler.tick_behaviors()

    def behaviors_live(self, _p: dict) -> dict:
        return {"live": self.runtime.scheduler.live_behavior(), "behaviors": self.brain.behaviors_state()}

    def behaviors_settings(self, p: dict) -> dict:
        kwargs = {}
        if "interests" in p:
            kwargs["interests"] = p["interests"]
        if "quietStart" in p:
            kwargs["quiet_start"] = p["quietStart"]
        if "quietEnd" in p:
            kwargs["quiet_end"] = p["quietEnd"]
        ident = self.brain.save_behavior_settings(**kwargs)
        return {"identity": ident, "behaviors": self.brain.behaviors_state()}

    # ---------- Identity & Model Connections ----------

    def identity_save(self, p: dict) -> dict:
        self.runtime.chat.require_idle_chat()
        kwargs = {}
        if "examples" in p:
            kwargs["examples"] = p["examples"]
        if "avatarPixels" in p:
            kwargs["avatar_pixels"] = p["avatarPixels"]
        ident = self.brain.save_identity(p["name"], p["personality"], **kwargs)
        return {"identity": ident, "coreBlocks": self.brain.core_blocks()}

    def connections(self, _p: dict) -> dict:
        return self.connection.profiles()

    def select_source(self, p: dict) -> dict:
        self.runtime.chat.require_idle_chat()
        res = self.connection.select_source(p["source"])
        self.runtime.invalidate_lookup()
        return res

    def set_inference_mode(self, p: dict) -> dict:
        self.runtime.chat.require_idle_chat()
        return self.connection.set_inference_mode(p["inferenceMode"])

    def select_connection(self, p: dict) -> dict:
        self.runtime.chat.require_idle_chat()
        res = self.connection.select_profile(p["id"])
        self.runtime.invalidate_lookup()
        return res

    def upsert_connection(self, p: dict) -> dict:
        self.runtime.chat.require_idle_chat()
        res = self.connection.save_profile(
            p["id"], p["name"], p["baseUrl"], p["model"], p.get("apiKey"), create=p["create"]
        )
        self.runtime.invalidate_lookup()
        return res

    def catalog(self, p: dict) -> dict:
        return {"models": self.connection.cache_for(p["id"])}

    def models(self, p: dict) -> dict:
        return self.runtime.start_model_lookup(p)

    def models_result(self, p: dict) -> dict:
        return self.runtime.model_lookup_result(p["id"])

    def shared_models(self, _p: dict) -> dict:
        return self.connection.list_shared_models()

    def shared_select_model(self, p: dict) -> dict:
        self.runtime.chat.require_idle_chat()
        return self.connection.select_shared_model(p["model"])

    # ---------- Bilibili Account & Remote Interactions ----------

    def _require_bili(self) -> BilibiliAccount:
        if self.bili_account is None:
            raise ProtocolError("BILIBILI_UNAVAILABLE", "当前环境未启用 B 站账号功能。")
        return self.bili_account

    def bili_account_status(self, p: dict) -> dict:
        refresh = bool(p.get("refresh", False))
        return self._bili_public(refresh=refresh)

    def bili_qr_start(self, _p: dict) -> dict:
        return self._require_bili().start_qr_login()

    def bili_qr_poll(self, p: dict) -> dict:
        return self._require_bili().poll_qr_login(p["qrcodeKey"])

    def bili_cookie_save(self, p: dict) -> dict:
        return self._require_bili().save_cookie(p["cookie"])

    def bili_logout(self, _p: dict) -> dict:
        return self._require_bili().logout()

    def bili_auto_save(self, p: dict) -> dict:
        return self._require_bili().configure_auto(p)

    def bili_folder_ensure(self, p: dict) -> dict:
        return self._require_bili().ensure_fav_folder(p["title"])

    def bili_like(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_like(p["episodeId"], p["liked"])

    def bili_favorite(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_favorite(p["episodeId"], p["favorited"], media_id=p.get("mediaId"))

    def bili_comments(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_list_comments(p["episodeId"])

    def bili_comment(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_post_comment(
            p["episodeId"],
            p["message"],
            root=p.get("root"),
            parent=p.get("parent"),
            reply_to_author=p.get("replyToAuthor", ""),
        )

    def bili_reply_draft(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_draft_reply(p["episodeId"], p["incoming"])

    def bili_verify(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_verify(p["episodeId"])

    def bili_stream(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_stream(p["episodeId"])

    def bili_open(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_open(p["episodeId"])

    def bili_cover(self, p: dict) -> dict:
        return self.runtime.bilibili_actions.bili_cover(p["episodeId"])

    # ---------- AcFun Account & Remote Interactions ----------

    def _require_acfun(self) -> AcfunAccount:
        if self.acfun_account is None:
            raise ProtocolError("ACFUN_UNAVAILABLE", "当前环境未启用 AcFun 功能。")
        return self.acfun_account

    def acfun_account_status(self, p: dict) -> dict:
        return self._acfun_public(refresh=bool(p.get("refresh", False)))

    def acfun_qr_start(self, _p: dict) -> dict:
        return self._require_acfun().start_qr_login()

    def acfun_qr_poll(self, p: dict) -> dict:
        return self._require_acfun().poll_qr_login(p["qrLoginToken"], p["qrLoginSignature"], p.get("stage", "scan"))

    def acfun_cookie_save(self, p: dict) -> dict:
        return self._require_acfun().save_cookie(p["cookie"])

    def acfun_logout(self, _p: dict) -> dict:
        return self._require_acfun().logout()

    def acfun_auto_save(self, p: dict) -> dict:
        return self._require_acfun().configure_auto(p)

    def acfun_banana(self, p: dict) -> dict:
        return self.runtime.acfun_actions.acfun_banana(p["episodeId"], p.get("count", 1))

    def acfun_comments(self, p: dict) -> dict:
        return self.runtime.acfun_actions.acfun_list_comments(p["episodeId"])

    def acfun_comment(self, p: dict) -> dict:
        return self.runtime.acfun_actions.acfun_post_comment(
            p["episodeId"], p["message"], reply_to=p.get("replyTo"), reply_to_author=p.get("replyToAuthor", "")
        )

    def acfun_reply_draft(self, p: dict) -> dict:
        return self.runtime.acfun_actions.acfun_draft_reply(p["episodeId"], p["incoming"])

    def acfun_post_draft(self, p: dict) -> dict:
        return self.runtime.acfun_actions.acfun_draft_post(p.get("topicHint", ""), episode_id=p.get("episodeId"))

    def acfun_post(self, p: dict) -> dict:
        return self.runtime.acfun_actions.acfun_publish_post(
            p["content"], visible_for_fans=bool(p.get("visibleForFans", False)), episode_id=p.get("episodeId")
        )

    def acfun_open(self, p: dict) -> dict:
        return self.runtime.acfun_actions.acfun_open(p["episodeId"])

    def close(self) -> None:
        self.runtime.close()


METHODS = {
    "companion.control": (PartnerService.companion_control, ("enabled", "paused"), ()),
    "companion.snapshot": (PartnerService.companion_snapshot, ("tick",), ("topicId",)),
    "companion.send": (PartnerService.companion_send, ("topicId", "text", "requestId"), ("focusEpisodeId",)),
    "companion.source": (PartnerService.companion_source, ("url",), ()),
    "companion.media": (PartnerService.companion_media, ("episodeId", "action"), ()),
    "partner.desktop.presence": (PartnerService.desktop_presence, ("topicId", "reading"), ()),
    "partner.bootstrap": (PartnerService.bootstrap, (), ("topicId",)),
    "partner.topic.create": (PartnerService.topic_create, ("title",), ()),
    "partner.topic.switch": (PartnerService.topic_switch, ("topicId",), ()),
    "partner.chat.send": (PartnerService.chat_send, ("topicId", "text", "requestId"), ("focusEpisodeId",)),
    "partner.chat.poll": (PartnerService.chat_poll, ("id",), ()),
    "partner.chat.cancel": (PartnerService.chat_cancel, ("id",), ()),
    "partner.chat.earlier": (PartnerService.chat_earlier, ("topicId", "beforeSeq"), ()),
    "partner.chat.dismiss": (PartnerService.chat_dismiss, ("id",), ()),
    "partner.memory.overview": (PartnerService.memory_overview, (), ("factCategory", "episodeKind", "search")),
    "partner.memory.core.save": (PartnerService.memory_core_save, ("key", "content"), ("locked",)),
    "partner.memory.fact.upsert": (PartnerService.memory_fact_upsert, ("content",), ("id", "category", "subject", "importance", "pinned")),
    "partner.memory.fact.remove": (PartnerService.memory_fact_remove, ("id",), ()),
    "partner.memory.episode.create": (PartnerService.memory_episode_create, ("title", "summary"), ("kind", "detail", "importance", "emotion", "sourceUrl")),
    "partner.memory.episode.archive": (PartnerService.memory_episode_archive, ("id",), ()),
    "partner.memory.episode.evaluate": (PartnerService.memory_episode_evaluate, ("id",), ("liked", "score", "note")),
    "partner.memory.episode.reply": (PartnerService.memory_episode_reply, ("id", "incoming"), ()),
    "partner.behaviors.state": (PartnerService.behaviors_state, (), ()),
    "partner.behaviors.configure": (
        PartnerService.behaviors_configure,
        ("id", "enabled", "autoEnabled", "postToChat", "triggerMode", "intervalMinutes",
         "randomMinMinutes", "randomMaxMinutes", "dailyTimes", "dailyLimit"),
        (),
    ),
    "partner.behaviors.run": (PartnerService.behaviors_run, ("id", "requestId"), ("target",)),
    "partner.behaviors.tick": (PartnerService.behaviors_tick, (), ()),
    "partner.behaviors.live": (PartnerService.behaviors_live, (), ()),
    "partner.behaviors.settings": (PartnerService.behaviors_settings, (), ("interests", "quietStart", "quietEnd")),
    "partner.identity.save": (PartnerService.identity_save, ("name", "personality"), ("examples", "avatarPixels")),
    "partner.connections": (PartnerService.connections, (), ()),
    "partner.connection.source": (PartnerService.select_source, ("source",), ()),
    "partner.connection.select": (PartnerService.select_connection, ("id",), ()),
    "partner.connection.upsert": (PartnerService.upsert_connection, ("id", "create", "name", "baseUrl", "model"), ("apiKey",)),
    "partner.inference.set": (PartnerService.set_inference_mode, ("inferenceMode",), ()),
    "partner.catalog": (PartnerService.catalog, ("id",), ()),
    "partner.models": (PartnerService.models, ("baseUrl",), ("apiKey", "profileId")),
    "partner.models.result": (PartnerService.models_result, ("id",), ()),
    "partner.connection.shared.models": (PartnerService.shared_models, (), ()),
    "partner.connection.shared.model": (PartnerService.shared_select_model, ("model",), ()),
    "partner.bilibili.account": (PartnerService.bili_account_status, (), ("refresh",)),
    "partner.bilibili.qr.start": (PartnerService.bili_qr_start, (), ()),
    "partner.bilibili.qr.poll": (PartnerService.bili_qr_poll, ("qrcodeKey",), ()),
    "partner.bilibili.cookie.save": (PartnerService.bili_cookie_save, ("cookie",), ()),
    "partner.bilibili.logout": (PartnerService.bili_logout, (), ()),
    "partner.bilibili.auto.save": (PartnerService.bili_auto_save, (), ("autoLike", "autoFav", "autoComment", "autoReply", "autoInboxReply", "replyQuota", "minScore", "defaultFavId", "favFolderName")),
    "partner.bilibili.folder.ensure": (PartnerService.bili_folder_ensure, ("title",), ()),
    "partner.bilibili.like": (PartnerService.bili_like, ("episodeId", "liked"), ()),
    "partner.bilibili.favorite": (PartnerService.bili_favorite, ("episodeId", "favorited"), ("mediaId",)),
    "partner.bilibili.comments": (PartnerService.bili_comments, ("episodeId",), ()),
    "partner.bilibili.comment": (PartnerService.bili_comment, ("episodeId", "message"), ("root", "parent", "replyToAuthor")),
    "partner.bilibili.reply.draft": (PartnerService.bili_reply_draft, ("episodeId", "incoming"), ()),
    "partner.bilibili.verify": (PartnerService.bili_verify, ("episodeId",), ()),
    "partner.bilibili.stream": (PartnerService.bili_stream, ("episodeId",), ()),
    "partner.bilibili.open": (PartnerService.bili_open, ("episodeId",), ()),
    "partner.bilibili.cover": (PartnerService.bili_cover, ("episodeId",), ()),
    "partner.acfun.account": (PartnerService.acfun_account_status, (), ("refresh",)),
    "partner.acfun.qr.start": (PartnerService.acfun_qr_start, (), ()),
    "partner.acfun.qr.poll": (PartnerService.acfun_qr_poll, ("qrLoginToken", "qrLoginSignature"), ("stage",)),
    "partner.acfun.cookie.save": (PartnerService.acfun_cookie_save, ("cookie",), ()),
    "partner.acfun.logout": (PartnerService.acfun_logout, (), ()),
    "partner.acfun.auto.save": (PartnerService.acfun_auto_save, (), ("autoBanana", "bananaCount", "autoComment", "autoReply", "autoPost", "replyQuota", "minScore")),
    "partner.acfun.banana": (PartnerService.acfun_banana, ("episodeId",), ("count",)),
    "partner.acfun.comments": (PartnerService.acfun_comments, ("episodeId",), ()),
    "partner.acfun.comment": (PartnerService.acfun_comment, ("episodeId", "message"), ("replyTo", "replyToAuthor")),
    "partner.acfun.reply.draft": (PartnerService.acfun_reply_draft, ("episodeId", "incoming"), ()),
    "partner.acfun.post.draft": (PartnerService.acfun_post_draft, (), ("topicHint", "episodeId")),
    "partner.acfun.post": (PartnerService.acfun_post, ("content",), ("visibleForFans", "episodeId")),
    "partner.acfun.open": (PartnerService.acfun_open, ("episodeId",), ()),
}


def register(registry: MethodRegistry) -> None:
    service = None

    def make_handler(fn, required, optional):
        def invoke(params):
            nonlocal service
            if set(required) - params.keys() or params.keys() - set(required + optional):
                raise ProtocolError("INVALID_PARAMS", "虚拟伙伴请求字段不匹配。")
            try:
                if service is None:
                    directory = Path(os.environ.get("OPENDESK_MODULE_DATA_DIR", ""))
                    if not directory.is_absolute():
                        raise ProtocolError("DATA_DIRECTORY", "宿主未提供虚拟伙伴数据目录。")
                    service = PartnerService(PartnerBrain(directory), Connection(directory), BilibiliAccount(directory), AcfunAccount(directory))
                    atexit.register(service.close)
                return MethodResult(fn(service, params))
            except (ProviderError, StoreError, BilibiliAccountError, AcfunAccountError) as exc:
                raise ProtocolError(exc.code, str(exc)) from None
            except (OSError, sqlite3.Error):
                raise ProtocolError("PARTNER_STORAGE", "无法访问伙伴本地记忆库，请检查目录权限与空间。") from None
        return invoke

    for name, spec in METHODS.items():
        registry.register(name, make_handler(*spec))
