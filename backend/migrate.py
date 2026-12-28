import os
from hashlib import sha256
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).with_name("migrations")
MIGRATION_LOCK = 0x5448524D49475241


def migrate(dsn: str, directory: Path = MIGRATIONS) -> int:
    migrations = {path.name: path.read_bytes() for path in sorted(directory.glob("*.sql"))}
    if not migrations:
        raise RuntimeError("No migrations found")

    with psycopg.connect(dsn) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        connection.execute("CREATE SCHEMA IF NOT EXISTS evidence")
        connection.execute("REVOKE ALL ON SCHEMA evidence FROM PUBLIC")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS evidence.schema_migrations (
                version text PRIMARY KEY,
                checksum bytea NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """)
        applied = dict(connection.execute(
            "SELECT version, checksum FROM evidence.schema_migrations ORDER BY version"
        ))
        if list(applied) != list(migrations)[:len(applied)]:
            raise RuntimeError("Migration files do not match the applied sequence")

        for version, contents in migrations.items():
            checksum = sha256(contents).digest()
            if version in applied:
                if applied[version] != checksum:
                    raise RuntimeError(f"Applied migration has changed: {version}")
                continue

            connection.execute(contents.decode("utf-8"), prepare=False)
            connection.execute(
                "INSERT INTO evidence.schema_migrations (version, checksum) VALUES (%s, %s)",
                (version, checksum),
            )

    return len(migrations) - len(applied)


if __name__ == "__main__":
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("DATABASE_URL must name the database to migrate")
    print(f"Applied {migrate(dsn)} migration(s).")
