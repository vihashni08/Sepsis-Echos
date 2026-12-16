"""Explaining one risk prediction (the XAI part).

1. Why is the risk what it is?  Exact TreeSHAP contributions, added up per measurement. All five heart-rate features become
   one "heart rate" number, because that is what a nurse can check. SHAP values add, so the group totals are still exact.
2. What would bring it down?  A counterfactual: for each vital that is outside its normal range, the smallest move of its
   latest reading back towards normal that takes the risk under the alert line, everything else unchanged. This explains
   the MODEL; it is not a claim about what a treatment would do.
3. Plain sentences built only from those numbers, by fixed templates (no AI-written text).

Adapted from ECHOS v2 (echos/sepsis/explain.py).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from sepsisward.data import features as F

# Normal ranges = the NEWS2 0-point band for vitals, usual adult reference ranges for labs.
NORMAL = {"HR": (51, 90), "O2Sat": (96, 100), "Temp": (36.1, 38.0), "SBP": (111, 219), "DBP": (60, 90), "Resp": (12, 20),
          "MAP": (65, 110), "Lactate": (0.5, 2.0), "WBC": (4.0, 12.0), "Creatinine": (0.6, 1.2), "Platelets": (150, 400),
          "Bilirubin_total": (0.1, 1.2), "BUN": (7, 20), "pH": (7.35, 7.45), "HCO3": (22, 28), "Glucose": (70, 180),
          "Hgb": (12, 17), "FiO2": (0.21, 0.21)}
OTHER = {"shock_index": "shock index (heart rate ÷ systolic BP)", "pulse_pressure": "pulse pressure",
         "age": "age", "male": "sex", "icu_hours": "time in ICU"}


def group_of(feature: str) -> str:
    """Which measurement a feature belongs to: 'HR_change_6h' -> 'HR', 'Lactate_measured' -> 'Lactate'."""
    for v in F.VITALS + F.LABS:
        if feature == v or feature.startswith(v + "_"):
            return v
    return feature


def cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def label(group: str) -> str:
    return F.NAMES.get(group) or OTHER.get(group, group)


def fmt(v: float, key: str) -> str:
    if key in ("Temp", "Lactate", "Creatinine", "Bilirubin_total", "WBC", "Hgb"):
        return f"{v:.1f}"
    if key in ("pH", "FiO2", "shock_index"):
        return f"{v:.2f}"
    return f"{v:.0f}"


def sentence(group: str, x: pd.Series, contribution: float) -> str:
    """One plain sentence for one measurement's effect on the risk."""
    effect = "raised" if contribution > 0 else "lowered"
    if group in F.VITALS:
        v = x.get(group)
        if pd.isna(v):
            return f"No {label(group)} reading yet {effect} the risk."
        extra = []
        dev, ch = x.get(f"{group}_vs_usual"), x.get(f"{group}_change_6h")
        if pd.notna(dev) and abs(dev) > 0:
            extra.append(f"{'+' if dev > 0 else '−'}{fmt(abs(dev), group)} vs this patient's usual")
        if pd.notna(ch) and abs(ch) > 0:
            extra.append(f"{'+' if ch > 0 else '−'}{fmt(abs(ch), group)} in 6 h")
        head = f"{cap(label(group))} {fmt(v, group)} {F.UNITS[group]}".strip()
        return f"{head} ({', '.join(extra)}) {effect} the risk." if extra else f"{head} {effect} the risk."
    if group in F.LABS:
        v = x.get(group)
        if pd.isna(v):
            return f"{cap(label(group))} not measured yet {effect} the risk."
        return f"{cap(label(group))} {fmt(v, group)} {F.UNITS[group]} {effect} the risk.".replace("  ", " ")
    if group in ("shock_index", "pulse_pressure", "age", "icu_hours") and pd.notna(x.get(group)):
        unit = {"pulse_pressure": " mmHg", "icu_hours": " h", "age": ""}.get(group, "")
        return f"{cap(label(group))} {fmt(x[group], group)}{unit} {effect} the risk."
    return f"{cap(label(group))} {effect} the risk."


