"""AcFun exploration and explicit interactions."""
from __future__ import annotations

import random
import threading
from typing import TYPE_CHECKING

from opendesk_worker.protocol import ProtocolError

from . import cognition, compliance
from .acfun_account import (
    AcfunAccountError,
    _is_generic_acfun_cover,
    fetch_acfun_cover_data_url,
    fetch_acfun_page_cover_url,
    open_canonical_acfun_url,
    parse_acfun_target,
)
from .memory import default_evaluation
from .provider import ProviderError
from .recommendations import pick_candidate
from .records import StoreError, _checked, _now
from .jobs import ActiveBehavior

if TYPE_CHECKING:
    from .runtime import PartnerRuntime


class AcfunActions:
    def __init__(self, runtime: PartnerRuntime):
        self.runtime = runtime
        self.brain = runtime.brain
        self.connection = runtime.connection

    def _do_acfun_explore(
        self, job: ActiveBehavior, post_to_chat: bool, target_ref: str | None, target_kind: str | None
    ) -> tuple[str, str, str | None]:
        if self.runtime.acfun_account is None:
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
                [("AcFun 文章区", lambda: self.runtime.acfun_account.discover_articles(limit=12)), ("AcFun 热门视频榜", lambda: self.runtime.acfun_account.discover_videos(limit=15))]
                if prefer_article
                else [("AcFun 热门视频榜", lambda: self.runtime.acfun_account.discover_videos(limit=15)), ("AcFun 文章区", lambda: self.runtime.acfun_account.discover_articles(limit=12))]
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
                hit = pick_candidate(cands, ident["interests"], ident["personality"], allow_unmatched=False, source_label=label)
                if hit is not None:
                    picked_item, reason = hit
                    break
                any_hit = pick_candidate(cands, ident["interests"], ident["personality"], allow_unmatched=True, source_label=label)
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

        target = self.runtime._draft_target_safe()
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
        policy = self.runtime.acfun_account.auto_policy()
        if policy.get("loggedIn"):
            score = evaluation.get("partnerScore")
            min_score = int(policy.get("minScore", 4))
            high_score = type(score) is int and score >= min_score
            res_type = 3 if is_article else 2

            if policy.get("autoBanana") and (high_score or evaluation.get("partnerLikeIntent")):
                qty = max(1, min(5, int(policy.get("bananaCount", 1))))
                job.note(3, f"正在向 AcFun 稿件 ac{ac_id} 送出 {qty} 根香蕉…")
                try:
                    b_res = self.runtime.acfun_account.throw_banana(ac_id, resource_type=res_type, count=qty)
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
                        posted = self.runtime.acfun_account.post_comment(ac_id, draft_text, source_type=3)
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
                    listed = self.runtime.acfun_account.list_comments(ac_id, source_type=3, limit=8)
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
                                posted = self.runtime.acfun_account.post_comment(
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
                        pub = self.runtime.acfun_account.publish_moment(moment_draft)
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
        if self.runtime.acfun_account is None:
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
        res = self.runtime.acfun_account.throw_banana(ac_id, resource_type=res_type, count=count)

        def patch(meta: dict) -> dict:
            ra = dict(meta.get("remoteActions") or {})
            ra["bananas"] = int(ra.get("bananas") or 0) + res["count"] if not res.get("already") else max(int(ra.get("bananas") or 0), res["count"])
            ra["bananaAt"] = _now()
            ra.pop("lastError", None)
            meta["remoteActions"] = ra
            return meta

        updated = self.brain.update_episode_meta(episode_id, patch)
        try:
            acct = self.runtime.acfun_account.public(refresh=True)
        except AcfunAccountError:
            acct = self.runtime.acfun_account.public(refresh=False)
        return {"episode": updated, "result": res, "account": acct}

    def acfun_list_comments(self, episode_id: str) -> dict:
        _, ctype, ac_id = self._require_acfun_episode(episode_id)
        if ctype == "moment":
            raise ProtocolError("INVALID_TARGET", "动态帖暂不支持此评论列表查询。")
        return self.runtime.acfun_account.list_comments(ac_id, source_type=3, limit=10)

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
        res = self.runtime.acfun_account.post_comment(ac_id, message, source_type=3, reply_to_comment_id=reply_to)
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
        target = self.runtime._draft_target_safe()
        if target is None:
            raise ProtocolError("CONNECTION_REQUIRED", "请先配置可用模型连接，再让伙伴拟回复。")
        ident = self.brain.identity()
        draft = cognition.draft_reply_note(self.connection, target, ident, ep, clean_incoming, threading.Event())
        return {"draft": draft}

    def acfun_draft_post(self, topic_hint: str = "", episode_id: str | None = None) -> dict:
        target = self.runtime._draft_target_safe()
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
        if self.runtime.acfun_account is None:
            raise ProtocolError("ACFUN_UNAVAILABLE", "当前环境未启用 AcFun 模块。")
        pub = self.runtime.acfun_account.publish_moment(content, visible_for_fans=bool(visible_for_fans))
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
                "author": self.runtime.acfun_account.public().get("uname") or "AcFun",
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
