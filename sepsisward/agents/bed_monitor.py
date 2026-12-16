"""Bed Monitor agent: one per bed. Goal: never miss this patient getting worse.

It perceives two streams from its bed's monitor:
  - a live reading every second (vitals only),
  - the real hourly ICU row (vitals and any lab results).

What it decides on its own:
  1. On EVERY live reading: the NEWS2 score, from the median of the last 5 seconds (so one noisy second cannot trigger
     anything, the same smoothing real monitors use). By the RCP rule, NEWS2 7+ is an emergency and 5-6 urgent: those go
     straight to the Alert agent within the same second. A single vital scoring 3 means "get a nurse to check".
     No machine learning is involved in this path.
  2. When to ask the Risk agent for a new sepsis risk: at every real hourly row, and in between only when the live
     vitals have moved meaningfully since the last risk (e.g. heart rate by 10 bpm or more). Asking every second would
     waste effort: the model was trained on hourly data.
  3. Whether its OWN patient's risk is trending up: a CUSUM on the hourly risk's log-odds notices a steady rise even
     while the risk is still under the alert line.
  4. How strongly to bid for nurse time in the Nurse Coordinator's auction each ward hour.
It also measures how long each reading took from leaving the device to being judged (latency).
"""
from __future__ import annotations

import math
import time
from collections import deque

import numpy as np
import pandas as pd

from sepsisward.agents.base import Agent
from sepsisward.agents.bus import Message
from sepsisward.data import features as F

CUSUM_K, CUSUM_H, MIN_HISTORY_H = 0.5, 1.5, 6
CHECK_DUE_H = 8                    # a bed not checked for 8 hours bids 1.0 on that ground alone
SMOOTH_S = 5                       # NEWS2 uses the median of the last 5 one-second readings
MEANINGFUL = {"HR": 10, "O2Sat": 3, "Resp": 4, "SBP": 15, "DBP": 10, "Temp": 0.5}   # change that earns a fresh risk
RECHECK_COOLDOWN_S = 5
CLEAR_AFTER_H = 2             # back under every threshold this many ICU hours -> tell the Alert agent it can close
AUTO_REPORT_EVERY_H = 4       # automatic reports for one bed: at most one per 4 ICU hours unless it gets worse


EXTRA = {"ACVPU": "consciousness", "Oxygen": "supplemental oxygen"}   # NEWS2 parts only a nurse can record


def news2_now(values: dict, observed: dict | None = None) -> dict:
    """NEWS2 from the vital signs, plus consciousness and oxygen when a nurse has recorded them
    (observed: {"ACVPU": 0 alert / 1 not alert, "Oxygen": 0 air / 1 on oxygen})."""
    one = pd.DataFrame([{v: values.get(v, np.nan) for v in F.VITALS}])
    parts = {k: int(v[0]) for k, v in F.news2_parts(one).items()}
    observed = observed or {}
    if "ACVPU" in observed:
        parts["ACVPU"] = 3 if observed["ACVPU"] else 0
    if "Oxygen" in observed:
        parts["Oxygen"] = 2 if observed["Oxygen"] else 0
    return {"total": sum(parts.values()), "parts": parts}


def bedside_scores(live: dict, labs: dict, observed: dict) -> dict:
    """qSOFA (Sepsis-3 bedside screen) and SIRS (systemic inflammation), next to NEWS2, from the latest values."""
    rr, sbp, hr, t, wbc = (live.get("Resp"), live.get("SBP"), live.get("HR"), live.get("Temp"), labs.get("WBC"))
    q = [rr is not None and rr >= 22, sbp is not None and sbp <= 100, bool(observed.get("ACVPU"))]
    sirs = [t is not None and (t > 38 or t < 36), hr is not None and hr > 90, rr is not None and rr > 20,
            wbc is not None and (wbc > 12 or wbc < 4)]
    return {"qsofa": sum(q), "qsofa_items": 3 if "ACVPU" in observed else 2, "sirs": sum(sirs),
            "sirs_items": 4 if wbc is not None else 3}


