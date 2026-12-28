# FloatChat

Ask questions about the ocean and get answers from live public data. FloatChat interprets questions itself: it uses no AI service and needs no API keys or accounts.

## Data

| Topic | Source | Coverage |
|---|---|---|
| Temperature, salinity, depth | ARGO floats via [Argovis](https://argovis.colorado.edu) | Global, latest 10 days, refreshed every 30 minutes |
| Oxygen, chlorophyll, nitrate, pH | ARGO floats via Argovis | Global, latest 10 days, a few hundred floats |
| Waves, wind, weather at sea | [NOAA NDBC](https://www.ndbc.noaa.gov) | Mostly North America, every 10 minutes |
| Surface currents, sea height | [NOAA CoastWatch](https://coastwatch.noaa.gov) | Global, daily |
| Coral heat stress, unusual warmth | [NOAA Coral Reef Watch](https://coralreefwatch.noaa.gov) | Global, daily |
| Sea surface temperature history | [NOAA ERSST v5](https://www.ncei.noaa.gov/products/extended-reconstructed-sst) | Global, monthly since 1900 |
| Sea ice | [NSIDC Sea Ice Index](https://nsidc.org/data/g02135) | Both poles, daily since 1978 |
| Sea level | [NOAA altimetry](https://www.star.nesdis.noaa.gov/socd/lsa/SeaLevelRise/) | Global mean since 1992 |
| CO₂ | [NOAA GML](https://gml.noaa.gov/ccgg/trends/) | Mauna Loa, monthly since 1958 |
| Tides | [NOAA CO-OPS](https://tidesandcurrents.noaa.gov) | US coasts and territories |
| Marine species | [OBIS](https://obis.org) | Global records |
| Tsunami bulletins, earthquakes | [NOAA](https://www.tsunami.gov), [USGS](https://earthquake.usgs.gov) | Global |
| Storms, floods, volcanoes | [GDACS](https://www.gdacs.org) | Global |
| ARGO archive | This project's own export | 686 profiles, 2002 to 2025 |

Historical records ship in `server/seed`, so those questions work even when a source is down. Live data that is too old is withheld, never shown as current.

"Live" means the latest published data. Float profiles usually appear within about a day, and satellite maps within one to three.

## Run it on your computer (Windows PowerShell)

```powershell
cd server
python -m venv venv
venv\Scripts\pip install -r requirements-dev.txt
venv\Scripts\python -m uvicorn main:app --port 8000
```

In a second terminal:

```powershell
cd client
npm install
npm run dev
```

Open http://localhost:5173. Requires Python 3.13 and Node 22.

## Deploy

The `Dockerfile` builds one container that serves the website and the API together. It runs on any host that accepts a Dockerfile and sets `PORT` (default 8000).

```
docker build -t floatchat .
docker run -p 8000:8000 floatchat
```

**Render:** push this repository to GitHub, then choose New > Blueprint and select it. `render.yaml` does the rest.

- Give it at least 512 MB of memory.
- Run one instance. Live data and follow-up context are held in memory.
- The host must allow outgoing HTTPS.
- No secrets are needed.

### Settings (all optional)

| Variable | Default | Purpose |
|---|---|---|
| `RATE_LIMIT_PER_MINUTE` | `30` | Questions per visitor per minute; `0` turns it off |
| `ARGO_WINDOW_DAYS` | `10` | Days of float data to hold. More days need more memory |
| `ARGO_REFRESH_MINUTES` | `30` | How often float data refreshes |
| `DATA_DIR` | `server/data/live` | Download cache. Safe to lose |
| `FORWARDED_ALLOW_IPS` | `*` in the container | Set to `127.0.0.1` if the container is exposed without a proxy |
| `ALLOWED_ORIGINS` | local dev addresses | Only if the website is hosted separately |
| `VITE_API_URL` (client build) | same address | Only if the website is hosted separately |

`GET /health` is for uptime checks. `GET /sources` shows the state of every dataset.

## Tests

```powershell
cd server; venv\Scripts\python -m unittest
cd client; npm run lint; npm run build
```

Tests run offline. GitHub Actions runs them on every push and also builds and starts the container.

## Updating the bundled history

`python build_seed.py` downloads newer copies into `server/seed`. The running app also updates them itself. `python preprocess_argo.py` rebuilds the ARGO archive from `server/data/1.txt`.
