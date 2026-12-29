"""Construct public fields only from exact reviewed data and approved metadata."""

import re
from datetime import date
from hashlib import sha256

from contracts.generate_reader import SCHEMAS

from backend.reporting_window import ReportingWindow


def safe_text(value, limit):
    return (isinstance(value, str) and 0 < len(value.strip()) <= limit and len(value) <= limit
            and value == value.strip() and value.isprintable()
            and not re.search(r'[<>/\\@]|https?:|[0-9a-f]{8}-[0-9a-f]{4}-|[0-9a-f]{32}', value, re.I))


def period(start, end, precision):
    return {"start": start, "end": end, "precision": precision}


def project_claim(claim, preview, evidence, rules, attributions, attribution_links):
    """A missing exact allowlist entry holds the release; raw source metadata never crosses the boundary."""
    if len(evidence) > 128 or len(attributions) > 24:
        return None, "publication_evidence_limit"
    config = rules.get("publication")
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return None, "publication_policy_required"
    allowed = config.get("approved_text", [])
    citations_config = config.get("citations", {})
    if not isinstance(allowed, list) or not isinstance(citations_config, dict):
        return None, "publication_policy_invalid"

    def approved(value, limit):
        return value is None or (safe_text(value, limit) and value in allowed)

    region = preview["place"] or claim["coarse_region"]
    window_inputs = [row.get("reporting_window_policy") for row in evidence]
    if "reporting_window" in rules or any(window_inputs):
        config_window = rules.get("reporting_window")
        try:
            window = ReportingWindow.parse(config_window)
        except ValueError:
            return None, "reporting_window_policy_required"
        if not window.enabled or not evidence or any(
            policy is None or not policy["approved"] or policy["config"] != config_window
            or row["source_id"] not in window.source_ids or not window.contains(row["published_on"])
            for row, policy in zip(evidence, window_inputs, strict=True)
        ):
            return None, "reporting_window_policy_required"
        region, blocker = window.public_region(claim, preview["place"], claim["coarse_region"])
        if blocker:
            return None, blocker
    if not approved(region, 80) or not all(approved(claim[k], 240) for k in
                                          ("qualifier", "population_detail", "scope_detail", "event_date_note")):
        return None, "public_text_not_approved"
    if claim["scope"] not in ("incident", "aggregate") or claim["population"] != "civilian":
        return None, "scope_not_publishable"
    numbers = [claim[k] for k in ("lower_bound", "upper_bound", "approximate_value")]
    if any(n is not None and not 0 <= n <= 9007199254740991 for n in numbers):
        return None, "public_count_out_of_range"
    citation_by_span = {}
    citations = {}
    for e in evidence:
        if not e["eligible"]:
            return None, "evidence_unavailable"
        version = str(e["version_id"])
        meta = citations_config.get(version)
        fields = {"label", "publisher", "version_ref", "published_on"}
        if not isinstance(meta, dict) or not fields <= set(meta) <= fields | {"public_url"}:
            return None, "public_citation_required"
        if not all(safe_text(meta[k], limit) for k, limit in (("label", 160), ("publisher", 100), ("version_ref", 80))):
            return None, "public_citation_invalid"
        url = meta.get("public_url")
        if url is not None:
            spec = SCHEMAS["Citation"]["properties"]["public_url"]
            if not isinstance(url, str) or len(url) > spec["maxLength"] or not re.fullmatch(spec["pattern"], url):
                return None, "public_citation_invalid"
        published = meta["published_on"]
        if published is not None:
            try:
                if (date.fromisoformat(published).isoformat() != published
                        or published != str(e["published_on"])):
                    return None, "public_citation_invalid"
            except (TypeError, ValueError):
                return None, "public_citation_invalid"
        citation_id = "c_" + sha256(version.encode()).hexdigest()[:16]
        citations[citation_id] = {"id": citation_id, **meta}
        citation_by_span[str(e["span_id"])] = citation_id
    own_ids = sorted({citation_by_span[str(e["span_id"])] for e in evidence
                      if str(e["claim_id"]) == str(claim["claim_id"])})
    if not own_ids:
        return None, "public_citation_required"
    public_attributions = []
    for attr in attributions:
        label = f'{attr["actor_label"]}: {attr["proposition"]}'
        if not approved(label, 120):
            return None, "public_attribution_not_approved"
        links = [a for a in attribution_links if a["attribution_id"] == attr["attribution_id"]]
        if not links or any(str(a["span_id"]) not in citation_by_span for a in links):
            return None, "public_citation_required"
        public_attributions.append({"label": label, "status": attr["status"],
                                    "citation_ids": sorted({citation_by_span[str(a["span_id"])] for a in links})})
    event_period = period(claim["event_start"], claim["event_end"], claim["event_date_precision"])
    period_note = ""
    if claim["scope"] == "aggregate" or claim["period_start"] is not None or claim["period_end"] is not None:
        start, end = claim["period_start"], claim["period_end"]
        if start is None and end is not None:
            period_note = f" Reporting cutoff: {end}; start unknown."
        elif end is None and start is not None:
            period_note = f" Reporting period starts {start}; end unknown."
        precision = "day" if start and start == end else "range" if start and end else "unknown"
    else:
        start, end, precision = claim["event_start"], claim["event_end"], claim["event_date_precision"]
    if precision == "unknown":
        start = end = None
    when = period(start, end, precision)
    support = preview["support"] if preview["support"] != "unassessed" else "not_assessed"
    contention = preview["contention"] if preview["contention"] != "unassessed" else "incomparable"
    explanation = "Reviewed reported account. Counts are not combined across sources." + period_note
    for value in (claim["population_detail"], claim["scope_detail"], claim["event_date_note"]):
        if value:
            explanation += " " + value
    if len(explanation) > 320:
        return None, "public_text_too_long"
    return {
        "region": region, "event_period": event_period, "account": {
            "harm_type": claim["harm_type"], "population": claim["population"], "scope": claim["scope"],
            "reporting_period": when, "reported": {
                "kind": claim["value_kind"], "lower": int(numbers[0]) if numbers[0] is not None else None,
                "upper": int(numbers[1]) if numbers[1] is not None else None,
                "approximate": int(numbers[2]) if numbers[2] is not None else None,
                "comparator": claim["comparator"], "qualifier": claim["qualifier"],
            },
            "support": support, "contention": contention, "explanation": explanation, "citation_ids": own_ids,
        }, "citations": list(citations.values()), "attributions": public_attributions,
    }, None