SYSTEM = {"HR": "Circulation", "SBP": "Circulation", "DBP": "Circulation", "MAP": "Circulation", "Lactate": "Circulation",
          "shock_index": "Circulation", "pulse_pressure": "Circulation",
          "Resp": "Breathing", "O2Sat": "Breathing", "FiO2": "Breathing", "pH": "Breathing",
          "Temp": "Infection and inflammation", "WBC": "Infection and inflammation",
          "Creatinine": "Kidneys", "BUN": "Kidneys", "Bilirubin_total": "Liver", "Platelets": "Blood", "Hgb": "Blood",
          "Glucose": "Metabolic", "HCO3": "Metabolic", "age": "Patient", "male": "Patient", "icu_hours": "Patient"}

# What an abnormal value usually means at the bedside, in plain words (fixed text, written for this project).
MEANING = {
    ("HR", "high"): "A fast heart rate is often the body's first response to infection, fever, pain or low fluid.",
    ("HR", "low"): "A slow heart rate can reduce blood flow to the organs.",
    ("SBP", "low"): "Low blood pressure means organs may not get enough blood; in sepsis this is a danger sign.",
    ("SBP", "high"): "High blood pressure is less linked to sepsis than low pressure.",
    ("DBP", "low"): "Low diastolic pressure can come with the widened blood vessels seen in sepsis.",
    ("MAP", "low"): "Mean arterial pressure under 65 mmHg is the sepsis guideline's target to keep above.",
    ("Resp", "high"): "Fast breathing is one of the earliest and most reliable signs of a patient getting worse.",
    ("Resp", "low"): "Slow breathing can mean drowsiness or drug effects.",
    ("O2Sat", "low"): "Low oxygen saturation means the lungs are not getting enough oxygen into the blood.",
    ("FiO2", "high"): "The patient needs extra oxygen to keep their oxygen level up, a sign the lungs are struggling.",
    ("Temp", "high"): "Fever is a classic sign of infection.",
    ("Temp", "low"): "A low temperature can also happen in severe infection, especially in older patients.",
    ("WBC", "high"): "A high white cell count usually means the body is fighting an infection.",
    ("WBC", "low"): "A low white cell count can happen in overwhelming infection.",
    ("Lactate", "high"): "High lactate means tissues are short of oxygen; it is a key sepsis test.",
    ("Creatinine", "high"): "High creatinine means the kidneys are not clearing waste well, a sign of organ strain.",
    ("BUN", "high"): "High urea can mean dehydration or kidney strain.",
    ("Bilirubin_total", "high"): "High bilirubin can mean the liver is under strain.",
    ("Platelets", "low"): "Low platelets can mean the clotting system is affected by sepsis.",
    ("pH", "low"): "Acid blood (low pH) can come from poor blood flow to tissues.",
    ("HCO3", "low"): "Low bicarbonate means the body is using up its buffer against acid.",
    ("Glucose", "high"): "High blood sugar is common in stress and infection.",
    ("Hgb", "low"): "Low haemoglobin means the blood carries less oxygen.",
}
CONTEXT = {"icu_hours": "In this data, how long a patient has been in ICU strongly changes the chance of a new sepsis diagnosis.",
           "age": "Older patients are more likely to develop sepsis.", "male": "Sex has a small effect in this data.",
           "shock_index": "Shock index (heart rate divided by systolic BP) above about 0.9 is a warning sign of poor circulation.",
           "pulse_pressure": "Pulse pressure is the gap between systolic and diastolic blood pressure."}


def strength(push: float) -> str:
    a = abs(push)
    return "strong" if a >= 0.5 else "moderate" if a >= 0.2 else "slight"


