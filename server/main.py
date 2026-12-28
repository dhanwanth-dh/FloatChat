import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import router
from services.datasets import DATASETS, Refresher
from services.history import sst_history
from services.live_data import store

RATE_LIMIT = int(os.getenv("RATE_LIMIT_PER_MINUTE", "30"))  # questions per visitor; 0 turns it off
CLIENT_DIR = Path(os.getenv("CLIENT_DIR", Path(__file__).resolve().parent.parent / "client" / "dist"))
datasets = Refresher([*DATASETS.values(), sst_history])


@asynccontextmanager
async def lifespan(_app):
    store.start()  # both return at once; downloads run in background threads
    datasets.start()
    yield
    store.stop()
    datasets.stop()


app = FastAPI(title="FloatChat API", lifespan=lifespan)
_hits, _hits_lock = {}, threading.Lock()


def allowed(client, now=None):
    """Fixed one-minute window per client address."""
    minute = int((now or time.time()) // 60)
    with _hits_lock:
        if _hits.get("minute") != minute:
            _hits.clear()
            _hits["minute"] = minute
        _hits[("ip", client)] = _hits.get(("ip", client), 0) + 1
        return _hits[("ip", client)] <= RATE_LIMIT


@app.middleware("http")
async def protect(request, call_next):
    if RATE_LIMIT and request.method == "POST" and not allowed(request.client.host if request.client else "unknown"):
        return JSONResponse({"detail": "Too many questions. Please wait a minute."}, 429, {"Retry-After": "60"})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.url.path.startswith("/assets/"):  # file names contain a content hash
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


app.add_middleware(GZipMiddleware, minimum_size=2000)
# Only needed when the website is hosted on a different address from this server.
origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip().rstrip("/") for origin in origins.split(",") if origin.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)
app.include_router(router)

if (CLIENT_DIR / "index.html").exists():
    app.mount("/", StaticFiles(directory=CLIENT_DIR, html=True), name="client")
else:
    @app.get("/")
    def root():
        return {"status": "FloatChat backend running"}
