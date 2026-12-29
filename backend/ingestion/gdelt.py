"""GDELT DOC 2.0 discovery-only connector with global persistent rate limiting and circuit breaking."""

import json
import re
import secrets
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from random import randint
from time import monotonic
from urllib.parse import urlencode, urlsplit

from psycopg.types.json import Jsonb

from .feed import IngestionError, MAX_BYTES, approved_url, require_curl, resolve_public_host

GDELT_HOST = "api.gdeltproject.org"
GDELT_DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_LOCK = 0x4744454C545F4C4B
MIN_INTERVAL_SECONDS = 10
DEFAULT_POLL_INTERVAL_SECONDS = 1800
CACHE_TTL_SECONDS = 1800
CIRCUIT_FAILURE_THRESHOLD = 3
CIRCUIT_OPEN_SECONDS = 900
MAX_BACKOFF_SECONDS = 1800

_RATE_LIMIT_PHRASES = (
    "limit requests",
    "one every 5 seconds",
    "too many requests",
    "rate limit",
    "please slow down",
)
_TIMESPAN_PATTERN = re.compile(r"^[1-9][0-9]{0,3}[mhdw]$")


@dataclass(frozen=True)
class DiscoveryItem:
    url: str
    url_sha256: bytes
    domain: str
    title: str | None
    seendate: str | None
    language: str | None
    sourcecountry: str | None
    permitted_for_fetch: bool


