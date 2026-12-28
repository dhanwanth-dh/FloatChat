"""Turn a question into a structured Query. Runs entirely on this server: no AI service."""
import difflib
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

from services.regions import find_regions

SURFACE_DBAR, DEEP_DBAR = 10, 1000


@dataclass
class Query:
    intent: str = "off_topic"
    variable: str = "temperature"
    regions: list = field(default_factory=list)
    min_depth: Optional[float] = None
    max_depth: Optional[float] = None
    days: Optional[float] = None
    years: Optional[tuple] = None  # inclusive (first, last)
    wants_history: bool = False
    wants_charts: bool = False
    wants_forecast: bool = False
    explicit: bool = False  # the topic was named, not guessed from a place name


def _has(text, words):
    return re.search(rf"\b(?:{words})\b", text) is not None


# ---- spelling ------------------------------------------------------------
_CORRECTABLE = """temperature temperatures salinity pressure oxygen chlorophyll nitrate pacific atlantic arctic antarctica
antarctic mediterranean caribbean tsunami earthquake earthquakes hurricane cyclone typhoon currents climate species
bleaching australia indonesia philippines california bengal arabian kuroshio surface ocean""".split()
_KNOWN = set(_CORRECTABLE) | {"current", "temperate", "special", "specie", "oceans", "oceanic", "surfaces", "climates",
                              "hurricanes", "cyclones", "typhoons", "tsunamis", "australian", "indonesian", "california's"}


def fix_spelling(text):
    def fix(match):
        word = match[0]
        if word in _KNOWN:
            return word
        close = difflib.get_close_matches(word, _CORRECTABLE, n=1, cutoff=0.85)
        return close[0] if close else word
    return re.sub(r"[a-z]{5,}", fix, text)


# ---- depth and time ------------------------------------------------------
_UNIT = r"\s*(km|kilomet(?:er|re)s?|m|met(?:er|re)s?|dbar|decibars?)\b"
_NUM = r"(\d[\d,]*(?:\.\d+)?)"
_YEAR = r"((?:19|20)\d\d)"


def _metres(number, unit):
    return float(number.replace(",", "")) * (1000 if unit.startswith("k") else 1)


def parse_depth(text):
    """Return (min, max) depth. 1 dbar is treated as 1 metre."""
    m = re.search(rf"{_NUM}(?:{_UNIT})?\s*(?:-|–|to|and)\s*{_NUM}{_UNIT}", text)
    if m:
        low, high = _metres(m[1], m[2] or m[4]), _metres(m[3], m[4])
        return min(low, high), max(low, high)
    m = re.search(rf"\b(?:below|beneath|under|deeper than|more than|over)\s+{_NUM}{_UNIT}", text)
    if m:
        return _metres(m[1], m[2]), None
    m = re.search(rf"\b(?:above|shallower than|less than|top|upper|first|within)\s+{_NUM}{_UNIT}", text)
    if m:
        return None, _metres(m[1], m[2])
    m = re.search(rf"{_NUM}{_UNIT}", text)
    if m:
        depth = _metres(m[1], m[2])
        margin = max(10, depth * 0.05)
        return max(0, depth - margin), depth + margin
    if _has(text, "surface|sst"):
        return None, SURFACE_DBAR
    if _has(text, "deep|deepest|abyss|abyssal"):
        return DEEP_DBAR, None
    return None, None


def parse_time(text):
    """Return (days, years, wants_history)."""
    this_year = datetime.now(timezone.utc).year
    m = re.search(r"\b(?:last|past|previous)\s+(\d+)\s*(hour|day|week|month|year|decade)s?\b", text)
    if m:
        count = int(m[1])
        if m[2] in ("year", "decade"):
            return None, (this_year - count * (10 if m[2] == "decade" else 1), this_year), True
        return count * {"hour": 1 / 24, "day": 1, "week": 7, "month": 30}[m[2]], None, False
    m = re.search(rf"\b{_YEAR}s?\s*(?:-|–|to|and|until|through)\s*{_YEAR}\b", text)
    if m:
        first, last = sorted((int(m[1]), int(m[2])))
        return None, (first, last), True
    m = re.search(rf"\b(?:since|from|after)\s+{_YEAR}\b", text)
    if m:
        return None, (int(m[1]), max(this_year, int(m[1]))), True
    m = re.search(rf"\b(?:before|until)\s+{_YEAR}\b", text)
    if m:
        return None, (1850, int(m[1]) - 1), True
    m = re.search(rf"\b{_YEAR}s\b", text)
    if m:
        return None, (int(m[1]), int(m[1]) + 9), True
    m = re.search(rf"\b{_YEAR}\b(?!\s*(?:m|km|met(?:er|re)s?|dbar)\b)", text)
    if m:
        return None, (int(m[1]), int(m[1])), True
    if _has(text, "last year|previous year"):
        return None, (this_year - 1, this_year - 1), True
    if _has(text, "today|last 24 hours|past day"):
        return 1, None, False
    if _has(text, "yesterday"):
        return 2, None, False
    if _has(text, "this week|last week|past week"):
        return 7, None, False
    if _has(text, "last month|past month"):
        return 30, None, False
    return None, None, _has(text, r"trends?|histor\w+|decades?|centur\w+|over time|over the years|long[- ]term|warming|chang(?:e|ed|es|ing)|used to")


