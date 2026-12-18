"""Job lifecycles shared by partner scheduling and execution."""
from __future__ import annotations

from dataclasses import dataclass, field
import threading
from uuid import uuid4

from .records import _now


@dataclass
class ActiveReply:
    id: str
    topic_id: str
    stop: threading.Event = field(default_factory=threading.Event)
    text: str = ""
    status: str = "running"
    error: str = ""
    storage_failure: bool = False
    failure_pending: bool = False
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
