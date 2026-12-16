"""Care Planner agent. Goal: turn a bed's data into a decision a clinician can act on.

Two kinds of report:

1. Patient decision report (SBAR), on a report_request from a Bed Monitor (after an alert) or from the dashboard:
     Header           report id, time, bed, patient, what triggered it, which agent wrote it
     Summary          status level, headline, 3 to 5 key points
     S  Situation     sepsis risk vs the alert line, NEWS2 total and band, red-zone vitals
     B  Background    age, sex, time in ICU, risk and vital-sign trends (6 h and 24 h), what has happened so far
     A  Assessment    NEWS2 table (points per vital), qSOFA criteria, SOFA by organ, every measurement grouped by organ
                      system with a one-line verdict per system, the model's reasons (SHAP) and what-if, missing tests
     R  Recommendation actions grouped as Immediate / Within 1 hour / Ongoing monitoring, each with the reason from
                      THIS patient's data and its source
     Sign-off         clinician accepts or overrides, with a note

2. Shift handover report for the whole ward, on a handover_request: it asks every Bed Monitor for a snapshot (and waits
   up to 2 seconds for the answers), then ranks the beds by need, one row each, with what is pending.

Every recommendation is a fixed rule with a cited source. The data has no record of treatments given, so the report says
"consider" / "confirm", never "give". The report supports a clinician; it does not decide.
"""
from __future__ import annotations

import asyncio
import math
import time

from sepsisward.agents.base import Agent
from sepsisward.agents import clinical_text as CT
from sepsisward.agents.bus import Message
from sepsisward.data import features as F
from sepsisward.model.explain import NORMAL, fmt

RCP = "RCP NEWS2 (2017), chart 4: clinical response"
SSC = "Surviving Sepsis Campaign hour-1 bundle (Levy, Evans, Rhodes 2018)"
SOFA_SRC = "SOFA score (Vincent et al. 1996), Sepsis-3 (Singer et al. 2016)"
QSOFA_SRC = "qSOFA, Sepsis-3 (Singer et al. 2016)"
RULE = "Care Planner rule"

SYSTEMS = [("Circulation", ["HR", "SBP", "DBP", "MAP", "Lactate"]),
           ("Breathing", ["Resp", "O2Sat", "FiO2", "pH"]),
           ("Temperature and infection", ["Temp", "WBC"]),
           ("Kidneys", ["Creatinine", "BUN"]),
           ("Liver", ["Bilirubin_total"]),
           ("Blood", ["Platelets", "Hgb"]),
           ("Metabolic", ["Glucose", "HCO3"])]

NEWS2_BANDS = {"Resp": "≤8: 3 · 9–11: 1 · 12–20: 0 · 21–24: 2 · ≥25: 3",
               "O2Sat": "≤91: 3 · 92–93: 2 · 94–95: 1 · ≥96: 0",
               "SBP": "≤90: 3 · 91–100: 2 · 101–110: 1 · 111–219: 0 · ≥220: 3",
               "HR": "≤40: 3 · 41–50: 1 · 51–90: 0 · 91–110: 1 · 111–130: 2 · ≥131: 3",
               "Temp": "≤35.0: 3 · 35.1–36.0: 1 · 36.1–38.0: 0 · 38.1–39.0: 1 · ≥39.1: 2"}


def news2_band(total: int, any_three: bool) -> dict:
    """RCP NEWS2 chart 4: clinical response to the trigger thresholds."""
    if total >= 7:
        return {"band": "Emergency (NEWS2 7 or more)", "monitoring": "continuous monitoring of vital signs",
                "response": "Emergency assessment by a team with critical-care skills, including airway management; "
                            "consider transfer to a higher level of care.", "level": "high"}
    if total >= 5:
        return {"band": "Urgent (NEWS2 5 or 6)", "monitoring": "at least hourly",
                "response": "Urgent assessment by a clinician skilled in caring for acutely ill patients; inform the "
                            "medical team.", "level": "medium"}
    if any_three:
        return {"band": "Single red score (one vital scores 3)", "monitoring": "at least hourly",
                "response": "Registered nurse informs the medical team, who review and decide whether to escalate.",
                "level": "low-medium"}
    if total >= 1:
        return {"band": "Low (NEWS2 1 to 4)", "monitoring": "at least every 4 to 6 hours",
                "response": "Registered nurse assesses and decides whether to monitor more often or escalate.",
                "level": "low"}
    return {"band": "NEWS2 0", "monitoring": "at least every 12 hours", "response": "Continue routine monitoring.",
            "level": "none"}


