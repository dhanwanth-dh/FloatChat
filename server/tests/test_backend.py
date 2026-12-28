"""Offline tests: python -m unittest"""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

import main
import preprocess_argo
from main import app
from services import answers, datasets, hazards
from services.datasets import DATASETS
from services.history import sst_history
from services.live_data import ArgoStore, empty_frame, parse_profiles
from services.net import cache, parse_dods
from services.query_engine import glossary_term, parse_prompt
from services.regions import assign_basin, get_region, region_wkt

NOW = datetime.now(timezone.utc)


def profile(name, lat, lon, temp, salt=35.0, hours=5, qc=1, position_qc=1):
    pressure = [5.0, 50.0, 500.0, 1500.0]
    return {
        "_id": name, "geolocation": {"coordinates": [lon, lat]}, "geolocation_argoqc": position_qc,
        "timestamp": (NOW - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "data_info": [["pressure", "pressure_argoqc", "temperature", "temperature_argoqc", "salinity", "salinity_argoqc"]],
        "data": [pressure, [1] * 4, [temp, temp - 1, temp - 5, temp - 8], [1, 1, 1, qc], [salt] * 4, [1] * 4],
    }


FLEET = parse_profiles([
    profile("100_001", 10, 70, 28), profile("200_001", 0, 170, 29, 34.0), profile("300_001", 5, -150, 27, 34.0),
    profile("400_001", 30, -40, 22, 36.5), profile("500_001", -60, 0, 1, 34.0), profile("600_001", 35, 145, 18),
])


class Regions(unittest.TestCase):
    def test_basins(self):
        points = {"Pacific": [(0, 170), (0, -150), (-33.9, -76.5), (8, -83)], "Atlantic": [(30, -40), (25, -90), (15, -75), (-30, 10)],
                  "Indian": [(10, 70), (15, 90), (-46, 97), (-30, 100)], "Mediterranean": [(37, 7), (43, 5)],
                  "Southern": [(-60, 0)], "Arctic": [(80, 0)]}
        for basin, coords in points.items():
            for lat, lon in coords:
                self.assertEqual(str(assign_basin(lat, lon)), basin, (lat, lon))

    def test_date_line(self):
        self.assertEqual(get_region("new_zealand").contains([-40, -40, -40], [175, -178, 0]).tolist(), [True, True, False])


class Parsing(unittest.TestCase):
    def test_intents(self):
        cases = {
            "what is the price of rice": "off_topic", "best season to research": "off_topic", "hello": "help",
            "What is the capital of India": "off_topic", "flood risk": "hazard", "earthquake risk near Japan": "hazard",
            "climate change and warming": "climate", "sea level rise": "sea_level", "glacier melting in Antarctica": "sea_ice",
            "temperature in the Arctic ocean": "data", "how warm is the Pacific": "data", "tell me about the Atlantic": "data",
            "how warm is the water near Japan": "data", "marine life in the Pacific": "marine_life",
            "ocean currents": "currents", "wave height in the Atlantic": "waves", "heat wave in the Pacific": "heatwave", "tides in Boston": "tides",
            "hurricanes right now": "storms", "co2 levels": "co2", "coral bleaching": "coral", "wind near Alaska": "wind",
            "what data do you have": "sources", "what is salinity?": "glossary", "best ice cream": "off_topic",
            "oxygen for fish": "data", "surface temprature in the pacfic": "data", "Show a map of ARGO floats": "coverage",
        }
        for prompt, intent in cases.items():
            self.assertEqual(parse_prompt(prompt).intent, intent, prompt)

    def test_depth(self):
        cases = {"surface temperature": (None, 10), "deep ocean temperature": (1000, None),
                 "salinity between 100 and 500 m": (100, 500), "temperature 100-200m": (100, 200),
                 "temperature below 1,000 meters": (1000, None), "salinity above 200 m": (None, 200),
                 "temperature at 500 m": (475, 525), "temperature below 2 km": (2000, None)}
        for prompt, depth in cases.items():
            q = parse_prompt(prompt)
            self.assertEqual((q.min_depth, q.max_depth), depth, prompt)

    def test_regions_time_and_charts(self):
        q = parse_prompt("compare salinity in the North Atlantic and Pacific over the last 3 days")
        self.assertEqual([r.name for r in q.regions], ["North Atlantic", "Pacific Ocean"])
        self.assertEqual((q.variable, q.days, q.wants_charts), ("salinity", 3, False))
        self.assertTrue(parse_prompt("show me a salinity chart").wants_charts)
        for prompt, years in {"ocean temperature in 2015": (2015, 2015), "salinity between 2005 and 2010": (2005, 2010),
                              "sea temperature since 1990": (1990, NOW.year), "ocean temperature in the 1980s": (1980, 1989),
                              "temperature at 2000 m": None}.items():
            self.assertEqual(parse_prompt(prompt).years, years, prompt)
        self.assertEqual(parse_prompt("surface temprature in the pacfic").regions[0].name, "Pacific Ocean")
        self.assertIsNone(glossary_term("what is the temperature in the Pacific"))
        self.assertIn("10°N, 70°E", parse_prompt("temperature at 10N 70E").regions[0].name)

    def test_follow_up(self):
        first = parse_prompt("surface temperature in the Indian Ocean")
        q = parse_prompt("what about salinity?", first)
        self.assertEqual((q.intent, q.variable, q.regions[0].name, q.max_depth), ("data", "salinity", "Indian Ocean", 10))
        q = parse_prompt("and in the Atlantic?", first)
        self.assertEqual((q.variable, q.regions[0].name), ("temperature", "Atlantic Ocean"))
        self.assertEqual(parse_prompt("what about rice prices?", first).intent, "off_topic")


class LiveData(unittest.TestCase):
    def test_quality_control(self):
        self.assertEqual(len(parse_profiles([profile("1_1", 0, 0, 20, qc=4)])), 3)
        self.assertTrue(parse_profiles([profile("1_1", 0, 0, 20, position_qc=9)]).empty)

    def store(self, folder, fetch):
        return ArgoStore(folder, Path(folder) / "none.parquet", fetch)

    def test_refresh_cache_and_corrections(self):
        temp = [20]

        def fetch(start, end):
            inside = start <= NOW - timedelta(hours=5) < end
            return parse_profiles([profile("1_1", 0, 0, temp[0])]) if inside else empty_frame()

        with tempfile.TemporaryDirectory() as folder:
            store = self.store(folder, fetch)
            self.assertEqual(store.snapshot()[1]["state"], "loading")
            store.refresh()
            self.assertEqual((len(store.snapshot()[0]), store.snapshot()[1]["state"]), (4, "live"))
            temp[0] = 21
            store.refresh()
            self.assertEqual((len(store.snapshot()[0]), store.snapshot()[0]["temperature"].max()), (4, 21))
            again = self.store(folder, fetch)
            again._load_cache()
            self.assertEqual(len(again.snapshot()[0]), 4)

    def test_failures_are_reported(self):
        def broken(start, end):
            raise ConnectionError
        with tempfile.TemporaryDirectory() as folder:
            store = self.store(folder, broken)
            store.refresh()
            self.assertEqual(store.snapshot()[1]["state"], "unavailable")
            store._live, store._last_refresh = FLEET, NOW - timedelta(hours=9)
            self.assertEqual(store.snapshot()[1]["state"], "stale")
            store.refresh()
            self.assertTrue(store.snapshot()[1]["incomplete"])


class Hazards(unittest.TestCase):
    ATOM = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Off Alaska</title><updated>2026-12-25T15:58:29Z</updated>'
            b'<summary><div><b>Category:</b> Warning<br/><b>Note:</b> * Danger <b>Definition:</b> x</div></summary>'
            b'<link rel="alternate" href="javascript:alert(1)"/></entry></feed>')

    def test_bulletin(self):
        b = hazards.parse_bulletin(self.ATOM, "C")
        self.assertEqual((b["category"], b["note"], b["url"]), ("Warning", "Danger", "https://www.tsunami.gov/"))

    def test_outage_is_never_reported_as_safe(self):
        cache.clear()
        with patch.object(hazards, "get", side_effect=ConnectionError):
            summary = hazards.hazard_report()["summary"]
        self.assertEqual(summary.count("unavailable"), 6)
        self.assertNotIn("None recorded", summary)
        self.assertNotIn("none listed", summary)

    def test_gdacs(self):
        item = ('<item><link>http://www.gdacs.org/report.aspx?x=1</link><g:eventtype>TC</g:eventtype><g:alertlevel>Red</g:alertlevel>'
                '<g:eventname>ZITA</g:eventname><g:todate>Fri, 25 Dec 2026 06:00:00 GMT</g:todate>'
                '<geo:Point><geo:lat>-15.3</geo:lat><geo:long>-148.9</geo:long></geo:Point></item>')
        xml = f'<rss xmlns:g="http://www.gdacs.org" xmlns:geo="http://www.w3.org/2003/01/geo/wgs84_pos#"><channel>{item}</channel></rss>'.encode()
        event = hazards.parse_gdacs(xml, "TC")[0]
        self.assertEqual((event["name"], event["level"], event["latitude"], event["url"]), ("ZITA", "Red", -15.3, "https://www.gdacs.org/report.aspx?x=1"))
        self.assertEqual(hazards.parse_gdacs(xml, "FL"), [])


