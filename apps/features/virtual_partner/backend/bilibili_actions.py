"""Bilibili exploration, inbox and explicit interactions."""
from __future__ import annotations

import random
import threading
from typing import TYPE_CHECKING
from uuid import uuid4

from opendesk_worker.protocol import ProtocolError

from . import bilibili, cognition, compliance
from .bilibili_account import BilibiliAccountError, InboxSubmission, open_canonical_bili_url, parse_article_id
from .memory import default_evaluation
from .provider import ProviderError
from .recommendations import pick_candidate
from .records import StoreError, _checked, _now, contains_keyword
from .jobs import ActiveBehavior

if TYPE_CHECKING:
    from .runtime import PartnerRuntime


class BilibiliActions:
    def __init__(self, runtime: PartnerRuntime):
        self.runtime = runtime
        self.brain = runtime.brain
        self.connection = runtime.connection

    def _discover_recommended_safe(self) -> list[dict]:
        if self.runtime.bili_account is None:
            return []
        try:
            return self.runtime.bili_account.discover_recommended_videos(ps=15)
        except BilibiliAccountError:
            return []

    def _discover_articles_safe(self) -> list[dict]:
        if self.runtime.bili_account is None:
            return []
        try:
            return self.runtime.bili_account.discover_articles(ps=12)
        except BilibiliAccountError:
            return []

    def _pick_unseen_bilibili(
        self, interests: list[str], personality: str, *, job: ActiveBehavior | None = None
    ) -> tuple[dict, str] | None:
        """Discover an unwatched video (popular/recommended) or column article (cv)."""
        popular_unseen: list[dict] = []
        rec_unseen: list[dict] = []
        art_unseen: list[dict] = []
        has_acct = self.runtime.bili_account is not None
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
            picked = pick_candidate(items, interests, personality, allow_unmatched=False, source_label=label)
            if picked is not None:
                return picked[0], picked[1]

        if rec_unseen:
            picked = pick_candidate(
                rec_unseen, interests, personality, allow_unmatched=True, source_label="热门无匹配 · 转到 B 站推荐"
            )
            if picked is not None:
                return picked[0], picked[1]
        if art_unseen:
            picked = pick_candidate(
                art_unseen, interests, personality, allow_unmatched=True, source_label="转到 B 站专栏推荐"
            )
            if picked is not None:
                return picked[0], picked[1]
        if popular_unseen and not interests:
            picked = pick_candidate(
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
        if self.runtime.bili_account is None:
            return remote, aid
        try:
            policy = self.runtime.bili_account.auto_policy()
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
                like_res = self.runtime.bili_account.like_article(aid, liked=True) if (is_article and aid) else self.runtime.bili_account.like_video(bvid, liked=True)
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
                    fav = self.runtime.bili_account.favorite_article(aid, favorited=True)
                else:
                    fav_id = policy.get("defaultFavId")
                    if policy.get("favFolderName") and not fav_id:
                        acct = self.runtime.bili_account.ensure_fav_folder(policy["favFolderName"])
                        fav_id = acct.get("defaultFavId")
                    fav = self.runtime.bili_account.favorite_video(bvid, aid=aid, media_id=fav_id, favorited=True)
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
                    posted = self.runtime.bili_account.post_comment(bvid, draft_text, aid=aid, reply_type=reply_type)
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
                listed = self.runtime.bili_account.list_comments(bvid, aid=aid, reply_type=reply_type, limit=8)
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
                            posted = self.runtime.bili_account.post_comment(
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
            if cvid is None or self.runtime.bili_account is None:
                raise BilibiliAccountError("INVALID_TARGET", "无效的专栏文章编号。")
            return self.runtime.bili_account.read_article(cvid, fallback=fallback)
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
        if self.runtime.bili_account is not None:
            try:
                rich = self.runtime.bili_account.read_video_info(base["bvid"])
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

        target = self.runtime._draft_target_safe()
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
        if self.runtime.bili_account is None:
            return "skipped", "未启用 B 站账号模块。", None
        session = self.runtime.bili_account.inbox_session()
        if session is None:
            return "skipped", "请先在「设定与连接 → B 站账号」扫码或绑定 Cookie 后再检查回复与 @。", None
        target = self.runtime._draft_target_safe()
        if target is None:
            return "skipped", "未配置可用模型连接，无法评估并拟定安全回复。", None

        job.note(0, "正在检查 B 站收件箱的「回复我的」与「@ 我的」…", feed_source="B 站消息收件箱")
        inbox_items = self.runtime.bili_account.fetch_inbox(limit=12, session=session)
        if job.stop.is_set() or self.runtime.closed:
            return "skipped", "已停止检查 B 站收件箱。", None
        unhandled = []
        pending = []
        for item in inbox_items:
            receipt = self.brain.inbox_delivery(session.mid, item["inboxId"])
            if receipt is None:
                unhandled.append(item)
            elif receipt["status"] in ("unknown", "accepted"):
                pending.append(item["author"])
        notice = (f"此前有 {len(pending)} 条回复尚未确认（含 @{pending[0]}），请在 B 站核对，不会自动重发。"
                  if pending else "")
        if not unhandled:
            return "skipped", notice or "B 站收件箱里暂时没有新的未处理评论回复或 @。", None

        ident = self.brain.identity()
        automatic = job.trigger_source == "auto"
        replied_list: list[dict] = []
        drafted_list: list[dict] = []
        blocked_list: list[dict] = []
        errors: list[str] = []

        def claim(event_id: str, *, sending: bool = False) -> bool:
            with self.runtime.lock:
                if self.runtime.closed or job.stop.is_set() or (automatic and self.runtime.desktop_paused):
                    return False
                return self.brain.claim_inbox_event(session.mid, event_id, sending=sending, automatic=automatic)

        def record(event_id: str, status: str, rpid: int | None) -> None:
            with self.runtime.lock:
                if not self.runtime.closed:
                    self.brain.update_inbox_delivery(session.mid, event_id, status, rpid)

        for item in unhandled[:6]:
            if job.stop.is_set() or (len(replied_list) + len(drafted_list)) >= session.quota:
                break
            event_id = item["inboxId"]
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
                claim(event_id)
                continue

            # Layer 2: model-level safety evaluation + safe reply drafting
            job.note(2, f"正在为 @{item['author']} 的{tag}评估合规性并拟回复…")
            try:
                verdict = cognition.evaluate_and_reply_inbox(self.connection, target, ident, item, job.stop)
            except (ProviderError, StoreError) as exc:
                errors.append(f"模型评估失败：{exc}")
                continue
            if job.stop.is_set() or self.runtime.closed:
                break
            if not verdict["safe"] or not verdict["reply"]:
                blocked_list.append({"author": item["author"], "kind": tag, "incoming": item["message"][:80], "reason": verdict["reason"]})
                claim(event_id)
                continue

            # Layer 3: deterministic output hard gate (anti-ban / anti-echo / anti-link)
            ok_out, out_reason = compliance.check_outgoing_text(verdict["reply"], incoming=item["message"])
            if not ok_out:
                blocked_list.append({"author": item["author"], "kind": tag, "incoming": item["message"][:80], "reason": out_reason})
                claim(event_id)
                continue

            if session.auto_reply:
                job.note(3, f"正在回复 @{item['author']} 并向 B 站回查确认可见性…")
                try:
                    posted = self.runtime.bili_account.post_comment(
                        None,
                        verdict["reply"],
                        aid=item["oid"],
                        reply_type=item["businessId"],
                        root=item["root"],
                        parent=item["rpid"],
                        incoming_text=item["message"],
                        inbox=InboxSubmission(
                            session, len(replied_list),
                            lambda: claim(event_id, sending=True),
                            lambda status, rpid: record(event_id, status, rpid),
                        ),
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
                    if (posted.get("verification") or {}).get("status") in ("unknown", "not_found"):
                        errors.append(f"回复 @{item['author']} 已受理但尚未核实，请在 B 站核对，不会自动重发")
                        break
                except (BilibiliAccountError, OSError) as exc:
                    if self.runtime.closed:
                        return "skipped", "正在关闭，请在 B 站核对本轮回复。", None
                    receipt = self.brain.inbox_delivery(session.mid, event_id)
                    if receipt and receipt["status"] in ("unknown", "accepted"):
                        reason = "已受理但回查失败" if receipt["status"] == "accepted" else "发送结果未知"
                        errors.append(f"回复 @{item['author']} {reason}，请在 B 站核对，不会自动重发")
                    else:
                        errors.append(f"回复 @{item['author']} 未发送：{exc}")
                    break
            else:
                if not claim(event_id):
                    break
                drafted_list.append({
                    "id": uuid4().hex[:12],
                    "incoming": f"[{tag}] @{item['author']}（{item['title']}）：{item['message']}",
                    "draft": verdict["reply"],
                    "status": "draft",
                    "createdAt": _now(),
                })

        if self.runtime.closed or job.stop.is_set():
            return "skipped", "已停止，请在 B 站核对本轮回复。", None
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
            summary_bits.append(f"站方受理 {len(replied_list)} 条回复（{pub_cnt} 条已核实公开）")
        if drafted_list:
            summary_bits.append(f"拟好了 {len(drafted_list)} 条合规回复草稿（未自动发送）")
        if blocked_list:
            summary_bits.append(f"合规守卫拦截了 {len(blocked_list)} 条高风险或疑似诱导消息")
        if errors:
            summary_bits.append("需核对：" + "；".join(errors))
        if not summary_bits:
            return "skipped", "收件箱消息暂无需要回复的内容。", None

        title = f"B 站消息回复小册（{len(replied_list) + len(drafted_list)} 处理 · {len(blocked_list)} 拦截）"
        summary = "；".join(summary_bits) + "。" + notice
        ep = self.brain.add_episode(
            kind="bilibili",
            title=title,
            summary=summary,
            detail="\n".join(
                [f"站方已受理对 @{r['replyToAuthor']} 的回复：{r['text']}" for r in replied_list]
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
        return "failed" if errors else "completed", summary, ep["id"]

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

        target = self.runtime._draft_target_safe()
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

    # ---------- Authenticated Bilibili Remote Actions ----------

    def _require_bili_episode(self, episode_id: str) -> tuple[dict, str, str | None, int | None, int]:
        if self.runtime.bili_account is None:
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
        res = self.runtime.bili_account.like_article(aid, liked=liked) if (ctype == "article" and aid) else self.runtime.bili_account.like_video(bvid, liked=liked)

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
            self.runtime.bili_account.favorite_article(aid, favorited=favorited)
            if (ctype == "article" and aid)
            else self.runtime.bili_account.favorite_video(bvid, aid=aid, media_id=media_id, favorited=favorited)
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
        res = self.runtime.bili_account.list_comments(bvid, aid=aid, reply_type=reply_type, limit=8)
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
        res = self.runtime.bili_account.post_comment(bvid, message, aid=aid, reply_type=reply_type, root=root, parent=parent)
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
        report = self.runtime.bili_account.verify_video_actions(bvid, aid=aid, reply_type=reply_type, comments=existing_comments)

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
        info = self.runtime.bili_account.resolve_video_playurl(bvid)
        try:
            local_url = self.runtime.media_proxy.register(info["upstreamUrl"], referer=info["referer"])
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
            return self.runtime.acfun_actions.acfun_cover(episode_id)
        ep, ctype, bvid, aid, _ = self._require_bili_episode(episode_id)
        if ctype == "article" and aid:
            info = self.runtime.bili_account.read_article(aid)
        elif bvid:
            info = self.runtime.bili_account.read_video_info(bvid)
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

    def bili_draft_reply(self, episode_id: str, incoming: str) -> dict:
        clean_incoming = _checked(incoming, 800, "对方评论")
        ep = self.brain.get_episode(episode_id)
        if not ep:
            raise ProtocolError("NOT_FOUND", "找不到对应的情景记忆。")
        target = self.runtime._draft_target_safe()
        if target is None:
            raise ProtocolError("CONNECTION_REQUIRED", "请先配置可用模型连接，再让伙伴拟回复。")
        ident = self.brain.identity()
        draft = cognition.draft_reply_note(self.connection, target, ident, ep, clean_incoming, threading.Event())
        return {"draft": draft}
