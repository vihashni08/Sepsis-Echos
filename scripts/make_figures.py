"""Data for the Model performance page: ROC and precision-recall curves, calibration, the alert trade-off
(warned septic patients vs false alerts per patient-day, model vs NEWS2), and which measurements matter most overall
(mean absolute SHAP). All from the cross-validated (out-of-fold) risks, so no patient is scored by a model that saw them.

Run after train_model.py:  .venv/bin/python scripts/make_figures.py      writes reports/curves.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import precision_recall_curve, roc_curve

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sepsisward.data import features as F    # noqa: E402
from sepsisward.model import explain as E     # noqa: E402
from sepsisward.model import model as M       # noqa: E402


def thin(x, y, n=120):
    idx = np.unique(np.linspace(0, len(x) - 1, n).astype(int))
    return [[round(float(x[i]), 4), round(float(y[i]), 4)] for i in idx]


def main() -> None:
    o = pd.read_parquet(ROOT / "data" / "oof_risk.parquet")
    y, risk, news = o["y"].to_numpy(), o["risk"].to_numpy(), o["news2"].to_numpy()
    out = {}
    for name, s in [("model", risk), ("news2", news)]:
        fpr, tpr, _ = roc_curve(y, s)
        p, r, _ = precision_recall_curve(y, s)
        out[f"roc_{name}"] = thin(fpr, tpr)
        out[f"pr_{name}"] = thin(r[::-1], p[::-1])
    bins = pd.qcut(risk, 10, labels=False, duplicates="drop")
    out["calibration"] = [{"predicted": float(risk[bins == b].mean()), "observed": float(y[bins == b].mean()),
                           "n": int((bins == b).sum())} for b in np.unique(bins)]
    trade_model = []
    for q in np.quantile(risk[o["onset_hour"].isna()], [0.6, 0.7, 0.8, 0.85, 0.9, 0.93, 0.95, 0.97, 0.98, 0.99, 0.995]):
        s = M.alert_stats(o, risk >= q)
        trade_model.append({"line": float(q), "false_per_day": s["false_alerts_per_patient_day"], "warned": s["sensitivity"]})
    trade_news = []
    for k in range(3, 10):
        s = M.alert_stats(o, news >= k)
        trade_news.append({"threshold": k, "false_per_day": s["false_alerts_per_patient_day"], "warned": s["sensitivity"]})
    out["tradeoff_model"], out["tradeoff_news2"] = trade_model, trade_news

    # overall importance: mean |SHAP| per measurement on a sample of hours
    model = M.SepsisModel.load()
    d = F.load()
    d = d[~d["patient_id"].isin(set(pd.read_parquet(ROOT / "data" / "ward_pool.parquet")["patient_id"]))]
    sample = d[d["patient_id"].isin(np.random.RandomState(1).choice(d["patient_id"].unique(), 3000, replace=False))]
    X = F.build(sample.reset_index(drop=True))
    contrib, _ = model.contributions(X)
    groups = list(dict.fromkeys(E.group_of(f) for f in model.features))
    imp = {g: float(np.abs(contrib[:, [i for i, f in enumerate(model.features) if E.group_of(f) == g]].sum(axis=1)).mean())
           for g in groups}
    out["importance"] = [{"key": g, "label": E.label(g), "mean_abs_shap": v} for g, v in sorted(imp.items(), key=lambda t: -t[1])][:15]
    (ROOT / "reports" / "curves.json").write_text(json.dumps(out, indent=1))
    print("wrote reports/curves.json")


if __name__ == "__main__":
    main()
