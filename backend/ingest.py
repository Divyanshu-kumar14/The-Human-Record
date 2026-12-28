import argparse
import os
import sys
from datetime import date
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .ingestion.feed import IngestionError
from .ingestion.queue import replay, schedule, work_once
from .ingestion import monitor
from .ingestion.store import (
    approve_text, load_source, manual_import, mark_citation_unavailable, max_payload, pause_source, purge_expired, require_active,
)


def parser():
    cli = argparse.ArgumentParser(description="Trusted operator commands for evidence ingestion")
    commands = cli.add_subparsers(dest="command", required=True)
    for name in ("schedule", "work-once", "monitor-once"):
        commands.add_parser(name)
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
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        if args.command == "schedule":
            return schedule(db)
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


def main():
    args = parser().parse_args()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("DATABASE_URL must name the ingestion database")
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
