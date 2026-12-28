import ipaddress
import json
import re
import socket
import subprocess
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from functools import cache
from hashlib import sha256
from threading import BoundedSemaphore, Thread
from time import monotonic
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree.ElementTree import ParseError, tostring

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

MAX_BYTES = 1024 * 1024
RSS_TYPES = frozenset({"application/rss+xml", "application/xml", "text/xml"})
DNS_SLOTS = BoundedSemaphore(4)
MAX_REDIRECTS = 3
IPV6_GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")


class IngestionError(Exception):
    def __init__(self, code: str, *, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class Candidate:
    reference: str
    body: bytes
    digest: bytes
    published_on: date | None
    language: str
    parser_version: str


def approved_url(value: str, hosts) -> tuple[str, str]:
    if not value or any(not char.isascii() or not 33 <= ord(char) <= 126 for char in value) or "\\" in value:
        raise IngestionError("url_disallowed")
    try:
        url = urlsplit(value)
        host = url.hostname
        if (
            url.scheme != "https" or host is None or url.username is not None or url.password is not None
            or url.port not in (None, 443) or host not in hosts
            or url.netloc.lower() not in (host, f"{host}:443") or not host.rsplit(".", 1)[-1][:1].isalpha()
            or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", host)
        ):
            raise IngestionError("url_disallowed")
    except ValueError:
        raise IngestionError("url_disallowed") from None
    return urlunsplit(("https", host, url.path or "/", url.query, "")), host


def resolve_public_host(host: str, timeout: float) -> str:
    if timeout <= 0 or not DNS_SLOTS.acquire(blocking=False):
        raise IngestionError("dns_unavailable", retryable=True)
    result = Future()

    def resolve():
        try:
            result.set_result(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM))
        except OSError as error:
            result.set_exception(error)
        finally:
            DNS_SLOTS.release()

    Thread(target=resolve, daemon=True).start()
    try:
        addresses = [ipaddress.ip_address(entry[4][0]) for entry in result.result(timeout=timeout)]
    except (OSError, TimeoutError, ValueError):
        raise IngestionError("dns_unavailable", retryable=True) from None
    if not addresses:
        raise IngestionError("dns_unavailable", retryable=True)
    for address in addresses:
        if not address.is_global or address.is_multicast:
            raise IngestionError("network_disallowed")
        if isinstance(address, ipaddress.IPv6Address) and (
            address not in IPV6_GLOBAL_UNICAST or address.sixtofour is not None or address.teredo is not None
        ):
            raise IngestionError("network_disallowed")
    return str(addresses[0])


@cache
def require_curl():
    try:
        result = subprocess.run(["curl", "--disable", "--version"], capture_output=True, timeout=2, check=True)
    except (OSError, subprocess.SubprocessError):
        raise IngestionError("curl_unavailable") from None
    version = re.match(rb"curl (\d+)\.(\d+)", result.stdout)
    if not version or tuple(map(int, version.groups())) < (8, 4):
        raise IngestionError("curl_unavailable")


def request(url: str, host: str, address: str, limit: int, timeout: float):
    if timeout <= 0:
        raise IngestionError("fetch_timeout", retryable=True)
    pinned_address = f"[{address}]" if ":" in address else address
    try:
        result = subprocess.run([
            "curl", "--disable", "--silent", "--globoff", "--noproxy", "*", "--proto", "=https",
            "--resolve", f"{host}:443:{pinned_address}", "--max-time", f"{max(timeout, 0.001):.3f}",
            "--max-filesize", str(limit), "--header", "Accept-Encoding: identity",
            "--write-out", "\n%{json}\n%{header_json}", "--url", url,
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout + 1)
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
        body, metadata, headers = result.stdout.rsplit(b"\n", 2)
        return body, json.loads(metadata), json.loads(headers)
    except (ValueError, UnicodeError):
        raise IngestionError("fetch_rejected") from None


def fetch_feed(url: str, hosts, content_types, max_bytes: int) -> bytes:
    return fetch_content(url, hosts, RSS_TYPES.intersection(content_types), max_bytes)


def fetch_content(url: str, hosts, allowed_types, max_bytes: int) -> bytes:
    if not allowed_types or max_bytes < 1:
        raise IngestionError("fetch_type_disallowed")
    limit = min(max_bytes, MAX_BYTES)
    deadline = monotonic() + 15
    for hop in range(MAX_REDIRECTS + 1):
        url, host = approved_url(url, hosts)
        require_curl()
        address = resolve_public_host(host, deadline - monotonic())
        body, metadata, headers = request(url, host, address, limit, deadline - monotonic())
        status = metadata["http_code"]
        if status in (301, 302, 303, 307, 308):
            if hop == MAX_REDIRECTS or not metadata.get("redirect_url"):
                raise IngestionError("redirect_disallowed")
            url = urljoin(url, metadata["redirect_url"])
            continue
        if status in (401, 402, 403, 451):
            raise IngestionError("source_access_denied")
        if status in (404, 410):
            raise IngestionError("source_unavailable")
        if status in (408, 425, 429) or 500 <= status < 600:
            raise IngestionError("source_temporary_failure", retryable=True)
        if status != 200:
            raise IngestionError("fetch_rejected")
        if len(body) > limit:
            raise IngestionError("body_too_large")
        content_type = (metadata.get("content_type") or "").split(";", 1)[0].strip().lower()
        if content_type not in allowed_types or headers.get("content-encoding", ["identity"]) != ["identity"]:
            raise IngestionError("fetch_type_disallowed")
        return body
    raise IngestionError("redirect_disallowed")


def publication_day(value: str) -> date | None:
    try:
        timestamp = parsedate_to_datetime(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return timestamp.date() if timestamp.utcoffset() is not None else None


def parse_feed(body: bytes) -> list[Candidate]:
    if len(body) > MAX_BYTES:
        raise IngestionError("body_too_large")
    try:
        root = fromstring(body, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError, LookupError):
        raise IngestionError("invalid_feed") from None
    channel = root.find("channel") if root.tag == "rss" else None
    if channel is None:
        raise IngestionError("invalid_feed")
    items = []
    references = set()
    language = channel.findtext("language", "").strip().lower()
    for item in channel.findall("item")[:100]:
        identity = item.findtext("guid", "").strip()
        if not identity:
            link = item.findtext("link", "").strip()
            try:
                identity, _ = approved_url(link, {urlsplit(link).hostname})
            except (ValueError, IngestionError):
                continue
        if not identity:
            continue
        reference = "rss-" + sha256(identity.encode()).hexdigest()
        if reference in references:
            raise IngestionError("duplicate_feed_identity")
        references.add(reference)
        description = item.find("description")
        raw = (description.text or "").encode() if description is not None and not len(description) else b""
        item.tail = None
        digest = sha256(language.encode() + b"\x00" + tostring(item)).digest()
        items.append(Candidate(reference, raw, digest,
                               publication_day(item.findtext("pubDate", "")), language, "rss-item-1"))
    return items
