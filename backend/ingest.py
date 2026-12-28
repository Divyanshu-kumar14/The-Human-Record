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
from .ingestion.store import (
    approve_text, load_source, manual_import, mark_citation_unavailable, max_payload, purge_expired, require_active,
)


def parser():
    cli = argparse.ArgumentParser(description="Trusted operator commands for evidence ingestion")
    commands = cli.add_subparsers(dest="command", required=True)
    for name in ("schedule", "work-once"):
        commands.add_parser(name)
    commands.add_parser("replay").add_argument("job_id", type=int)
    for name in ("import-text", "approve-text", "pause-source", "citation-unavailable", "purge-expired"):
        command = commands.add_parser(name)
        command.add_argument("source_id")
        if name in ("import-text", "approve-text"):
            command.add_argument("file", type=Path)
            command.add_argument("--screened", action="store_true", required=True,
                                 help="Attest that the exact text is permitted and safe to retain for review")
            command.add_argument("--language", required=True)
            command.add_argument("--citation")
        if name in ("import-text", "citation-unavailable"):
            command.add_argument("reference")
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
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        if args.command == "schedule":
            return schedule(db)
        if args.command == "replay":
            return "queued" if replay(db, args.job_id) else "not_replayable"
        source = load_source(db, args.source_id)
        if args.command == "pause-source":
            db.execute("""
                UPDATE evidence.source_registry SET state = 'paused', pause_reason = %(reason)s,
                    approved_by = CASE WHEN %(revoked)s THEN NULL ELSE approved_by END,
                    reviewed_at = CASE WHEN %(revoked)s THEN NULL ELSE reviewed_at END,
                    archive_allowed = archive_allowed AND NOT %(revoked)s,
                    external_processing_allowed = external_processing_allowed AND NOT %(revoked)s,
                    public_citation_allowed = public_citation_allowed AND NOT %(revoked)s
                WHERE source_id = %(source_id)s
                """, {"reason": args.reason, "source_id": args.source_id, "revoked": args.reason == "permission_revoked"})
            return "paused"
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
