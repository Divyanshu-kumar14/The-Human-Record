"""Prepare paired Spanish or French evidence for a fictional review rehearsal."""

import argparse
import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from backend.ingestion.feed import IngestionError
from backend.ingestion.store import NORMALIZATION_VERSION, SAFE_REFERENCE, load_source, max_payload, normalize_text, require_active

LANGUAGES = ("es", "fr")
UNCERTAINTIES = ("none", "wording", "name", "scope", "multiple")
PARSER = "translation-review-1"
MAX_TEXT = 32768


def add_span(db, source, reference, text, raw, bounds):
    document = db.execute("""
        INSERT INTO evidence.documents (source_id,canonical_reference,original_reference)
        VALUES (%s,%s,%s) RETURNING document_id
        """, (source["source_id"], f"translation-{uuid4().hex}", reference)).fetchone()
    version = db.execute("""
        INSERT INTO evidence.document_versions (document_id,policy_version,content_sha256,normalized_sha256,
            normalized_length,normalization_version,parser_version,capture_status)
        VALUES (%s,%s,%s,%s,%s,%s,%s,'normalized') RETURNING version_id
        """, (document["document_id"], source["policy_version"], sha256(raw).digest(), sha256(text.encode()).digest(),
              len(text), NORMALIZATION_VERSION, PARSER)).fetchone()
    version_id = version["version_id"]
    db.execute("INSERT INTO evidence.document_version_content (version_id,normalized_text) VALUES (%s,%s)",
               (version_id, text))
    return db.execute("""
        INSERT INTO evidence.evidence_spans (version_id,start_offset,end_offset,sensitivity)
        VALUES (%s,%s,%s,'restricted') RETURNING span_id
        """, (version_id, *bounds)).fetchone()["span_id"]


def stage(db, source_id, reference, source_language, original, translated, original_offsets,
          translated_offsets, transliteration, uncertainty):
    if os.environ.get("TRACKER_ENV", "demo") not in ("demo", "staging"):
        raise IngestionError("translation_rehearsal_only")
    if source_language not in LANGUAGES:
        raise IngestionError("unsupported_language")
    if not SAFE_REFERENCE.fullmatch(reference) or uncertainty not in UNCERTAINTIES:
        raise IngestionError("invalid_translation_metadata")
    if transliteration is not None:
        transliteration = normalize_text(transliteration.encode())
        if len(transliteration) > 240 or not transliteration.isprintable():
            raise IngestionError("invalid_translation_metadata")
    with db.transaction():
        source = load_source(db, source_id)
        require_active(source)
        if (source["connector_type"] != "fixture" or source["retention_class"] != "internal"
                or not source["retention_days"]):
            raise IngestionError("translation_fixture_required")
        if max(len(original), len(translated)) > min(max_payload(source), MAX_TEXT):
            raise IngestionError("body_too_large")
        inputs = ((original, original_offsets), (translated, translated_offsets))
        texts = [normalize_text(raw) for raw, _ in inputs]
        for text, (_, (start, end)) in zip(texts, inputs):
            if not 0 <= start < end <= len(text) or end - start > 2000 or not text[start:end].strip():
                raise IngestionError("invalid_translation_span")
        first, second = (add_span(db, source, reference, text, raw, bounds)
                         for text, (raw, bounds) in zip(texts, inputs))
        pair_id = uuid4()
        db.execute("""
            INSERT INTO evidence.translation_pairs (pair_id,source_id,source_generation,source_language,
                original_span_id,translated_span_id,uncertainty,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,
                LEAST(clock_timestamp()+make_interval(days=>%s),%s))
            """, (pair_id, source_id, source["ingestion_generation"], source_language, first, second,
                  uncertainty, min(source["retention_days"], 7), source["permission_expires_at"]))
        if transliteration is not None:
            db.execute("INSERT INTO evidence.translation_transliterations VALUES (%s,%s)", (pair_id, transliteration))
        return pair_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_id")
    parser.add_argument("reference")
    parser.add_argument("language", choices=LANGUAGES)
    parser.add_argument("original", type=Path)
    parser.add_argument("translation", type=Path)
    parser.add_argument("--original-span", nargs=2, type=int, required=True)
    parser.add_argument("--translated-span", nargs=2, type=int, required=True)
    parser.add_argument("--transliteration")
    parser.add_argument("--uncertainty", choices=UNCERTAINTIES, required=True)
    parser.add_argument("--screened", action="store_true", required=True,
                        help="Attest that both exact inputs are fictional and safe to retain")
    args = parser.parse_args()
    dsn = os.environ.get("INGESTION_DATABASE_URL")
    if not dsn:
        parser.error("INGESTION_DATABASE_URL must name the operator database")
    try:
        with args.original.open("rb") as original, args.translation.open("rb") as translation:
            original_bytes, translated_bytes = original.read(MAX_TEXT + 1), translation.read(MAX_TEXT + 1)
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=3) as db:
            pair_id = stage(db, args.source_id, args.reference, args.language, original_bytes, translated_bytes,
                            args.original_span, args.translated_span, args.transliteration, args.uncertainty)
    except IngestionError as error:
        parser.exit(2, f"Translation staging stopped ({error.code})\n")
    print(pair_id)


if __name__ == "__main__":
    main()
