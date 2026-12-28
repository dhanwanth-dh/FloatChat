"""Datasets refreshed in the background, each held as one DataFrame.

Order of preference: fresh download, then the disk cache, then the seed file
shipped with the app (for historical records).
"""
import io
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from services.live_data import CACHE_DIR, SERVER_DIR, fetch_range
from services.net import get, parse_dods
from services.regions import assign_basin

log = logging.getLogger("uvicorn.error")
SEED_DIR = SERVER_DIR / "seed"
ERDDAP = "https://coastwatch.pfeg.noaa.gov/erddap/griddap"
COASTWATCH = "https://coastwatch.noaa.gov/erddap/griddap"


# ---- loaders -------------------------------------------------------------
def parse_buoys(text):
    columns = ["station", "latitude", "longitude", "year", "month", "day", "hour", "minute", "wind_direction",
               "wind_speed", "gust", "wave_height", "wave_period", "average_period", "wave_direction",
               "air_pressure", "pressure_change", "air_temperature", "water_temperature", "dew_point", "visibility", "tide"]
    df = pd.read_csv(io.StringIO(text), sep=r"\s+", skiprows=2, names=columns, na_values="MM", dtype={"station": str})
    df["time"] = pd.to_datetime(df[["year", "month", "day", "hour", "minute"]], utc=True)
    df = df[df["time"] > df["time"].max() - pd.Timedelta(hours=6)]
    keep = ["station", "time", "latitude", "longitude", "wind_speed", "gust", "wave_height", "wave_period",
            "air_pressure", "air_temperature", "water_temperature"]
    return df[keep].reset_index(drop=True)


def load_buoys():
    return parse_buoys(get("https://www.ndbc.noaa.gov/data/latest_obs/latest_obs.txt").text)


def grid_frame(arrays, names, fill):
    """Flatten a [time][lat][lon] grid into rows, dropping cells without data."""
    lat, lon = np.meshgrid(arrays["latitude"], arrays["longitude"], indexing="ij")
    df = pd.DataFrame({"latitude": lat.ravel(), "longitude": lon.ravel(),
                       **{new: arrays[old][0].ravel() for old, new in names.items()}})
    values = df[list(names.values())]
    df[list(names.values())] = values.where((values - fill).abs() > 1e-3)
    df = df.dropna(subset=list(names.values())).astype("float32")
    df["time"] = pd.Timestamp(arrays["time"][0], unit="s", tz="UTC")
    return df.reset_index(drop=True)


def _grid(server, dataset, names, stride, fill):
    """Latest day of a grid. `fill` is the number the product uses for "no data"."""
    step = f"[(last)][0:{stride}:last][0:{stride}:last]"
    query = ",".join(f"{name}{step}" for name in names)
    return grid_frame(parse_dods(get(f"{server}/{dataset}.dods?{query}", timeout=90).content), names, fill)


def away_from_gaps(df):
    """Drop cells touching land, ice or missing data, where satellite sea height gives false currents."""
    row = np.round(df["latitude"] + 90).astype(int).to_numpy() + 1
    column = np.round(df["longitude"] + 180).astype(int).to_numpy() % 360
    known = np.zeros((184, 360), bool)
    known[row, column] = True
    inside = known.copy()
    for shift in (-1, 1):
        inside &= np.roll(known, shift, axis=0) & np.roll(known, shift, axis=1)
    return df[inside[row, column]].reset_index(drop=True)


def load_currents():
    df = _grid(COASTWATCH, "noaacwBLENDEDNRTcurrentsDaily", {"u_current": "east", "v_current": "north"}, 4, -214748.3648)
    df["speed"] = np.hypot(df["east"], df["north"])
    df = away_from_gaps(df)
    return df[df["speed"] <= 3].reset_index(drop=True)  # faster than any real large-scale current


def load_sea_height():
    return _grid(COASTWATCH, "noaacwBLENDEDsshDaily", {"sla": "height"}, 4, -3.2767)


def load_reef():
    return _grid(ERDDAP, "NOAA_DHW", {"CRW_DHW": "heat_stress", "CRW_SST": "temperature", "CRW_SSTANOMALY": "anomaly"}, 20, -327.68)