class Datasets(unittest.TestCase):
    def test_dods_and_gaps(self):
        header = b"Dataset {\n GRID {\n ARRAY:\n Float64 sla[time = 1][latitude = 1][longitude = 2];\n MAPS:\n Float64 time[time = 1];\n Float32 latitude[latitude = 1];\n Float32 longitude[longitude = 2];\n } sla;\n} x;\n\nData:\n"
        body = b"".join(np.array([len(v)] * 2, ">u4").tobytes() + np.array(v, t).tobytes()
                        for v, t in (([0.5, -3.2767], ">f8"), ([0], ">f8"), ([10], ">f4"), ([20, 21], ">f4")))
        df = datasets.grid_frame(parse_dods(header + body), {"sla": "height"}, -3.2767)
        self.assertEqual((len(df), df["height"][0], df["longitude"][0]), (1, 0.5, 20))

    def test_currents_next_to_gaps_are_dropped(self):
        lat, lon = np.meshgrid([10.125, 11.125, 12.125], [179.125, -179.875, -178.875], indexing="ij")
        df = pd.DataFrame({"latitude": lat.ravel(), "longitude": lon.ravel()})
        self.assertEqual(datasets.away_from_gaps(df).to_numpy().tolist(), [[11.125, -179.875]])

    def test_text_formats(self):
        buoys = datasets.parse_buoys("#a\n#b\n46070 55.0 175.2 2026 12 28 04 10 MM 10.0 MM 10.8 12 MM MM 990.0 MM 3.0 MM MM MM MM\n")
        self.assertEqual((buoys["wave_height"][0], buoys["wind_speed"][0]), (10.8, 10.0))
        ice = datasets.parse_sea_ice("h\nh\n2026,    12,  26,     11.803,      0.000,\"['a', 'b']\"\n", "north")
        self.assertEqual(ice["extent"].tolist(), [11.803])
        level = datasets.parse_sea_level("# c\nyear,A,B\n1993.0,-20,\n2020.0,50,60\n")
        self.assertEqual(level["level"].tolist(), [-20, 55])

    def test_old_live_data_is_withheld(self):
        old = datasets.Dataset("x", "X", "P", "u", 1, None, "", max_age_hours=6)
        old.df = pd.DataFrame({"time": [pd.Timestamp(NOW - timedelta(hours=7))]})
        self.assertIsNone(old.frame())
        self.assertEqual(old.info()["state"], "out of date")

    def test_failed_download_keeps_the_last_copy(self):
        dataset = datasets.Dataset("x", "X", "P", "u", 1, lambda: 1 / 0, "")
        dataset.df = FLEET
        self.assertFalse(dataset.refresh())
        self.assertIs(dataset.frame(), FLEET)

    def test_polygons(self):
        self.assertEqual(region_wkt(get_region("japan")), "MULTIPOLYGON(((125 24,150 24,150 46,125 46,125 24)))")
        self.assertEqual(region_wkt(get_region("new_zealand")).count("180"), 5)


