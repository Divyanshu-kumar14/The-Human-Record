import os
import re
from pathlib import Path
from uuid import uuid4

import psycopg
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from backend import client_policy
from backend.review.api import router
from backend.publication.api import router as public_router
from backend.publication.corrections import router as corrections_router
from backend.publication.exports import router as exports_router
from backend.review.session import router as session_router
from backend.review.translations import router as translations_router

app = FastAPI(title="The Human Record")
app.include_router(router)
app.include_router(session_router)
app.include_router(public_router)
app.include_router(corrections_router)
app.include_router(exports_router)
app.include_router(translations_router)


@app.middleware("http")
async def review_headers(request, call_next):
    path = request.url.path
    current = client_policy.policy()
    response = client_policy.refusal(request, current)
    if response is None:
        response = await call_next(request)
    if path.startswith(("/internal/", "/review-auth/", "/v1/")):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "same-origin" if path.startswith("/review-auth/") else "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if path.startswith("/review-auth/"):
            response.headers["X-Frame-Options"] = "DENY"
        if "X-Request-ID" not in response.headers:
            response.headers["X-Request-ID"] = str(uuid4())
        if current is not None:
            response.headers["X-Tracker-Api-Version"] = client_policy.API_VERSION
            response.headers["X-Tracker-Environment"] = current[0]
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return JSONResponse(status_code=422, content={"detail": "invalid_request"})


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/healthz/ready")
def readiness():
    dsn = os.environ.get("READER_DATABASE_URL") or os.environ.get("REVIEW_DATABASE_URL")
    if not dsn:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    try:
        with psycopg.connect(dsn, connect_timeout=2) as db:
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL statement_timeout = '2s'")
            db.execute("SELECT 1").fetchone()
    except psycopg.Error:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ready"}


@app.get("/v1/compatibility")
def compatibility():
    current = client_policy.policy()
    if current is None:
        return JSONResponse({"detail": "client_policy_unavailable"}, status_code=503)
    environment, minimum = current
    return {"api_version": client_policy.API_VERSION, "environment": environment, "minimum_build": minimum}


_SPA_ROUTE = re.compile(r"^(records|records/[^/]+|methodology|corrections|review|not-found)?$")
_WEB_CSP = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; worker-src 'self' blob:; "
    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
)


def _static_headers() -> dict[str, str]:
    return {
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Robots-Tag": "noindex, nofollow",
        "Content-Security-Policy": _WEB_CSP,
    }


@app.get("/{full_path:path}", include_in_schema=False)
def static_web(full_path: str):
    web_dir = os.environ.get("STATIC_WEB_DIR", "").strip()
    if not web_dir:
        return JSONResponse({"detail": "not_found"}, status_code=404)
    if full_path in ("v1", "internal", "review-auth") or full_path.startswith(
        ("v1/", "internal/", "review-auth/")
    ) or any(part.startswith(".") for part in full_path.split("/") if part):
        return JSONResponse({"detail": "not_found"}, status_code=404)
    root = Path(web_dir).resolve()
    index = root / "index.html"
    if not index.is_file():
        return JSONResponse({"detail": "not_found"}, status_code=404)
    if _SPA_ROUTE.fullmatch(full_path):
        return FileResponse(index, headers=_static_headers())
    candidate = (root / full_path).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        return JSONResponse({"detail": "not_found"}, status_code=404)
    return FileResponse(candidate, headers=_static_headers())
