"""What every agent has in common.

An agent here is a small program with
  - a name and a goal (written in its class),
  - its own memory (a dict, saved to SQLite after it changes, so a restart resumes from it),
  - its own inbox, read in its own loop: it perceives a message, decides what to do, and acts by sending messages,
  - a heartbeat, so the Supervisor can tell it is alive.
Nothing calls an agent's methods from outside. Other agents can only send it messages.
"""
from __future__ import annotations

import asyncio
import time

from sepsisward.agents.bus import Bus, Message

HEARTBEAT_S = 1.0


class Agent:
    goal = ""

    def __init__(self, name: str, bus: Bus):
        self.name = name
        self.bus = bus
        self.inbox = bus.inbox(name)
        self.memory: dict = bus.store.load_memory(name) or self.initial_memory()
        self.last_beat = time.time()

    def initial_memory(self) -> dict:
        return {}

    def remember(self) -> None:
        self.bus.store.save_memory(self.name, self.memory)

    def send(self, to: str, kind: str, body: dict | None = None, reason: str = "") -> None:
        self.bus.send(Message(sender=self.name, to=to, kind=kind, body=body or {}, reason=reason))

    async def handle(self, msg: Message) -> None:
        """Override: what this agent does with one message."""

    async def run(self) -> None:
        """The agent's own loop: wait for a message (or a heartbeat timeout), handle it, repeat."""
        while True:
            self.last_beat = time.time()
            try:
                msg = await asyncio.wait_for(self.inbox.get(), timeout=HEARTBEAT_S)
            except asyncio.TimeoutError:
                await self.on_idle()
                continue
            await self.handle(msg)

    async def on_idle(self) -> None:
        """Override: anything the agent does on its own when no message has come for a second (e.g. check timers)."""
