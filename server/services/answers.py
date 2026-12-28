"""One answer per dataset. Each takes a Query and returns the JSON the client draws."""
import logging
import re
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from services import visualizer as charts
from services.analysis import area_mean, num, position
from services.datasets import DATASETS
from services.history import BASELINE, archive, sst_history, trend_per_decade
from services.net import cache, get
from services.query_engine import in_regions
from services.regions import region_wkt

log = logging.getLogger("uvicorn.error")
BLUE, GREY, RED, GREEN = "#2563eb", "#9ca3af", "#dc2626", "#15803d"
COMPASS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]


def result(summary, sources=(), tiles=(), figures=(), kind="data", **extra):
    return {"query_type": kind, "summary": summary, "sources": list(sources),
            "tiles": [{"label": k, "value": v} for k, v in tiles], "charts": [f for f in figures if f], **extra}


def source(key):
    dataset = sst_history if key == "sst_history" else DATASETS[key]
    return {k: v for k, v in dataset.info().items() if k in ("title", "provider", "url", "as_of")}


def missing(key):
    info = DATASETS[key].info()
    if info["state"] == "loading":
        return result(f"{info['title']}: still downloading. Please try again in a minute.", kind="info")
    return result(f"I can't get current data for this right now ({info['provider']}). The server keeps retrying; please try again later.", kind="info")


def place(query, default="Global ocean"):
    name = " and ".join(r.name for r in query.regions) or default
    return name[0].upper() + name[1:]


def day(time):
    return f"{time:%d %b %Y}"


def _spread(df, column, count=5, apart=5):
    """The largest values, at places at least `apart` degrees from each other."""
    chosen = []
    for row in df.nlargest(400, column).itertuples():
        if all(abs(row.latitude - c.latitude) + abs(row.longitude - c.longitude) > apart for c in chosen):
            chosen.append(row)
        if len(chosen) == count:
            break
    return chosen


# ---- live ----------------------------------------------------------------
def waves_and_wind(query):
    df = DATASETS["buoys"].frame()
    if df is None:
        return missing("buoys")
    focus = "wind_speed" if query.intent == "wind" else "wave_height"
    here = in_regions(df, query.regions)
    rows = here.dropna(subset=[focus])
    what = "wind" if focus == "wind_speed" else "wave height"
    if rows.empty:
        return result(f"No buoy or coastal station in {place(query)} has reported {what} in the last few hours. "
                      "This network is densest around North America.", [source("buoys")], kind="info")
    show = (lambda v: f"{v:.1f} m/s ({v * 3.6:.0f} km/h)") if focus == "wind_speed" else (lambda v: f"{v:.1f} m")
    top = "\n".join(f"- {show(getattr(r, focus))} at station {r.station} ({position(r.latitude, r.longitude)}), {r.time:%d %b %H:%M} UTC"
                    for r in rows.nlargest(5, focus).itertuples())
    others = [(name, col, unit) for name, col, unit in (
        ("Average wave height", "wave_height", "m"), ("Average wind", "wind_speed", "m/s"),
        ("Average air temperature", "air_temperature", "°C"), ("Average water temperature", "water_temperature", "°C")) if here[col].notna().any()]
    figure = None
    if query.wants_charts:
        figure = charts.points_map(f"Latest {what} by station", rows["latitude"], rows["longitude"], rows[focus],
                                   [f"Station {r.station}<br>{show(getattr(r, focus))}<br>{r.time:%d %b %H:%M} UTC" for r in rows.itertuples()],
                                   "Turbo", "m/s" if focus == "wind_speed" else "m")
    return result(f"**{place(query, 'All reporting stations')}: {what}**\n\nAverage **{show(rows[focus].mean())}** across {len(rows)} stations.\n\n"
                  f"**Highest now**\n{top}\n\nStations are mostly near North America, so the average is not a global one.",
                  [source("buoys")], [(n, f"{here[c].mean():.1f} {u}") for n, c, u in others], [figure])


