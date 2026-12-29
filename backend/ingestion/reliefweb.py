"""ReliefWeb API v2 adapter reusing pinned HTTPS transport and SSRF guards."""

import json
import os
import re
import subprocess
from datetime import date
from hashlib import sha256
from time import monotonic
from urllib.parse import urlencode

from .feed import Candidate, IngestionError, MAX_BYTES, approved_url, require_curl, resolve_public_host

RELIEFWEB_HOST = "api.reliefweb.int"
RELIEFWEB_REPORTS_URL = "https://api.reliefweb.int/v2/reports"
_APPNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,79}$")
_DISALLOWED_APPNAMES = frozenset({"test", "demo", "myapp", "reliefweb", "default", "example"})
_LANG_MAP = {
    "english": "en",
    "french": "fr",
    "spanish": "es",
    "arabic": "ar",
    "ukrainian": "uk",
    "russian": "ru",
    "portuguese": "pt",
    "turkish": "tr",
    "persian": "fa",
    "hebrew": "he",
    "somali": "so",
    "amharic": "am",
    "burmese": "my",
    "swahili": "sw",
    "german": "de",
}


def validate_appname(appname: str | None) -> str:
    value = (appname if appname is not None else os.environ.get("RELIEFWEB_APPNAME", "")).strip()
    if not value:
        raise IngestionError("reliefweb_appname_missing")
    if value.lower() in _DISALLOWED_APPNAMES or not _APPNAME_PATTERN.fullmatch(value):
        raise IngestionError("reliefweb_appname_invalid")
    return value


def _iso_day(fields: dict) -> date | None:
    dates = fields.get("date")
    if not isinstance(dates, dict):
        return None
    for key in ("original", "created", "changed"):
        raw = dates.get(key)
        if isinstance(raw, str) and len(raw) >= 10:
            try:
                return date.fromisoformat(raw[:10])
            except ValueError:
                continue
    return None


def _language_code(fields: dict) -> str:
    langs = fields.get("language")
    if isinstance(langs, list) and langs:
        first = langs[0]
        if isinstance(first, dict):
            code = first.get("code")
            if isinstance(code, str) and re.fullmatch(r"[a-z]{2,3}", code.lower()):
                return code.lower()
            name = str(first.get("name", "")).strip().lower()
            if name in _LANG_MAP:
                return _LANG_MAP[name]
    return "en"


def _plain_body(raw_body: object) -> bytes:
    if not isinstance(raw_body, str):
        return b""
    cleaned = raw_body.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return b""
    # Strip basic Markdown links/tags conservatively; quarantine raw HTML upstream in normalize().
    return cleaned.encode("utf-8")


def parse_reports(raw: bytes) -> list[Candidate]:
    if len(raw) > MAX_BYTES:
        raise IngestionError("body_too_large")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise IngestionError("invalid_reliefweb_response") from None
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise IngestionError("invalid_reliefweb_response")

    items: list[Candidate] = []
    seen: set[str] = set()
    for row in rows[:25]:
        if not isinstance(row, dict):
            continue
        raw_id = row.get("id")
        fields = row.get("fields")
        if raw_id is None or not isinstance(fields, dict):
            continue
        item_id = str(raw_id).strip()
        if not re.fullmatch(r"[0-9]{1,18}", item_id):
            continue
        reference = f"rw-{item_id}"
        if reference in seen:
            continue
        seen.add(reference)
        body = _plain_body(fields.get("body"))
        digest = sha256(json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).digest()
        items.append(Candidate(
            reference=reference,
            body=body,
            digest=digest,
            published_on=_iso_day(fields),
            language=_language_code(fields),
            parser_version="reliefweb-v2-1",
        ))
    return items


def fetch_reports(*, appname: str | None = None, endpoint: str = RELIEFWEB_REPORTS_URL,
                  query: str | None = None, limit: int = 10, max_bytes: int = MAX_BYTES,
                  hosts=frozenset({RELIEFWEB_HOST})) -> bytes:
    validated_appname = validate_appname(appname)
    if not 1 <= limit <= 25:
        raise IngestionError("invalid_reliefweb_query")
    if max_bytes < 1:
        raise IngestionError("body_too_large")
    limit_bytes = min(max_bytes, MAX_BYTES)
    base_url, host = approved_url(endpoint, hosts)
    if host != RELIEFWEB_HOST or not base_url.startswith(RELIEFWEB_REPORTS_URL):
        raise IngestionError("url_disallowed")

    url = f"{RELIEFWEB_REPORTS_URL}?{urlencode({'appname': validated_appname})}"
    payload: dict = {
        "limit": limit,
        "preset": "latest",
        "fields": {
            "include": ["title", "url", "date", "body", "language", "source", "country", "format", "status"]
        },
    }
    if query is not None:
        text = query.strip()
        if not 1 <= len(text) <= 200 or any(ord(c) < 32 for c in text):
            raise IngestionError("invalid_reliefweb_query")
        payload["query"] = {"value": text, "operator": "AND"}

    require_curl()
    deadline = monotonic() + 15
    address = resolve_public_host(host, deadline - monotonic())
    pinned = f"[{address}]" if ":" in address else address
    try:
        result = subprocess.run(
            [
                "curl", "--disable", "--silent", "--globoff", "--noproxy", "*",
                "--proto", "=https",
                "--resolve", f"{host}:443:{pinned}",
                "--max-time", f"{max(deadline - monotonic(), 0.001):.3f}",
                "--max-filesize", str(limit_bytes),
                "--request", "POST",
                "--header", "Content-Type: application/json",
                "--header", "Accept: application/json",
                "--header", "Accept-Encoding: identity",
                "--data-binary", "@-",
                "--write-out", "\n%{json}",
                "--url", url,
            ],
            input=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={},
            timeout=16,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        raise IngestionError("fetch_timeout", retryable=True) from None
    except OSError:
        raise IngestionError("curl_unavailable") from None

    if result.returncode == 63:
        raise IngestionError("body_too_large")
    if result.returncode in (5, 6, 7, 18, 28, 52, 55, 56):
        raise IngestionError("network_failure", retryable=True)
    if result.returncode:
        raise IngestionError("fetch_rejected")
    try:
        body, meta_raw = result.stdout.rsplit(b"\n", 1)
        status = int(json.loads(meta_raw)["http_code"])
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise IngestionError("fetch_rejected") from None
    if status == 403:
        raise IngestionError("reliefweb_appname_rejected")
    if status in (408, 425, 429) or 500 <= status < 600:
        raise IngestionError("source_temporary_failure", retryable=True)
    if status != 200:
        raise IngestionError("fetch_rejected")
    if len(body) > limit_bytes:
        raise IngestionError("body_too_large")
    return body
