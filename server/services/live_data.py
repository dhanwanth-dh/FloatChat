"""Rolling window of near-real-time ARGO profiles, kept fresh in the background.

Source: Argovis (University of Colorado), which mirrors the ARGO global data
centres. Floats surface about every 10 days and profiles normally reach the
public feed within a day, so "live" means "latest reported", not "this second".
"""
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from services.net import HEADERS
from services.regions import assign_basin

log = logging.getLogger("uvicorn.error")

SERVER_DIR = Path(__file__).resolve().parent.parent
ARGOVIS_URL = os.getenv("ARGOVIS_URL", "https://argovis-api.colorado.edu/argo")
WINDOW_DAYS = max(1, int(os.getenv("ARGO_WINDOW_DAYS", "10")))
REFRESH_MINUTES = max(5, int(os.getenv("ARGO_REFRESH_MINUTES", "30")))
CACHE_DIR = Path(os.getenv("DATA_DIR", SERVER_DIR / "data" / "live"))
ARCHIVE_FILE = SERVER_DIR / "seed" / "argo_archive.parquet"

PLACE_COLUMNS = ["profile", "platform", "time", "latitude", "longitude", "basin", "pressure"]
COLUMNS = [*PLACE_COLUMNS, "temperature", "salinity"]
CORE = {"temperature": "temperature", "salinity": "salinity"}  # our name -> Argovis name
GOOD_QC = (1, 2)  # ARGO flags: 1 = good, 2 = probably good
GOOD_POSITION_QC = (1, 2, 8)  # 8 = interpolated, used for floats under ice
# Keep one level per bin. Some floats report every 1-2 dbar and others every 50;
# without this the chatty floats would dominate every average.
DEPTH_BINS = np.concatenate([
    [-5], np.arange(5, 200, 10), np.arange(200, 500, 25),
    np.arange(500, 2000, 50), np.arange(2000, 7001, 100),
])


def empty_frame(values=CORE):
    frame = pd.DataFrame({c: pd.Series(dtype="float64") for c in [*PLACE_COLUMNS, *values]})
    frame["time"] = pd.to_datetime(frame["time"], utc=True)
    return frame


def thin_levels(df):
    df = df[df["pressure"] >= -5]  # impossible depths occasionally carry a "good" flag
    bins = np.digitize(df["pressure"], DEPTH_BINS)
    return df[~pd.DataFrame({"p": df["profile"], "b": bins}).duplicated().to_numpy()]


def parse_profiles(profiles, values=CORE, good=GOOD_QC):
    """Turn Argovis JSON profiles into one quality-controlled row per level."""
    wanted = {"pressure": "pressure", **values}
    frames = []
    for profile in profiles:
        if profile.get("geolocation_argoqc") not in GOOD_POSITION_QC or not profile.get("data"):
            continue
        levels = pd.DataFrame(dict(zip(profile["data_info"][0], profile["data"])))
        if not set(wanted.values()) <= set(levels.columns):
            continue
        for name in wanted.values():
            levels[name] = pd.to_numeric(levels[name], errors="coerce")
            if f"{name}_argoqc" in levels:
                levels.loc[~levels[f"{name}_argoqc"].isin(good), name] = np.nan
        levels = levels[list(wanted.values())].dropna().set_axis(list(wanted), axis=1)
        if levels.empty:
            continue
        lon, lat = profile["geolocation"]["coordinates"]
        levels["profile"] = profile["_id"]
        levels["platform"] = profile["_id"].split("_")[0]
        levels["time"] = profile["timestamp"]
        levels["latitude"], levels["longitude"] = lat, lon
        frames.append(levels)
    if not frames:
        return empty_frame(values)
    df = pd.concat(frames, ignore_index=True)
    df["time"] = pd.to_datetime(df["time"], utc=True, format="ISO8601")
    df["basin"] = assign_basin(df["latitude"], df["longitude"])
    return thin_levels(df)[[*PLACE_COLUMNS, *values]].reset_index(drop=True)


# Each download briefly needs tens of megabytes, so never parse more than two at once.
_downloads = threading.BoundedSemaphore(2)


def fetch_range(start, end, attempts=3, values=CORE, good=GOOD_QC, source=None):
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    params = {
        "startDate": start.strftime(fmt), "endDate": end.strftime(fmt),
        "data": ",".join(f"{name},{name}_argoqc" for name in ("pressure", *values.values())),
    }
    if source:
        params["source"] = source
    for attempt in range(attempts):
        try:
            with _downloads:
                response = requests.get(ARGOVIS_URL, params=params, headers=HEADERS, timeout=60)
                if response.status_code == 404:  # Argovis: no profiles in this range
                    return empty_frame(values)
                response.raise_for_status()
                return parse_profiles(response.json(), values, good)
        except (requests.RequestException, ValueError) as error:
            if attempt == attempts - 1:
                raise
            log.warning("ARGO fetch failed (%s), retrying", type(error).__name__)
            time.sleep(3 * (attempt + 1))


