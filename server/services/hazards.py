"""Official tsunami bulletins (NOAA), earthquakes (USGS), and storms and floods (GDACS).

This reports what the agencies publish. It does not predict tsunamis: nothing
in ocean temperature or salinity can reveal a future earthquake.
"""
import logging
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from services.net import cache, get

log = logging.getLogger("uvicorn.error")

USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
NOAA_FEEDS = {
    "US National Tsunami Warning Center": "https://www.tsunami.gov/events/xml/PAAQAtom.xml",
    "Pacific Tsunami Warning Center": "https://www.tsunami.gov/events/xml/PHEBAtom.xml",
}
GDACS_FEEDS = {  # name -> (feed, event type)
    "tropical cyclones": ("rss_tc_7d", "TC"), "floods": ("rss_fl_7d", "FL"), "volcanoes": ("rss", "VO"),
}
ATOM = {"a": "http://www.w3.org/2005/Atom"}
GDACS = {"g": "http://www.gdacs.org", "geo": "http://www.w3.org/2003/01/geo/wgs84_pos#"}
CACHE_SECONDS = 60
DAYS, MIN_MAGNITUDE = 7, 5.5
SOURCES = {
    "noaa": {"title": "Tsunami bulletins", "provider": "NOAA Tsunami Warning Centers", "url": "https://www.tsunami.gov"},
    "usgs": {"title": "Earthquakes", "provider": "US Geological Survey", "url": "https://earthquake.usgs.gov"},
    "gdacs": {"title": "Storms, floods and volcanoes", "provider": "GDACS (UN and European Commission)", "url": "https://www.gdacs.org"},
}


def parse_bulletin(xml_bytes, center):
    entry = ET.fromstring(xml_bytes).find("a:entry", ATOM)
    if entry is None:
        return None
    summary = entry.find("a:summary", ATOM)
    text = " ".join(" ".join(summary.itertext()).split()) if summary is not None else ""
    category = re.search(r"Category:\s*(\w+)", text)
    note = re.search(r"Note:\s*(.*?)\s*Definition:", text)
    link = entry.find("a:link[@rel='alternate']", ATOM)
    href = link.get("href", "").strip() if link is not None else ""
    return {
        "center": center,
        "category": category[1] if category else "Unknown",
        "location": (entry.findtext("a:title", "", ATOM)).strip(),
        "issued": entry.findtext("a:updated", "", ATOM).strip(),
        "note": note[1].strip("* ") if note else "",
        "url": href if href.startswith("https://") else "https://www.tsunami.gov/",
    }


def parse_gdacs(xml_bytes, kind):
    events = []
    for item in ET.fromstring(xml_bytes).iter("item"):
        text = lambda tag: (item.findtext(tag, "", GDACS) or "").strip()
        if text("g:eventtype") != kind:
            continue
        link = text("link").replace("http://", "https://", 1)
        events.append({
            "level": text("g:alertlevel") or "Unknown",
            "name": text("g:eventname"), "country": text("g:country"), "severity": text("g:severity"),
            "until": parsedate_to_datetime(text("g:todate")).isoformat(),
            "latitude": float(text("geo:Point/geo:lat")), "longitude": float(text("geo:Point/geo:long")),
            "url": link if link.startswith("https://www.gdacs.org/") else "https://www.gdacs.org/",
        })
    return sorted(events, key=lambda e: ({"Red": 0, "Orange": 1}.get(e["level"], 2), e["name"]))


def _load_quakes():
    start = datetime.now(timezone.utc) - timedelta(days=DAYS)
    data = get(USGS_URL, {"format": "geojson", "orderby": "time", "minmagnitude": MIN_MAGNITUDE,
                          "starttime": start.strftime("%Y-%m-%dT%H:%M:%S")}, 10).json()
    quakes = []
    for feature in data["features"]:
        info, (lon, lat, depth) = feature["properties"], feature["geometry"]["coordinates"]
        quakes.append({"magnitude": info["mag"], "place": info["place"] or "Unknown location",
                       "time": datetime.fromtimestamp(info["time"] / 1000, timezone.utc).isoformat(),
                       "depth_km": depth or 0, "latitude": lat, "longitude": lon, "url": info["url"]})
    return quakes


def _fetch_all(loaders):
    """Run loaders in parallel. Returns {key: value or None if it failed}."""
    def attempt(key, load):
        try:
            return cache.get(f"hazard:{key}", CACHE_SECONDS, lambda: (load(),))[0], True
        except Exception as error:
            log.warning("Hazard feed %s failed: %s", key, type(error).__name__)
            return None, False
    with ThreadPoolExecutor(len(loaders)) as pool:
        jobs = {key: pool.submit(attempt, key, load) for key, load in loaders.items()}
        return {key: job.result() for key, job in jobs.items()}


