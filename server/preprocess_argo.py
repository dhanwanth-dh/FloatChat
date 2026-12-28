"""Build the historical ARGO archive (2002-2025) from the IMOS export.

It answers questions about past years and stands in if live data has never been
downloaded. data/2.txt is not read: every row is also in 1.txt.

    python preprocess_argo.py
"""
import os
from pathlib import Path

import numpy as np
import pandas as pd

from services.live_data import ARCHIVE_FILE, COLUMNS, SERVER_DIR, thin_levels
from services.regions import assign_basin

INPUT_FILE = SERVER_DIR / "data" / "1.txt"
VALUES = {"pres_adjusted": "pressure", "temp_adjusted": "temperature", "psal_adjusted": "salinity"}
KEYS = ["platform_number", "cycle_number", "direction", "juld", "latitude", "longitude", "position_qc"]


def clean(raw):
    numeric = [*VALUES, *(f"{c}_qc" for c in VALUES), "latitude", "longitude", "position_qc",
               "platform_number", "cycle_number"]
    # The QC columns hold text such as "1" and " ", so convert before comparing.
    raw = raw.assign(**{c: pd.to_numeric(raw[c], errors="coerce") for c in numeric})
    good = raw["position_qc"].isin([1, 2, 8])
    for column in VALUES:
        good &= raw[f"{column}_qc"].isin([1, 2])
    df = raw[good].rename(columns=VALUES)
    df["time"] = pd.to_datetime(df["juld"], errors="coerce", utc=True, format="ISO8601")
    df = df.dropna(subset=["time", "latitude", "longitude", "platform_number", "cycle_number", *VALUES.values()])
    df["platform"] = df["platform_number"].astype("int64").astype(str)
    df["profile"] = (df["platform"] + "_" + df["cycle_number"].astype("int64").astype(str).str.zfill(3)
                     + np.where(df["direction"] == "D", "D", ""))
    df["basin"] = assign_basin(df["latitude"], df["longitude"])
    return thin_levels(df)[COLUMNS].reset_index(drop=True)


def main(input_file=INPUT_FILE, output_file=ARCHIVE_FILE):
    columns = KEYS + [c for v in VALUES for c in (v, f"{v}_qc")]
    raw = pd.read_csv(input_file, comment="#", usecols=columns, low_memory=False)
    df = clean(raw)
    if df.empty:
        raise SystemExit(f"No usable rows in {input_file}; nothing written.")
    output_file = Path(output_file)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    partial = output_file.with_suffix(".tmp")
    df.to_parquet(partial)
    os.replace(partial, output_file)
    print(f"Read {len(raw):,} rows, kept {len(df):,} from {df['profile'].nunique():,} profiles -> {output_file}")


if __name__ == "__main__":
    main()