def parse_sea_ice(text, hemisphere):
    rows = [line.split(",", 4)[:4] for line in text.splitlines()[2:] if line.strip()]
    df = pd.DataFrame(rows, columns=["year", "month", "day", "extent"]).astype(float)
    df["time"] = pd.to_datetime(df[["year", "month", "day"]], utc=True)
    df["hemisphere"] = hemisphere
    return df.loc[df["extent"] > 0, ["time", "hemisphere", "extent"]]


def load_sea_ice():
    url = "https://noaadata.apps.nsidc.org/NOAA/G02135/{0}/daily/data/{1}_seaice_extent_daily_v4.0.csv"
    return pd.concat([parse_sea_ice(get(url.format(name, name[0].upper()), timeout=60).text, name)
                      for name in ("north", "south")], ignore_index=True)


def load_co2():
    text = get("https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_mm_mlo.csv").text
    df = pd.read_csv(io.StringIO(text), comment="#")
    return pd.DataFrame({"time": pd.to_datetime(df[["year", "month"]].assign(day=15), utc=True), "co2": df["average"]})


def parse_sea_level(text):
    df = pd.read_csv(io.StringIO(text), comment="#")
    return pd.DataFrame({"year": df.iloc[:, 0].astype(float), "level": df.iloc[:, 1:].mean(axis=1)}).dropna()


def load_sea_level():
    return parse_sea_level(get("https://www.star.nesdis.noaa.gov/socd/lsa/SeaLevelRise/slr/slr_sla_gbl_free_ref_90.csv").text)


def load_tide_stations():
    stations = get("https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json", {"type": "waterlevels"}).json()["stations"]
    return pd.DataFrame([{"id": s["id"], "name": s["name"], "state": s["state"], "latitude": s["lat"], "longitude": s["lng"]}
                         for s in stations if s.get("tidal")])


# Argovis name, and flags to accept. 5 and 8 are values the data centres adjusted or interpolated.
BGC = {"oxygen": "doxy", "chlorophyll": "chla", "nitrate": "nitrate", "ph": "ph_in_situ_total"}
BGC_DAYS = 10


def load_bgc(variable):
    now = datetime.now(timezone.utc)
    half = timedelta(days=BGC_DAYS / 2)
    frames = [fetch_range(start, start + half, values={variable: BGC[variable]}, good=(1, 2, 5, 8), source="argo_bgc")
              for start in (now - half, now - 2 * half)]
    return pd.concat([f for f in frames if not f.empty] or frames[:1], ignore_index=True).drop_duplicates(["profile", "pressure"])


# ---- registry ------------------------------------------------------------
class Dataset:
    def __init__(self, key, title, provider, url, minutes, load, covers, max_age_hours=None):
        self.key, self.title, self.provider, self.url = key, title, provider, url
        self.minutes, self._load, self.covers, self.max_age_hours = minutes, load, covers, max_age_hours
        self.df = None
        self.fetched = None  # when a download last succeeded; None while using the seed
        self.error = None
        self.next_run = 0.0

    @property
    def cache_file(self):
        return CACHE_DIR / f"{self.key}.parquet"

    def restore(self):
        meta = self.cache_file.with_suffix(".json")
        try:
            df = pd.read_parquet(self.cache_file)
            fetched = datetime.fromisoformat(json.loads(meta.read_text(encoding="utf-8"))["fetched"])
            self.df, self.fetched = df, fetched
            age = (datetime.now(timezone.utc) - fetched).total_seconds()
            self.next_run = time.monotonic() + max(0, self.minutes * 60 - age)
            return
        except (OSError, ValueError, KeyError):
            pass
        seed = SEED_DIR / f"{self.key}.parquet"
        if seed.exists():
            self.df = pd.read_parquet(seed)

    def refresh(self):
        try:
            df = self._load()
            if df.empty:
                raise ValueError("empty download")
        except Exception as error:
            self.error = type(error).__name__
            self.next_run = time.monotonic() + min(self.minutes, 10) * 60
            log.warning("Dataset %s failed: %s", self.key, self.error)
            return False
        self.df, self.fetched, self.error = df, datetime.now(timezone.utc), None
        self.next_run = time.monotonic() + self.minutes * 60
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            partial = self.cache_file.with_suffix(".tmp")
            df.to_parquet(partial)
            os.replace(partial, self.cache_file)
            self.cache_file.with_suffix(".json").write_text(json.dumps({"fetched": self.fetched.isoformat()}), encoding="utf-8")
        except OSError as error:
            log.warning("Could not cache %s: %s", self.key, error)
        return True

    def frame(self):
        """The data, or None if there is none or it is too old to call current."""
        if self.df is None or (self.max_age_hours and "time" in self.df and
                               pd.Timestamp.now(tz="UTC") - self.df["time"].max() > pd.Timedelta(hours=self.max_age_hours)):
            return None
        return self.df

    def info(self):
        df, as_of = self.df, None
        if df is not None and "time" in df:
            as_of = df["time"].max().isoformat()
        elif df is not None and "year" in df:
            as_of = str(int(df["year"].max()))
        if self.frame() is not None:
            state = "ready" if self.fetched else "bundled copy"
        else:
            state = "unavailable" if self.error else "out of date" if df is not None else "loading"
        return {"key": self.key, "title": self.title, "provider": self.provider, "url": self.url,
                "covers": self.covers, "state": state, "as_of": as_of}