def name_of(k: str) -> str:
    return EXTRA.get(k) or F.NAMES[k]


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


class BedMonitor(Agent):
    goal = "Never miss this patient getting worse"

    def __init__(self, name: str, bus, bed: str):
        self.bed = bed
        self.window = {v: deque(maxlen=SMOOTH_S) for v in F.VITALS}      # live seconds (not saved: rebuilt in 5 s)
        self.live_series = deque(maxlen=180)
        self.latency_ms = deque(maxlen=200)
        self.last_publish = 0.0
        self.last_recheck = 0.0
        super().__init__(name, bus)

    def initial_memory(self) -> dict:
        return {"patient": None, "history": [], "risk": None, "alert_line": None, "why": None, "what_if": [],
                "risk_logits": [], "risk_hours": [], "cusum": 0.0, "rising": False, "level": 0, "above_line": False,
                "last_check_hour": None, "triggers_checked": [], "news2": None, "live": {}, "labs": {},
                "measured_hour": {}, "values_at_last_risk": {}, "events": []}

    # ------------------------------------------------------------------------------------------------------------------
    async def handle(self, msg: Message) -> None:
        m, save = self.memory, True
        if msg.kind == "admit":
            self.memory = self.initial_memory()
            self.memory.update(patient=msg.body["patient"], age=msg.body.get("age"), sex=msg.body.get("sex"))
            for w in self.window.values():
                w.clear()
            self.live_series.clear()
            self.event("admitted", f"Patient {msg.body['patient']} admitted")
            self.publish(force=True)
        elif msg.kind == "hour":
            self.on_hour(msg.body["row"], msg.body.get("sent_at"))
        elif msg.kind == "reading":
            self.on_live(msg.body["values"], msg.body.get("sent_at"), manual=msg.body.get("manual", False))
            save = msg.body.get("manual", False)            # live seconds are not saved one by one
        elif msg.kind == "risk":
            self.on_risk(msg.body)
        elif msg.kind == "auction":
            self.bid(msg.body["hour"])
            save = False
        elif msg.kind == "award":
            m["last_check_hour"] = msg.body["hour"]
            m["triggers_checked"].append(msg.body["trigger"])
            self.event("nurse check", f"Nurse check assigned ({msg.body['trigger']})")
        elif msg.kind == "snapshot_request":
            self.send(msg.sender, "snapshot", self.snapshot(), reason="")
            save = False
        elif msg.kind == "report_request":
            self.ask_for_report(reason=msg.body.get("why", "requested from the dashboard"), auto=False)
        elif msg.kind == "stay_end":
            self.send("alert_agent", "all_clear", {"bed": self.bed, "why": "stay ended"},
                      reason=f"{self.bed}'s patient has left; any open alert for them is closed.")
            self.send("coordinator", "outcome", {"bed": self.bed, "septic": msg.body["septic"],
                                                 "triggers": m["triggers_checked"]},
                      reason=f"{self.bed}'s stay ended: {'sepsis was diagnosed' if msg.body['septic'] else 'no sepsis'}.")
        if save:
            self.remember()

    def event(self, kind: str, text: str) -> None:
        h = self.memory["history"][-1]["hour"] if self.memory["history"] else 0
        self.memory["events"] = (self.memory["events"] + [{"time": time.time(), "icu_hour": h, "kind": kind,
                                                           "text": text}])[-100:]

    # ------------------------------------------------------------------------------------------------------------------
    def on_hour(self, row: dict, sent_at: float | None) -> None:
        """A real hourly ICU row: keep it, note any new lab results, and ask for a fresh risk."""
        m = self.memory
        m["history"].append(row)
        for c in F.VITALS + F.LABS:
            if _ok(row.get(c)):
                m["measured_hour"][c] = row["hour"]
                if c in F.LABS:
                    m["labs"][c] = row[c]
        vit = {v: row[v] for v in F.VITALS if _ok(row.get(v))}
        if vit:
            self.on_live(vit, sent_at, manual=False, from_hour=True)
        self.request_risk(provisional=False, why=f"new ICU hour {row['hour']}")

    def on_live(self, values: dict, sent_at: float | None, manual: bool, from_hour: bool = False) -> None:
        m = self.memory
        for v, x in values.items():
            if v in self.window and _ok(x):
                if manual:                                  # a nurse's reading replaces the whole smoothing window
                    self.window[v].clear()
                    self.window[v].extend([x] * SMOOTH_S)
                else:
                    self.window[v].append(x)
            elif v in F.LABS and _ok(x):
                m["labs"][v] = x
            elif v in EXTRA and _ok(x):
                m.setdefault("observed", {})[v] = int(x)
        m["live"] = {v: float(np.median(w)) for v, w in self.window.items() if w}
        m["news2"] = news2_now(m["live"], m.get("observed"))
        self.live_series.append({"t": time.time(), **{v: values.get(v) for v in F.VITALS}})
        self.check_news2(sent_at)
        if sent_at:
            self.latency_ms.append((time.time() - sent_at) * 1000)
        # is a fresh risk worth asking for before the next hour?
        if not from_hour and m["values_at_last_risk"] and time.time() - self.last_recheck > RECHECK_COOLDOWN_S:
            moved = [F.NAMES[v] for v, d in MEANINGFUL.items()
                     if v in m["live"] and v in m["values_at_last_risk"] and abs(m["live"][v] - m["values_at_last_risk"][v]) >= d]
            if moved or manual:
                self.request_risk(provisional=True, why=("bedside reading" if manual else f"{', '.join(moved)} changed"))
        self.publish(force=manual)

    def check_news2(self, sent_at: float | None) -> None:
        """RCP chart 4, a fixed rule: 7+ emergency, 5-6 urgent, a single 3 = nurse check (bid)."""
        m = self.memory
        total = m["news2"]["total"]
        reds = [name_of(k) for k, p in m["news2"]["parts"].items() if p == 3]
        level = 3 if total >= 7 else 2 if total >= 5 else 1 if reds else 0
        if level >= 2 and level > m["level"]:
            kind = "emergency band" if level == 3 else "urgent band"
            short = {"HR": "HR", "Resp": "RR", "O2Sat": "SpO2", "SBP": "SBP", "Temp": "T", "ACVPU": "consciousness",
                     "Oxygen": "on oxygen"}
            drivers = [f"{short.get(k, k)}" + (f" {m['live'][k]:.0f}" if k in m["live"] and k != "Temp" else
                                               f" {m['live'][k]:.1f}" if k in m["live"] else "") + f" (+{p})"
                       for k, p in sorted(m["news2"]["parts"].items(), key=lambda kv: -kv[1]) if p > 0]
            red_words = f": {', '.join(drivers)}" if drivers else ""
            detect_ms = round((time.time() - sent_at) * 1000, 1) if sent_at else None
            self.send("alert_agent", "red_flag", {"bed": self.bed, "news2": m["news2"], "values": m["live"],
                                                  "sent_at": sent_at, "detect_ms": detect_ms},
                      reason=f"Early warning score NEWS2 {total} ({kind}){red_words}. Fixed RCP rule, alerting now"
                             f"{f' ({detect_ms:.0f} ms after the reading left the monitor)' if detect_ms is not None else ''}.")
            self.event("NEWS2 alert", f"NEWS2 {total} ({kind}){red_words}")
            m["alert_open"], m["clear_since"] = True, None
            self.ask_for_report(reason=f"NEWS2 reached {total}", severity=level)
        elif level == 1 and m["level"] == 0:
            self.send("coordinator", "note", {"bed": self.bed, "event": "single red"},
                      reason=f"{self.bed}: {', '.join(reds)} in the NEWS2 red zone (single score of 3). By the RCP "
                             f"rule that calls for a nurse check, not an alert; bidding for one.")
            self.event("single red score", f"{', '.join(reds)} scored 3")
        m["level"] = level

    def request_risk(self, provisional: bool, why: str) -> None:
        m = self.memory
        if not m["history"]:
            return
        hist = [dict(r) for r in m["history"]]
        if provisional:                                    # this hour so far, with the live (smoothed) vitals
            hist[-1].update({v: x for v, x in m["live"].items()})
        self.last_recheck = time.time()
        m["values_at_last_risk"] = dict(m["live"])
        self.send("risk_agent", "risk_request", {"bed": self.bed, "history": hist, "provisional": provisional,
                                                 "want_what_if": m["above_line"] or m["level"] >= 2},
                  reason=f"{self.bed}: asking for an updated sepsis risk ({why}).")

    def on_risk(self, r: dict) -> None:
        m = self.memory
        was_above = m["above_line"]
        m.update(risk=r["risk"], why=r["why"], alert_line=r["alert_line"])
        above = r["risk"] >= r["alert_line"]
        m["what_if"] = (r.get("what_if") or []) if above else []      # always from this same reply, never stale
        if not r.get("provisional"):
            # CUSUM on this patient's own hourly risk: is it climbing compared with their own recent past?
            logit = math.log(max(r["risk"], 1e-6) / max(1 - r["risk"], 1e-6))
            past = m["risk_logits"][-48:]
            if len(past) >= MIN_HISTORY_H:
                z = (logit - float(np.mean(past))) / max(float(np.std(past)), 0.25)
                m["cusum"] = max(0.0, m["cusum"] + z - CUSUM_K)
            m["risk_logits"].append(logit)
            m["risk_hours"].append(m["history"][-1]["hour"])
            rising = m["cusum"] > CUSUM_H
            if rising and not m["rising"]:
                self.send("coordinator", "note", {"bed": self.bed, "event": "rising"},
                          reason=f"{self.bed}'s risk has been climbing against its own past (CUSUM {m['cusum']:.1f}); "
                                 f"it will bid higher for a nurse.")
                self.event("rising risk", f"Risk rising against own past (CUSUM {m['cusum']:.1f})")
            m["rising"] = rising
        m["above_line"] = above
        if above and not was_above:
            top = r["why"]["factors"][0]["text"] if r["why"]["factors"] else ""
            self.send("alert_agent", "risk_alert", {"bed": self.bed, "risk": r["risk"], "alert_line": r["alert_line"]},
                      reason=f"{self.bed}'s sepsis risk {r['risk']:.1%} crossed the alert line ({r['alert_line']:.1%}). {top}")
            self.event("sepsis risk alert", f"Risk {r['risk']:.1%} crossed the alert line")
            m["alert_open"], m["clear_since"] = True, None
            self.ask_for_report(reason="risk crossed the alert line", severity=2)
        if not r.get("provisional"):
            self.check_all_clear()
        self.publish(force=True)

    def check_all_clear(self) -> None:
        """If this bed alerted but has now been under every threshold for CLEAR_AFTER_H ICU hours, say so."""
        m = self.memory
        if not m.get("alert_open") or not m["history"]:
            return
        hour = m["history"][-1]["hour"]
        if m["level"] >= 2 or m["above_line"]:
            m["clear_since"] = None
            return
        m["clear_since"] = hour if m.get("clear_since") is None else m["clear_since"]
        if hour - m["clear_since"] >= CLEAR_AFTER_H:
            m["alert_open"] = False
            self.send("alert_agent", "all_clear", {"bed": self.bed, "why": "improved"},
                      reason=f"{self.bed} has been under every alert threshold for {CLEAR_AFTER_H} ICU hours "
                             f"(NEWS2 {m['news2']['total']}, risk {m['risk']:.1%}); its alert can close.")
            self.event("all clear", f"Under all thresholds for {CLEAR_AFTER_H} h: alert closed")

    def bid(self, hour: int) -> None:
        m = self.memory
        if m["patient"] is None:
            return
        since = hour - m["last_check_hour"] if m["last_check_hour"] is not None else len(m["history"])
        grounds = {"risk above line": (m["risk"] or 0) / max(m["alert_line"] or 1, 1e-6),
                   "NEWS2": (m["news2"] or {}).get("total", 0) / 5,
                   "rising trend": 1.0 if m["rising"] else 0.0,
                   "single red score": 1.0 if m["level"] == 1 else 0.0,
                   "check overdue": since / CHECK_DUE_H}
        trigger = max(grounds, key=grounds.get)
        value = round(grounds[trigger], 3)
        words = {"risk above line": f"sepsis risk {m['risk'] or 0:.1%} vs line {m['alert_line'] or 0:.1%}",
                 "NEWS2": f"NEWS2 {(m['news2'] or {}).get('total', 0)}",
                 "rising trend": "risk rising against its own past",
                 "single red score": "one vital in the NEWS2 red zone",
                 "check overdue": f"not checked for {since} h"}[trigger]
        self.send("coordinator", "bid", {"bed": self.bed, "value": value, "trigger": trigger, "grounds": grounds,
                                         "hours_since_check": since},
                  reason=f"{self.bed} bids {value:.2f}: {words}.")

    # ------------------------------------------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        """Everything the Care Planner needs to write a report on this bed."""
        m = self.memory
        latest = {**m["labs"], **m["live"]}
        return {"bed": self.bed, "patient": m["patient"], "age": m.get("age"), "sex": m.get("sex"),
                "history": m["history"], "risk": m["risk"], "alert_line": m["alert_line"], "why": m["why"],
                "what_if": m["what_if"], "news2": m["news2"], "rising": m["rising"], "cusum": m["cusum"],
                "risk_logits": m["risk_logits"], "risk_hours": m["risk_hours"], "level": m["level"], "observed": m.get("observed", {}),
                "latest": {"values": latest, "measured_hour": m["measured_hour"]},
                "events": m["events"], "last_check_hour": m["last_check_hour"]}

    def ask_for_report(self, reason: str, auto: bool = True, severity: int = 1) -> None:
        """Automatic reports: at most one per AUTO_REPORT_EVERY_H ICU hours, unless the patient got worse."""
        m = self.memory
        if not m["history"]:
            return
        hour = m["history"][-1]["hour"]
        last = m.get("last_auto_report") or {"hour": -99, "severity": 0}
        if auto and hour - last["hour"] < AUTO_REPORT_EVERY_H and severity <= last["severity"]:
            return
        if auto:
            m["last_auto_report"] = {"hour": hour, "severity": severity}
        self.send("care_planner", "report_request", self.snapshot() | {"trigger": reason},
                  reason=f"Asking the Care Planner for a decision report on {self.bed} ({reason}).")

    def publish(self, force: bool = False) -> None:
        """Send this bed's current state to the dashboard, at most about once a second unless something changed."""
        if not force and time.time() - self.last_publish < 0.9:
            return
        self.last_publish = time.time()
        m = self.memory
        last = m["history"][-1] if m["history"] else {}
        lat = sorted(self.latency_ms)
        self.bus.emit({"type": "bed", "bed": self.bed, "state": {
            "patient": m["patient"], "age": m.get("age"), "sex": m.get("sex"), "hour": last.get("hour"),
            "values": m["live"], "labs": m["labs"], "news2": m["news2"], "risk": m["risk"], "alert_line": m["alert_line"],
            "scores": bedside_scores(m["live"], m["labs"], m.get("observed", {})),
            "why": m["why"], "what_if": m["what_if"], "rising": m["rising"], "cusum": m["cusum"],
            "red_flag": m["level"] >= 2, "single_red": m["level"] == 1, "above_line": m["above_line"],
            "last_check_hour": m["last_check_hour"], "events": m["events"][-30:],
            "live": list(self.live_series)[-120:],
            "hourly": [{"hour": h.get("hour"), **{v: h.get(v) for v in F.VITALS}} for h in m["history"][-48:]],
            "risk_series": [{"hour": h, "risk": 1 / (1 + math.exp(-x))}
                            for h, x in zip(m["risk_hours"][-48:], m["risk_logits"][-48:])],
            "latency_ms": {"median": lat[len(lat) // 2] if lat else None,
                           "p95": lat[int(len(lat) * 0.95)] if lat else None}}})