def query_hash(query: str, timespan: str, max_records: int, allowed_domains: list[str]) -> bytes:
    canonical = json.dumps(
        {
            "query": query.strip(),
            "timespan": timespan.strip().lower(),
            "max_records": max_records,
            "allowed_domains": sorted({d.lower() for d in allowed_domains}),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(canonical).digest()


def parse_retry_after(header_value: str | None) -> int | None:
    if not header_value:
        return None
    raw = header_value.strip()
    if raw.isdigit():
        return max(MIN_INTERVAL_SECONDS, min(3600, int(raw)))
    try:
        target = parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        delta = int((target - datetime.now(timezone.utc)).total_seconds())
        return max(MIN_INTERVAL_SECONDS, min(3600, delta))
    except (ValueError, TypeError, OverflowError):
        return None


def is_rate_limited(status: int, content_type: str, body: bytes) -> bool:
    if status in (429, 503):
        return True
    sample = body[:1024].decode("utf-8", errors="ignore").lower()
    if any(phrase in sample for phrase in _RATE_LIMIT_PHRASES):
        return True
    if status == 200 and "json" not in (content_type or "").lower() and sample.strip():
        return True
    return False


def parse_articles(raw: bytes, content_type: str, allowed_domains: frozenset[str]) -> tuple[dict, list[DiscoveryItem]]:
    if len(raw) > MAX_BYTES:
        raise IngestionError("body_too_large")
    if is_rate_limited(200, content_type, raw):
        raise IngestionError("gdelt_rate_limited", retryable=True)
    if "json" not in (content_type or "").lower():
        raise IngestionError("fetch_type_disallowed")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise IngestionError("gdelt_invalid_json", retryable=True) from None
    if not isinstance(data, dict):
        raise IngestionError("gdelt_invalid_json", retryable=True)
    articles = data.get("articles")
    if articles is None:
        return data, []
    if not isinstance(articles, list):
        raise IngestionError("gdelt_invalid_json", retryable=True)

    seen: set[bytes] = set()
    items: list[DiscoveryItem] = []
    for entry in articles[:50]:
        if not isinstance(entry, dict):
            continue
        url = (entry.get("url") or "").strip()
        if not url or len(url) > 2048:
            continue
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower()
            clean_url, host = approved_url(url, {host})
        except (ValueError, IngestionError):
            continue
        digest = sha256(clean_url.encode("utf-8")).digest()
        if digest in seen:
            continue
        seen.add(digest)
        title = entry.get("title")
        seendate = entry.get("seendate")
        language = entry.get("language")
        country = entry.get("sourcecountry")
        items.append(DiscoveryItem(
            url=clean_url,
            url_sha256=digest,
            domain=host,
            title=str(title)[:300] if isinstance(title, str) and title.strip() else None,
            seendate=str(seendate)[:40] if isinstance(seendate, str) and seendate.strip() else None,
            language=str(language)[:40] if isinstance(language, str) and language.strip() else None,
            sourcecountry=str(country)[:80] if isinstance(country, str) and country.strip() else None,
            permitted_for_fetch=host in allowed_domains,
        ))
    return data, items


def backoff_seconds(consecutive_failures: int, retry_after: int | None = None) -> int:
    if retry_after is not None:
        return max(MIN_INTERVAL_SECONDS, retry_after) + randint(1, 5)
    exp = min(MAX_BACKOFF_SECONDS, MIN_INTERVAL_SECONDS * (2 ** min(consecutive_failures, 8)))
    return exp + randint(1, 10)


def _acquire_rate_slot(db) -> tuple[bool, str | None]:
    # Max 1 concurrent GDELT request across ALL worker processes.
    locked = db.execute("SELECT pg_try_advisory_lock(%s) AS ok", (GDELT_LOCK,)).fetchone()["ok"]
    if not locked:
        return False, "gdelt_busy"
    row = db.execute("""
        SELECT next_allowed_at, circuit_open_until,
               next_allowed_at > clock_timestamp() AS waiting,
               circuit_open_until IS NOT NULL AND circuit_open_until > clock_timestamp() AS circuit_open
        FROM evidence.connector_rate_limits WHERE connector = 'gdelt'
        """).fetchone()
    if row is None:
        db.execute("INSERT INTO evidence.connector_rate_limits (connector) VALUES ('gdelt') ON CONFLICT DO NOTHING")
        db.execute("UPDATE evidence.connector_rate_limits SET next_allowed_at = clock_timestamp() + make_interval(secs => %s), updated_at = clock_timestamp() WHERE connector = 'gdelt'", (MIN_INTERVAL_SECONDS,))
        return True, None
    if row["circuit_open"]:
        db.execute("SELECT pg_advisory_unlock(%s)", (GDELT_LOCK,))
        return False, "gdelt_circuit_open"
    if row["waiting"]:
        db.execute("SELECT pg_advisory_unlock(%s)", (GDELT_LOCK,))
        return False, "gdelt_rate_wait"
    db.execute("""
        UPDATE evidence.connector_rate_limits
        SET next_allowed_at = clock_timestamp() + make_interval(secs => %s), updated_at = clock_timestamp()
        WHERE connector = 'gdelt'
        """, (MIN_INTERVAL_SECONDS,))
    return True, None


def _release_rate_slot(db, *, status: int | None, error: str | None, retry_after: int | None = None) -> None:
    try:
        if error is None:
            db.execute("""
                UPDATE evidence.connector_rate_limits
                SET consecutive_failures = 0, circuit_open_until = NULL,
                    last_status = %s, last_error = NULL,
                    next_allowed_at = greatest(next_allowed_at, clock_timestamp() + make_interval(secs => %s)),
                    updated_at = clock_timestamp()
                WHERE connector = 'gdelt'
                """, (status, MIN_INTERVAL_SECONDS))
        else:
            prev = db.execute(
                "SELECT consecutive_failures FROM evidence.connector_rate_limits WHERE connector = 'gdelt'"
            ).fetchone()
            failures = (prev["consecutive_failures"] if prev else 0) + 1
            delay = backoff_seconds(failures, retry_after)
            open_circuit = failures >= CIRCUIT_FAILURE_THRESHOLD
            db.execute("""
                UPDATE evidence.connector_rate_limits
                SET consecutive_failures = %s,
                    circuit_open_until = CASE WHEN %s THEN clock_timestamp() + make_interval(secs => %s) ELSE circuit_open_until END,
                    next_allowed_at = greatest(next_allowed_at, clock_timestamp() + make_interval(secs => %s)),
                    last_status = %s, last_error = %s, updated_at = clock_timestamp()
                WHERE connector = 'gdelt'
                """, (failures, open_circuit, CIRCUIT_OPEN_SECONDS, delay, status, error))
    finally:
        db.execute("SELECT pg_advisory_unlock(%s)", (GDELT_LOCK,))


def _http_get_gdelt(query: str, timespan: str, max_records: int, max_bytes: int) -> tuple[int, str, str | None, bytes]:
    if not query.strip() or len(query) > 256 or any(ord(c) < 32 for c in query):
        raise IngestionError("invalid_gdelt_query")
    if not _TIMESPAN_PATTERN.fullmatch(timespan):
        raise IngestionError("invalid_gdelt_query")
    if not 1 <= max_records <= 50:
        raise IngestionError("invalid_gdelt_query")
    limit_bytes = min(max_bytes, MAX_BYTES)
    params = urlencode({
        "query": query.strip(),
        "mode": "artlist",
        "timespan": timespan,
        "maxrecords": str(max_records),
        "format": "json",
    })
    url = f"{GDELT_DOC_URL}?{params}"
    url, host = approved_url(url, {GDELT_HOST})
    require_curl()
    deadline = monotonic() + 15
    address = resolve_public_host(host, deadline - monotonic())
    pinned = f"[{address}]" if ":" in address else address
    meta_sep = f"\n__THR_META_{secrets.token_hex(16)}__\n".encode("ascii")
    hdr_sep = f"\n__THR_HDR_{secrets.token_hex(16)}__\n".encode("ascii")
    write_out = meta_sep.decode("ascii") + "%{json}" + hdr_sep.decode("ascii") + "%{header_json}"
    try:
        result = subprocess.run(
            [
                "curl", "--disable", "--silent", "--globoff", "--noproxy", "*",
                "--proto", "=https",
                "--resolve", f"{host}:443:{pinned}",
                "--max-time", f"{max(deadline - monotonic(), 0.001):.3f}",
                "--max-filesize", str(limit_bytes),
                "--header", "Accept: application/json",
                "--header", "Accept-Encoding: identity",
                "--write-out", write_out,
                "--url", url,
            ],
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
        body, rest = result.stdout.rsplit(meta_sep, 1)
        meta_raw, headers_raw = rest.split(hdr_sep, 1)
        meta = json.loads(meta_raw)
        headers = json.loads(headers_raw)
        status = int(meta["http_code"])
        content_type = meta.get("content_type") or ""
        retry_vals = headers.get("retry-after") or []
        retry_after = retry_vals[0] if isinstance(retry_vals, list) and retry_vals else None
        return status, content_type, retry_after, body
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise IngestionError("fetch_rejected") from None


def discover(db, source: dict, *, query: str, timespan: str = "24h",
             max_records: int = 10, allowed_domains: list[str] | None = None,
             cache_ttl: int = CACHE_TTL_SECONDS) -> dict:
    """Discover candidate URLs via GDELT DOC 2.0 with shared rate limits, cache, and URL deduplication.

    Caller should pass an autocommit=True connection (or commit around rate-limit updates) so
    backoff and circuit-breaker state persist even when an IngestionError is raised.
    """
    domains = [d.strip().lower() for d in (allowed_domains if allowed_domains is not None else (source.get("approved_hosts") or [])) if d.strip() and d.strip().lower() != GDELT_HOST]
    qhash = query_hash(query, timespan, max_records, domains)

    cached = db.execute("""
        SELECT response_json FROM evidence.gdelt_query_cache
        WHERE query_hash = %s AND expires_at > clock_timestamp()
        """, (qhash,)).fetchone()
    if cached is not None:
        _, items = parse_articles(json.dumps(cached["response_json"]).encode("utf-8"), "application/json", frozenset(domains))
        inserted = _store_discoveries(db, source["source_id"], qhash, items)
        return {"status": "cache_hit", "discovered": len(items), "inserted": inserted}

    acquired, reason = _acquire_rate_slot(db)
    if not acquired:
        return {"status": "deferred", "reason": reason}
    if not getattr(db, "autocommit", False):
        db.commit()

    status_code = None
    retry_after = None
    try:
        status_code, content_type, retry_raw, body = _http_get_gdelt(
            query, timespan, max_records, min(source.get("max_bytes") or MAX_BYTES, MAX_BYTES)
        )
        retry_after = parse_retry_after(retry_raw)
        if is_rate_limited(status_code, content_type, body):
            raise IngestionError("gdelt_rate_limited", retryable=True)
        if status_code != 200:
            raise IngestionError("source_temporary_failure" if 500 <= status_code < 600 else "fetch_rejected",
                                 retryable=500 <= status_code < 600)
        payload, items = parse_articles(body, content_type, frozenset(domains))
        db.execute("DELETE FROM evidence.gdelt_query_cache WHERE expires_at <= clock_timestamp()")
        db.execute("""
            INSERT INTO evidence.gdelt_query_cache (query_hash, fetched_at, expires_at, response_json)
            VALUES (%s, clock_timestamp(), clock_timestamp() + make_interval(secs => %s), %s)
            ON CONFLICT (query_hash) DO UPDATE SET
                fetched_at = excluded.fetched_at,
                expires_at = excluded.expires_at,
                response_json = excluded.response_json
            """, (qhash, cache_ttl, Jsonb(payload)))
        inserted = _store_discoveries(db, source["source_id"], qhash, items)
        _release_rate_slot(db, status=status_code, error=None)
        if not getattr(db, "autocommit", False):
            db.commit()
        return {"status": "ok", "discovered": len(items), "inserted": inserted}
    except IngestionError as exc:
        _release_rate_slot(db, status=status_code, error=exc.code, retry_after=retry_after)
        if not getattr(db, "autocommit", False):
            db.commit()
        raise


def _store_discoveries(db, source_id: str, qhash: bytes, items: list[DiscoveryItem]) -> int:
    inserted = 0
    for item in items:
        cur = db.execute("""
            INSERT INTO evidence.gdelt_discoveries (
                url_sha256, url, domain, title, seendate, language,
                sourcecountry, source_id, query_hash, permitted_for_fetch
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (url_sha256) DO NOTHING
            """, (
            item.url_sha256, item.url, item.domain, item.title, item.seendate,
            item.language, item.sourcecountry, source_id, qhash, item.permitted_for_fetch,
        ))
        inserted += cur.rowcount
    return inserted