DAY = 24 * 60
_ARGO = "https://argovis.colorado.edu"
DATASETS = {d.key: d for d in [
    Dataset("buoys", "Waves, wind and weather at sea", "NOAA National Data Buoy Center", "https://www.ndbc.noaa.gov",
            10, load_buoys, "Hourly or better, mostly around North America", max_age_hours=6),
    Dataset("currents", "Surface currents", "NOAA CoastWatch", "https://coastwatch.noaa.gov",
            6 * 60, load_currents, "Global, daily from satellites, sampled every 1°", max_age_hours=14 * 24),
    Dataset("sea_height", "Sea height compared with normal", "NOAA CoastWatch", "https://coastwatch.noaa.gov",
            6 * 60, load_sea_height, "Global, daily from satellites, sampled every 1°", max_age_hours=14 * 24),
    Dataset("reef", "Satellite sea temperature and coral heat stress", "NOAA Coral Reef Watch", "https://coralreefwatch.noaa.gov",
            6 * 60, load_reef, "Global, daily, sampled every 1°", max_age_hours=14 * 24),
    Dataset("sea_ice", "Sea ice extent", "NOAA/NSIDC Sea Ice Index", "https://nsidc.org/data/g02135",
            12 * 60, load_sea_ice, "Arctic and Antarctic, daily since 1978"),
    Dataset("co2", "Atmospheric CO₂ at Mauna Loa", "NOAA Global Monitoring Laboratory", "https://gml.noaa.gov/ccgg/trends/",
            DAY, load_co2, "Monthly since 1958"),
    Dataset("sea_level", "Global mean sea level", "NOAA Laboratory for Satellite Altimetry",
            "https://www.star.nesdis.noaa.gov/socd/lsa/SeaLevelRise/", 7 * DAY, load_sea_level, "Satellite record since 1992"),
    Dataset("tide_stations", "Tide stations", "NOAA CO-OPS", "https://tidesandcurrents.noaa.gov",
            7 * DAY, load_tide_stations, "US coasts and territories"),
    *[Dataset(name, f"ARGO {label}", "ARGO via Argovis", _ARGO, 6 * 60, lambda name=name: load_bgc(name),
              f"Latest {BGC_DAYS} days, from the few hundred floats with this sensor", max_age_hours=15 * 24)
      for name, label in (("oxygen", "oxygen"), ("chlorophyll", "chlorophyll"), ("nitrate", "nitrate"), ("ph", "pH"))],
]}


class Refresher:
    def __init__(self, tasks):
        self._tasks, self._stop, self._running = tasks, threading.Event(), set()

    def start(self):
        for task in self._tasks:
            task.restore()
        self._stop.clear()
        threading.Thread(target=self._run, name="datasets", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self):
        # Two at a time keeps memory low enough for small servers.
        pool = ThreadPoolExecutor(2, thread_name_prefix="dataset")
        while not self._stop.is_set():
            for task in self._tasks:
                if task.key not in self._running and time.monotonic() >= task.next_run:
                    self._running.add(task.key)
                    pool.submit(self._one, task)
            self._stop.wait(5)
        pool.shutdown(wait=False, cancel_futures=True)

    def _one(self, task):
        try:
            if not self._stop.is_set():
                task.refresh()
        except Exception:
            log.exception("Dataset %s crashed", task.key)
            task.next_run = time.monotonic() + 600
        finally:
            self._running.discard(task.key)
