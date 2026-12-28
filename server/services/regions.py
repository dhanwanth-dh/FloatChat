"""Ocean regions: the single place that decides which measurements belong where."""
import re
from dataclasses import dataclass
from typing import Optional

import numpy as np

# Longitude separating the Pacific (west) from the Atlantic (east) by latitude,
# following the Americas.
_AMERICAS_LAT = [-50, -20, 0, 7, 9, 10, 15, 17, 20, 30, 66]
_AMERICAS_LON = [-70, -69, -75, -77.5, -80, -84, -90, -95, -100, -105, -105]


def assign_basin(lat, lon):
    """Return the ocean basin name for each point (approximate boundaries)."""
    lat, lon = np.asarray(lat, dtype=float), np.asarray(lon, dtype=float)
    divide = np.interp(lat, _AMERICAS_LAT, _AMERICAS_LON)
    indian = (lon >= 20) & (
        ((lat < -8.5) & (lon < 130))
        | ((lat < -30) & (lon < 146.5))
        | ((lat >= -8.5) & (lat < 0) & (lon < 105))
        | ((lat >= 0) & (lat < 31) & (lon < 99))
    )
    return np.select(
        [
            lat <= -50,
            lat >= 66,
            (lat > 40.9) & (lat < 47.5) & (lon > 27) & (lon < 42),
            (lat > 30) & (lat < 46) & (lon > -5.5) & (lon < 37) & ~((lat > 42.5) & (lon < 0)),
            (lat > 53) & (lon > 10) & (lon < 31),
            (lat > 12.5) & (lat < 30) & (lon > 32) & (lon < 43.4),
            indian,
            (lon > divide) & (lon < 25),
        ],
        ["Southern", "Arctic", "Black Sea", "Mediterranean", "Baltic", "Red Sea", "Indian", "Atlantic"],
        default="Pacific",
    )


@dataclass(frozen=True)
class Region:
    name: str
    basin: Optional[str] = None
    lat: tuple = (-90, 90)
    lon: tuple = (-180, 180)  # west, east; west > east crosses the date line

    def contains(self, lat, lon):
        lat, lon = np.asarray(lat, dtype=float), np.asarray(lon, dtype=float)
        west, east = self.lon
        in_lon = (lon >= west) & (lon <= east) if west <= east else (lon >= west) | (lon <= east)
        mask = (lat >= self.lat[0]) & (lat <= self.lat[1]) & in_lon
        if self.basin:
            mask &= assign_basin(lat, lon) == self.basin
        return mask


# key -> (region, pattern, is_land_name). Land names ("Japan") only count as an
# ocean question when the prompt also mentions something oceanic.
# Specific names come before the basins that contain them.
_REGIONS = {
    "north_atlantic": (Region("North Atlantic", "Atlantic", lat=(0, 90)), r"north(ern)? atlantic", False),
    "south_atlantic": (Region("South Atlantic", "Atlantic", lat=(-90, 0)), r"south(ern)? atlantic", False),
    "north_pacific": (Region("North Pacific", "Pacific", lat=(0, 90)), r"north(ern)? pacific", False),
    "south_pacific": (Region("South Pacific", "Pacific", lat=(-90, 0)), r"south(ern)? pacific", False),
    "pacific_northwest": (Region("Pacific Northwest coast", lat=(40, 55), lon=(-140, -120)), r"pacific northwest", False),
    "bay_of_bengal": (Region("Bay of Bengal", lat=(5, 23), lon=(80, 95)), r"bay of bengal", False),
    "arabian_sea": (Region("Arabian Sea", lat=(5, 26), lon=(50, 77)), r"arabian sea", False),
    "gulf_of_mexico": (Region("Gulf of Mexico", "Atlantic", lat=(18, 31), lon=(-98, -81)), r"gulf of (mexico|america)", False),
    "caribbean": (Region("Caribbean Sea", "Atlantic", lat=(9, 22), lon=(-88, -60)), r"caribbean", False),
    "mediterranean": (Region("Mediterranean Sea", "Mediterranean"), r"mediterranean", False),
    "black_sea": (Region("Black Sea", "Black Sea"), r"black sea", False),
    "baltic": (Region("Baltic Sea", "Baltic"), r"baltic", False),
    "red_sea": (Region("Red Sea", "Red Sea"), r"red sea", False),
    "south_china_sea": (Region("South China Sea", lat=(3, 23), lon=(105, 121)), r"south china sea", False),
    "tasman_sea": (Region("Tasman Sea", lat=(-46, -30), lon=(147, 173)), r"tasman sea", False),
    "bering_sea": (Region("Bering Sea", lat=(52, 66), lon=(162, -157)), r"bering sea", False),
    "indian": (Region("Indian Ocean", "Indian"), r"indian ocean", False),
    "pacific": (Region("Pacific Ocean", "Pacific"), r"pacific", False),
    "atlantic": (Region("Atlantic Ocean", "Atlantic"), r"atlantic", False),
    "southern": (Region("Southern Ocean (south of 50°S)", "Southern"), r"southern ocean|antarctic(a)?", False),
    "arctic": (Region("Arctic Ocean (north of 66°N)", "Arctic"), r"arctic", False),
    "gulf_stream": (Region("Gulf Stream area", "Atlantic", lat=(33, 43), lon=(-77, -50)), r"gulf stream", False),
    "kuroshio": (Region("Kuroshio area", "Pacific", lat=(26, 38), lon=(125, 150)), r"kuroshio", False),
    "agulhas": (Region("Agulhas Current area", lat=(-42, -28), lon=(15, 35)), r"agulhas", False),
    "north_sea": (Region("North Sea", lat=(51, 61), lon=(-4, 9)), r"north sea", False),
    "coral_sea": (Region("Coral Sea", lat=(-25, -9), lon=(145, 165)), r"coral sea|great barrier reef", False),
    "persian_gulf": (Region("Persian Gulf", lat=(24, 30.5), lon=(48, 56.5)), r"(persian|arabian) gulf", False),
    "tropics": (Region("Tropical oceans", lat=(-23.5, 23.5)), r"tropic(s|al)?|equator(ial)?", False),
    "japan": (Region("waters around Japan", lat=(24, 46), lon=(125, 150)), r"japan(ese)?", True),
    "indonesia": (Region("waters around Indonesia", lat=(-12, 8), lon=(93, 142)), r"indonesian?", True),
    "philippines": (Region("waters around the Philippines", lat=(4, 22), lon=(115, 130)), r"philippines?", True),
    "chile": (Region("waters off Chile", lat=(-56, -17), lon=(-85, -66)), r"chilean|chile", True),
    "peru": (Region("waters off Peru", lat=(-19, -2), lon=(-90, -70)), r"peru(vian)?", True),
    "new_zealand": (Region("waters around New Zealand", lat=(-50, -32), lon=(163, -174)), r"new zealand", True),
    "australia": (Region("waters around Australia", lat=(-46, -8), lon=(108, 160)), r"australian?", True),
    "alaska": (Region("waters off Alaska", lat=(48, 72), lon=(170, -130)), r"alaskan?|aleutian( islands?)?", True),
    "hawaii": (Region("waters around Hawaii", lat=(15, 27), lon=(-165, -150)), r"hawaii(an)?", True),
    "california": (Region("waters off California", lat=(30, 43), lon=(-132, -116)), r"californian?", True),
    "india": (Region("waters around India", lat=(4, 24), lon=(64, 95)), r"india(n)?", True),
}

