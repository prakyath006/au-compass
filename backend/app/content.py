import argparse
import hashlib
import json
from datetime import timedelta
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.config import Settings
from app.crawl import (
    Attempt,
    Crawler,
    CrawlError,
    FixtureTransport,
    Manifest,
    approved_transport,
    canonical_url,
)
from app.db import database_engine
from app.extraction import IncompleteDocument, ParsedDocument, Section, parse_html, parse_pdf
from app.recovery import database_checkpoint
from app.snapshot_crawl import CsvSnapshotInventory, SnapshotInventory

PARSER_VERSION = "g1-1"


def audit_url(url: str) -> str:
    try:
        safe = canonical_url(url)
        if "?" not in safe and "#" not in url:
            return url
    except CrawlError:
        pass
    return "url-sha256:" + hashlib.sha256(url.encode()).hexdigest()


def resume_documents(engine, manifest, run):
    with engine.connect() as connection:
        eligible = connection.execute(
            text("""
            SELECT 1 FROM crawl_runs WHERE id=:run AND manifest_hash=:manifest AND corpus=:corpus
                AND release_id IS NULL AND completed_at>=now()-INTERVAL '1 hour'
        """),
            {"run": run, "manifest": manifest.fingerprint(), "corpus": manifest.corpus},
        ).scalar_one_or_none()
        if not eligible:
            raise ValueError("Resume requires a failed run for this exact manifest less than one hour old")
        return {
            row.original_url: row
            for row in connection.execute(
                text("""
            SELECT a.original_url,a.canonical_url,a.fetched_at,v.snapshot,v.content_hash,v.effective_date
            FROM crawl_attempts a JOIN source_versions v ON v.id=a.source_version_id
            WHERE a.run_id=:run AND a.kind='document' AND a.status='indexed'
                  AND a.fetched_at>=now()-INTERVAL '1 hour' AND v.parser_version=:parser
                  AND NOT EXISTS(SELECT 1 FROM source_quarantine q WHERE q.version_id=v.id)
        """),
                {"run": run, "parser": PARSER_VERSION},
            )
        }