def currents(query):
    df = DATASETS["currents"].frame()
    if df is None:
        return missing("currents")
    # This speed is worked out from sea-surface slope, which breaks down near the equator.
    rows = in_regions(df[df["latitude"].abs() >= 5], query.regions)
    if rows.empty:
        return result(f"The satellite current map has no usable cells for {place(query)}. It does not cover small seas or the area "
                      "within 5° of the equator.", [source("currents")], kind="info")
    speed = area_mean(rows, "speed")
    east, north = area_mean(rows, "east"), area_mean(rows, "north")
    spots = "\n".join(f"- {r.speed:.2f} m/s ({r.speed * 3.6:.1f} km/h) at {position(r.latitude, r.longitude)}" for r in _spread(rows, "speed"))
    text = f"**{place(query)}: surface currents**\n\nAverage speed **{speed:.2f} m/s** ({speed * 3.6:.1f} km/h)."
    if query.regions and np.hypot(east, north) > 0.25 * speed:
        text += f" The overall flow is towards the {COMPASS[round(np.degrees(np.arctan2(east, north)) / 45) % 8]}."
    text += f"\n\n**Fastest spots**\n{spots}\n\nCalculated from satellite sea height for {day(rows['time'].iloc[0])}. It leaves out wind-driven and tidal flow, and waters close to the coast."
    figure = None
    if query.wants_charts:
        figure = charts.points_map("Surface current speed", rows["latitude"], rows["longitude"], rows["speed"].clip(upper=1.5),
                                   [f"{s:.2f} m/s" for s in rows["speed"]], "Turbo", "m/s")
    return result(text, [source("currents")], [("Average speed", f"{speed:.2f} m/s"), ("Fastest", f"{rows['speed'].max():.2f} m/s")], [figure])


def heatwave(query):
    df = DATASETS["reef"].frame()
    if df is None:
        return missing("reef")
    rows = in_regions(df[df["temperature"] > -1], query.regions)  # colder cells are under ice
    if rows.empty:
        return result(f"The satellite map has no cells for {place(query)}.", [source("reef")], kind="info")
    anomaly = area_mean(rows, "anomaly")
    hot = np.average(rows["anomaly"] >= 1, weights=np.cos(np.radians(rows["latitude"]))) * 100
    spots = "\n".join(f"- {r.anomaly:+.1f} °C at {position(r.latitude, r.longitude)} (water {r.temperature:.1f} °C)" for r in _spread(rows, "anomaly"))
    figure = None
    if query.wants_charts:
        figure = charts.points_map("Difference from normal temperature", rows["latitude"], rows["longitude"], rows["anomaly"].clip(-4, 4),
                                   [f"{a:+.1f} °C<br>Water {t:.1f} °C" for a, t in zip(rows["anomaly"], rows["temperature"])], "RdBu_r", "°C", 0)
    return result(f"**{place(query)}: sea temperature compared with normal**\n\nThe surface is **{abs(anomaly):.2f} °C {'warmer' if anomaly >= 0 else 'cooler'}** "
                  f"than the long-term average for this date, and {hot:.0f}% of it is at least 1 °C warmer than normal.\n\n**Most unusual warmth**\n{spots}\n\n"
                  f"Satellite data for {day(rows['time'].iloc[0])}. One day can't confirm a marine heatwave, which means at least five very warm days in a row.",
                  [source("reef")], [("Average temperature", f"{area_mean(rows, 'temperature'):.1f} °C"), ("Difference from normal", f"{anomaly:+.2f} °C")], [figure])


def coral(query):
    df = DATASETS["reef"].frame()
    if df is None:
        return missing("reef")
    rows = in_regions(df[df["latitude"].abs() <= 32], query.regions)
    if rows.empty:
        return result(f"{place(query)} is outside the warm waters (32°S to 32°N) where reef-building corals live.", [source("reef")], kind="info")
    weights = np.cos(np.radians(rows["latitude"]))
    share = lambda limit: np.average(rows["heat_stress"] >= limit, weights=weights) * 100
    stressed = rows[rows["heat_stress"] >= 4]
    text = (f"**{place(query, 'Tropical and subtropical waters')}: coral heat stress**\n\n"
            f"**{share(4):.1f}%** of this area has enough built-up heat to cause significant coral bleaching (4 degree-heating weeks or more), "
            f"and {share(8):.1f}% is at the level linked with widespread bleaching and deaths (8 or more).")
    if len(stressed):
        text += "\n\n**Most heat stress**\n" + "\n".join(f"- {r.heat_stress:.1f} degree-heating weeks at {position(r.latitude, r.longitude)}" for r in _spread(rows, "heat_stress"))
    text += f"\n\nSatellite data for {day(rows['time'].iloc[0])}. It covers all water in the area, not only places with reefs."
    figure = None
    if query.wants_charts:
        figure = charts.points_map("Coral heat stress (degree-heating weeks)", rows["latitude"], rows["longitude"], rows["heat_stress"].clip(upper=16),
                                   [f"{h:.1f} degree-heating weeks<br>Water {t:.1f} °C" for h, t in zip(rows["heat_stress"], rows["temperature"])], "YlOrRd", "DHW")
    return result(text, [source("reef")], [("Highest heat stress", f"{rows['heat_stress'].max():.1f}"), ("Average temperature", f"{area_mean(rows, 'temperature'):.1f} °C")], [figure])


