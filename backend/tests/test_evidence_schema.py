import os
import unittest
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
from psycopg import errors, sql

from backend.migrate import MIGRATIONS, migrate


class EvidenceSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get("TEST_DATABASE_URL")
        if not cls.dsn:
            raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
        migrate(cls.dsn)

    def setUp(self):
        self.db = psycopg.connect(self.dsn)
        self.addCleanup(self.db.close)
        self.db.execute("""
            INSERT INTO evidence.policy_versions (version, rules, effective_on, reason)
            VALUES ('t02-test', '{}', '2000-01-01', 'Synthetic test')
            """)
        self.db.execute("""
            INSERT INTO evidence.source_registry (source_id, organization, connector_type, policy_version, state, owner)
            VALUES ('t02-test', 'Fixture origin', 'fixture', 't02-test', 'active', 'Test owner')
            """)
        self.document_id = self.db.execute("""
            INSERT INTO evidence.documents (source_id, canonical_reference, original_reference)
            VALUES ('t02-test', 'fixture:1', 'fixture:1') RETURNING document_id
            """).fetchone()[0]

    def insert_version(self, text):
        digest = sha256(text.encode()).digest()
        return self.db.execute("""
            INSERT INTO evidence.document_versions (
                document_id, policy_version, content_sha256, normalized_sha256,
                normalized_length, normalization_version, parser_version, capture_status
            ) VALUES (%s, 't02-test', %s, %s, %s, 'v1', 'v1', 'normalized') RETURNING version_id
            """, (self.document_id, digest, digest, len(text))).fetchone()[0]

    def insert_claim(self, **overrides):
        fields = {
            "policy_version": "t02-test",
            "harm_type": "injured",
            "population": "unspecified",
            "scope": "incident",
            "value_kind": "not_reported",
            **overrides,
        }
        query = sql.SQL("""
            INSERT INTO evidence.claim_revisions ({}) VALUES ({})
            RETURNING claim_id, revision, lower_bound, upper_bound, approximate_value
            """).format(
            sql.SQL(", ").join(map(sql.Identifier, fields)),
            sql.SQL(", ").join([sql.Placeholder()] * len(fields)),
        )
        return self.db.execute(query, tuple(fields.values())).fetchone()

    def test_replay_and_failed_migration_are_safe(self):
        self.assertEqual(migrate(self.dsn), 0)
        with TemporaryDirectory() as directory:
            directory = Path(directory)
            for migration in MIGRATIONS.glob("*.sql"):
                (directory / migration.name).write_bytes(migration.read_bytes())
            (directory / "9999_test.sql").write_text(
                "CREATE TABLE evidence.t02_rollback_probe (id integer); SELECT 1 / 0;"
            )
            with self.assertRaises(errors.DivisionByZero):
                migrate(self.dsn, directory)
            self.assertIsNone(self.db.execute(
                "SELECT to_regclass('evidence.t02_rollback_probe')"
            ).fetchone()[0])
            initial = directory / "0001_evidence.sql"
            initial.write_bytes(initial.read_bytes() + b"\n")
            with self.assertRaisesRegex(RuntimeError, "Applied migration has changed"):
                migrate(self.dsn, directory)

    def test_version_offsets_survive_updates_and_payload_removal(self):
        text = "Élan · At least 10 civilians were injured."
        version = self.insert_version(text)
        with self.assertRaises(errors.UniqueViolation), self.db.transaction():
            self.insert_version(text)
        self.assertNotEqual(self.insert_version("Up to 10 civilians were injured."), version)

        insert_content = "INSERT INTO evidence.document_version_content VALUES (%s, %s, NULL)"
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute(insert_content, (version, text.replace("10", "11")))
        self.db.execute(insert_content, (version, text))

        insert_span = """
            INSERT INTO evidence.evidence_spans (version_id, start_offset, end_offset, sensitivity)
            VALUES (%s, %s, %s, 'internal') RETURNING span_id
            """
        start = text.index("At least")
        end = start + len("At least 10")
        span = self.db.execute(insert_span, (version, start, end)).fetchone()[0]
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute(insert_span, (version, start, len(text) + 1))
        self.assertEqual(self.db.execute("""
            SELECT substring(normalized_text FROM start_offset + 1 FOR end_offset - start_offset)
            FROM evidence.evidence_spans JOIN evidence.document_version_content USING (version_id)
            WHERE span_id = %s
            """, (span,)).fetchone()[0], "At least 10")

        claim_id, revision, *_ = self.insert_claim(
            value_kind="lower_bound", lower_bound=10, comparator="gte", original_expression="At least 10",
        )
        self.db.execute("INSERT INTO evidence.claim_evidence VALUES (%s, %s, %s, 'supports')", (claim_id, revision, span))
        for query, key in (
            ("UPDATE evidence.document_versions SET normalized_length = 1 WHERE version_id = %s", version),
            ("UPDATE evidence.evidence_spans SET end_offset = end_offset + 1 WHERE span_id = %s", span),
            ("UPDATE evidence.claim_revisions SET lower_bound = 11 WHERE claim_id = %s", claim_id),
        ):
            with self.assertRaises(errors.CheckViolation), self.db.transaction():
                self.db.execute(query, (key,))
        with self.assertRaises(errors.ForeignKeyViolation), self.db.transaction():
            self.db.execute("DELETE FROM evidence.evidence_spans WHERE span_id = %s", (span,))
        with self.assertRaises(errors.ForeignKeyViolation), self.db.transaction():
            self.db.execute("DELETE FROM evidence.document_versions WHERE version_id = %s", (version,))

        self.db.execute("DELETE FROM evidence.document_version_content WHERE version_id = %s", (version,))
        self.assertEqual(self.db.execute("""
            SELECT start_offset, end_offset, normalized_text FROM evidence.evidence_spans
            LEFT JOIN evidence.document_version_content USING (version_id) WHERE span_id = %s
            """, (span,)).fetchone(), (start, end, None))

    def test_numeric_semantics_and_invalid_values(self):
        for values, bounds in (
            ({"value_kind": "exact", "original_expression": "0", "lower_bound": 0, "upper_bound": 0}, (0, 0, None)),
            ({"value_kind": "lower_bound", "original_expression": "At least 10", "comparator": "gte", "lower_bound": 10}, (10, None, None)),
            ({"value_kind": "upper_bound", "original_expression": "Fewer than 10", "comparator": "lt", "upper_bound": 10}, (None, 10, None)),
            ({"value_kind": "range", "original_expression": "10–15", "lower_bound": 10, "upper_bound": 15}, (10, 15, None)),
            ({"value_kind": "approximate", "original_expression": "About 10", "approximate_value": 10}, (None, None, 10)),
            ({"value_kind": "none_reported", "original_expression": "No injuries reported", "qualifier": "No reports"}, (None, None, None)),
            ({"value_kind": "unquantified", "original_expression": "Several"}, (None, None, None)),
            ({}, (None, None, None)),
        ):
            with self.subTest(values=values):
                self.assertEqual(self.insert_claim(**values)[2:], bounds)

        for values in (
            {"value_kind": "exact", "lower_bound": 10},
            {"value_kind": "range", "lower_bound": 15, "upper_bound": 10},
            {"value_kind": "lower_bound", "lower_bound": 10, "comparator": "lt"},
            {"value_kind": "lower_bound", "lower_bound": -1, "comparator": "gte"},
            {"value_kind": "approximate", "approximate_value": Decimal("10.2")},
            {"value_kind": "unquantified", "lower_bound": 0},
            {"value_kind": "none_reported"},
            {"unit": "households"},
        ):
            with self.subTest(values=values), self.assertRaises(errors.CheckViolation), self.db.transaction():
                self.insert_claim(original_expression="test", **values)

    def test_aggregate_subgroup_revision_and_separate_dates(self):
        common = {
            "scope": "aggregate",
            "population": "mixed",
            "value_kind": "exact",
            "period_start": "2000-02-01",
            "period_end": "2000-02-10",
            "reported_on": "2000-02-11",
        }
        total, *_ = self.insert_claim(**common, lower_bound=10, upper_bound=10, original_expression="10")
        for group in ("children", "displaced people"):
            self.insert_claim(
                **common, parent_claim_id=total, parent_claim_revision=1,
                population_detail=group, lower_bound=4, upper_bound=4, original_expression="4",
            )
        correction = common | {"period_end": "2000-02-12", "reported_on": "2000-02-13"}
        self.insert_claim(
            **correction, claim_id=total, revision=2, lower_bound=12, upper_bound=12, original_expression="12",
        )
        self.assertEqual(self.db.execute("""
            SELECT previous_revision, event_start, period_end, reported_on FROM evidence.claim_revisions
            WHERE claim_id = %s ORDER BY revision
            """, (total,)).fetchall(), [
            (None, None, date(2000, 2, 10), date(2000, 2, 11)),
            (1, None, date(2000, 2, 12), date(2000, 2, 13)),
        ])
        with self.assertRaises(errors.ForeignKeyViolation), self.db.transaction():
            self.insert_claim(claim_id=total, revision=4)
        with self.assertRaises(errors.ForeignKeyViolation), self.db.transaction():
            self.insert_claim(parent_claim_id=total)
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.insert_claim(event_start="2000-02-10", event_end="2000-02-09", event_date_precision="range")
        with self.assertRaises(errors.DatetimeFieldOverflow), self.db.transaction():
            self.insert_claim(reported_on="2000-02-30")
        self.insert_claim(event_date_note="The source time zone was not stated.")

    def test_external_source_requires_approval(self):
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute("UPDATE evidence.source_registry SET connector_type = 'rss' WHERE source_id = 't02-test'")
