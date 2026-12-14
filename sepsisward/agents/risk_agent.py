"""Risk and Explain agent. Goal: give an accurate, explained sepsis risk to any Bed Monitor that asks.

On a risk_request it rebuilds the features from that patient's history (only hours up to now), runs the calibrated
XGBoost model, and explains the result with SHAP. When the patient is at or above the alert line, or the bed asked
for it, it also works out the what-if (the smallest change that would bring the risk under the line).
"""
from __future__ import annotations

import asyncio

import pandas as pd

from sepsisward.agents.base import Agent
from sepsisward.agents.bus import Message
from sepsisward.data import features as F
from sepsisward.model import explain as E


class RiskAgent(Agent):
    goal = "Give an accurate, explained sepsis risk"

    def __init__(self, name: str, bus, model):
        self.model = model
        super().__init__(name, bus)

    def initial_memory(self) -> dict:
        return {"answered": 0}

    async def handle(self, msg: Message) -> None:
        if msg.kind != "risk_request":
            return
        hist = pd.DataFrame(msg.body["history"])
        for c in F.VITALS + F.LABS + ["Age", "Gender", "ICULOS"]:
            if c not in hist:
                hist[c] = float("nan")
        hist = hist.astype({c: float for c in F.VITALS + F.LABS})
        # the model work runs in a thread so the agent loop (and its heartbeat) never freezes
        result = await asyncio.to_thread(self.assess, hist, msg.body.get("want_what_if", False))
        result["provisional"] = bool(msg.body.get("provisional"))
        self.memory["answered"] += 1
        top = result["why"]["factors"][0]["label"] if result["why"]["factors"] else "no single factor"
        self.send(msg.sender, "risk", result,
                  reason=f"{msg.body['bed']}: sepsis risk {result['risk']:.1%} in the next 6 h "
                         f"(line {self.model.alert_line:.1%}); biggest factor: {top}.")
        self.remember()

    def assess(self, hist: pd.DataFrame, want_what_if: bool) -> dict:
        X = F.build(hist).iloc[[-1]]
        why = E.why(self.model, X)[0]
        risk = why["risk"]
        what_if = E.what_if(self.model, hist) if (want_what_if or risk >= self.model.alert_line) else None
        return {"risk": risk, "alert_line": self.model.alert_line, "why": why, "what_if": what_if}