TIDE_ALIASES = {"new york": "The Battery", "nyc": "The Battery", "los angeles": "Los Angeles", "miami": "Virginia Key"}
TIDES_API = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"


def find_station(prompt, stations, regions=()):
    text = prompt.lower()
    names = stations.assign(short=stations["name"].str.split(",").str[0].str.lower())
    for alias, name in TIDE_ALIASES.items():
        if re.search(rf"\b{alias}\b", text):
            match = names[names["short"] == name.lower()]
            if len(match):
                return match.iloc[0]
    named = names[[bool(re.search(rf"\b{re.escape(n)}\b", text)) for n in names["short"]]]
    if len(named):
        return named.loc[named["short"].str.len().idxmax()]
    nearby = in_regions(stations, regions)
    if len(nearby) and regions:
        region = regions[0]
        if region.lon != (-180, 180):  # a place, not a whole ocean
            return nearby.iloc[((nearby["latitude"] - np.mean(region.lat)) ** 2).argmin()]
    return None


def tides(query, prompt):
    stations = DATASETS["tide_stations"].frame()
    if stations is None:
        return missing("tide_stations")
    station = find_station(prompt, stations, query.regions)
    if station is None:
        return result(f"I have tide data for {len(stations)} stations on US coasts and territories only. Name one, for example:\n\n"
                      "- Tides in San Francisco\n- Tides in Boston\n- Tides in Honolulu\n\nFor other countries, use your national tide service.",
                      [source("tide_stations")], kind="info")
    base = {"station": station["id"], "datum": "MLLW", "units": "metric", "time_zone": "gmt", "format": "json"}
    today = datetime.now(timezone.utc)
    try:
        found = cache.get(f"tide:{station['id']}:{today:%Y%m%d}", 1800, lambda: get(TIDES_API, {
            **base, "product": "predictions", "interval": "hilo", "begin_date": f"{today:%Y%m%d}", "range": 48}).json()["predictions"])
    except Exception as error:
        log.warning("Tides failed: %s", type(error).__name__)
        return result(f"NOAA has no tide predictions available for {station['name']} right now.", [source("tide_stations")], kind="info")
    try:
        level = cache.get(f"level:{station['id']}", 360, lambda: get(TIDES_API, {**base, "product": "water_level", "date": "latest"}).json()["data"][0])
        now = f"The water is at **{float(level['v']):.2f} m** now (measured {level['t']} UTC).\n\n"
    except Exception:
        now = ""  # some stations only publish predictions
    rows = "\n".join(f"- {'High' if p['type'] == 'H' else 'Low'} {float(p['v']):.2f} m at {datetime.fromisoformat(p['t']):%d %b %H:%M} UTC" for p in found)
    return result(f"**Tides at {station['name']}, {station['state']}**\n\n{now}**Next 48 hours from midnight UTC**\n{rows}\n\n"
                  "Heights are above the average lowest tide. Don't use this for navigation.", [source("tide_stations")])


OBIS = "https://api.obis.org/v3"
OBIS_SOURCE = {"title": "Marine species records", "provider": "OBIS (UNESCO)", "url": "https://obis.org"}


def species(regions):
    """Recorded species in the area, or None if OBIS can't be reached."""
    params = {"geometry": region_wkt(regions[0])} if regions else {}
    key = params.get("geometry", "world")
    try:
        stats = cache.get(f"obis:{key}", 86400, lambda: get(f"{OBIS}/statistics", params, 25).json())
        common = cache.get(f"obis-top:{key}", 86400, lambda: get(f"{OBIS}/checklist", {**params, "size": 100}, 25).json()["results"])
    except Exception as error:
        log.warning("OBIS failed: %s", type(error).__name__)
        return None
    names = [f"{r['scientificName']} ({r.get('class') or r.get('phylum') or 'unclassified'})" for r in common if r.get("taxonRank") == "Species"]
    return {"species": stats["species"], "records": stats["records"], "common": names[:5]}


