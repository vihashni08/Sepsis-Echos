"""Clinical wording for the decision report.

The Care Planner works out the numbers; this module turns them into the language a clinical handover uses:
named findings (tachycardia, hypotension, leukocytosis...), SIRS criteria, an organ-dysfunction screen and a short
clinical impression. Every sentence is built by fixed rules from the patient's own values, so the same data always
gives the same text, and every claim can be traced back to a number in the report. Nothing here is AI-written.
"""
from __future__ import annotations

from sepsisward.data import features as F
from sepsisward.model.explain import NORMAL, fmt

# (measurement, low/high) -> clinical term
TERMS = {
    ("HR", "high"): "tachycardia", ("HR", "low"): "bradycardia",
    ("Resp", "high"): "tachypnoea", ("Resp", "low"): "bradypnoea",
    ("O2Sat", "low"): "hypoxaemia",
    ("SBP", "low"): "hypotension", ("SBP", "lowish"): "relative hypotension", ("SBP", "high"): "hypertension",
    ("DBP", "low"): "low diastolic pressure", ("DBP", "high"): "raised diastolic pressure",
    ("MAP", "low"): "low mean arterial pressure", ("MAP", "high"): "raised mean arterial pressure",
    ("Temp", "high"): "pyrexia", ("Temp", "low"): "hypothermia",
    ("WBC", "high"): "leukocytosis", ("WBC", "low"): "leukopenia",
    ("Lactate", "high"): "hyperlactataemia",
    ("Creatinine", "high"): "raised creatinine", ("BUN", "high"): "raised urea",
    ("Bilirubin_total", "high"): "hyperbilirubinaemia",
    ("Platelets", "low"): "thrombocytopenia", ("Platelets", "high"): "thrombocytosis",
    ("Hgb", "low"): "anaemia",
    ("pH", "low"): "acidaemia", ("pH", "high"): "alkalaemia",
    ("HCO3", "low"): "low bicarbonate", ("HCO3", "high"): "raised bicarbonate",
    ("Glucose", "high"): "hyperglycaemia", ("Glucose", "low"): "hypoglycaemia",
    ("FiO2", "high"): "supplemental oxygen requirement",
}
SHORT = {"HR": "HR", "Resp": "RR", "O2Sat": "SpO2", "SBP": "SBP", "DBP": "DBP", "MAP": "MAP", "Temp": "T",
         "WBC": "WCC", "Lactate": "lactate", "Creatinine": "creatinine", "BUN": "urea", "Bilirubin_total": "bilirubin",
         "Platelets": "platelets", "Hgb": "Hb", "pH": "pH", "HCO3": "HCO3", "Glucose": "glucose", "FiO2": "FiO2"}


def state(k: str, x: float) -> str:
    if k == "FiO2":
        return "high" if x > 0.21 else "normal"
    if k == "SBP" and x < NORMAL["SBP"][0]:
        return "low" if x <= 90 else "lowish"
    lo, hi = NORMAL[k]
    return "low" if x < lo else "high" if x > hi else "normal"


def value(k: str, x: float) -> str:
    if k == "FiO2":
        return f"FiO2 {x:.2f}"
    unit = F.UNITS.get(k, "")
    return f"{SHORT[k]} {fmt(x, k)}{(' ' + unit) if unit else ''}"


# smallest 6-hour change worth mentioning
NOTABLE = {"HR": 10, "SBP": 10, "MAP": 8, "Resp": 4, "O2Sat": 2, "Temp": 0.5, "WBC": 2, "Lactate": 0.5, "Creatinine": 0.3,
           "Platelets": 30, "pH": 0.05}


def arrow(d: float | None, k: str) -> str:
    if d is None or abs(d) < NOTABLE.get(k, float("inf")):
        return ""
    return f", {'↑' if d > 0 else '↓'}{fmt(abs(d), k)} over 6 h"


def findings(v: dict, change6: dict) -> list[dict]:
    """Every abnormal value as a named clinical finding, e.g. 'tachycardia (HR 112 bpm, ↑18 over 6 h)'."""
    out = []
    for k in ["HR", "SBP", "MAP", "Resp", "O2Sat", "FiO2", "Temp", "WBC", "Lactate", "Creatinine", "BUN",
              "Bilirubin_total", "Platelets", "Hgb", "pH", "HCO3", "Glucose"]:
        if k not in v:
            continue
        st = state(k, v[k])
        term = TERMS.get((k, st))
        if st != "normal" and term:
            out.append({"key": k, "term": term, "text": f"{term} ({value(k, v[k])}{arrow(change6.get(k), k)})"})
    return out


