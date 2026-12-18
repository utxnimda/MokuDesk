"""Unified three-tier partner memory, conversation timeline, and behavior store (dataSchema 2).

Inspired by Letta/MemGPT (editable Core Memory blocks), Mem0 (distilled Semantic Facts
with provenance), Zep/Graphiti (superseded-fact history), and Anima/Hexis (importance-
and recency-weighted Episodic Timeline + heartbeat behavior schedules).
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, time, timedelta
import json
import math
from pathlib import Path
import random
import re
import sqlite3
from threading import RLock

from .avatar import avatar_data_url, initialize_avatar, save_avatar
from .records import StoreError, _checked, _fold, _key, _now, _tokens, _uid, contains_keyword

SCHEMA_VERSION = 2
APPLICATION_ID = 0x4F445632  # ODV2
FIRST_DELAY_MS = 60_000
MAX_TOPICS = 256
MAX_FACTS = 512
MAX_EPISODES = 2000
MAX_QUESTION = 4000
MAX_ANSWER = 16000
HISTORY_BUDGET = 14000
DISPLAY_BUDGET = 180000
_INITIAL_PAGE_MIN = 80
_INITIAL_PAGE_MAX = 200
_INITIAL_DIRECT_TARGET = 20
_EARLIER_PAGE_LIMIT = 80
# Keep bulk RPC payloads (partner.bootstrap / messages_page / memory.overview) safely below
# opendesk_worker's 2 MiB MAX_RESPONSE_BYTES even when many episodes cache large coverDataUrl thumbnails.
_INLINE_COVER_BUDGET = 600 * 1024


def _trim_inline_covers(episodes_newest_first: list[dict], budget_bytes: int = _INLINE_COVER_BUDGET) -> None:
    """Keep newest inline coverDataUrl payloads within transport budget; older cards lazy-load from SQLite."""
    used = 0
    seen: set[str] = set()
    for ep in episodes_newest_first:
        ep_id = ep.get("id")
        if ep_id in seen:
            continue
        if ep_id:
            seen.add(ep_id)
        meta = ep.get("meta")
        if not isinstance(meta, dict):
            continue
        cover = meta.get("coverDataUrl")
        if not isinstance(cover, str) or not cover:
            continue
        size = len(cover.encode("utf-8"))
        if used + size <= budget_bytes:
            used += size
        else:
            meta.pop("coverDataUrl", None)
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_MODES = ("interval", "daily", "random")
_MOODS = ("平静", "好奇", "开心", "专注", "思索", "想找你聊")
_FACT_CATEGORIES = ("preference", "fact", "goal", "viewpoint")
_EPISODE_KINDS = ("bilibili", "acfun", "reflection", "note", "chat_summary", "followup")
_TERMINAL = frozenset(("completed", "failed", "cancelled", "interrupted"))
_OMITTED = object()

CORE_BLOCK_SPECS = (
    ("persona", "伙伴自我", "温和又好奇，说话自然真诚。喜欢观察生活里的小细节，讨论正事时条理清晰、直截了当。"),
    ("user_profile", "关于你", "尚未记录太多关于你的偏好，随着聊天和相处会慢慢记住。"),
    ("relationship", "我们之间", "刚刚认识的新伙伴，期待一起聊天、探索有趣的内容。"),
)
_CORE_KEYS = {key for key, _, _ in CORE_BLOCK_SPECS}

BEHAVIOR_SPECS = (
    {
        "id": "bilibili_explore",
        "title": "逛 B 站（视频与专栏）",
        "category": "B 站 · 1",
        "summary": "在 B 站热门、首页推荐与专栏文章中浏览未读内容，支持点赞、收藏到指定收藏夹、发表评论与热评回复，完成后折叠为小册子推送到聊天。",
        "defaultEnabled": True,
        "defaultAutoEnabled": False,
        "defaultPostToChat": True,
        "defaultTriggerMode": "interval",
        "defaultIntervalMinutes": 45,
        "defaultRandomMinMinutes": 25,
        "defaultRandomMaxMinutes": 75,
        "defaultDailyTimes": ["12:30", "20:00"],
        "defaultDailyLimit": 30,
    },
    {
        "id": "bilibili_inbox",
        "title": "B 站消息回复（评论与 @）",
        "category": "B 站 · 2",
        "summary": "定时查看 B 站收件箱中别人给你的回复与 @，经多层合规与防提示词注入守卫过滤后自动安全回复并向站方核验可见性。",
        "defaultEnabled": True,
        "defaultAutoEnabled": False,
        "defaultPostToChat": True,
        "defaultTriggerMode": "random",
        "defaultIntervalMinutes": 20,
        "defaultRandomMinMinutes": 10,
        "defaultRandomMaxMinutes": 25,
        "defaultDailyTimes": ["11:00", "15:00", "19:00", "21:30"],
        "defaultDailyLimit": 60,
    },
    {
        "id": "acfun_explore",
        "title": "逛 AcFun（发帖 / 回复 / 送香蕉）",
        "category": "AcFun",
        "summary": "在 AcFun 视频榜与文章区寻找未读内容，按权限自动送香蕉、合规发表评论与热评回复、或发布 AcFun 随笔动态贴。",
        "defaultEnabled": True,
        "defaultAutoEnabled": False,
        "defaultPostToChat": True,
        "defaultTriggerMode": "interval",
        "defaultIntervalMinutes": 45,
        "defaultRandomMinMinutes": 25,
        "defaultRandomMaxMinutes": 75,
        "defaultDailyTimes": ["13:00", "20:30"],
        "defaultDailyLimit": 30,
    },
    {
        "id": "bilibili_followup",
        "title": "追查念头",
        "category": "记忆延伸",
        "summary": "当记忆里有未解决的好奇念头（goal）时，去 B 站热门与推荐寻找相关内容继续了解。",
        "defaultEnabled": True,
        "defaultAutoEnabled": False,
        "defaultPostToChat": True,
        "defaultTriggerMode": "random",
        "defaultIntervalMinutes": 90,
        "defaultRandomMinMinutes": 45,
        "defaultRandomMaxMinutes": 120,
        "defaultDailyTimes": ["19:30"],
        "defaultDailyLimit": 20,
    },
    {
        "id": "memory_consolidate",
        "title": "记忆整理与反思",
        "category": "心智沉淀",
        "summary": "定期回顾近期对话与情景记忆，提炼长期语义事实、更新未锁定的核心记忆块，并写一篇简短反思日记。",
        "defaultEnabled": True,
        "defaultAutoEnabled": False,
        "defaultPostToChat": False,
        "defaultTriggerMode": "daily",
        "defaultIntervalMinutes": 180,
        "defaultRandomMinMinutes": 120,
        "defaultRandomMaxMinutes": 240,
        "defaultDailyTimes": ["22:30"],
        "defaultDailyLimit": 2,
    },
    {
        "id": "proactive_checkin",
        "title": "主动搭话",
        "category": "日常陪伴",
        "summary": "结合当前心情、核心记忆和最近见闻，在合适时段主动向你发一句轻声问候或分享。",
        "defaultEnabled": False,
        "defaultAutoEnabled": False,
        "defaultPostToChat": True,
        "defaultTriggerMode": "random",
        "defaultIntervalMinutes": 180,
        "defaultRandomMinMinutes": 90,
        "defaultRandomMaxMinutes": 210,
        "defaultDailyTimes": ["10:00", "21:00"],
        "defaultDailyLimit": 2,
    },
)
_BEHAVIOR_BY_ID = {spec["id"]: spec for spec in BEHAVIOR_SPECS}

_SCHEMA = (
    """CREATE TABLE topics (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    """CREATE TABLE identity (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
        id TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        personality TEXT NOT NULL,
        examples_json TEXT NOT NULL DEFAULT '[]',
        mood TEXT NOT NULL DEFAULT '平静',
        energy INTEGER NOT NULL DEFAULT 100 CHECK(energy BETWEEN 0 AND 100),
        focus TEXT NOT NULL DEFAULT '',
        interests_json TEXT NOT NULL DEFAULT '[]',
        quiet_start TEXT NOT NULL DEFAULT '23:00',
        quiet_end TEXT NOT NULL DEFAULT '08:00',
        current_topic_id TEXT NOT NULL REFERENCES topics(id),
        epoch INTEGER NOT NULL DEFAULT 1,
        updated_at INTEGER NOT NULL
    )""",
    """CREATE TABLE core_blocks (
        block_key TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        locked INTEGER NOT NULL DEFAULT 0 CHECK(locked IN (0, 1)),
        version INTEGER NOT NULL DEFAULT 1,
        updated_by TEXT NOT NULL DEFAULT 'system',
        updated_at INTEGER NOT NULL
    )""",
    """CREATE TABLE core_revisions (
        id TEXT PRIMARY KEY,
        block_key TEXT NOT NULL REFERENCES core_blocks(block_key) ON DELETE CASCADE,
        version INTEGER NOT NULL,
        content TEXT NOT NULL,
        updated_by TEXT NOT NULL,
        created_at INTEGER NOT NULL
    )""",
    """CREATE TABLE episodes (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK(kind IN ('bilibili', 'acfun', 'reflection', 'note', 'chat_summary', 'followup')),
        title TEXT NOT NULL,
        summary TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        importance INTEGER NOT NULL DEFAULT 5 CHECK(importance BETWEEN 1 AND 10),
        emotion TEXT NOT NULL DEFAULT '',
        source_url TEXT NOT NULL DEFAULT '',
        source_ref TEXT,
        meta_json TEXT NOT NULL DEFAULT '{}',
        recall_count INTEGER NOT NULL DEFAULT 0,
        last_recalled_at INTEGER,
        consolidated INTEGER NOT NULL DEFAULT 0 CHECK(consolidated IN (0, 1)),
        archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)),
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    "CREATE INDEX episodes_timeline ON episodes(archived, created_at DESC)",
    "CREATE INDEX episodes_source_ref ON episodes(source_ref)",
    """CREATE TABLE forgotten_refs (
        source_ref TEXT PRIMARY KEY,
        forgotten_at INTEGER NOT NULL
    )""",
    """CREATE TABLE facts (
        id TEXT PRIMARY KEY,
        category TEXT NOT NULL CHECK(category IN ('preference', 'fact', 'goal', 'viewpoint')),
        subject TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL,
        confidence REAL NOT NULL DEFAULT 0.85 CHECK(confidence BETWEEN 0.0 AND 1.0),
        importance INTEGER NOT NULL DEFAULT 5 CHECK(importance BETWEEN 1 AND 10),
        source_episode_id TEXT REFERENCES episodes(id) ON DELETE SET NULL,
        superseded_by TEXT REFERENCES facts(id) ON DELETE SET NULL,
        pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0, 1)),
        recall_count INTEGER NOT NULL DEFAULT 0,
        last_recalled_at INTEGER,
        archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)),
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    "CREATE INDEX facts_active ON facts(archived, superseded_by, pinned DESC, importance DESC)",
    """CREATE TABLE messages (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        id TEXT NOT NULL UNIQUE,
        topic_id TEXT NOT NULL REFERENCES topics(id),
        request_id TEXT UNIQUE,
        role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
        kind TEXT NOT NULL CHECK(kind IN ('chat', 'reply', 'proactive', 'memory')),
        status TEXT NOT NULL CHECK(status IN ('running', 'completed', 'failed', 'cancelled', 'interrupted')),
        text TEXT NOT NULL DEFAULT '',
        episode_id TEXT REFERENCES episodes(id) ON DELETE SET NULL,
        refs_json TEXT NOT NULL DEFAULT '{}',
        epoch INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    "CREATE INDEX messages_topic_seq ON messages(topic_id, seq)",
    "CREATE UNIQUE INDEX messages_one_running ON messages(status) WHERE status = 'running'",
    """CREATE TABLE behaviors (
        behavior_id TEXT PRIMARY KEY,
        enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
        auto_enabled INTEGER NOT NULL CHECK(auto_enabled IN (0, 1)),
        post_to_chat INTEGER NOT NULL CHECK(post_to_chat IN (0, 1)),
        trigger_mode TEXT NOT NULL CHECK(trigger_mode IN ('interval', 'daily', 'random')),
        interval_minutes INTEGER NOT NULL CHECK(interval_minutes BETWEEN 5 AND 720),
        random_min_minutes INTEGER NOT NULL CHECK(random_min_minutes BETWEEN 5 AND 720),
        random_max_minutes INTEGER NOT NULL CHECK(random_max_minutes BETWEEN 5 AND 720),
        daily_times_json TEXT NOT NULL,
        daily_limit INTEGER NOT NULL CHECK(daily_limit BETWEEN 1 AND 200),
        due_at INTEGER NOT NULL,
        day TEXT NOT NULL,
        attempts INTEGER NOT NULL CHECK(attempts >= 0),
        last_run_at INTEGER,
        last_status TEXT NOT NULL DEFAULT '',
        last_message TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE behavior_logs (
        id TEXT PRIMARY KEY,
        behavior_id TEXT NOT NULL REFERENCES behaviors(behavior_id),
        trigger_source TEXT NOT NULL CHECK(trigger_source IN ('manual', 'auto', 'target')),
        status TEXT NOT NULL,
        message TEXT NOT NULL,
        episode_id TEXT REFERENCES episodes(id) ON DELETE SET NULL,
        created_at INTEGER NOT NULL
    )""",
    "CREATE INDEX behavior_logs_recent ON behavior_logs(created_at DESC)",
)


def _check_int(value, minimum: int, maximum: int, label: str) -> int:
    if type(value) is not int or not (minimum <= value <= maximum):
        raise StoreError("INVALID_PARAMS", f"{label}须为 {minimum} 至 {maximum} 之间的整数。")
    return value


def _check_time_str(value, label: str) -> str:
    if not isinstance(value, str) or not _TIME_RE.fullmatch(value.strip()):
        raise StoreError("INVALID_PARAMS", f"{label}须使用 24 小时制 HH:MM 格式（如 09:30、23:00）。")
    return value.strip()


def _check_daily_times(values) -> list[str]:
    if not isinstance(values, list) or not (1 <= len(values) <= 6):
        raise StoreError("INVALID_PARAMS", "定时时刻至少填写 1 个，最多 6 个（格式 HH:MM）。")
    seen = set()
    cleaned = []
    for raw in values:
        item = _check_time_str(raw, "定时时刻")
        if item in seen:
            raise StoreError("INVALID_PARAMS", "请移除重复的定时时刻。")
        seen.add(item)
        cleaned.append(item)
    cleaned.sort()
    return cleaned


def _check_examples(examples) -> list[dict]:
    if not isinstance(examples, list) or len(examples) > 3:
        raise StoreError("INVALID_PARAMS", "最多可保存 3 组语气示例。")
    cleaned = []
    for item in examples:
        if not isinstance(item, dict) or set(item) != {"user", "assistant"}:
            raise StoreError("INVALID_PARAMS", "语气示例需包含 user 和 assistant 两个字段。")
        cleaned.append({
            "user": _checked(item["user"], 240, "示例提问"),
            "assistant": _checked(item["assistant"], 240, "示例回答"),
        })
    return cleaned


def is_quiet_now(now_ms: int, quiet_start: str, quiet_end: str) -> bool:
    if not quiet_start or not quiet_end or quiet_start == quiet_end:
        return False
    dt = datetime.fromtimestamp(now_ms / 1000)
    cur = dt.hour * 60 + dt.minute
    s_h, s_m = int(quiet_start[:2]), int(quiet_start[3:])
    e_h, e_m = int(quiet_end[:2]), int(quiet_end[3:])
    start_min = s_h * 60 + s_m
    end_min = e_h * 60 + e_m
    if start_min < end_min:
        return start_min <= cur < end_min
    return cur >= start_min or cur < end_min


def next_daily_due(now_ms: int, daily_times: list[str], *, start_tomorrow: bool = False) -> int:
    now_dt = datetime.fromtimestamp(now_ms / 1000)
    base_day = now_dt.date() + (timedelta(days=1) if start_tomorrow else timedelta(0))
    for offset in (0, 1):
        day = base_day + timedelta(days=offset)
        for text in daily_times:
            hour, minute = int(text[:2]), int(text[3:])
            candidate_ms = int(datetime.combine(day, time(hour, minute)).timestamp() * 1000)
            if candidate_ms > now_ms:
                return candidate_ms
    return now_ms + 24 * 60 * 60_000


def compute_next_due(
    now_ms: int,
    trigger_mode: str,
    interval_minutes: int,
    random_min_minutes: int,
    random_max_minutes: int,
    daily_times: list[str],
    *,
    first_activation: bool = False,
    rng: random.Random | None = None,
) -> int:
    if trigger_mode == "daily":
        return next_daily_due(now_ms, daily_times)
    if trigger_mode == "random":
        source = rng if rng is not None else random
        return now_ms + source.randint(random_min_minutes, random_max_minutes) * 60_000
    if first_activation:
        return now_ms + FIRST_DELAY_MS
    return now_ms + interval_minutes * 60_000


def default_evaluation() -> dict:
    return {
        "partnerScore": None,
        "partnerAssessment": "",
        "partnerLikeIntent": False,
        "userLiked": False,
        "userScore": None,
        "userNote": "",
        "updatedAt": None,
    }


def _episode_view(row) -> dict:
    meta = json.loads(row["meta_json"] or "{}")
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title": row["title"],
        "summary": row["summary"],
        "detail": row["detail"],
        "importance": int(row["importance"]),
        "emotion": row["emotion"],
        "sourceUrl": row["source_url"],
        "sourceRef": row["source_ref"],
        "meta": meta,
        "evaluation": meta.get("evaluation") or default_evaluation(),
        "recallCount": int(row["recall_count"]),
        "lastRecalledAt": row["last_recalled_at"],
        "consolidated": bool(row["consolidated"]),
        "archived": bool(row["archived"]),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _fact_view(row) -> dict:
    return {
        "id": row["id"],
        "category": row["category"],
        "subject": row["subject"],
        "content": row["content"],
        "confidence": float(row["confidence"]),
        "importance": int(row["importance"]),
        "sourceEpisodeId": row["source_episode_id"],
        "supersededBy": row["superseded_by"],
        "pinned": bool(row["pinned"]),
        "recallCount": int(row["recall_count"]),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


class PartnerBrain:
    """Single SQLite authority for the partner's identity, 3-tier memory, chat, and behaviors."""

    def __init__(self, directory, *, rng: random.Random | None = None):
        root = Path(directory)
        if not root.is_absolute():
            raise StoreError("DATA_DIR", "伙伴数据目录必须是绝对路径。")
        root.mkdir(parents=True, exist_ok=True)
        self.root = root
        self.path = root / "brain.sqlite3"
        self._lock = RLock()
        self._rng = rng
        fresh = not self.path.exists()
        self._db = sqlite3.connect(self.path, timeout=0.8, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._initialize(fresh)
        except BaseException:
            self._db.close()
            raise

    def _initialize(self, fresh: bool) -> None:
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA locking_mode = EXCLUSIVE")
        try:
            self._db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise StoreError("PARTNER_IN_USE", "伙伴数据正被另一个实例使用。") from error
            raise
        with self._db:
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            app_id = self._db.execute("PRAGMA application_id").fetchone()[0]
            if fresh and version == 0 and app_id == 0 and not self._db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                now = _now()
                for stmt in _SCHEMA:
                    self._db.execute(stmt)
                topic_id = _uid()
                self._db.execute("INSERT INTO topics VALUES (?, ?, ?, ?)", (topic_id, "初次见面", now, now))
                self._db.execute(
                    """INSERT INTO identity (
                        singleton, id, name, personality, examples_json, mood, energy, focus,
                        interests_json, quiet_start, quiet_end, current_topic_id, epoch, updated_at
                    ) VALUES (1, ?, ?, ?, '[]', '好奇', 100, '', '[]', '23:00', '08:00', ?, 1, ?)""",
                    (_uid(), "小满", CORE_BLOCK_SPECS[0][2], topic_id, now),
                )
                for key, title, content in CORE_BLOCK_SPECS:
                    self._db.execute(
                        "INSERT INTO core_blocks VALUES (?, ?, ?, 0, 1, 'system', ?)",
                        (key, title, content, now),
                    )
                for spec in BEHAVIOR_SPECS:
                    self._db.execute(
                        """INSERT INTO behaviors VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', 0, NULL, '', '')""",
                        (
                            spec["id"],
                            int(spec["defaultEnabled"]),
                            int(spec["defaultAutoEnabled"]),
                            int(spec["defaultPostToChat"]),
                            spec["defaultTriggerMode"],
                            spec["defaultIntervalMinutes"],
                            spec["defaultRandomMinMinutes"],
                            spec["defaultRandomMaxMinutes"],
                            json.dumps(spec["defaultDailyTimes"]),
                            spec["defaultDailyLimit"],
                        ),
                    )
                self._db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION or app_id != APPLICATION_ID:
                raise StoreError("DATA_SCHEMA", "伙伴记忆库版本不兼容（需要 schema 2），原数据已保留。")
            else:
                beh_ddl = self._db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='behaviors'").fetchone()
                need_limit_upgrade = bool(beh_ddl and "BETWEEN 1 AND 20)" in (beh_ddl[0] or ""))
                if not need_limit_upgrade:
                    for spec in BEHAVIOR_SPECS:
                        self._db.execute(
                            """INSERT OR IGNORE INTO behaviors VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', 0, NULL, '', '')""",
                            (
                                spec["id"],
                                int(spec["defaultEnabled"]),
                                int(spec["defaultAutoEnabled"]),
                                int(spec["defaultPostToChat"]),
                                spec["defaultTriggerMode"],
                                spec["defaultIntervalMinutes"],
                                spec["defaultRandomMinMinutes"],
                                spec["defaultRandomMaxMinutes"],
                                json.dumps(spec["defaultDailyTimes"]),
                                spec["defaultDailyLimit"],
                            ),
                        )
        # Perform foreign-key-safe in-place CHECK constraint upgrades outside the initial transaction if needed
        ep_ddl = self._db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='episodes'").fetchone()
        if ep_ddl and "'acfun'" not in (ep_ddl[0] or ""):
            self._db.execute("PRAGMA foreign_keys = OFF")
            self._db.execute("PRAGMA legacy_alter_table = ON")
            try:
                with self._db:
                    self._db.execute("""CREATE TABLE episodes_v2 (
                        id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL CHECK(kind IN ('bilibili', 'acfun', 'reflection', 'note', 'chat_summary', 'followup')),
                        title TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        detail TEXT NOT NULL DEFAULT '',
                        importance INTEGER NOT NULL DEFAULT 5 CHECK(importance BETWEEN 1 AND 10),
                        emotion TEXT NOT NULL DEFAULT '',
                        source_url TEXT NOT NULL DEFAULT '',
                        source_ref TEXT,
                        meta_json TEXT NOT NULL DEFAULT '{}',
                        recall_count INTEGER NOT NULL DEFAULT 0,
                        last_recalled_at INTEGER,
                        consolidated INTEGER NOT NULL DEFAULT 0 CHECK(consolidated IN (0, 1)),
                        archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)),
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL
                    )""")
                    self._db.execute("INSERT INTO episodes_v2 SELECT * FROM episodes")
                    self._db.execute("DROP TABLE episodes")
                    self._db.execute("ALTER TABLE episodes_v2 RENAME TO episodes")
                    self._db.execute("CREATE INDEX IF NOT EXISTS episodes_timeline ON episodes(archived, created_at DESC)")
                    self._db.execute("CREATE INDEX IF NOT EXISTS episodes_source_ref ON episodes(source_ref)")
            finally:
                self._db.execute("PRAGMA legacy_alter_table = OFF")
                self._db.execute("PRAGMA foreign_keys = ON")

        beh_ddl = self._db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='behaviors'").fetchone()
        if beh_ddl and "BETWEEN 1 AND 20)" in (beh_ddl[0] or ""):
            self._db.execute("PRAGMA foreign_keys = OFF")
            self._db.execute("PRAGMA legacy_alter_table = ON")
            try:
                with self._db:
                    self._db.execute("""CREATE TABLE behaviors_v2 (
                        behavior_id TEXT PRIMARY KEY,
                        enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                        auto_enabled INTEGER NOT NULL CHECK(auto_enabled IN (0, 1)),
                        post_to_chat INTEGER NOT NULL CHECK(post_to_chat IN (0, 1)),
                        trigger_mode TEXT NOT NULL CHECK(trigger_mode IN ('interval', 'daily', 'random')),
                        interval_minutes INTEGER NOT NULL CHECK(interval_minutes BETWEEN 5 AND 720),
                        random_min_minutes INTEGER NOT NULL CHECK(random_min_minutes BETWEEN 5 AND 720),
                        random_max_minutes INTEGER NOT NULL CHECK(random_max_minutes BETWEEN 5 AND 720),
                        daily_times_json TEXT NOT NULL,
                        daily_limit INTEGER NOT NULL CHECK(daily_limit BETWEEN 1 AND 200),
                        due_at INTEGER NOT NULL,
                        day TEXT NOT NULL,
                        attempts INTEGER NOT NULL CHECK(attempts >= 0),
                        last_run_at INTEGER,
                        last_status TEXT NOT NULL DEFAULT '',
                        last_message TEXT NOT NULL DEFAULT ''
                    )""")
                    self._db.execute("INSERT INTO behaviors_v2 SELECT * FROM behaviors")
                    self._db.execute("DROP TABLE behaviors")
                    self._db.execute("ALTER TABLE behaviors_v2 RENAME TO behaviors")
                    for spec in BEHAVIOR_SPECS:
                        self._db.execute(
                            """INSERT OR IGNORE INTO behaviors VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', 0, NULL, '', '')""",
                            (
                                spec["id"],
                                int(spec["defaultEnabled"]),
                                int(spec["defaultAutoEnabled"]),
                                int(spec["defaultPostToChat"]),
                                spec["defaultTriggerMode"],
                                spec["defaultIntervalMinutes"],
                                spec["defaultRandomMinMinutes"],
                                spec["defaultRandomMaxMinutes"],
                                json.dumps(spec["defaultDailyTimes"]),
                                spec["defaultDailyLimit"],
                            ),
                        )
            finally:
                self._db.execute("PRAGMA legacy_alter_table = OFF")
                self._db.execute("PRAGMA foreign_keys = ON")
        with self._db:
            initialize_avatar(self._db)
            # Additive v1 ledger in schema 2. A missing acknowledgement never permits a retry.
            self._db.execute("""CREATE TABLE IF NOT EXISTS bili_inbox_delivery_v1 (
                mid INTEGER NOT NULL, event_id TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('not_sent', 'unknown', 'accepted', 'confirmed')),
                rpid INTEGER, updated_at INTEGER NOT NULL,
                PRIMARY KEY(mid, event_id)
            )""")
            self._db.execute("UPDATE messages SET status='interrupted', updated_at=? WHERE status='running'", (_now(),))
            # The exclusive worker connection is held until its executor threads
            # return. Only a new owner can reconcile interrupted runs.
            self._db.execute("""CREATE TABLE IF NOT EXISTS behavior_runs_v1 (
                behavior_id TEXT PRIMARY KEY, trigger_source TEXT NOT NULL
            )""")
            stopped = self._db.execute("""
                SELECT behavior_id, trigger_source, last_message FROM behaviors
                LEFT JOIN behavior_runs_v1 USING(behavior_id) WHERE last_status='running'
            """).fetchall()
            for row in stopped:
                bid = row["behavior_id"]
                source = row["trigger_source"] or ("auto" if row["last_message"] == "正在自动执行…" else "manual")
                message = "上次执行中断。"
                if bid in ("bilibili_explore", "bilibili_followup", "bilibili_inbox", "acfun_explore"):
                    message += "外发结果可能未知，请先到对应平台核对。"
                self._db.execute(
                    "UPDATE behaviors SET last_status='interrupted', last_message=? WHERE behavior_id=?", (message, bid)
                )
                self._append_log_locked(bid, source, "interrupted", message, None, _now())
            self._db.execute("DELETE FROM behavior_runs_v1")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---------- Identity & Mind State ----------

    def _identity_row(self):
        row = self._db.execute("SELECT * FROM identity WHERE singleton = 1").fetchone()
        if row is None:
            raise StoreError("DATA_SCHEMA", "伙伴身份数据损坏。")
        return row

    def identity(self) -> dict:
        with self._lock:
            row = self._identity_row()
            return {
                "id": row["id"],
                "name": row["name"],
                "personality": row["personality"],
                "examples": json.loads(row["examples_json"] or "[]"),
                "avatar": avatar_data_url(self._db),
                "mood": row["mood"],
                "energy": int(row["energy"]),
                "focus": row["focus"],
                "interests": json.loads(row["interests_json"] or "[]"),
                "quietStart": row["quiet_start"],
                "quietEnd": row["quiet_end"],
                "currentTopicId": row["current_topic_id"],
                "epoch": int(row["epoch"]),
            }

    def save_identity(
        self,
        name: str,
        personality: str,
        *,
        examples=_OMITTED,
        avatar_pixels=_OMITTED,
    ) -> dict:
        clean_name = _checked(name, 32, "伙伴名字")
        clean_personality = _checked(personality, 1000, "性格设定")
        clean_examples = _OMITTED if examples is _OMITTED else _check_examples(examples)
        now = _now()
        with self._lock, self._db:
            if avatar_pixels is not _OMITTED:
                save_avatar(self._db, avatar_pixels)
            if clean_examples is not _OMITTED:
                self._db.execute(
                    "UPDATE identity SET name=?, personality=?, examples_json=?, updated_at=? WHERE singleton=1",
                    (clean_name, clean_personality, json.dumps(clean_examples, ensure_ascii=False), now),
                )
            else:
                self._db.execute(
                    "UPDATE identity SET name=?, personality=?, updated_at=? WHERE singleton=1",
                    (clean_name, clean_personality, now),
                )
            # Keep persona core block aligned if it is not user-locked.
            block = self._db.execute("SELECT locked, version, content FROM core_blocks WHERE block_key='persona'").fetchone()
            if block and not block["locked"] and block["content"] != clean_personality:
                self._save_core_locked("persona", clean_personality, locked=False, updated_by="user", now=now)
            return self.identity()

    def update_mind_state(self, *, mood: str | None = None, energy_delta: int = 0, focus: str | None = None) -> dict:
        now = _now()
        with self._lock, self._db:
            row = self._identity_row()
            next_mood = mood if (mood in _MOODS) else row["mood"]
            next_energy = max(0, min(100, int(row["energy"]) + int(energy_delta)))
            next_focus = row["focus"] if focus is None else focus.strip()[:120]
            self._db.execute(
                "UPDATE identity SET mood=?, energy=?, focus=?, updated_at=? WHERE singleton=1",
                (next_mood, next_energy, next_focus, now),
            )
            return self.identity()

    def save_behavior_settings(self, *, interests=_OMITTED, quiet_start=_OMITTED, quiet_end=_OMITTED) -> dict:
        now = _now()
        with self._lock, self._db:
            row = self._identity_row()
            next_interests = json.loads(row["interests_json"] or "[]")
            if interests is not _OMITTED:
                if not isinstance(interests, list) or len(interests) > 10:
                    raise StoreError("INVALID_PARAMS", "最多可设置 10 个兴趣标签。")
                clean = [_checked(v, 32, "兴趣") for v in interests]
                if len({_fold(v) for v in clean}) != len(clean):
                    raise StoreError("INVALID_PARAMS", "请合并重复的兴趣标签。")
                next_interests = clean
            qs = row["quiet_start"] if quiet_start is _OMITTED else _check_time_str(quiet_start, "免打扰开始时间")
            qe = row["quiet_end"] if quiet_end is _OMITTED else _check_time_str(quiet_end, "免打扰结束时间")
            self._db.execute(
                "UPDATE identity SET interests_json=?, quiet_start=?, quiet_end=?, updated_at=? WHERE singleton=1",
                (json.dumps(next_interests, ensure_ascii=False), qs, qe, now),
            )
            return self.identity()

    # ---------- Layer 1: Core Memory Blocks ----------

    def core_blocks(self) -> list[dict]:
        with self._lock:
            rows = {r["block_key"]: r for r in self._db.execute("SELECT * FROM core_blocks")}
            result = []
            for key, default_title, _ in CORE_BLOCK_SPECS:
                row = rows.get(key)
                if not row:
                    continue
                rev_count = self._db.execute(
                    "SELECT count(*) FROM core_revisions WHERE block_key=?", (key,)
                ).fetchone()[0]
                result.append({
                    "key": row["block_key"],
                    "title": row["title"] or default_title,
                    "content": row["content"],
                    "locked": bool(row["locked"]),
                    "version": int(row["version"]),
                    "revisionCount": int(rev_count),
                    "updatedBy": row["updated_by"],
                    "updatedAt": row["updated_at"],
                })
            return result

    def _save_core_locked(self, block_key: str, content: str, *, locked: bool | None, updated_by: str, now: int) -> dict:
        row = self._db.execute("SELECT * FROM core_blocks WHERE block_key=?", (block_key,)).fetchone()
        if not row:
            raise StoreError("NOT_FOUND", "找不到这个核心记忆块。")
        if updated_by == "partner" and row["locked"]:
            raise StoreError("BLOCK_LOCKED", "该核心记忆块已锁定，伙伴不可自动修改。")
        next_locked = int(row["locked"] if locked is None else locked)
        changed = content != row["content"]
        next_version = int(row["version"]) + (1 if changed else 0)
        if changed:
            self._db.execute(
                "INSERT INTO core_revisions VALUES (?, ?, ?, ?, ?, ?)",
                (_uid(), block_key, row["version"], row["content"], row["updated_by"], now),
            )
        self._db.execute(
            """UPDATE core_blocks
               SET content=?, locked=?, version=?, updated_by=?, updated_at=?
               WHERE block_key=?""",
            (content, next_locked, next_version, updated_by if changed else row["updated_by"], now, block_key),
        )
        if block_key == "persona" and changed:
            self._db.execute("UPDATE identity SET personality=?, updated_at=? WHERE singleton=1", (content, now))
        return next(b for b in self.core_blocks() if b["key"] == block_key)

    def save_core_block(self, block_key: str, content: str, *, locked: bool | None = None, updated_by: str = "user") -> dict:
        if block_key not in _CORE_KEYS:
            raise StoreError("INVALID_PARAMS", "未知的核心记忆块。")
        clean = _checked(content, 1000, "核心记忆内容")
        if locked is not None and type(locked) is not bool:
            raise StoreError("INVALID_PARAMS", "锁定状态必须为布尔值。")
        with self._lock, self._db:
            return self._save_core_locked(block_key, clean, locked=locked, updated_by=updated_by, now=_now())

    # ---------- Layer 2: Episodic Memory Timeline ----------

    def is_ref_seen(self, source_ref: str) -> bool:
        with self._lock:
            return self._db.execute(
                "SELECT 1 FROM episodes WHERE source_ref=? UNION ALL SELECT 1 FROM forgotten_refs WHERE source_ref=?",
                (source_ref, source_ref),
            ).fetchone() is not None

    def mark_ref_handled(self, source_ref: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO forgotten_refs(source_ref, forgotten_at) VALUES (?, ?)",
                (source_ref, _now()),
            )

    def inbox_delivery(self, mid: int, event_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "SELECT status, rpid FROM bili_inbox_delivery_v1 WHERE mid=? AND event_id=?", (mid, event_id)
            ).fetchone()
            if row is not None:
                return dict(row)
            # Legacy receipts have no account identity. Never replay them on upgrade.
            if self.is_ref_seen("inbox:" + event_id):
                return {"status": "legacy", "rpid": None}
            return None

    def claim_inbox_event(self, mid: int, event_id: str, *, sending: bool, automatic: bool) -> bool:
        """Commit the intent before the POST. A crash at any later point is ambiguous."""
        with self._lock, self._db:
            behavior = self._db.execute(
                "SELECT enabled, auto_enabled FROM behaviors WHERE behavior_id='bilibili_inbox'"
            ).fetchone()
            if not behavior["enabled"] or (automatic and not behavior["auto_enabled"]):
                return False
            if self.inbox_delivery(mid, event_id) is not None:
                return False
            self._db.execute(
                "INSERT INTO bili_inbox_delivery_v1 VALUES (?, ?, ?, NULL, ?)",
                (mid, event_id, "unknown" if sending else "not_sent", _now()),
            )
            return True

    def update_inbox_delivery(self, mid: int, event_id: str, status: str, rpid: int | None) -> None:
        previous = {"not_sent": "unknown", "accepted": "unknown", "confirmed": "accepted"}[status]
        with self._lock, self._db:
            change = self._db.execute(
                """UPDATE bili_inbox_delivery_v1 SET status=?, rpid=?, updated_at=?
                   WHERE mid=? AND event_id=? AND status=?""",
                (status, rpid, _now(), mid, event_id, previous),
            )
            if change.rowcount != 1:
                raise StoreError("INBOX_STATE", "收件箱发送记录已变化，请在 B 站核对回复。")

    def add_episode(
        self,
        *,
        kind: str,
        title: str,
        summary: str,
        detail: str = "",
        importance: int = 5,
        emotion: str = "",
        source_url: str = "",
        source_ref: str | None = None,
        meta: dict | None = None,
    ) -> dict:
        if kind not in _EPISODE_KINDS:
            raise StoreError("INVALID_PARAMS", "未知的情景记忆类型。")
        clean_title = _checked(title, 160, "标题")
        clean_summary = _checked(summary, 600, "摘要")
        clean_detail = _checked(detail, 4000, "详情") if detail.strip() else ""
        imp = _check_int(importance, 1, 10, "重要度")
        clean_emotion = emotion.strip()[:24] if isinstance(emotion, str) else ""
        clean_url = source_url.strip()[:512] if isinstance(source_url, str) else ""
        now = _now()
        ep_id = "ep." + _uid()
        with self._lock, self._db:
            self._db.execute(
                """INSERT INTO episodes (
                    id, kind, title, summary, detail, importance, emotion, source_url,
                    source_ref, meta_json, recall_count, last_recalled_at, consolidated,
                    archived, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, 0, 0, ?, ?)""",
                (
                    ep_id, kind, clean_title, clean_summary, clean_detail, imp,
                    clean_emotion, clean_url, source_ref, json.dumps(meta or {}, ensure_ascii=False),
                    now, now,
                ),
            )
            return self.get_episode(ep_id)

    def get_episode(self, episode_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM episodes WHERE id=? AND archived=0", (episode_id,)).fetchone()
            return _episode_view(row) if row else None

    def list_episodes(self, *, kind: str = "", search: str = "", limit: int = 40) -> list[dict]:
        clauses = ["archived = 0"]
        params: list[object] = []
        if kind:
            if kind not in _EPISODE_KINDS:
                raise StoreError("INVALID_PARAMS", "未知的情景类型。")
            clauses.append("kind = ?")
            params.append(kind)
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR summary LIKE ? OR detail LIKE ?)")
            params.extend((like, like, like))
        where = " AND ".join(clauses)
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM episodes WHERE {where} ORDER BY created_at DESC LIMIT ?",
                (*params, max(1, min(100, int(limit)))),
            ).fetchall()
            episodes = [_episode_view(row) for row in rows]
            _trim_inline_covers(episodes)
            return episodes

    def update_episode_meta(self, episode_id: str, updater) -> dict:
        episode_id = _key(episode_id)
        with self._lock, self._db:
            row = self._db.execute("SELECT * FROM episodes WHERE id=? AND archived=0", (episode_id,)).fetchone()
            if not row:
                raise StoreError("NOT_FOUND", "这条情景记忆不存在或已归档。")
            meta = json.loads(row["meta_json"] or "{}")
            next_meta = updater(meta)
            now = _now()
            self._db.execute(
                "UPDATE episodes SET meta_json=?, updated_at=? WHERE id=?",
                (json.dumps(next_meta, ensure_ascii=False), now, episode_id),
            )
            return self.get_episode(episode_id)

    def evaluate_episode(self, episode_id: str, *, liked=_OMITTED, score=_OMITTED, note=_OMITTED) -> dict:
        if liked is _OMITTED and score is _OMITTED and note is _OMITTED:
            raise StoreError("INVALID_PARAMS", "请至少指定点赞、评分或评估备注中的一项。")
        if liked is not _OMITTED and type(liked) is not bool:
            raise StoreError("INVALID_PARAMS", "点赞状态必须为布尔值。")
        clean_score = _OMITTED
        if score is not _OMITTED:
            clean_score = None if score is None else _check_int(score, 1, 5, "评分")
        clean_note = _OMITTED
        if note is not _OMITTED:
            if not isinstance(note, str):
                raise StoreError("INVALID_PARAMS", "评估备注必须为文字。")
            clean_note = _checked(note, 200, "评估备注") if note.strip() else ""

        def apply(meta: dict) -> dict:
            ev = {**default_evaluation(), **(meta.get("evaluation") or {})}
            if liked is not _OMITTED:
                ev["userLiked"] = liked
            if clean_score is not _OMITTED:
                ev["userScore"] = clean_score
            if clean_note is not _OMITTED:
                ev["userNote"] = clean_note
            ev["updatedAt"] = _now()
            meta["evaluation"] = ev
            return meta

        return self.update_episode_meta(episode_id, apply)

    def archive_episode(self, episode_id: str) -> None:
        episode_id = _key(episode_id)
        now = _now()
        with self._lock, self._db:
            row = self._db.execute("SELECT source_ref FROM episodes WHERE id=? AND archived=0", (episode_id,)).fetchone()
            if not row:
                raise StoreError("NOT_FOUND", "找不到这条情景记忆。")
            if row["source_ref"]:
                self._db.execute(
                    "INSERT OR IGNORE INTO forgotten_refs VALUES (?, ?)",
                    (row["source_ref"], now),
                )
            self._db.execute(
                "UPDATE episodes SET archived=1, detail='', summary='已归档遗忘', meta_json='{}', updated_at=? WHERE id=?",
                (now, episode_id),
            )
            # Remove proactive messages derived from this forgotten episode and bump epoch so old echoes stop.
            self._db.execute("DELETE FROM messages WHERE episode_id=? AND kind='proactive'", (episode_id,))
            self._db.execute("UPDATE identity SET epoch = epoch + 1, updated_at=? WHERE singleton=1", (now,))

    def unconsolidated_episodes(self, limit: int = 10) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM episodes WHERE archived=0 AND consolidated=0 AND kind!='reflection' ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [_episode_view(r) for r in rows]

    def mark_consolidated(self, episode_ids: list[str]) -> None:
        if not episode_ids:
            return
        now = _now()
        with self._lock, self._db:
            self._db.executemany(
                "UPDATE episodes SET consolidated=1, updated_at=? WHERE id=?",
                [(now, eid) for eid in episode_ids],
            )

    # ---------- Layer 3: Semantic Facts & Goals ----------

    def list_facts(self, *, category: str = "", search: str = "", include_superseded: bool = False) -> list[dict]:
        clauses = ["archived = 0"]
        params: list[object] = []
        if not include_superseded:
            clauses.append("superseded_by IS NULL")
        if category:
            if category not in _FACT_CATEGORIES:
                raise StoreError("INVALID_PARAMS", "未知的语义记忆类别。")
            clauses.append("category = ?")
            params.append(category)
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(subject LIKE ? OR content LIKE ?)")
            params.extend((like, like))
        where = " AND ".join(clauses)
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM facts WHERE {where} ORDER BY pinned DESC, importance DESC, updated_at DESC LIMIT 200",
                params,
            ).fetchall()
            return [_fact_view(r) for r in rows]

    def active_goals(self) -> list[dict]:
        return self.list_facts(category="goal")

    def upsert_fact(
        self,
        *,
        fact_id: str | None = None,
        category: str = "fact",
        subject: str = "",
        content: str,
        importance: int = 6,
        pinned: bool = False,
        source_episode_id: str | None = None,
        supersede_id: str | None = None,
    ) -> dict:
        if category not in _FACT_CATEGORIES:
            raise StoreError("INVALID_PARAMS", "语义类别须为 preference、fact、goal 或 viewpoint。")
        clean_content = _checked(content, 400, "记忆内容")
        clean_subject = _checked(subject, 48, "主题词") if subject.strip() else ""
        imp = _check_int(importance, 1, 10, "重要度")
        if type(pinned) is not bool:
            raise StoreError("INVALID_PARAMS", "置顶状态必须为布尔值。")
        now = _now()
        with self._lock, self._db:
            if fact_id:
                fact_id = _key(fact_id)
                existing = self._db.execute("SELECT 1 FROM facts WHERE id=? AND archived=0", (fact_id,)).fetchone()
                if not existing:
                    raise StoreError("NOT_FOUND", "找不到这条语义记忆。")
                self._db.execute(
                    """UPDATE facts SET category=?, subject=?, content=?, importance=?, pinned=?, updated_at=?
                       WHERE id=?""",
                    (category, clean_subject, clean_content, imp, int(pinned), now, fact_id),
                )
                self._db.execute("UPDATE identity SET epoch = epoch + 1, updated_at=? WHERE singleton=1", (now,))
                row = self._db.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()
                return _fact_view(row)

            # Deduplicate identical active content
            dup = self._db.execute(
                "SELECT * FROM facts WHERE archived=0 AND superseded_by IS NULL AND lower(content)=lower(?)",
                (clean_content,),
            ).fetchone()
            if dup:
                self._db.execute(
                    "UPDATE facts SET importance=max(importance, ?), pinned=max(pinned, ?), updated_at=? WHERE id=?",
                    (imp, int(pinned), now, dup["id"]),
                )
                return _fact_view(self._db.execute("SELECT * FROM facts WHERE id=?", (dup["id"],)).fetchone())

            count = self._db.execute("SELECT count(*) FROM facts WHERE archived=0 AND superseded_by IS NULL").fetchone()[0]
            if count >= MAX_FACTS:
                raise StoreError("MEMORY_LIMIT", f"活跃语义记忆已达上限（{MAX_FACTS} 条），请先整理归档旧条目。")
            new_id = "fact." + _uid()
            self._db.execute(
                """INSERT INTO facts (
                    id, category, subject, content, confidence, importance,
                    source_episode_id, superseded_by, pinned, recall_count,
                    last_recalled_at, archived, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 0.9, ?, ?, NULL, ?, 0, NULL, 0, ?, ?)""",
                (new_id, category, clean_subject, clean_content, imp, source_episode_id, int(pinned), now, now),
            )
            if supersede_id:
                self._db.execute(
                    "UPDATE facts SET superseded_by=?, updated_at=? WHERE id=? AND archived=0",
                    (new_id, now, supersede_id),
                )
            return _fact_view(self._db.execute("SELECT * FROM facts WHERE id=?", (new_id,)).fetchone())

    def remove_fact(self, fact_id: str) -> None:
        fact_id = _key(fact_id)
        now = _now()
        with self._lock, self._db:
            changed = self._db.execute(
                "UPDATE facts SET archived=1, updated_at=? WHERE id=? AND archived=0",
                (now, fact_id),
            ).rowcount
            if not changed:
                raise StoreError("NOT_FOUND", "找不到这条语义记忆。")
            self._db.execute("UPDATE identity SET epoch = epoch + 1, updated_at=? WHERE singleton=1", (now,))

    # ---------- Multi-signal Hybrid Memory Retrieval ----------

    def recall_context(self, query_text: str, *, focus_episode_id: str | None = None) -> dict:
        """Score Facts and Episodes by Relevance + Importance + Ebbinghaus Recency + Recall Boost."""
        now = _now()
        query_tokens = _tokens(query_text)
        query_lower = query_text.casefold()
        recent_hint = bool(re.search(r"最近|今天|刚才|上次|B站|B 站|点赞|评分|评估|外出|日记|反思|念头", query_text, re.I))

        def score_text(text: str, importance: int, created_at: int, recall_count: int, pinned: bool = False) -> float:
            tokens = _tokens(text)
            overlap = sum(query_tokens[t] for t in (query_tokens.keys() & tokens.keys()))
            rel = min(1.0, overlap / 10.0)
            if query_lower and len(query_lower) >= 2 and query_lower in text.casefold():
                rel = min(1.0, rel + 0.5)
            age_hours = max(0.0, (now - created_at) / 3_600_000.0)
            # Stability grows with importance and prior recalls (Anima / Ebbinghaus curve).
            half_life = 24.0 * (1.0 + importance * 0.4 + min(recall_count, 10) * 0.5)
            recency = math.exp(-math.log(2) * age_hours / half_life)
            imp_norm = importance / 10.0
            boost = min(1.0, recall_count / 8.0)
            base = 0.45 * rel + 0.25 * imp_norm + 0.20 * recency + 0.10 * boost
            if pinned:
                base += 0.35
            return base if (rel > 0 or pinned or recent_hint) else 0.0

        with self._lock, self._db:
            fact_rows = self._db.execute(
                "SELECT * FROM facts WHERE archived=0 AND superseded_by IS NULL ORDER BY updated_at DESC LIMIT 200"
            ).fetchall()
            scored_facts = []
            for row in fact_rows:
                s = score_text(
                    f"{row['subject']} {row['content']}",
                    int(row["importance"]), row["updated_at"], int(row["recall_count"]), bool(row["pinned"]),
                )
                if s > 0:
                    scored_facts.append((s, _fact_view(row)))
            scored_facts.sort(key=lambda pair: pair[0], reverse=True)
            chosen_facts = [item for _, item in scored_facts[:6]]

            ep_rows = self._db.execute(
                "SELECT * FROM episodes WHERE archived=0 ORDER BY created_at DESC LIMIT 120"
            ).fetchall()
            scored_eps = []
            for row in ep_rows:
                ev = _episode_view(row)
                eval_obj = ev["evaluation"]
                eval_str = " ".join(filter(None, [
                    eval_obj.get("partnerAssessment", ""),
                    eval_obj.get("userNote", ""),
                    "已点赞" if eval_obj.get("userLiked") else "",
                ]))
                s = score_text(
                    f"{ev['title']} {ev['summary']} {ev['detail'][:400]} {eval_str}",
                    ev["importance"], ev["createdAt"], ev["recallCount"],
                )
                if focus_episode_id and ev["id"] == focus_episode_id:
                    s += 10.0
                if s > 0:
                    scored_eps.append((s, ev))
            scored_eps.sort(key=lambda pair: pair[0], reverse=True)
            chosen_eps = [item for _, item in scored_eps[:4]]

            # Reinforce recalled memories (testing effect).
            for fact in chosen_facts:
                self._db.execute(
                    "UPDATE facts SET recall_count = recall_count + 1, last_recalled_at=? WHERE id=?",
                    (now, fact["id"]),
                )
            for ep in chosen_eps:
                self._db.execute(
                    "UPDATE episodes SET recall_count = recall_count + 1, last_recalled_at=? WHERE id=?",
                    (now, ep["id"]),
                )
            return {
                "coreBlocks": self.core_blocks(),
                "facts": chosen_facts,
                "episodes": chosen_eps,
            }

    # ---------- Topics & Unified Conversation Timeline ----------

    def list_topics(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT id, title, created_at, updated_at FROM topics ORDER BY updated_at DESC, rowid DESC")
            return [dict(r) for r in rows]

    def desktop_presence(self, topic_id: str) -> dict:
        """A cheap change check for the main tab, without transferring history, covers or model data."""
        with self._lock:
            row = self._db.execute(
                "SELECT id, status FROM messages WHERE topic_id=? ORDER BY seq DESC LIMIT 1", (_key(topic_id),)
            ).fetchone()
            log = self._db.execute("SELECT id FROM behavior_logs ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
            return {"messageId": row["id"] if row else None, "status": row["status"] if row else None,
                    "logId": log["id"] if log else None}

    def desktop_timeline(self, topic_id: str | None, revision: tuple | None) -> dict | None:
        """Read through the same SQLite connection as chat. Only re-project on a write or topic change."""
        with self._lock:
            ident = self._identity_row()
            tid = ident["current_topic_id"] if topic_id is None else _key(topic_id)
            current = (self._db.total_changes, tid)
            if revision == current:
                return None
            topics = [{"id": t["id"], "title": t["title"]} for t in self.list_topics()]
            if not any(t["id"] == tid for t in topics):
                raise StoreError("NOT_FOUND", "找不到这个话题。")
            history = self._db.execute(
                """SELECT id, role, text, kind, refs_json, episode_id FROM messages
                   WHERE topic_id=? AND status='completed' ORDER BY seq DESC LIMIT 30""", (tid,)
            ).fetchall()
            recent = self._db.execute(
                """SELECT id, topic_id, kind, status, substr(text,1,320) AS text, episode_id, refs_json, updated_at
                   FROM messages WHERE role='assistant' ORDER BY seq DESC LIMIT 60"""
            ).fetchall()
            behaviors = self.behaviors_state()
            episodes = {}
            for log in behaviors["logs"]:
                if log["episodeId"]:
                    episode = self.get_episode(log["episodeId"])
                    if episode:
                        episodes[episode["id"]] = episode
            # Chat history can predate the latest activity slice.
            for row in history:
                if row["kind"] == "proactive" and row["episode_id"] and row["episode_id"] not in episodes:
                    episode = self.get_episode(row["episode_id"])
                    if episode:
                        episodes[episode["id"]] = episode
            return {
                "name": ident["name"], "topicId": tid, "topics": topics, "history": history, "recent": recent,
                "episodes": episodes, "behaviors": behaviors, "revision": current,
            }

    def create_topic(self, title: str) -> dict:
        clean = _checked(title, 64, "话题名称")
        now = _now()
        with self._lock, self._db:
            if self._db.execute("SELECT count(*) FROM topics").fetchone()[0] >= MAX_TOPICS:
                raise StoreError("TOPIC_LIMIT", "话题数量已达上限。")
            topic_id = _uid()
            self._db.execute("INSERT INTO topics VALUES (?, ?, ?, ?)", (topic_id, clean, now, now))
            self._db.execute("UPDATE identity SET current_topic_id=?, updated_at=? WHERE singleton=1", (topic_id, now))
            return {"id": topic_id, "title": clean}

    def switch_topic(self, topic_id: str) -> dict:
        topic_id = _key(topic_id)
        with self._lock, self._db:
            row = self._db.execute("SELECT id, title FROM topics WHERE id=?", (topic_id,)).fetchone()
            if not row:
                raise StoreError("NOT_FOUND", "找不到这个话题。")
            self._db.execute("UPDATE identity SET current_topic_id=?, updated_at=? WHERE singleton=1", (topic_id, _now()))
            return dict(row)

    def _message_view(self, row, episodes_map: dict[str, dict]) -> dict:
        refs = json.loads(row["refs_json"] or "{}")
        ep = episodes_map.get(row["episode_id"]) if row["episode_id"] else None
        return {
            "id": row["id"],
            "seq": int(row["seq"]),
            "topicId": row["topic_id"],
            "role": row["role"],
            "kind": row["kind"],
            "status": row["status"],
            "text": row["text"],
            "episodeId": row["episode_id"],
            "episode": ep,
            "refs": refs,
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def messages_page(self, topic_id: str | None = None, *, before_seq: int | None = None) -> dict:
        with self._lock:
            ident = self._identity_row()
            tid = ident["current_topic_id"] if topic_id is None else _key(topic_id)
            if not self._db.execute("SELECT 1 FROM topics WHERE id=?", (tid,)).fetchone():
                raise StoreError("NOT_FOUND", "找不到这个话题。")
            params: list[object] = [tid]
            where = "topic_id = ?"
            if before_seq is not None:
                where += " AND seq < ?"
                params.append(int(before_seq))
                fetch_limit = _EARLIER_PAGE_LIMIT + 1
            else:
                fetch_limit = _INITIAL_PAGE_MAX + 1
            rows = self._db.execute(
                f"SELECT * FROM messages WHERE {where} ORDER BY seq DESC LIMIT ?",
                (*params, fetch_limit),
            ).fetchall()
            page = []
            size = 0
            direct_count = 0
            for row in rows:
                text_len = len(row["text"])
                if before_seq is not None:
                    if len(page) >= _EARLIER_PAGE_LIMIT or (page and size + text_len > DISPLAY_BUDGET):
                        break
                else:
                    if len(page) >= _INITIAL_PAGE_MAX or (page and size + text_len > DISPLAY_BUDGET):
                        break
                    # Keep scanning past the baseline window until enough direct chat turns are visible
                    # so high-frequency proactive outings never hide earlier conversation history.
                    if len(page) >= _INITIAL_PAGE_MIN and direct_count >= _INITIAL_DIRECT_TARGET:
                        break
                page.append(row)
                size += text_len
                if row["kind"] != "proactive":
                    direct_count += 1
            ep_ids = list({row["episode_id"] for row in page if row["episode_id"]})
            ep_map: dict[str, dict] = {}
            if ep_ids:
                placeholders = ",".join("?" for _ in ep_ids)
                for ep_row in self._db.execute(
                    f"SELECT * FROM episodes WHERE archived=0 AND id IN ({placeholders})", ep_ids
                ):
                    ep_map[ep_row["id"]] = _episode_view(ep_row)
                # `page` is newest-first: prioritize inline covers for the newest visible cards within transport cap.
                ordered_eps = [ep_map[row["episode_id"]] for row in page if row["episode_id"] in ep_map]
                _trim_inline_covers(ordered_eps)
            items = [self._message_view(r, ep_map) for r in reversed(page)]
            return {
                "topicId": tid,
                "messages": items,
                "hasOlder": len(page) < len(rows),
                "oldestSeq": items[0]["seq"] if items else None,
            }

    def _existing_turn(self, request_id: str, topic_id: str, kind: str, text: str, episode_id=None):
        previous = self._db.execute("SELECT * FROM messages WHERE request_id=?", (request_id,)).fetchone()
        if not previous:
            return None
        if (previous["topic_id"], previous["kind"], previous["text"], previous["episode_id"]) != (
            topic_id, kind, text, episode_id
        ):
            raise StoreError("REQUEST_CONFLICT", "此请求编号已用于其他消息，请核对话题和内容后重新发送。")
        # A turn inserts the user and assistant rows together in one transaction.
        reply = self._db.execute(
            "SELECT id FROM messages WHERE topic_id=? AND seq=? AND role='assistant'",
            (topic_id, previous["seq"] + 1),
        ).fetchone()
        if not reply:
            raise StoreError("REPLY_MISSING", "该消息已发送，但回复记录不完整，请刷新会话。")
        return {"userMessageId": previous["id"], "replyId": reply["id"]}

    def begin_chat(self, topic_id: str, text: str, request_id: str, *, focus_episode_id: str | None = None,
                   check_connection=None, select_topic: bool = True) -> dict:
        tid = _key(topic_id)
        question = _checked(text, MAX_QUESTION, "消息")
        req_id = _key(request_id)
        now = _now()
        with self._lock, self._db:
            if not self._db.execute("SELECT 1 FROM topics WHERE id=?", (tid,)).fetchone():
                raise StoreError("NOT_FOUND", "找不到这个话题。")
            existing = self._existing_turn(req_id, tid, "chat", question, focus_episode_id)
            if existing:
                return {"created": False, **existing}
            if focus_episode_id and not self._db.execute(
                "SELECT 1 FROM episodes WHERE id=? AND archived=0", (focus_episode_id,)
            ).fetchone():
                raise StoreError("NOT_FOUND", "引用的情景记忆不存在或已归档。")
            if check_connection is not None:
                check_connection()
            if self._db.execute("SELECT 1 FROM messages WHERE status='running'").fetchone():
                raise StoreError("PARTNER_BUSY", "伙伴正在思考回复，请等待完成或先停止。")
            epoch = int(self._identity_row()["epoch"])
            user_id = "msg." + _uid()
            reply_id = "msg." + _uid()
            self._db.execute(
                """INSERT INTO messages (id, topic_id, request_id, role, kind, status, text, episode_id, refs_json, epoch, created_at, updated_at)
                   VALUES (?, ?, ?, 'user', 'chat', 'completed', ?, ?, '{}', ?, ?, ?)""",
                (user_id, tid, req_id, question, focus_episode_id, epoch, now, now),
            )
            self._db.execute(
                """INSERT INTO messages (id, topic_id, request_id, role, kind, status, text, episode_id, refs_json, epoch, created_at, updated_at)
                   VALUES (?, ?, NULL, 'assistant', 'reply', 'running', '', ?, '{}', ?, ?, ?)""",
                (reply_id, tid, focus_episode_id, epoch, now, now),
            )
            self._db.execute("UPDATE topics SET updated_at=? WHERE id=?", (now, tid))
            if select_topic:
                self._db.execute("UPDATE identity SET current_topic_id=?, updated_at=? WHERE singleton=1", (tid, now))
            return {"created": True, "userMessageId": user_id, "replyId": reply_id}

    def add_memory_command_turn(self, topic_id: str, raw_text: str, request_id: str, memory_content: str) -> dict:
        tid = _key(topic_id)
        req_id = _key(request_id)
        now = _now()
        with self._lock, self._db:
            if not self._db.execute("SELECT 1 FROM topics WHERE id=?", (tid,)).fetchone():
                raise StoreError("NOT_FOUND", "找不到这个话题。")
            existing = self._existing_turn(req_id, tid, "memory", raw_text)
            if existing:
                return existing
            fact = self.upsert_fact(category="preference", subject="用户嘱托", content=memory_content, importance=8, pinned=True)
            epoch = int(self._identity_row()["epoch"])
            u_id = "msg." + _uid()
            r_id = "msg." + _uid()
            self._db.execute(
                """INSERT INTO messages (id, topic_id, request_id, role, kind, status, text, episode_id, refs_json, epoch, created_at, updated_at)
                   VALUES (?, ?, ?, 'user', 'memory', 'completed', ?, NULL, '{}', ?, ?, ?)""",
                (u_id, tid, req_id, raw_text, epoch, now, now),
            )
            self._db.execute(
                """INSERT INTO messages (id, topic_id, request_id, role, kind, status, text, episode_id, refs_json, epoch, created_at, updated_at)
                   VALUES (?, ?, NULL, 'assistant', 'memory', 'completed', ?, NULL, ?, ?, ?, ?)""",
                (r_id, tid, f"记下来了：「{fact['content']}」，已存进语义记忆并置顶。",
                 json.dumps({"factIds": [fact["id"]]}), epoch, now, now),
            )
            self._db.execute("UPDATE topics SET updated_at=? WHERE id=?", (now, tid))
            return {"userMessageId": u_id, "replyId": r_id, "fact": fact}

    def checkin_delivered(self, run_id: str) -> bool:
        with self._lock:
            return self._db.execute(
                "SELECT 1 FROM messages WHERE request_id=?", ("checkin/" + _key(run_id),)
            ).fetchone() is not None

    def post_proactive_message(self, text: str, *, episode_id: str | None = None, refs: dict | None = None,
                               topic_id: str | None = None, checkin_run_id: str | None = None) -> dict | None:
        clean = _checked(text, 2000, "主动分享内容")
        # Slash is excluded from user chat request IDs, so a retried greeting cannot claim a user turn.
        request_id = "checkin/" + _key(checkin_run_id) if checkin_run_id is not None else None
        now = _now()
        with self._lock, self._db:
            ident = self._identity_row()
            tid = topic_id or ident["current_topic_id"]
            msg_id = "msg." + _uid()
            inserted = self._db.execute(
                """INSERT INTO messages (id, topic_id, request_id, role, kind, status, text, episode_id, refs_json, epoch, created_at, updated_at)
                   VALUES (?, ?, ?, 'assistant', 'proactive', 'completed', ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(request_id) DO NOTHING""",
                (msg_id, tid, request_id, clean, episode_id, json.dumps(refs or {}, ensure_ascii=False), ident["epoch"], now, now),
            )
            if not inserted.rowcount:
                return None
            self._db.execute("UPDATE topics SET updated_at=? WHERE id=?", (now, tid))
            return {"id": msg_id, "topicId": tid}

    def dismiss_proactive_message(self, message_id: str) -> None:
        message_id = _key(message_id)
        with self._lock, self._db:
            deleted = self._db.execute(
                "DELETE FROM messages WHERE id=? AND kind='proactive'", (message_id,)
            ).rowcount
            if not deleted:
                raise StoreError("NOT_FOUND", "找不到这条伙伴动态。")

    def build_prompt_context(self, reply_id: str) -> dict:
        with self._lock:
            reply_row = self._db.execute("SELECT * FROM messages WHERE id=?", (reply_id,)).fetchone()
            if not reply_row or reply_row["status"] != "running":
                raise StoreError("STALE_TURN", "本轮回复状态已失效，请重新发送。")
            ident = self.identity()
            user_row = self._db.execute(
                "SELECT * FROM messages WHERE topic_id=? AND seq<? AND role='user' ORDER BY seq DESC LIMIT 1",
                (reply_row["topic_id"], reply_row["seq"]),
            ).fetchone()
            if not user_row:
                raise StoreError("STALE_TURN", "找不到对应的提问消息。")
            prior = self._db.execute(
                """SELECT role, kind, text FROM messages
                   WHERE topic_id=? AND seq<? AND epoch=? AND status='completed' AND kind IN ('chat','reply','proactive')
                   ORDER BY seq DESC LIMIT 16""",
                (reply_row["topic_id"], user_row["seq"], ident["epoch"]),
            ).fetchall()
            history = []
            budget = len(user_row["text"])
            for row in prior:
                if budget + len(row["text"]) > HISTORY_BUDGET:
                    break
                budget += len(row["text"])
                prefix = "[伙伴主动分享] " if row["kind"] == "proactive" else ""
                history.append({"role": row["role"], "text": prefix + row["text"]})
            history.reverse()
            history.append({"role": "user", "text": user_row["text"]})
        recalled = self.recall_context(user_row["text"], focus_episode_id=reply_row["episode_id"])
        return {
            "identity": ident,
            "history": history,
            "recalled": recalled,
            "question": user_row["text"],
        }

    def reply_record(self, reply_id: str) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute("SELECT * FROM messages WHERE id=?", (reply_id,)).fetchone()

    def finish_reply(self, reply_id: str, status: str, text: str = "", refs: dict | None = None) -> None:
        if status not in _TERMINAL:
            raise StoreError("INVALID_STATUS", "无效的回复状态。")
        clean_text = _checked(text, MAX_ANSWER, "回复") if (status == "completed" or text.strip()) else ""
        now = _now()
        with self._lock, self._db:
            self._db.execute(
                "UPDATE messages SET status=?, text=?, refs_json=?, updated_at=? WHERE id=? AND status='running'",
                (status, clean_text, json.dumps(refs or {}, ensure_ascii=False), now, reply_id),
            )

    def recent_chat_excerpt(self, limit: int = 12) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                """SELECT role, kind, text, created_at FROM messages
                   WHERE status='completed' AND kind IN ('chat','reply')
                   ORDER BY seq DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    # ---------- Autonomous Behavior Engine & Heartbeat Schedule ----------

    def _behavior_view(self, row, now_ms: int) -> dict:
        spec = _BEHAVIOR_BY_ID[row["behavior_id"]]
        daily_times = json.loads(row["daily_times_json"] or "[]")
        enabled = bool(row["enabled"])
        auto_enabled = bool(row["auto_enabled"])
        active_auto = enabled and auto_enabled
        today = datetime.fromtimestamp(now_ms / 1000).date()
        attempts_today = int(row["attempts"]) if row["day"] == today.isoformat() else 0
        limit = int(row["daily_limit"])
        due = int(row["due_at"])
        if active_auto:
            if attempts_today >= limit:
                if row["trigger_mode"] == "daily":
                    due = max(due, next_daily_due(now_ms, daily_times, start_tomorrow=True))
                else:
                    midnight = datetime.combine(today + timedelta(days=1), time.min)
                    due = max(due, int(midnight.timestamp() * 1000))
            elif due <= 0:
                due = compute_next_due(
                    now_ms, row["trigger_mode"], int(row["interval_minutes"]),
                    int(row["random_min_minutes"]), int(row["random_max_minutes"]),
                    daily_times, first_activation=True, rng=self._rng,
                )
        return {
            "id": spec["id"],
            "title": spec["title"],
            "category": spec["category"],
            "summary": spec["summary"],
            "enabled": enabled,
            "autoEnabled": auto_enabled,
            "postToChat": bool(row["post_to_chat"]),
            "triggerMode": row["trigger_mode"],
            "intervalMinutes": int(row["interval_minutes"]),
            "randomMinMinutes": int(row["random_min_minutes"]),
            "randomMaxMinutes": int(row["random_max_minutes"]),
            "dailyTimes": daily_times,
            "dailyLimit": limit,
            "attemptsToday": attempts_today,
            "nextAt": due if active_auto else None,
            "lastRunAt": row["last_run_at"],
            "lastStatus": row["last_status"],
            "lastMessage": row["last_message"],
        }

    def behaviors_state(self) -> dict:
        with self._lock:
            now_ms = _now()
            ident = self._identity_row()
            rows = {r["behavior_id"]: r for r in self._db.execute("SELECT * FROM behaviors")}
            items = [self._behavior_view(rows[spec["id"]], now_ms) for spec in BEHAVIOR_SPECS if spec["id"] in rows]
            logs = [
                {
                    "id": r["id"],
                    "behaviorId": r["behavior_id"],
                    "behaviorTitle": _BEHAVIOR_BY_ID.get(r["behavior_id"], {}).get("title", r["behavior_id"]),
                    "triggerSource": r["trigger_source"],
                    "status": r["status"],
                    "message": r["message"],
                    "episodeId": r["episode_id"],
                    "createdAt": r["created_at"],
                }
                for r in self._db.execute("SELECT * FROM behavior_logs ORDER BY created_at DESC, rowid DESC LIMIT 30")
            ]
            next_due = min((i["nextAt"] for i in items if i["nextAt"] is not None), default=None)
            return {
                "items": items,
                "activeAutoCount": sum(1 for i in items if i["enabled"] and i["autoEnabled"]),
                "nextAt": next_due,
                "quietHoursActive": is_quiet_now(now_ms, ident["quiet_start"], ident["quiet_end"]),
                "quietStart": ident["quiet_start"],
                "quietEnd": ident["quiet_end"],
                "logs": logs,
            }

    def configure_behavior(
        self,
        behavior_id: str,
        *,
        enabled: bool,
        auto_enabled: bool,
        post_to_chat: bool,
        trigger_mode: str,
        interval_minutes: int,
        random_min_minutes: int,
        random_max_minutes: int,
        daily_times: list[str],
        daily_limit: int,
    ) -> dict:
        if behavior_id not in _BEHAVIOR_BY_ID:
            raise StoreError("INVALID_PARAMS", "未知的伙伴行为项。")
        if type(enabled) is not bool or type(auto_enabled) is not bool or type(post_to_chat) is not bool:
            raise StoreError("INVALID_PARAMS", "行为开关参数必须为布尔值。")
        if trigger_mode not in _MODES:
            raise StoreError("INVALID_PARAMS", "触发方式仅支持定时间隔、定时时刻或随机触发。")
        interval = _check_int(interval_minutes, 5, 720, "定时间隔")
        rmin = _check_int(random_min_minutes, 5, 720, "随机最短间隔")
        rmax = _check_int(random_max_minutes, 5, 720, "随机最长间隔")
        if rmin >= rmax:
            raise StoreError("INVALID_PARAMS", "随机触发的最长间隔必须大于最短间隔。")
        times = _check_daily_times(daily_times)
        limit = _check_int(daily_limit, 1, 200, "每日上限")

        with self._lock, self._db:
            now_ms = _now()
            row = self._db.execute("SELECT * FROM behaviors WHERE behavior_id=?", (behavior_id,)).fetchone()
            was_active = bool(row["enabled"]) and bool(row["auto_enabled"])
            will_active = enabled and auto_enabled
            changed = (
                row["trigger_mode"] != trigger_mode
                or int(row["interval_minutes"]) != interval
                or int(row["random_min_minutes"]) != rmin
                or int(row["random_max_minutes"]) != rmax
                or json.loads(row["daily_times_json"] or "[]") != times
            )
            due_at = int(row["due_at"])
            if will_active:
                if not was_active:
                    due_at = (
                        max(due_at, now_ms + FIRST_DELAY_MS)
                        if trigger_mode == "interval"
                        else compute_next_due(now_ms, trigger_mode, interval, rmin, rmax, times, first_activation=True, rng=self._rng)
                    )
                elif changed or due_at <= 0:
                    due_at = compute_next_due(now_ms, trigger_mode, interval, rmin, rmax, times, first_activation=False, rng=self._rng)
            self._db.execute(
                """UPDATE behaviors
                   SET enabled=?, auto_enabled=?, post_to_chat=?, trigger_mode=?, interval_minutes=?,
                       random_min_minutes=?, random_max_minutes=?, daily_times_json=?, daily_limit=?, due_at=?
                   WHERE behavior_id=?""",
                (int(enabled), int(auto_enabled), int(post_to_chat), trigger_mode, interval, rmin, rmax,
                 json.dumps(times), limit, due_at, behavior_id),
            )
            return self.behaviors_state()

    def reserve_due_behavior(self, is_eligible=None, *, consolidation_threshold: int | None = None) -> tuple[str, str] | None:
        """A threshold can advance consolidation, never waive its automatic budget or policy."""
        with self._lock, self._db:
            now_ms = _now()
            ident = self._identity_row()
            if is_quiet_now(now_ms, ident["quiet_start"], ident["quiet_end"]):
                return None
            state = self.behaviors_state()
            due_items = [
                item for item in state["items"]
                if item["enabled"] and item["autoEnabled"]
                and item["nextAt"] is not None
                and (now_ms >= item["nextAt"] if consolidation_threshold is None else item["id"] == "memory_consolidate")
                and item["attemptsToday"] < item["dailyLimit"]
            ]
            if consolidation_threshold is not None and (
                not due_items or len(self.unconsolidated_episodes(consolidation_threshold)) < consolidation_threshold
            ):
                return None
            due_items.sort(key=lambda i: (i["nextAt"], i["id"]))
            for item in due_items:
                bid = item["id"]
                next_due = compute_next_due(
                    now_ms, item["triggerMode"], item["intervalMinutes"],
                    item["randomMinMinutes"], item["randomMaxMinutes"],
                    item["dailyTimes"], first_activation=False, rng=self._rng,
                )
                if is_eligible is not None:
                    ok, reason = is_eligible(bid)
                    if not ok:
                        self._db.execute(
                            "UPDATE behaviors SET due_at=?, last_run_at=?, last_status='skipped', last_message=? WHERE behavior_id=?",
                            (next_due, now_ms, reason, bid),
                        )
                        self._append_log_locked(bid, "auto", "skipped", reason, None, now_ms)
                        continue
                today_iso = datetime.fromtimestamp(now_ms / 1000).date().isoformat()
                self._db.execute(
                    """UPDATE behaviors SET due_at=?, day=?, attempts=?, last_run_at=?, last_status='running', last_message='正在自动执行…'
                       WHERE behavior_id=?""",
                    (next_due, today_iso, item["attemptsToday"] + 1, now_ms, bid),
                )
                self._db.execute("INSERT OR REPLACE INTO behavior_runs_v1 VALUES (?, 'auto')", (bid,))
                return bid, f"auto.{bid}." + _uid()
            return None

    def _append_log_locked(self, behavior_id: str, source: str, status: str, message: str, episode_id: str | None, now_ms: int, log_id: str | None = None) -> None:
        self._db.execute(
            "INSERT INTO behavior_logs VALUES (?, ?, ?, ?, ?, ?, ?)",
            (log_id or _uid(), behavior_id, source, status, (message or "")[:240], episode_id, now_ms),
        )
        self._db.execute(
            "DELETE FROM behavior_logs WHERE id NOT IN (SELECT id FROM behavior_logs ORDER BY created_at DESC LIMIT 100)"
        )

    def record_behavior_result(self, behavior_id: str, trigger_source: str, status: str, message: str, *, episode_id: str | None = None, log_id: str | None = None) -> None:
        if behavior_id not in _BEHAVIOR_BY_ID:
            return
        now = _now()
        with self._lock, self._db:
            self._db.execute(
                "UPDATE behaviors SET last_run_at=?, last_status=?, last_message=? WHERE behavior_id=?",
                (now, status, (message or "")[:240], behavior_id),
            )
            if status == "running":
                self._db.execute("INSERT OR REPLACE INTO behavior_runs_v1 VALUES (?, ?)", (behavior_id, trigger_source))
            else:
                self._db.execute("DELETE FROM behavior_runs_v1 WHERE behavior_id=?", (behavior_id,))
                self._append_log_locked(behavior_id, trigger_source, status, message, episode_id, now, log_id)

    def memory_stats(self) -> dict:
        with self._lock:
            facts_count = self._db.execute(
                "SELECT count(*) FROM facts WHERE archived=0 AND superseded_by IS NULL"
            ).fetchone()[0]
            episodes_count = self._db.execute("SELECT count(*) FROM episodes WHERE archived=0").fetchone()[0]
            goals_count = self._db.execute(
                "SELECT count(*) FROM facts WHERE archived=0 AND superseded_by IS NULL AND category='goal'"
            ).fetchone()[0]
            return {
                "factsCount": int(facts_count),
                "episodesCount": int(episodes_count),
                "goalsCount": int(goals_count),
                "coreBlocksCount": len(CORE_BLOCK_SPECS),
            }