def blocked(*args, **kwargs):
    raise ConnectionError("tests are offline")


class Api(unittest.TestCase):
    """The whole API with no network: only sample floats and the bundled seed files."""

    def setUp(self):
        fake = ArgoStore(fetch=None)
        fake._live, fake._last_refresh = FLEET, NOW
        for patcher in (patch("app.api.store", fake), patch.object(main, "RATE_LIMIT", 0),
                        *(patch.object(module, "get", blocked) for module in (answers, hazards))):
            patcher.start()
            self.addCleanup(patcher.stop)
        for dataset in DATASETS.values():
            seed = datasets.SEED_DIR / f"{dataset.key}.parquet"
            dataset.df, dataset.fetched, dataset.error = pd.read_parquet(seed) if seed.exists() else None, None, None
        cache.clear()
        with patch("services.history.CACHE_DIR", datasets.SEED_DIR):
            sst_history.restore()
        self.store = fake
        self.client = TestClient(app)  # not entered, so background downloads never start

    def ask(self, prompt, session="t"):
        response = self.client.post("/chat", json={"prompt": prompt, "session_id": session})
        self.assertEqual(response.status_code, 200, (prompt, response.text))
        data = response.json()
        self.assertTrue({"summary", "sources", "tiles", "charts"} <= set(data), prompt)
        self.assertNotRegex(data["summary"], r"(nan|None)(?! recorded)", prompt)
        return data

    def test_regions_differ_and_pacific_crosses_date_line(self):
        self.assertEqual(self.ask("surface temperature in the Indian Ocean")["stats"]["mean_value"], 28)
        pacific = self.ask("surface temperature in the Pacific", "u")["stats"]
        self.assertEqual((pacific["floats"], pacific["mean_value"]), (3, 24.67))

    def test_charts_only_on_request(self):
        self.assertEqual(self.ask("salinity")["charts"], [])
        self.assertEqual(len(self.ask("show me a salinity chart")["charts"]), 3)
        self.assertEqual(len(self.ask("show a pressure map")["charts"]), 2)

    def test_empty_and_loading(self):
        self.assertIn("No float", self.ask("temperature in the Baltic")["summary"])
        self.store._live = empty_frame()
        for prompt in ("temperature", "argo floats map", "salinity in the Pacific", "ocean currents", "waves at sea", "oxygen"):
            self.assertIn("downloading", self.ask(prompt)["summary"], prompt)

    def test_every_topic_works_offline(self):
        for prompt in ("tides in San Francisco", "tides", "hurricanes", "floods", "tsunami", "co2 in 1990", "co2 in 1900", "sea level since 2010",
                       "sea level in 2020 in the Pacific", "arctic sea ice", "sea ice in 1950", "antarctic ice since 2000", "climate change",
                       "marine life near Japan", "coral bleaching", "marine heatwave", "wind", "hello", "what is argo", "what data do you have",
                       "how has the Atlantic warmed since 1950", "ocean temperature in 1700", "ocean temperature in 2090", "ocean temperature in 1998",
                       "salinity in 2015 in the Indian Ocean", "oxygen in 2012", "temperature at 500 m in 2015", "deep salinity trend"):
            self.ask(prompt, prompt)

    def test_history(self):
        warmed = self.ask("how has the Atlantic warmed since 1950")
        self.assertIn("warmed by", warmed["summary"])
        self.assertEqual(len(warmed["charts"]), 1)
        self.assertIn("2015", self.ask("salinity in 2015 in the Indian Ocean", "s")["summary"])
        self.assertIn("2012", self.ask("arctic sea ice", "i")["summary"])  # the record low

    def test_bad_input(self):
        for body in ({"prompt": ""}, {"prompt": "x" * 1001}, {}):
            self.assertEqual(self.client.post("/chat", json=body).status_code, 422)

    def test_rate_limit(self):
        with patch.object(main, "RATE_LIMIT", 2):
            self.assertEqual([main.allowed("a", 6000), main.allowed("a", 6001), main.allowed("a", 6002)], [True, True, False])
            self.assertTrue(main.allowed("b", 6003))
            self.assertTrue(main.allowed("a", 6060))

    def test_no_ai_services(self):
        code = "".join(p.read_text(encoding="utf-8").lower() for folder in ("app", "services") for p in Path(main.__file__).parent.joinpath(folder).glob("*.py"))
        for name in ("gemini", "openai", "anthropic", "api_key", "apikey"):
            self.assertNotIn(name, code)


class Archive(unittest.TestCase):
    def test_text_quality_flags(self):
        row = {"platform_number": 5903994, "cycle_number": 7, "direction": "A", "juld": "2014-06-06T14:44:25Z", "latitude": 8.9,
               "longitude": -105.3, "position_qc": "1", "pres_adjusted": 5, "temp_adjusted": 20, "psal_adjusted": 34,
               "pres_adjusted_qc": "1", "temp_adjusted_qc": "1", "psal_adjusted_qc": "2"}
        df = preprocess_argo.clean(pd.DataFrame([row, {**row, "pres_adjusted": 50, "psal_adjusted_qc": " "}]))
        self.assertEqual((len(df), df["profile"][0], df["basin"][0]), (1, "5903994_007", "Pacific"))


if __name__ == "__main__":
    unittest.main()
