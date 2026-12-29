"""Score fixed synthetic extraction splits against the T05 validation path."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
import json
import math
from pathlib import Path
import re

from ..extraction import provider, validation
from ..ingestion.feed import IngestionError
from ..ingestion.store import NORMALIZATION_VERSION, normalize
from . import baseline

CORPUS = Path(__file__).with_name("corpus")
SPLITS = ("development", "held_out")
STRATA = ("origin", "ambiguity", "scope", "date", "revision")
CLAIM_FIELDS = {
    "harm_type", "population", "population_detail", "scope", "qualifier",
    "value_kind", "lower_bound", "upper_bound", "approximate_value", "comparator",
    "original_expression", "event_start", "event_end", "event_date_precision",
    "period_start", "period_end",
}
DOCUMENT_FIELDS = {"id", "family", *STRATA, "text", "eligible", "expected_hold", "gold"}
POLICY_VERSION = "synthetic-evaluation-1"


def canonical(claim):
    return json.dumps(claim, sort_keys=True, default=date.isoformat)


def labeled_claims(entries):
    return Counter((entry["start"], entry["end"], canonical(entry["claim"])) for entry in entries)


def load_split(split, corpus_dir=CORPUS):
    payload = (corpus_dir / f"{split}.jsonl").read_bytes()
    documents = [json.loads(line) for line in payload.splitlines()]
    seen = set()
    for doc in documents:
        if (set(doc) != DOCUMENT_FIELDS or not re.fullmatch(r"[dh][0-9]{2}", doc["id"])
                or doc["id"] in seen or type(doc["eligible"]) is not bool
                or doc["eligible"] != bool(doc["gold"])
                or not doc["eligible"] and not doc["expected_hold"]
                or normalize(doc["text"].encode(), "en") != doc["text"]):
            raise ValueError(f"Invalid evaluation document {doc['id']}")
        seen.add(doc["id"])
        for entry in doc["gold"]:
            start, end, claim = entry["start"], entry["end"], entry["claim"]
            expression = claim["original_expression"]
            if (not 0 <= start < end <= len(doc["text"]) or set(claim) != CLAIM_FIELDS
                    or expression is not None and expression not in doc["text"][start:end]):
                raise ValueError(f"Invalid gold span in {doc['id']}")
        if any(count > 1 for count in labeled_claims(doc["gold"]).values()):
            raise ValueError(f"Duplicate gold claim in {doc['id']}")
    return documents, sha256(payload).hexdigest()


def load_corpus():
    corpus = {split: load_split(split) for split in SPLITS}
    dev, held = (corpus[split][0] for split in SPLITS)
    for key in ("id", "family", "text"):
        if {doc[key] for doc in dev} & {doc[key] for doc in held}:
            raise ValueError(f"Evaluation splits share {key}")
    return corpus


def candidate_claims(document, response):
    text = document["text"]
    try:
        validation.check_context(text)
        provider.request_payload({
            "version_id": document["id"], "normalized_text": text,
            "normalized_sha256": sha256(text.encode()).digest(),
            "normalization_version": NORMALIZATION_VERSION, "policy_version": POLICY_VERSION,
        })
        spans = validation.decode_response(response)
        claims = validation.validate(text, spans)
    except IngestionError as error:
        status = "abstained" if error.code == "abstained" else "error" if error.retryable else "held"
        return Counter(), status, error.code
    return Counter((start, end, canonical(claim)) for start, end, rows in claims for claim in rows), "drafted", None


def rate(numerator, denominator):
    result = {"numerator": numerator, "denominator": denominator, "rate": None, "wilson_95": None}
    if denominator == 0:
        return result
    p = numerator / denominator
    z = 1.95996398454
    scale = 1 + z * z / denominator
    center = (p + z * z / (2 * denominator)) / scale
    radius = z * math.sqrt(p * (1 - p) / denominator + z * z / (4 * denominator**2)) / scale
    return result | {
        "rate": round(p, 6),
        "wilson_95": [round(max(0, center - radius), 6), round(min(1, center + radius), 6)],
    }


def evaluate_document(doc, response):
    expected = labeled_claims(doc["gold"])
    actual, status, reason = candidate_claims(doc, response)
    matched, misses, extras = expected & actual, expected - actual, actual - expected
    actual_offsets = {(start, end) for start, end, _ in actual}
    miss_details = []
    for start, end, claim in misses.elements():
        label = json.loads(claim)
        miss_details.append({
            "start": start, "end": end, "harm_type": label["harm_type"],
            "value_kind": label["value_kind"],
            "reason": reason or ("meaning_mismatch" if (start, end) in actual_offsets else "missing_span"),
        })
    return {
        "id": doc["id"], "eligible": doc["eligible"], "status": status, "reason": reason,
        "gold": expected.total(), "drafts": actual.total(), "faithful": matched.total(),
        "unsupported_drafts": extras.total(), "misses": miss_details,
        "expected_baseline_hold": doc["expected_hold"],
    }


def summarize(rows):
    totals = {key: sum(row[key] for row in rows) for key in ("gold", "drafts", "faithful")}
    eligible = [row for row in rows if row["eligible"]]
    statuses = Counter(row["status"] for row in rows)
    return {
        "documents": len(rows),
        "eligible_documents": len(eligible),
        "precision": rate(totals["faithful"], totals["drafts"]),
        "recall": rate(totals["faithful"], totals["gold"]),
        "abstention": rate(statuses["abstained"], len(rows)),
        "eligible_abstention": rate(sum(row["status"] == "abstained" for row in eligible), len(eligible)),
        "held_documents": statuses["held"],
        "processing_errors": statuses["error"],
        "ineligible_documents_drafted": sum(row["status"] == "drafted" and not row["eligible"] for row in rows),
    }


def passes(metric, percent):
    return metric["denominator"] > 0 and 100 * metric["numerator"] >= percent * metric["denominator"]


def disposition(summary):
    if not summary["precision"]["denominator"] or not summary["recall"]["denominator"]:
        return "unmeasured_manual_review"
    if (not passes(summary["precision"], 95) or not passes(summary["recall"], 80)
            or summary["ineligible_documents_drafted"] or summary["processing_errors"]):
        return "manual_review_only"
    return "meets_point_targets_editorial_review_required"


def load_responses(path, documents, corpus_hash):
    raw = path.read_bytes()
    capture = json.loads(raw)
    metadata = {
        "corpus_sha256": corpus_hash,
        "prompt_version": provider.PROMPT_VERSION,
        "schema_version": provider.SCHEMA_VERSION,
        "normalization_version": NORMALIZATION_VERSION,
        "policy_version": POLICY_VERSION,
    }
    if any(capture[field] != value for field, value in metadata.items()):
        raise ValueError("Response capture does not match the corpus and prompt configuration")
    responses = capture["responses"]
    if (set(responses) != {doc["id"] for doc in documents}
            or not all(isinstance(response, str) for response in responses.values())
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", capture["extractor_version"])):
        raise ValueError("Provide one raw response per document and a versioned extractor")
    return {key: response.encode() for key, response in responses.items()}, capture["extractor_version"], sha256(raw).hexdigest()


def evaluate(split, documents, corpus_hash, capture=None):
    if capture is None:
        responses = {doc["id"]: baseline.select(doc["text"]) for doc in documents}
        extractor = baseline.VERSION
        response_hash = sha256(json.dumps({key: value.decode() for key, value in responses.items()},
                                             sort_keys=True).encode()).hexdigest()
    else:
        responses, extractor, response_hash = load_responses(capture, documents, corpus_hash)
    rows = [evaluate_document(doc, responses[doc["id"]]) for doc in documents]
    strata = {}
    for axis in STRATA:
        buckets = defaultdict(list)
        for doc, row in zip(documents, rows, strict=True):
            buckets[doc[axis]].append(row)
        strata[axis] = {}
        for bucket, records in sorted(buckets.items()):
            metrics = summarize(records)
            strata[axis][bucket] = metrics | {"disposition": disposition(metrics)}
    summary = summarize(rows)
    measured = disposition(summary)
    return {
        "split": split,
        "configuration": {
            "mode": "local_baseline" if capture is None else "recorded_provider",
            "extractor": extractor,
            "corpus_sha256": corpus_hash,
            "response_sha256": response_hash,
            "prompt": provider.PROMPT_VERSION,
            "schema": provider.SCHEMA_VERSION,
            "normalization": NORMALIZATION_VERSION,
            "policy": POLICY_VERSION,
            "validator_sha256": sha256(Path(validation.__file__).read_bytes()).hexdigest(),
            "provider_contract_sha256": sha256(Path(provider.__file__).read_bytes()).hexdigest(),
        },
        "targets": {"precision_percent": 95, "recall_percent": 80},
        "summary": summary,
        "disposition": measured if split == "held_out" and capture is not None else "manual_review_only",
        "point_target_comparison": measured,
        "strata": strata,
        "documents": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=SPLITS, default="held_out")
    parser.add_argument("--responses", type=Path, help="Replay a versioned local response capture")
    args = parser.parse_args()
    try:
        report = evaluate(args.split, *load_corpus()[args.split], args.responses)
    except (AttributeError, IngestionError, KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f"Evaluation input error: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