# ---- records over time ---------------------------------------------------
def _years(query, default):
    return query.years or default


def sea_ice(query):
    df = DATASETS["sea_ice"].frame()
    if df is None:
        return missing("sea_ice")
    basins = {r.basin for r in query.regions}
    poles = [p for p, b in (("north", "Arctic"), ("south", "Southern")) if b in basins] or ["north", "south"]
    parts, figures, tiles = [], [], []
    for pole in poles:
        name = "Arctic" if pole == "north" else "Antarctic"
        ice = df[df["hemisphere"] == pole].assign(year=lambda d: d["time"].dt.year, doy=lambda d: d["time"].dt.dayofyear)
        last = ice.iloc[-1]
        normal = ice[ice["year"].between(*BASELINE)].groupby("doy")["extent"].mean()
        expected = normal.get(last["doy"], normal.iloc[-1])
        text = (f"**{name} sea ice**\n\n**{last['extent']:.2f} million km²** on {day(last['time'])}. That is {abs(last['extent'] - expected):.2f} million km² "
                f"{'below' if last['extent'] < expected else 'above'} the {BASELINE[0]}-{BASELINE[1]} average for the date.")
        full = ice.groupby("year").filter(lambda g: g["doy"].min() <= 5 and g["doy"].max() >= 360)
        lows = full.groupby("year")["extent"].min()
        text += f"\n- Smallest yearly minimum on record: {lows.min():.2f} million km² in {lows.idxmin()}"
        if query.years:
            chosen = ice[ice["year"].between(*query.years)]
            text += (f"\n- {query.years[0]}-{query.years[1]}: ".replace(f"{query.years[0]}-{query.years[0]}:", f"{query.years[0]}:")
                     + (f"between {chosen['extent'].min():.2f} and {chosen['extent'].max():.2f} million km²" if len(chosen) else "no data (the record starts in late 1978)"))
        else:
            text += f"\n- Trend in the yearly minimum since {lows.index[0]}: {trend_per_decade(lows.index, lows):+.2f} million km² per decade"
        parts.append(text)
        tiles.append((f"{name} vs average", f"{last['extent'] - expected:+.2f} M km²"))
        if query.years or query.wants_history:
            shown = lows[(lows.index >= query.years[0]) & (lows.index <= query.years[1])] if query.years else lows
            if len(shown) > 1:
                figures.append(charts.lines(f"{name} yearly minimum ice extent", "Million km²", [("Minimum", shown.index.tolist(), shown, BLUE, None)]))
                continue
        dates = lambda doys: [f"{pd.Timestamp('2001-01-01') + pd.Timedelta(days=int(d) - 1):%Y-%m-%d}" for d in doys]
        normal = normal[normal.index <= 365]
        year = ice[(ice["year"] == last["year"]) & (ice["doy"] <= 365)]
        before = ice[(ice["year"] == last["year"] - 1) & (ice["doy"] <= 365)]
        figures.append(charts.lines(f"{name} sea ice through the year", "Million km²", [
            (f"{BASELINE[0]}-{BASELINE[1]} average", dates(normal.index), normal, GREY, "dash"),
            (str(last["year"] - 1), dates(before["doy"]), before["extent"], "#93c5fd", None),
            (str(last["year"]), dates(year["doy"]), year["extent"], BLUE, None)], x_format="%b"))
    return result("\n\n".join(parts) + "\n\nThis is sea ice, not glaciers or ice sheets on land.", [source("sea_ice")], tiles, figures)


