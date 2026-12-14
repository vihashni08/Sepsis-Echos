"""Supervisor agent. Goal: keep the team running.

Every second it checks each agent: is its task still running, and has it beaten its heart in the last few seconds?
If not, it starts a fresh copy. The fresh copy loads its memory from SQLite and reads the same inbox, so it carries on
where the old one stopped, and messages that arrived while it was down are still waiting for it.
"""
from __future__ import annotations

import asyncio
import time
from typing import Callable

from sepsisward.agents.base import Agent

STALE_S = 5.0


class Supervisor:
    def __init__(self, bus, factories: dict[str, Callable[[], Agent]]):
        self.bus = bus
        self.factories = factories
        self.agents: dict[str, Agent] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.restarts: dict[str, int] = {n: 0 for n in factories}

    def start(self, name: str) -> None:
        agent = self.factories[name]()
        self.agents[name] = agent
        self.tasks[name] = asyncio.create_task(agent.run(), name=name)

    def start_all(self) -> None:
        for n in self.factories:
            self.start(n)

    def kill(self, name: str) -> None:
        """Crash an agent on purpose (for the demo's robustness test)."""
        self.tasks[name].cancel()
        self.bus.emit({"type": "agent", "name": name, "status": "down"})
        self.bus.send_note("supervisor", f"{name} crashed (killed from the dashboard).")

    def status(self) -> list[dict]:
        now = time.time()
        return [{"name": n, "goal": a.goal, "alive": not self.tasks[n].done() and now - a.last_beat < STALE_S,
                 "restarts": self.restarts[n], "inbox": self.bus.inbox(n).qsize()} for n, a in self.agents.items()]

    async def run(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            now = time.time()
            for n, a in list(self.agents.items()):
                if self.tasks[n].done() or now - a.last_beat > STALE_S:
                    if not self.tasks[n].done():
                        self.tasks[n].cancel()
                    waiting = self.bus.inbox(n).qsize()
                    self.start(n)
                    self.restarts[n] += 1
                    self.bus.emit({"type": "agent", "name": n, "status": "restarted"})
                    self.bus.send_note("supervisor", f"{n} was down; restarted it from its saved memory. "
                                                     f"{waiting} message(s) were waiting in its inbox, none lost.")
            self.bus.emit({"type": "agents", "agents": self.status()})
