from datetime import datetime, timezone

from fastapi import APIRouter

from app.models import ChatRequest
from services import answers, responder
from services.answers import result
from services.conversation import conversation_manager
from services.datasets import DATASETS
from services.hazards import hazard_report
from services.history import archive, sst_history
from services.live_data import store
from services.query_engine import GLOSSARY, filter_data, glossary_term, in_regions, parse_prompt

router = APIRouter()

ARGO = {"title": "ARGO temperature and salinity", "provider": "ARGO via Argovis", "url": "https://argovis.colorado.edu"}
STORED = {"heatwave": answers.heatwave, "coral": answers.coral, "waves": answers.waves_and_wind, "wind": answers.waves_and_wind,
          "sea_ice": answers.sea_ice, "co2": answers.co2, "sea_level": answers.sea_level, "climate": answers.climate}
FROM_FLOATS = ("temperature", "salinity", "pressure")


def past(query):
    """Answer about earlier years: the long surface record, or the ARGO archive for everything else."""
    if query.years and query.years[0] > datetime.now(timezone.utc).year:
        return result("I can't see the future: I only hold measurements, not forecasts.", kind="info")
    if query.variable == "temperature" and query.min_depth is None and (query.max_depth or 0) <= 50:
        found = answers.surface_history(query)
        if found:
            return found
    df = archive.frame()
    if df is None or query.variable not in df:
        return result(f"I have no historical record of {responder.label(query.variable)}, only the latest measurements. Ask again without the period to see those.", kind="info")
    rows = filter_data(df, query)
    if rows.empty:
        return result(f"My archive has no {responder.label(query.variable)} measurements for {responder.place(query)}{responder.depth_phrase(query)} in that period. "
                      "It holds 686 profiles from 2002 to 2025.", [answers.ARCHIVE_SOURCE], kind="info")
    first, last = rows["time"].min().year, rows["time"].max().year
    found = responder.measurements(rows, query, answers.ARCHIVE_SOURCE, f", {first}" if first == last else f", {first} to {last}")
    found["summary"] += "\n\nThis archive is a small sample and its floats drift, so it can't show a reliable trend."
    return found


def floats(query):
    """Answer from live float data."""
    if query.variable in FROM_FLOATS:
        df, status = store.snapshot()
        source = ARGO
    else:
        dataset = DATASETS[query.variable]
        df, info = dataset.frame(), dataset.info()
        source = answers.source(query.variable)
        status = {"state": "live" if df is not None else info["state"], "window_days": 10, "incomplete": False,
                  "last_refresh": None, "latest_profile": info["as_of"]}
    rows = filter_data(df, query) if df is not None else None
    if rows is None or rows.empty:
        return result(responder.no_data(query, status), kind="info")
    found = responder.coverage(rows, query, source) if query.intent == "coverage" else responder.measurements(rows, query, source)
    notes = responder.caveats(query, status)
    if notes:
        found["summary"] += f"\n\n{notes}"
    return found


def answer(prompt, query):
    if query.intent == "off_topic":
        return result(responder.OFF_TOPIC + responder.EXAMPLES, kind="info")
    if query.intent == "help":
        return result(responder.HELP + responder.EXAMPLES, kind="info")
    if query.intent == "glossary":
        return result(GLOSSARY[glossary_term(prompt)], kind="info")
    if query.intent == "sources":
        return answers.list_sources(store.snapshot()[1])
    if query.intent == "tides":
        return answers.tides(query, prompt)

    if query.intent in ("hazard", "storms"):
        text = prompt.lower()
        quakes = query.intent == "hazard" and "flood" not in text
        storms = query.intent == "storms" or any(w in text for w in ("flood", "disaster", "hazard"))
        found = hazard_report(query.regions, quakes, storms)
    elif query.intent == "marine_life":
        df, _ = store.snapshot()
        found = responder.marine_life(in_regions(df, query.regions), query, answers.species(query.regions), [answers.OBIS_SOURCE, ARGO])
    elif query.intent == "currents":
        found = answers.currents(query)
    elif query.intent in STORED:
        found = STORED[query.intent](query)
    elif query.years or query.wants_history:
        found = past(query)
    else:
        found = floats(query)
    if query.wants_forecast:
        found["summary"] += f"\n\n{responder.FORECAST}"
    return found


@router.post("/chat")
def chat(request: ChatRequest):
    session_id = request.session_id
    query = parse_prompt(request.prompt, conversation_manager.last_query(session_id))
    found = answer(request.prompt, query)
    conversation_manager.set_query(session_id, query)
    return found


@router.get("/status")
def status():
    """How fresh the live ARGO data is."""
    return store.snapshot()[1]


@router.get("/sources")
def sources():
    """Every background dataset and its state."""
    return [d.info() for d in [*DATASETS.values(), sst_history]]


@router.get("/health")
def health():
    """For the hosting platform: the server is up, whatever the state of the feeds."""
    return {"status": "ok"}