# ---- topics --------------------------------------------------------------
_VARIABLES = [
    ("oxygen", "oxygen|oxygenated|hypoxia|hypoxic|dead zones?"),
    ("chlorophyll", "chlorophyll|phytoplankton|algae|algal"),
    ("nitrate", "nitrates?|nutrients?"),
    ("ph", "ph|acidity|acidic|acidification"),
    ("temperature", "temperatures?|sst|thermal|degrees|thermocline"),
    ("salinity", "salinity|salty|salt|saltier|saltiest|psu"),
    ("pressure", "pressures?|dbar"),
]
_TOPICS = [
    ("sources", r"data ?sets?|data sources?|sources|(?:which|what) data|where (?:do|does|is) (?:the|your) data"),
    ("tides", "tides?|tidal"),
    ("storms", r"cyclones?|hurricanes?|typhoons?|storms?|volcano\w*"),
    ("hazard", r"tsunamis?|earthquakes?|quakes?|seismic|flood(?:s|ing)?|disasters?|hazards?"),
    ("co2", "co2|co₂|carbon dioxide|greenhouse gas(?:es)?"),
    ("sea_level", "sea[- ]levels?"),
    ("heatwave", r"heat ?waves?|anomal(?:y|ies|ous)|(?:warmer|hotter|colder|cooler) than (?:usual|normal|average)|unusually (?:warm|hot|cold)|above (?:normal|average)"),
    ("coral", "corals?|bleaching|reefs?|heat stress"),
    ("waves", "waves?|swells?|surf|buoys?"),
    ("wind", "winds?|windy|weather|gusts?|air temperature"),
    ("currents", "ocean currents?|currents|circulation|gulf stream|kuroshio|agulhas|thermohaline"),
    ("marine_life", r"fish|fishes|whales?|ecosystems?|biodiversity|plankton|marine (?:life|animals?|species)|sea (?:life|turtles?)|dolphins?|sharks?|krill|species"),
    ("sea_ice", r"glaciers?|icebergs?|ice(?! ?creams?)|polar"),
]
GLOSSARY = {
    "salinity": "Salinity is how much dissolved salt seawater contains. The open ocean is usually 34 to 36 PSU, or about 35 grams of salt per kilogram of water.",
    "argo": "ARGO is an international fleet of about 4,000 robotic floats. Each drifts at around 1,000 m, dives to 2,000 m about every 10 days, then measures temperature and salinity on the way up and sends the result by satellite.",
    "thermocline": "The thermocline is the layer, often between about 100 and 1,000 m, where temperature falls quickly with depth. It separates warm surface water from the cold deep ocean.",
    "psu": "PSU means practical salinity unit. It is nearly the same as grams of salt per kilogram of seawater.",
    "dbar": "A decibar is a unit of pressure. In the ocean, 1 dbar is close to 1 metre of depth.",
    "ocean acidification": "Ocean acidification is the fall in seawater pH as the ocean absorbs CO₂ from the air. It makes it harder for corals and shellfish to build shells.",
    "coral bleaching": "Coral bleaching happens when water that is too warm for too long makes corals expel the algae that feed them. They turn white and can die if the heat continues.",
    "tsunami": "A tsunami is a series of long waves set off when an undersea earthquake, landslide or eruption suddenly moves a large volume of water.",
    "gulf stream": "The Gulf Stream is a strong, warm Atlantic current that runs from the Gulf of Mexico along the US east coast and on towards Europe.",
    "chlorophyll": "Chlorophyll is the green pigment in phytoplankton. Measuring it shows how much of this microscopic plant life is in the water.",
    "marine heatwave": "A marine heatwave is a period of at least five days when the sea is far warmer than is normal for that place and time of year.",
    "el nino": "El Niño is a natural warming of the central and eastern tropical Pacific that returns every two to seven years and shifts weather around the world.",
}


