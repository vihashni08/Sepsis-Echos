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
    watch); the rest get stays of 30 to 90 hours without sepsis. Everyone else in the pool follows as later admissions."""
    stays = pool.groupby("patient_id").agg(hours=("hour", "size"), onset=("onset_hour", "first"))
    rng = np.random.RandomState(seed)
    septic = stays[stays.onset.between(18, 96)].index.to_numpy()
    calm = stays[stays.onset.isna() & stays.hours.between(30, 90)].index.to_numpy()
    n_septic = min(beds // 2, len(septic))
    first = list(rng.choice(septic, n_septic, replace=False)) + list(rng.choice(calm, beds - n_septic, replace=False))
    rng.shuffle(first)
    rest = [p for p in rng.permutation(stays.index.to_numpy()) if p not in set(first)]
    return first + rest
