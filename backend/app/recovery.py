"""Independent approved-serving safety state. The local adapter uses a protected SQLite file."""

import argparse
import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.db import database_engine
from app.search import corpus_release

SAFETY_LOCK = 7260331


class RecoveryUnavailable(ValueError):
    pass


class Checkpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    revision: int = Field(gt=0)
    nonce: UUID
    phase: Literal["ready", "pending", "recovering"]
    release: str | None
    invalidations: frozenset[str]
    rejected_releases: frozenset[str]
    inventory_mode: Literal["network", "offline"] = "network"


def normalized(row):
    snapshot = row["snapshot"]
    value = {
        key: snapshot.get(key) for key in ("title", "product", "context", "category", "authority", "sections")
    }
    value["effective_date"] = row["effective_date"]
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True).encode()).hexdigest()


def invalidations(conn, *, quarantined_only=False):
    where = "AND q.version_id IS NOT NULL" if quarantined_only else ""
    return {
        row.id: {
            hashlib.sha256(json.dumps([row.canonical_url, "bytes", row.content_hash]).encode()).hexdigest(),
            hashlib.sha256(json.dumps([row.canonical_url, "meaning", normalized(row)]).encode()).hexdigest(),
        }
        for row in conn.execute(
            text(
                """
                SELECT v.id, s.canonical_url, v.content_hash, v.snapshot, v.effective_date
                FROM source_versions v JOIN sources s ON s.id=v.source_id
                LEFT JOIN source_quarantine q ON q.version_id=v.id
                WHERE s.approved_scope='approved'
            """
                + where
            )
        ).mappings()
    }


def quarantined_fingerprints(conn):
    return frozenset().union(*invalidations(conn, quarantined_only=True).values())


def apply_invalidations(conn, events):
    if events:
        ids = [version for version, fingerprints in invalidations(conn).items() if fingerprints & events]
        conn.execute(
            text("""
                INSERT INTO source_quarantine(version_id,reason)
                SELECT unnest(CAST(:ids AS bigint[])), 'independent safety reconciliation'
                ON CONFLICT DO NOTHING
            """),
            {"ids": ids},
        )


class RecoveryStore:
    def __init__(self, path: Path | None):
        self.path = path

    @contextmanager
    def _transaction(self, *, write=False):
        if self.path is None:
            raise RecoveryUnavailable("Independent safety store is unconfigured")
        try:
            # mode=rw deliberately never creates a missing file. A read transaction pins the record through serving.
            db = sqlite3.connect(
                self.path.absolute().as_uri() + ("?mode=rw" if write else "?mode=ro"),
                uri=True,
                timeout=0.25 if write else 0,
                check_same_thread=False,
            )
            try:
                if write:
                    db.execute("PRAGMA synchronous=EXTRA")
                db.execute("BEGIN EXCLUSIVE" if write else "BEGIN")
                yield db
                db.commit()
            finally:
                db.close()
        except (OSError, sqlite3.Error) as error:
            raise RecoveryUnavailable("Independent safety store is unavailable") from error

    @staticmethod
    def _read(db):
        row = db.execute("SELECT payload, digest FROM safety WHERE singleton=1").fetchone()
        if not row or not isinstance(row[0], str) or hashlib.sha256(row[0].encode()).hexdigest() != row[1]:
            raise RecoveryUnavailable("Independent safety record is missing or corrupted")
        try:
            record = Checkpoint.model_validate_json(row[0])
            if any(
                len(value) != 64 or any(char not in "0123456789abcdef" for char in value)
                for value in record.invalidations
            ):
                raise ValueError
            return record
        except (ValidationError, ValueError) as error:
            raise RecoveryUnavailable("Independent safety record is corrupted") from error

    @staticmethod
    def _write(db, record):
        payload = record.model_dump_json()
        db.execute(
            "INSERT OR REPLACE INTO safety(singleton,payload,digest) VALUES (1,?,?)",
            (payload, hashlib.sha256(payload.encode()).hexdigest()),
        )

    def initialise(self, *, offline=False):
        if self.path is None:
            raise RecoveryUnavailable("Independent safety store is unconfigured")
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        except OSError as error:
            raise RecoveryUnavailable("Independent safety store must be new and writable") from error
        initial = Checkpoint(
            revision=1,
            nonce=uuid4(),
            phase="pending",
            release=None,
            invalidations=frozenset(),
            rejected_releases=frozenset(),
            inventory_mode="offline" if offline else "network",
        )
        with self._transaction(write=True) as db:
            db.execute(
                "CREATE TABLE safety(singleton INTEGER PRIMARY KEY CHECK(singleton=1), payload TEXT, digest TEXT)"
            )
            self._write(db, initial)
        if os.name == "posix":
            directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return initial

    @contextmanager
    def guard(self):
        with self._transaction() as db:
            yield self._read(db)

    def replace(self, expected, record):
        with self._transaction(write=True) as db:
            if self._read(db) != expected:
                raise RecoveryUnavailable("Independent safety state changed during transition")
            self._write(db, record)