def _passed(x: float, edges: list[float], higher_is_worse: bool = True) -> int:
    return int(sum(x >= e for e in edges)) if higher_is_worse else int(sum(x < e for e in edges))


def sofa_table(v: dict) -> dict:
    """SOFA by organ, for the parts this data allows (no PaO2, Glasgow Coma Scale or vasopressor doses are recorded)."""
    rows = [("Coagulation", "Platelets", "Platelets", lambda x: _passed(x, [150, 100, 50, 20], False)),
            ("Liver", "Bilirubin", "Bilirubin_total", lambda x: _passed(x, [1.2, 2.0, 6.0, 12.0])),
            ("Kidneys", "Creatinine", "Creatinine", lambda x: _passed(x, [1.2, 2.0, 3.5, 5.0])),
            ("Circulation", "Mean arterial pressure", "MAP", lambda x: 1 if x < 70 else 0)]
    out = [{"organ": o, "measure": name, "value": f"{fmt(v[k], k)} {F.UNITS[k]}" if k in v else "not measured",
            "points": fn(v[k]) if k in v else None} for o, name, k, fn in rows]
    out += [{"organ": "Respiration", "measure": "PaO2/FiO2", "value": "not recorded in this data", "points": None},
            {"organ": "Brain", "measure": "Glasgow Coma Scale", "value": "not recorded in this data", "points": None}]
    return {"rows": out, "total": sum(r["points"] or 0 for r in out),
            "note": "Partial SOFA: only organs this data records are scored. Sepsis-3 counts a rise of 2 or more."}


def change(history: list[dict], key: str, hours: int):
    vals = [(h["hour"], h[key]) for h in history if _ok(h.get(key))]
    if len(vals) < 2:
        return None
    now_h, now_v = vals[-1]
    before = [v for h, v in vals if h <= now_h - hours]
    return round(now_v - before[-1], 2) if before else None


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def status_of(key: str, x: float) -> str:
    lo, hi = NORMAL[key]
    if key == "FiO2":
        return "on extra oxygen" if x > 0.21 else "room air"
    return "low" if x < lo else "high" if x > hi else "normal"


AVERAGE_RISK = 0.011   # share of ICU hours that fall within 6 h of a sepsis diagnosis in PhysioNet 2019


def times_average(risk: float) -> str:
    x = risk / AVERAGE_RISK
    return f"{x:.0f}×" if x >= 1.95 else f"{x:.1f}×"


def CT_times(risk: float, avg: float | None) -> str:
    """'2.8×' the ICU baseline (the model's average risk), falling back to the dataset share of sepsis hours."""
    base = avg or AVERAGE_RISK
    x = risk / base
    return f"{x:.0f}×" if x >= 1.95 else f"{x:.1f}×"


def ward_status(news: int, above_line: bool, rising: bool, single_red: bool) -> str:
    """Same rule as the dashboard's bed cards."""
    if news >= 7 or (above_line and news >= 5):
        return "critical"
    if above_line or news >= 5:
        return "high"
    return "watch" if rising or single_red or news >= 3 else "stable"


