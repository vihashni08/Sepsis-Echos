"""The message bus: the only way agents talk to each other.

Every agent has a named inbox (an asyncio queue). An agent sends a Message addressed to another agent's name; the bus
  1. saves it to SQLite (so the whole conversation can be replayed and shown, and nothing is lost if an agent crashes),
  2. puts it in the receiver's inbox,
  3. tells any listeners (the dashboard's WebSocket) so the conversation appears live.

The inboxes belong to the bus, not to the agents. If an agent crashes, messages for it wait in its inbox until the
Supervisor restarts it, so no message is lost.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from sepsisward.agents.store import Store

_ids = itertools.count(1)


@dataclass
class Message:
    sender: str
    to: str
    kind: str                     # what the message is, e.g. "reading", "risk_request", "bid", "award"
    body: dict = field(default_factory=dict)
    reason: str = ""              # one plain-English line: why the sender sent it (shown in the live feed)
    id: int = field(default_factory=lambda: next(_ids))
    time: float = field(default_factory=time.time)
    ward_hour: int | None = None  # the ward clock's hour when it was sent


class Bus:
    def __init__(self, store: Store):
        self.store = store
        self.inboxes: dict[str, asyncio.Queue] = {}
        self.listeners: list[Callable[[dict], Any]] = []
        self.clock_hour = 0
        self.quiet_kinds = {"reading", "hour", "snapshot", "snapshot_request", "auction", "bid", "risk_request", "risk", "tick", "not_awarded", "nurse_task"}
        # ^ saved to SQLite, but too frequent to show in the live conversation feed

    def inbox(self, name: str) -> asyncio.Queue:
        return self.inboxes.setdefault(name, asyncio.Queue())

    def send(self, msg: Message) -> None:
        msg.ward_hour = self.clock_hour
        if msg.kind != "reading":                  # live seconds are not logged one by one (8 a second)
            self.store.log_message(msg.id, msg.time, msg.ward_hour, msg.sender, msg.to, msg.kind,
                                   json.dumps(msg.body, default=float), msg.reason)
        if msg.to != "dashboard":                   # the dashboard is a screen, not an agent: it only listens
            self.inbox(msg.to).put_nowait(msg)
        if msg.kind not in self.quiet_kinds:
            self.emit({"type": "message", "message": _public(msg)})

    def send_note(self, sender: str, text: str) -> None:
        """A message for the dashboard's conversation feed only."""
        self.send(Message(sender=sender, to="dashboard", kind="note", reason=text))

    def emit(self, event: dict) -> None:
        """Push an event to every listener (the dashboard)."""
        for fn in list(self.listeners):
            fn(event)


def _public(msg: Message) -> dict:
    d = asdict(msg)
    d["body"] = {k: v for k, v in d["body"].items() if k not in ("history", "features")}   # keep the live feed small
    return d
