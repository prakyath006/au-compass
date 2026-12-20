"""Local intake for an explicitly authorised bundle of previously captured documents."""

import csv
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
import re
from typing import Literal
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.crawl import Attempt, CrawlError, Manifest, canonical_url, sitemap_entries

CSV_COLUMNS = ("url", "local_path", "retrieved_at", "category", "content_type")
HASHED_CSV_COLUMNS = (*CSV_COLUMNS, "sha256")
CATEGORIES = {"savings", "fixed_deposits", "credit_cards", "charges", "faqs"}


class SnapshotEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    url: str
    file: str
    media_type: Literal["text/html", "application/pdf"]
    captured_at: AwareDatetime
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    effective_date: date | None = None
    category: str | None = None


class SnapshotBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    approval_reference: str
    entries: list[SnapshotEntry] = Field(min_length=1, max_length=100)


class SnapshotInventory:
    """Implements the ingestion inventory contract without a network transport."""

    def __init__(self, manifest: Manifest, bundle_file: Path):
        self.root = bundle_file.resolve().parent
        with bundle_file.open("rb") as stream:
            metadata = stream.read(256_001)
        if len(metadata) > 256_000:
            raise CrawlError("Snapshot metadata exceeds the bundle limit")
        bundle = SnapshotBundle.model_validate_json(metadata)
        if bundle.approval_reference != manifest.approval_reference or any(not entry.sha256 for entry in bundle.entries):
            raise CrawlError("Snapshot authorisation or required file hashes are missing")
        self._set_inventory(manifest, bundle.entries)

    def _set_inventory(self, manifest, entries):
        if (manifest.corpus != "approved" or manifest.sitemap_seeds or manifest.sitemap_rules
                or any(rule.prefix for rule in manifest.document_rules)):
            raise CrawlError("Snapshot intake requires exact approved document seeds and no online sitemap discovery")
        self.manifest = manifest
        self.entries = {entry.url: entry for entry in entries}
        if (not self.entries or len(self.entries) != len(entries) or set(self.entries) != set(manifest.document_seeds)
                or len(self.entries) > manifest.max_urls):
            raise CrawlError("Snapshot bundle must cover exactly the bounded approved document seeds")
        for entry in entries:
            if canonical_url(entry.url) != entry.url or entry.captured_at > datetime.now(UTC):
                raise CrawlError("Snapshot URL or capture time is invalid")
            manifest.permit(entry.url, "document")

    def discover(self) -> tuple[list[Attempt], list[str]]:
        return [], list(self.entries)

    def fetch(self, url: str, kind: str) -> Attempt:
        if kind != "document" or url not in self.entries:
            raise CrawlError("URL is outside the supplied snapshot inventory")
        entry = self.entries[url]
        supplied = Path(entry.file)
        target = (self.root / supplied).resolve()
        if supplied.is_absolute() or not target.is_relative_to(self.root) or not target.is_file():
            raise CrawlError("Snapshot file must be inside the bundle directory")
        with target.open("rb") as stream:
            body = stream.read(self.manifest.max_bytes + 1)
        if not body or len(body) > self.manifest.max_bytes or (entry.sha256 and sha256(body).hexdigest() != entry.sha256):
            raise CrawlError("Snapshot size or SHA-256 does not match the approved bundle")
        if entry.media_type == "application/pdf":
            if not body.startswith(b"%PDF-"):
                raise CrawlError("Snapshot does not contain PDF bytes")
        else:
            self._verify_html(body, url)
        return Attempt(url, kind, "discovered", canonical=url, reason="authorised supplied snapshot",
                       body=body, media=entry.media_type, retrieved_at=entry.captured_at,
                       capture_method="supplied_snapshot", declared_effective_date=entry.effective_date,
                       inventory_category=entry.category)

    @staticmethod
    def _verify_html(body: bytes, url: str) -> None:
        if not re.search(rb"<(?:!doctype\s+html|html|head|body|main)[\s>]", body, re.IGNORECASE):
            raise CrawlError("Snapshot does not contain an HTML document")
        soup = BeautifulSoup(body, "html.parser", from_encoding="utf-8")
        title = soup.title.get_text(" ").lower() if soup.title else ""
        challenge_markup = re.search(
            rb"""/cdn-cgi/challenge-platform/(?!scripts/precursor/main\.js(?:\?ray=[0-9a-f]+)?(?=['"]))""",
            body,
        )
        if (re.search(r"just a moment|attention required|access denied|request blocked|verify .*human", title)
                or b"_cf_chl_opt" in body or challenge_markup):
            raise CrawlError("Snapshot contains an access denial or browser challenge")
        for link in soup.find_all("link", rel="canonical", href=True):
            if canonical_url(urljoin(url, link["href"])) != url:
                raise CrawlError("Snapshot canonical link does not match the approved source URL")