class CarePlanner(Agent):
    goal = "Turn the data into a decision a clinician can act on"

    def initial_memory(self) -> dict:
        return {"reports": 0, "next_id": 1}

    async def handle(self, msg: Message) -> None:
        if msg.kind == "report_request":
            report = self.build(msg.body)
            self.bus.store.save_report(report["bed"], report["header"]["report_id"], report)
            self.bus.emit({"type": "report", "bed": report["bed"], "report": report})
            self.send("dashboard", "report_ready", {"bed": report["bed"], "report_id": report["header"]["report_id"]},
                      reason=f"Report {report['header']['report_id']} ready for {report['bed']}: {report['summary']['headline']}")
        elif msg.kind == "handover_request":
            await self.handover(msg.body.get("beds", []))
        self.remember()

    # ---- patient report ----------------------------------------------------------------------------------------------
    def build(self, b: dict) -> dict:
        m = self.memory
        rid = f"R{m['next_id']:04d}"
        m["next_id"] += 1
        m["reports"] += 1
        hist = b["history"]
        v, when = b["latest"]["values"], b["latest"]["measured_hour"]
        now_h = hist[-1]["hour"]
        news = b.get("news2") or {"total": 0, "parts": {}}
        reds = [{"ACVPU": "consciousness", "Oxygen": "supplemental oxygen"}.get(k) or F.NAMES[k]
                for k, p in news["parts"].items() if p == 3]
        band = news2_band(news["total"], bool(reds))
        risk, line = b.get("risk"), b.get("alert_line")
        above = risk is not None and line is not None and risk >= line

        # --- scores
        news_rows = [{"parameter": F.NAMES[k], "value": f"{fmt(v[k], k)} {F.UNITS[k]}" if k in v else "no reading",
                      "points": news["parts"].get(k, 0), "bands": NEWS2_BANDS[k]} for k in ["Resp", "O2Sat", "SBP", "HR", "Temp"]]
        obs = b.get("observed") or {}
        news_rows += [{"parameter": "Supplemental oxygen",
                       "value": ("on oxygen" if obs["Oxygen"] else "room air") if "Oxygen" in obs else "not recorded",
                       "points": news["parts"].get("Oxygen"), "bands": "air: 0 · oxygen: 2"},
                      {"parameter": "Consciousness (ACVPU)",
                       "value": ("not alert (C, V, P or U)" if obs["ACVPU"] else "alert") if "ACVPU" in obs else "not recorded",
                       "points": news["parts"].get("ACVPU"), "bands": "alert: 0 · other: 3"}]
        q_rows = [{"criterion": "Respiratory rate 22/min or more", "value": f"{fmt(v['Resp'], 'Resp')} /min" if "Resp" in v else "–",
                   "met": bool(v.get("Resp", 0) >= 22)},
                  {"criterion": "Systolic BP 100 mmHg or less", "value": f"{fmt(v['SBP'], 'SBP')} mmHg" if "SBP" in v else "–",
                   "met": bool(v.get("SBP", 999) <= 100)},
                  {"criterion": "Altered mental state",
                   "value": ("not alert" if obs["ACVPU"] else "alert") if "ACVPU" in obs else "not recorded",
                   "met": bool(obs["ACVPU"]) if "ACVPU" in obs else None}]
        qsofa = sum(1 for r in q_rows if r["met"])
        sofa = sofa_table(v)

        # --- organ systems
        systems = []
        for name, keys in SYSTEMS:
            rows = []
            for k in keys:
                if k not in v:
                    rows.append({"key": k, "name": F.NAMES[k], "value": "not measured", "unit": "", "normal":
                                 f"{fmt(NORMAL[k][0], k)}–{fmt(NORMAL[k][1], k)}", "status": "missing", "change_6h": None,
                                 "change_24h": None, "measured": None})
                    continue
                rows.append({"key": k, "name": F.NAMES[k], "value": fmt(v[k], k), "unit": F.UNITS[k],
                             "normal": f"{fmt(NORMAL[k][0], k)}–{fmt(NORMAL[k][1], k)}", "status": status_of(k, v[k]),
                             "change_6h": change(hist, k, 6), "change_24h": change(hist, k, 24),
                             "measured": "live" if k in F.VITALS else f"{now_h - when[k]} h ago" if k in when else "–"})
            abnormal = [r for r in rows if r["status"] in ("low", "high", "on extra oxygen")]
            verdict = CT.system_verdict(rows)
            systems.append({"system": name, "verdict": verdict, "abnormal": bool(abnormal), "rows": rows})

        # --- gaps
        gaps = []
        for key, max_age in [("Lactate", 24), ("WBC", 24), ("Creatinine", 24), ("Platelets", 24), ("Bilirubin_total", 48)]:
            cap = F.NAMES[key][:1].upper() + F.NAMES[key][1:]
            if key not in when:
                gaps.append({"test": F.NAMES[key], "text": f"{cap}: no result this admission."})
            elif now_h - when[key] > max_age:
                gaps.append({"test": F.NAMES[key], "text": f"{cap}: last result {now_h - when[key]} h ago "
                                                           f"(older than {max_age} h)."})

        # --- clinical reading of the numbers (named findings, SIRS, organ dysfunction, impression)
        change6 = {k: change(hist, k, 6) for k in F.VITALS + F.LABS}
        fnd = CT.findings(v, change6)
        sr = CT.sirs(v)
        organ = CT.organ_dysfunction(v, sofa["total"])
        hypo = v.get("SBP", 999) <= 90 or v.get("MAP", 999) < 65
        imp = CT.impression(above=above, rising=bool(b.get("rising")), news=news["total"], sirs_n=sr["count"],
                            organ=organ, lactate=v.get("Lactate"), hypotension=hypo)
        drivers = [f["label"] for f in ((b.get("why") or {}).get("factors") or []) if f["push"] > 0][:3]
        avg = (b.get("why") or {}).get("average_risk")

        # --- recommendations
        suspected = above or qsofa >= 2 or v.get("Lactate", 0) > 2 or imp["grade"] >= 3
        low_sbp, low_map = v.get("SBP", 999) <= 90, v.get("MAP", 999) < 65
        hypotension = low_sbp or low_map
        lact = v.get("Lactate")
        recs = {"Immediate": [], "Within 1 hour": [], "Ongoing monitoring": []}

        def add(group, action, why, source):
            recs[group].append({"action": action, "why": why, "source": source})

        if band["level"] in ("high", "medium"):
            add("Immediate", band["response"], f"NEWS2 {news['total']}: {band['band'].split(' (')[0].lower()} response threshold.", RCP)
        elif band["level"] == "low-medium":
            add("Within 1 hour", band["response"], f"{', '.join(reds)} scored 3 on NEWS2.", RCP)
        if suspected:
            grounds = ([f"model risk {risk:.1%} exceeds the {line:.1%} threshold"] if above else []) + \
                      ([f"qSOFA {qsofa}/3"] if qsofa >= 2 else []) + \
                      ([f"SIRS {sr['count']}/4"] if sr["count"] >= 2 else []) + \
                      ([f"lactate {fmt(lact, 'Lactate')} mmol/L"] if lact and lact > 2 else []) + \
                      ([CT.join(organ)] if organ else [])
            why = "Sepsis suspected: " + "; ".join(grounds) + "."
            add("Immediate", "Assess for a source of infection (respiratory, urinary, abdominal, line-related, skin and soft tissue) and "
                "document the clinical likelihood of sepsis.", why, SSC)
            add("Immediate", "Obtain blood cultures before any antimicrobial is given.", "Sepsis suspected (see above).", SSC)
            add("Within 1 hour", "If infection is likely, consider empirical broad-spectrum antimicrobials within 1 hour, per local policy.",
                "Sepsis suspected (see above).", SSC)
            add("Within 1 hour", "Measure serum lactate." if lact is None else
                "Repeat serum lactate; re-measure within 2–4 h if above 2 mmol/L.",
                "No lactate result this admission." if lact is None else
                f"Last lactate {fmt(lact, 'Lactate')} mmol/L, {now_h - when.get('Lactate', now_h)} h ago.", SSC)
            if hypotension or (lact and lact >= 4):
                low = [f"systolic BP {fmt(v['SBP'], 'SBP')} mmHg" if low_sbp else "", f"MAP {fmt(v['MAP'], 'MAP')} mmHg" if low_map else ""]
                add("Immediate", "Consider 30 mL/kg IV balanced crystalloid, reassessing fluid responsiveness.",
                    ("Hypotension: " + ", ".join(x for x in low if x) + ".") if hypotension else
                    f"Lactate {fmt(lact, 'Lactate')} mmol/L (4 or more).", SSC)
                add("Within 1 hour", "If hypotension persists during or after fluid resuscitation, consider vasopressors to "
                                     "target MAP ≥ 65 mmHg.", "Ongoing hypotension." if hypotension else "Lactate ≥ 4 mmol/L.", SSC)
        for g in gaps:
            if suspected and g["test"] == "lactate":
                continue
            group = "Within 1 hour" if suspected and g["test"] == "white cell count" else "Ongoing monitoring"
            add(group, f"Request {g['test']}.", g["text"], RULE)
        if "renal impairment" in " ".join(organ):
            add("Within 1 hour", "Monitor urine output; repeat creatinine and review nephrotoxic medicines.",
                f"Renal impairment ({CT.value('Creatinine', v['Creatinine'])}).", RULE)
        if v.get("Platelets", 999) < 100:
            add("Within 1 hour", "Repeat platelet count and consider a clotting screen.",
                f"Thrombocytopenia ({CT.value('Platelets', v['Platelets'])}).", RULE)
        add("Ongoing monitoring", f"Observation frequency: {band['monitoring']}.",
            f"NEWS2 {news['total']}.", RCP)
        if b.get("rising"):
            add("Ongoing monitoring", "Risk still climbing: senior review within 1 h." if above else
                "Senior review within 1 h despite a sub-threshold risk.",
                f"Sustained upward risk trajectory against the patient's own baseline (CUSUM {b.get('cusum', 0):.1f}).", RULE)

        # --- trends
        logits, hours = b.get("risk_logits") or [], b.get("risk_hours") or []
        risk_series = [{"hour": h, "risk": 1 / (1 + math.exp(-x))} for h, x in zip(hours, logits)][-48:]

        def risk_at(hours_ago):
            past = [r["risk"] for r in risk_series if r["hour"] <= now_h - hours_ago]
            return past[-1] if past else None

        # --- summary
        level = ("critical" if band["level"] == "high" or (above and band["level"] == "medium") else
                 "high" if above or band["level"] == "medium" else
                 "watch" if b.get("rising") or band["level"] == "low-medium" else "stable")
        band_short = band["band"].split(" (")[0].lower()
        risk_txt = (f"sepsis risk {risk:.1%} ({CT_times(risk, avg)} ICU baseline; {risk / line:.1f}× threshold)"
                    if risk is not None and line else "sepsis risk not yet available")
        headline = f"{imp['label']}. NEWS2 {news['total']} ({band_short}), {risk_txt}."
        sex = {"male": "M", "female": "F"}.get(b.get("sex"), "")
        age = f"{b['age']:.0f}" if b.get("age") else "?"
        points = []
        points.append("Findings: " + (CT.join([f["text"] for f in fnd[:6]]) if fnd else "no abnormal values on available data") + ".")
        points.append(f"SIRS {sr['count']}/4; qSOFA {qsofa}/3; partial SOFA {sofa['total']}.")
        points.append("Organ dysfunction screen: " + (CT.join(organ) if organ else "no evidence on available results") + ".")
        if drivers:
            points.append(f"Main model drivers (SHAP): {CT.join(drivers)}.")
        if b.get("rising"):
            points.append(f"Risk trajectory rising against own baseline (CUSUM {b.get('cusum', 0):.1f}).")
        if gaps:
            points.append(f"Outstanding investigations: {CT.join([g['test'] for g in gaps])}.")

        r6, r24 = risk_at(6), risk_at(24)
        traj = " → ".join(x for x in [f"{r24:.1%} (24 h ago)" if r24 is not None else "",
                                      f"{r6:.1%} (6 h ago)" if r6 is not None else "",
                                      f"{risk:.1%} now" if risk is not None else ""] if x)
        moved = [f"{CT.SHORT[k]} {'↑' if change6[k] > 0 else '↓'}{fmt(abs(change6[k]), k)}"
                 for k in F.VITALS if change6.get(k) is not None and abs(change6[k]) >= CT.NOTABLE.get(k, 1e9)]
        lab_h = [now_h - when[k] for k in ("WBC", "Lactate", "Creatinine", "Platelets", "Bilirubin_total", "BUN", "Hgb",
                                           "pH", "HCO3", "Glucose") if k in when]
        situation_text = (f"{age}{sex}, {b['bed']}, ICU hour {now_h:.0f}. Review triggered by: {b.get('trigger', 'request')}. "
                          f"NEWS2 {news['total']} ({band_short} response threshold)"
                          + (f", red-zone parameter{'s' if len(reds) > 1 else ''}: {CT.join(reds)}" if reds else "") + ". "
                          + (f"Sepsis model: {risk:.1%} probability of a Sepsis-3 diagnosis within 6 h, "
                             f"{CT_times(risk, avg)} the ICU baseline ({avg:.1%}) and {risk / line:.1f}× the alert threshold "
                             f"({line:.1%})." if risk is not None and avg and line else ""))
        background_text = (f"ICU stay so far {len(hist)} h. "
                           + (f"Vital-sign change over the last 6 h: {CT.join(moved)}. " if moved else
                              "No clinically significant vital-sign change over the last 6 h. ")
                           + (f"Risk trajectory: {traj}. " if traj else "")
                           + (f"Sustained rise against own baseline (CUSUM {b.get('cusum', 0):.1f}). " if b.get("rising") else
                              "No sustained rise against own baseline. ")
                           + ((f"Most recent bloods {min(lab_h)} h ago." if min(lab_h) > 0 else "Bloods resulted within the last hour.")
                              if lab_h else "No laboratory results this admission."))
        impression_text = (imp["text"] + " "
                           + ("Findings: " + CT.join([f["text"] for f in fnd]) + ". " if fnd else "")
                           + f"SIRS criteria {sr['count']}/4. "
                           + ("Organ dysfunction screen positive for " + CT.join(organ) + ". " if organ else
                              "No organ dysfunction on available results. ")
                           + (f"The model's estimate is driven chiefly by {CT.join(drivers)}." if drivers else ""))

        return {
            "bed": b["bed"],
            "header": {"report_id": rid, "generated_at": time.time(), "icu_hour": now_h, "bed": b["bed"],
                       "patient": b["patient"], "age": b.get("age"), "sex": b.get("sex"),
                       "trigger": b.get("trigger", "requested"), "author": "Care Planner agent"},
            "summary": {"level": level, "headline": headline, "points": points[:6], "suspected_sepsis": suspected,
                        "impression": imp},
            "situation": {"risk": risk, "alert_line": line, "times_line": (risk / line) if risk is not None and line else None,
                          "news2": news["total"], "band": band, "red_flags": reds, "text": situation_text},
            "background": {"text": background_text, "hours_in_icu": len(hist), "risk_6h_ago": risk_at(6), "risk_24h_ago": risk_at(24),
                           "rising": b.get("rising"), "cusum": b.get("cusum"),
                           "vital_trends": [{"name": F.NAMES[k], "unit": F.UNITS[k], "now": fmt(v[k], k) if k in v else "–",
                                             "change_6h": change(hist, k, 6), "change_24h": change(hist, k, 24)}
                                            for k in F.VITALS],
                           "risk_series": risk_series,
                           "vital_series": [{"hour": h["hour"], **{k: h.get(k) for k in F.VITALS}} for h in hist[-24:]]},
            "assessment": {"impression": impression_text, "findings": fnd, "sirs": sr, "organ_dysfunction": organ,
                           "news2": news_rows, "qsofa": {"rows": q_rows, "total": qsofa, "source": QSOFA_SRC},
                           "sofa": sofa, "systems": systems, "why": (b.get("why") or {}).get("factors", []),
                           "average_risk": (b.get("why") or {}).get("average_risk"),
                           "what_if": [w["text"] for w in (b.get("what_if") or [])][:3], "gaps": gaps},
            "timeline": list(reversed(b.get("events") or []))[:15],
            "recommendations": recs,
            "sources": [RCP, SSC, SOFA_SRC, QSOFA_SRC],
            "disclaimer": "Decision support only: a clinician decides. Treatments given are not recorded in this data, so "
                          "actions say 'consider' or 'confirm'. Vitals between hourly ICU readings are simulated.",
        }

    # ---- ward handover -----------------------------------------------------------------------------------------------
    async def handover(self, beds: list[str]) -> None:
        for bed in beds:
            self.send(f"monitor_{bed}", "snapshot_request", {}, reason="")
        snaps, loop = {}, asyncio.get_running_loop()
        end = loop.time() + 2.0
        while loop.time() < end and len(snaps) < len(beds):
            try:
                msg = await asyncio.wait_for(self.inbox.get(), timeout=max(end - loop.time(), 0.01))
            except asyncio.TimeoutError:
                break
            if msg.kind == "snapshot":
                snaps[msg.body["bed"]] = msg.body
            else:
                await self.handle(msg)
        rows = []
        for bed in beds:
            s = snaps.get(bed)
            if not s or not s.get("history"):
                rows.append({"bed": bed, "patient": None, "priority": -1, "status": "no data",
                             "summary": "No answer from this bed's monitor." if not s else "No readings yet.",
                             "last_events": [], "pending": []})
                continue
            news = (s.get("news2") or {}).get("total", 0)
            ratio = (s["risk"] / s["alert_line"]) if s.get("risk") is not None and s.get("alert_line") else 0
            prio = max(ratio, news / 5, 1.0 if s.get("rising") else 0)
            pending = (["sepsis review"] if ratio >= 1 else []) + (["urgent clinical review"] if news >= 5 else []) + \
                      (["lactate"] if "Lactate" not in s["latest"]["measured_hour"] else [])
            rows.append({"bed": bed, "patient": s["patient"], "age": s.get("age"), "sex": s.get("sex"),
                         "hours_in_icu": len(s["history"]), "risk": s.get("risk"), "alert_line": s.get("alert_line"),
                         "news2": news, "rising": s.get("rising"), "priority": round(prio, 2),
                         "status": ward_status(news, ratio >= 1, bool(s.get("rising")), s.get("level") == 1),
                         "summary": (f"Risk {s['risk']:.1%} ({ratio:.1f}× line), NEWS2 {news}" if s.get("risk") is not None
                                     else f"NEWS2 {news}") + (", rising" if s.get("rising") else ""),
                         "last_events": [e["text"] for e in s.get("events", [])[-3:]], "pending": pending})
        rows.sort(key=lambda r: -r["priority"])
        hid = f"H{self.memory['next_id']:04d}"
        self.memory["next_id"] += 1
        report = {"handover_id": hid, "generated_at": time.time(), "icu_hour": self.bus.clock_hour, "beds": rows,
                  "counts": {k: sum(1 for r in rows if r.get("status") == k) for k in ("critical", "high", "watch", "stable")},
                  "author": "Care Planner agent"}
        self.bus.store.save_report("WARD", hid, report)
        self.bus.emit({"type": "handover", "report": report})
        self.send("dashboard", "handover_ready", {"handover_id": hid},
                  reason=f"Shift handover {hid} ready: {report['counts']['critical']} critical, {report['counts']['high']} high, "
                         f"{report['counts']['watch']} to watch, {report['counts']['stable']} stable.")
