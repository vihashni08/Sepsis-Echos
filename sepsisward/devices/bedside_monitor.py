"""Virtual bedside monitors: a SEPARATE program that plays the part of the ward's monitoring devices.

Like a real bedside monitor, it streams each bed's vital signs to the server over the network once every second
(WebSocket /ws/device). The server and the agents do not know or care that the device is virtual.

Where the numbers come from (say this plainly in the viva):
  - Every ICU hour, the device sends that hour's REAL row from PhysioNet (vitals and any lab results). Labs only ever
    come from these real rows.
  - In the seconds between two real hourly rows, it sends SIMULATED vitals: a straight line from one real value to
    the next, plus small random wobble of a realistic size (an AR(1) process, so each second is close to the last).
    These readings are marked simulated=True.
One ICU hour lasts `seconds_per_hour` real seconds (default 30), so each 1-second reading stands for 2 ICU minutes.

Run on its own:  .venv/bin/python -m sepsisward.devices.bedside_monitor --server ws://127.0.0.1:8000/ws/device
(The server starts it for you unless DEVICES=external.)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import time

import numpy as np
import pandas as pd
import websockets

from sepsisward.data import features as F
from sepsisward.ward.patients import COLUMNS, load_pool, pick_patients

# second-to-second wobble (standard deviation) and how much of it carries over to the next second
NOISE = {"HR": 1.5, "O2Sat": 0.4, "Resp": 0.7, "SBP": 2.0, "DBP": 1.5, "Temp": 0.015}
CARRY = 0.8
LIMITS = {"HR": (20, 220), "O2Sat": (50, 100), "Resp": (4, 60), "SBP": (40, 260), "DBP": (20, 160), "Temp": (32, 42)}


def _num(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


class Bed:
    def __init__(self, name: str, rng: np.random.RandomState):
        self.name, self.rng = name, rng
        self.patient = None

    def admit(self, pid: str, stay: pd.DataFrame) -> dict:
        self.patient, self.stay, self.h = pid, stay, 0
        self.filled = stay[F.VITALS].ffill().bfill()            # carried-forward vitals to draw lines between
        self.wobble = {v: 0.0 for v in F.VITALS}
        return {"type": "admit", "bed": self.name, "patient": pid, "age": float(stay["Age"].iloc[0]),
                "sex": "male" if stay["Gender"].iloc[0] == 1 else "female",
                "septic": bool(stay["onset_hour"].notna().iloc[0]), "hours": len(stay)}

    def real_row(self) -> dict:
        row = self.stay.iloc[self.h][COLUMNS].to_dict()
        return {k: (_num(v) if k not in ("patient_id",) else v) for k, v in row.items()}

    def live(self, frac: float) -> dict:
        """One simulated second: between real hour h and h+1, at fraction frac of the way."""
        a = self.filled.iloc[self.h]
        b = self.filled.iloc[min(self.h + 1, len(self.filled) - 1)]
        out = {}
        for v in F.VITALS:
            if pd.isna(a[v]):
                continue
            base = a[v] + (b[v] - a[v]) * frac if not pd.isna(b[v]) else a[v]
            self.wobble[v] = CARRY * self.wobble[v] + self.rng.randn() * NOISE[v]
            lo, hi = LIMITS[v]
            out[v] = round(float(min(max(base + self.wobble[v], lo), hi)), 2 if v == "Temp" else 1)
        return out


class Devices:
    def __init__(self, beds: int, seconds_per_hour: float, seed: int = 7):
        self.pool = load_pool()
        self.stays = {p: g.reset_index(drop=True) for p, g in self.pool.groupby("patient_id")}
        self.queue = pick_patients(self.pool, beds, seed)
        self.rng = np.random.RandomState(seed)
        self.beds = [Bed(f"Bed {i}", self.rng) for i in range(1, beds + 1)]
        self.seconds_per_hour = seconds_per_hour
        self.running = False
        self.hour, self.k = 0, 0                                   # ward hour, second within the hour

    def admit(self, bed: Bed) -> dict:
        pid = self.queue.pop(0)
        return bed.admit(pid, self.stays[pid])

    def second(self) -> list[dict]:
        """Everything the devices send in one second."""
        now, out = time.time(), []
        steps = max(int(round(self.seconds_per_hour)), 1)
        if self.k == 0:                                            # top of the hour: real rows, then the ward tick
            self.hour += 1
            for bed in self.beds:
                if bed.patient is None:
                    out.append(self.admit(bed))
                elif bed.h + 1 >= len(bed.stay):
                    out.append({"type": "stay_end", "bed": bed.name, "patient": bed.patient,
                                "septic": bool(bed.stay["onset_hour"].notna().iloc[0])})
                    out.append(self.admit(bed))
                else:
                    bed.h += 1
                out.append({"type": "hour", "bed": bed.name, "row": bed.real_row(), "sent_at": now})
            out.append({"type": "tick", "hour": self.hour, "sent_at": now})
        else:
            for bed in self.beds:
                out.append({"type": "reading", "bed": bed.name, "values": bed.live(self.k / steps), "simulated": True,
                            "icu_hour": int(bed.stay["hour"].iloc[bed.h]), "minute": int(60 * self.k / steps),
                            "sent_at": now})
        self.k = (self.k + 1) % steps
        return out


async def main(server: str, beds: int, seconds_per_hour: float) -> None:
    dev = Devices(beds, seconds_per_hour)
    while True:
        try:
            async with websockets.connect(server, max_size=None) as ws:
                await ws.send(json.dumps({"type": "hello", "beds": [b.name for b in dev.beds],
                                          "running": dev.running, "seconds_per_hour": dev.seconds_per_hour}))

                async def listen():
                    async for raw in ws:                           # controls from the dashboard, via the server
                        c = json.loads(raw)
                        if c.get("type") == "control":
                            dev.running = c.get("running", dev.running)
                            dev.seconds_per_hour = c.get("seconds_per_hour") or dev.seconds_per_hour
                            if c.get("step"):
                                for _ in range(max(int(round(dev.seconds_per_hour)), 1)):
                                    for m in dev.second():
                                        await ws.send(json.dumps(m))

                listener = asyncio.create_task(listen())
                while not listener.done():
                    t0 = time.time()
                    if dev.running:
                        for m in dev.second():
                            await ws.send(json.dumps(m))
                    await asyncio.sleep(max(0.0, 1.0 - (time.time() - t0)))
        except (OSError, websockets.ConnectionClosed):
            await asyncio.sleep(1.0)                               # server not up yet, or restarted: try again


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--server", default="ws://127.0.0.1:8000/ws/device")
    ap.add_argument("--beds", type=int, default=8)
    ap.add_argument("--seconds-per-hour", type=float, default=30)
    a = ap.parse_args()
    asyncio.run(main(a.server, a.beds, a.seconds_per_hour))
