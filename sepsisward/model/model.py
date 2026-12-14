"""The sepsis early-warning model: XGBoost on the hourly features, then calibrated so its output is a real probability.

Why calibrate? XGBoost's raw score ranks patients well but is not a trustworthy percentage. We fit
    risk = sigmoid(a * raw_score + b)
on patients the trees never saw (Platt scaling). Because this is a straight-line change of the raw score, the SHAP values
of the trees, multiplied by a, still add up exactly to the calibrated risk's log-odds. So the explanation and the shown
risk are always the same number.

Adapted from ECHOS v2 (echos/sepsis/model.py).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.linear_model import LogisticRegression

PARAMS = dict(objective="binary:logistic", eval_metric="aucpr", tree_method="hist", max_depth=5, eta=0.05,
              subsample=0.8, colsample_bytree=0.8, min_child_weight=5, nthread=4, seed=42)
ROUNDS = 400
MODEL_DIR = Path(__file__).resolve().parents[2] / "models"


@dataclass
class SepsisModel:
    features: list[str]
    booster: xgb.Booster
    a: float = 1.0                  # calibration slope
    b: float = 0.0                  # calibration intercept
    alert_line: float = 0.5         # alert when risk >= alert_line
    meta: dict = field(default_factory=dict)

    def raw_score(self, X: pd.DataFrame) -> np.ndarray:
        return self.booster.predict(xgb.DMatrix(X[self.features]), output_margin=True)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        """Calibrated probability of sepsis within 6 hours, one per row."""
        return 1.0 / (1.0 + np.exp(-(self.a * self.raw_score(X) + self.b)))

    def contributions(self, X: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        """Exact TreeSHAP: (per-feature contributions [rows, features], base value [rows]), in calibrated log-odds.
        For each row, base + sum of contributions = log-odds of the risk shown."""
        c = self.booster.predict(xgb.DMatrix(X[self.features]), pred_contribs=True)
        return self.a * c[:, :-1], self.a * c[:, -1] + self.b

    def save(self, name: str = "sepsis") -> Path:
        MODEL_DIR.mkdir(exist_ok=True)
        self.booster.save_model(MODEL_DIR / f"{name}.ubj")
        (MODEL_DIR / f"{name}.json").write_text(json.dumps(
            {"features": self.features, "a": self.a, "b": self.b, "alert_line": self.alert_line, "meta": self.meta}, indent=1))
        return MODEL_DIR / f"{name}.json"

    @classmethod
    def load(cls, name: str = "sepsis") -> "SepsisModel":
        info = json.loads((MODEL_DIR / f"{name}.json").read_text())
        booster = xgb.Booster()
        booster.load_model(MODEL_DIR / f"{name}.ubj")
        booster.set_param({"nthread": 2})
        return cls(features=info["features"], booster=booster, a=info["a"], b=info["b"],
                   alert_line=info["alert_line"], meta=info["meta"])


def train(X: pd.DataFrame, y: np.ndarray, rounds: int = ROUNDS) -> SepsisModel:
    booster = xgb.train(PARAMS, xgb.DMatrix(X, label=y), num_boost_round=rounds)
    return SepsisModel(features=list(X.columns), booster=booster)


def calibrate(m: SepsisModel, X: pd.DataFrame, y: np.ndarray) -> SepsisModel:
    lr = LogisticRegression(C=1e6, max_iter=1000).fit(m.raw_score(X).reshape(-1, 1), y)
    m.a, m.b = float(lr.coef_[0, 0]), float(lr.intercept_[0])
    return m


# ---- patient-level alert statistics ---------------------------------------------------------------------------------------
WARN_WINDOW_H = 12      # an alert in the 12 h before onset counts as an early warning
MIN_ONSET_H = 12        # stays that turn septic before hour 12 have too little history to warn on; left out


def alert_stats(d: pd.DataFrame, alert: np.ndarray) -> dict:
    """How an alert rule does per patient. d needs patient_id, hour, onset_hour; alert is True/False per row.
    Returns: share of septic patients warned in the 12 h before onset, median hours of warning, and false alerts
    (each new switch-on of the alert) per patient-day among patients who never became septic."""
    t = pd.DataFrame({"pid": d["patient_id"].to_numpy(), "hour": d["hour"].to_numpy(),
                      "onset": d["onset_hour"].to_numpy(), "a": np.asarray(alert, dtype=bool)})
    t["new_alert"] = t["a"] & ~t.groupby("pid")["a"].shift(1, fill_value=False)
    septic = t[t["onset"].notna() & (t["onset"] >= MIN_ONSET_H)]
    in_window = septic[(septic["hour"] >= septic["onset"] - WARN_WINDOW_H) & septic["a"]]
    first = in_window.groupby("pid").agg(first=("hour", "min"), onset=("onset", "first"))
    lead = (first["onset"] - first["first"])
    clean = t[t["onset"].isna()]
    n_septic = septic["pid"].nunique()
    return {"septic_patients": int(n_septic), "warned": int(len(first)),
            "sensitivity": len(first) / max(n_septic, 1),
            "median_warning_hours": float(lead.median()) if len(lead) else None,
            "false_alerts_per_patient_day": float(clean["new_alert"].sum() / max(len(clean) / 24.0, 1e-9))}


def line_for_false_alarm_rate(d: pd.DataFrame, risk: np.ndarray, target_per_day: float) -> float:
    """Lowest alert line whose false alerts per patient-day stay at or under the target."""
    clean = d["onset_hour"].isna().to_numpy()
    for q in np.unique(np.quantile(risk[clean], np.linspace(0.5, 0.9995, 120))):
        if alert_stats(d, risk >= q)["false_alerts_per_patient_day"] <= target_per_day:
            return float(q)
    return float(np.quantile(risk[clean], 0.9995))
