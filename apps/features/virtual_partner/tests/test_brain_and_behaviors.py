from contextlib import closing
from datetime import datetime
from pathlib import Path
import random
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from opendesk_worker.protocol import ProtocolError

from apps.features.virtual_partner.backend import bilibili
from apps.features.virtual_partner.backend.memory import FIRST_DELAY_MS, PartnerBrain
from apps.features.virtual_partner.backend.records import StoreError
from apps.features.virtual_partner.backend.service import PartnerService

VIDEO_A = {
    "bvid": "BV1xx411c7mD",
    "title": "水彩雨景速写教程",
    "author": "画室笔记",
    "description": "讲解水彩雨天窗面晕染与纸张折痕光影层次的实用步骤。",
}
VIDEO_B = {
    "bvid": "BV1uv411c7mE",
    "title": "纸张折痕与留白实验",
    "author": "材料研究室",
    "description": "测试不同水彩纸张折痕在侧光下的显色变化。",
}


def ts(y, m, d, h=0, mi=0):
    return int(datetime(y, m, d, h, mi).timestamp() * 1000)


class FakeConnection:
    def __init__(self, reply_fn=None):
        self.ready = True
        self.reply_fn = reply_fn or (lambda *a, **k: "默认回复")
        self.calls = []

    def public(self):
        return {"baseUrl": "https://fixture.invalid/v1", "model": "test-model", "hasKey": self.ready, "ready": self.ready, "source": "private"}

    def draft_target(self):
        return ("active", "https://fixture.invalid/v1", "test-model", "opaque") if self.ready else None

    def reply(self, instructions, memory, history, on_delta, cancelled, *, expected_target=None):
        self.calls.append((instructions, memory, history))
        out = self.reply_fn(instructions, memory, history)
        on_delta(out)
        return out


class PartnerBrainAndBehaviorsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now_ms = ts(2026, 12, 7, 14, 0)
        clock = patch("apps.features.virtual_partner.backend.memory._now", side_effect=lambda: self.now_ms)
        clock.start()
        self.addCleanup(clock.stop)
        self.conn = FakeConnection()
        self.brain = PartnerBrain(self.root, rng=random.Random(7))
        self.service = PartnerService(self.brain, self.conn)
        self.addCleanup(self.service.close)

    def wait_behavior_idle(self):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            t = self.service.runtime.active_behavior
            if t is None or (t.thread and not t.thread.is_alive()):
                return
            time.sleep(0.01)
        self.fail("Behavior thread did not finish in time")

    def test_three_tier_memory_core_locking_facts_supersede_and_hybrid_recall(self):
        # Core block editing, versioning, and lock enforcement
        saved = self.service.memory_core_save({"key": "user_profile", "content": "喜欢水彩画和独立游戏。", "locked": True})
        self.assertEqual(saved["block"]["version"], 2)
        self.assertTrue(saved["block"]["locked"])
        with self.assertRaises(StoreError) as locked_err:
            self.brain.save_core_block("user_profile", "伙伴尝试改写", updated_by="partner")
        self.assertEqual(locked_err.exception.code, "BLOCK_LOCKED")

        # Facts: upsert, supersede, and recall reinforcement
        old_fact = self.brain.upsert_fact(category="preference", subject="饮品", content="喜欢喝拿铁", importance=6)
        new_fact = self.brain.upsert_fact(
            category="preference", subject="饮品", content="最近改喝手冲美式", importance=8, pinned=True, supersede_id=old_fact["id"]
        )
        active = self.brain.list_facts()
        self.assertEqual([f["id"] for f in active], [new_fact["id"]])

        ep = self.brain.add_episode(
            kind="note", title="周末画室", summary="准备画一幅雨天窗景水彩", detail="重点练留白", importance=8
        )
        recalled = self.brain.recall_context("周末画水彩喝点什么？")
        self.assertEqual(recalled["facts"][0]["id"], new_fact["id"])
        self.assertEqual(recalled["episodes"][0]["id"], ep["id"])
        # Recall count reinforced
        self.assertEqual(self.brain.get_episode(ep["id"])["recallCount"], 1)

        # Incompatible schema version rejected without overwriting
        self.service.close()
        with closing(sqlite3.connect(self.root / "brain.sqlite3")) as db, db:
            db.execute("PRAGMA user_version = 99")
        with self.assertRaises(StoreError) as schema_err:
            PartnerBrain(self.root)
        self.assertEqual(schema_err.exception.code, "DATA_SCHEMA")

    def test_chat_remember_command_and_streaming_reply_with_memory_context(self):
        boot = self.service.bootstrap({})
        tid = boot["currentTopicId"]
        # Offline remember command creates pinned semantic fact
        self.conn.ready = False
        self.service.chat_send({"topicId": tid, "text": "记住：我最喜欢浅青色", "requestId": "req-mem"})
        self.assertTrue(any("浅青色" in f["content"] and f["pinned"] for f in self.brain.list_facts()))

        # Chat turn pulls recalled facts into model prompt
        self.conn.ready = True
        self.conn.reply_fn = lambda *_: "浅青色很适合做柔和的背景！"
        sent = self.service.chat_send({"topicId": tid, "text": "帮我挑一个我喜欢的颜色", "requestId": "req-chat"})
        self.service.runtime.active_reply.thread.join(3)
        polled = self.service.chat_poll({"id": sent["id"]})
        self.assertEqual(polled["status"], "completed")
        self.assertIn("浅青色", polled["text"])
        self.assertTrue(any("浅青色" in item for item in self.conn.calls[-1][1]))

    def test_bilibili_explore_followup_evaluation_reply_and_forget_lifecycle(self):
        self.conn.reply_fn = lambda inst, _mem, _hist: (
            '{"draft":"晕染步骤讲得很透彻！",'
            '"evaluation":{"score":5,"assessment":"演示清晰、干货足","likeIntent":true},'
            '"share":"刚去 B 站逛到一条《水彩雨景速写教程》，演示窗面晕染非常清晰！",'
            '"goal":{"subject":"折痕","content":"不同水彩纸张的折痕显色有什么区别？"},'
            '"mood":"好奇"}'
            if "公开列表读到一条视频" in inst else
            '{"action":"continue","bvid":"BV1uv411c7mE"}'
            if "待查的好奇念头" in inst else
            '{"draft":"留白那一步建议用细勾线笔。"}'
        )
        with (patch.object(bilibili, "discover_videos", return_value=[VIDEO_A, VIDEO_B]),
              patch.object(bilibili, "read_video", side_effect=lambda bvid: VIDEO_A if bvid == VIDEO_A["bvid"] else VIDEO_B)):
            # 1. Manual run bilibili_explore
            run1 = self.service.behaviors_run({"id": "bilibili_explore", "requestId": "b-1"})
            self.assertEqual(run1["status"], "running")
            self.wait_behavior_idle()

            boot = self.service.bootstrap({})
            proactive = [m for m in boot["messages"] if m["kind"] == "proactive"]
            self.assertEqual(len(proactive), 1)
            ep_id = proactive[0]["episodeId"]
            self.assertIsNotNone(ep_id)
            self.assertEqual(proactive[0]["episode"]["evaluation"]["partnerScore"], 5)
            self.assertTrue(proactive[0]["episode"]["evaluation"]["partnerLikeIntent"])
            self.assertEqual(len(self.brain.active_goals()), 1)

            # 2. User likes, rates, and comments on the Bilibili episode
            evaluated = self.service.memory_episode_evaluate({"id": ep_id, "liked": True, "score": 4, "note": "周末试试"})
            ev = evaluated["episode"]["evaluation"]
            self.assertTrue(ev["userLiked"])
            self.assertEqual(ev["userScore"], 4)
            self.assertEqual(ev["userNote"], "周末试试")

            # 3. Draft a reply to an incoming comment -> posts proactive update
            rep = self.service.memory_episode_reply({"id": ep_id, "incoming": "留白该用什么笔？"})
            self.assertEqual(rep["reply"]["status"], "draft")
            self.assertEqual(len([m for m in self.service.bootstrap({})["messages"] if m["kind"] == "proactive"]), 2)

            # 4. Run bilibili_followup -> finds VIDEO_B, fulfills goal, posts followup share
            run2 = self.service.behaviors_run({"id": "bilibili_followup", "requestId": "f-1"})
            self.assertEqual(run2["status"], "running")
            self.wait_behavior_idle()
            self.assertEqual(self.brain.active_goals(), [])
            self.assertEqual(len([m for m in self.service.bootstrap({})["messages"] if m["kind"] == "proactive"]), 3)

            # 5. Archiving/forgetting episode cleans its proactive chat messages & blocks re-read
            self.service.memory_episode_archive({"id": ep_id})
            self.assertTrue(self.brain.is_ref_seen(VIDEO_A["bvid"]))
            remaining_ep_ids = [m["episodeId"] for m in self.service.bootstrap({})["messages"] if m["kind"] == "proactive"]
            self.assertNotIn(ep_id, remaining_ep_ids)

    def test_memory_consolidate_proactive_checkin_and_quiet_hours_heartbeat(self):
        self.brain.add_episode(kind="note", title="开发进度", summary="今天重构了 MokuDesk 虚拟伙伴", importance=7)
        self.conn.reply_fn = lambda inst, _mem, _hist: (
            '{"facts":[{"category":"fact","subject":"工程","content":"用户正在重构 MokuDesk 虚拟伙伴","importance":8}],'
            '"reflection":"今天一起把伙伴的大脑理清了，记忆分层清晰了很多。",'
            '"userProfileUpdate":"热爱桌面工具与 AI 伙伴重构的开发者。",'
            '"relationshipUpdate":"已经从初见成长为一起打磨工具台的默契搭档。",'
            '"mood":"开心","focus":"虚拟伙伴新架构"}'
            if "记忆整理与反思" in inst else
            "嗨，刚刚整理完记忆，感觉新架构清爽多了，现在进展顺利吗？"
        )
        # Run consolidation (keep autoEnabled off for this test so only proactive_checkin is due)
        self.service.behaviors_configure({
            "id": "memory_consolidate", "enabled": True, "autoEnabled": False, "postToChat": True,
            "triggerMode": "interval", "intervalMinutes": 60, "randomMinMinutes": 30, "randomMaxMinutes": 90,
            "dailyTimes": ["22:30"], "dailyLimit": 2,
        })
        self.service.behaviors_run({"id": "memory_consolidate", "requestId": "c-1"})
        self.wait_behavior_idle()
        blocks = {b["key"]: b for b in self.brain.core_blocks()}
        self.assertIn("开发者", blocks["user_profile"]["content"])
        self.assertIn("默契搭档", blocks["relationship"]["content"])
        self.assertEqual(blocks["relationship"]["updatedBy"], "partner")
        self.assertTrue(any("MokuDesk" in f["content"] for f in self.brain.list_facts()))
        self.assertEqual(self.brain.identity()["focus"], "虚拟伙伴新架构")
        self.assertTrue(any(e["kind"] == "reflection" for e in self.brain.list_episodes()))

        # Accumulating 5 unconsolidated episodes automatically triggers silent consolidation
        for idx in range(5):
            self.brain.add_episode(kind="note", title=f"见闻{idx}", summary=f"第 {idx} 条动态")
        self.assertTrue(self.service.runtime._maybe_trigger_auto_consolidation())
        self.wait_behavior_idle()
        self.assertEqual(len(self.brain.unconsolidated_episodes(10)), 0)

        # Enable proactive_checkin with daily time 15:00 and verify quiet-hours blocking
        self.service.behaviors_configure({
            "id": "proactive_checkin", "enabled": True, "autoEnabled": True, "postToChat": True,
            "triggerMode": "daily", "intervalMinutes": 120, "randomMinMinutes": 60, "randomMaxMinutes": 120,
            "dailyTimes": ["15:00"], "dailyLimit": 2,
        })
        # During quiet hours (23:30) -> tick must not dispatch anything
        self.now_ms = ts(2026, 12, 7, 23, 30)
        self.assertIsNone(self.service.behaviors_tick({})["startedId"])

        # Outside quiet hours at 15:00 next day -> tick dispatches proactive_checkin
        self.now_ms = ts(2026, 12, 8, 15, 0)
        tick = self.service.behaviors_tick({})
        self.assertEqual(tick["startedBehaviorId"], "proactive_checkin")
        self.wait_behavior_idle()
        msgs = self.service.bootstrap({})["messages"]
        self.assertTrue(any("新架构清爽多了" in m["text"] for m in msgs if m["kind"] == "proactive"))

    def test_proactive_flood_never_hides_earlier_direct_chat_messages(self):
        tid = self.brain.identity()["currentTopicId"]
        # Seed 3 direct user/assistant exchanges followed by 95 proactive outings
        for i in range(3):
            res = self.brain.begin_chat(tid, f"你好第 {i} 句", f"req-direct-{i}")
            self.brain.finish_reply(res["replyId"], "completed", f"回复第 {i} 句")
        for j in range(95):
            self.brain.post_proactive_message(f"第 {j} 条外出动态", topic_id=tid, refs={"kind": "bilibili"})

        page = self.brain.messages_page(tid)
        direct_in_page = [m for m in page["messages"] if m["kind"] != "proactive"]
        self.assertEqual(len(direct_in_page), 6)
        self.assertEqual(len(page["messages"]), 101)
        self.assertFalse(page["hasOlder"])
        # Sequence must remain strictly increasing with no gaps
        seqs = [m["seq"] for m in page["messages"]]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(seqs), len(set(seqs)))

    def configure_checkin(self, *, post_to_chat=True):
        self.service.behaviors_configure({
            "id": "proactive_checkin", "enabled": True, "autoEnabled": False, "postToChat": post_to_chat,
            "triggerMode": "interval", "intervalMinutes": 120, "randomMinMinutes": 60, "randomMaxMinutes": 120,
            "dailyTimes": ["15:00"], "dailyLimit": 2,
        })

    def test_checkin_stays_in_original_topic_and_retries_send_only_once(self):
        self.configure_checkin()
        original = self.brain.identity()["currentTopicId"]
        entered = threading.Event()
        release = threading.Event()
        greeting = "今天的速写画得怎么样？"

        def compose(*_):
            entered.set()
            if not release.wait(3):
                raise AssertionError("checkin was never released")
            return greeting

        self.conn.reply_fn = compose
        run = {"id": "proactive_checkin", "requestId": "checkin-1"}
        self.service.behaviors_run(run)
        try:
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.service.behaviors_run(run)["startedId"], run["requestId"])
            other = self.service.topic_create({"title": "其他话题"})["id"]
        finally:
            release.set()
        self.wait_behavior_idle()
        self.assertEqual(self.service.bootstrap({"topicId": other})["messages"], [])
        self.assertEqual(self.service.behaviors_run(run)["status"], "completed")
        self.assertEqual(len(self.conn.calls), 1)
        greeting_row, = self.service.bootstrap({"topicId": original})["messages"]
        self.assertEqual((greeting_row["kind"], greeting_row["refs"], greeting_row["text"]),
                         ("proactive", {"behaviorId": "proactive_checkin", "kind": "checkin"}, greeting))

        self.conn.reply_fn = lambda *_: "那就给我讲讲吧。"
        self.service.chat_send({"topicId": original, "requestId": "checkin-1", "text": "很顺利！"})
        self.service.runtime.active_reply.thread.join(3)
        self.assertIn({"role": "assistant", "text": "[伙伴主动分享] " + greeting}, self.conn.calls[-1][2])
        self.assertEqual([m["kind"] for m in self.service.bootstrap({"topicId": original})["messages"]],
                         ["proactive", "chat", "reply"])

    def test_checkin_opt_out_and_failed_generation_leave_chat_empty(self):
        self.configure_checkin(post_to_chat=False)
        run = {"id": "proactive_checkin", "requestId": "optional-checkin"}
        self.service.behaviors_run(run)
        self.wait_behavior_idle()
        self.assertEqual(self.conn.calls, [])
        self.assertFalse(self.brain.checkin_delivered(run["requestId"]))
        self.configure_checkin()
        self.conn.reply_fn = Mock(side_effect=OSError("fixture unavailable"))
        self.service.behaviors_run(run)
        self.wait_behavior_idle()
        self.assertEqual(self.service.bootstrap({})["messages"], [])
        self.assertFalse(self.brain.checkin_delivered(run["requestId"]))
        self.assertEqual(next(item for item in self.brain.behaviors_state()["items"]
                              if item["id"] == "proactive_checkin")["lastStatus"], "failed")
