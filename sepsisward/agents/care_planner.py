"""Care Planner agent. Goal: turn a bed's data into a decision a clinician can act on.

On a report_request (from a Bed Monitor after a red flag or a risk alert, or from the dashboard) it writes an SBAR report:
  S  Situation       sepsis risk vs the alert line, NEWS2 total and its response band
  B  Background      age, sex, hours in ICU, how risk and vitals moved over 6 h and 24 h
  A  Assessment      every vital and lab against its normal range, qSOFA, a partial SOFA score, SHAP reasons, what-if,
                     and important tests that are missing or out of date
  R  Recommendation  monitoring and who to call (RCP NEWS2 chart 4), and when sepsis is suspected, a "consider" checklist
                     from the Surviving Sepsis Campaign hour-1 bundle

Every recommendation is a fixed rule with its source. The data has no record of treatments given, so the report
says "consider" / "confirm done", never "give". It supports a clinician's decision; it does not make it.
"""
from __future__ import annotations

import math


from sepsisward.agents.base import Agent
from sepsisward.agents.bus import Message
from sepsisward.data import features as F
from sepsisward.model.explain import NORMAL, fmt

RCP = "RCP NEWS2 (2017), chart 4"
SSC = "Surviving Sepsis Campaign hour-1 bundle (Levy et al. 2018)"
SOFA_SRC = "SOFA score (Vincent et al. 1996; Sepsis-3, Singer et al. 2016)"


def news2_band(total: int, any_three: bool) -> dict:
    """RCP NEWS2 chart 4: clinical response to the trigger thresholds."""
    if total >= 7:
        return {"band": "Emergency (NEWS2 7 or more)", "monitoring": "Continuous monitoring of vital signs",
                "response": "Emergency assessment by a team with critical-care skills; consider transfer to a "
                            "higher level of care.", "level": "high"}
    if total >= 5:
        return {"band": "Urgent (NEWS2 5 or 6)", "monitoring": "At least hourly",
                "response": "Urgent assessment by a clinician skilled in acutely ill patients; inform the medical "
                            "team.", "level": "medium"}
    if any_three:
        return {"band": "Single red score (one vital scores 3)", "monitoring": "At least hourly",
                "response": "Nurse informs the medical team, who review and decide whether to escalate.",
                "level": "low-medium"}
    if total >= 1:
        return {"band": "Low (NEWS2 1 to 4)", "monitoring": "At least every 4 to 6 hours",
                "response": "Registered nurse assesses and decides whether to monitor more often or escalate.",
                "level": "low"}
    return {"band": "NEWS2 0", "monitoring": "At least every 12 hours", "response": "Routine monitoring.",
            "level": "none"}


def _band(x: float, edges: list[float], higher_is_worse: bool = True) -> int:
    """Points 0-4: the number of SOFA edges the value has passed."""
    return int(sum(x >= e for e in edges)) if higher_is_worse else int(sum(x < e for e in edges))


def partial_sofa(v: dict) -> dict:
    """The parts of SOFA this data allows (no PaO2, Glasgow Coma Scale or vasopressor doses are recorded)."""
    parts = {}
    if "Platelets" in v:
        parts["coagulation (platelets)"] = _band(v["Platelets"], [150, 100, 50, 20], higher_is_worse=False)
    if "Bilirubin_total" in v:
        parts["liver (bilirubin)"] = _band(v["Bilirubin_total"], [1.2, 2.0, 6.0, 12.0])
    if "Creatinine" in v:
        parts["kidney (creatinine)"] = _band(v["Creatinine"], [1.2, 2.0, 3.5, 5.0])
    if "MAP" in v:
        parts["circulation (MAP)"] = 1 if v["MAP"] < 70 else 0
    return {"parts": parts, "total": sum(parts.values()),
            "missing": "respiration (needs PaO2) and brain (needs Glasgow Coma Scale) are not recorded"}


def trend(history: list[dict], key: str, hours: int) -> float | None:
    now = [h.get(key) for h in history if _ok(h.get(key))]
    then = [h.get(key) for h in history[:-hours] if _ok(h.get(key))] if len(history) > hours else []
    return (now[-1] - then[-1]) if now and then else None


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


