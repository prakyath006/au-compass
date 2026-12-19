import hashlib
import ipaddress
import json
import re
import socket
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Lock
from typing import Callable, Literal
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from protego import Protego
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AGENT = "AUCompassDiscovery"
_UNRESERVED = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")


class CrawlError(Exception):
    pass


def canonical_url(value: str) -> str:
    if re.search(r"[\x00-\x20\x7f\\]", value) or len(value) > 2048:
        raise CrawlError("invalid URL")
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").encode("idna").decode().lower()
        port = parts.port
    except (UnicodeError, ValueError) as error:
        raise CrawlError("invalid URL") from error
    if (
        parts.scheme != "https"
        or port not in (None, 443)
        or parts.username is not None
        or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host)
        or not re.search(r"[a-z]", host.rsplit(".", 1)[-1])
    ):
        raise CrawlError("HTTPS domain URLs only")

    def normalize(component: str) -> str:
        if re.search(r"%(?![0-9a-fA-F]{2})|%25", component, re.IGNORECASE):
            raise CrawlError("ambiguous URL encoding")
        return re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda m: chr(int(m[1], 16)) if chr(int(m[1], 16)) in _UNRESERVED else m[0].upper(),
            component,
        )

    path = normalize(parts.path or "/")
    if (
        re.search(r"%2F|%5C|//", path)
        or any(s in {".", ".."} for s in path.split("/"))
        or re.search(r"[\x00-\x20\x7f]", unquote(path + parts.query))
    ):
        raise CrawlError("ambiguous URL path")
    return urlunsplit(("https", host, path, normalize(parts.query), ""))


class Rule(BaseModel):
    url: str
    prefix: bool = False
    product: str = ""
    context: str = ""
    category: Literal["savings", "current", "deposit", "card"] | None = None
    authority: Literal["product-page", "published-terms", "fee-schedule", "policy", "unspecified"] = (
        "unspecified"
    )

    @field_validator("url")
    @classmethod
    def canonicalize(cls, value: str) -> str:
        try:
            return canonical_url(value)
        except CrawlError as error:
            raise ValueError(str(error)) from None

    @model_validator(mode="after")
    def check_prefix(self):
        if self.prefix and (not self.url.endswith("/") or urlsplit(self.url).query):
            raise ValueError("Prefix rules must identify a directory without a query string")
        return self

    def matches(self, url: str) -> bool:
        return self.url == url if not self.prefix else url.startswith(self.url) and not urlsplit(url).query


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    corpus: str = Field(pattern=r"^(local|approved)$")
    approval_reference: str = ""
    domains: list[str] = Field(min_length=1)
    sitemap_seeds: list[str] = Field(default_factory=list)
    document_seeds: list[str] = Field(default_factory=list)
    sitemap_rules: list[Rule] = Field(default_factory=list)
    document_rules: list[Rule] = Field(min_length=1)
    exclusions: list[Rule] = Field(default_factory=list)
    max_urls: int = Field(default=10_000, ge=1, le=100_000)
    max_sitemaps: int = Field(default=100, ge=1, le=1000)
    workers: int = Field(default=4, ge=1, le=16)
    requests_per_second: float = Field(default=2, gt=0, le=10)
    timeout_seconds: float = Field(default=10, ge=1, le=60)
    max_bytes: int = Field(default=4_000_000, ge=1024, le=20_000_000)
    retries: int = Field(default=2, ge=0, le=4)
    max_redirects: int = Field(default=3, ge=0, le=8)

    @model_validator(mode="after")
    def verify_scope(self):
        domains = set(self.domains)
        try:
            if any(canonical_url(f"https://{domain}/") != f"https://{domain}/" for domain in domains):
                raise ValueError("Domains must be canonical hostnames")
        except CrawlError:
            raise ValueError("Domains must be canonical hostnames") from None
        for rules in (self.sitemap_rules, self.document_rules, self.exclusions):
            if len({(rule.url, rule.prefix) for rule in rules}) != len(rules):
                raise ValueError("Conflicting URL rules")
            if any(urlsplit(rule.url).hostname not in domains for rule in rules):
                raise ValueError("URL rules must belong to approved domains")
        if not (self.sitemap_seeds or self.document_seeds):
            raise ValueError("Provide sitemap or document seeds")
        if self.corpus == "local" and any(not d.endswith(".invalid") for d in domains):
            raise ValueError("Local fixtures require reserved .invalid hosts")
        if self.corpus == "approved" and not self.approval_reference.strip():
            raise ValueError("Approved crawling requires an approval reference")
        return self

    def permit(self, url: str, kind: str) -> Rule:
        if urlsplit(url).hostname not in self.domains or any(r.matches(url) for r in self.exclusions):
            raise CrawlError("URL excluded by policy")
        rules = self.sitemap_rules if kind == "sitemap" else self.document_rules
        matching = [rule for rule in rules if rule.matches(url)]
        if not matching:
            raise CrawlError("URL outside approved scope")
        return max(matching, key=lambda rule: (len(rule.url), not rule.prefix))

    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes = b""