def co2(query):
    df = DATASETS["co2"].frame()
    if df is None:
        return missing("co2")
    df = df.assign(year=df["time"].dt.year)
    last, before = df.iloc[-1], df.iloc[-13]
    first, end = _years(query, (int(df["year"].min()), int(df["year"].max())))
    chosen = df[df["year"].between(first, end)]
    text = (f"**CO₂ in the air (Mauna Loa, Hawaii)**\n\n**{last['co2']:.1f} parts per million** in {last['time']:%B %Y}, "
            f"{last['co2'] - before['co2']:+.1f} from a year earlier. The first reading, in {df['time'].iloc[0]:%B %Y}, was {df['co2'].iloc[0]:.1f}.")
    if query.years:
        text += f"\n\nAverage in {first if first == end else f'{first}-{end}'}: **{chosen['co2'].mean():.1f} ppm**." if len(chosen) else "\n\nThe record starts in 1958, so I have nothing for those years."
    text += "\n\nThe ocean absorbs roughly a quarter of the CO₂ people emit, which makes seawater more acidic."
    shown = chosen if len(chosen) > 1 else df
    return result(text, [source("co2")], [], [charts.lines("CO₂ at Mauna Loa", "Parts per million", [("CO₂", shown["time"].dt.strftime("%Y-%m-%d"), shown["co2"], RED, None)])])


def sea_level(query):
    df = DATASETS["sea_level"].frame()
    if df is None:
        return missing("sea_level")
    chosen = df[(df["year"] >= query.years[0]) & (df["year"] < query.years[1] + 1)] if query.years else df
    enough = len(chosen) and chosen["year"].max() - chosen["year"].min() > 3
    used = chosen if enough else df
    rate, start, end = trend_per_decade(used["year"], used["level"]), used["year"].min(), used["year"].max()
    text = (f"**Global sea level**\n\nRising by **{rate / 10:.1f} mm a year** on average from {start:.0f} to {end:.0f}, about "
            f"{rate / 10 * (end - start) / 10:.0f} cm in total.")
    if query.years and not enough:
        text += "\n\nI need more than three years between late 1992 and the end of the satellite record, so this uses the whole record."
    sources = [source("sea_level")]
    heights = DATASETS["sea_height"].frame()
    if query.regions and heights is not None:
        here = in_regions(heights, query.regions)
        if len(here):
            text += (f"\n\nThat is the global average. For {place(query)}, the sea surface on {day(here['time'].iloc[0])} was "
                     f"**{area_mean(here, 'height') * 100:+.0f} cm** compared with its long-term average there.")
            sources.append(source("sea_height"))
    recent = df[df["year"] > df["year"].max() - 10]
    text += f"\n\nThe newest value in this record is from {_month(df['year'].max())}. It is not corrected for the slow rebound of land since the ice age."
    return result(text, sources, [("Rate, last 10 years", f"{trend_per_decade(recent['year'], recent['level']) / 10:.1f} mm/year")],
                  [charts.lines("Global mean sea level", "Millimetres, relative", [("Sea level", used["year"].round(3), used["level"], BLUE, None)])])


def _month(year):
    return f"{datetime(int(year), min(12, int(year % 1 * 12) + 1), 1):%B %Y}"


def surface_history(query):
    table = sst_history.yearly(query.regions)
    if table is None:
        return None
    this_year = int(table["year"].max())
    full = table[table["months"] == 12]
    first, last = query.years or (1900, this_year)
    chosen = table[table["year"].between(first, last)]
    name, text = place(query), ""
    if chosen.empty:
        return result(f"My sea temperature record covers 1900 to {this_year}, so I have nothing for {first if first == last else f'{first} to {last}'}.", [source("sst_history")], kind="info")
    if first == last:
        row = chosen.iloc[0]
        rank = int((full["mean"] > row["mean"]).sum()) + 1
        text = (f"In {first} the surface averaged **{row['mean']:.2f} °C**, {abs(row['anomaly']):.2f} °C {'above' if row['anomaly'] >= 0 else 'below'} the {BASELINE[0]}-{BASELINE[1]} average.")
        text += f" It ranks number {rank} for warmth among {len(full)} full years since 1900." if row["months"] == 12 else f" This covers {row['months']} months so far, adjusted for the season."
        shown = table
    else:
        shown = chosen
        years = chosen[chosen["months"] == 12]
        if len(years) >= 10:
            rate = trend_per_decade(years["year"], years["mean"])
            text = f"From {years['year'].min()} to {years['year'].max()} the surface {'warmed' if rate >= 0 else 'cooled'} by **{abs(rate):.2f} °C per decade**."
        else:
            text = f"From {chosen['year'].min()} to {chosen['year'].max()} the surface averaged **{chosen['mean'].mean():.2f} °C**. That is too short a period for a reliable trend."
        warm = years.loc[years["mean"].idxmax()] if len(years) else chosen.loc[chosen["mean"].idxmax()]
        text += f" The warmest year was {int(warm['year'])}, at {warm['mean']:.2f} °C."
    if first < 1950:
        text += "\n\nFigures before about 1950 rest on few ship measurements, so they are less certain."
    return result(f"**{name}: sea surface temperature over time**\n\n{text}", [source("sst_history")],
                  [(f"{BASELINE[0]}-{BASELINE[1]} average", f"{(table['mean'] - table['anomaly']).iloc[0]:.2f} °C"), (f"{this_year} so far" if table.iloc[-1]["months"] < 12 else str(this_year), f"{table.iloc[-1]['anomaly']:+.2f} °C vs average")],
                  [charts.lines("Yearly sea surface temperature", "°C", [("Average", shown["year"].tolist(), shown["mean"], RED, None)])])


