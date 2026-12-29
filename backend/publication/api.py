"""Read-only, bounded public projection endpoints."""

import base64
import binascii
import json
import os
import re
from datetime import date
from uuid import uuid4

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row

from backend.review.store import digest
from contracts.generate_reader import SCHEMAS, verify

router = APIRouter(prefix="/v1")
PUBLIC_ID = re.compile(r"^r_[a-z0-9]{16}$")
FILTERS = {
    "harm_type": {"killed", "injured", "missing", "displaced", "other"},
    "support": {"single_origin", "independently_corroborated", "insufficient_evidence", "not_assessed"},
    "contention": {"no_conflict_identified", "disputed", "incomparable"},
}


def error(status, code):
    request_id = uuid4().hex
    return JSONResponse(status_code=status, content={"code": code, "request_id": request_id},
                        headers={"X-Request-ID": request_id})


def read(work):
    dsn = os.environ.get("READER_DATABASE_URL")
    if not dsn:
        return error(503, "unavailable")
    try:
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=3) as db:
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL statement_timeout = '3s'")
            return work(db)
    except (psycopg.Error, ValueError, KeyError, TypeError):
        return error(503, "unavailable")


def parse_filters(request):
    params = request.query_params
    keys = {"q", "region", "from", "to", "cursor", "limit", *FILTERS}
    if any(k not in keys or len(params.getlist(k)) != 1 for k in params):
        raise ValueError
    values = dict(params)
    cursor = values.pop("cursor", None)
    limit = int(values.pop("limit", "20"))
    if not 1 <= limit <= 50 or any(not v.strip() or not v.isprintable() for v in values.values()):
        raise ValueError
    if len(values.get("q", "")) > 100 or len(values.get("region", "")) > 80:
        raise ValueError
    for k, allowed in FILTERS.items():
        if k in values and values[k] not in allowed:
            raise ValueError
    for k in ("from", "to"):
        if k in values and date.fromisoformat(values[k]).isoformat() != values[k]:
            raise ValueError
    if values.get("from", "") > values.get("to", "9999-12-31"):
        raise ValueError
    binding = digest(values)
    last = ""
    if cursor is not None:
        if not 1 <= len(cursor) <= 256 or not re.fullmatch(r"[A-Za-z0-9_-]+", cursor):
            raise ValueError
        last, saved = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(last, str) or not PUBLIC_ID.fullmatch(last) or saved != binding:
            raise ValueError
    return values, limit, last, binding


@router.get("/incidents")
def incidents(request: Request):
    try:
        values, limit, last, binding = parse_filters(request)
    except (ValueError, TypeError, binascii.Error):
        return error(422, "invalid_request")
    clauses, args = ["NOT withdrawn", "payload IS NOT NULL", "public_id>%s"], [last]
    if "q" in values:
        clauses.append("strpos(lower(concat(payload#>>'{summary,title}', ' ', payload#>>'{summary,region}', ' ', payload#>>'{summary,harm_types}')),lower(%s))>0")
        args.append(values["q"])
    if "region" in values:
        clauses.append("payload#>>'{summary,region}' = %s")
        args.append(values["region"])
    for key, field in (("harm_type", "harm_types"), ("support", "support_labels"), ("contention", "contention_labels")):
        if key in values:
            clauses.append(f"payload#>'{{summary,{field}}}' ? %s")
            args.append(values[key])
    if "from" in values:
        clauses.append("COALESCE(payload#>>'{summary,event_period,end}',payload#>>'{summary,event_period,start}') >= %s")
        args.append(values["from"])
    if "to" in values:
        clauses.append("payload#>>'{summary,event_period,start}' <= %s")
        args.append(values["to"])

    def fetch(db):
        method = db.execute("SELECT payload FROM reader.methodology").fetchone()
        if not method:
            return error(503, "unavailable")
        rows = db.execute("SELECT public_id,payload->'summary' AS summary,payload->>'methodology_version' AS policy FROM reader.current_records WHERE "
                          + " AND ".join(clauses) + " ORDER BY public_id LIMIT %s", (*args, limit + 1)).fetchall()
        rows = [r for r in rows if r["summary"] is not None]
        if any(r["policy"] != method["payload"]["version"] for r in rows):
            return error(503, "unavailable")
        next_cursor = None
        if len(rows) > limit:
            next_cursor = base64.urlsafe_b64encode(json.dumps([rows[limit-1]["public_id"], binding]).encode()).decode().rstrip("=")
        page = {"items": [r["summary"] for r in rows[:limit]], "next_cursor": next_cursor,
                "methodology_version": method["payload"]["version"]}
        verify(SCHEMAS["IncidentPage"], page, "reader page")
        return page
    return read(fetch)


@router.get("/incidents/{public_id}")
def detail(public_id: str, request: Request):
    if request.query_params:
        return error(422, "invalid_request")
    if not PUBLIC_ID.fullmatch(public_id):
        return error(404, "not_found")

    def fetch(db):
        row = db.execute("SELECT withdrawn,payload FROM reader.current_records WHERE public_id=%s", (public_id,)).fetchone()
        if not row:
            return error(404, "not_found")
        if row["withdrawn"] or row["payload"] is None:
            return error(410, "withdrawn")
        verify(SCHEMAS["IncidentDetail"], row["payload"], "reader detail")
        return row["payload"]
    return read(fetch)


@router.get("/methodology")
def methodology(request: Request):
    if request.query_params:
        return error(422, "invalid_request")

    def fetch(db):
        row = db.execute("SELECT payload FROM reader.methodology").fetchone()
        if not row:
            return error(503, "unavailable")
        payload = row["payload"]
        if payload.get("coverage") == "Coverage is limited to explicitly reviewed and published records.":
            payload = {
                **payload,
                "coverage": (
                    "Published coverage is English-only and limited to explicitly reviewed records. "
                    "Spanish and French translations are in fictional evaluation. Any language expansion will disclose "
                    "the change in sources, places and reporting periods."
                ),
            }
        verify(SCHEMAS["Methodology"], payload, "reader methodology")
        return payload
    return read(fetch)
