"""Answers about ARGO measurements, and fixed text."""
from datetime import datetime

from services import visualizer as charts
from services.analysis import (LABELS, describe, label, layer_means, percentiles, position, unusual_readings, with_unit)
from services.answers import place, result
from services.query_engine import filter_data

WHAT_IT_MEANS = {
    "oxygen": "Below about 60 µmol/kg many fish struggle to breathe.",
    "chlorophyll": "More chlorophyll means more phytoplankton, the base of the ocean food web. Very small negative values are sensor noise.",
    "nitrate": "Nitrate feeds phytoplankton. It is usually low at the surface, where it gets used up, and higher at depth.",
    "ph": "Lower pH means more acidic water. Surface seawater is usually about 8.0 to 8.1.",
}


def when(iso):
    return datetime.fromisoformat(iso).strftime("%d %b %Y %H:%M UTC")


def depth_phrase(query):
    low, high = query.min_depth, query.max_depth
    if low is not None and high is not None:
        return f" between {low:g} and {high:g} m"
    if low is not None:
        return f" below {low:g} m"
    if high is not None:
        return f" in the top {high:g} m"
    return ""


def caveats(query, status):
    notes = []
    if status["state"] == "archive":
        notes.append("⚠️ Live data is not available yet, so this answer uses the 2002-2025 archive.")
    elif status["state"] == "stale":
        notes.append("⚠️ The live feed has not updated recently" + (f", last on {when(status['last_refresh'])}." if status["last_refresh"] else "."))
    elif status["incomplete"]:
        notes.append("Live data is still loading, so some recent days may be missing.")
    if (query.days or 0) > status["window_days"]:
        notes.append(f"I hold the latest {status['window_days']} days of float data, so this doesn't cover the whole period you asked for.")
    return "\n".join(notes)


def no_data(query, status):
    if status["state"] == "loading":
        return "Live data for this is still downloading. Please try again in a minute."
    if status["state"] == "unavailable":
        return "This live feed can't be reached right now. The server keeps retrying; please try again in a few minutes."
    text = f"No float has reported matching data for {place(query)}{depth_phrase(query)}"
    text += f" in the last {query.days:g} days." if query.days else "."
    return text + f" The newest profile I have is from {when(status['latest_profile'])}. Try a larger area, depth range or period."


def _extremes(df, variable):
    lines = []
    for name, row in (("Highest", df.loc[df[variable].idxmax()]), ("Lowest", df.loc[df[variable].idxmin()])):
        lines.append(f"- {name}: {with_unit(f'{row[variable]:.2f}', variable)} at {position(row['latitude'], row['longitude'])}, {max(row['pressure'], 0):.0f} m deep")
    return "\n".join(lines)


def measurements(df, query, source, period=""):
    """The answer for any variable measured by floats."""
    variable = query.variable
    stats = describe(df, variable)
    name = label(variable)
    if variable == "pressure":
        text = (f"**{place(query)}: measurement depth{depth_phrase(query)}**\n\nARGO pressure tells you how deep a float was (1 dbar is about 1 m). "
                f"Floats here measured from {stats['depth_range'][0]} to {stats['depth_range'][1]} dbar.")
        tiles = [("Floats", f"{stats['floats']:,}")]
    else:
        text = f"**{place(query)}: {name}{depth_phrase(query)}{period}**\n\nAverage **{with_unit(stats['mean_value'], variable)}**.\n\n{_extremes(df, variable)}"
        layers = layer_means(df, variable)
        if len(layers) > 1:
            text += "\n\n**Average by depth**\n" + "\n".join(f"- {r['layer']}: {with_unit(r['mean'], variable)}" for r in layers)
        if variable in WHAT_IT_MEANS:
            text += f"\n\n{WHAT_IT_MEANS[variable]}"
        spread = percentiles(df, variable)
        tiles = [("Median", with_unit(spread["median"], variable)), ("Middle 80%", f"{spread['p10']} to {spread['p90']}"),
                 ("Standard deviation", spread["std"]), ("Floats", f"{stats['floats']:,}")]
    if len(query.regions) > 1:
        text += "\n\n**By region**"
        for region in query.regions:
            part = filter_data(df, query, region)
            part = describe(part, variable) if len(part) else None
            text += f"\n- {region.name}: " + (f"{with_unit(part['mean_value'], variable)} average from {part['floats']} floats" if part else "no data")
    text += f"\n\nBased on {stats['data_points']:,} measurements from {stats['floats']:,} floats, {when(stats['earliest'])} to {when(stats['latest'])}."
    figures = [charts.float_map(df, variable), charts.depth_profile(df, variable), charts.distribution(df, variable)] if query.wants_charts else []
    return result(text, [{**source, "as_of": stats["latest"]}], tiles, figures, stats=stats, issues=unusual_readings(df, variable))


def coverage(df, query, source):
    counts = df.groupby("basin")["platform"].nunique().sort_values(ascending=False)
    lines = "\n".join(f"- {basin}: {count:,}" for basin, count in counts.items())
    latest = df["time"].max().isoformat()
    return result(f"**ARGO floats reporting: {place(query)}**\n\n{df['platform'].nunique():,} floats sent {df['profile'].nunique():,} profiles. "
                  f"The newest is from {when(latest)}.\n\n**Floats by basin**\n{lines}", [{**source, "as_of": latest}], [], [charts.float_map(df, "temperature")])


def marine_life(df, query, found, sources):
    name = place(query)
    text = f"**Marine life: {name}**\n\n"
    if found:
        text += f"OBIS holds **{found['records']:,} records** of **{found['species']:,} species** here."
        if found["common"]:
            text += "\n\n**Most often recorded species**\n" + "\n".join(f"- {n}" for n in found["common"])
    else:
        text += "The species database (OBIS) can't be reached right now."
    top = describe(df[df["pressure"] <= 10], "temperature") if len(df) else None
    if top:
        text += f"\n\nSurface water averages {top['mean_value']} °C right now, from {top['floats']:,} floats."
    return result(text + "\n\nRecords show where people have looked, not how many animals live there now.", sources)


OFF_TOPIC = "That's outside what I can answer. I answer questions about the ocean, for example:"
HELP = "Hello! I'm FloatChat. I answer questions about the ocean using live public data, for example:"
EXAMPLES = """

- What is the surface temperature in the Indian Ocean?
- How has the Atlantic warmed since 1950?
- Show a map of ocean currents near Japan
- Where are the highest waves now?
- Compare oxygen in the Arabian Sea and Bay of Bengal
- How much Arctic sea ice is there?
- Is there coral bleaching in the Coral Sea?
- Tides in San Francisco
- Are there any tsunami alerts?

Ask "what data do you have?" to see every source."""
FORECAST = "I report measurements and official alerts, not forecasts, so this is what is known now."
