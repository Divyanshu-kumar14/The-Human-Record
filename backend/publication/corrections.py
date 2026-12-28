"""Staff-gated, write-only intake for private correction reports."""

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from .api import PUBLIC_ID

router = APIRouter(prefix="/v1")
RetryKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def intake_dsn():
    dsn = os.environ.get("CORRECTION_DATABASE_URL")
    now = datetime.now(timezone.utc)
    try:
        end = datetime.fromisoformat(os.environ.get("CORRECTION_INTAKE_UNTIL", ""))
        if dsn and end.tzinfo is not None and now < end <= now + timedelta(days=1):
            return dsn
    except ValueError:
        pass
    raise HTTPException(503, "intake_unavailable")


async def submission(request: Request, _: Annotated[str, Depends(intake_dsn)]):
    if (request.query_params or request.headers.get("content-encoding", "identity") != "identity"
            or request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/json"):
        raise HTTPException(422, "invalid_correction")
    data = bytearray()
    try:
        async for chunk in request.stream():
            if len(data) + len(chunk) > 8192:
                raise HTTPException(413, "correction_too_large")
            data.extend(chunk)
        body = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError, ClientDisconnect):
        raise HTTPException(422, "invalid_correction") from None
    if not isinstance(body, dict) or body.keys() != {"public_id", "description", "urgent"}:
        raise HTTPException(422, "invalid_correction")
    record, message, urgent = body["public_id"], body["description"], body["urgent"]
    if not isinstance(record, str) or not PUBLIC_ID.fullmatch(record) or type(urgent) is not bool:
        raise HTTPException(422, "invalid_correction")
    if not isinstance(message, str):
        raise HTTPException(422, "invalid_correction")
    message = message.replace("\r\n", "\n").strip()
    if not 10 <= len(message) <= 800 or any(
        c in "<>" or (c != "\n" and not c.isprintable()) for c in message
    ):
        raise HTTPException(422, "invalid_correction")
    return record, message, urgent


@router.get("/corrections")
def status():
    try:
        with psycopg.connect(intake_dsn(), connect_timeout=3) as db:
            db.execute("SET LOCAL statement_timeout = '3s'")
            enabled, = db.execute("SELECT evidence.correction_staffed()").fetchone()
            return {"enabled": enabled}
    except (HTTPException, psycopg.Error):
        return {"enabled": False}


@router.post("/corrections", status_code=202)
def submit(key: RetryKey, data: Annotated[tuple, Depends(submission)]):
    record, message, urgent = data
    try:
        # Recheck the staffed window after reading the request body.
        with psycopg.connect(intake_dsn(), connect_timeout=3) as db:
            db.execute("SET LOCAL statement_timeout = '3s'")
            status_code, reference = db.execute(
                "SELECT status, reference FROM evidence.submit_correction(%s,%s,%s,%s)",
                (key, record, message, urgent),
            ).fetchone()
    except psycopg.Error:
        raise HTTPException(503, "intake_unavailable") from None
    if status_code == 202:
        return {"reference": reference}
    if status_code == 429:
        return JSONResponse({"detail": "correction_rate_limited"}, status_code=429, headers={"Retry-After": "60"})
    raise HTTPException(status_code, "correction_retry_conflict" if status_code == 409 else "intake_unavailable")