# Rough outlines for services that need a polygon instead of a test per point.
_BASIN_BOXES = {
    "Pacific": [(-180, -50, -100, 60), (-100, -50, -78, 7), (130, -50, 180, 60)],
    "Atlantic": [(-70, -50, 15, 10), (-95, 10, 0, 66)], "Indian": [(25, -50, 115, 25)],
    "Southern": [(-180, -90, 180, -50)], "Arctic": [(-180, 66, 180, 90)], "Mediterranean": [(-5, 30, 36, 45)],
    "Black Sea": [(27, 41, 42, 47)], "Baltic": [(10, 53, 30, 66)], "Red Sea": [(32, 12.5, 43, 30)],
}

_COORD = re.compile(
    r"(\d{1,2}(?:\.\d+)?)\s*°?\s*([ns])\b[\s,]*(?:and\s+)?(\d{1,3}(?:\.\d+)?)\s*°?\s*([ew])\b", re.I
)


def region_wkt(region):
    """The region as a WKT MULTIPOLYGON of longitude/latitude boxes."""
    if region.basin and region.lat == (-90, 90) and region.lon == (-180, 180):
        boxes = _BASIN_BOXES[region.basin]
    else:
        (south, north), (west, east) = region.lat, region.lon
        if region.lon == (-180, 180) and region.basin:
            boxes = [(w, max(s, south), e, min(n, north)) for w, s, e, n in _BASIN_BOXES[region.basin] if max(s, south) < min(n, north)]
        else:
            boxes = [(west, south, east, north)] if west <= east else [(west, south, 180, north), (-180, south, east, north)]
    rings = (f"(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))" for w, s, e, n in boxes)
    return f"MULTIPOLYGON({','.join(rings)})"


def get_region(key):
    return _REGIONS[key][0]


def region_around(lat, lon, radius=5):
    wrap = lambda x: (x + 180) % 360 - 180
    label = f"{abs(lat):g}°{'N' if lat >= 0 else 'S'}, {abs(lon):g}°{'E' if lon >= 0 else 'W'}"
    return Region(
        f"within {radius}° of {label}",
        lat=(max(lat - radius, -90), min(lat + radius, 90)),
        lon=(wrap(lon - radius), wrap(lon + radius)),
    )


def find_regions(prompt):
    """Return (regions, only_land_names) mentioned in the prompt."""
    text, found, land_only = prompt.lower(), [], True
    for match in _COORD.finditer(text):
        lat = float(match[1]) * (1 if match[2] == "n" else -1)
        lon = float(match[3]) * (1 if match[4] == "e" else -1)
        if abs(lat) <= 90 and abs(lon) <= 180:
            found.append((match.start(), region_around(lat, lon)))
            land_only = False
    for region, pattern, is_land in _REGIONS.values():
        match = re.search(rf"\b(?:{pattern})\b", text)
        if match:
            found.append((match.start(), region))
            land_only &= is_land
            # Blank it out so "north atlantic" does not also match "atlantic".
            text = re.sub(rf"\b(?:{pattern})\b", lambda m: " " * len(m[0]), text)
    found.sort(key=lambda item: item[0])
    return [region for _, region in found], bool(found) and land_only
