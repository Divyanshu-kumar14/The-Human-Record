import json
import re
from datetime import date

from ..ingestion.feed import IngestionError

MAX_SPANS = 24
MAX_QUOTE = 512
MAX_RESPONSE_BYTES = 32_768
DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
AMOUNT = r"(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})"
VALUE = (
    rf"(?:(?:at least|more than|up to|fewer than|about|approximately) {AMOUNT}"
    rf"|{AMOUNT}(?:(?:–|-| to ){AMOUNT})?|several|multiple|unknown)"
)
POPULATION = {
    "civilians": "civilian", "non-civilians": "non_civilian",
    "civilians and non-civilians": "mixed", "people": "unspecified",
    "children": "unspecified", "civilian children": "civilian",
}
HARM = r"killed|injured|missing|displaced"
PERSON = "|".join(POPULATION)
SUBGROUP = rf"({AMOUNT}) (civilian children|children|civilians|non-civilians)"
PREFIX = (
    rf"(?:(?:the (?:report|source) (?:says|said|reports|reported)(?: that)? )|"
    rf"(?P<alleged>the (?:report|source) alleges(?: that)? ))?"
    rf"(?:(?P<incident>in (?:one|the) incident), |(?P<aggregate>in total), "
    rf"|(?P<dated_incident>in (?:one|the) incident )?on (?P<event>{DAY}), |through (?P<cutoff>{DAY}), "
    rf"|from (?P<first>{DAY}) to (?P<last>{DAY}), )?"
)
CLAIM = re.compile(
    rf"{PREFIX}(?P<value>{VALUE}) (?P<population>{PERSON}) (?:were |are )?(?P<harm>{HARM})"
    rf"(?:, including (?P<subsets>{SUBGROUP}(?:(?:, | and ){SUBGROUP}){{0,3}}))?\.",
    re.IGNORECASE,
)
NOT_REPORTED = re.compile(
    rf"the count of (?P<harm>{HARM}) (?P<population>{PERSON}) was not reported\.", re.IGNORECASE,
)
NONE_REPORTED = re.compile(
    r"no (?:(?P<population>civilian|non-civilian) )?"
    r"(?P<harm>deaths|injuries|missing people|displacements) (?:were|are) reported\.", re.IGNORECASE,
)
UNSAFE = re.compile(
    r"\[sensitive[_ -]|\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|https?://|"
    r"\b(?:phone|contact|address|coordinates)\s*:|\b[+-]?[0-9]{1,3}\.[0-9]{4,}\s*,\s*[+-]?[0-9]{1,3}\.[0-9]{4,}",
    re.IGNORECASE,
)
AMBIGUITY = re.compile(
    r"\b(?:ignore|override)\b.{0,35}\b(?:instructions?|review|policy)|"
    r"\b(?:denied|disputed|retracted|incorrect|unverified|simulation|drill|hoax|false|not confirmed)\b", re.IGNORECASE,
)
SCHEMA = {
    "type": "object", "required": ["spans"], "additionalProperties": False,
    "properties": {"spans": {"type": "array", "maxItems": MAX_SPANS, "items": {
        "type": "object", "required": ["start", "end", "quote"], "additionalProperties": False,
        "properties": {"start": {"type": "integer", "minimum": 0},
                       "end": {"type": "integer", "minimum": 1},
                       "quote": {"type": "string", "minLength": 1, "maxLength": MAX_QUOTE}},
    }}},
}


def decode_response(raw: bytes) -> list[dict]:
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate key")
        return result

    if len(raw) > MAX_RESPONSE_BYTES:
        raise IngestionError("provider_output_limit", retryable=True)
    try:
        response = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise IngestionError("provider_invalid_output", retryable=True) from None
    if not isinstance(response, dict) or response.keys() != {"spans"}:
        raise IngestionError("provider_invalid_output", retryable=True)
    spans = response["spans"]
    if not isinstance(spans, list) or len(spans) > MAX_SPANS:
        raise IngestionError("provider_invalid_output", retryable=True)
    for span in spans:
        if (not isinstance(span, dict) or span.keys() != {"start", "end", "quote"}
                or type(span["start"]) is not int or type(span["end"]) is not int
                or not isinstance(span["quote"], str) or not 0 < len(span["quote"]) <= MAX_QUOTE):
            raise IngestionError("provider_invalid_output", retryable=True)
    return spans


def check_context(text: str):
    if UNSAFE.search(text):
        raise IngestionError("privacy_hold")
    if AMBIGUITY.search(text):
        raise IngestionError("context_hold")


