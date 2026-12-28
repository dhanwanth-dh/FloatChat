"""Long records: monthly sea surface temperature since 1900, and the ARGO archive."""
import logging
import os
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from services.datasets import ERDDAP, SEED_DIR
from services.live_data import CACHE_DIR
from services.net import get, parse_dods

log = logging.getLogger("uvicorn.error")
BASELINE = (1991, 2020)
ARCHIVE_SEED = SEED_DIR / "argo_archive.parquet"
_MISSING = np.iinfo("int16").min


def download_sst(start):
    """Monthly SST from `start` (YYYY-MM-DD) as (months since 1900, lat, lon, [time, lat, lon])."""
    url = f"{ERDDAP}/nceiErsstv5_LonPM180.dods?sst[({start}):1:(last)][0][0:2:88][0:2:179]"
    a = parse_dods(get(url, timeout=120).content)
    dates = pd.to_datetime(a["time"], unit="s")
    return ((dates.year - 1900) * 12 + dates.month - 1).to_numpy(), a["latitude"], a["longitude"], a["sst"][:, 0]


class SeaSurfaceHistory:
    """Global 4° samples of NOAA ERSST v5, stored as hundredths of a degree."""
    key, title = "sst_history", "Sea surface temperature history"
    provider, url = "NOAA ERSST v5", "https://www.ncei.noaa.gov/products/extended-reconstructed-sst"
    minutes, covers = 7 * 24 * 60, "Global, monthly since 1900, sampled every 4°"

    def __init__(self):
        self.next_run, self.months, self.error, self.fetched = 0.0, None, None, None

    def restore(self):
        for path in (CACHE_DIR / "sst_history.npz", SEED_DIR / "sst_history.npz"):
            try:
                with np.load(path) as f:
                    self.months, self.lat, self.lon, self.values = f["months"], f["lat"], f["lon"], f["values"]
                return
            except (OSError, ValueError, KeyError):
                continue

    @staticmethod
    def pack(sst):
        return np.where(np.isfinite(sst), np.round(np.nan_to_num(sst) * 100), _MISSING).astype("int16")

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name("partial.npz")
        np.savez_compressed(partial, months=self.months, lat=self.lat, lon=self.lon, values=self.values)
        os.replace(partial, path)

    def refresh(self):
        try:
            if self.months is None:
                start = "1900-01-15"
            else:  # the last two years are still being revised
                first = int(self.months[-1]) - 24
                start = f"{1900 + first // 12}-{first % 12 + 1:02d}-15"
            months, lat, lon, sst = download_sst(start)
            values = self.pack(sst)
            if self.months is not None:
                old = self.months < months[0]
                months = np.concatenate([self.months[old], months])
                values = np.concatenate([self.values[old], values])
        except Exception as error:
            self.error, self.next_run = type(error).__name__, time.monotonic() + 3600
            log.warning("SST history failed: %s", self.error)
            return False
        # Assign values before months so a concurrent reader never sees months without values.
        self.lat, self.lon, self.values, self.months = lat, lon, values, months
        self.error, self.fetched = None, datetime.now(timezone.utc)
        self.next_run = time.monotonic() + self.minutes * 60
        try:
            self.save(CACHE_DIR / "sst_history.npz")
        except OSError as error:
            log.warning("Could not cache SST history: %s", error)
        return True

    def yearly(self, regions=()):
        """Area-weighted yearly table: year, mean, anomaly, months. None if the area has no cells.

        Anomalies are taken month by month, so an unfinished year is still comparable.
        """
        months, packed = self.months, self.values
        if months is None:
            return None
        count = min(len(months), len(packed))
        months, packed = months[:count], packed[:count]
        lat, lon = (g.ravel() for g in np.meshgrid(self.lat, self.lon, indexing="ij"))
        mask = np.zeros(lat.size, bool) if regions else np.ones(lat.size, bool)
        for region in regions:
            mask |= region.contains(lat, lon)
        cells = packed.reshape(count, -1)[:, mask]
        valid = (cells != _MISSING).all(axis=0)
        if not valid.any():
            return None
        weights = np.cos(np.radians(lat[mask][valid]))
        series = pd.DataFrame({"year": 1900 + months // 12, "month": months % 12,
                               "sst": (cells[:, valid] / 100.0) @ weights / weights.sum()})
        base = series[series["year"].between(*BASELINE)].groupby("month")["sst"].mean()
        series["anomaly"] = series["sst"] - series["month"].map(base)
        table = series.groupby("year").agg(anomaly=("anomaly", "mean"), months=("month", "size"))
        table["mean"] = base.mean() + table["anomaly"]
        return table.reset_index()

    def info(self):
        last = None if self.months is None else int(self.months[-1])
        return {"key": self.key, "title": self.title, "provider": self.provider, "url": self.url, "covers": self.covers,
                "state": ("ready" if self.fetched else "bundled copy") if last is not None else "unavailable" if self.error else "loading",
                "as_of": f"{1900 + last // 12}-{last % 12 + 1:02d}-15T00:00:00+00:00" if last is not None else None}


def trend_per_decade(years, values):
    return float(np.polyfit(np.asarray(years, float), np.asarray(values, float), 1)[0] * 10)


class Archive:
    """Quality-controlled profiles from the project's own ARGO export (2002-2025)."""

    def __init__(self, path=ARCHIVE_SEED):
        self.path, self._df = path, None

    def frame(self):
        if self._df is None and self.path.exists():
            self._df = pd.read_parquet(self.path)
        return self._df


sst_history = SeaSurfaceHistory()
archive = Archive()