def sirs(v: dict) -> dict:
    """SIRS criteria (Bone et al. 1992): T > 38 or < 36 °C, HR > 90, RR > 20, WCC > 12 or < 4. Shown for context only;
    Sepsis-3 no longer uses SIRS to define sepsis, but clinicians still read it as a sign of systemic inflammation."""
    crit = [("Temperature > 38 °C or < 36 °C", "Temp", lambda x: x > 38 or x < 36),
            ("Heart rate > 90 bpm", "HR", lambda x: x > 90),
            ("Respiratory rate > 20 /min", "Resp", lambda x: x > 20),
            ("White cell count > 12 or < 4 ×10⁹/L", "WBC", lambda x: x > 12 or x < 4)]
    rows = [{"criterion": c, "value": value(k, v[k]) if k in v else "not measured",
             "met": (bool(fn(v[k])) if k in v else None)} for c, k, fn in crit]
    return {"rows": rows, "count": sum(1 for r in rows if r["met"]),
            "note": "SIRS (Bone et al. 1992) is shown for context: Sepsis-3 defines sepsis by organ dysfunction, not SIRS."}


def organ_dysfunction(v: dict, sofa_total: int) -> list[str]:
    """Signs that infection may already be harming organs (the Sepsis-3 part of the definition)."""
    out = []
    if v.get("SBP", 999) <= 90 or v.get("MAP", 999) < 65:
        out.append("circulatory compromise (" + ", ".join(
            [value(k, v[k]) for k in ("SBP", "MAP") if k in v and (v[k] <= 90 if k == "SBP" else v[k] < 65)]) + ")")
    if v.get("Lactate", 0) > 2:
        out.append(f"tissue hypoperfusion ({value('Lactate', v['Lactate'])})")
    if v.get("Creatinine", 0) >= 1.2:
        out.append(f"renal impairment ({value('Creatinine', v['Creatinine'])})")
    if v.get("Platelets", 999) < 150:
        out.append(f"coagulopathy ({value('Platelets', v['Platelets'])})")
    if v.get("Bilirubin_total", 0) >= 1.2:
        out.append(f"hepatic dysfunction ({value('Bilirubin_total', v['Bilirubin_total'])})")
    if v.get("O2Sat", 100) < 92 or v.get("FiO2", 0.21) > 0.4:
        out.append("respiratory compromise (" + ", ".join(
            [value(k, v[k]) for k in ("O2Sat", "FiO2") if k in v and (v[k] < 92 if k == "O2Sat" else v[k] > 0.4)]) + ")")
    return out


def impression(*, above: bool, rising: bool, news: int, sirs_n: int, organ: list[str], lactate: float | None,
               hypotension: bool) -> dict:
    """A graded clinical impression. Wording stays at 'consistent with' / 'cannot be excluded': this is support."""
    if hypotension and lactate is not None and lactate > 2:
        return {"grade": 4, "label": "Possible septic shock pattern",
                "text": "Hypotension (SBP ≤ 90 or MAP < 65 mmHg) with lactate > 2 mmol/L. If infection is confirmed and "
                        "hypotension persists despite adequate fluid resuscitation, this meets the Sepsis-3 picture of "
                        "septic shock."}
    perfusion = hypotension or (lactate is not None and lactate > 2)
    if organ and (above or (sirs_n >= 2 and perfusion)):
        return {"grade": 3, "label": "Possible sepsis with organ dysfunction",
                "text": "Features of systemic inflammation with evidence of organ dysfunction; sepsis should be "
                        "actively considered and excluded."}
    if above or (sirs_n >= 2 and rising):
        return {"grade": 2, "label": "Possible evolving sepsis",
                "text": "Elevated model risk and/or systemic inflammatory features without clear organ dysfunction on "
                        "available results; early sepsis cannot be excluded."}
    if news >= 5:
        return {"grade": 2, "label": "Acute physiological deterioration",
                "text": "Deterioration by NEWS2 while the sepsis model risk remains below threshold; causes other than "
                        "infection should be considered alongside it."}
    if sirs_n >= 2 and organ:
        return {"grade": 1, "label": "Inflammatory features, low sepsis risk",
                "text": "Systemic inflammatory features with some abnormal organ markers, but the sepsis model risk is "
                        "below threshold; interpret in clinical context (e.g. pre-existing organ disease, post-operative "
                        "state)."}
    if sirs_n >= 2 or rising:
        return {"grade": 1, "label": "Under observation",
                "text": "Some inflammatory features or a rising risk trend, below the alert threshold; continue "
                        "close observation."}
    return {"grade": 0, "label": "No current evidence of sepsis",
            "text": "No current physiological or laboratory evidence of sepsis on available data."}


def system_verdict(rows: list[dict]) -> str:
    """'Tachycardia (HR 112 bpm); SBP not recorded' instead of 'Abnormal: heart rate high'."""
    terms, missing = [], []
    for r in rows:
        if r["status"] == "missing":
            missing.append(SHORT.get(r["key"], r["name"]))
        elif r["status"] in ("low", "high", "on extra oxygen"):
            st = "high" if r["status"] == "on extra oxygen" else r["status"]
            if r["key"] == "SBP" and st == "low":
                st = state("SBP", float(r["value"]))
            t = TERMS.get((r["key"], st))
            if t:
                terms.append(f"{t} ({SHORT.get(r['key'], r['name'])} {r['value']}{(' ' + r['unit']) if r['unit'] else ''})")
    head = "; ".join(terms) if terms else "No abnormality on available values"
    head = head[:1].upper() + head[1:]
    return head + (f". Not recorded: {', '.join(missing)}" if missing else "")


def join(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1] if xs else ""