class CsvSnapshotInventory(SnapshotInventory):
    """Exact local inventory with optional offline discovery hints."""

    def __init__(self, manifest: Manifest, directory: Path):
        directory = directory.resolve()
        self.root = directory / "snapshots"
        manifest_file = directory / "manifest.csv"
        if (not self.root.is_dir() or self.root.resolve() != self.root or not manifest_file.is_file()
                or manifest_file.resolve() != manifest_file or manifest_file.stat().st_size > 256_000):
            raise CrawlError("Require bounded local manifest.csv and snapshots directory")
        entries = {}
        self.duplicates = []
        with manifest_file.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            columns = tuple(reader.fieldnames or ())
            if columns not in (CSV_COLUMNS, HASHED_CSV_COLUMNS):
                raise CrawlError("Invalid snapshot manifest CSV header")
            for index, row in enumerate(reader, 1):
                if index > manifest.max_urls * 2 or set(row) != set(columns) or any(not value for value in row.values()):
                    raise CrawlError("Malformed or oversized snapshot manifest CSV")
                local = Path(row["local_path"])
                if local.is_absolute() or not local.parts or local.parts[0] != "snapshots" or ".." in local.parts:
                    raise CrawlError("Snapshot path must be relative to data/snapshots")
                category = re.sub(r"[ -]+", "_", row["category"].strip().lower())
                if category not in CATEGORIES or urlsplit(row["url"]).query:
                    raise CrawlError("Unknown offline document category or URL contains query parameters")
                entry = SnapshotEntry(url=row["url"], file=str(Path(*local.parts[1:])),
                                      media_type=row["content_type"], captured_at=row["retrieved_at"],
                                      category=category, sha256=row.get("sha256"))
                if entry.url in entries:
                    if entries[entry.url] != entry:
                        raise CrawlError("Conflicting inventory rows for the same URL")
                    self.duplicates.append(Attempt(entry.url, "document", "duplicate", canonical=entry.url,
                                                   reason="duplicate CSV row", inventory_category=category))
                else:
                    entries[entry.url] = entry
        self._set_inventory(manifest, list(entries.values()))
        provenance = directory / "capture-provenance.json"
        if provenance.exists():
            if provenance.resolve() != provenance or provenance.stat().st_size > 256_000:
                raise CrawlError("Invalid local capture provenance file")
            bundle = SnapshotBundle.model_validate_json(provenance.read_bytes())
            expected = {entry.url: entry for entry in bundle.entries}
            if (bundle.approval_reference != manifest.approval_reference
                    or len(expected) != len(bundle.entries) or set(expected) != set(self.entries)
                    or expected != self.entries or any(not entry.sha256 for entry in expected.values())):
                raise CrawlError("Capture provenance does not match the approved CSV inventory")
        self.discovery = self._local_sitemaps(directory / "sitemaps")

    def _local_sitemaps(self, directory: Path) -> dict:
        if directory.resolve() != directory:
            raise CrawlError("Snapshot sitemap directory must be local")
        paths = sorted(directory.glob("*.xml"))
        if len(paths) > min(100, self.manifest.max_sitemaps):
            raise CrawlError("Local sitemap count exceeds the approved limit")
        matched, rejected, invalid, unfollowed, entries_seen = set(), 0, 0, 0, 0
        for path in paths:
            if path.resolve().parent != directory or not path.is_file():
                raise CrawlError("Local sitemap is outside the supplied folder")
            with path.open("rb") as stream:
                data = stream.read(self.manifest.max_bytes + 1)
            if len(data) > self.manifest.max_bytes:
                raise CrawlError("Local sitemap exceeds the approved byte limit")
            try:
                kind, entries = sitemap_entries(data)
            except CrawlError:
                invalid += 1
                continue
            entries_seen += len(entries)
            if entries_seen > 100_000:
                raise CrawlError("Local sitemap inventory exceeds the offline discovery limit")
            if kind == "sitemapindex":
                unfollowed += len(entries)
                continue
            for url in entries:
                try:
                    canonical = canonical_url(url)
                except CrawlError:
                    rejected += 1
                    continue
                if canonical in self.entries:
                    matched.add(canonical)
                else:
                    rejected += 1
        return {"files": len(paths), "matched_manifest_urls": len(matched), "outside_manifest_entries": rejected,
                "invalid_files": invalid, "unfollowed_index_entries": unfollowed}

    def discover(self) -> tuple[list[Attempt], list[str]]:
        return self.duplicates.copy(), list(self.entries)

    def fetch(self, url: str, kind: str) -> Attempt:
        try:
            return super().fetch(url, kind)
        except (CrawlError, OSError) as error:
            if url not in self.entries:
                raise
            reason = str(error) if isinstance(error, CrawlError) else "snapshot file cannot be read"
            return Attempt(url, kind, "failed", canonical=url, reason=reason,
                           inventory_category=self.entries[url].category)
