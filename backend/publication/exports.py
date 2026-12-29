"""Disclosure-approved, revocable downloads of the current reader projection."""

import csv
from datetime import date, timedelta
from io import StringIO
from unicodedata import category, normalize
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb

from backend.client_policy import REVIEW_PREFIX
from backend.review.api import Authorization, execute
from backend.review.store import audit
from contracts.generate_reader import SCHEMAS, verify, verify_period

router = APIRouter(prefix=REVIEW_PREFIX + "/exports")
ROW_LIMIT = 20
COLUMNS = (
    "export_schema_version", "methodology_version", "public_id", "revision", "region",
    "event_start", "event_end", "event_precision", "harm_types", "support_labels", "contention_labels",
)
PROJECTION = """
    SELECT public_id, revision, payload->'summary' AS summary,
           payload->>'methodology_version' AS methodology
    FROM reader.current_records WHERE NOT withdrawn AND payload IS NOT NULL
"""


def csv_cell(value):
    if value is None:
        return ""
    value = str(value)
    for char in normalize("NFKC", value):
        if char in "\t\r\n=+-@":
            return "'" + value
        if not char.isspace() and category(char) not in ("Cc", "Cf"):
            break
    return value


def projection_versions(rows, methodology):
    if not methodology or any(row["methodology"] != methodology for row in rows):
        raise HTTPException(503, "export_projection_unavailable")
    versions = {}
    for row in rows:
        summary = row["summary"]
        verify(SCHEMAS["IncidentSummary"], summary, "export summary")
        verify_period(summary["event_period"])
        if row["public_id"] != summary["id"]:
            raise HTTPException(503, "export_projection_unavailable")
        versions[row["public_id"]] = row["revision"]
    return versions


def render_csv(rows):
    output = StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(COLUMNS)
    for row in rows:
        summary = row["summary"]
        period = summary["event_period"]
        writer.writerow(map(csv_cell, (
            1, row["methodology"], row["public_id"], row["revision"], summary["region"],
            period["start"], period["end"], period["precision"], "|".join(summary["harm_types"]),
            "|".join(summary["support_labels"]), "|".join(summary["contention_labels"]),
        )))
    return output.getvalue()


def approved_scope(request):
    params = request.query_params
    if set(params) != {"region", "from", "to"} or len(params.multi_items()) != 3:
        raise HTTPException(422, "invalid_export_filters")
    region = params["region"]
    try:
        start, end = (date.fromisoformat(params[key]) for key in ("from", "to"))
        if (not region.strip() or not region.isprintable() or len(region) > 80
                or start.isoformat() != params["from"] or end.isoformat() != params["to"]
                or not 0 <= (end - start).days <= 30):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "invalid_export_filters") from None
    return region, start, end


def reserve(db, approval_id):
    return db.execute("""
        UPDATE evidence.export_approvals
        SET rate_count = CASE WHEN rate_window <= now() - interval '60 seconds' THEN 1 ELSE rate_count + 1 END,
            rate_window = CASE WHEN rate_window <= now() - interval '60 seconds' THEN now() ELSE rate_window END
        WHERE approval_id=%s AND (rate_window <= now() - interval '60 seconds' OR rate_count < 5)
        RETURNING approval_id
        """, (approval_id,)).fetchone()


def limited():
    return JSONResponse({"detail": "export_rate_limited"}, status_code=429, headers={"Retry-After": "60"})


def current_methodology(db):
    # Hold the shared publication fence until the manifest or response is committed.
    if db.execute("SELECT paused FROM evidence.publication_control FOR SHARE").fetchone()["paused"]:
        raise HTTPException(503, "export_unavailable")
    row = db.execute("SELECT payload->>'version' AS version FROM reader.methodology").fetchone()
    return row["version"] if row else None


