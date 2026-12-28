import json

import numpy as np
import plotly.graph_objects as go

from services.analysis import UNITS, label, with_unit

MAX_POINTS = 4000
SCALES = {"temperature": "RdYlBu_r", "salinity": "Viridis", "pressure": "Blues", "oxygen": "Blues", "chlorophyll": "Greens",
          "nitrate": "Purples", "ph": "Plasma"}


def _dump(title, fig):
    fig.update_layout(template="plotly_white", paper_bgcolor="white", font=dict(family="system-ui, sans-serif"))
    figure = json.loads(fig.to_json())
    figure["layout"].pop("template", None)  # large, and Plotly's own defaults are close to it
    return {"title": title, "figure": figure}


def _axis(variable):
    if variable == "pressure":
        return "Depth (dbar)"
    name, unit = label(variable), UNITS[variable]
    name = name if name == "pH" else name.capitalize()
    return f"{name} ({unit})" if unit else name


def points_map(title, lat, lon, values, text, scale="Viridis", unit="", midpoint=None):
    """Coloured markers at real positions on OpenStreetMap."""
    lat, lon, values, text = (np.asarray(x) for x in (lat, lon, values, text))
    if not len(lat):
        return None
    if len(lat) > MAX_POINTS:
        pick = np.random.default_rng(0).choice(len(lat), MAX_POINTS, replace=False)
        lat, lon, values, text = lat[pick], lon[pick], values[pick], text[pick]
    radians = np.radians(lon.astype(float))
    centre = float(np.degrees(np.arctan2(np.sin(radians).mean(), np.cos(radians).mean())))
    spread = float(lat.max() - lat.min())
    marker = dict(size=8 if len(lat) < 1500 else 6, color=np.round(values.astype(float), 3).tolist(), colorscale=scale,
                  showscale=True, opacity=0.8, colorbar=dict(title=unit))
    if midpoint is not None:
        marker["cmid"] = midpoint
    fig = go.Figure(go.Scattermapbox(lat=np.round(lat.astype(float), 3).tolist(), lon=np.round(lon.astype(float), 3).tolist(),
                                     mode="markers", marker=marker, text=text.tolist(), hovertemplate="%{text}<extra></extra>"))
    fig.update_layout(height=450, margin=dict(r=0, t=0, l=0, b=0), mapbox=dict(
        style="open-street-map", zoom=0.6 if spread > 60 else 2 if spread > 15 else 3,
        center=dict(lat=float(lat.astype(float).mean()), lon=centre)))
    return _dump(title, fig)


def float_map(df, variable):
    """One marker per profile, coloured by its shallowest matching reading."""
    if df.empty:
        return None
    grouped = df.groupby("profile", observed=True)["pressure"]
    deepest = variable == "pressure"
    rows = df.loc[grouped.idxmax() if deepest else grouped.idxmin()]
    text = [f"Float {p}<br>{t:%d %b %Y %H:%M} UTC<br>{with_unit(f'{v:.2f}', variable)} at {max(d, 0):.0f} dbar"
            for p, t, v, d in zip(rows["platform"], rows["time"], rows[variable], rows["pressure"])]
    title = "Deepest reading by float" if deepest else f"Shallowest matching {label(variable)} reading by float"
    return points_map(title, rows["latitude"], rows["longitude"], rows[variable], text, SCALES[variable], UNITS[variable])


def depth_profile(df, variable):
    """Variable against depth. Pressure *is* depth, so it has no profile."""
    if df.empty or variable == "pressure":
        return None
    points = df.sample(3000, random_state=0) if len(df) > 3000 else df
    fig = go.Figure(go.Scattergl(
        x=points[variable].round(3).tolist(), y=points["pressure"].round(1).tolist(), mode="markers",
        marker=dict(size=4, color=points["latitude"].round(1).tolist(), colorscale="RdBu", opacity=0.6,
                    showscale=True, colorbar=dict(title="Latitude")),
        hovertemplate="%{x:.2f} " + UNITS[variable] + "<br>%{y:.0f} dbar<br>Latitude %{marker.color}<extra></extra>"))
    fig.update_layout(xaxis_title=_axis(variable), yaxis_title="Depth (dbar)", yaxis=dict(autorange="reversed"),
                      height=450, margin=dict(t=20, r=10))
    return _dump("Depth profile", fig)


def distribution(df, variable):
    """Histogram, binned here so the browser is not sent every measurement."""
    values = df[variable].dropna()
    if values.empty:
        return None
    counts, edges = np.histogram(values, bins=50)
    fig = go.Figure(go.Bar(
        x=((edges[:-1] + edges[1:]) / 2).round(3).tolist(), y=counts.tolist(), width=float(edges[1] - edges[0]),
        marker_color="#3b82f6", hovertemplate="%{x:.2f} " + UNITS[variable] + "<br>%{y} measurements<extra></extra>"))
    for value, name, color, side in ((values.mean(), "Mean", "#dc2626", "top right"), (values.median(), "Median", "#15803d", "top left")):
        fig.add_vline(x=float(value), line_dash="dash", line_color=color, annotation_text=f"{name} {value:.2f}", annotation_position=side)
    fig.update_layout(xaxis_title=_axis(variable), yaxis_title="Measurements", height=450, showlegend=False, margin=dict(t=30, r=10))
    return _dump("Distribution of values", fig)


def lines(title, y_title, series, x_title="", x_format=None):
    """Line chart. `series` is a list of (name, x values, y values, colour, dash)."""
    fig = go.Figure([go.Scatter(x=list(x), y=[None if v is None or not np.isfinite(v) else round(float(v), 3) for v in y],
                                name=name, mode="lines", line=dict(color=color, dash=dash, width=2)) for name, x, y, color, dash in series])
    fig.update_layout(xaxis_title=x_title, yaxis_title=y_title, height=380, margin=dict(t=20, r=10), hovermode="x unified",
                      showlegend=len(series) > 1, legend=dict(orientation="h", y=1.12))
    if x_format:
        fig.update_xaxes(tickformat=x_format)
    return _dump(title, fig)