def climate(query):
    parts, sources = [], []
    table = sst_history.yearly(query.regions)
    if table is not None:
        recent = table[(table["months"] == 12) & (table["year"] >= 1970)]
        top = recent.loc[recent["mean"].idxmax()]
        parts.append(f"- Sea surface: warming **{trend_per_decade(recent['year'], recent['mean']):.2f} °C per decade** since 1970. Warmest full year: {int(top['year'])}")
        sources.append(source("sst_history"))
    df = DATASETS["co2"].frame()
    if df is not None:
        parts.append(f"- CO₂ in the air: **{df['co2'].iloc[-1]:.0f} ppm** in {df['time'].iloc[-1]:%B %Y}, up from {df['co2'].iloc[0]:.0f} in 1958")
        sources.append(source("co2"))
    df = DATASETS["sea_level"].frame()
    if df is not None:
        parts.append(f"- Global sea level: rising **{trend_per_decade(df['year'], df['level']) / 10:.1f} mm a year** since 1993")
        sources.append(source("sea_level"))
    df = DATASETS["sea_ice"].frame()
    if df is not None:
        north = df[df["hemisphere"] == "north"].assign(year=lambda d: d["time"].dt.year)
        lows = north[north["time"].dt.month == 9].groupby("year")["extent"].min()
        parts.append(f"- Arctic sea ice: the September minimum has changed by **{trend_per_decade(lows.index, lows) / lows.iloc[:10].mean() * 100:+.0f}% per decade** since {lows.index[0]}")
        sources.append(source("sea_ice"))
    figure = None
    if table is not None:
        shown = table[table["year"] >= 1900]
        figure = charts.lines(f"Sea surface temperature compared with {BASELINE[0]}-{BASELINE[1]}", "°C", [("Difference", shown["year"].tolist(), shown["anomaly"], RED, None)])
    return result(f"**Climate and the ocean: {place(query)}**\n\n" + "\n".join(parts) + "\n\nThe ocean has taken up about 90% of the extra heat trapped by greenhouse gases.", sources, [], [figure])


ARCHIVE_SOURCE = {"title": "ARGO archive in this project", "provider": "IMOS / ARGO", "url": "https://imos.org.au", "as_of": None}


# ---- about ---------------------------------------------------------------
def list_sources(status):
    rows = [("ARGO temperature and salinity", "ARGO via Argovis", status["state"], f"{status['floats']:,} floats, latest {status['window_days']} days")]
    rows += [(i["title"], i["provider"], i["state"], i["covers"]) for i in (d.info() for d in [*DATASETS.values(), sst_history])]
    past = archive.frame()
    if past is not None:
        rows.append(("ARGO archive", "IMOS / ARGO", "ready", f"{past['profile'].nunique()} profiles, {past['time'].min():%Y} to {past['time'].max():%Y}"))
    text = "\n".join(f"- **{title}** ({provider}): {covers}" + ("" if state in ("ready", "live") else f" [{state}]") for title, provider, state, covers in rows)
    return result(f"**Where my data comes from**\n\n{text}\n\n**Checked when you ask**\n- Tides: NOAA CO-OPS\n- Marine species records: OBIS (UNESCO)\n"
                  "- Tsunami bulletins: NOAA\n- Earthquakes: USGS\n- Storms, floods and volcanoes: GDACS\n\nAll of it is public, and I answer without any outside AI service.", kind="info")