class ArgoStore:
    def __init__(self, cache_dir=CACHE_DIR, archive_file=ARCHIVE_FILE, fetch=fetch_range):
        self.cache_file = Path(cache_dir) / "argo_live.parquet"
        self.meta_file = Path(cache_dir) / "argo_live.json"
        self.archive_file = Path(archive_file)
        self._fetch = fetch
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._live = empty_frame()
        self._archive = None
        self._last_refresh = None
        self._last_error = None
        self._refreshing = False
        self._failed_days = set()

    # ---- lifecycle -------------------------------------------------------
    def start(self):
        self._load_cache()
        if self._live.empty and self.archive_file.exists():
            self._archive = pd.read_parquet(self.archive_file)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="argo-refresh", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception as error:  # the loop must survive anything
                self._last_error = type(error).__name__
                log.exception("ARGO refresh failed")
            # Retry sooner when the last attempt was incomplete.
            minutes = 2 if self._last_error else REFRESH_MINUTES
            self._stop.wait(minutes * 60)

    # ---- refresh ---------------------------------------------------------
    def refresh(self):
        """Fetch what is missing; always re-read recent days for late arrivals."""
        now = datetime.now(timezone.utc)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        with self._lock:
            have = set(self._live["time"].dt.floor("D")) if not self._live.empty else set()
        days = [today - timedelta(days=n) for n in range(WINDOW_DAYS + 1)]
        # A day read while it was still filling up needs re-reading, however long ago that was.
        settled = (self._last_refresh or now) - timedelta(days=3)
        wanted = [d for d in days if d >= settled or d in self._failed_days or pd.Timestamp(d) not in have]

        self._refreshing, failures, failed_days = True, [], set()
        pool = ThreadPoolExecutor(max_workers=2)
        try:
            jobs = {pool.submit(self._fetch, d, min(d + timedelta(days=1), now)): d for d in wanted}
            for job in as_completed(jobs):
                if self._stop.is_set():
                    return
                try:
                    self._merge(job.result(), now)
                except Exception as error:
                    failures.append(type(error).__name__)
                    failed_days.add(jobs[job])
                    log.warning("ARGO day %s failed: %s", jobs[job].date(), type(error).__name__)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
            self._refreshing = False
        self._failed_days = failed_days
        self._last_error = f"{len(failures)} of {len(wanted)} days failed ({failures[0]})" if failures else None
        if len(failures) < len(wanted):
            self._last_refresh = now
            self._save_cache()
        log.info("ARGO refresh: %s levels, %s failed days", len(self._live), len(failures))

    def _merge(self, new, now):
        if new.empty:
            return
        with self._lock:
            # A re-read profile replaces the earlier copy (it may be corrected).
            kept = self._live[~self._live["profile"].isin(new["profile"].unique())]
            merged = pd.concat([kept, new], ignore_index=True) if len(kept) else new
            cutoff = pd.Timestamp(now) - pd.Timedelta(days=WINDOW_DAYS)
            self._live = merged[merged["time"] >= cutoff].reset_index(drop=True)

    def _load_cache(self):
        try:
            meta = json.loads(self.meta_file.read_text(encoding="utf-8"))
            df = pd.read_parquet(self.cache_file)[COLUMNS]
        except (OSError, ValueError, KeyError):
            return
        cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=WINDOW_DAYS)
        df = df[df["time"] >= cutoff].reset_index(drop=True)
        if not df.empty:
            self._live = df
            self._last_refresh = datetime.fromisoformat(meta["last_refresh"])

    def _save_cache(self):
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            partial = self.cache_file.with_suffix(".tmp")
            self._live.to_parquet(partial)
            os.replace(partial, self.cache_file)
            self.meta_file.write_text(json.dumps({"last_refresh": self._last_refresh.isoformat()}), encoding="utf-8")
        except OSError as error:
            log.warning("Could not save ARGO cache: %s", error)

    # ---- reading ---------------------------------------------------------
    def snapshot(self):
        """Return (dataframe, status). Frames are replaced, never edited in place."""
        with self._lock:
            live = self._live
        now = datetime.now(timezone.utc)
        if not live.empty:
            age = (now - self._last_refresh).total_seconds() / 60 if self._last_refresh else None
            fresh = (age is None and self._refreshing) or (age is not None and age < 3 * REFRESH_MINUTES)
            df, state = live, "live" if fresh else "stale"
        elif self._archive is not None:
            df, state = self._archive, "archive"
        else:
            # Before the first attempt finishes there is no error yet.
            df, state = live, "unavailable" if self._last_error else "loading"
        return df, {
            "state": state,
            "source": "ARGO via Argovis" if state != "archive" else "ARGO historical archive",
            "window_days": WINDOW_DAYS,
            "refreshing": self._refreshing,
            "incomplete": state in ("live", "stale") and (self._last_refresh is None or bool(self._failed_days)),
            "last_refresh": self._last_refresh.isoformat() if self._last_refresh else None,
            "latest_profile": df["time"].max().isoformat() if not df.empty else None,
            "profiles": int(df["profile"].nunique()),
            "floats": int(df["platform"].nunique()),
            "measurements": len(df),
            "error": self._last_error,
        }


store = ArgoStore()
