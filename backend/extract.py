import argparse
import os
import sys
from pathlib import Path
from uuid import UUID

import psycopg

from .extraction.gemini import GeminiProvider
from .extraction.provider import SocketProvider
from .extraction.validation import MAX_RESPONSE_BYTES
from .extraction.worker import manual_draft, reprocess, work_once
from .ingestion.feed import IngestionError


def main():
    parser = argparse.ArgumentParser(description="Create reviewable claim drafts from screened evidence.")
    commands = parser.add_subparsers(dest="command", required=True)
    model = commands.add_parser("work-once")
    model.add_argument("--socket", required=True, type=Path)
    model.add_argument("--extractor-version", required=True)
    model.add_argument("--max-attempt-microusd", required=True, type=int)
    model.add_argument("--daily-microusd", required=True, type=int)
    model.add_argument("--rpm-limit", type=int, default=10)
    gemini = commands.add_parser("work-once-gemini")
    gemini.add_argument("--model", default=os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"))
    gemini.add_argument("--extractor-version", required=True)
    gemini.add_argument("--max-attempt-microusd", required=True, type=int)
    gemini.add_argument("--daily-microusd", required=True, type=int)
    gemini.add_argument("--rpm-limit", type=int, default=10)
    gemini.add_argument("--input-microusd-per-million", type=float, default=0.0)
    gemini.add_argument("--output-microusd-per-million", type=float, default=0.0)
    manual = commands.add_parser("manual-draft")
    manual.add_argument("job_id", type=int)
    manual.add_argument("selection", type=Path)
    replay = commands.add_parser("reprocess")
    replay.add_argument("job_id", type=int)
    replay.add_argument("request_id", type=UUID)
    args = parser.parse_args()
    variable = "EXTRACTION_DATABASE_URL" if args.command in ("work-once", "work-once-gemini") else "DATABASE_URL"
    dsn = os.environ.get(variable)
    if not dsn:
        parser.error(f"{variable} is required")
    try:
        if args.command == "work-once":
            if not args.socket.is_absolute():
                parser.error("--socket must be an absolute path")
            result = work_once(dsn, SocketProvider(str(args.socket)), extractor=args.extractor_version,
                               attempt_cost=args.max_attempt_microusd, daily_budget=args.daily_microusd,
                               rpm_limit=args.rpm_limit)
        elif args.command == "work-once-gemini":
            provider = GeminiProvider(
                model=args.model,
                input_microusd_per_million=args.input_microusd_per_million,
                output_microusd_per_million=args.output_microusd_per_million,
            )
            result = work_once(dsn, provider, extractor=args.extractor_version,
                               attempt_cost=args.max_attempt_microusd, daily_budget=args.daily_microusd,
                               rpm_limit=args.rpm_limit)
        elif args.command == "manual-draft":
            with args.selection.open("rb") as file:
                result = manual_draft(dsn, args.job_id, file.read(MAX_RESPONSE_BYTES + 1))
        else:
            result = reprocess(dsn, args.job_id, args.request_id)
    except IngestionError as error:
        print(error.code, file=sys.stderr)
        return 1
    except (OSError, psycopg.Error):
        print("extraction_operation_failed", file=sys.stderr)
        return 1
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