class FixtureTransport:
    def __init__(self, directory: Path, maximum: int, responses: dict | None = None):
        self.directory = directory.resolve()
        self.maximum = maximum
        self.responses = (
            json.loads((directory / "responses.json").read_text(encoding="utf-8"))
            if responses is None
            else responses
        )

    def __call__(self, url: str) -> Response:
        entry = self.responses.get(url, {"status": 404})
        if entry.get("timeout"):
            raise TimeoutError
        body = b""
        if "file" in entry:
            target = (self.directory / entry["file"]).resolve()
            if not target.is_relative_to(self.directory):
                raise CrawlError("fixture path outside directory")
            with target.open("rb") as stream:
                body = stream.read(self.maximum + 1)
        return Response(entry.get("status", 200), entry.get("headers", {}), body)


def public_ip(host: str) -> str:
    try:
        addresses = {
            ipaddress.ip_address(record[4][0])
            for record in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        }
    except OSError:
        raise CrawlError("DNS lookup failed") from None
    if not addresses or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in addresses):
        raise CrawlError("non-public address rejected")
    return str(min(addresses, key=lambda ip: (ip.version, int(ip))))


class NetworkTransport:
    def __init__(self, manifest: Manifest, *, enabled: bool):
        if manifest.corpus != "approved" or not enabled:
            raise CrawlError("live crawling is disabled")
        self.manifest = manifest
        self.direct_inventory = not manifest.sitemap_seeds
        self.stopped = False
        if self.direct_inventory and (manifest.workers != 1 or manifest.retries != 0):
            raise CrawlError("Direct network inventories require one worker and zero retries")

    def __call__(self, url: str) -> Response:
        if self.stopped:
            raise CrawlError("Direct network inventory stopped after an access denial or rate limit")
        host = urlsplit(url).hostname
        destination = httpx.URL(url).copy_with(host=public_ip(host))
        deadline = time.monotonic() + self.manifest.timeout_seconds
        try:
            with (
                httpx.Client(trust_env=False, timeout=self.manifest.timeout_seconds) as client,
                client.stream(
                    "GET",
                    destination,
                    headers={"Host": host, "User-Agent": AGENT, "Accept-Encoding": "identity"},
                    extensions={"sni_hostname": host},
                ) as reply,
            ):
                headers = dict(reply.headers)
                if self.direct_inventory and (reply.status_code in {401, 403, 407, 429, 451}
                                              or headers.get("cf-mitigated")):
                    self.stopped = True
                    return Response(403 if reply.status_code == 200 else reply.status_code, headers)
                if reply.status_code != 200:
                    return Response(reply.status_code, headers)
                if headers.get("content-encoding", "identity").lower() != "identity":
                    raise CrawlError("unsupported content encoding")
                body = bytearray()
                for part in reply.iter_raw():
                    if time.monotonic() > deadline or len(body) + len(part) > self.manifest.max_bytes:
                        raise CrawlError("response time or size limit exceeded")
                    body.extend(part)
                if self.direct_inventory and headers.get("content-type", "").startswith("text/html") and re.search(
                    rb"<title>\s*(?:just a moment|attention required|access denied|request blocked)|_cf_chl_opt|/cdn-cgi/challenge-platform/",
                    body, re.IGNORECASE,
                ):
                    self.stopped = True
                    return Response(403, headers | {"cf-mitigated": "challenge-markup"})
                return Response(200, headers, bytes(body))
        except httpx.TimeoutException:
            raise TimeoutError from None
        except httpx.TransportError:
            return Response(503, {})


