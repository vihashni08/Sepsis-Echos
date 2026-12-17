"""Load the hourly ICU data, make the label, and build the features the model sees.

Label. PhysioNet marks SepsisLabel = 1 from 6 hours BEFORE the doctors' sepsis onset time (Sepsis-3). So for every hour we
ask: "will this patient be diagnosed with sepsis within the next 6 hours?" Hours from onset onwards are dropped, because
once sepsis is present there is nothing left to warn about.

Features. Every feature at hour t uses only hours <= t of the same patient (no peeking into the future):
  - for each of the 6 vitals: latest value, change vs this patient's own usual so far, change over 6 h, 6-hour mean,
    hours since it was last measured;
  - shock index (heart rate / systolic BP) and pulse pressure (systolic - diastolic);
  - the most useful lab tests: latest value and whether it has ever been measured;
  - age, sex, hours in ICU.

Adapted from ECHOS v2 (echos/sepsis/features.py).
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

PARQUET = Path(os.environ.get("SEPSIS_PARQUET", Path(__file__).resolve().parents[2] / "data" / "sepsis_hourly.parquet"))
HORIZON_H = 6

VITALS = ["HR", "O2Sat", "Temp", "SBP", "DBP", "Resp"]
LABS = ["Lactate", "WBC", "Creatinine", "Platelets", "Bilirubin_total", "BUN", "pH", "HCO3", "Glucose", "Hgb", "FiO2", "MAP"]

NAMES = {"HR": "heart rate", "O2Sat": "oxygen saturation", "Temp": "temperature", "SBP": "systolic BP",
         "DBP": "diastolic BP", "Resp": "respiratory rate", "MAP": "mean arterial pressure", "Lactate": "lactate",
         "WBC": "white cell count", "Creatinine": "creatinine", "Platelets": "platelets",
         "Bilirubin_total": "bilirubin", "BUN": "urea (BUN)", "pH": "blood pH", "HCO3": "bicarbonate",
         "Glucose": "glucose", "Hgb": "haemoglobin", "FiO2": "oxygen given (FiO2)"}
UNITS = {"HR": "bpm", "O2Sat": "%", "Temp": "°C", "SBP": "mmHg", "DBP": "mmHg", "Resp": "/min", "MAP": "mmHg",
         "Lactate": "mmol/L", "WBC": "×10⁹/L", "Creatinine": "mg/dL", "Platelets": "×10⁹/L", "Bilirubin_total": "mg/dL",
         "BUN": "mg/dL", "pH": "", "HCO3": "mmol/L", "Glucose": "mg/dL", "Hgb": "g/dL", "FiO2": ""}


def load(path: Path = PARQUET, patients=None) -> pd.DataFrame:
    """Hourly rows of adults, sorted, with y (sepsis within 6 h) and onset_hour (NaN = never septic)."""
    d = pd.read_parquet(path)
    d = d[d["Age"] >= 18]
    if patients is not None:
        d = d[d["patient_id"].isin(set(patients))]
    d = d.sort_values(["patient_id", "hour"]).reset_index(drop=True)
    first_label = d.loc[d["SepsisLabel"] == 1].groupby("patient_id")["hour"].min()
    d["onset_hour"] = d["patient_id"].map(first_label + HORIZON_H)
    d = d[~(d["hour"] >= d["onset_hour"])].reset_index(drop=True)
    d["y"] = d["SepsisLabel"].astype(int)
    return d


def _vital(d: pd.DataFrame, v: str) -> dict:
    by = d["patient_id"]
    raw = d[v]
    last = raw.groupby(by).ffill()
    measured_at = d["hour"].where(raw.notna()).groupby(by).ffill()
    # this patient's usual = mean of their readings strictly before this hour
    total = raw.fillna(0).groupby(by).cumsum() - raw.fillna(0)
    count = raw.notna().astype(int).groupby(by).cumsum() - raw.notna().astype(int)
    usual = total / count.replace(0, np.nan)
    return {v: last,
            f"{v}_vs_usual": last - usual,
            f"{v}_change_6h": last - last.groupby(by).shift(6),
            f"{v}_mean_6h": last.groupby(by).rolling(6, min_periods=1).mean().reset_index(level=0, drop=True),
            f"{v}_hours_since": (d["hour"] - measured_at).fillna(99).clip(upper=99)}


def build(d: pd.DataFrame) -> pd.DataFrame:
    """Feature table, one row per row of d (same order)."""
    by = d["patient_id"]
    cols: dict = {}
    for v in VITALS:
        cols.update(_vital(d, v))
    cols["shock_index"] = cols["HR"] / cols["SBP"]
    cols["pulse_pressure"] = cols["SBP"] - cols["DBP"]
    for lab in LABS:
        cols[lab] = d[lab].groupby(by).ffill()
        cols[f"{lab}_measured"] = d[lab].notna().astype(int).groupby(by).cummax()
    cols["age"] = d["Age"]
    cols["male"] = d["Gender"]
    cols["icu_hours"] = d["ICULOS"]
    return pd.DataFrame(cols, index=d.index).astype("float32")


# ---- NEWS2 and qSOFA: the scores hospitals already use, computed from the same readings --------------------------------
def _points(x, uppers: list[float], pts: list[int]) -> np.ndarray:
    """Points for the first band whose upper edge x is at or under; pts[-1] is for x above every edge. Missing = 0."""
    v = np.asarray(x, dtype=float)
    out = np.select([v <= u for u in uppers], pts[:-1], default=pts[-1]).astype(float)
    out[np.isnan(v)] = 0.0
    return out


def news2_parts(f: pd.DataFrame) -> dict[str, np.ndarray]:
    """NEWS2 points per vital (RCP 2017, SpO2 scale 1). Consciousness and supplemental oxygen are not in the data."""
    return {"Resp": _points(f["Resp"], [8, 11, 20, 24], [3, 1, 0, 2, 3]),
            "O2Sat": _points(f["O2Sat"], [91, 93, 95], [3, 2, 1, 0]),
            "SBP": _points(f["SBP"], [90, 100, 110, 219], [3, 2, 1, 0, 3]),
            "HR": _points(f["HR"], [40, 50, 90, 110, 130], [3, 1, 0, 1, 2, 3]),
            "Temp": _points(f["Temp"], [35.0, 36.0, 38.0, 39.0], [3, 1, 0, 1, 2])}


def news2(f: pd.DataFrame) -> np.ndarray:
    return sum(news2_parts(f).values())


def qsofa(f: pd.DataFrame) -> np.ndarray:
    """qSOFA without altered mental state (not recorded): respiratory rate >= 22, systolic BP <= 100. Range 0-2."""
    return ((f["Resp"] >= 22).astype(int) + (f["SBP"] <= 100).astype(int)).to_numpy(dtype=float)
