"""In-process event bus that feeds the supervisor console over Server-Sent Events.

Cloud Run is deployed with --max-instances=1 for the demo, so an in-memory bus is
enough. Every event is also written to the structured log (Cloud Logging picks it up).
"""
import asyncio
import json
import logging
import time
import uuid
from collections import deque
from typing import Any

log = logging.getLogger("saathi.events")


class EventBus:
    def __init__(self, history: int = 300) -> None:
        self._subs: set[asyncio.Queue] = set()
        self._history: deque[dict] = deque(maxlen=history)

    def publish(self, kind: str, session_id: str | None = None, **data: Any) -> dict:
        event = {
            "id": uuid.uuid4().hex[:12],
            "ts": time.time(),
            "kind": kind,
            "session": session_id,
            **data,
        }
        self._history.append(event)
        log.info(json.dumps({"event": kind, **{k: v for k, v in event.items() if k != "kind"}}, default=str))
        for q in list(self._subs):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass
        return event

    def history(self) -> list[dict]:
        return list(self._history)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)


bus = EventBus()
