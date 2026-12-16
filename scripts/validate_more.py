"""Two extra checks that answer the model's main limits honestly.

1. Honest early warning. The usual count ("warned within 12 h before sepsis") flatters any alarm, because a patient who
   is already sick on arrival counts as "warned 12 h early". Here we split septic patients into
   - already alerting in their first 3 ICU hours (sick on arrival: the alarm is not predicting anything), and
   - the rest, for whom we report how many were warned before diagnosis and the real hours of warning.
   Uses the cross-validated risks in data/oof_risk.parquet, so no patient is scored by a model that saw them.
2. External validation. PhysioNet 2019 comes from two hospitals (A: ids p0..., B: ids p1...). Train on one hospital
   only, test on the other one, which the model has never seen, and compare with NEWS2 there.

Writes reports/validation_more.json.   Run:  .venv/bin/python scripts/validate_more.py   (about 5 minutes on 4 cores)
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from sepsisward.data import features as F  # noqa: E402
from sepsisward.model import model as M    # noqa: E402
from train_model import POOL, SEED, WARD_FALSE_ALERTS, boot_ci, fit_one  # noqa: E402

EARLY_H = 3          # alerting within the first 3 ICU hours = sick on arrival


def honest_warning(t: pd.DataFrame, alert: np.ndarray) -> dict:
    t = t.assign(a=np.asarray(alert, bool))
    t["start"] = t["a"] & ~t.groupby("patient_id")["a"].shift(1, fill_value=False)
    septic = t[t["onset_hour"].notna() & (t["onset_hour"] >= M.MIN_ONSET_H)]
    on_arrival = septic.groupby("patient_id").apply(lambda x: bool(x.loc[x["hour"] < EARLY_H, "a"].any()))
    rest = septic[septic["patient_id"].isin(on_arrival[~on_arrival].index)]
    leads = []
    for _, x in rest.groupby("patient_id"):
        onset = x["onset_hour"].iloc[0]
        if not x.loc[x["hour"] >= onset - M.WARN_WINDOW_H, "a"].any():
            continue                                   # not alerting in the 12 h before diagnosis: missed
        # the alert that was on in those 12 h: when did that alert episode switch on?
        last_start = x.loc[x["start"] & (x["hour"] < onset), "hour"].max()
        leads.append(onset - last_start)
    leads = np.array(leads)
    n = rest["patient_id"].nunique()
    return {"septic_patients": int(len(on_arrival)),
            "alerting_on_arrival_share": float(on_arrival.mean()),
            "not_alerting_on_arrival": int(n),
            "of_those_warned": float(len(leads) / max(n, 1)),
            "of_those_warned_3h_or_more_before": float((leads >= 3).sum() / max(n, 1)),
            "median_hours_of_warning": float(np.median(leads)) if len(leads) else None,
            "false_alerts_per_patient_day": M.alert_stats(t, alert)["false_alerts_per_patient_day"]}


def honest_all() -> dict:
    oof = pd.read_parquet(ROOT / "data" / "oof_risk.parquet")
    r, news = oof["risk"].to_numpy(), oof["news2"].to_numpy()
    ward = M.line_for_false_alarm_rate(oof, r, WARD_FALSE_ALERTS)
    news_rate = M.alert_stats(oof, news >= 5)["false_alerts_per_patient_day"]
    matched = M.line_for_false_alarm_rate(oof, r, news_rate)
    return {"definition": f"Septic patients already alerting in their first {EARLY_H} ICU hours are set aside (sick on "
                          "arrival). For the rest: warned = alert on in the 12 h before diagnosis; hours of warning = "
                          "diagnosis hour minus the hour that alert switched on (no cap).",
            "Model, ward line (0.25 false alerts/day)": honest_warning(oof, r >= ward),
            "Model at NEWS2>=5's false-alarm rate": honest_warning(oof, r >= matched),
            "NEWS2 >= 5": honest_warning(oof, news >= 5),
            "NEWS2 >= 7": honest_warning(oof, news >= 7)}


def main() -> None:
    t0 = time.time()
    out = {"honest_warning": honest_all()}
    print(json.dumps(out["honest_warning"], indent=1), flush=True)
    path = ROOT / "reports" / "validation_more.json"
    if os.environ.get("ONLY_HONEST"):            # update just this part of an existing results file
        old = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps(old | out, indent=1))
        return

    d = F.load()
    pats = np.array(sorted(d["patient_id"].unique()))
    pool = set(np.random.RandomState(SEED).choice(pats, POOL, replace=False))
    d = d[~d["patient_id"].isin(pool)].reset_index(drop=True)
    X = F.build(d)
    hosp = np.where(d["patient_id"].astype(str).str[1] == "1", "B", "A")
    out["external"] = {}
    for train_h, test_h in [("A", "B"), ("B", "A")]:
        tr, te = hosp == train_h, hosp == test_h
        dtr, dte = d[tr].reset_index(drop=True), d[te].reset_index(drop=True)
        m = fit_one(dtr, X[tr].reset_index(drop=True))
        risk = m.predict(X[te].reset_index(drop=True))
        y, pid = dte["y"].to_numpy(), dte["patient_id"].to_numpy()
        news = F.news2(X[te].reset_index(drop=True))
        r = {"train_patients": int(dtr.patient_id.nunique()), "test_patients": int(dte.patient_id.nunique()),
             "model": {"roc_auc": float(roc_auc_score(y, risk)), "roc_auc_ci95": boot_ci(y, risk, pid, roc_auc_score),
                       "pr_auc": float(average_precision_score(y, risk)), "pr_auc_ci95": boot_ci(y, risk, pid, average_precision_score)},
             "news2": {"roc_auc": float(roc_auc_score(y, news)), "pr_auc": float(average_precision_score(y, news))},
             "positive_hour_share": float(y.mean())}
        out["external"][f"train {train_h} -> test {test_h}"] = r
        print(train_h, "->", test_h, json.dumps(r), f"({time.time()-t0:.0f}s)", flush=True)
    (ROOT / "reports" / "validation_more.json").write_text(json.dumps(out, indent=1))
    print("done", f"{time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
