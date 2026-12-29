"""Lightweight HDX CKAN API adapter keeping aggregate datasets separate from incident claims."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from urllib.parse import urlencode

from psycopg.types.json import Jsonb

from .documents import PERMITTED_TYPES
from .feed import IngestionError, MAX_BYTES, approved_url, fetch_content

HDX_HOST = "data.humdata.org"
HDX_SEARCH_URL = "https://data.humdata.org/api/3/action/package_search"
DEFAULT_HDX_QUERIES = (
    "civilian casualties",
    "civilian protection",
    "humanitarian needs",
    "food insecurity",
    "refugees",
    "conflict",
)
APPROVED_LICENSES = frozenset({
    "cc-by",
    "cc-by-igo",
    "cc-by-4.0",
    "cc-by-3.0",
    "cc-zero",
    "odc-by",
    "odc-pddl",
    "public-domain",
})
_DOWNLOAD_TYPES = PERMITTED_TYPES | frozenset({"text/csv"})


@dataclass(frozen=True)
class HDXDataset:
    dataset_id: str
    name: str
    title: str
    organization_title: str | None
    license_id: str | None
    license_title: str | None
    license_url: str | None
    license_approved: bool
    metadata_modified: datetime | None
    query_tag: str
    caveats: str | None
    resources: list[dict]
    payload_sha256: bytes


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_package_search(raw: bytes, query_tag: str) -> list[HDXDataset]:
    if len(raw) > MAX_BYTES:
        raise IngestionError("body_too_large")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        raise IngestionError("invalid_hdx_response") from None
    if not isinstance(data, dict) or data.get("success") is not True:
        raise IngestionError("invalid_hdx_response")
    rows = (data.get("result") or {}).get("results") if isinstance(data.get("result"), dict) else None
    if not isinstance(rows, list):
        raise IngestionError("invalid_hdx_response")

    datasets: list[HDXDataset] = []
    for pkg in rows[:25]:
        if not isinstance(pkg, dict):
            continue
        dataset_id = str(pkg.get("id") or "").strip()
        name = str(pkg.get("name") or "").strip()
        title = str(pkg.get("title") or "").strip()
        if not dataset_id or not name or not title:
            continue
        license_id = (str(pkg.get("license_id") or "").strip().lower() or None)
        org = pkg.get("organization") if isinstance(pkg.get("organization"), dict) else {}
        clean_resources = []
        for res in (pkg.get("resources") or [])[:20]:
            if not isinstance(res, dict):
                continue
            r_url = str(res.get("download_url") or res.get("url") or "").strip()
            clean_resources.append({
                "id": str(res.get("id") or "")[:64],
                "name": str(res.get("name") or "")[:200],
                "format": str(res.get("format") or "").upper()[:16],
                "url": r_url[:512] if r_url.startswith("https://") else None,
                "broken_link": bool(res.get("broken_link")),
                "size": res.get("size") if type(res.get("size")) is int else None,
            })
        digest = sha256(json.dumps(pkg, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).digest()
        datasets.append(HDXDataset(
            dataset_id=dataset_id[:128],
            name=name[:255],
            title=title[:300],
            organization_title=str(org.get("title") or "")[:200] or None,
            license_id=license_id,
            license_title=str(pkg.get("license_title") or "")[:200] or None,
            license_url=str(pkg.get("license_url") or "")[:512] or None,
            license_approved=license_id in APPROVED_LICENSES if license_id else False,
            metadata_modified=_parse_ts(pkg.get("metadata_modified")),
            query_tag=query_tag[:120],
            caveats=str(pkg.get("caveats") or "")[:2000] or None,
            resources=clean_resources,
            payload_sha256=digest,
        ))
    return datasets


def search_datasets(query: str, *, rows: int = 10, max_bytes: int = MAX_BYTES) -> list[HDXDataset]:
    text = query.strip()
    if not 1 <= len(text) <= 200 or any(ord(c) < 32 for c in text) or not 1 <= rows <= 25:
        raise IngestionError("invalid_hdx_query")
    url = f"{HDX_SEARCH_URL}?{urlencode({'q': text, 'rows': str(rows)})}"
    raw = fetch_content(url, {HDX_HOST}, {"application/json"}, min(max_bytes, MAX_BYTES))
    return parse_package_search(raw, text)


def store_datasets(db, source_id: str, datasets: list[HDXDataset]) -> int:
    stored = 0
    for ds in datasets:
        db.execute("""
            INSERT INTO evidence.hdx_datasets (
                dataset_id, name, title, organization_title, license_id, license_title,
                license_url, license_approved, metadata_modified, query_tag, caveats,
                resources, payload_sha256, source_id, synced_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp())
            ON CONFLICT (dataset_id) DO UPDATE SET
                title = excluded.title,
                organization_title = excluded.organization_title,
                license_id = excluded.license_id,
                license_title = excluded.license_title,
                license_url = excluded.license_url,
                license_approved = excluded.license_approved,
                metadata_modified = excluded.metadata_modified,
                query_tag = excluded.query_tag,
                caveats = excluded.caveats,
                resources = excluded.resources,
                payload_sha256 = excluded.payload_sha256,
                source_id = excluded.source_id,
                synced_at = clock_timestamp()
            """, (
            ds.dataset_id, ds.name, ds.title, ds.organization_title, ds.license_id, ds.license_title,
            ds.license_url, ds.license_approved, ds.metadata_modified, ds.query_tag, ds.caveats,
            Jsonb(ds.resources), ds.payload_sha256, source_id,
        ))
        stored += 1
    return stored


def download_resource(dataset: HDXDataset, resource: dict, *, approved_hosts,
                      content_type: str, max_bytes: int = MAX_BYTES) -> bytes:
    """Download a permitted resource only when dataset license is approved and host is allowlisted."""
    if not dataset.license_approved:
        raise IngestionError("license_disallowed")
    if resource.get("broken_link"):
        raise IngestionError("source_unavailable")
    url = resource.get("url") or ""
    if not re.fullmatch(r"https://[^\s]+", url):
        raise IngestionError("url_disallowed")
    clean_url, _ = approved_url(url, approved_hosts)
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
    if ctype not in _DOWNLOAD_TYPES:
        raise IngestionError("unsupported_document_type")
    return fetch_content(clean_url, approved_hosts, {ctype}, min(max_bytes, MAX_BYTES))