def detail(group: str, x: pd.Series, push: float) -> dict:
    """Structured facts behind one factor, so the screen can lay them out as a table rather than only a sentence."""
    v = x.get(group)
    d = {"system": SYSTEM.get(group, "Other"), "strength": strength(push), "direction": "up" if push > 0 else "down"}
    if group in F.VITALS or group in F.LABS:
        if pd.isna(v):
            d.update(state="missing", value=None,
                     meaning=f"Not measured yet. The model has learned that whether a test has been done is itself "
                             f"informative, so a missing {label(group)} {'adds to' if push > 0 else 'lowers'} the risk.")
            return d
        lo, hi = NORMAL.get(group, (None, None))
        state = "normal" if lo is None or lo <= v <= hi else ("low" if v < lo else "high")
        d.update(state=state, value=fmt(v, group), unit=F.UNITS.get(group, ""),
                 normal=f"{lo}–{hi}" if lo is not None and group != "FiO2" else ("0.21 (room air)" if group == "FiO2" else ""))
        dev, ch = x.get(f"{group}_vs_usual"), x.get(f"{group}_change_6h")
        if pd.notna(dev) and abs(dev) > 0:
            d["vs_usual"] = f"{'+' if dev > 0 else '−'}{fmt(abs(dev), group)}"
        if pd.notna(ch) and abs(ch) > 0:
            d["change_6h"] = f"{'+' if ch > 0 else '−'}{fmt(abs(ch), group)}"
        if state == "normal":
            d["meaning"] = ("Normal, which is reassuring." if push < 0 else
                            "In the normal range, but where it sits or how it has moved recently still raised the risk a little.")
        else:
            d["meaning"] = MEANING.get((group, state), "")
        return d
    d.update(state="context", value=fmt(v, group) if pd.notna(v) else None, meaning=CONTEXT.get(group, ""))
    return d


def why(model, X: pd.DataFrame, top: int = 8) -> list[dict]:
    """For each row of X: the risk, the starting (average) risk, and the top measurements pushing it up or down."""
    contrib, base = model.contributions(X)
    groups = list(dict.fromkeys(group_of(f) for f in model.features))
    cols = {g: [i for i, f in enumerate(model.features) if group_of(f) == g] for g in groups}
    gc = np.stack([contrib[:, cols[g]].sum(axis=1) for g in groups], axis=1)
    logit = gc.sum(axis=1) + base
    out = []
    for i in range(len(X)):
        x = X.iloc[i]
        order = [j for j in np.argsort(-np.abs(gc[i]))[:top] if abs(gc[i, j]) >= 0.02]
        out.append({"risk": float(1 / (1 + np.exp(-logit[i]))), "average_risk": float(1 / (1 + np.exp(-base[i]))),
                    "factors": [{"key": groups[j], "label": label(groups[j]), "push": round(float(gc[i, j]), 3),
                                 "text": sentence(groups[j], x, gc[i, j]),
                                 **detail(groups[j], x, gc[i, j])} for j in order]})
    return out


def what_if(model, history: pd.DataFrame, steps: int = 10) -> list[dict]:
    """history: one patient's raw hourly rows up to now. For each abnormal vital, the smallest move of its latest reading
    towards normal that brings the risk under the alert line. Sorted from smallest change to largest."""
    history = history.reset_index(drop=True)
    copies, what = [history.assign(_k=0)], [None]
    for v in F.VITALS:
        seen = history.index[history[v].notna()]
        if len(seen) == 0:
            continue
        j, now = seen[-1], float(history.at[seen[-1], v])
        lo, hi = NORMAL[v]
        if lo <= now <= hi:
            continue
        target = 97.0 if v == "O2Sat" else (lo + hi) / 2
        for s in range(1, steps + 1):
            h = history.copy()
            h.at[j, v] = now + (target - now) * s / steps
            copies.append(h.assign(_k=len(copies)))
            what.append((v, now, float(h.at[j, v])))
    if len(copies) == 1:
        return []
    allh = pd.concat(copies, ignore_index=True)
    allh["patient_id"] = allh["patient_id"].astype(str) + "#" + allh["_k"].astype(str)
    X = F.build(allh)
    risk = model.predict(X.loc[allh.groupby("_k").tail(1).index])
    if risk[0] < model.alert_line:
        return []                                  # already under the line: nothing to explain
    best: dict[str, dict] = {}
    for w, r in zip(what[1:], risk[1:]):
        v, now, new = w
        if v not in best and r < model.alert_line:
            best[v] = {"vital": v, "label": label(v), "from": now, "to": new, "risk_now": float(risk[0]), "risk_after": float(r),
                       "text": f"If {label(v)} were {fmt(new, v)} {F.UNITS[v]} instead of {fmt(now, v)}, the risk would fall "
                               f"from {risk[0]:.1%} to {r:.1%}, under the alert line ({model.alert_line:.1%})."}
    span = {v: NORMAL[v][1] - NORMAL[v][0] for v in F.VITALS}
    return sorted(best.values(), key=lambda c: abs(c["to"] - c["from"]) / span[c["vital"]])
