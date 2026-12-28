"""Compare reported accounts and conservatively count reviewed origins."""


def _bounds(claim):
    kind = claim["value_kind"]
    lower, upper = claim["lower_bound"], claim["upper_bound"]
    if kind in ("exact", "range"):
        return lower, upper
    if kind == "lower_bound":
        return lower + (claim["comparator"] == "gt"), None
    if kind == "upper_bound":
        return 0, upper - (claim["comparator"] == "lt")
    return None, None


def compare(left, right):
    """Compare claims already linked by a reviewer to the same place and incident or series."""
    keys = ("scope", "scope_detail", "harm_type", "population", "population_detail", "unit")
    if any(left[key] != right[key] for key in keys):
        return "incomparable"
    if left["scope"] == "aggregate":
        dates = ("period_start", "period_end")
        known_period = left["period_end"] is not None
    elif left["scope"] == "incident":
        dates = ("event_start", "event_end", "event_date_precision", "period_start", "period_end")
        known_period = left["event_start"] is not None and left["event_end"] is not None
    else:
        return "incomparable"
    if any(left[key] != right[key] for key in dates):
        return "incomparable"
    if not known_period or left["population"] == "unspecified":
        return "unresolved"
    meaning = ("value_kind", "lower_bound", "upper_bound", "approximate_value", "comparator", "qualifier")
    if left["value_kind"] in ("unquantified", "none_reported"):
        meaning += ("original_expression",)
    if all(left[key] == right[key] for key in meaning) and left["value_kind"] != "not_reported":
        return "agree"
    if left["qualifier"] != right["qualifier"]:
        return "unresolved"
    lo1, hi1 = _bounds(left)
    lo2, hi2 = _bounds(right)
    if (hi1 is not None and lo2 is not None and hi1 < lo2
            or hi2 is not None and lo1 is not None and hi2 < lo1):
        return "disputed"
    return "unresolved"


def count_origins(rows):
    """A repeated document or exact body cannot establish separate independent origins."""
    parents = {}

    def root(key):
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    for row in rows:
        keys = [("document", row["document_id"]), ("body", row["normalized_sha256"])]
        if row["origin_id"] is not None:
            keys.append(("origin", row["origin_id"]))
        for key in keys:
            parents.setdefault(key, key)
        for key in keys[1:]:
            parents[root(key)] = root(keys[0])

    groups = {}
    for row in rows:
        group = groups.setdefault(root(("document", row["document_id"])), set())
        if row["origin_id"] is not None:
            group.add(row["origin_id"])
    return {
        "reviewed_independent_origins": sum(len(group) == 1 for group in groups.values()),
        "unresolved_origin_groups": sum(len(group) != 1 for group in groups.values()),
        "unresolved_evidence_spans": len({row["span_id"] for row in rows if row["origin_id"] is None}),
    }
