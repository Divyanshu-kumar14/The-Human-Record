from uuid import uuid4

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend.review.api import router

app = FastAPI(title="The Human Record")
app.include_router(router)


@app.middleware("http")
async def review_headers(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/internal/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Request-ID"] = str(uuid4())
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return JSONResponse(status_code=422, content={"detail": "invalid_request"})


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}
