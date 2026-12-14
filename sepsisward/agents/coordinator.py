"""Nurse Coordinator agent. Goal: use limited nurse time where it helps most, and fairly.

Every ward hour it runs one round of a contract-net auction:
  1. announce: sends "auction" to every Bed Monitor,
  2. collect: each bed answers with a bid (its most urgent ground and how strong it is),
  3. award: the nurses can make only NURSE_CHECKS checks per hour, so it awards them to the highest
     priority = bid x trust in that kind of ground. Beds not checked for FAIRNESS_H hours jump the queue.
     Every bed gets an answer: "award" or "not this round", each with its reason.
  4. learn: when a stay ends, it learns whether checks it gave for each kind of ground (risk, NEWS2, rising trend,
     overdue) went to a patient who really had sepsis. Its trust in each ground is a Beta(successes, failures) mean, so
     grounds that keep pointing at real sepsis gain weight. Clinician decisions on reports feed in the same way.
"""
from __future__ import annotations

import asyncio

from sepsisward.agents.base import Agent
from sepsisward.agents.bus import Message

NURSE_CHECKS = 2
FAIRNESS_H = 8
BID_WAIT_S = 0.6
GROUNDS = ["risk above line", "NEWS2", "rising trend", "single red score", "check overdue"]


class Coordinator(Agent):
    goal = "Use limited nurse time where it helps most, fairly"

    def __init__(self, name: str, bus, beds: list[str]):
        self.beds = beds
        super().__init__(name, bus)

    def initial_memory(self) -> dict:
        # Beta(1, 1) start: no opinion yet about any ground
        return {"trust": {g: {"hit": 1.0, "miss": 1.0} for g in GROUNDS}, "round_hour": None, "bids": {},
                "awards": []}

    def trust(self, ground: str) -> float:
        t = self.memory["trust"][ground]
        return t["hit"] / (t["hit"] + t["miss"])

    async def handle(self, msg: Message) -> None:
        m = self.memory
        if msg.kind == "tick":
            await self.run_round(msg.body["hour"])
        elif msg.kind == "bid" and m["round_hour"] is not None:
            m["bids"][msg.body["bed"]] = msg.body
        elif msg.kind == "outcome":
            self.learn(msg.body["triggers"], msg.body["septic"], f"{msg.body['bed']}'s stay ended")
        elif msg.kind == "clinician_decision":
            self.learn(msg.body.get("triggers", []), msg.body["agree"], f"clinician decision on {msg.body['bed']}")
        self.remember()

    async def run_round(self, hour: int) -> None:
        m = self.memory
        m["round_hour"], m["bids"] = hour, {}
        for bed in self.beds:
            self.send(f"monitor_{bed}", "auction", {"hour": hour}, reason="")
        # collect bids for a short while; messages arriving meanwhile are handled here
        loop = asyncio.get_running_loop()
        end = loop.time() + BID_WAIT_S
        while loop.time() < end and len(m["bids"]) < len(self.beds):
            try:
                msg = await asyncio.wait_for(self.inbox.get(), timeout=max(end - loop.time(), 0.01))
            except asyncio.TimeoutError:
                break
            if msg.kind == "bid":
                m["bids"][msg.body["bed"]] = msg.body
            else:
                await self.handle(msg)
        self.award(hour)

    def award(self, hour: int) -> None:
        m = self.memory
        bids = list(m["bids"].values())
        if not bids:
            return
        for b in bids:
            b["priority"] = b["value"] * self.trust(b["trigger"]) * 2      # x2 so an untrained trust (0.5) leaves bids as they are
        overdue = sorted([b for b in bids if b["hours_since_check"] >= FAIRNESS_H], key=lambda b: -b["hours_since_check"])
        overdue = overdue[: NURSE_CHECKS // 2]                               # fairness may take at most half the checks
        rest = sorted([b for b in bids if b not in overdue], key=lambda b: -b["priority"])
        winners = overdue + rest[: NURSE_CHECKS - len(overdue)]
        cut = winners[-1]["priority"] if winners else 0
        for b in bids:
            if b in winners:
                fair = b in overdue
                why = (f"not checked for {b['hours_since_check']} h (fairness rule)" if fair else
                       f"priority {b['priority']:.2f} = bid {b['value']:.2f} on '{b['trigger']}' × trust "
                       f"{self.trust(b['trigger']):.2f}")
                self.send(f"monitor_{b['bed']}", "award", {"hour": hour, "trigger": b["trigger"]},
                          reason=f"Nurse check this hour goes to {b['bed']}: {why}.")
                self.send("alert_agent", "nurse_task", {"bed": b["bed"], "hour": hour, "trigger": b["trigger"], "why": why},
                          reason=f"Please schedule a nurse check for {b['bed']}.")
                m["awards"].append({"hour": hour, "bed": b["bed"], "trigger": b["trigger"]})
            elif b["value"] >= 1.0:
                # a bed at alert level that lost the auction gets a clear answer, so it is never silently ignored
                self.send(f"monitor_{b['bed']}", "not_awarded", {"hour": hour},
                          reason=f"{b['bed']} not checked this hour: priority {b['priority']:.2f} is below the last "
                                 f"winner's {cut:.2f} and only {NURSE_CHECKS} checks are available.")
        m["awards"] = m["awards"][-200:]
        m["last_round"] = {"hour": hour, "bids": bids, "winners": [w["bed"] for w in winners]}
        self.bus.emit({"type": "coordinator", **self.summary()})

    def summary(self) -> dict:
        return {"trust": {g: self.trust(g) for g in GROUNDS}, "round": self.memory.get("last_round")}

    def learn(self, triggers: list[str], good: bool, why: str) -> None:
        if not triggers:
            return
        for g in set(triggers):
            self.memory["trust"][g]["hit" if good else "miss"] += 1
        self.send("dashboard", "learned", {"trust": {g: self.trust(g) for g in GROUNDS}},
                  reason=f"Learned from {why}: checks given for {', '.join(sorted(set(triggers)))} "
                         f"{'found real sepsis' if good else 'did not find sepsis'}; trust updated.")
        self.bus.emit({"type": "coordinator", "trust": {g: self.trust(g) for g in GROUNDS}})
