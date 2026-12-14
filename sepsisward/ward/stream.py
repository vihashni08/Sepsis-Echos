"""The ward: beds, the ward clock, and the stream of readings.

The ward replays real ICU stays the model never trained on (the 300-patient "ward pool"). Each tick of the clock is one
ICU hour; by default one hour plays every 3 seconds. On each tick every bed's Bed Monitor gets that hour's row, then the
Nurse Coordinator gets a "tick" to run its auction. When a stay ends (sepsis diagnosed, or the stay is over) the bed's
monitor is told the outcome and the next patient is admitted.

The bedside panel on the dashboard can add a reading at any moment (manual=True). That is the live input.
"""
from __future__ import annotations

import asyncio
import math
from pathlib import Path

import numpy as np
import pandas as pd

from sepsisward.agents.bus import Bus, Message
from sepsisward.data import features as F

POOL = Path(__file__).resolve().parents[2] / "data" / "ward_pool.parquet"
COLUMNS = ["patient_id", "hour", "Age", "Gender", "ICULOS"] + F.VITALS + F.LABS


def pick_patients(pool: pd.DataFrame, beds: int, seed: int = 7) -> list[str]:
    """Half the beds get a patient who later develops sepsis (onset after 24 h, so there is a story to watch);
    the rest get stays of 30 to 90 hours with no sepsis. Then everyone else in the pool, as later admissions."""
    stays = pool.groupby("patient_id").agg(hours=("hour", "size"), onset=("onset_hour", "first"))
    rng = np.random.RandomState(seed)
    septic = stays[stays.onset.between(18, 96)].index.to_numpy()
    calm = stays[stays.onset.isna() & stays.hours.between(30, 90)].index.to_numpy()
    n_septic = min(beds // 2, len(septic))
    first = list(rng.choice(septic, n_septic, replace=False)) + list(rng.choice(calm, beds - n_septic, replace=False))
    rng.shuffle(first)
    rest = [p for p in rng.permutation(stays.index.to_numpy()) if p not in set(first)]
    return first + rest


def clean(row: dict) -> dict:
    return {k: (None if isinstance(v, float) and math.isnan(v) else (v.item() if hasattr(v, "item") else v))
            for k, v in row.items()}


class Ward:
    def __init__(self, bus: Bus, beds: list[str], seconds_per_hour: float = 3.0):
        self.bus = bus
        self.beds = beds
        self.seconds_per_hour = seconds_per_hour
        self.pool = pd.read_parquet(POOL)
        self.stays = {p: g[COLUMNS + ["onset_hour"]].reset_index(drop=True) for p, g in self.pool.groupby("patient_id")}
        self.queue = pick_patients(self.pool, len(beds))
        self.occupant: dict[str, dict] = {}
        self.hour = 0
        self.running = False

    def send(self, to: str, kind: str, body: dict, reason: str = "") -> None:
        self.bus.send(Message(sender="ward", to=to, kind=kind, body=body, reason=reason))

    def admit(self, bed: str) -> None:
        pid = self.queue.pop(0)
        stay = self.stays[pid]
        self.occupant[bed] = {"patient": pid, "row": 0, "septic": bool(stay["onset_hour"].notna().iloc[0])}
        self.send(f"monitor_{bed}", "admit", {"patient": pid, "age": float(stay["Age"].iloc[0]),
                                              "sex": "male" if stay["Gender"].iloc[0] == 1 else "female"},
                  reason=f"Patient {pid} admitted to {bed}.")

    def start(self) -> None:
        for bed in self.beds:
            if bed not in self.occupant:
                self.admit(bed)

    async def step(self) -> None:
        """One ward hour."""
        self.hour += 1
        self.bus.clock_hour = self.hour
        for bed in self.beds:
            occ = self.occupant[bed]
            stay = self.stays[occ["patient"]]
            if occ["row"] >= len(stay):
                self.send(f"monitor_{bed}", "stay_end", {"septic": occ["septic"]},
                          reason=f"{bed}: {'sepsis diagnosed' if occ['septic'] else 'stay ended without sepsis'}.")
                self.admit(bed)
                occ = self.occupant[bed]
                stay = self.stays[occ["patient"]]
            row = clean(stay.iloc[occ["row"]][COLUMNS].to_dict())
            occ["row"] += 1
            self.send(f"monitor_{bed}", "reading", {"row": row})
        self.send("coordinator", "tick", {"hour": self.hour})
        self.bus.emit({"type": "clock", "hour": self.hour, "running": self.running,
                       "seconds_per_hour": self.seconds_per_hour})

    def bedside(self, bed: str, values: dict) -> None:
        """A reading typed in at the bedside panel."""
        self.send(f"monitor_{bed}", "reading", {"row": values, "manual": True},
                  reason=f"Bedside reading entered for {bed}: " +
                         ", ".join(f"{F.NAMES.get(k, k)} {v}" for k, v in values.items()) + ".")

    async def run(self) -> None:
        while True:
            if self.running:
                await self.step()
            await asyncio.sleep(self.seconds_per_hour)