def _when(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%d %b %Y %H:%M UTC")
    except ValueError:
        return iso or "unknown time"


def _nearby(items, regions):
    return [i for i in items if any(r.contains(i["latitude"], i["longitude"]) for r in regions)] if regions else items


def _where(regions):
    return " or ".join(r.name for r in regions) or "worldwide"


def quake_report(regions=()):
    found = _fetch_all({"usgs": _load_quakes, **{
        c: lambda c=c: parse_bulletin(get(NOAA_FEEDS[c], timeout=10).content, c) for c in NOAA_FEEDS}})
    text, cards = ["**Latest official tsunami bulletins**"], []
    for center in NOAA_FEEDS:
        bulletin, ok = found[center]
        if not ok:
            text.append(f"- {center}: feed unavailable right now. Check tsunami.gov directly.")
        elif bulletin is None:
            text.append(f"- {center}: no bulletin in the feed.")
        else:
            note = f" {bulletin['note']}" if bulletin["note"] else ""
            text.append(f"- {center}: **{bulletin['category']}**, {bulletin['location']}, issued {_when(bulletin['issued'])}.{note}")
            cards.append({"title": f"{bulletin['category']}: {bulletin['location']}", "level": bulletin["category"],
                          "detail": f"{center}, {_when(bulletin['issued'])}", "url": bulletin["url"]})
    quakes, ok = found["usgs"]
    text += ["", f"**Earthquakes of magnitude {MIN_MAGNITUDE}+ in the last {DAYS} days ({_where(regions)})**"]
    quakes = _nearby(quakes or [], regions)
    text.append("The USGS feed is unavailable right now." if not ok else f"{len(quakes)} recorded." if quakes else "None recorded.")
    groups = [{"title": "Tsunami bulletins", "items": cards}, {"title": "Largest recent earthquakes", "items": [
        {"title": f"M {q['magnitude']:.1f}, {q['place']}", "detail": f"{_when(q['time'])}, {q['depth_km']:.0f} km deep", "url": q["url"]}
        for q in sorted(quakes, key=lambda q: q["magnitude"], reverse=True)[:10]]}]
    return text, groups, [SOURCES["noaa"], SOURCES["usgs"]]


def storm_report(regions=()):
    found = _fetch_all({name: lambda feed=feed, kind=kind: parse_gdacs(get(f"https://www.gdacs.org/xml/{feed}.xml", timeout=15).content, kind)
                        for name, (feed, kind) in GDACS_FEEDS.items()})
    text, groups = [f"**Storms, floods and volcanoes in the last {DAYS} days ({_where(regions)})**"], []
    for name in GDACS_FEEDS:
        events, ok = found[name]
        if not ok:
            text.append(f"- {name.capitalize()}: feed unavailable right now. Check gdacs.org directly.")
            continue
        events = _nearby(events, regions)
        serious = sum(e["level"] in ("Red", "Orange") for e in events)
        text.append(f"- {name.capitalize()}: {len(events) or 'none'} listed" + (f", **{serious} at orange or red alert**" if serious else ""))
        groups.append({"title": name.capitalize(), "items": [{
            "title": " in ".join(x for x in (e["name"] or name.capitalize().rstrip("s"), e["country"]) if x), "level": e["level"],
            "detail": f"{e['level']} alert. {e['severity']}. Latest update covers {_when(e['until'])}".replace("..", "."), "url": e["url"]} for e in events[:10]]})
    return text, groups, [SOURCES["gdacs"]]


def hazard_report(regions=(), quakes=True, storms=True):
    text, groups, sources = [], [], []
    for wanted, report in ((quakes, quake_report), (storms, storm_report)):
        if wanted:
            lines, cards, origin = report(regions)
            text += ([""] if text else []) + lines
            groups += cards
            sources += origin
    text += ["", "This reports official alerts and past events" + (". Nobody can predict when a tsunami will happen" if quakes else "")
             + ". In an emergency, follow your local authorities."]
    if quakes:
        groups.append({"title": "If you are near the coast", "items": [
            {"title": "Strong or long shaking? Move to high ground at once. Do not wait for an alert."},
            {"title": "Stay away from the shore until authorities say it is safe. Later waves can be larger."}]})
    return {"query_type": "hazard", "summary": "\n".join(text), "groups": [g for g in groups if g["items"]], "sources": sources,
            "tiles": [], "charts": []}
