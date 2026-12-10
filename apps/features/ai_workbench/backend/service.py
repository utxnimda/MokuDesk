"""Local chat history and one cancellable, explicitly started shared-AI request."""
from __future__ import annotations

import atexit
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from opendesk_worker.ai_errors import AiError
from opendesk_worker.ai_storage import config_lock
from opendesk_worker.protocol import ProtocolError
from opendesk_worker.registry import MethodResult


def invalid(message):
    return ProtocolError("INVALID_PARAMS", message)


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise invalid("对话或请求编号无效。")
    return value


def now():
    return time.time_ns() // 1_000_000


class Workbench:
    def __init__(self, directory, ai):
        self.ai = ai
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.thread = None
        self.active_id = None
        self.partial = ""
        self.storage_failure = None
        if not directory.is_absolute():
            raise ProtocolError("DATA_DIRECTORY", "请使用 OpenDesk 打开 AI 工作台。")
        directory.mkdir(parents=True, exist_ok=True)
        with ExitStack() as resources:
            # Earlier Web App packages hold the same OS lock for their service lifetime.
            resources.enter_context(config_lock(directory / ".instance.lock"))
            self.db = sqlite3.connect(directory / "workbench.sqlite3", check_same_thread=False)
            resources.callback(self.db.close)
            self.db.row_factory = sqlite3.Row
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ProtocolError("DATA_VERSION", "AI 工作台数据版本不兼容，原文件已保留。")
            if version == 0 and self.db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise ProtocolError("DATA_VERSION", "无法识别 AI 工作台数据库，原文件已保留。")
            with self.db:
                # The 0.5.x conversation table remains readable, including on downgrade.
                self.db.execute("CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, document TEXT NOT NULL)")
                self.db.execute("""CREATE TABLE IF NOT EXISTS shared_chats(
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, messages TEXT NOT NULL, updated INTEGER NOT NULL)""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS shared_runs(
                    id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, signature TEXT NOT NULL,
                    status TEXT NOT NULL, error TEXT)""")
                self.db.execute("CREATE TABLE IF NOT EXISTS shared_prefs(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                pending = self.db.execute("SELECT id,chat_id FROM shared_runs WHERE status IN ('running','cancelling')").fetchall()
                for run in pending:
                    doc = self.db.execute("SELECT messages FROM shared_chats WHERE id=?", (run["chat_id"],)).fetchone()
                    history = json.loads(doc["messages"])
                    for message in history:
                        if message["id"] == run["id"]:
                            message["status"] = "interrupted"
                    self.db.execute("UPDATE shared_chats SET messages=? WHERE id=?", (json.dumps(history, ensure_ascii=False), run["chat_id"]))
                    self.db.execute("UPDATE shared_runs SET status='interrupted', error='上次退出时回复尚未完成。' WHERE id=?", (run["id"],))
                self.db.execute("PRAGMA user_version=1")
            self.resources = resources.pop_all()

    def _pref(self, key):
        row = self.db.execute("SELECT value FROM shared_prefs WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def _set_pref(self, key, value):
        with self.db:
            self.db.execute("INSERT INTO shared_prefs(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def _selected_model(self):
        value = self._pref("model")
        return value if isinstance(value, str) else ""

    def _cached_models(self, target):
        if not target or target[0] != "api":
            return []
        raw = self._pref("models_cache")
        if not raw:
            return []
        try:
            doc = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(doc, dict) or doc.get("revision") != target[1] or not isinstance(doc.get("models"), list):
            return []
        return [m for m in doc["models"] if isinstance(m, str) and m]

    def _effective_connection(self):
        connection = self.ai.public()
        provider = connection["provider"]
        model = (self._selected_model() or connection["model"]) if provider == "api" else connection["model"]
        return {"provider": provider, "model": model, "configured": connection["configured"]}

    def models(self, _params):
        target = self.ai.target()
        if target is None or target[0] != "api":
            raise ProtocolError("NOT_CONFIGURED", "请先在 OpenDesk 设置的「通用 AI」中保存 API 地址与 Key。")
        items = self.ai.list_models()
        with self.lock:
            self._set_pref("models_cache", json.dumps({"revision": target[1], "models": items}, ensure_ascii=False))
            return {"models": items, "connection": self._effective_connection()}

    def select_model(self, params):
        raw = params.get("model")
        if not isinstance(raw, str):
            raise invalid("模型 ID 无效。")
        clean = raw.strip()
        if not clean or len(clean) > 128 or any(ord(c) < 33 or ord(c) == 127 for c in clean):
            raise invalid("模型 ID 长度应为 1 至 128 个非空白字符。")
        with self.lock:
            if self.active_id:
                raise ProtocolError("BUSY", "请先结束进行中的回复再切换模型。")
            self._set_pref("model", clean)
            return {"connection": self._effective_connection()}

    def _chat(self, chat_id):
        row = self.db.execute("SELECT * FROM shared_chats WHERE id=?", (chat_id,)).fetchone()
        if row:
            return row["title"], json.loads(row["messages"]), False
        row = self.db.execute("SELECT document FROM conversations WHERE id=?", (chat_id,)).fetchone()
        if not row:
            raise ProtocolError("NOT_FOUND", "找不到这段对话，请刷新会话列表。")
        legacy = json.loads(row["document"])
        return legacy["title"], legacy["messages"], True

    def state(self, params):
        chat_id = params.get("chatId")
        if chat_id is not None:
            identity(chat_id)
        with self.lock:
            threads = self.db.execute("""SELECT id,title,updated FROM shared_chats
                UNION ALL SELECT id, json_extract(document,'$.title'), json_extract(document,'$.updatedAt')
                FROM conversations ORDER BY updated DESC""")
            items = [dict(row) for row in threads]
            chat = None
            if chat_id:
                title, history, legacy = self._chat(chat_id)
                end = params.get("before", len(history))
                if type(end) is not int or not 0 <= end <= len(history):
                    raise invalid("历史消息页码无效。")
                messages = []
                size = 0
                start = end
                while start > 0 and size < 180000:
                    item = history[start - 1]
                    messages.append({key: item[key] for key in ("id", "role", "text", "status") if key in item})
                    size += len(item["text"])
                    start -= 1
                chat = {"id": chat_id, "title": title, "messages": messages[::-1], "before": start, "legacy": legacy}
            run = None
            if chat_id:
                row = self.db.execute("SELECT id FROM shared_runs WHERE chat_id=? ORDER BY rowid DESC LIMIT 1", (chat_id,)).fetchone()
                if row:
                    run = self.run({"id": row["id"]})
            connection = self._effective_connection()
            target = self.ai.target()
            return {"chats": items, "chat": chat, "run": run, "activeId": self.active_id,
                    "connection": connection, "models": self._cached_models(target)}

    def run(self, params):
        rid = identity(params["id"])
        with self.lock:
            row = self.db.execute("SELECT id,chat_id AS chatId,status,error FROM shared_runs WHERE id=?", (rid,)).fetchone()
            if not row:
                raise ProtocolError("NOT_FOUND", "找不到这次回复。")
            if self.storage_failure == rid:
                raise ProtocolError("STORAGE_ERROR", "本轮回复的最终状态未能保存，请检查磁盘后重开工作台。")
            return dict(row, text=self.partial if rid == self.active_id else "")

    def send(self, params):
        rid = identity(params["requestId"])
        source = params["chatId"]
        if source is not None:
            identity(source)
        text = params["text"]
        if not isinstance(text, str) or not text.strip() or len(text) > 12000:
            raise invalid("请输入 1 至 12000 字的消息。")
        text = text.strip()
        signature = hashlib.sha256(json.dumps([source, text], ensure_ascii=False).encode()).hexdigest()
        with self.lock:
            old = self.db.execute("SELECT signature FROM shared_runs WHERE id=?", (rid,)).fetchone()
            if old:
                if old["signature"] != signature:
                    raise invalid("同一请求编号已用于另一条消息。")
                return self.run({"id": rid})
            if self.active_id:
                raise ProtocolError("BUSY", "请先结束进行中的回复。")
            target = self.ai.target()
            if target is None:
                raise ProtocolError("NOT_CONFIGURED", "请先在 OpenDesk 设置的「通用 AI」中选择并保存连接。")
            selected_model = None
            if target[0] == "api":
                own_model = self._selected_model()
                fallback_model = self.ai.public().get("model", "")
                if not (own_model or fallback_model):
                    raise ProtocolError("MODEL_REQUIRED", "请先在下方拉取并选择要使用的模型。")
                selected_model = own_model or None
            title, history, legacy = self._chat(source) if source else (text[:40], [], False)
            chat_id = uuid.uuid4().hex if legacy or not source else source
            if legacy:
                title = title[:100] + " · 续聊"
                # Do not copy historical workspace attachments, credentials or agent metadata.
                history = [{k: m[k] for k in ("id", "role", "text", "status") if k in m} for m in history]
            if len(history) >= 200:
                raise ProtocolError("CHAT_LIMIT", "该对话已满，请开启新对话。")
            messages = [{"role": "user", "content": text}]
            budget = 32000 - len(text)
            for item in reversed(history):
                if item["role"] not in ("user", "assistant") or item.get("status", "completed") != "completed":
                    continue
                if len(item["text"]) > budget:
                    break
                messages.append({"role": item["role"], "content": item["text"]})
                budget -= len(item["text"])
            messages.reverse()
            history.append({"id": rid, "role": "user", "text": text, "status": "running"})
            with self.db:
                self.db.execute("INSERT INTO shared_chats VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET messages=excluded.messages,updated=excluded.updated",
                                (chat_id, title, json.dumps(history, ensure_ascii=False), now()))
                self.db.execute("INSERT INTO shared_runs VALUES(?,?,?,'running',NULL)", (rid, chat_id, signature))
            self.active_id = rid
            self.stop.clear()
            self.partial = ""
            self.thread = threading.Thread(target=self._execute, args=(rid, chat_id, history, messages, target, selected_model), daemon=True)
            self.thread.start()
            return self.run({"id": rid})

    def _delta(self, text):
        with self.lock:
            if self.stop.is_set():
                raise AiError("CANCELLED", "回复已停止。")
            self.partial += text

    def _execute(self, rid, chat_id, history, messages, target, selected_model=None):
        answer = None
        error = None
        status = "completed"
        try:
            if selected_model:
                answer = self.ai.reply(messages, self._delta, self.stop, expected_target=target, model=selected_model)
            else:
                answer = self.ai.reply(messages, self._delta, self.stop, expected_target=target)
            if not isinstance(answer, str) or not answer.strip():
                raise AiError("AI_EMPTY", "模型未返回有效的文字回复。")
        except AiError as exc:
            status = "cancelled" if exc.code == "CANCELLED" else "failed"
            error = exc.message
        except Exception:
            status, error = "failed", "模型调用异常，请检查通用 AI 设置后重试。"
        with self.lock:
            if self.stop.is_set() and status == "completed":
                status = "cancelled"
            history[-1]["status"] = status
            if status == "completed":
                history.append({"id": uuid.uuid4().hex, "role": "assistant", "text": answer, "status": status})
            try:
                with self.db:
                    self.db.execute("UPDATE shared_chats SET messages=?,updated=? WHERE id=?", (json.dumps(history, ensure_ascii=False), now(), chat_id))
                    self.db.execute("UPDATE shared_runs SET status=?,error=? WHERE id=?", (status, error, rid))
            except sqlite3.Error:
                self.storage_failure = rid
            finally:
                self.active_id = None
                self.partial = ""

    def cancel(self, params):
        rid = identity(params["id"])
        with self.lock:
            if rid == self.active_id:
                self.stop.set()
                with self.db:
                    self.db.execute("UPDATE shared_runs SET status='cancelling' WHERE id=?", (rid,))
            return self.run(params)

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(3)
            if self.thread.is_alive():
                return  # The worker exits with its lock still held until process termination.
        self.resources.close()


def register(registry):
    service = None

    def bind(fn, required, optional=()):
        def handle(params):
            nonlocal service
            if not set(required) <= params.keys() <= set(required + optional):
                raise invalid("聊天请求字段无效。")
            try:
                if service is None:
                    from opendesk_worker.ai import SharedAI
                    service = Workbench(Path(os.environ.get("OPENDESK_MODULE_DATA_DIR", "")), SharedAI())
                    atexit.register(service.close)
                return MethodResult(fn(service, params))
            except AiError as exc:
                raise ProtocolError(exc.code, exc.message) from None
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
                raise ProtocolError("STORAGE_ERROR", "无法读取或写入工作台数据，请检查模块数据目录。") from exc
        return handle

    registry.register("ai.chat.state", bind(Workbench.state, (), ("chatId", "before")))
    registry.register("ai.chat.send", bind(Workbench.send, ("requestId", "chatId", "text")))
    registry.register("ai.chat.run", bind(Workbench.run, ("id",)))
    registry.register("ai.chat.cancel", bind(Workbench.cancel, ("id",)))
    registry.register("ai.chat.models", bind(Workbench.models, ()))
    registry.register("ai.chat.model", bind(Workbench.select_model, ("model",)))
