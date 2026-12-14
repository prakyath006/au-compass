from hmac import compare_digest
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.evolve import TransitionError, activate, enqueue, review_item
from app.providers import Transcriber
from app.search import corpus_release


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Refresh(Input):
    scenario: Literal[
        "original", "baseline", "updated", "invalid", "formatting", "temporary", "timeout", "removed"
    ]


class Review(Input):
    item_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: Literal["approved", "rejected"]
    rationale: str = Field(min_length=1, max_length=300)


def operations_router(engine, settings):
    def authorize(authorization: str | None = Header(default=None)):
        secret = settings.admin_token.get_secret_value() if settings.admin_token else ""
        if settings.retrieval_profile != "g3-local" or len(secret) < 32:
            raise HTTPException(503, "Operations are disabled")
        prefix, _, provided = (authorization or "").partition(" ")
        if prefix.lower() != "bearer" or not compare_digest(provided.encode(), secret.encode()):
            raise HTTPException(
                401, "Administrator authentication required", headers={"WWW-Authenticate": "Bearer"}
            )

    admin = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(authorize)])

    @admin.get("/status")
    def status():
        with engine.connect() as conn:
            active = corpus_release(conn, "local")

            def rows(sql, **params):
                return [dict(row) for row in conn.execute(text(sql), params).mappings()]

            jobs = rows("SELECT * FROM refresh_jobs ORDER BY created_at DESC LIMIT 30")
            inventory = rows(
                """
                SELECT s.canonical_url,v.fetched_at,v.effective_date,
                       EXISTS (SELECT 1 FROM source_quarantine q WHERE q.version_id=v.id) AS quarantined
                FROM release_members rm JOIN source_versions v ON v.id=rm.source_version_id
                JOIN sources s ON s.id=v.source_id WHERE rm.release_id=:active ORDER BY s.canonical_url LIMIT 200
            """,
                active=active,
            )
            runs = rows(
                """SELECT a.canonical_url,a.kind,a.status,a.reason,a.request_count,a.checked_at
                FROM crawl_attempts a WHERE a.run_id=:run ORDER BY a.kind,a.original_url LIMIT 200""",
                run=next((job["crawl_run"] for job in jobs if job["crawl_run"]), None),
            )
            coverage = rows(
                """SELECT a.status,count(*) AS count FROM crawl_attempts a
                WHERE a.run_id=:run GROUP BY a.status ORDER BY a.status""",
                run=next((job["crawl_run"] for job in jobs if job["crawl_run"]), None),
            )
            return {
                "active": active,
                "database": "ready",
                "provider": "fixture",
                "jobs": jobs,
                "inventory": inventory,
                "attempts": runs,
                "coverage": coverage,
                "last_success": conn.execute(
                    text("SELECT max(finished_at) FROM refresh_jobs WHERE state='complete'")
                ).scalar(),
                "quarantine": rows("SELECT * FROM source_quarantine ORDER BY recorded_at DESC LIMIT 100"),
                "releases": rows("SELECT * FROM release_lifecycle ORDER BY created_at DESC LIMIT 30"),
                "audit": rows("SELECT * FROM operations_audit ORDER BY id DESC LIMIT 50"),
                "review_items": rows("""SELECT i.release_id,i.id,i.product,i.kind,i.approval,i.validation,
                        i.payload->>'locator' AS locator,i.payload->>'source_url' AS source_url,i.payload->'definition' AS definition
                        FROM knowledge_items i JOIN release_lifecycle l ON l.release_id=i.release_id
                        WHERE l.state IN ('pending_approval','quarantined') AND i.id=ANY(l.required_reviews)
                        ORDER BY l.created_at DESC,i.product,i.kind LIMIT 100"""),
            }

    @admin.post("/refresh", status_code=202)
    def trigger(body: Refresh):
        try:
            return {"job_id": enqueue(engine, body.scenario)}
        except TransitionError as error:
            raise HTTPException(409, str(error)) from None

    @admin.post("/releases/{release}/review")
    def candidate_review(release: str, body: Review):
        try:
            review_item(engine, release, body.item_id, body.decision, body.rationale)
        except TransitionError as error:
            raise HTTPException(409, str(error)) from None
        return {"status": body.decision}

    @admin.post("/releases/{release}/{action}")
    def switch(release: str, action: Literal["activate", "rollback"]):
        try:
            activate(engine, release, rollback=action == "rollback")
        except TransitionError as error:
            raise HTTPException(409, str(error)) from None
        return {"status": "active", "release": release}

    return admin


def voice_router(transcriber: Transcriber | None = None):
    voice = APIRouter(prefix="/api/v1")

    @voice.post("/voice")
    async def validate_audio(request: Request):
        media = request.headers.get("content-type", "").lower().split(";", 1)[0]
        signatures = {"audio/webm": b"\x1a\x45\xdf\xa3", "audio/ogg": b"OggS", "audio/wav": b"RIFF"}
        if media not in signatures:
            return voice_status(415, "invalid_audio_type")
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > 1_000_000:
                return voice_status(413, "audio_too_large")
            data.extend(part)
        if not data.startswith(signatures[media]) or (media == "audio/wav" and data[8:12] != b"WAVE"):
            return voice_status(422, "invalid_audio")
        if transcriber is None:
            return voice_status(503, "transcription_unavailable")
        return {"status": "transcribed", "text": await transcriber.transcribe(bytes(data), media_type=media)}

    return voice


def voice_status(code, status):
    from fastapi.responses import JSONResponse

    return JSONResponse({"status": status}, status_code=code)
