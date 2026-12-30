"""TRYWEEX application entry point: uvicorn app.main:app"""
import hashlib
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import agents, db, platform, runner, scheduler
from .api import admin, public
from .config import BASE_DIR, settings
from .engine import WorkflowError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("tryweex")
STATIC = BASE_DIR / "static"
_hits: dict[str, list] = {}  # key -> [minute, count]; per process


def over_limit(key: str) -> bool:
    minute = int(time.time() // 60)
    if len(_hits) > 5000:
        # Expire old minute buckets first; retain active entries instead of
        # clearing every client's counter at once.
        _hits.update({k: v for k, v in _hits.items() if v[0] == minute})
        if len(_hits) > 5000:
            _hits.clear()
    slot = _hits.get(key)
    if not slot or slot[0] != minute:
        slot = _hits[key] = [minute, 0]
    slot[1] += 1
    return settings.rate_limit > 0 and slot[1] > settings.rate_limit


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    runner.recover_interrupted()
    agents.recover_interrupted()
    scheduler.start()
    if not settings.admin_token:
        logger.warning("ADMIN_TOKEN is not set. The app stays locked until you set it.")
    yield
    scheduler.stop()


app = FastAPI(title="TRYWEEX", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

if settings.allowed_origins:
    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins,
                       allow_methods=["GET", "POST", "PUT", "DELETE"],
                       allow_headers=["Authorization", "Content-Type"])


@app.middleware("http")
async def guard(request: Request, call_next):
    host = request.headers.get("host", "").rsplit(":", 1)[0].lower()
    allowed = settings.allowed_hosts
    # /healthz is exempt so the platform health check cannot be locked out.
    if request.url.path != "/healthz" and "*" not in allowed and host not in [h.lower() for h in allowed]:
        return JSONResponse({"detail": "Host not allowed. Check ALLOWED_HOSTS."}, status_code=400)
    length = request.headers.get("content-length", "0")
    if length.isdigit() and int(length) > 6 * 1024 * 1024:
        return JSONResponse({"detail": "Request too large."}, status_code=413)
    if request.url.path.startswith("/api"):
        who = request.headers.get("authorization") or (request.client.host if request.client else "")
        if over_limit(hashlib.sha256(who.encode()).hexdigest()):
            return JSONResponse({"detail": "Too many requests. Wait a minute."}, status_code=429,
                                headers={"Retry-After": "60"})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src 'self' data:; script-src 'self'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'")
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    else:  # make browsers check for new pages and scripts after an update
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(WorkflowError)
async def workflow_error(request: Request, exc: WorkflowError):
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    logger.error("Unhandled error on %s", request.url.path, exc_info=exc)
    return JSONResponse({"detail": "Something went wrong on the server."}, status_code=500)


app.include_router(public)
app.include_router(admin)
app.include_router(platform.public)
app.include_router(platform.router)


@app.get("/")
async def landing():
    return FileResponse(STATIC / "index.html")


@app.get("/app")
async def application():
    return FileResponse(STATIC / "app.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
