"""Train and evaluate the sepsis model, then save the final model and the ward's demo patients.

1. Hold out 300 random patients as the "ward pool": the final model never sees them, and the live ward replays them.
2. 5-fold cross-validation on the rest, split by patient (no patient is in both training and testing).
   In each fold: train on 80% of the training patients, calibrate on the other 20%, and set the alert line so the model
   gives no more false alerts than NEWS2 >= 5 (the hospital "urgent response" level) on those calibration patients.
3. Compare the model with NEWS2 and qSOFA on the held-out fold: PR-AUC, ROC-AUC (95% CIs by resampling patients), and
   patient-level early warning at the same false-alarm rate.
4. Train the final model the same way on all non-pool patients and save it to models/, with the ward's alert line set
   so false alerts stay at 0.25 per patient-day on the cross-validated risks.

Writes reports/model_results.json and models/sepsis.{ubj,json}, data/oof_risk.parquet, data/ward_patients.parquet.
Run:  .venv/bin/python scripts/train_model.py        (about 15 minutes on 4 cores)
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import GroupKFold

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sepsisward.data import features as F  # noqa: E402
from sepsisward.model import model as M    # noqa: E402

SEED = 42
QUICK = bool(os.environ.get("QUICK"))      # QUICK=1: a fast check run (fewer trees, smaller pool)
POOL = 100 if QUICK else 300
WARD_FALSE_ALERTS = 0.25


def split_cal(patients: np.ndarray, frac: float = 0.2) -> tuple[set, set]:
    rng = np.random.RandomState(SEED)
    p = np.array(sorted(set(patients)))
    cal = set(rng.choice(p, int(len(p) * frac), replace=False))
    return set(p) - cal, cal


def fit_one(d: pd.DataFrame, X: pd.DataFrame) -> M.SepsisModel:
    fit_p, cal_p = split_cal(d["patient_id"].to_numpy())
    fit_rows = d["patient_id"].isin(fit_p).to_numpy()
    cal_rows = ~fit_rows
    m = M.train(X[fit_rows], d["y"].to_numpy()[fit_rows], rounds=60 if QUICK else M.ROUNDS)
    M.calibrate(m, X[cal_rows], d["y"].to_numpy()[cal_rows])
    dc, Xc = d[cal_rows], X[cal_rows]
    news_rate = M.alert_stats(dc, F.news2(Xc) >= 5)["false_alerts_per_patient_day"]
    m.alert_line = M.line_for_false_alarm_rate(dc, m.predict(Xc), news_rate)
    m.meta["news2_false_alerts_per_day_on_cal"] = news_rate
    return m


def boot_ci(y, s, pid, fn, reps: int = 100) -> list[float]:
    """95% interval by resampling whole patients."""
    rng = np.random.RandomState(SEED)
    codes, uniq = pd.factorize(pid)
    rows_of = pd.Series(np.arange(len(y))).groupby(codes).apply(np.array).to_list()
    vals = []
    for _ in range(reps):
        pick = rng.randint(0, len(uniq), len(uniq))
        idx = np.concatenate([rows_of[i] for i in pick])
        if y[idx].sum() > 0:
            vals.append(fn(y[idx], s[idx]))
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]


def main() -> None:
    t0 = time.time()
    d = F.load()
    pats = np.array(sorted(d["patient_id"].unique()))
    pool = set(np.random.RandomState(SEED).choice(pats, POOL, replace=False))
    ward = d[d["patient_id"].isin(pool)].reset_index(drop=True)
    d = d[~d["patient_id"].isin(pool)].reset_index(drop=True)
    X = F.build(d)
    y = d["y"].to_numpy()
    print(f"{len(d):,} rows, {d.patient_id.nunique():,} patients, {y.mean():.2%} positive hours  ({time.time()-t0:.0f}s)", flush=True)

    risk = np.zeros(len(d))
    fold_of = np.zeros(len(d), dtype=int)
    alerts = {"model": np.zeros(len(d), bool)}
    for k, (tr, te) in enumerate(GroupKFold(5).split(X, y, d["patient_id"])):
        m = fit_one(d.iloc[tr].reset_index(drop=True), X.iloc[tr].reset_index(drop=True))
        risk[te] = m.predict(X.iloc[te])
        alerts["model"][te] = risk[te] >= m.alert_line
        fold_of[te] = k
        print(f"fold {k}: alert line {m.alert_line:.3f}  ({time.time()-t0:.0f}s)", flush=True)

    news, qs = F.news2(X), F.qsofa(X)
    pid = d["patient_id"].to_numpy()
    scores = {}
    for name, s in [("Model (vitals + labs)", risk), ("NEWS2", news), ("qSOFA", qs)]:
        scores[name] = {"pr_auc": float(average_precision_score(y, s)), "roc_auc": float(roc_auc_score(y, s)),
                        "pr_auc_ci95": boot_ci(y, s, pid, average_precision_score),
                        "roc_auc_ci95": boot_ci(y, s, pid, roc_auc_score)}
        print(name, {k: v for k, v in scores[name].items()}, flush=True)

    # The ward's alert line: the line that keeps false alerts to WARD_FALSE_ALERTS per patient-day on the out-of-fold
    # risks (about 1 false alert per patient every 4 days, 5x fewer than NEWS2 >= 5), so staff are not swamped.
    ward_line = M.line_for_false_alarm_rate(d, risk, WARD_FALSE_ALERTS)
    warning = {"Model at NEWS2's false-alarm rate": M.alert_stats(d, alerts["model"]),
               f"Model at {WARD_FALSE_ALERTS} false alerts/day (ward setting)": M.alert_stats(d, risk >= ward_line),
               "NEWS2 >= 5": M.alert_stats(d, news >= 5),
               "qSOFA >= 2": M.alert_stats(d, qs >= 2)}
    for k, v in warning.items():
        print(k, v, flush=True)

    final = fit_one(d, X)
    final.meta["line_matched_to_news2"] = final.alert_line
    final.alert_line = ward_line
    final.meta.update({"trained_on_patients": int(d.patient_id.nunique()), "horizon_h": F.HORIZON_H})
    final.save()
    pd.DataFrame({"patient_id": pid, "hour": d["hour"].to_numpy(), "fold": fold_of, "risk": risk,
                  "news2": news, "y": y, "onset_hour": d["onset_hour"].to_numpy()}).to_parquet(ROOT / "data" / "oof_risk.parquet")
    ward.to_parquet(ROOT / "data" / "ward_pool.parquet")

    out = {"task": "sepsis (Sepsis-3) diagnosed within the next 6 hours, hourly, ICU adults, PhysioNet/CinC 2019",
           "data": {"rows": int(len(d)), "patients": int(d.patient_id.nunique()),
                    "septic_patients": int(d.loc[d.onset_hour.notna(), "patient_id"].nunique()),
                    "positive_hour_share": float(y.mean()), "held_out_ward_pool": POOL},
           "protocol": "5-fold GroupKFold by patient; Platt calibration on 20% of training patients; ward alert line set at "
                       f"{WARD_FALSE_ALERTS} false alerts per patient-day; 95% CIs from 100 patient bootstraps",
           "scores": scores, "early_warning": warning, "ward_alert_line": ward_line,
           "minutes": round((time.time() - t0) / 60, 1)}
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "model_results.json").write_text(json.dumps(out, indent=1))
    print(f"done in {(time.time()-t0)/60:.1f} min")


if __name__ == "__main__":
    main()
