"""Refresh the historical data shipped with the app in seed/.

    python build_seed.py

The app updates these records itself while running, so this is only needed to
make a new deployment start from newer data.
"""
from concurrent.futures import ThreadPoolExecutor

from services.datasets import DATASETS, SEED_DIR
from services.history import SeaSurfaceHistory

KEYS = ("sea_ice", "co2", "sea_level", "tide_stations")


def table(key):
    df = DATASETS[key]._load()
    df.to_parquet(SEED_DIR / f"{key}.parquet", index=False)
    return f"{key}: {len(df):,} rows"


def sst():
    history = SeaSurfaceHistory()
    from services.history import download_sst
    history.months, history.lat, history.lon, values = download_sst("1900-01-15")
    history.values = history.pack(values)
    history.save(SEED_DIR / "sst_history.npz")
    return f"sst_history: {len(history.months):,} months"


if __name__ == "__main__":
    SEED_DIR.mkdir(exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        for job in [pool.submit(sst), *(pool.submit(table, key) for key in KEYS)]:
            print(job.result())
