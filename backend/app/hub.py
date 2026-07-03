"""WebSocket broadcast hub.

Background threads (the flusher, the alert evaluator, the demo generator) live
outside the asyncio loop and can't touch sockets directly. They call `notify()`
(thread-safe), which sets an asyncio.Event via `call_soon_threadsafe`. One
broadcaster task wakes on that event — debounced so a burst of flushes coalesces
into a single push — builds a fresh snapshot, and fans it out to all clients. A
periodic tick also fires so time-based state (the rolling ingest-rate window)
stays live even when nothing is being ingested.
"""

import asyncio
import json
from typing import Any, Callable, Dict, List, Optional

from fastapi import WebSocket


class Hub:
    def __init__(self) -> None:
        self._clients: List[WebSocket] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._dirty: Optional[asyncio.Event] = None
        self._build: Optional[Callable[[], Dict[str, Any]]] = None

    def bind(self, loop: asyncio.AbstractEventLoop, build: Callable[[], Dict[str, Any]]) -> None:
        self._loop = loop
        self._dirty = asyncio.Event()
        self._build = build

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self._clients:
            self._clients.remove(ws)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def notify(self) -> None:
        if self._loop is not None and self._dirty is not None:
            self._loop.call_soon_threadsafe(self._dirty.set)

    def _payload(self) -> str:
        assert self._build is not None
        return json.dumps({"type": "snapshot", **self._build()}, default=str)

    async def send_snapshot(self, ws: WebSocket) -> None:
        try:
            await ws.send_text(self._payload())
        except Exception:  # noqa: BLE001
            self.disconnect(ws)

    async def broadcast(self) -> None:
        if not self._clients:
            return
        payload = self._payload()
        for ws in list(self._clients):
            try:
                await ws.send_text(payload)
            except Exception:  # noqa: BLE001
                self.disconnect(ws)

    async def run(self, debounce: float = 0.15, tick: float = 1.0) -> None:
        assert self._dirty is not None, "call bind() before run()"
        while True:
            try:
                await asyncio.wait_for(self._dirty.wait(), timeout=tick)
            except asyncio.TimeoutError:
                pass
            self._dirty.clear()
            await self.broadcast()
            await asyncio.sleep(debounce)
