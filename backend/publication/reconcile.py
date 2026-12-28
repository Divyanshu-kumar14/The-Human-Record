"""Reconcile pending publication events against the authoritative database projection."""

import os

import psycopg


def reconcile(db, limit=100):
    # P0 serves only the database projection. Superseded revisions need no delivery.
    return db.execute("""
        WITH pending AS (
            SELECT event_id FROM evidence.publication_outbox
            WHERE reconciled_at IS NULL ORDER BY event_id LIMIT %s FOR UPDATE SKIP LOCKED
        )
        UPDATE evidence.publication_outbox o SET reconciled_at=clock_timestamp()
        FROM pending p, reader.records r JOIN reader.snapshots s USING (public_id,revision)
        WHERE o.event_id=p.event_id AND r.public_id=o.public_id
          AND (r.revision>o.revision OR (r.revision=o.revision
               AND (o.action='publish' OR r.withdrawn OR r.valid_until<=clock_timestamp())))
        RETURNING o.event_id
        """, (limit,)).rowcount


if __name__ == "__main__":
    dsn = os.environ.get("REVIEW_DATABASE_URL")
    if not dsn:
        raise SystemExit("REVIEW_DATABASE_URL is required")
    with psycopg.connect(dsn, connect_timeout=3) as connection:
        connection.execute("SET LOCAL statement_timeout = '10s'")
        count = reconcile(connection)
    print(f"Reconciled {count} publication event(s).")
