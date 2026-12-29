"""Repeatable comparison for the synthetic additional reporting window."""

import argparse
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

from backend.evaluation.evaluate import CORPUS, evaluate, load_corpus, load_split
from backend.reporting_window import ReportingWindow


WINDOW_CORPUS = CORPUS / "reporting_window"
DOCUMENT_METADATA = {"source_id", "origin_id", "source_language", "published_on", "region"}
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")


def load_window_metadata(corpus_dir, documents):
    payload = (corpus_dir / "scope.json").read_bytes()
    config = json.loads(payload)
    if not isinstance(config, dict):
        raise ValueError("Invalid reporting window scope")
    metadata = config.pop("documents", None)
    window = ReportingWindow.parse(config)
    if not isinstance(metadata, dict) or set(metadata) != {doc["id"] for doc in documents}:
        raise ValueError("Reporting window metadata must cover exactly the corpus documents")

    origins_by_text = {}
    document_sources = set()
    for doc in documents:
        doc_id = doc["id"]
        row = metadata[doc_id]
        if not isinstance(row, dict) or set(row) != DOCUMENT_METADATA:
            raise ValueError(f"Invalid reporting window metadata for {doc_id}")
        origin = row["origin_id"]
        source = row["source_id"]
        region = row["region"]
        if (not isinstance(origin, str) or not ID_PATTERN.fullmatch(origin)
                or not isinstance(source, str) or source not in window.source_ids
                or row["source_language"] != config["language"]
                or not isinstance(row["published_on"], str) or not window.contains(row["published_on"])
                or region is not None and (not isinstance(region, str) or not region.strip())):
            raise ValueError(f"Out-of-scope document metadata for {doc_id}")
        document_sources.add(source)
        if origins_by_text.setdefault(doc["text"], origin) != origin:
            raise ValueError(f"Exact repeated text has conflicting origin IDs for {doc_id}")
    if document_sources != window.source_ids:
        raise ValueError("Reporting window corpus must cover exactly the configured sources")
    return window, config, metadata, sha256(payload).hexdigest()


def compare_coverage(prior, current):
    coverage = {}
    for axis in ("origin", "scope", "date"):
        before = Counter(doc[axis] for doc in prior)
        after = Counter(doc[axis] for doc in current)
        coverage[axis] = {
            "previous_held_out_documents": len(prior),
            "reporting_window_documents": len(current),
            "mix_changed": any(before[label] * len(current) != after[label] * len(prior)
                               for label in before.keys() | after.keys()),
            "categories": {
                label: {"previous_held_out": before[label], "reporting_window": after[label]}
                for label in sorted(before.keys() | after.keys())
            },
        }
    return coverage


def evaluate_window(corpus_dir=WINDOW_CORPUS, capture=None):
    documents, corpus_hash = load_split("held_out", corpus_dir)
    earlier = load_corpus()
    for split, (prior, _) in earlier.items():
        for key in ("id", "family", "text"):
            if {doc[key] for doc in documents} & {doc[key] for doc in prior}:
                raise ValueError(f"Reporting window and previous {split} share {key}")
    window, config, metadata, scope_hash = load_window_metadata(corpus_dir, documents)

    origins = Counter(row["origin_id"] for row in metadata.values())
    origins_by_source = {}
    for row in metadata.values():
        origins_by_source.setdefault(row["origin_id"], set()).add(row["source_id"])
    outcomes = Counter()
    held_counts_by_kind = Counter()
    cases = {}
    for doc in documents:
        regions = []
        for entry in doc["gold"]:
            claim = entry["claim"]
            region, blocker = window.public_region(claim, metadata[doc["id"]]["region"])
            outcome = blocker or "coarse_region_candidate"
            outcomes[outcome] += 1
            if blocker == "reporting_window_count_held":
                held_counts_by_kind[claim["value_kind"]] += 1
            regions.append({"outcome": outcome, "public_region": region})
        cases[doc["id"]] = regions

    return {
        "disposition": "held_pending_separate_approval",
        "scope": {
            **{key: config[key] for key in ("id", "language", "starts_on", "ends_on", "enabled")},
            "sources": sorted(window.source_ids),
            "scope_sha256": scope_hash,
        },
        "coverage_discontinuity": True,
        "coverage": compare_coverage(earlier["held_out"][0], documents),
        "source_independence": {
            "documents": len(documents),
            "distinct_declared_origins": len(origins),
            "shared_declared_origins": sum(count > 1 for count in origins.values()),
            "origins_shared_across_sources": sum(len(sources) > 1 for sources in origins_by_source.values()),
            "documents_by_declared_origin": dict(sorted(origins.items())),
        },
        "simulated_disclosure": {
            "basis": "synthetic_gold_claims",
            "claim_count": sum(outcomes.values()),
            "documents_without_gold_claims": sum(not rows for rows in cases.values()),
            "outcomes": dict(sorted(outcomes.items())),
            "held_counts_by_value_kind": dict(sorted(held_counts_by_kind.items())),
            "documents": cases,
        },
        "extraction": evaluate("held_out", documents, corpus_hash, capture),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-dir", type=Path, default=WINDOW_CORPUS)
    parser.add_argument("--responses", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate_window(args.corpus_dir, args.responses), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
