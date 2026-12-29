import argparse
import json
import os
import signal
import sys
import time
from datetime import date, datetime
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .ingestion import gdelt, hdx, monitor
from .ingestion.feed import IngestionError
from .ingestion.queue import list_dead_letters, replay, schedule, work_once
from .ingestion.store import (
    approve_text, import_url, load_source, manual_import, mark_citation_unavailable, max_payload, pause_source, purge_expired, require_active,
)


def parser():
    cli = argparse.ArgumentParser(description="Trusted operator commands for evidence ingestion")
    commands = cli.add_subparsers(dest="command", required=True)
    for name in ("schedule", "work-once", "monitor-once", "list-dead", "source-list"):
        commands.add_parser(name)
    loop = commands.add_parser("run-loop")
    loop.add_argument("--interval", type=int, default=30)
    loop.add_argument("--max-cycles", type=int, default=0)
    reg = commands.add_parser("source-register")
    reg.add_argument("source_id")
    reg.add_argument("--organization", required=True)
    reg.add_argument("--connector", choices=("fixture", "manual", "rss", "api"), required=True)
    reg.add_argument("--policy-version", required=True)
    reg.add_argument("--owner", required=True)
    reg.add_argument("--host", action="append", default=[])
    reg.add_argument("--content-type", action="append", default=[])
    reg.add_argument("--feed-url")
    reg.add_argument("--api-endpoint")
    reg.add_argument("--license-spdx")
    reg.add_argument("--permission-ref")
    reg.add_argument("--permission-expires-at", type=datetime.fromisoformat)
    reg.add_argument("--approved-by")
    reg.add_argument("--attribution")
    reg.add_argument("--retention-class", choices=("none", "internal", "restricted"), default="internal")
    reg.add_argument("--retention-days", type=int, default=30)
    reg.add_argument("--max-bytes", type=int, default=1048576)
    reg.add_argument("--poll-interval", type=int, default=3600)
    reg.add_argument("--external-processing-allowed", action="store_true")
    reg.add_argument("--public-citation-allowed", action="store_true")
    reg.add_argument("--redistribution-allowed", action="store_true")
    reg.add_argument("--quotation-allowed", action="store_true")
    reg.add_argument("--activate", action="store_true")
    imp_url = commands.add_parser("import-url")
    imp_url.add_argument("source_id")
    imp_url.add_argument("url")
    imp_url.add_argument("--language", default="en")
    imp_url.add_argument("--content-type", choices=("text/plain", "application/pdf"), default="text/plain")
    imp_url.add_argument("--published-on", type=date.fromisoformat)
    imp_pdf = commands.add_parser("import-pdf")
    imp_pdf.add_argument("source_id")
    imp_pdf.add_argument("file", type=Path)
    imp_pdf.add_argument("reference")
    imp_pdf.add_argument("--language", required=True)
    imp_pdf.add_argument("--screened", action="store_true", required=True)
    imp_pdf.add_argument("--published-on", type=date.fromisoformat)
    imp_pdf.add_argument("--citation")
    for name in ("source-enable", "source-disable"):
        commands.add_parser(name).add_argument("source_id")
    gd = commands.add_parser("gdelt-discover")
    gd.add_argument("source_id")
    gd.add_argument("--query", default="civilian casualties")
    gd.add_argument("--timespan", default="24h")
    gd.add_argument("--max-records", type=int, default=10)
    hx = commands.add_parser("hdx-sync")
    hx.add_argument("source_id")
    hx.add_argument("--query", action="append", default=[])
    hx.add_argument("--rows", type=int, default=10)
    commands.add_parser("replay").add_argument("job_id", type=int)
    followup = commands.add_parser("complete-followup")
    followup.add_argument("job_id", type=int)
    followup.add_argument("--reviewed", action="store_true", required=True,
                          help="Attest that the owner investigated the change and routed the affected revisions")
    for name in ("import-text", "approve-text", "pause-source", "citation-unavailable", "purge-expired", "monitor-citation"):
        command = commands.add_parser(name)
        command.add_argument("source_id")
        if name in ("import-text", "approve-text"):
            command.add_argument("file", type=Path)
            command.add_argument("--screened", action="store_true", required=True,
                                 help="Attest that the exact text is permitted and safe to retain for review")
            command.add_argument("--language", required=True)
            command.add_argument("--citation")
        if name in ("import-text", "citation-unavailable", "monitor-citation"):
            command.add_argument("reference")
        if name == "monitor-citation":
            command.add_argument("--reviewed", action="store_true", required=True,
                                 help="Attest current exact report, permitted HTTPS access and source approval")
        if name == "import-text":
            command.add_argument("--published-on", type=date.fromisoformat)
        if name == "approve-text":
            command.add_argument("version_id", type=UUID)
        if name == "pause-source":
            command.add_argument("--reason", choices=("operator_pause", "permission_revoked"), required=True)
    return cli


