from uuid import uuid4

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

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
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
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


@app.get("/v1/compatibility")
def compatibility():
    current = client_policy.policy()
    if current is None:
        return JSONResponse({"detail": "client_policy_unavailable"}, status_code=503)
    environment, minimum = current
    return {"api_version": client_policy.API_VERSION, "environment": environment, "minimum_build": minimum}
