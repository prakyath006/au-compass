import argparse
import hashlib
import unicodedata
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.config import Settings
from app.db import database_engine

PARSER_VERSION = "fixture-json-v1"
Attribute = Literal["overview", "eligibility", "balance", "charges", "exceptions"]


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    attribute: Attribute
    locator: str = Field(min_length=1)
    excerpt: str = Field(min_length=1)

    @field_validator("locator", "excerpt")
    @classmethod
    def normalize(cls, value: str) -> str:
        return " ".join(unicodedata.normalize("NFC", value).split())


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    synthetic: Literal[True]
    url: str
    title: str = Field(pattern=r"^Synthetic — .+")
    product: str = Field(pattern=r"^[a-z]+(?: [a-z]+)+$")
    sections: list[Section] = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def require_fixture_url(cls, value: str) -> str:
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or url.netloc != "example.invalid"
            or not url.path
            or url.query
            or url.fragment
        ):
            raise ValueError("Fixture sources require a canonical https://example.invalid path")
        return value


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def ingest(engine: Engine, directory: Path) -> tuple[str, bool]:
    documents = [
        Document.model_validate_json(path.read_text(encoding="utf-8"))
        for path in sorted(directory.glob("*.json"))
    ]
    if not documents:
        raise ValueError("No fixture documents found")
    if len({document.url for document in documents}) != len(documents):
        raise ValueError("Fixture source URLs must be unique")
    scopes = [
        (document.product, section.attribute) for document in documents for section in document.sections
    ]
    if len(set(scopes)) != len(scopes):
        raise ValueError("G0 requires one authoritative excerpt per product and attribute")

    snapshots = [
        (document, document.model_dump_json()) for document in sorted(documents, key=lambda d: d.url)
    ]
    release_id = "fixture-" + digest("\n".join(digest(snapshot) for _, snapshot in snapshots))
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(713042601)"))
        current = connection.execute(
            text("SELECT id FROM releases WHERE active AND id LIKE 'fixture-%'")
        ).scalar_one_or_none()
        if current == release_id:
            return release_id, False
        if current is not None:
            raise ValueError(
                "A different fixture release is active. Use a fresh G0 database for changed fixtures."
            )

        connection.execute(text("INSERT INTO releases (id) VALUES (:id)"), {"id": release_id})
        for document, snapshot in snapshots:
            source_id = connection.execute(
                text("""
                INSERT INTO sources (canonical_url, title, approved_scope)
                VALUES (:url, :title, 'synthetic') RETURNING id
            """),
                {"url": document.url, "title": document.title},
            ).scalar_one()
            version_id = connection.execute(
                text("""
                INSERT INTO source_versions (source_id, content_hash, parser_version, snapshot)
                VALUES (:source_id, :hash, :parser, CAST(:snapshot AS jsonb)) RETURNING id
            """),
                {
                    "source_id": source_id,
                    "hash": digest(snapshot),
                    "parser": PARSER_VERSION,
                    "snapshot": snapshot,
                },
            ).scalar_one()
            connection.execute(
                text("""
                INSERT INTO release_members (release_id, source_version_id) VALUES (:release, :version)
            """),
                {"release": release_id, "version": version_id},
            )
            for section in document.sections:
                chunk_id = connection.execute(
                    text("""
                    INSERT INTO chunks (source_version_id, product, attribute, locator, language, body)
                    VALUES (:version, :product, :attribute, :locator, 'en', :body) RETURNING id
                """),
                    {
                        "version": version_id,
                        "product": document.product,
                        "attribute": section.attribute,
                        "locator": section.locator,
                        "body": section.excerpt,
                    },
                ).scalar_one()
                connection.execute(
                    text("INSERT INTO evidence (chunk_id) VALUES (:chunk)"), {"chunk": chunk_id}
                )

        connection.execute(
            text("""
            UPDATE releases SET active = true, activated_at = CURRENT_TIMESTAMP WHERE id = :id
        """),
            {"id": release_id},
        )
    return release_id, True


def main() -> None:
    parser = argparse.ArgumentParser(description="Activate the initial synthetic fixture release.")
    parser.add_argument("directory", type=Path)
    arguments = parser.parse_args()
    engine = database_engine(Settings())
    try:
        release, created = ingest(engine, arguments.directory)
    finally:
        engine.dispose()
    print(f"{'Activated' if created else 'Already active'}: {release}")


if __name__ == "__main__":
    main()