def ingest_content(
    engine: Engine,
    manifest: Manifest,
    crawler: Crawler | SnapshotInventory,
    *,
    stage_only: bool = False,
    resume: UUID | None = None,
) -> dict:
    if manifest.corpus == "approved" and not stage_only:
        raise ValueError("Approved ingestion requires staged release activation")
    reusable = resume_documents(engine, manifest, resume) if resume else {}
    attempts, urls = crawler.discover()
    run_id = uuid4()
    parsed: dict[str, tuple[ParsedDocument, str, int]] = {}
    content_seen: set[tuple[str, str, str]] = set()

    def process(url):
        cached = reusable.get(url)
        if cached:
            document = ParsedDocument(
                cached.snapshot["title"],
                [Section(**s) for s in cached.snapshot["sections"]],
                cached.effective_date,
            )
            attempt = Attempt(
                url,
                "document",
                "discovered",
                canonical=cached.canonical_url,
                reason="resumed recent indexed version",
                retrieved_at=cached.fetched_at,
                extracted=True,
            )
            return attempt, document, cached.content_hash
        attempt = crawler.fetch(url, "document")
        try:
            if attempt.status != "discovered":
                return attempt, None, None
            digest = hashlib.sha256(attempt.body).hexdigest()
            parsed_document = (
                parse_pdf(attempt.body)
                if attempt.media == "application/pdf"
                else parse_html(attempt.body, attempt.canonical, saved_category=attempt.inventory_category)
            )
            if attempt.declared_effective_date is not None and attempt.declared_effective_date != parsed_document.effective_date:
                raise IncompleteDocument("Supplied effective date does not match the document evidence")
            attempt.extracted = True
            return attempt, parsed_document, digest
        except IncompleteDocument as error:
            attempt.status, attempt.reason = "incomplete", str(error)
            return attempt, None, None
        finally:
            attempt.body = b""

    with ThreadPoolExecutor(max_workers=manifest.workers) as pool:
        # Submit bounded batches to avoid retaining responses for an entire large sitemap.
        for offset in range(0, len(urls), manifest.workers * 2):
            for attempt, document, digest in pool.map(process, urls[offset : offset + manifest.workers * 2]):
                attempts.append(attempt)
                if document is None:
                    continue
                url = attempt.canonical
                rule = manifest.permit(url, "document")
                key = (digest, rule.product, rule.context)
                if url in parsed or key in content_seen:
                    attempt.status, attempt.reason = (
                        "duplicate",
                        "duplicate document content or redirect target",
                    )
                    continue
                content_seen.add(key)
                parsed[url] = (document, digest, len(attempts) - 1)

    versions: dict[str, int] = {}
    with engine.begin() as connection:
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:corpus))"), {"corpus": manifest.corpus}
        )
        for url, (document, digest, attempt_index) in parsed.items():
            attempt = attempts[attempt_index]
            rule = manifest.permit(url, "document")
            if isinstance(crawler, CsvSnapshotInventory):
                latest = connection.execute(text("""
                    SELECT v.content_hash, GREATEST(v.fetched_at, MAX(a.fetched_at)) AS captured
                    FROM sources s JOIN source_versions v ON v.source_id=s.id
                    LEFT JOIN crawl_attempts a ON a.source_version_id=v.id AND a.status='indexed'
                    WHERE s.canonical_url=:url AND s.approved_scope='approved'
                    GROUP BY v.id ORDER BY captured DESC, v.id DESC LIMIT 1
                """), {"url": url}).one_or_none()
                if latest and (attempt.retrieved_at < latest.captured or (
                    attempt.retrieved_at == latest.captured and digest != latest.content_hash
                )):
                    attempt.status, attempt.reason = "failed", "capture predates or conflicts with the latest recorded capture"
                    continue
            source = connection.execute(
                text("""
                INSERT INTO sources (canonical_url, title, approved_scope) VALUES (:url, :title, :scope)
                ON CONFLICT (canonical_url) DO NOTHING RETURNING id
            """),
                {"url": url, "title": document.title, "scope": manifest.corpus},
            ).scalar_one_or_none()
            if source is None:
                source = connection.execute(
                    text("""
                    SELECT id FROM sources WHERE canonical_url = :url AND approved_scope = :scope
                """),
                    {"url": url, "scope": manifest.corpus},
                ).scalar_one()
            snapshot = {
                "original_url": attempt.original,
                "canonical_url": url,
                "title": document.title,
                "product": rule.product,
                "context": rule.context,
                "sections": [asdict(section) for section in document.sections],
            }
            if attempt.capture_method:
                snapshot["capture_method"] = attempt.capture_method
            if attempt.inventory_category:
                snapshot["inventory_category"] = attempt.inventory_category
            if document.omitted_sections:
                snapshot["omitted_sections"] = document.omitted_sections
            if rule.category:
                snapshot["category"] = rule.category
            if rule.authority != "unspecified":
                snapshot["authority"] = rule.authority
            version = connection.execute(
                text("""
                INSERT INTO source_versions (source_id, content_hash, parser_version, snapshot, effective_date, fetched_at)
                VALUES (:source, :hash, :parser, CAST(:snapshot AS jsonb), :effective, :fetched)
                ON CONFLICT (source_id, content_hash) DO NOTHING RETURNING id
            """),
                {
                    "source": source,
                    "hash": digest,
                    "parser": PARSER_VERSION,
                    "snapshot": json.dumps(snapshot),
                    "effective": document.effective_date,
                    "fetched": attempt.retrieved_at,
                },
            ).scalar_one_or_none()
            if version is None:
                existing = connection.execute(
                    text("""
                    SELECT id, snapshot, parser_version, effective_date FROM source_versions
                    WHERE source_id = :source AND content_hash = :hash
                """),
                    {"source": source, "hash": digest},
                ).one()
                if (
                    existing.snapshot.get("product"),
                    existing.snapshot.get("context"),
                    existing.snapshot.get("category"),
                    existing.snapshot.get("authority", "unspecified"),
                    existing.parser_version,
                ) != (rule.product, rule.context, rule.category, rule.authority, PARSER_VERSION):
                    attempt.status, attempt.reason = (
                        "incomplete",
                        "unchanged bytes have a different extraction scope",
                    )
                    continue
                if isinstance(crawler, CsvSnapshotInventory) and (
                    existing.snapshot != json.loads(json.dumps(snapshot))
                    or existing.effective_date != document.effective_date
                ):
                    attempt.status, attempt.reason = "incomplete", "unchanged bytes have different parsed evidence"
                    continue
                version = existing.id
            else:
                for section in document.sections:
                    stable_key = hashlib.sha256(
                        json.dumps([url, digest, section.locator]).encode()
                    ).hexdigest()
                    chunk = connection.execute(
                        text("""
                        INSERT INTO chunks (source_version_id, product, attribute, locator, language, body, stable_key)
                        VALUES (:version, :product, 'section', :locator, 'en', :body, :key) RETURNING id
                    """),
                        {
                            "version": version,
                            "product": rule.product,
                            "locator": section.locator,
                            "body": section.excerpt,
                            "key": stable_key,
                        },
                    ).scalar_one()
                    connection.execute(text("INSERT INTO evidence (chunk_id) VALUES (:id)"), {"id": chunk})
            versions[url] = version
            attempt.status = "indexed"
            if isinstance(crawler, CsvSnapshotInventory):
                attempt.reason = "approved offline CSV snapshot"

        release = None
        complete = True
        if isinstance(crawler, CsvSnapshotInventory):
            checked_at = connection.execute(text("SELECT now()")).scalar_one()
            complete = len(versions) == len(urls) and all(
                checked_at - timedelta(hours=24) <= attempts[parsed[url][2]].retrieved_at <= checked_at
                for url in versions
            )
        if versions and complete and not any(a.status in {"failed", "incomplete"} for a in attempts):
            # IDs hash the immutable members, independently of database identity values and crawl timestamps.
            members = [(url, parsed[url][1]) for url in sorted(versions)]
            release = manifest.corpus + "-" + hashlib.sha256(json.dumps(members).encode()).hexdigest()
            created = connection.execute(
                text("""
                INSERT INTO releases (id, corpus) VALUES (:id, :corpus) ON CONFLICT (id) DO NOTHING RETURNING id
            """),
                {"id": release, "corpus": manifest.corpus},
            ).scalar_one_or_none()
            if created:
                connection.execute(
                    text("""
                    INSERT INTO release_members (release_id, source_version_id) VALUES (:id, :version)
                """),
                    [{"id": release, "version": version} for version in versions.values()],
                )
            if not stage_only:
                activate_release_members(connection, manifest.corpus, release)
        connection.execute(
            text("""
            INSERT INTO crawl_runs (id, corpus, manifest_hash, release_id) VALUES (:id, :corpus, :hash, :release)
        """),
            {"id": run_id, "corpus": manifest.corpus, "hash": manifest.fingerprint(), "release": release},
        )
        connection.execute(
            text("""
            INSERT INTO crawl_attempts (run_id, original_url, canonical_url, kind, status, reason, source_version_id, request_count, fetched_at, extracted)
            VALUES (:run, :original, :canonical, :kind, :status, :reason, :version, :requests, :fetched, :extracted)
            ON CONFLICT (run_id, kind, original_url) DO NOTHING
        """),
            [
                {
                    "run": run_id,
                    "original": audit_url(a.original),
                    "canonical": audit_url(a.canonical) if a.canonical else None,
                    "kind": a.kind,
                    "status": a.status,
                    "reason": a.reason,
                    "version": versions.get(a.canonical),
                    "requests": a.requests,
                    "fetched": a.retrieved_at,
                    "extracted": a.extracted,
                }
                for a in sorted(attempts, key=lambda attempt: attempt.status == "duplicate")
            ],
        )
    documents = [a for a in attempts if a.kind == "document"]
    supplied = {}
    if isinstance(crawler, SnapshotInventory):
        supplied["supplied"] = sum(a.extracted and a.capture_method == "supplied_snapshot" for a in documents)
    offline = {}
    if isinstance(crawler, CsvSnapshotInventory):
        offline = {
            "inventory_mode": "offline_csv",
            "local_sitemaps": crawler.discovery,
            "by_category": {category: {
                "documents": sum(a.status == "indexed" and a.inventory_category == category for a in documents),
                "chunks": sum(len(parsed[url][0].sections) for url in versions
                              if attempts[parsed[url][2]].inventory_category == category),
                "duplicates": sum(a.status == "duplicate" and a.inventory_category == category for a in documents),
                "omitted_sections": sum(parsed[url][0].omitted_sections for url in versions
                                        if attempts[parsed[url][2]].inventory_category == category),
                "rejected": sum(a.status in {"failed", "incomplete"} and a.inventory_category == category
                                for a in documents),
            } for category in sorted({entry.category for entry in crawler.entries.values()})},
        }
    return {
        **offline,
        "run_id": str(run_id),
        "corpus": manifest.corpus,
        "release": release,
        "statuses": dict(Counter(a.status for a in attempts)),
        "request_count": sum(a.requests for a in attempts),
        "sources": len(versions),
        "chunks": sum(len(parsed[url][0].sections) for url in versions),
        "document_coverage": {
            **supplied,
            "discovered": len(urls),
            "fetched": sum(a.retrieved_at is not None and a.requests > 0 for a in documents),
            "reused": sum(a.reason == "resumed recent indexed version" for a in documents),
            "extracted": sum(a.extracted for a in documents),
            "indexed": len(versions),
            "pending_review": sum(a.status == "incomplete" for a in documents),
            "failed": sum(a.status == "failed" for a in documents),
            "excluded": sum(a.status == "excluded" for a in documents),
        },
    }


