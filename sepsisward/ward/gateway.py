"""Device gateway: where readings from the bedside monitors enter the system.

The bedside monitors (a separate program) connect to the server's /ws/device socket and stream JSON. The gateway turns
each device message into a bus message for the right agent:
    admit / stay_end / hour (real hourly row) / reading (live, every second)  ->  that bed's Bed Monitor
    tick (a new ward hour)                                                     ->  Nurse Coordinator
It also passes the dashboard's clock controls back to the devices, and readings typed at the bedside panel to the bed.
"""
from __future__ import annotations

import collections
import time

from sepsisward.agents.bus import Bus, Message
from sepsisward.data import features as F


class Gateway:
    def __init__(self, bus: Bus, beds: list[str]):
        self.bus = bus
        self.beds = beds
        self.device = None                     # the connected device socket (None = no devices online)
        self.hour = 0
        self.running = False
        self.seconds_per_hour = 30.0
        self.arrivals = collections.deque(maxlen=200)

    def send(self, to: str, kind: str, body: dict, reason: str = "") -> None:
        self.bus.send(Message(sender="devices", to=to, kind=kind, body=body, reason=reason))

    async def from_device(self, m: dict) -> None:
        t = m.get("type")
        if t == "hello":
            self.running, self.seconds_per_hour = m["running"], m["seconds_per_hour"]
            self.bus.send_note("devices", f"Bedside monitors online for {len(m['beds'])} beds.")
        elif t == "admit":
            self.send(f"monitor_{m['bed']}", "admit", m, reason=f"Patient {m['patient']} admitted to {m['bed']}.")
        elif t == "stay_end":
            self.send(f"monitor_{m['bed']}", "stay_end", m,
                      reason=f"{m['bed']}: {'sepsis diagnosed' if m['septic'] else 'stay ended without sepsis'}.")
        elif t == "hour":
            self.send(f"monitor_{m['bed']}", "hour", m)
        elif t == "reading":
            self.arrivals.append(time.time())
            self.send(f"monitor_{m['bed']}", "reading", m)
        elif t == "tick":
            self.hour = m["hour"]
            self.bus.clock_hour = self.hour
            self.send("coordinator", "tick", {"hour": self.hour})
        if t in ("hello", "tick"):
            self.emit_clock()

    def readings_per_second(self) -> float:
        now = time.time()
        return sum(1 for t in self.arrivals if now - t < 5) / 5

    def clock(self) -> dict:
        return {"type": "clock", "hour": self.hour, "running": self.running, "seconds_per_hour": self.seconds_per_hour,
                "devices_online": self.device is not None, "readings_per_second": self.readings_per_second()}

    def emit_clock(self) -> None:
        self.bus.emit(self.clock())

    async def control(self, running: bool | None = None, seconds_per_hour: float | None = None, step: bool = False):
        if running is not None:
            self.running = running
        if seconds_per_hour:
            self.seconds_per_hour = max(5.0, min(seconds_per_hour, 120.0))
        if self.device is not None:
            await self.device.send_json({"type": "control", "running": self.running,
                                         "seconds_per_hour": self.seconds_per_hour, "step": step})
        self.emit_clock()

    def bedside(self, bed: str, values: dict) -> None:
        """A reading typed in at the bedside panel by a nurse (or the examiner)."""
        self.send(f"monitor_{bed}", "reading", {"bed": bed, "values": values, "manual": True, "sent_at": time.time()},
                  reason=f"Bedside reading entered for {bed}: " +
                         ", ".join(f"{F.NAMES.get(k, k)} {v}" for k, v in values.items()) + ".")
