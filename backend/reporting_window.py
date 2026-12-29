"""Bounded source scope and conservative disclosure rules for a reporting window."""

import re
from dataclasses import dataclass
from datetime import date


def day(value):
    if type(value) is date:
        return value
    if isinstance(value, str):
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    raise ValueError("invalid reporting window date")


@dataclass(frozen=True)
class ReportingWindow:
    window_id: str
    starts_on: date
    ends_on: date
    enabled: bool
    approval_ref: str | None
    source_ids: frozenset[str]
    regions: dict[str, tuple[str, int]]

    @classmethod
    def parse(cls, config):
        required = {"id", "language", "starts_on", "ends_on", "sources", "regions", "enabled"}
        if (not isinstance(config, dict) or not required <= config.keys() <= required | {"approval_ref"}
                or config["language"] != "en" or type(config["enabled"]) is not bool):
            raise ValueError("invalid reporting window policy")
        window_id = config["id"]
        approval = config.get("approval_ref")
        sources = config["sources"]
        start, end = day(config["starts_on"]), day(config["ends_on"])
        if (not isinstance(window_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", window_id)
                or start > end or not isinstance(sources, list) or not sources
                or any(not isinstance(source, str) or not source or source != source.strip() for source in sources)
                or len(set(sources)) != len(sources)
                or config["enabled"] and not approval
                or approval is not None and (not isinstance(approval, str)
                                             or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", approval))):
            raise ValueError("invalid reporting window scope or approval")
        regions = {}
        if not isinstance(config["regions"], dict) or not config["regions"]:
            raise ValueError("missing reporting window regions")
        for label, rule in config["regions"].items():
            if (not isinstance(rule, dict) or rule.keys() != {"aliases", "minimum_count"}
                    or not isinstance(rule["aliases"], list) or type(rule["minimum_count"]) is not int
                    or not 2 <= rule["minimum_count"] <= 9007199254740991):
                raise ValueError("invalid reporting window region rule")
            for name in [label, *rule["aliases"]]:
                if (not isinstance(name, str) or not 0 < len(name) <= 80 or name.strip() != name
                        or not name.isprintable() or name in regions):
                    raise ValueError("invalid or ambiguous reporting window label")
                regions[name] = label, rule["minimum_count"]
        return cls(window_id, start, end, config["enabled"], approval, frozenset(sources), regions)

    def contains(self, value):
        try:
            return self.starts_on <= day(value) <= self.ends_on
        except ValueError:
            return False

    def public_region(self, claim, *labels):
        matches = {self.regions.get(label) for label in labels if label is not None}
        if len(matches) != 1 or None in matches:
            return None, "reporting_window_geography_held"
        label, minimum = matches.pop()
        if (claim["value_kind"] not in {"exact", "range", "lower_bound"}
                or claim["lower_bound"] is None or claim["lower_bound"] < minimum):
            return None, "reporting_window_count_held"
        event = claim["event_start"], claim["event_end"]
        reporting = claim["period_start"], claim["period_end"]
        required = reporting if claim["scope"] == "aggregate" else event
        if (not all(self.contains(value) for value in required) or any(
            value is not None and not self.contains(value) for value in (*event, *reporting)
        )):
            return None, "reporting_window_dates_held"
        return label, None

    def coverage(self):
        return (
            f"Approved English reporting window {self.starts_on} through {self.ends_on}. "
            "Coverage is limited to the approved sources and reviewed coarse regions for this window. "
            "The eligible sources, regions and dates may differ from earlier windows. "
            "Changes in record counts across windows do not measure changes in harm."
        )