class CarePlanner(Agent):
    goal = "Turn the data into a decision a clinician can act on"

    def initial_memory(self) -> dict:
        return {"reports": 0}

    async def handle(self, msg: Message) -> None:
        if msg.kind != "report_request":
            return
        report = self.build(msg.body)
        self.bus.store.save_report(report["bed"], report["ward_hour"], report)
        self.memory["reports"] += 1
        self.remember()
        self.bus.emit({"type": "report", "bed": report["bed"], "report": report})
        self.send("dashboard", "report_ready", {"bed": report["bed"], "headline": report["headline"]},
                  reason=f"SBAR report ready for {report['bed']}: {report['headline']}")

    # ------------------------------------------------------------------------------------------------------------------
    def build(self, b: dict) -> dict:
        hist, latest = b["history"], (b.get("latest") or {"values": {}, "measured_hour": {}})
        v, when = latest["values"], latest["measured_hour"]
        now_h = hist[-1]["hour"]
        news = b.get("news2") or {"total": 0, "parts": {}}
        any_three = any(p == 3 for p in news["parts"].values())
        band = news2_band(news["total"], any_three)
        risk, line = b.get("risk"), b.get("alert_line")
        qs = int((v.get("Resp", 0) >= 22) + (v.get("SBP", 999) <= 100))
        sofa = partial_sofa(v)

        # Assessment table: every measurement we have, against its normal range
        rows = []
        for key in F.VITALS + F.LABS:
            if key not in v:
                continue
            lo, hi = NORMAL[key]
            status = "low" if v[key] < lo else "high" if v[key] > hi else "normal"
            if key == "FiO2":
                status = "on extra oxygen" if v[key] > 0.21 else "room air"
            rows.append({"key": key, "name": F.NAMES[key], "value": fmt(v[key], key), "unit": F.UNITS[key],
                         "normal": f"{fmt(lo, key)}–{fmt(hi, key)}", "status": status,
                         "news2_points": news["parts"].get(key), "hours_ago": now_h - when[key],
                         "change_6h": trend(hist, key, 6)})

        # Gaps: tests that matter for sepsis but are missing or stale
        gaps = []
        for key, max_age in [("Lactate", 24), ("WBC", 24), ("Creatinine", 24), ("Platelets", 24)]:
            if key not in when:
                gaps.append(f"{F.NAMES[key][:1].upper() + F.NAMES[key][1:]} has not been measured during this stay.")
            elif now_h - when[key] > max_age:
                gaps.append(f"{F.NAMES[key][:1].upper() + F.NAMES[key][1:]} was last measured {now_h - when[key]} h ago.")

        suspected = (risk is not None and line is not None and risk >= line) or qs >= 2 or v.get("Lactate", 0) > 2
        hypotension = v.get("SBP", 999) <= 90 or v.get("MAP", 999) < 65
        lactate_high = v.get("Lactate", 0) >= 4

        recs = [{"text": f"{band['response']} Monitoring: {band['monitoring']}.", "source": RCP, "priority": band["level"]}]
        if suspected:
            recs += [
                {"text": "Measure lactate; re-measure within 2–4 h if above 2 mmol/L." +
                         (" No lactate result yet." if "Lactate" not in v else f" Last: {fmt(v['Lactate'], 'Lactate')} mmol/L."),
                 "source": SSC, "priority": "high" if "Lactate" not in v or v["Lactate"] > 2 else "medium"},
                {"text": "Confirm blood cultures are taken before antibiotics.", "source": SSC, "priority": "high"},
                {"text": "Consider broad-spectrum antibiotics if infection is suspected.", "source": SSC, "priority": "high"},
                {"text": "Consider 30 mL/kg IV crystalloid: " + ("hypotension present." if hypotension else
                         "lactate 4 or more." if lactate_high else "only if hypotension or lactate 4 or more develops."),
                 "source": SSC, "priority": "high" if (hypotension or lactate_high) else "low"},
                {"text": "Consider vasopressors if hypotension continues during or after fluids, to keep MAP at 65 mmHg or more." +
                         (f" MAP now {fmt(v['MAP'], 'MAP')} mmHg." if "MAP" in v else ""),
                 "source": SSC, "priority": "high" if hypotension else "low"}]
        recs += [{"text": g + " Consider measuring it.", "source": "Care Planner rule", "priority": "medium"} for g in gaps
                 if not (suspected and "Lactate" in g)]

        headline = (f"Sepsis risk {risk:.1%} (alert line {line:.1%}), NEWS2 {news['total']}: {band['band']}"
                    if risk is not None else f"NEWS2 {news['total']}: {band['band']}")
        if suspected:
            headline += ". Sepsis suspected: review the hour-1 bundle."

        logits = b.get("risk_logits") or []
        risk_6h = (1 / (1 + math.exp(-logits[-7])) if len(logits) > 6 else None)
        return {
            "bed": b["bed"], "patient": b["patient"], "ward_hour": now_h, "headline": headline, "suspected_sepsis": suspected,
            "situation": {"risk": risk, "alert_line": line, "news2": news["total"], "band": band,
                          "red_flags": [F.NAMES[k] for k, p in news["parts"].items() if p == 3]},
            "background": {"age": b.get("age"), "sex": b.get("sex"), "hours_in_icu": len(hist),
                           "risk_6h_ago": risk_6h, "rising": b.get("rising"),
                           "vital_change_6h": {F.NAMES[k]: trend(hist, k, 6) for k in F.VITALS},
                           "vital_change_24h": {F.NAMES[k]: trend(hist, k, 24) for k in F.VITALS}},
            "assessment": {"measurements": rows, "qsofa": qs, "qsofa_note": "out of 2 (mental state is not recorded)",
                           "sofa": sofa, "why": (b.get("why") or {}).get("factors", []),
                           "what_if": [w["text"] for w in (b.get("what_if") or [])][:3], "gaps": gaps},
            "recommendations": recs,
            "sources": [RCP, SSC, SOFA_SRC],
            "disclaimer": "Decision support only. A clinician decides. Treatments given are not recorded in this data.",
        }