def database_checkpoint(conn):
    return conn.execute(
        text("SELECT revision, nonce, reconciled_at FROM approved_safety_checkpoint WHERE singleton")
    ).one_or_none()


def matches(conn, record):
    row = database_checkpoint(conn)
    return bool(
        row
        and (row.revision, row.nonce) == (record.revision, record.nonce)
        and corpus_release(conn, "approved") == record.release
    )


def require_ready(conn, record, *, offline=False):
    if record.phase != "ready" or (record.inventory_mode == "offline") != offline or not matches(conn, record):
        raise RecoveryUnavailable("Approved serving is blocked by the recovery fence")


def next_revision(record):
    return record.model_copy(update={"revision": record.revision + 1, "nonce": uuid4(), "phase": "pending"})


def persist_database_checkpoint(conn, record, *, reconcile=False):
    conn.execute(
        text("""
            INSERT INTO approved_safety_checkpoint(singleton, revision, nonce, reconciled_at)
            VALUES(true, :revision, :nonce, CASE WHEN :reconcile THEN clock_timestamp() END)
            ON CONFLICT(singleton) DO UPDATE SET revision=excluded.revision, nonce=excluded.nonce,
                reconciled_at=COALESCE(excluded.reconciled_at, approved_safety_checkpoint.reconciled_at)
        """),
        {"revision": record.revision, "nonce": record.nonce, "reconcile": reconcile},
    )


def begin_recovery(engine, store, *, initialise=False, offline=False):
    """Fence a verified restore. Explicit initialisation is limited to a pristine approved corpus."""
    if offline and not initialise:
        raise RecoveryUnavailable("Offline bootstrap is only available for a pristine database")
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SAFETY_LOCK})
        if initialise:
            if (
                database_checkpoint(conn)
                or conn.execute(
                    text("""
                SELECT EXISTS(SELECT 1 FROM releases WHERE corpus='approved')
                    OR EXISTS(SELECT 1 FROM sources WHERE approved_scope='approved')
                    OR EXISTS(SELECT 1 FROM crawl_runs WHERE corpus='approved')
            """)
                ).scalar_one()
            ):
                raise RecoveryUnavailable("A new safety store requires a pristine approved corpus")
            pending = store.initialise(offline=offline)
        else:
            with store.guard() as previous:
                pass
            installed = database_checkpoint(conn)
            if installed and installed.revision > previous.revision:
                raise RecoveryUnavailable("Independent safety store is behind the database")
            pending = next_revision(previous)
            store.replace(previous, pending)
        apply_invalidations(conn, pending.invalidations)
        reconciled = pending.model_copy(
            update={
                "release": corpus_release(conn, "approved"),
                "invalidations": pending.invalidations | quarantined_fingerprints(conn),
            }
        )
        store.replace(pending, reconciled)
        persist_database_checkpoint(conn, reconciled, reconcile=True)
    # A pristine offline corpus has no history to recover. The empty ready fence serves no release.
    store.replace(reconciled, reconciled.model_copy(update={"phase": "ready" if offline else "recovering"}))


def main():
    from app.evolve import activate

    parser = argparse.ArgumentParser(description="Manage the independent approved recovery fence")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("initialise")
    sub.add_parser("initialise-offline")
    sub.add_parser("begin")
    sub.add_parser("status")
    sub.add_parser("complete").add_argument("release")
    args = parser.parse_args()
    settings = Settings()
    if settings.retrieval_profile != "g4-approved":
        parser.error("Use the g4-approved deployment profile")
    if args.command == "initialise-offline" and settings.offline_data_dir is None:
        parser.error("Set COMPASS_OFFLINE_DATA_DIR before initialising an offline corpus")
    engine = database_engine(settings)
    store = RecoveryStore(settings.recovery_store)
    try:
        if args.command == "complete":
            activate(
                engine, args.release, corpus="approved", store=store, recovery=True, actor="recovery-operator"
            )
        elif args.command == "status":
            with engine.connect() as conn, store.guard() as record:
                print(
                    json.dumps(
                        {
                            "phase": record.phase,
                            "revision": record.revision,
                            "database_matches": matches(conn, record),
                            "inventory_mode": record.inventory_mode,
                        }
                    )
                )
        else:
            begin_recovery(engine, store, initialise=args.command in {"initialise", "initialise-offline"},
                           offline=args.command == "initialise-offline")
    except (ValueError, SQLAlchemyError) as error:
        if isinstance(error, SQLAlchemyError):
            parser.exit(1, "Recovery database operation failed\n")
        parser.exit(1, f"{error}\n")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