@router.post("")
def create(request: Request, authorization: Authorization):
    def work(db, actor):
        region, start, end = approved_scope(request)
        approval = db.execute("""
            SELECT approval_id, expires_at FROM evidence.export_approvals
            WHERE actor_id=%s AND revoked_at IS NULL AND approved_at <= clock_timestamp()
              AND expires_at > clock_timestamp() AND region=%s AND starts_on=%s AND ends_on=%s
            FOR UPDATE
            """, (actor["actor_id"], region, start, end)).fetchone()
        if not approval:
            raise HTTPException(403, "export_approval_required")
        if not reserve(db, approval["approval_id"]):
            return limited()
        methodology = current_methodology(db)
        rows = db.execute(PROJECTION + """
            AND payload#>>'{summary,region}' = %s
            AND payload#>>'{summary,event_period,start}' >= %s
            AND payload#>>'{summary,event_period,end}' <= %s
            ORDER BY public_id LIMIT %s
            """, (region, start.isoformat(), end.isoformat(), ROW_LIMIT + 1)).fetchall()
        if len(rows) > ROW_LIMIT:
            return JSONResponse({"detail": "export_scope_too_large"}, status_code=409)
        if not rows:
            return JSONResponse({"detail": "no_export_records"}, status_code=404)
        revisions = projection_versions(rows, methodology)
        now = db.execute("SELECT clock_timestamp() AS at").fetchone()["at"]
        expires = min(approval["expires_at"], actor["expires_at"], now + timedelta(minutes=15))
        if expires <= now:
            raise HTTPException(403, "export_approval_required")
        export_id = uuid4()
        db.execute("""
            INSERT INTO evidence.restricted_exports
                (export_id,approval_id,methodology_version,record_revisions,generated_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s)
            """, (export_id, approval["approval_id"], methodology, Jsonb(revisions), now, expires))
        audit(db, actor["actor_id"], "publisher", "export_generated", "disclosure_approval", export_id)
        return JSONResponse({"export_id": str(export_id), "expires_at": expires.isoformat(),
                             "methodology_version": methodology, "rows": len(rows)}, status_code=201)

    return execute(authorization, "publisher", "export_generate", work=work)


def owned_export(db, export_id, actor_id):
    result = db.execute("""
        SELECT e.*, a.revoked_at AS approval_revoked,
               LEAST(e.expires_at, a.expires_at) AS active_until
        FROM evidence.restricted_exports e JOIN evidence.export_approvals a USING (approval_id)
        WHERE e.export_id=%s AND a.actor_id=%s FOR UPDATE OF a, e
        """, (export_id, actor_id)).fetchone()
    if not result:
        raise HTTPException(404, "export_not_found")
    return result


def revoke(db, actor_id, export_id, reason):
    if db.execute("""
        UPDATE evidence.restricted_exports SET revoked_at=clock_timestamp()
        WHERE export_id=%s AND revoked_at IS NULL RETURNING export_id
        """, (export_id,)).fetchone():
        audit(db, actor_id, "publisher", "export_revoked", reason, export_id)


@router.get("/{export_id}")
def download(export_id: UUID, request: Request, authorization: Authorization):
    def work(db, actor):
        if request.query_params:
            raise HTTPException(422, "invalid_export_filters")
        actor_id = actor["actor_id"]
        export = owned_export(db, export_id, actor_id)
        active_until = min(export["active_until"], actor["expires_at"])
        now = db.execute("SELECT clock_timestamp() AS at").fetchone()["at"]
        if now >= active_until or export["revoked_at"] or export["approval_revoked"]:
            revoke(db, actor_id, export_id, "export_expired_or_revoked")
            return JSONResponse({"detail": "export_revoked"}, status_code=410)
        if not reserve(db, export["approval_id"]):
            return limited()
        methodology = current_methodology(db)
        expected = export["record_revisions"]
        rows = db.execute(PROJECTION + " AND public_id=ANY(%s) ORDER BY public_id", (list(expected),)).fetchall()
        if (methodology != export["methodology_version"]
                or {row["public_id"]: row["revision"] for row in rows} != expected):
            revoke(db, actor_id, export_id, "projection_changed")
            return JSONResponse({"detail": "export_revoked"}, status_code=410)
        projection_versions(rows, methodology)
        csv_data = render_csv(rows)
        availability = db.execute("""
            SELECT clock_timestamp() AS at, count(*) AS visible FROM reader.current_records
            WHERE public_id=ANY(%s) AND NOT withdrawn AND payload IS NOT NULL
            """, (list(expected),)).fetchone()
        if availability["at"] >= active_until or availability["visible"] != len(expected):
            revoke(db, actor_id, export_id, "export_expired_or_revoked")
            return JSONResponse({"detail": "export_revoked"}, status_code=410)
        audit(db, actor_id, "publisher", "export_downloaded", "disclosure_approval", export_id)
        return Response(csv_data, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="restricted-{export_id}.csv"'})

    return execute(authorization, "publisher", "export_download", entity=export_id, work=work)


@router.delete("/{export_id}")
def delete(export_id: UUID, request: Request, authorization: Authorization):
    def work(db, actor):
        if request.query_params:
            raise HTTPException(422, "invalid_export_filters")
        owned_export(db, export_id, actor["actor_id"])
        revoke(db, actor["actor_id"], export_id, "publisher_revoked")
        return Response(status_code=204)

    return execute(authorization, "publisher", "export_revoke", entity=export_id, work=work)
