"""Inspect manual captures and prepare an offline refresh without network or database writes."""

import argparse
import csv
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.crawl import CrawlError, Manifest
from app.extraction import IncompleteDocument, parse_html, parse_pdf
from app.snapshot_crawl import HASHED_CSV_COLUMNS, CsvSnapshotInventory, SnapshotBundle, SnapshotInventory


def discover(directory: Path, manifest: Manifest) -> list[dict]:
    found = []
    for path in sorted(directory.iterdir()):
        if (path.suffix.lower() not in {".html", ".htm", ".pdf"}
                or not path.is_file() or path.resolve().parent != directory):
            continue
        with path.open("rb") as stream:
            raw = stream.read(manifest.max_bytes + 1)
        if not raw or len(raw) > manifest.max_bytes:
            found.append({"file": path.name, "status": "empty or oversized"})
            continue
        media = "application/pdf" if path.suffix.lower() == ".pdf" else "text/html"
        url = None
        if media == "text/html":
            soup = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
            for link in soup.find_all("link", rel="canonical", href=True):
                if link["href"] in manifest.document_seeds:
                    url = link["href"]
                    break
        found.append({"file": path.name, "url": url, "media_type": media, "sha256": sha256(raw).hexdigest()})
    return found


def evidence(attempt):
    document = (parse_pdf(attempt.body) if attempt.media == "application/pdf"
                else parse_html(attempt.body, attempt.canonical, saved_category=attempt.inventory_category))
    if attempt.declared_effective_date is not None and document.effective_date != attempt.declared_effective_date:
        raise CrawlError("Declared effective date differs from the extracted source date")
    return document


def evidence_hash(document) -> str:
    packed = json.dumps(asdict(document), sort_keys=True, default=str).encode()
    return sha256(packed).hexdigest()


def prepare(manifest: Manifest, previous_dir: Path, captures: Path, destination: Path) -> list[dict]:
    previous = CsvSnapshotInventory(manifest, previous_dir)
    incoming = SnapshotInventory(manifest, captures)
    now = datetime.now(UTC)
    reports, staged = [], []
    for url, entry in sorted(incoming.entries.items()):
        old_entry = previous.entries[url]
        if (urlsplit(url).scheme != "https" or urlsplit(url).query or entry.category not in (None, old_entry.category)
                or entry.media_type != old_entry.media_type or Path(entry.file).name != entry.file):
            raise CrawlError("Capture must match the approved URL, media and category and be a local file")
        if (Path(entry.file).suffix.lower() not in ({".pdf"} if entry.media_type == "application/pdf" else {".html", ".htm"})
                or (incoming.root / entry.file).resolve() != incoming.root / entry.file):
            raise CrawlError("Capture path must be a saved document in the capture folder")
        if entry.captured_at <= old_entry.captured_at or not now - timedelta(hours=24) <= entry.captured_at <= now:
            raise CrawlError("Every source requires a genuine later capture within the last 24 hours")
        before = previous.fetch(url, "document")
        after = incoming.fetch(url, "document")
        if before.status != "discovered":
            raise CrawlError("The prior approved capture could not be read")
        after.inventory_category = old_entry.category
        old_doc, new_doc = evidence(before), evidence(after)
        old_hash, new_hash = evidence_hash(old_doc), evidence_hash(new_doc)
        old_sections = {item.locator: asdict(item) for item in old_doc.sections}
        new_sections = {item.locator: asdict(item) for item in new_doc.sections}
        content_fields = ("title", "effective_date", "omitted_sections")
        material = (any(getattr(old_doc, field) != getattr(new_doc, field) for field in content_fields)
                    or [{key: val for key, val in section.items() if key != "links"} for section in old_sections.values()]
                    != [{key: val for key, val in section.items() if key != "links"} for section in new_sections.values()])
        if old_entry.category == "faqs" and all(item.kind == "faq" for item in old_doc.sections):
            old_slots = {f"FAQ / Question {index}" for index in range(1, len(old_sections) + old_doc.omitted_sections + 1)}
            if (any(item.kind != "faq" for item in new_doc.sections)
                    or (old_slots - old_sections.keys()) & new_sections.keys()):
                raise CrawlError("FAQ layout changed or previously withheld FAQ evidence became extractable")
        reports.append({
            "url": url, "captured_at": entry.captured_at.isoformat(),
            "prior_sha256": sha256(before.body).hexdigest(), "sha256": entry.sha256,
            "prior_evidence_sha256": old_hash, "evidence_sha256": new_hash,
            "classification": ("material" if material else
                               "unchanged" if before.body == after.body else "formatting"),
            "prior_effective_date": old_doc.effective_date, "effective_date": new_doc.effective_date,
            "prior_omitted_sections": old_doc.omitted_sections, "omitted_sections": new_doc.omitted_sections,
            "changes": [{"locator": locator, "before": old_sections.get(locator), "after": new_sections.get(locator)}
                        for locator in sorted(old_sections.keys() | new_sections.keys())
                        if old_sections.get(locator) != new_sections.get(locator)],
        })
        staged.append((entry.model_copy(update={"file": old_entry.file, "category": old_entry.category,
                                               "effective_date": None}), after.body))

    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise CrawlError("Choose a new private staging directory")
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        batch = Path(scratch) / "batch"
        (batch / "snapshots").mkdir(parents=True)
        with (batch / "manifest.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=HASHED_CSV_COLUMNS)
            writer.writeheader()
            for entry, raw in staged:
                local = Path("snapshots") / entry.file
                (batch / local).parent.mkdir(parents=True, exist_ok=True)
                (batch / local).write_bytes(raw)
                writer.writerow(dict(url=entry.url, local_path=local.as_posix(), retrieved_at=entry.captured_at.isoformat(),
                                     category=entry.category, content_type=entry.media_type, sha256=entry.sha256))
        bundle = SnapshotBundle(approval_reference=manifest.approval_reference, entries=[entry for entry, _ in staged])
        (batch / "capture-provenance.json").write_text(bundle.model_dump_json(indent=2), encoding="utf-8")
        (batch / "approved-sources.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        (batch / "review-diff.json").write_text(json.dumps(reports, indent=2, default=str), encoding="utf-8")
        CsvSnapshotInventory(manifest, batch)
        batch.rename(destination)
    return [{key: value for key, value in row.items() if key != "changes"}
            | {"changed_sections": len(row["changes"])} for row in reports]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    survey = commands.add_parser("discover", help="List local documents and SHA-256 hashes")
    survey.add_argument("directory", type=Path)
    stage = commands.add_parser("prepare", help="Verify recorded captures and stage an immutable local batch")
    stage.add_argument("previous", type=Path)
    stage.add_argument("captures", type=Path, help="SnapshotBundle JSON in the capture folder")
    stage.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        manifest = Manifest.model_validate_json(args.manifest.read_bytes())
        if args.command == "discover":
            result = discover(args.directory.resolve(), manifest)
        else:
            result = prepare(manifest, args.previous, args.captures, args.destination)
    except (CrawlError, IncompleteDocument, OSError, ValueError) as error:
        parser.exit(1, f"Offline refresh blocked: {error}\n")
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
