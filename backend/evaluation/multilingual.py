"""Score a manual multilingual review capture and report coverage by source language."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from unicodedata import normalize

from .evaluate import rate

CORPUS = Path(__file__).with_name("corpus") / "multilingual.json"
LANGUAGES = {"es", "fr"}
DIMENSIONS = ("meaning", "qualifiers", "source_dependence", "comparability", "transliteration")
OUTCOMES = ("decision", "hold_reason", *DIMENSIONS)
RATINGS = {"pass", "fail", "uncertain"}
BLOCKERS = {"unsupported_language", "source_extraction_failed", "invalid_span"}


def span_valid(span):
    if not isinstance(span, dict) or span.keys() != {"version", "text", "start", "end", "quote"}:
        return False
    version, text, start, end, quote = (span[key] for key in ("version", "text", "start", "end", "quote"))
    return (isinstance(text, str) and isinstance(version, str) and bool(version.strip())
            and type(start) is int and type(end) is int and 0 <= start < end <= len(text)
            and normalize("NFC", text) == text and text[start:end] == quote)


def blocker(case):
    if case["language"] not in LANGUAGES:
        return "unsupported_language"
    if case["capture"] == "failed":
        return "source_extraction_failed"
    if not span_valid(case["original"]) or not span_valid(case["translated"]):
        return "invalid_span"
    if case["original"]["version"] == case["translated"]["version"]:
        return "invalid_span"
    return None


def validate_outcome(outcome):
    if not isinstance(outcome, dict) or outcome.keys() != set(OUTCOMES):
        raise ValueError("review must supply every rubric field")
    ratings = [outcome[key] for key in DIMENSIONS]
    reason = outcome["hold_reason"]
    valid = (
        reason is None and all(rating == "pass" for rating in ratings)
        if outcome["decision"] == "approve" else
        outcome["decision"] == "hold" and (
            (reason in BLOCKERS and all(rating is None for rating in ratings))
            or (reason == "semantic_review" and all(rating in RATINGS for rating in ratings)
                and any(rating != "pass" for rating in ratings))
        )
    )
    if not valid:
        raise ValueError("invalid decision, hold reason or rubric rating")


def load_cases(contents):
    cases = json.loads(contents)
    if not isinstance(cases, list) or not cases:
        raise ValueError("corpus must be a nonempty array")
    case_ids = set()
    for case in cases:
        case_id = case["id"]
        if (not re.fullmatch(r"[a-z0-9-]{1,80}", case_id) or case_id in case_ids
                or not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", case["language"])
                or case["capture"] not in {"normalized", "failed"}):
            raise ValueError("invalid case ID, language or capture state")
        case_ids.add(case_id)
        gold = case["gold"]
        validate_outcome(gold)
        structural_hold = blocker(case)
        if structural_hold != (gold["hold_reason"] if gold["hold_reason"] in BLOCKERS else None):
            raise ValueError(f"case {case_id} does not label the span or capture failure")
    return cases


def evaluate(contents, capture=None, baseline=None):
    digest = sha256(contents).hexdigest()
    cases = load_cases(contents)
    reviews = {}
    if capture is not None:
        if capture["corpus_sha256"] != digest:
            raise ValueError("review capture belongs to another corpus revision")
        reviews = capture["reviews"]
        if not isinstance(reviews, dict) or set(reviews) - {case["id"] for case in cases}:
            raise ValueError("review capture refers to unknown cases")
        for outcome in reviews.values():
            validate_outcome(outcome)

    counts = Counter(case["language"] for case in cases)
    prior = {} if baseline is None else baseline["coverage"]["language_counts"]
    if not isinstance(prior, dict) or any(type(count) is not int or count < 1 for count in prior.values()):
        raise ValueError("invalid prior language counts")
    previous_total = sum(prior.values())
    shares = {
        language: {
            "current": rate(counts[language], len(cases))["rate"],
            "previous": rate(prior.get(language, 0), previous_total)["rate"],
        }
        for language in sorted(set(counts) | set(prior))
    }
    coverage_changed = previous_total > 0 and any(
        counts[language] * previous_total != prior.get(language, 0) * len(cases) for language in shares
    )
    by_language = {}
    for language in sorted(counts):
        language_cases = [case for case in cases if case["language"] == language]
        scored = [(case["gold"], reviews[case["id"]]) for case in language_cases if case["id"] in reviews]
        accuracy = {}
        for field in OUTCOMES:
            values = [(gold[field], review[field]) for gold, review in scored
                      if field in ("decision", "hold_reason") or gold[field] is not None]
            accuracy[field] = rate(sum(expected == actual for expected, actual in values), len(values))
        by_language[language] = {
            "reviewed": rate(len(scored), len(language_cases)),
            "accuracy": accuracy,
            "unsafe_approvals": sum(gold["decision"] == "hold" and review["decision"] == "approve"
                                    for gold, review in scored),
            "expected_holds": dict(Counter(case["gold"]["hold_reason"] for case in language_cases
                                           if case["gold"]["hold_reason"] is not None)),
        }
    return {
        "corpus_sha256": digest,
        "disposition": "held_pending_qualified_review",
        "coverage": {"language_counts": dict(counts), "shares": shares,
                     "coverage_changed": coverage_changed if baseline is not None else None},
        "by_language": by_language,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=CORPUS, help="Use an authorized local labeled corpus")
    parser.add_argument("--reviews", type=Path, help="Score a local capture of manually labeled results")
    parser.add_argument("--baseline", type=Path, help="Compare source-language distribution to a prior report")
    args = parser.parse_args()
    try:
        report = evaluate(args.corpus.read_bytes(),
                          json.loads(args.reviews.read_bytes()) if args.reviews else None,
                          json.loads(args.baseline.read_bytes()) if args.baseline else None)
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f"Multilingual evaluation input error: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
