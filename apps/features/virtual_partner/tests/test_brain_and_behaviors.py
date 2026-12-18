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

    def test_reopen_recovers_running_behavior_once_without_refunding_or_resending(self):
        self.configure_memory_auto()
        self.now_ms += FIRST_DELAY_MS + 1
        self.assertEqual(self.brain.reserve_due_behavior()[0], "memory_consolidate")
        self.brain.record_behavior_result("bilibili_inbox", "manual", "running", "执行中")
        self.brain.claim_inbox_event(42, "reply:33", sending=True, automatic=False)
        with self.assertRaises(StoreError) as busy:
            PartnerBrain(self.root)
        self.assertEqual(busy.exception.code, "PARTNER_IN_USE")
        self.service.close()
        for _ in range(2):
            with closing(PartnerBrain(self.root)) as brain:
                state = brain.behaviors_state()
                items = {item["id"]: item for item in state["items"]}
                self.assertEqual(items["memory_consolidate"]["lastStatus"], "interrupted")
                self.assertEqual(items["memory_consolidate"]["attemptsToday"], 1)
                self.assertIn("核对", items["bilibili_inbox"]["lastMessage"])
                self.assertEqual(brain.inbox_delivery(42, "reply:33")["status"], "unknown")
                self.assertEqual(sum(log["status"] == "interrupted" for log in state["logs"]), 2)
        self.brain = PartnerBrain(self.root)
        self.service = PartnerService(self.brain, self.conn)
        self.addCleanup(self.service.close)
        self.assertEqual(self.service.behaviors_run({"id": "memory_consolidate", "requestId": "retry"})["status"], "running")
        self.wait_behavior_idle()

    def test_reply_storage_outage_is_visible_and_next_send_recovers_without_replay(self):
        tid = self.brain.identity()["currentTopicId"]
        self.service.companion_control({"enabled": True, "paused": True})
        self.brain._db.execute("""CREATE TEMP TRIGGER fail_finish BEFORE UPDATE OF status ON messages
                                 WHEN OLD.status='running' BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        with patch.object(self.service.runtime.scheduler, "_maybe_trigger_auto_consolidation") as trigger:
            sent = self.service.chat_send({"topicId": tid, "text": "第一轮", "requestId": "req-fail"})
            self.service.runtime.active_reply.thread.join(3)
            result = self.service.chat_poll({"id": sent["id"]})
            self.assertEqual(result["status"], "failed")
            self.assertIn("存储", result["error"])
            message = next(m for m in self.service.bootstrap({})["messages"] if m["id"] == sent["id"])
            self.assertEqual(message["status"], "failed")
            self.assertIn("存储", message["text"])
            panel = self.service.companion_snapshot({"tick": False, "topicId": tid})
            self.assertIn("存储", panel["reply"]["error"])
            trigger.assert_not_called()
        self.brain._db.execute("DROP TRIGGER fail_finish")
        sent2 = self.service.chat_send({"topicId": tid, "text": "第二轮", "requestId": "req-recover"})
        self.service.runtime.active_reply.thread.join(3)
        self.assertEqual(self.service.chat_poll({"id": sent2["id"]})["status"], "completed")
        self.assertEqual(self.service.chat_poll({"id": sent["id"]})["status"], "failed")
        self.assertEqual(len(self.conn.calls), 2)

    def test_shutdown_holds_exclusive_connection_until_the_executor_exits(self):
        entered, release = threading.Event(), threading.Event()

        def blocked(job, post_to_chat):
            entered.set()
            release.wait(6)
            return "skipped", "结束", None

        with patch.object(self.service.runtime.bilibili_actions, "_do_bilibili_inbox", side_effect=blocked):
            self.service.behaviors_run({"id": "bilibili_inbox", "requestId": "inbox-exit"})
            self.assertTrue(entered.wait(2))
            job = self.service.runtime.active_behavior
            try:
                self.service.close()
                self.assertTrue(job.stop.is_set())
                with self.assertRaises(StoreError) as busy:
                    PartnerBrain(self.root)
                self.assertEqual(busy.exception.code, "PARTNER_IN_USE")
            finally:
                release.set()
                job.thread.join(2)
        with closing(PartnerBrain(self.root)) as reopened:
            item = next(i for i in reopened.behaviors_state()["items"] if i["id"] == "bilibili_inbox")
            self.assertEqual(item["lastStatus"], "interrupted")

    def test_reply_acknowledgement_cannot_cross_topics_or_changed_content(self):
        first = self.brain.identity()["currentTopicId"]
        second = self.brain.create_topic("第二话题")["id"]
        req = {"topicId": first, "text": "原文", "requestId": "same-id"}
        sent = self.service.chat_send(req)
        self.service.runtime.active_reply.thread.join(3)
        self.assertEqual(self.service.chat_send(req)["id"], sent["id"])
        for change in ({"topicId": second}, {"text": "新草稿"}, {"text": "记住：新草稿"}):
            with self.subTest(change=change), self.assertRaises(StoreError):
                self.service.chat_send({**req, **change})
        self.assertEqual(len(self.conn.calls), 1)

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

        # Manual-only consolidation must leave accumulated episodes alone.
        for idx in range(5):
            self.brain.add_episode(kind="note", title=f"见闻{idx}", summary=f"第 {idx} 条动态")
        self.assertFalse(self.service.runtime.scheduler._maybe_trigger_auto_consolidation())
        self.assertEqual(len(self.brain.unconsolidated_episodes(10)), 5)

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

    def configure_memory_auto(self, **override):
        self.service.behaviors_configure({
            "id": "memory_consolidate", "enabled": True, "autoEnabled": True, "postToChat": True,
            "triggerMode": "interval", "intervalMinutes": 60, "randomMinMinutes": 30, "randomMaxMinutes": 90,
            "dailyTimes": ["22:30"], "dailyLimit": 1, **override,
        })

    def test_threshold_respects_consolidation_switches_quiet_hours_and_clock(self):
        for idx in range(5):
            self.brain.add_episode(kind="note", title=f"见闻{idx}", summary="待整理")
        runtime = self.service.runtime
        with patch.object(runtime.scheduler, "_launch_behavior") as launch:
            for enabled, auto, hour, desktop, paused in [
                (False, False, 14, False, False), (False, True, 14, False, False),
                (True, False, 14, False, False), (True, True, 23, False, False),
                (True, True, 14, True, False), (True, True, 14, True, True),
            ]:
                with self.subTest(enabled=enabled, auto=auto, hour=hour, desktop=desktop, paused=paused):
                    self.configure_memory_auto(enabled=enabled, autoEnabled=auto)
                    self.now_ms = ts(2026, 12, 7, hour, 30)
                    self.service.companion_control({"enabled": desktop, "paused": paused})
                    self.assertFalse(runtime.scheduler._maybe_trigger_auto_consolidation(cooldown_ms=0))
            launch.assert_not_called()
        self.assertEqual(self.conn.calls, [])

    def test_threshold_and_tick_share_one_atomic_budget(self):
        self.configure_memory_auto()
        for idx in range(5):
            self.brain.add_episode(kind="note", title=f"见闻{idx}", summary="待整理")
        self.now_ms += FIRST_DELAY_MS + 1
        runtime = self.service.runtime
        start = threading.Barrier(3)

        def trigger():
            start.wait(timeout=3)
            runtime.scheduler._maybe_trigger_auto_consolidation(cooldown_ms=0)

        with patch.object(runtime.scheduler, "_launch_behavior") as launch:
            threads = [threading.Thread(target=trigger) for _ in range(2)]
            for thread in threads:
                thread.start()
            start.wait(timeout=3)
            for thread in threads:
                thread.join(3)
                self.assertFalse(thread.is_alive())
            launch.assert_called_once()
            self.assertFalse(launch.call_args.kwargs["post_to_chat"])
            self.assertIsNone(runtime.scheduler.tick_behaviors()["startedId"])
            self.assertFalse(runtime.scheduler._maybe_trigger_auto_consolidation(cooldown_ms=0))
            launch.assert_called_once()
            item = next(i for i in self.brain.behaviors_state()["items"] if i["id"] == "memory_consolidate")
            self.assertEqual(item["attemptsToday"], 1)
            self.now_ms = ts(2026, 12, 8, 14)
            self.assertEqual(runtime.scheduler.tick_behaviors()["startedBehaviorId"], "memory_consolidate")
            self.assertFalse(runtime.scheduler._maybe_trigger_auto_consolidation(cooldown_ms=0))
            self.assertEqual(launch.call_count, 2)

    def test_allowed_threshold_runs_silently_once(self):
        self.configure_memory_auto()
        self.conn.reply_fn = lambda *_: '{"reflection":"记下了今天的见闻。","facts":[]}'
        for idx in range(5):
            self.brain.add_episode(kind="note", title=f"见闻{idx}", summary="待整理")
        self.assertTrue(self.service.runtime.scheduler._maybe_trigger_auto_consolidation())
        self.wait_behavior_idle()
        self.assertEqual(len(self.conn.calls), 1)
        self.assertEqual(self.brain.unconsolidated_episodes(10), [])
        self.assertFalse(any(m["kind"] == "proactive" for m in self.service.bootstrap({})["messages"]))
        item = next(i for i in self.brain.behaviors_state()["items"] if i["id"] == "memory_consolidate")
        self.assertEqual(item["attemptsToday"], 1)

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

    def test_desktop_uses_one_clock_respects_pause_and_returns_to_tab(self):
        self.service.behaviors_configure({
            "id": "proactive_checkin", "enabled": True, "autoEnabled": True, "postToChat": True,
            "triggerMode": "daily", "intervalMinutes": 60, "randomMinMinutes": 30, "randomMaxMinutes": 90,
            "dailyTimes": ["15:00"], "dailyLimit": 1,
        })
        self.conn.reply_fn = lambda *_: "来聊聊今晚的星星吧。"
        self.now_ms = ts(2026, 12, 7, 15, 0)
        control = {"enabled": True, "paused": False}
        preview = self.service.companion_snapshot({"tick": True})
        self.assertIn("每天最多 1 次", preview["summary"])
        self.assertEqual(preview["messages"], [])
        self.service.companion_control({**control, "paused": True})
        self.assertIsNone(self.service.behaviors_tick({})["startedId"])
        self.service.companion_snapshot({"tick": True})
        self.assertEqual(self.conn.calls, [])
        with patch.object(self.brain, "reserve_due_behavior", wraps=self.brain.reserve_due_behavior) as reserve:
            self.service.companion_control(control)
            self.service.companion_snapshot({"tick": False})
            reserve.assert_not_called()
            self.service.companion_snapshot({"tick": True})
            self.wait_behavior_idle()
            self.service.companion_control(control)
            state = self.service.companion_snapshot({"tick": True})
            reserve.assert_called_once()
        self.assertEqual(len(self.conn.calls), 1)
        greeting, = state["events"]
        self.assertEqual(greeting["kind"], "proactive")
        self.assertEqual(greeting["id"], state["messages"][0]["id"])
        self.assertEqual(greeting["topicId"], state["topicId"])
        self.service.companion_control({"enabled": False, "paused": False})
        self.assertEqual(self.service.companion_snapshot({"tick": False})["events"], [])
        self.now_ms = ts(2026, 12, 8, 15, 0)
        self.assertEqual(self.service.behaviors_tick({})["startedBehaviorId"], "proactive_checkin")
        self.wait_behavior_idle()
        self.assertEqual(len(self.conn.calls), 2)

    def test_desktop_send_preserves_tab_topic_and_expires_reading_presence(self):
        first = self.brain.identity()["currentTopicId"]
        second = self.brain.create_topic("第二个话题")["id"]
        payload = {"topicId": first, "text": "在做什么呢？", "requestId": "desktop-chat"}
        with self.assertRaisesRegex(ProtocolError, "开启智能陪伴"):
            self.service.companion_send(payload)
        self.service.companion_control({"enabled": True, "paused": True})
        hold = threading.Event()
        ready = threading.Event()

        def fake_stream(_connection, _ctx, on_delta, _cancel):
            on_delta("我在")
            ready.set()
            hold.wait(3)
            return "我在看星星。"

        with patch("apps.features.virtual_partner.backend.chat.cognition.stream_chat_reply", side_effect=fake_stream):
            sent = self.service.companion_send(payload)
            try:
                self.assertTrue(ready.wait(2))
                self.assertEqual(self.service.companion_snapshot({"topicId": first, "tick": False})["reply"]["text"], "我在")
                self.assertIsNone(self.service.bootstrap({})["activeReply"])
                self.assertEqual(self.service.bootstrap({})["currentTopicId"], second)
                self.assertIsNone(self.service.companion_snapshot({"tick": False})["reply"])
                with self.assertRaises(StoreError) as busy:
                    self.service.chat_send({"topicId": second, "text": "来自主窗口", "requestId": "tab-race"})
                self.assertEqual(busy.exception.code, "PARTNER_BUSY")
            finally:
                hold.set()
            self.service.runtime.active_reply.thread.join(3)
        self.assertEqual(self.service.companion_send(payload)["id"], sent["id"])
        with patch("apps.features.virtual_partner.backend.companion.monotonic", return_value=20):
            focus = self.service.desktop_presence({"topicId": first, "reading": True})
            self.assertEqual(focus["messageId"], sent["id"])
            snap = self.service.companion_snapshot({"topicId": first, "tick": False})
            self.assertEqual(snap["readingTopicId"], first)
            self.assertEqual([msg["role"] for msg in snap["messages"]], ["user", "assistant"])
            self.assertEqual(snap["events"][0]["kind"], "reply")
        with patch("apps.features.virtual_partner.backend.companion.monotonic", return_value=26):
            self.assertIsNone(self.service.companion_snapshot({"tick": False})["readingTopicId"])

    def test_desktop_live_and_completed_outing_share_id_and_allow_only_known_source(self):
        self.service.companion_control({"enabled": True, "paused": False})
        hold = threading.Event()
        ready = threading.Event()
        url = "https://www.bilibili.com/video/BV1xx411c7mD/"

        def explore(job, *_):
            job.note(1, "真实浏览", item_title=VIDEO_A["title"])
            ready.set()
            hold.wait(3)
            ep = self.brain.add_episode(kind="bilibili", title=VIDEO_A["title"], summary="一起画画吧",
                                        source_url=url, meta={"bvid": VIDEO_A["bvid"]})
            self.brain.post_proactive_message("一起画画吧", episode_id=ep["id"], refs={"kind": "bilibili"})
            return "completed", "完成", ep["id"]

        with patch.object(self.service.runtime.bilibili_actions, "_do_bilibili_explore", side_effect=explore):
            self.service.behaviors_run({"id": "bilibili_explore", "requestId": "fixture", "target": VIDEO_A["bvid"]})
            try:
                self.assertTrue(ready.wait(2))
                live = self.service.companion_snapshot({"tick": False})["live"]
                self.assertEqual(live["kind"], "outing")
                self.assertEqual(live["stage"], "逛 B 站 · 观看中")
            finally:
                hold.set()
            self.wait_behavior_idle()
        done, = self.service.companion_snapshot({"tick": False})["events"]
        self.assertEqual(done["id"], live["id"])
        self.assertEqual(done["kind"], "assigned")
        self.assertTrue(done["shared"])
        self.assertEqual(done["url"], url)
        self.assertTrue(done["media"]["inline"])
        self.assertEqual(done["media"], self.service.companion_snapshot({"tick": False})["messages"][-1]["media"])
        self.service.runtime.bili_account = Mock()
        with patch("apps.features.virtual_partner.backend.bilibili_actions.open_canonical_bili_url") as opener:
            with self.assertRaises(ProtocolError):
                self.service.companion_source({"url": url + "?bad"})
            self.service.companion_source({"url": url})
            opener.assert_called_once_with(url)
            self.brain.archive_episode(done["episodeId"])
            with self.assertRaises(ProtocolError):
                self.service.companion_source({"url": url})

    def test_desktop_chat_media_is_scoped_on_demand_even_outside_recent_logs(self):
        self.service.companion_control({"enabled": True, "paused": True})
        cover = "data:image/png;base64,aGVsbG8="
        ep = self.brain.add_episode(kind="followup", title="星轨", summary="测试",
                                    source_url="https://www.bilibili.com/video/BV1xx411c7mD/",
                                    meta={"bvid": VIDEO_A["bvid"], "durationText": "05:08",
                                          "views": 123, "coverDataUrl": cover, "goalContent": "私有念头"})
        req = {"episodeId": ep["id"], "action": "cover"}
        with self.assertRaises(ProtocolError):
            self.service.companion_media(req)
        self.brain.post_proactive_message("一起看", episode_id=ep["id"], refs={"kind": "followup"})
        data = self.service.companion_snapshot({"tick": False})
        self.assertNotIn(cover, str(data))
        self.assertNotIn("私有念头", str(data))
        self.assertEqual(data["messages"][-1]["media"]["views"], 123)
        self.assertEqual(self.service.companion_media(req)["coverDataUrl"], cover)
        with patch.object(self.service.runtime.bilibili_actions, "bili_stream", return_value={
            "streamUrl": "http://127.0.0.1:8080/stream/" + "a"*32 + ".mp4", "quality": "高清", "secret": "hidden",
        }) as stream:
            result = self.service.companion_media({**req, "action": "stream"})
            self.assertEqual(set(result), {"quality", "streamUrl"})
            stream.assert_called_once_with(ep["id"])
        self.brain.archive_episode(ep["id"])
        with self.assertRaises(ProtocolError):
            self.service.companion_media(req)
        self.assertFalse(any("media" in row for row in self.service.companion_snapshot({"tick": False})["messages"]))

    def test_desktop_article_cannot_play_or_leak_an_untrusted_cover(self):
        self.service.companion_control({"enabled": True, "paused": True})
        ep = self.brain.add_episode(kind="acfun", title="文章", summary="测试",
                                    source_url="https://www.acfun.cn/a/ac123",
                                    meta={"contentType": "article", "acId": 123, "coverDataUrl": "https://example.invalid/"})
        self.brain.record_behavior_result("acfun_explore", "auto", "completed", "记录", episode_id=ep["id"])
        card = self.service.companion_snapshot({"tick": False})["events"][-1]["media"]
        self.assertEqual(card["type"], "article")
        self.assertFalse(card["inline"])
        for action in ("stream", "cover", "invalid"):
            with self.assertRaises(ProtocolError):
                self.service.companion_media({"episodeId": ep["id"], "action": action})
        with patch.object(self.service.runtime.acfun_actions, "acfun_open", return_value={"opened": True, "url": "private"}):
            self.assertEqual(self.service.companion_media({"episodeId": ep["id"], "action": "open"}), {"opened": True})
        self.service.companion_control({"enabled": False, "paused": False})
        with self.assertRaises(ProtocolError):
            self.service.companion_media({"episodeId": ep["id"], "action": "open"})

    def test_desktop_filters_silent_runs_and_never_exposes_drafts_traces_or_memory(self):
        self.service.companion_control({"enabled": True, "paused": False})
        self.brain.record_behavior_result("bilibili_inbox", "auto", "skipped", "没有消息")
        self.brain.record_behavior_result("proactive_checkin", "auto", "skipped", "决定保持安静")
        self.assertEqual(self.service.companion_snapshot({"tick": False})["events"], [])
        self.brain.record_behavior_result("memory_consolidate", "auto", "completed", "私有记忆")
        self.brain.record_behavior_result("acfun_explore", "auto", "failed", "私有请求地址")
        for behavior, meta in (
            ("bilibili_inbox", {"replies": [{"status": "draft", "draft": "私有草稿"}]}),
            ("bilibili_inbox", {"remoteActions": {"comments": [{"verification": {"status": "self_only"}}]}}),
            ("bilibili_followup", {"goalContent": "私有念头"}),
            ("acfun_explore", {"remoteActions": {"comments": [{"verification": {"status": "submitted"}}]}}),
        ):
            ep = self.brain.add_episode(kind="bilibili", title="星空", summary="私有资料" if behavior != "acfun_explore" else "感想",
                                        meta=meta, detail="私有轨迹")
            self.brain.record_behavior_result(behavior, "auto", "completed", "私有记录", episode_id=ep["id"])
        self.brain.post_proactive_message("私有草稿", refs={"kind": "reply_draft"})
        self.brain.post_proactive_message("私有记忆", refs={"kind": "reflection"})
        data = self.service.companion_snapshot({"tick": False})
        self.assertNotIn("私有", str(data))
        self.assertEqual({e["kind"] for e in data["events"]}, {"memory", "error", "draft", "thought", "receipt", "share"})
        self.assertIn("仅自己可见", str(data["events"]))
        share, = [e for e in data["events"] if e["kind"] == "share"]
        self.assertIn("公开状态未确认", share["text"])
        self.assertFalse(share["shared"])
        self.assertNotIn("messageId", share)

    def test_desktop_validates_parameters_and_bounds_history(self):
        for p in ({"enabled": "true", "paused": False}, {"enabled": True, "paused": 1}):
            with self.assertRaises(ProtocolError):
                self.service.companion_control(p)
        self.service.companion_control({"enabled": True, "paused": False})
        with self.assertRaises(ProtocolError):
            self.service.companion_snapshot({"tick": "yes"})
        for n in range(60):
            self.brain.post_proactive_message("星" * 1800, refs={"kind": "checkin"})
            self.now_ms += 1
        result = self.service.companion_snapshot({"tick": False})
        self.assertEqual(len(result["events"]), 20)
        self.assertLessEqual(sum(len(m["text"]) for m in result["messages"]), 32_000)
        times = [e["at"] for e in result["events"]]
        self.assertEqual(times, sorted(times))
        self.assertEqual(times[-1], self.now_ms - 1)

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

    def test_bootstrap_and_memory_overview_bound_inline_covers_below_transport_limit(self):
        import io
        from opendesk_worker.protocol import MAX_RESPONSE_BYTES, success_response, write_response

        big_cover = "data:image/webp;base64," + ("A" * 180_000)
        ep_ids = []
        for idx in range(20):
            is_acfun = idx % 2 == 1
            ep = self.brain.add_episode(
                kind="acfun" if is_acfun else "bilibili",
                title=f"大容量封面情景 {idx}",
                summary="包含大封面缩略图的自主见闻",
                detail="正文详情",
                source_url=f"https://www.acfun.cn/v/ac{1000 + idx}" if is_acfun else f"https://www.bilibili.com/video/BV1test0000{idx:02d}/",
                source_ref=f"ac{1000 + idx}" if is_acfun else f"BV1test0000{idx:02d}",
                meta={
                    "platform": "acfun" if is_acfun else "bilibili",
                    "contentType": "video",
                    "acId": 1000 + idx if is_acfun else None,
                    "bvid": None if is_acfun else f"BV1test0000{idx:02d}",
                    "coverDataUrl": big_cover,
                },
            )
            ep_ids.append(ep["id"])
            self.brain.post_proactive_message(f"主动分享第 {idx} 条", episode_id=ep["id"])

        boot = self.service.bootstrap({})
        boot_buf = io.BytesIO()
        write_response(boot_buf, success_response("boot-1", boot))
        self.assertLess(len(boot_buf.getvalue()), MAX_RESPONSE_BYTES)

        # Newest card keeps inline cover; oldest card omits inline cover from bulk payload
        self.assertEqual(boot["messages"][-1]["episode"]["meta"].get("coverDataUrl"), big_cover)
        self.assertNotIn("coverDataUrl", boot["messages"][0]["episode"]["meta"])

        # Memory overview is also bounded below MAX_RESPONSE_BYTES
        mem = self.service.memory_overview({})
        mem_buf = io.BytesIO()
        write_response(mem_buf, success_response("mem-1", mem))
        self.assertLess(len(mem_buf.getvalue()), MAX_RESPONSE_BYTES)
        self.assertEqual(mem["episodes"][0]["meta"].get("coverDataUrl"), big_cover)
        self.assertNotIn("coverDataUrl", mem["episodes"][-1]["meta"])

        # Both oldest Bilibili and oldest AcFun covers remain preserved in SQLite and lazy-load via bili_cover
        self.assertEqual(self.service.bili_cover({"episodeId": ep_ids[0]})["coverDataUrl"], big_cover)
        self.assertEqual(self.service.bili_cover({"episodeId": ep_ids[1]})["coverDataUrl"], big_cover)
