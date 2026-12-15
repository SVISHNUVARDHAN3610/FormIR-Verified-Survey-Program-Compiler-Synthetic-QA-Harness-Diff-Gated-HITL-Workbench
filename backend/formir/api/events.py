"""In-process wakeups and SSE frame formatting for live run events."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from threading import Lock


class RunBroadcaster:
    """Thread-safe notification hub bridging background workers to async SSE streams."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._waiters: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = defaultdict(set)

    def subscribe(self, run_id: str) -> tuple[asyncio.AbstractEventLoop, asyncio.Event]:
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        with self._lock:
            self._waiters[run_id].add((loop, event))
        return loop, event

    def unsubscribe(self, run_id: str, token: tuple[asyncio.AbstractEventLoop, asyncio.Event]) -> None:
        with self._lock:
            waiters = self._waiters.get(run_id)
            if waiters is not None:
                waiters.discard(token)
                if not waiters:
                    self._waiters.pop(run_id, None)

    def publish(self, run_id: str) -> None:
        with self._lock:
            targets = tuple(self._waiters.get(run_id, ()))
        for loop, event in targets:
            if not loop.is_closed():
                loop.call_soon_threadsafe(event.set)


def format_sse(*, event_id: int, event_name: str, data: str) -> str:
    lines = [f"id: {event_id}", f"event: {event_name}"]
    for line in data.splitlines() or [""]:
        lines.append(f"data: {line}")
    return "\n".join(lines) + "\n\n"
