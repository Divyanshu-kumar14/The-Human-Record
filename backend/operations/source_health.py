"""Bounded operator views over source health and the immutable affected revision links."""

import argparse
import json
import os

import psycopg
from psycopg.rows import dict_row


def sources(db, after="", limit=25):
    rows = db.execute("""
        SELECT * FROM evidence.operator_source_health WHERE source_id>%s
        ORDER BY source_id LIMIT %s
        """, (after, limit + 1)).fetchall()
    return {"items": rows[:limit], "next": rows[limit - 1]["source_id"] if len(rows) > limit else None,
            "coverage": "English only; source counts do not measure real-world completeness."}


def followups(db, source_id="", after=0, limit=25):
    rows = db.execute("""
        SELECT j.*, (SELECT count(*) FROM evidence.source_followup_claims c WHERE c.job_id=j.job_id) AS affected_links
        FROM evidence.operator_source_followups j
        WHERE (%s='' OR source_id=%s) AND job_id>%s AND state='pending'
        ORDER BY job_id LIMIT %s
        """, (source_id, source_id, after, limit + 1)).fetchall()
    return {"items": rows[:limit], "next": rows[limit - 1]["job_id"] if len(rows) > limit else None}


def affected(db, job_id, after_claim, after_revision, after_version, limit=25):
    rows = db.execute("""
        SELECT a.claim_id,a.claim_revision,a.version_id,c.revision AS latest_revision
        FROM evidence.source_followup_claims a JOIN evidence.latest_claim_revisions c USING(claim_id)
        WHERE a.job_id=%s AND (a.claim_id,a.claim_revision,a.version_id)>(%s,%s,%s)
        ORDER BY a.claim_id,a.claim_revision,a.version_id LIMIT %s
        """, (job_id, after_claim, after_revision, after_version, limit + 1)).fetchall()
    return {"items": rows[:limit], "next": {k: rows[limit - 1][k] for k in ("claim_id","claim_revision","version_id")}
            if len(rows) > limit else None}


def citations(db, source_id, after, limit=25):
    rows = db.execute("""
        SELECT * FROM evidence.operator_citation_health WHERE source_id=%s AND document_id>%s
        ORDER BY document_id LIMIT %s
        """, (source_id, after, limit + 1)).fetchall()
    return {"items": rows[:limit], "next": rows[limit - 1]["document_id"] if len(rows) > limit else None}


if __name__ == "__main__":
    from uuid import UUID
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", default="")
    cli.add_argument("--job", type=int)
    cli.add_argument("--after", default="")
    cli.add_argument("--after-revision", type=int, default=0)
    cli.add_argument("--after-version", type=UUID, default=UUID(int=0))
    cli.add_argument("--citations", action="store_true")
    cli.add_argument("--followups", action="store_true")
    args = cli.parse_args()
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as db:
        db.execute("SET TRANSACTION READ ONLY")
        db.execute("SET LOCAL statement_timeout='10s'")
        if args.job is not None:
            result = affected(db, args.job, UUID(args.after) if args.after else UUID(int=0),
                              args.after_revision, args.after_version)
        elif args.citations:
            result = citations(db, args.source, UUID(args.after) if args.after else UUID(int=0))
        elif args.followups:
            result = followups(db, args.source, int(args.after or 0))
        else:
            result = sources(db, args.after)
        print(json.dumps(result, default=str, indent=2))
