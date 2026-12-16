"""The ward's patients: 300 real ICU stays the model never trained on (the "ward pool"), and which ones go in which bed."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from sepsisward.data import features as F

POOL = Path(__file__).resolve().parents[2] / "data" / "ward_pool.parquet"
COLUMNS = ["patient_id", "hour", "Age", "Gender", "ICULOS"] + F.VITALS + F.LABS


def load_pool(path: Path = POOL) -> pd.DataFrame:
    return pd.read_parquet(path)


def pick_patients(pool: pd.DataFrame, beds: int, seed: int = 7) -> list[str]:
    """Half the first beds get a patient who later develops sepsis (onset 18 to 96 hours in, so there is a story to
    watch); the rest get stays of 30 to 90 hours without sepsis. Bed 1, the bed a demo opens first, gets a septic
    patient. The first beds only get stays whose main vital signs are recorded in most hours, so the screens are not
    full of gaps. Everyone else in the pool follows as later admissions."""
    stays = pool.groupby("patient_id").agg(hours=("hour", "size"), onset=("onset_hour", "first"))
    recorded = pool[["HR", "O2Sat", "Resp", "SBP"]].notna().groupby(pool["patient_id"]).mean().min(axis=1)
    complete = recorded.reindex(stays.index).fillna(0) >= 0.7
    rng = np.random.RandomState(seed)
    septic = stays[stays.onset.between(18, 96) & complete].index.to_numpy()
    calm = stays[stays.onset.isna() & stays.hours.between(30, 90) & complete].index.to_numpy()
    n_septic = min(beds // 2, len(septic))
    sick = list(rng.choice(septic, n_septic, replace=False))
    others = sick[1:] + list(rng.choice(calm, beds - n_septic, replace=False))
    rng.shuffle(others)
    first = sick[:1] + others
    rest = [p for p in rng.permutation(stays.index.to_numpy()) if p not in set(first)]
    return first + rest