def activate_release_members(connection, corpus: str, release: str) -> None:
    connection.execute(
        text("UPDATE releases SET active=false WHERE corpus=:corpus AND active AND id<>:id"),
        {"corpus": corpus, "id": release},
    )
    connection.execute(
        text("UPDATE releases SET active=true, activated_at=COALESCE(activated_at, now()) WHERE id=:id"),
        {"id": release},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover and ingest an explicitly scoped corpus.")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--fixtures", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--chromium", action="store_true", help="Use the bounded Chromium transport for an approved canary")
    mode.add_argument("--snapshots", type=Path, help="Stage an authorised local snapshot bundle without network access")
    mode.add_argument("--offline-dir", type=Path, help="Stage local data/manifest.csv and data/snapshots")
    parser.add_argument(
        "--resume", type=UUID, help="Reuse indexed documents from a recent failed run of the same manifest"
    )
    args = parser.parse_args()
    settings = Settings()
    offline = args.offline_dir or settings.offline_data_dir
    if settings.offline_data_dir is not None and (args.chromium or args.snapshots or args.fixtures):
        parser.error("The offline deployment accepts only CSV snapshot intake")
    if (args.chromium or args.snapshots or offline) and args.resume:
        parser.error("This intake mode cannot resume another transport's run")
    manifest = Manifest.model_validate_json(args.manifest.read_text(encoding="utf-8"))
    if offline:
        if (args.chromium or args.fixtures or args.snapshots or settings.provider_mode != "deterministic-only"
                or settings.allow_live_crawl or settings.allow_provider_calls or settings.allow_speech_calls
                or settings.simulated_test_provider):
            parser.error("Offline CSV staging requires all external calls disabled")
        crawler = CsvSnapshotInventory(manifest, offline)
    elif args.snapshots:
        if args.fixtures is not None or os.getenv("COMPASS_ALLOW_LIVE_CRAWL") == "1":
            parser.error("Snapshot intake requires the live crawler and fixture transport to be disabled")
        crawler = SnapshotInventory(manifest, args.snapshots)
    elif manifest.corpus == "local":
        if args.fixtures is None or args.chromium:
            parser.error("Local corpus requires a fixture transport directory")
        crawler = Crawler(manifest, FixtureTransport(args.fixtures, manifest.max_bytes))
    else:
        if args.fixtures is not None:
            parser.error("Approved corpus cannot use fixture transport")
        transport = approved_transport(manifest, enabled=os.getenv("COMPASS_ALLOW_LIVE_CRAWL") == "1",
                                       chromium=args.chromium)
        crawler = Crawler(manifest, transport)
    engine = database_engine(settings)
    try:
        if offline:
            with engine.connect() as connection:
                if database_checkpoint(connection) is not None:
                    parser.error("Use an administrator import for an offline database with a serving fence")
        result = ingest_content(
            engine,
            manifest,
            crawler,
            stage_only=manifest.corpus == "approved",
            resume=args.resume,
        )
    finally:
        engine.dispose()
    print(json.dumps(result))
    if not result["release"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
