"""Statistics over ARGO measurements. Every function accepts an empty frame."""
import numpy as np
import pandas as pd

UNITS = {"temperature": "°C", "salinity": "PSU", "pressure": "dbar", "oxygen": "µmol/kg",
         "chlorophyll": "mg/m³", "nitrate": "µmol/kg", "ph": ""}
LABELS = {"ph": "pH"}
LAYERS = [("Surface (0-10 m)", -5, 10), ("Upper ocean (10-200 m)", 10, 200),
          ("Mid-depth (200-1000 m)", 200, 1000), ("Deep (below 1000 m)", 1000, 12000)]


def num(value, digits=2):
    """Round to a plain float, or None where there is no value (NaN is not valid JSON)."""
    return round(float(value), digits) if value is not None and np.isfinite(value) else None


def label(variable):
    return LABELS.get(variable, variable)


def with_unit(value, variable):
    return f"{value} {UNITS[variable]}".strip()


def position(lat, lon):
    return f"{abs(lat):.1f}°{'N' if lat >= 0 else 'S'}, {abs(lon):.1f}°{'E' if lon >= 0 else 'W'}"


def area_mean(df, column):
    """Mean of grid cells, weighted because cells shrink towards the poles."""
    return float(np.average(df[column], weights=np.cos(np.radians(df["latitude"]))))


def describe(df, variable):
    values = df[variable].dropna()
    if values.empty:
        return None
    return {
        "variable": variable, "unit": UNITS[variable],
        "mean_value": num(values.mean()), "min_value": num(values.min()), "max_value": num(values.max()),
        "depth_range": [max(0, int(df["pressure"].min())), int(df["pressure"].max())],
        "data_points": len(values),
        "profiles": int(df["profile"].nunique()), "floats": int(df["platform"].nunique()),
        "latest": df["time"].max().isoformat(), "earliest": df["time"].min().isoformat(),
    }


def layer_means(df, variable):
    rows = []
    for name, low, high in LAYERS:
        values = df.loc[(df["pressure"] > low) & (df["pressure"] <= high), variable].dropna()
        if len(values):
            rows.append({"layer": name, "mean": num(values.mean()), "data_points": len(values)})
    return rows


def percentiles(df, variable):
    values = df[variable].dropna()
    if values.empty:
        return {}
    p10, p25, p50, p75, p90 = np.percentile(values, [10, 25, 50, 75, 90])
    return {"p10": num(p10), "p25": num(p25), "median": num(p50), "p75": num(p75), "p90": num(p90),
            "mean": num(values.mean()), "std": num(values.std(ddof=0))}


def unusual_readings(df, variable, threshold=4.0, min_group=30):
    """Readings far from others in the same basin, 10° latitude band and depth layer.

    Comparing against the whole ocean would flag every tropical surface reading.
    """
    if df.empty or variable == "pressure":
        return []
    data = df[["profile", variable]].copy()
    keys = [df["basin"], np.floor(df["latitude"] / 10),
            np.digitize(df["pressure"], [10, 50, 100, 200, 300, 500, 750, 1000, 1500, 2000])]
    grouped = data[variable].groupby(keys)
    score = (data[variable] - grouped.transform("mean")) / grouped.transform("std").replace(0, np.nan)
    score = score.where(grouped.transform("size") >= min_group)
    issues = []
    for kind, mask in (("high", score > threshold), ("low", score < -threshold)):
        if mask.any():
            extreme = data.loc[(score[mask].idxmax() if kind == "high" else score[mask].idxmin()), variable]
            issues.append({
                "type": f"{kind}_anomaly", "severity": "info",
                "message": f"{int(mask.sum())} unusually {kind} {label(variable)} readings from "
                           f"{data.loc[mask, 'profile'].nunique()} profiles, compared with others at a "
                           "similar latitude and depth",
                "value": "most extreme " + with_unit(num(extreme), variable),
            })
    return issues