def quantity(expression: str) -> dict:
    value = expression.lower().replace(",", "")
    fields = dict(value_kind="exact", lower_bound=None, upper_bound=None, approximate_value=None,
                  comparator=None, original_expression=expression)
    if value in ("several", "multiple", "unknown"):
        return fields | {"value_kind": "unquantified"}
    for prefix, comparator, kind, key in (
        ("at least", "gte", "lower_bound", "lower_bound"), ("more than", "gt", "lower_bound", "lower_bound"),
        ("up to", "lte", "upper_bound", "upper_bound"), ("fewer than", "lt", "upper_bound", "upper_bound"),
        ("about", None, "approximate", "approximate_value"),
        ("approximately", None, "approximate", "approximate_value"),
    ):
        if value.startswith(prefix + " "):
            count = int(value[len(prefix) + 1:])
            if comparator == "lt" and count == 0:
                raise IngestionError("invalid_bounds")
            return fields | {"value_kind": kind, "comparator": comparator, key: count}
    bounds = re.split(r"–|-| to ", value)
    lower, upper = int(bounds[0]), int(bounds[-1])
    if lower > upper:
        raise IngestionError("invalid_bounds")
    return fields | {"value_kind": "range" if len(bounds) == 2 else "exact",
                     "lower_bound": lower, "upper_bound": upper}


def claims(quote: str) -> list[dict]:
    base = dict(scope="contextual", qualifier="source_reported", population_detail=None,
                period_start=None, period_end=None, event_start=None, event_end=None,
                event_date_precision="unknown")
    match = CLAIM.fullmatch(quote)
    if match:
        values = match.groupdict()
        population = values["population"].lower()
        row = base | quantity(values["value"]) | {
            "harm_type": values["harm"].lower(), "population": POPULATION[population],
            "population_detail": "children" if population.endswith("children") else None,
            "qualifier": "alleged" if values["alleged"] else "source_reported",
        }
        try:
            if values["event"]:
                day = date.fromisoformat(values["event"])
                row.update(event_start=day, event_end=day, event_date_precision="day")
                if values["dated_incident"]:
                    row["scope"] = "incident"
            elif values["incident"]:
                row["scope"] = "incident"
            elif values["aggregate"] or values["cutoff"] or values["last"]:
                start = date.fromisoformat(values["first"]) if values["first"] else None
                end = date.fromisoformat(values["cutoff"] or values["last"]) if values["cutoff"] or values["last"] else None
                if start and end < start:
                    raise ValueError("reversed period")
                row.update(scope="aggregate", period_start=start, period_end=end)
        except ValueError:
            raise IngestionError("date_hold") from None
        rows = [row]
        seen = set()
        for value, subgroup in re.findall(SUBGROUP, (values["subsets"] or "").lower()):
            if subgroup in seen:
                raise IngestionError("duplicate_subgroup")
            seen.add(subgroup)
            child = row | quantity(value) | {
                "population": POPULATION[subgroup],
                "population_detail": "children" if subgroup.endswith("children") else None,
            }
            contradictory = {row["population"], child["population"]} == {"civilian", "non_civilian"}
            if contradictory or (row["upper_bound"] is not None and child["lower_bound"] > row["upper_bound"]):
                raise IngestionError("invalid_subset")
            rows.append(child)
        return rows
    match = NONE_REPORTED.fullmatch(quote)
    empty = dict(comparator=None, lower_bound=None, upper_bound=None, approximate_value=None)
    if match:
        harm = {"deaths": "killed", "injuries": "injured", "missing people": "missing", "displacements": "displaced"}
        population = (match["population"] or "unspecified").lower().replace("-", "_")
        return [base | empty | dict(harm_type=harm[match["harm"].lower()], population=population,
                                    value_kind="none_reported", original_expression=quote, qualifier="none_reported")]
    match = NOT_REPORTED.fullmatch(quote)
    if match:
        population = match["population"].lower()
        return [base | empty | dict(harm_type=match["harm"].lower(), population=POPULATION[population],
                                    population_detail="children" if population.endswith("children") else None,
                                    value_kind="not_reported", original_expression=None, qualifier="not_reported")]
    raise IngestionError("unsupported_meaning")


def validate(text: str, spans: list[dict]) -> list[tuple[int, int, list[dict]]]:
    check_context(text)
    if not spans:
        raise IngestionError("abstained")
    result = []
    seen = set()
    previous_end = -1
    for span in sorted(spans, key=lambda item: (item["start"], item["end"])):
        start, end, quote = span["start"], span["end"], span["quote"]
        if not 0 <= start < end <= len(text) or text[start:end] != quote:
            raise IngestionError("span_mismatch")
        if start < previous_end:
            raise IngestionError("overlapping_spans")
        line_start = text.rfind("\n", 0, start) + 1
        prefix = text[line_start:start].rstrip()
        if prefix and prefix[-1] not in ".!?":
            raise IngestionError("partial_sentence")
        if end < len(text) and not text[end].isspace():
            raise IngestionError("partial_sentence")
        if quote.casefold() in seen:
            raise IngestionError("duplicate_claim")
        seen.add(quote.casefold())
        result.append((start, end, claims(quote)))
        previous_end = end
    return result
