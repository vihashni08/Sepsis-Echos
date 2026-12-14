"""Bed Monitor agent: one per bed. Goal: never miss this patient getting worse.

What it does with each new hourly reading:
  1. Red-flag check by fixed rule, no machine learning: any single NEWS2 vital scoring 3, or a NEWS2 total of 7 or more,
     goes straight to the Alert agent. Emergencies never wait for a model.
  2. Decides whether a risk check is worth asking for: only when something new was actually measured this hour
     (in real ICU data many hours have no new measurement, and re-asking would waste the Risk agent's time).
  3. When the risk comes back, it watches its OWN patient's trend: a CUSUM on the risk's log-odds notices a steady rise
     even while the risk is still under the alert line.
  4. Bids for nurse time in each round of the Nurse Coordinator's auction. The bid is its most urgent reason, as a number
     where 1.0 means "at the alert level": risk vs alert line, NEWS2 vs 5, a rising trend, or hours since the last check.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from sepsisward.agents.base import Agent
from sepsisward.agents.bus import Message
from sepsisward.data import features as F

CUSUM_K, CUSUM_H, MIN_HISTORY_H = 0.5, 1.5, 6
CHECK_DUE_H = 8                    # a bed not checked for 8 hours bids 1.0 on that ground alone


def latest_values(history: list[dict]) -> dict:
    """Most recent value of every vital and lab (carried forward), plus when each was last measured."""
    df = pd.DataFrame(history)
    out, when = {}, {}
    for c in F.VITALS + F.LABS:
        if c in df and df[c].notna().any():
            i = df[c].last_valid_index()
            out[c], when[c] = float(df.at[i, c]), int(df.at[i, "hour"])
    return {"values": out, "measured_hour": when}


def news2_now(values: dict) -> dict:
    one = pd.DataFrame([{v: values.get(v, np.nan) for v in F.VITALS}])
    parts = {k: int(v[0]) for k, v in F.news2_parts(one).items()}
    return {"total": sum(parts.values()), "parts": parts}


class BedMonitor(Agent):
    goal = "Never miss this patient getting worse"

    def __init__(self, name: str, bus, bed: str):
        self.bed = bed
        super().__init__(name, bus)

    def initial_memory(self) -> dict:
        return {"patient": None, "history": [], "risk": None, "why": None, "what_if": [], "risk_logits": [],
                "cusum": 0.0, "rising": False, "red_flag": 0, "above_line": False, "last_check_hour": None,
                "triggers_checked": [], "news2": None, "latest": None}

    # ------------------------------------------------------------------------------------------------------------------
    async def handle(self, msg: Message) -> None:
        m = self.memory
        if msg.kind == "admit":
            self.memory = self.initial_memory()
            self.memory.update(patient=msg.body["patient"], age=msg.body.get("age"), sex=msg.body.get("sex"))
            self.publish()
        elif msg.kind == "reading":
            self.on_reading(msg.body["row"], manual=msg.body.get("manual", False))
        elif msg.kind == "risk":
            self.on_risk(msg.body)
        elif msg.kind == "auction":
            self.bid(msg.body["hour"])
        elif msg.kind == "award":
            m["last_check_hour"] = msg.body["hour"]
            m["triggers_checked"].append(msg.body["trigger"])
        elif msg.kind == "report_request":
            self.ask_for_report(reason=msg.body.get("why", "requested from the dashboard"))
        elif msg.kind == "stay_end":
            self.send("coordinator", "outcome", {"bed": self.bed, "septic": msg.body["septic"],
                                                 "triggers": m["triggers_checked"]},
                      reason=f"{self.bed}'s stay ended: {'sepsis was diagnosed' if msg.body['septic'] else 'no sepsis'}.")
        self.remember()

    # ------------------------------------------------------------------------------------------------------------------
    def on_reading(self, row: dict, manual: bool) -> None:
        m = self.memory
        if manual and m["history"]:
            m["history"][-1].update({k: v for k, v in row.items() if v is not None})   # bedside reading updates this hour
        else:
            m["history"].append(row)
        latest = latest_values(m["history"])
        m["latest"] = latest
        m["news2"] = news2_now(latest["values"])

        # 1. NEWS2 rule (RCP chart 4), fixed, no machine learning:
        #    total 7+ = emergency alert, total 5-6 = urgent alert, a single vital scoring 3 = ask for a nurse check (bid)
        total = m["news2"]["total"]
        reds = [F.NAMES[k] for k, p in m["news2"]["parts"].items() if p == 3]
        level = 3 if total >= 7 else 2 if total >= 5 else 1 if reds else 0
        if level >= 2 and level > m["red_flag"]:
            kind = "emergency (NEWS2 7 or more)" if level == 3 else "urgent (NEWS2 5 or 6)"
            red_words = f"; red-zone: {', '.join(reds)}" if reds else ""
            self.send("alert_agent", "red_flag", {"bed": self.bed, "news2": m["news2"], "values": latest["values"]},
                      reason=f"NEWS2 {total} on {self.bed}: {kind}{red_words}. Fixed rule, alerting now.")
            self.ask_for_report(reason=f"NEWS2 {total}")
        elif level == 1 and m["red_flag"] == 0:
            self.send("coordinator", "note", {"bed": self.bed, "event": "single red"},
                      reason=f"{self.bed}: {', '.join(reds)} in the NEWS2 red zone (single score of 3). Not an alert "
                             f"by the RCP rule; bidding for a nurse check this hour.")
        m["red_flag"] = level
        red_now = level >= 2

        # 2. is a risk check worth asking for?
        measured = [c for c in F.VITALS + F.LABS if row.get(c) is not None and not _isnan(row.get(c))]
        if measured or manual:
            self.send("risk_agent", "risk_request", {"bed": self.bed, "history": m["history"],
                                                     "want_what_if": m["above_line"] or red_now},
                      reason=f"New {', '.join(F.NAMES[c] for c in measured[:3])}{'…' if len(measured) > 3 else ''} on "
                             f"{self.bed}; asking for an updated risk." if measured else f"Bedside reading on {self.bed}.")
        self.publish()

    def on_risk(self, r: dict) -> None:
        m = self.memory
        was_above = m["above_line"]
        m.update(risk=r["risk"], why=r["why"], alert_line=r["alert_line"])
        if r.get("what_if") is not None:
            m["what_if"] = r["what_if"]
        if r["risk"] < r["alert_line"]:
            m["what_if"] = []
        # CUSUM on this patient's own risk: is it climbing compared with their own recent past?
        logit = math.log(max(r["risk"], 1e-6) / max(1 - r["risk"], 1e-6))
        past = m["risk_logits"][-48:]
        if len(past) >= MIN_HISTORY_H:
            z = (logit - float(np.mean(past))) / max(float(np.std(past)), 0.25)
            m["cusum"] = max(0.0, m["cusum"] + z - CUSUM_K)
        m["risk_logits"].append(logit)
        rising = m["cusum"] > CUSUM_H
        if rising and not m["rising"]:
            self.send("coordinator", "note", {"bed": self.bed, "event": "rising"},
                      reason=f"{self.bed}'s risk has been climbing against its own past (CUSUM {m['cusum']:.1f}); "
                             f"it will bid higher for a nurse.")
        m["rising"] = rising
        m["above_line"] = r["risk"] >= r["alert_line"]
        if m["above_line"] and not was_above:
            top = r["why"]["factors"][0]["text"] if r["why"]["factors"] else ""
            self.send("alert_agent", "risk_alert", {"bed": self.bed, "risk": r["risk"], "alert_line": r["alert_line"]},
                      reason=f"{self.bed}'s sepsis risk {r['risk']:.1%} crossed the alert line ({r['alert_line']:.1%}). {top}")
            self.ask_for_report(reason="risk crossed the alert line")
        self.publish()

    def bid(self, hour: int) -> None:
        m = self.memory
        if m["patient"] is None:
            return
        since = hour - m["last_check_hour"] if m["last_check_hour"] is not None else len(m["history"])
        grounds = {"risk above line": (m["risk"] or 0) / max(m.get("alert_line") or 1, 1e-6),
                   "NEWS2": (m["news2"] or {}).get("total", 0) / 5,
                   "rising trend": 1.0 if m["rising"] else 0.0,
                   "single red score": 1.0 if m["red_flag"] == 1 else 0.0,
                  "check overdue": since / CHECK_DUE_H}
        trigger = max(grounds, key=grounds.get)
        value = round(grounds[trigger], 3)
        words = {"risk above line": f"sepsis risk {m['risk'] or 0:.1%} vs line {m.get('alert_line') or 0:.1%}",
                 "NEWS2": f"NEWS2 {(m['news2'] or {}).get('total', 0)}",
                 "rising trend": "risk rising against its own past",
                 "single red score": "one vital in the NEWS2 red zone",
                 "check overdue": f"not checked for {since} h"}[trigger]
        self.send("coordinator", "bid", {"bed": self.bed, "value": value, "trigger": trigger, "grounds": grounds,
                                         "hours_since_check": since},
                  reason=f"{self.bed} bids {value:.2f}: {words}.")

    def ask_for_report(self, reason: str) -> None:
        m = self.memory
        if not m["history"]:
            return
        self.send("care_planner", "report_request",
                  {"bed": self.bed, "patient": m["patient"], "age": m.get("age"), "sex": m.get("sex"),
                   "history": m["history"], "risk": m["risk"], "alert_line": m.get("alert_line"), "why": m["why"],
                   "what_if": m["what_if"], "news2": m["news2"], "latest": m["latest"], "rising": m["rising"],
                   "risk_logits": m["risk_logits"]},
                  reason=f"Asking the Care Planner for a decision report on {self.bed} ({reason}).")

    def publish(self) -> None:
        """Send this bed's current state to the dashboard."""
        m = self.memory
        last = m["history"][-1] if m["history"] else {}
        self.bus.emit({"type": "bed", "bed": self.bed, "state": {
            "patient": m["patient"], "age": m.get("age"), "sex": m.get("sex"), "hour": last.get("hour"),
            "values": (m["latest"] or {}).get("values", {}), "news2": m["news2"], "risk": m["risk"],
            "alert_line": m.get("alert_line"), "why": m["why"], "what_if": m["what_if"], "rising": m["rising"],
            "cusum": m["cusum"], "red_flag": m["red_flag"] >= 2, "single_red": m["red_flag"] == 1, "above_line": m["above_line"],
            "last_check_hour": m["last_check_hour"],
            "series": [{"hour": h.get("hour"), **{v: h.get(v) for v in F.VITALS}} for h in m["history"][-48:]],
            "risk_series": [1 / (1 + math.exp(-x)) for x in m["risk_logits"][-48:]]}})


def _isnan(x) -> bool:
    return isinstance(x, float) and math.isnan(x)
