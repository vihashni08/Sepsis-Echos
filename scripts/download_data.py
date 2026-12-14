"""Download the PhysioNet/CinC Challenge 2019 sepsis training set and pack it into one table.

The data is open access (CC BY 4.0, DOI 10.13026/v64v-d857). Each ICU stay is one .psv file with one row per hour.
This script:
  1. lists every file on PhysioNet's public S3 mirror,
  2. downloads them into data/raw/ (files already there are skipped, so it can be re-run),
  3. packs every hourly row into data/sepsis_hourly.parquet with two extra columns: patient_id and hour.

Adapted from ECHOS v2 (scripts/dataprep/download_sepsis.py).

Run:  .venv/bin/python scripts/download_data.py
"""
from __future__ import annotations

import concurrent.futures as cf
import re
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

BUCKET = "https://physionet-open.s3.amazonaws.com"
PREFIX = "challenge-2019/1.0.0/training/"
DATA = Path(__file__).resolve().parents[1] / "data"
RAW = DATA / "raw"
PARQUET = DATA / "sepsis_hourly.parquet"


def list_files() -> list[str]:
    """Names of every .psv file in the training set (the S3 listing comes 1,000 names at a time)."""
    keys, token = [], None
    while True:
        url = f"{BUCKET}/?list-type=2&prefix={PREFIX}&max-keys=1000"
        if token:
            url += "&continuation-token=" + urllib.parse.quote(token)
        xml = urllib.request.urlopen(url, timeout=60).read().decode()
        keys += [k for k in re.findall(r"<Key>([^<]+)</Key>", xml) if k.endswith(".psv")]
        more = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", xml)
        if not more:
            return keys
        token = more.group(1)


def download(key: str) -> None:
    dest = RAW / key[len(PREFIX):]
    if dest.exists() and dest.stat().st_size > 0:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(4):
        try:
            data = urllib.request.urlopen(f"{BUCKET}/{key}", timeout=60).read()
            dest.write_bytes(data)
            return
        except OSError:
            if attempt == 3:
                raise


def pack() -> None:
    frames = []
    for f in sorted(RAW.glob("training_set*/*.psv")):
        df = pd.read_csv(f, sep="|")
        df.insert(0, "hour", range(len(df)))
        df.insert(0, "patient_id", f.stem)
        df["hospital"] = f.parent.name[-1]          # training_setA / training_setB = two different hospitals
        frames.append(df)
    pd.concat(frames, ignore_index=True).to_parquet(PARQUET, index=False)


def main() -> None:
    keys = list_files()
    print(f"{len(keys)} stays to download", flush=True)
    with cf.ThreadPoolExecutor(16) as pool:
        for i, _ in enumerate(pool.map(download, keys), 1):
            if i % 5000 == 0:
                print(f"  {i}/{len(keys)}", flush=True)
    pack()
    d = pd.read_parquet(PARQUET, columns=["patient_id", "SepsisLabel"])
    stays = d.groupby("patient_id")["SepsisLabel"].max()
    print(f"packed {len(d):,} hourly rows from {len(stays):,} stays; {stays.mean():.1%} develop sepsis -> {PARQUET}")


if __name__ == "__main__":
    main()
