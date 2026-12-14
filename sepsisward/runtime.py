"""Puts the whole system together: storage, bus, agents, Supervisor and the ward clock."""
from __future__ import annotations

import asyncio
from pathlib import Path

from sepsisward.agents.alert_agent import AlertAgent
from sepsisward.agents.bed_monitor import BedMonitor
from sepsisward.agents.bus import Bus
from sepsisward.agents.care_planner import CarePlanner
from sepsisward.agents.coordinator import Coordinator
from sepsisward.agents.risk_agent import RiskAgent
from sepsisward.agents.store import Store
from sepsisward.agents.supervisor import Supervisor
from sepsisward.model.model import SepsisModel
from sepsisward.ward.stream import Ward

DB = Path(__file__).resolve().parents[1] / "data" / "ward.sqlite"


class Runtime:
    def __init__(self, beds: int = 8, seconds_per_hour: float = 3.0, db: Path | str = DB):
        self.store = Store(db)
        self.store.reset()                         # each run of the server starts a fresh ward
        self.bus = Bus(self.store)
        self.beds = [f"Bed {i}" for i in range(1, beds + 1)]
        self.model = SepsisModel.load()
        factories = {f"monitor_{b}": (lambda b=b: BedMonitor(f"monitor_{b}", self.bus, b)) for b in self.beds}
        factories |= {"risk_agent": lambda: RiskAgent("risk_agent", self.bus, self.model),
                      "coordinator": lambda: Coordinator("coordinator", self.bus, self.beds),
                      "alert_agent": lambda: AlertAgent("alert_agent", self.bus),
                      "care_planner": lambda: CarePlanner("care_planner", self.bus)}
        self.supervisor = Supervisor(self.bus, factories)
        self.ward = Ward(self.bus, self.beds, seconds_per_hour)
        self.tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        self.supervisor.start_all()
        self.ward.start()
        self.tasks = [asyncio.create_task(self.supervisor.run()), asyncio.create_task(self.ward.run())]

    async def stop(self) -> None:
        for t in self.tasks + list(self.supervisor.tasks.values()):
            t.cancel()