def glossary_term(prompt):
    text = prompt.lower().replace("ñ", "n").strip(" ?!.")
    m = re.match(r"(?:what(?:'s| is| are| does)|define|explain|meaning of|tell me about)\s+(?:an? |the )?(.+?)(?: mean)?$", text)
    term = m[1] if m else None
    return next((t for t in (term, term[:-1], f"ocean {term}") if t in GLOSSARY), None) if term else None


def parse_prompt(prompt, previous=None):
    text = fix_spelling(prompt.lower())
    regions, land_only = find_regions(text)
    min_depth, max_depth = parse_depth(text)
    days, years, wants_history = parse_time(text)
    query = Query(regions=regions, min_depth=min_depth, max_depth=max_depth, days=days, years=years, wants_history=wants_history)
    query.wants_charts = _has(text, r"graphs?|charts?|plots?|heat ?maps?|maps?|visuali[sz]e\w*|visuali[sz]ations?|show|draw|globe|profiles?|histogram|distribution")
    query.wants_forecast = _has(text, "forecasts?|predict|predictions?|tomorrow|next (?:day|week|month|year|decade)|in the future|will")

    variable = next((name for name, words in _VARIABLES if _has(text, words)), None)
    oceanic = _has(text, "oceans?|oceanic|seas?|seawater|marine|underwater|argo|floats?|coasts?|coastal|waters?")
    warmth = _has(text, "warm|warmer|warmest|warming|cold|colder|coldest|hot|hotter|hottest|heat")
    in_ocean = oceanic or (bool(regions) and not land_only)
    if variable is None and warmth and (in_ocean or regions):
        variable = "temperature"
    query.variable = variable or "temperature"

    topic = next((name for name, words in _TOPICS if _has(text, words)), None)
    if topic == "sea_ice" and variable and not _has(text, "ice|glaciers?|icebergs?"):
        topic = None  # "polar temperature" is about water
    if topic in ("marine_life", "currents") and variable:
        topic = None  # "oxygen for fish", "temperature of the Gulf Stream"

    if glossary_term(prompt):
        query.intent = "glossary"
    elif topic:
        query.intent = topic
    elif _has(text, "climate|global warming") and (variable is None or not (years or regions)):
        query.intent = "climate"
    elif variable:
        query.intent = "data"
    elif _has(text, "argo|floats?") or (oceanic and _has(text, "coverage|globe")):
        query.intent = "coverage"
    elif re.match(r"\s*(?:hi|hello|hey|help|good (?:morning|afternoon|evening)|namaste|thanks?|thank you|what can you do|who are you)\b", text):
        query.intent = "help"
    elif in_ocean or (regions and (min_depth or max_depth)):
        query.intent = "data"
        return _follow_up(text, query, variable, previous)
    query.explicit = query.intent != "off_topic"
    return _follow_up(text, query, variable, previous)


def _follow_up(text, query, variable, previous):
    """'What about salinity?' and 'and in the Atlantic?' continue the last question."""
    if not previous or previous.intent in ("off_topic", "help", "glossary", "sources") or query.intent in ("help", "glossary", "sources"):
        return query
    if not re.match(r"\s*(?:what about|how about|and|same|now|also)\b", text):
        return query
    has_depth = query.min_depth is not None or query.max_depth is not None
    if not (query.explicit or query.regions or has_depth or query.days or query.years or query.wants_history or query.wants_charts):
        return query
    merged = replace(query)
    if not query.explicit:
        merged.intent, merged.variable = previous.intent, previous.variable
    merged.regions = query.regions or previous.regions
    if not has_depth:
        merged.min_depth, merged.max_depth = previous.min_depth, previous.max_depth
    if not (query.days or query.years or query.wants_history):
        merged.days, merged.years, merged.wants_history = previous.days, previous.years, previous.wants_history
    return merged


# ---- filtering -----------------------------------------------------------
def in_regions(df, regions):
    if df.empty or not regions:
        return df
    mask = pd.Series(False, index=df.index)
    for region in regions:
        mask |= region.contains(df["latitude"], df["longitude"])
    return df[mask]


def filter_data(df, query, region=None):
    """Rows matching the query. Without `region`, matches any of query.regions."""
    df = in_regions(df, [region] if region else query.regions)
    if df.empty:
        return df
    mask = pd.Series(True, index=df.index)
    if query.min_depth is not None:
        mask &= df["pressure"] >= query.min_depth
    if query.max_depth is not None:
        mask &= df["pressure"] <= query.max_depth
    if query.days is not None:
        mask &= df["time"] >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=query.days)
    if query.years is not None:
        mask &= df["time"].dt.year.between(*query.years)
    return df[mask]
