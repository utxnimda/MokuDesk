import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from apps.features.ai_workbench.backend.service import Workbench
from opendesk_worker.ai_errors import AiError
from opendesk_worker.protocol import ProtocolError


class BlockingModel:
    def __init__(self):
        self.calls = []
        self.started = threading.Event()
        self.finish = threading.Event()
        self.failure = False

    def public(self):
        return {"provider": "api", "configured": True, "model": "model", "agentDirectories": {"cursor": "private"}}

    def target(self):
        return ("api", "revision")

    def reply(self, messages, delta, cancelled, *, expected_target):
        if expected_target != self.target():
            raise AssertionError("Missing pinned settings")
        self.calls.append(messages)
        delta("partial")
        self.started.set()
        while not self.finish.wait(.01):
            if cancelled.is_set():
                raise AiError("CANCELLED", "已停止。")
        if self.failure:
            raise AiError("API_INCOMPLETE", "连接中断。")
        return "full answer"


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.model = BlockingModel()
        self.workbench = Workbench(self.directory, self.model)
        self.addCleanup(self.workbench.close)
        self.request = {"requestId": "a" * 32, "chatId": None, "text": "hello"}

    def test_stream_cancel_retry_and_complete_in_same_chat(self):
        job = self.workbench.send(self.request)
        self.assertTrue(self.model.started.wait(2))
        self.assertEqual(self.workbench.send(self.request)["text"], "partial")
        with self.assertRaises(ProtocolError):
            self.workbench.send({**self.request, "text": "other"})
        self.workbench.cancel({"id": job["id"]})
        self.workbench.thread.join(2)
        view = self.workbench.state({"chatId": job["chatId"]})
        self.assertEqual(view["run"]["status"], "cancelled")
        self.assertEqual([line["role"] for line in view["chat"]["messages"]], ["user"])
        self.model.finish.set()
        self.workbench.send({"requestId": "b" * 32, "chatId": job["chatId"], "text": "second"})
        self.workbench.thread.join(2)
        view = self.workbench.state({"chatId": job["chatId"]})
        self.assertEqual(self.model.calls, [[{"role": "user", "content": t}] for t in ("hello", "second")])
        self.assertEqual(view["chat"]["messages"][-1]["text"], "full answer")
        self.assertEqual(view["connection"], {"provider": "api", "configured": True, "model": "model"})

    def test_failed_stream_keeps_error_and_excludes_partial_from_history(self):
        self.model.failure = True
        self.model.finish.set()
        job = self.workbench.send(self.request)
        self.workbench.thread.join(2)
        view = self.workbench.state({"chatId": job["chatId"]})
        self.assertEqual(view["run"]["status"], "failed")
        self.assertEqual(view["run"]["error"], "连接中断。")
        self.assertEqual(view["chat"]["messages"][0]["status"], "failed")
        self.assertEqual(len(view["chat"]["messages"]), 1)

    def test_continue_legacy_chat_leaves_original_document_and_workspace_context_untouched(self):
        legacy_id = "e" * 32
        doc = {"id": legacy_id, "title": "旧对话", "updatedAt": 10, "nativeThreadId": "native",
               "workspace": "private-workspace", "connectionId": "former", "messages": [
                   {"id": "m", "role": "user", "text": "old text", "context": [{"name": "private attachment"}]},
                   {"id": "n", "role": "assistant", "text": "old answer", "status": "completed"}]}
        original = json.dumps(doc, ensure_ascii=False)
        with self.workbench.db:
            self.workbench.db.execute("INSERT INTO conversations VALUES(?,?)", (legacy_id, original))
        old = self.workbench.state({"chatId": legacy_id})
        self.assertEqual(old["chat"]["messages"][0], {"id": "m", "role": "user", "text": "old text"})
        self.assertTrue(old["chat"]["legacy"])
        self.assertFalse(self.model.calls)
        request = {**self.request, "chatId": legacy_id}
        self.model.finish.set()
        job = self.workbench.send(request)
        self.workbench.thread.join(2)
        self.assertNotEqual(job["chatId"], legacy_id)
        self.workbench.close()
        reopened = Workbench(self.directory, self.model)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.send(request)["status"], "completed")
        self.assertEqual(len(self.model.calls), 1)
        self.assertEqual([m["content"] for m in self.model.calls[0]], ["old text", "old answer", "hello"])
        self.assertEqual(reopened.db.execute("SELECT document FROM conversations").fetchone()[0], original)
        self.assertEqual(len(reopened.state({})["chats"]), 2)

    def test_models_discovery_and_per_workbench_model_selection(self):
        class CatalogModel:
            def __init__(self):
                self.chosen_models = []

            def public(self):
                return {"provider": "api", "configured": True, "model": ""}

            def target(self):
                return ("api", "rev-1")

            def list_models(self):
                return ["gpt-4.1-mini", "deepseek-chat"]

            def reply(self, messages, delta, cancelled, *, expected_target, model=None):
                self.chosen_models.append(model)
                delta("ok")
                return "ok"

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        catalog = CatalogModel()
        wb = Workbench(Path(temp.name), catalog)
        self.addCleanup(wb.close)

        with self.assertRaises(ProtocolError) as err:
            wb.send({"requestId": "c" * 32, "chatId": None, "text": "hello"})
        self.assertEqual(err.exception.code, "MODEL_REQUIRED")

        fetched = wb.models({})
        self.assertEqual(fetched["models"], ["gpt-4.1-mini", "deepseek-chat"])
        selected = wb.select_model({"model": "deepseek-chat"})
        self.assertEqual(selected["connection"]["model"], "deepseek-chat")
        self.assertEqual(wb.state({})["models"], ["gpt-4.1-mini", "deepseek-chat"])

        wb.send({"requestId": "d" * 32, "chatId": None, "text": "hello"})
        wb.thread.join(2)
        self.assertEqual(catalog.chosen_models, ["deepseek-chat"])