def execute(dsn: str, args):
    if args.command == "work-once":
        return work_once(dsn)
    if args.command == "monitor-once":
        return monitor.work_once(dsn)
    if args.command == "run-loop":
        stopping = False
        def _stop(_sig, _frame):
            nonlocal stopping
            stopping = True
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        cycles = 0
        while not stopping and (args.max_cycles == 0 or cycles < args.max_cycles):
            with psycopg.connect(dsn, row_factory=dict_row) as db:
                schedule(db)
            work_once(dsn)
            monitor.work_once(dsn)
            cycles += 1
            if not stopping and (args.max_cycles == 0 or cycles < args.max_cycles):
                time.sleep(max(1, args.interval))
        return f"completed_cycles={cycles}"
    if args.command == "gdelt-discover":
        with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as db:
            source = load_source(db, args.source_id)
            require_active(source)
            meta = source.get("source_metadata") if isinstance(source.get("source_metadata"), dict) else {}
            return json.dumps(gdelt.discover(
                db, source, query=args.query, timespan=args.timespan,
                max_records=args.max_records, allowed_domains=meta.get("publisher_allowlist"),
            ), default=str, indent=2)
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        if args.command == "source-enable":
            db.execute("UPDATE evidence.source_registry SET state='active' WHERE source_id=%s", (args.source_id,))
            return f"enabled {args.source_id}"
        if args.command == "source-disable":
            db.execute("UPDATE evidence.source_registry SET state='disabled' WHERE source_id=%s", (args.source_id,))
            return f"disabled {args.source_id}"
        if args.command == "hdx-sync":
            source = load_source(db, args.source_id)
            require_active(source)
            queries = args.query or list(hdx.DEFAULT_HDX_QUERIES)
            total = 0
            for q in queries[:10]:
                datasets = hdx.search_datasets(q, rows=args.rows, max_bytes=max_payload(source))
                total += hdx.store_datasets(db, source["source_id"], datasets)
            db.execute("UPDATE evidence.source_registry SET last_sync_at=clock_timestamp(), last_error=NULL, retry_count=0 WHERE source_id=%s", (source["source_id"],))
            return json.dumps({"synced": total, "queries": queries[:10]})
        if args.command == "schedule":
            return schedule(db)
        if args.command == "list-dead":
            return json.dumps(list_dead_letters(db), default=str, indent=2)
        if args.command == "source-list":
            rows = db.execute("""
                SELECT source_id, organization, connector_type, state, policy_version, license_spdx,
                       redistribution_allowed, quotation_allowed, external_processing_allowed,
                       public_citation_allowed, permission_expires_at, last_sync_at, last_error, retry_count
                FROM evidence.source_registry ORDER BY source_id
                """).fetchall()
            return json.dumps(rows, default=str, indent=2)
        if args.command == "source-register":
            state = "active" if args.activate else "disabled"
            db.execute("""
                INSERT INTO evidence.source_registry (
                    source_id, organization, connector_type, policy_version, state,
                    approved_hosts, allowed_content_types, max_bytes, min_poll_interval_seconds,
                    retention_class, retention_days, permission_reference, permission_expires_at,
                    attribution_requirements, external_processing_allowed, public_citation_allowed,
                    redistribution_allowed, quotation_allowed, license_spdx,
                    owner, approved_by, reviewed_at, feed_url, api_endpoint
                ) VALUES (
                    %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    CASE WHEN %s IS NOT NULL THEN clock_timestamp() END,%s,%s
                )
                """, (
                args.source_id, args.organization, args.connector, args.policy_version, state,
                args.host, args.content_type, args.max_bytes, args.poll_interval,
                args.retention_class, args.retention_days, args.permission_ref, args.permission_expires_at,
                args.attribution, args.external_processing_allowed, args.public_citation_allowed,
                args.redistribution_allowed, args.quotation_allowed, args.license_spdx,
                args.owner, args.approved_by, args.approved_by, args.feed_url, args.api_endpoint,
            ))
            return f"registered {args.source_id} ({state})"
        if args.command == "import-url":
            source = load_source(db, args.source_id)
            version_id, reason = import_url(db, source, args.url, args.language,
                                            args.published_on, args.content_type)
            return f"{version_id} {reason or 'pending_screening'}"
        if args.command == "import-pdf":
            source = load_source(db, args.source_id)
            require_active(source)
            with args.file.open("rb") as file:
                body = file.read(max_payload(source) + 1)
            version_id, reason = manual_import(db, source, args.reference, body, args.language,
                                               args.published_on, args.citation, content_type="application/pdf")
            return f"{version_id} {reason or 'screened'}"
        if args.command == "replay":
            return "queued" if replay(db, args.job_id) else "not_replayable"
        if args.command == "complete-followup":
            completed = db.execute("""
                UPDATE evidence.jobs SET state='done' WHERE job_id=%s AND state='pending'
                    AND kind IN ('review_source','review_document') RETURNING job_id
                """, (args.job_id,)).fetchone()
            if completed is None:
                return "not_pending_followup"
            db.execute("""
                INSERT INTO evidence.review_audit(action,reason,after_ref)
                VALUES ('source_followup_completed','source_change',jsonb_build_object('job_id',%s::bigint,'operator',current_user))
                """, (args.job_id,))
            return "followup_completed"
        source = load_source(db, args.source_id)
        if args.command == "pause-source":
            pause_source(db, args.source_id, args.reason)
            return "paused"
        if args.command == "monitor-citation":
            monitor.register(db, source, args.reference)
            return "monitor_registered"
        if args.command == "citation-unavailable":
            mark_citation_unavailable(db, source, args.reference)
            return "recorded"
        if args.command == "purge-expired":
            return purge_expired(db, source)

        require_active(source)
        with args.file.open("rb") as file:
            body = file.read(max_payload(source) + 1)
        if args.command == "import-text":
            version_id, reason = manual_import(db, source, args.reference, body, args.language,
                                               args.published_on, args.citation)
            return f"{version_id} {reason or 'screened'}"
        approve_text(db, source, args.version_id, body, args.language, args.citation)
        return f"{args.version_id} screened"


WORKER_COMMANDS = frozenset({
    "run-loop", "schedule", "work-once", "monitor-once",
    "source-list", "list-dead", "gdelt-discover", "hdx-sync",
})


def main():
    args = parser().parse_args()
    variable = "INGESTION_DATABASE_URL" if args.command in WORKER_COMMANDS else "DATABASE_URL"
    dsn = os.environ.get(variable)
    if not dsn:
        raise SystemExit(f"{variable} must name the ingestion database")
    try:
        outcome = execute(dsn, args)
    except IngestionError as error:
        raise SystemExit(error.code) from None
    except OSError:
        raise SystemExit("input_unavailable") from None
    except psycopg.Error as error:
        print(f"database_failure {error.sqlstate or 'unavailable'}", file=sys.stderr)
        return 1
    print(outcome)
    return 0


if __name__ == "__main__":
    sys.exit(main())