@dataclass
class Attempt:
    original: str
    kind: str
    status: str
    canonical: str | None = None
    reason: str | None = None
    requests: int = 0
    body: bytes = b""
    media: str = ""
    retrieved_at: datetime | None = None
    extracted: bool = False
    capture_method: str | None = None
    declared_effective_date: date | None = None
    inventory_category: str | None = None


def approved_transport(manifest: Manifest, *, enabled: bool, chromium: bool = False):
    if chromium:
        from app.browser_crawl import ChromiumTransport

        return ChromiumTransport(manifest, enabled=enabled)
    return NetworkTransport(manifest, enabled=enabled)


class Crawler:
    def __init__(self, manifest: Manifest, transport: Callable[[str], Response]):
        self.manifest = manifest
        self.transport = transport
        self.robots: dict[str, Protego | str] = {}
        self.rate_lock = Lock()
        self.next_time = 0.0

    def request(self, url: str, attempt: Attempt, spacing: float = 0) -> Response:
        for retry in range(self.manifest.retries + 1):
            with self.rate_lock:
                time.sleep(max(0, self.next_time - time.monotonic()))
                self.next_time = time.monotonic() + max(spacing, 1 / self.manifest.requests_per_second)
            attempt.requests += 1
            try:
                reply = self.transport(url)
            except TimeoutError:
                if retry == self.manifest.retries:
                    raise CrawlError("request timed out") from None
                time.sleep(0.25 * 2**retry)
                continue
            if reply.status not in {429, 500, 502, 503, 504} or retry == self.manifest.retries:
                return reply
            retry_after = reply.headers.get("retry-after")
            if retry_after and (not retry_after.isdecimal() or len(retry_after) > 2 or int(retry_after) > 10):
                return reply
            time.sleep(max(0.25 * 2**retry, int(retry_after or 0)))
        raise AssertionError("retry loop did not return")

    def prepare_robots(self) -> None:
        for host in self.manifest.domains:
            url = f"https://{host}/robots.txt"
            self.robots[host] = "robots policy unavailable"
            if any(rule.matches(url) for rule in self.manifest.exclusions):
                continue
            try:
                reply = self.request(url, Attempt(url, "robots", "failed"))
                if reply.status in {404, 410}:
                    self.robots[host] = Protego.parse("")
                elif reply.status != 200:
                    self.robots[host] = f"robots policy unavailable (HTTP {reply.status})"
                elif (
                    len(reply.body) <= self.manifest.max_bytes
                    and reply.headers.get("content-type", "").split(";")[0] == "text/plain"
                ):
                    self.robots[host] = Protego.parse(reply.body.decode("utf-8-sig"))
            except (CrawlError, OSError, UnicodeError):
                continue

    def fetch(self, url: str, kind: str) -> Attempt:
        attempt = Attempt(url, kind, "failed")
        try:
            current = canonical_url(url)
            attempt.canonical = current
            self.manifest.permit(current, kind)
        except CrawlError as error:
            attempt.status, attempt.reason = "excluded", str(error)
            return attempt
        for hop in range(self.manifest.max_redirects + 1):
            try:
                rules = self.robots.get(urlsplit(current).hostname, "robots policy unavailable")
                if isinstance(rules, str):
                    raise CrawlError(rules)
                if not rules.can_fetch(current, AGENT):
                    attempt.status, attempt.reason = "excluded", "robots policy"
                    return attempt
                rate = rules.request_rate(AGENT)
                spacing = max(
                    rules.crawl_delay(AGENT) or 0,
                    rate.seconds / rate.requests if rate and rate.requests else 0,
                )
                if spacing > 60:
                    raise CrawlError("robots request interval exceeds configured support")
                reply = self.request(current, attempt, spacing)
                if reply.status in {301, 302, 303, 307, 308}:
                    if hop == self.manifest.max_redirects or not reply.headers.get("location"):
                        raise CrawlError("redirect limit or missing location")
                    target = canonical_url(urljoin(current, reply.headers["location"]))
                    self.manifest.permit(target, kind)
                    if kind == "document":
                        original_scope = self.manifest.permit(attempt.canonical, kind)
                        target_scope = self.manifest.permit(target, kind)
                        if (original_scope.product, original_scope.context) != (
                            target_scope.product,
                            target_scope.context,
                        ):
                            raise CrawlError("redirect crosses document scope")
                    current = target
                    continue
                if reply.status == 410 and kind == "document":
                    attempt.status, attempt.reason = "excluded", "HTTP 410 confirmed removal"
                    return attempt
                if reply.status != 200:
                    raise CrawlError(f"HTTP {reply.status}")
                attempt.retrieved_at = datetime.now(UTC)
                media = reply.headers.get("content-type", "").split(";")[0].strip().lower()
                expected = (
                    {"text/xml", "application/xml"} if kind == "sitemap" else {"text/html", "application/pdf"}
                )
                if media not in expected or not reply.body or len(reply.body) > self.manifest.max_bytes:
                    attempt.status, attempt.reason = "incomplete", "unsupported media type or document size"
                    return attempt
                attempt.status, attempt.canonical = "discovered", current
                attempt.body, attempt.media = reply.body, media
                return attempt
            except CrawlError as error:
                attempt.reason = str(error)
                return attempt
            except OSError:
                attempt.reason = "document transport failure"
                return attempt
        return attempt

    def discover(self) -> tuple[list[Attempt], list[str]]:
        self.prepare_robots()
        sitemaps = list(self.manifest.sitemap_seeds)
        urls = list(self.manifest.document_seeds)
        attempts, seen = [], set()
        for seed in sitemaps:
            if seed in seen:
                continue
            seen.add(seed)
            if len(seen) > self.manifest.max_sitemaps:
                raise CrawlError("sitemap limit exceeded")
            result = self.fetch(seed, "sitemap")
            attempts.append(result)
            if result.status != "discovered":
                continue
            try:
                kind, entries = sitemap_entries(result.body)
                if kind == "sitemapindex":
                    sitemaps.extend(entries)
                    if len(sitemaps) > self.manifest.max_sitemaps * 2:
                        raise CrawlError("sitemap queue limit exceeded")
                else:
                    urls.extend(entries)
                    if len(urls) > self.manifest.max_urls:
                        raise CrawlError("document inventory limit exceeded")
            except CrawlError as error:
                result.status, result.reason = "failed", str(error)
            finally:
                result.body = b""
        if len(urls) > self.manifest.max_urls:
            raise CrawlError("document inventory limit exceeded")
        distinct, duplicates, seen = [], [], set()
        for original in dict.fromkeys(urls):
            try:
                url = canonical_url(original)
            except CrawlError:
                distinct.append(original)
                continue
            if url in seen:
                duplicates.append(Attempt(original, "document", "duplicate", url, "duplicate canonical URL"))
            else:
                seen.add(url)
                distinct.append(original)
        return attempts + duplicates, distinct


def sitemap_entries(payload: bytes) -> tuple[str, list[str]]:
    try:
        root = ElementTree.fromstring(payload, forbid_dtd=True)
    except (ElementTree.ParseError, DefusedXmlException):
        raise CrawlError("invalid sitemap XML") from None
    tag = root.tag.rsplit("}", 1)[-1]
    expected = {"urlset": "url", "sitemapindex": "sitemap"}.get(tag)
    if expected is None:
        raise CrawlError("unsupported sitemap type")
    return tag, [
        location.text.strip()
        for item in root
        if item.tag.rsplit("}", 1)[-1] == expected
        for location in item
        if location.tag.rsplit("}", 1)[-1] == "loc" and location.text
    ]
