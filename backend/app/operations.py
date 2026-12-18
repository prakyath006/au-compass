from hmac import compare_digest
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.evolve import TransitionError, activate, enqueue, review_item
from app.g1_query import check_mode
from app.gaps import feedback_analytics_summary, gap_analytics_summary
from app.model_adapters import ProviderUnavailable, pcm_wav_seconds
from app.observability import corpus_operations_health, evaluate_alerts, model_usage_summary, telemetry_window
from app.providers import Transcriber
from app.recovery import RecoveryStore, RecoveryUnavailable
from app.search import corpus_release
from app.security import contains_sensitive_data, sanitize


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Refresh(Input):
    scenario: Literal[
        "original",
        "baseline",
        "updated",
        "invalid",
        "formatting",
        "temporary",
        "timeout",
        "removed",
        "inventory",
    ]


class Review(Input):
    item_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: Literal["approved", "rejected"]
    rationale: str = Field(min_length=1, max_length=300)


def operations_router(engine, settings, *, telemetry=None):
    g4 = settings.retrieval_profile.startswith("g4-")
    corpus = "approved" if settings.retrieval_profile == "g4-approved" else "local"
    roles = {name: token.get_secret_value() for name, token in settings.admin_role_tokens.items()}
    if not g4:
        roles = {"local-admin": settings.admin_token.get_secret_value() if settings.admin_token else ""}
    role_names = {"monitor", "refresh", "review", "publish"} if g4 else {"local-admin"}
    enabled = (
        settings.retrieval_profile in {"g3-local", "g4-local", "g4-approved"}
        and roles
        and roles.keys() <= role_names
        and min(map(len, roles.values())) >= 32
        and len(set(roles.values())) == len(roles)
    )

    def authorize(required):
        def check(authorization: str | None = Header(default=None)):
            if not enabled:
                raise HTTPException(503, "Operations are disabled")
            prefix, _, provided = (authorization or "").partition(" ")
            role = next(
                (name for name, key in roles.items() if compare_digest(provided.encode(), key.encode())), None
            )
            if prefix.lower() != "bearer" or not role:
                raise HTTPException(
                    401, "Administrator authentication required", headers={"WWW-Authenticate": "Bearer"}
                )
            if required and role not in {required, "local-admin"}:
                raise HTTPException(403, "This operation requires a different role")
            return role

        return check

    admin = APIRouter(prefix="/api/v1/admin")

    @admin.get("/status")
    def status(_role: str = Depends(authorize(None))):
        if telemetry is not None:
            telemetry.flush()
        try:
            check_mode(settings)
            provider_ready = True
        except ProviderUnavailable:
            provider_ready = False
        try:
            with engine.connect() as conn:
                active = corpus_release(conn, corpus)

                def rows(sql, **params):
                    return [dict(row) for row in conn.execute(text(sql), params).mappings()]

                jobs = rows(
                    "SELECT * FROM refresh_jobs WHERE corpus=:corpus ORDER BY created_at DESC LIMIT 30",
                    corpus=corpus,
                )
                inventory = rows(
                    """
                    SELECT s.canonical_url,v.fetched_at,v.effective_date,v.snapshot->>'authority' AS authority,
                           NOT EXISTS (SELECT 1 FROM fresh_source_versions f WHERE f.id=v.id) AS stale,
                           EXISTS (SELECT 1 FROM source_quarantine q WHERE q.version_id=v.id) AS quarantined
                    FROM release_members rm JOIN source_versions v ON v.id=rm.source_version_id
                    JOIN sources s ON s.id=v.source_id WHERE rm.release_id=:active ORDER BY s.canonical_url LIMIT 200
                """,
                    active=active,
                )
                runs = rows(
                    """SELECT a.canonical_url,a.kind,a.status,a.reason,a.request_count,a.checked_at,a.fetched_at,a.extracted
                    FROM crawl_attempts a WHERE a.run_id=:run ORDER BY a.kind,a.original_url LIMIT 200""",
                    run=next((job["crawl_run"] for job in jobs if job["crawl_run"]), None),
                )
                coverage = rows(
                    """SELECT a.status,count(*) AS count FROM crawl_attempts a
                    WHERE a.run_id=:run GROUP BY a.status ORDER BY a.status""",
                    run=next((job["crawl_run"] for job in jobs if job["crawl_run"]), None),
                )
                health = corpus_operations_health(conn, corpus, active, settings)
                dropped = telemetry.dropped_metrics() if telemetry is not None else None
                tel_15m = telemetry_window(conn, corpus, 15)
                tel_60m = telemetry_window(conn, corpus, 60)
                usage = model_usage_summary(
                    conn,
                    corpus,
                    settings,
                    dropped_usage_events=int(dropped["dropped_usage_events"]) if dropped else 0,
                )
                alerts = evaluate_alerts(
                    conn,
                    corpus,
                    settings,
                    health,
                    tel_15m,
                    usage,
                    provider_ready,
                    dropped_metrics=dropped,
                )
                return {
                    "active": active,
                    "database": "ready",
                    "provider": settings.provider_mode,
                    "provider_ready": provider_ready,
                    "corpus": corpus,
                    "role": _role,
                    "worker_last_poll": health["worker_health"]["last_poll"],
                    "worker_health": health["worker_health"],
                    "last_attempted_refresh": health["last_attempted_refresh"],
                    "last_clean_refresh": health["last_clean_refresh"],
                    "crawl_failures": health["crawl_failures"],
                    "corpus_health": health["corpus_health"],
                    "telemetry": {"window_15m": tel_15m, "window_60m": tel_60m, "completeness": dropped},
                    "model_usage": usage,
                    "alerts": alerts,
                    "jobs": jobs,
                    "inventory": inventory,
                    "attempts": runs,
                    "coverage": coverage,
                    "last_success": conn.execute(
                        text(
                            "SELECT max(finished_at) FROM refresh_jobs WHERE state='complete' AND corpus=:corpus"
                        ),
                        {"corpus": corpus},
                    ).scalar(),
                    "quarantine": rows(
                        """SELECT q.* FROM source_quarantine q JOIN source_versions v ON v.id=q.version_id
                                     JOIN sources s ON s.id=v.source_id WHERE s.approved_scope=:corpus ORDER BY recorded_at DESC LIMIT 100""",
                        corpus=corpus,
                    ),
                    "releases": rows(
                        """SELECT l.* FROM release_lifecycle l JOIN releases r ON r.id=l.release_id
                                    WHERE r.corpus=:corpus ORDER BY l.created_at DESC LIMIT 30""",
                        corpus=corpus,
                    ),
                    "audit": rows(
                        "SELECT * FROM operations_audit WHERE corpus=:corpus ORDER BY id DESC LIMIT 50",
                        corpus=corpus,
                    ),
                    "review_items": rows(
                        """SELECT i.release_id,i.id,i.product,i.kind,i.approval,i.validation,
                            i.payload->>'locator' AS locator,i.payload->>'source_url' AS source_url,i.payload->'definition' AS definition,
                            c.body AS excerpt,v.content_hash AS source_version
                            FROM knowledge_items i JOIN release_lifecycle l ON l.release_id=i.release_id
                            JOIN releases r ON r.id=i.release_id JOIN evidence e ON e.id=i.evidence_id
                            JOIN chunks c ON c.id=e.chunk_id JOIN source_versions v ON v.id=c.source_version_id
                            WHERE r.corpus=:corpus AND l.state IN ('pending_approval','quarantined') AND i.id=ANY(l.required_reviews)
                            ORDER BY l.created_at DESC,i.product,i.kind LIMIT 100""",
                        corpus=corpus,
                    ),
                }
        except SQLAlchemyError:
            return JSONResponse(
                {
                    "database": "unavailable",
                    "corpus": corpus,
                    "role": _role,
                    "alerts": [
                        {
                            "code": "database_unhealthy",
                            "severity": "critical",
                            "message": "Knowledge database is unavailable.",
                            "metric_value": "unavailable",
                            "threshold": "ready",
                        }
                    ],
                },
                status_code=503,
            )

    @admin.get("/alerts")
    def alerts(_role: str = Depends(authorize(None))):
        if telemetry is not None:
            telemetry.flush()
        try:
            check_mode(settings)
            provider_ready = True
        except ProviderUnavailable:
            provider_ready = False
        try:
            with engine.connect() as conn:
                active = corpus_release(conn, corpus)
                health = corpus_operations_health(conn, corpus, active, settings)
                dropped = telemetry.dropped_metrics() if telemetry is not None else None
                tel_15m = telemetry_window(conn, corpus, 15)
                usage = model_usage_summary(
                    conn,
                    corpus,
                    settings,
                    dropped_usage_events=int(dropped["dropped_usage_events"]) if dropped else 0,
                )
                active_alerts = evaluate_alerts(
                    conn,
                    corpus,
                    settings,
                    health,
                    tel_15m,
                    usage,
                    provider_ready,
                    dropped_metrics=dropped,
                )
                return {
                    "database": "ready",
                    "provider_ready": provider_ready,
                    "corpus": corpus,
                    "worker_health": health["worker_health"],
                    "corpus_health": health["corpus_health"],
                    "alerts": active_alerts,
                }
        except SQLAlchemyError:
            return JSONResponse(
                {
                    "database": "unavailable",
                    "provider_ready": provider_ready,
                    "corpus": corpus,
                    "alerts": [
                        {
                            "code": "database_unhealthy",
                            "severity": "critical",
                            "message": "Knowledge database is unavailable.",
                            "metric_value": "unavailable",
                            "threshold": "ready",
                        }
                    ],
                },
                status_code=503,
            )

    @admin.get("/gaps")
    def gaps(
        corpus_scope: Literal["current", "local", "approved", "all"] = Query(default="current", alias="corpus"),
        minutes: int = Query(default=1440, ge=5, le=10080),
        _role: str = Depends(authorize(None)),
    ):
        if telemetry is not None:
            telemetry.flush()
        try:
            with engine.connect() as conn:
                if corpus_scope == "all":
                    local_active = corpus_release(conn, "local")
                    approved_active = corpus_release(conn, "approved")
                    return {
                        "database": "ready",
                        "separated_corpora": True,
                        "local": gap_analytics_summary(
                            conn,
                            corpus="local",
                            active_release=local_active,
                            minutes=minutes,
                            min_count=settings.gap_privacy_min_count,
                            settings=settings,
                        ),
                        "approved": gap_analytics_summary(
                            conn,
                            corpus="approved",
                            active_release=approved_active,
                            minutes=minutes,
                            min_count=settings.gap_privacy_min_count,
                            settings=settings,
                        ),
                        "feedback": {
                            "local": feedback_analytics_summary(
                                conn, corpus="local", minutes=minutes, min_count=settings.gap_privacy_min_count
                            ),
                            "approved": feedback_analytics_summary(
                                conn, corpus="approved", minutes=minutes, min_count=settings.gap_privacy_min_count
                            ),
                        },
                    }
                target = corpus if corpus_scope == "current" else corpus_scope
                active = corpus_release(conn, target)
                summary = gap_analytics_summary(
                    conn,
                    corpus=target,
                    active_release=active,
                    minutes=minutes,
                    min_count=settings.gap_privacy_min_count,
                    settings=settings,
                )
                summary["feedback"] = feedback_analytics_summary(
                    conn, corpus=target, minutes=minutes, min_count=settings.gap_privacy_min_count
                )
                summary["separated_corpora"] = True
                return summary
        except SQLAlchemyError:
            return JSONResponse({"database": "unavailable", "error": "database_unhealthy"}, status_code=503)

    @admin.get("/feedback")
    def feedback_summary(
        corpus_scope: Literal["current", "local", "approved", "all"] = Query(default="current", alias="corpus"),
        minutes: int = Query(default=1440, ge=5, le=10080),
        _role: str = Depends(authorize(None)),
    ):
        if telemetry is not None:
            telemetry.flush()
        try:
            with engine.connect() as conn:
                if corpus_scope == "all":
                    return {
                        "separated_corpora": True,
                        "local": feedback_analytics_summary(
                            conn, corpus="local", minutes=minutes, min_count=settings.gap_privacy_min_count
                        ),
                        "approved": feedback_analytics_summary(
                            conn, corpus="approved", minutes=minutes, min_count=settings.gap_privacy_min_count
                        ),
                    }
                target = corpus if corpus_scope == "current" else corpus_scope
                result = feedback_analytics_summary(
                    conn, corpus=target, minutes=minutes, min_count=settings.gap_privacy_min_count
                )
                result["separated_corpora"] = True
                return result
        except SQLAlchemyError:
            return JSONResponse({"database": "unavailable", "error": "database_unhealthy"}, status_code=503)

    @admin.post("/refresh", status_code=202)
    def trigger(body: Refresh, role: str = Depends(authorize("refresh"))):
        if (corpus == "approved") != (body.scenario == "inventory"):
            raise HTTPException(422, "Refresh scenario does not match the configured inventory")
        try:
            return {"job_id": enqueue(engine, body.scenario, actor=role, corpus=corpus)}
        except TransitionError as error:
            raise HTTPException(409, str(error)) from None

    @admin.post("/releases/{release}/review")
    def candidate_review(release: str, body: Review, role: str = Depends(authorize("review"))):
        if contains_sensitive_data(body.rationale):
            raise HTTPException(422, "Remove sensitive information from the rationale")
        try:
            review_item(
                engine,
                release,
                body.item_id,
                body.decision,
                sanitize(body.rationale),
                corpus=corpus,
                actor=role,
                store=RecoveryStore(settings.recovery_store),
            )
        except (TransitionError, RecoveryUnavailable) as error:
            raise HTTPException(409, str(error)) from None
        return {"status": body.decision}

    @admin.post("/releases/{release}/{action}")
    def switch(
        release: str, action: Literal["activate", "rollback"], role: str = Depends(authorize("publish"))
    ):
        try:
            activate(
                engine, release, rollback=action == "rollback", corpus=corpus, actor=role,
                store=RecoveryStore(settings.recovery_store),
            )
        except (TransitionError, RecoveryUnavailable) as error:
            raise HTTPException(409, str(error)) from None
        return {"status": "active", "release": release}

    return admin


def voice_router(transcriber: Transcriber | None = None, *, max_audio_seconds: float = 20.0):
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
        if media == "audio/wav":
            duration = pcm_wav_seconds(data)
            if duration is None:
                return voice_status(422, "invalid_audio")
            if duration > max_audio_seconds:
                return voice_status(413, "audio_too_long")
        if transcriber is None:
            return voice_status(503, "transcription_unavailable")
        if media != "audio/wav":
            return voice_status(415, "invalid_audio_type")
        try:
            transcript = sanitize(await transcriber.transcribe(bytes(data), media_type=media,
                                                               request_id=getattr(request.state, "request_id", None)))
        except ProviderUnavailable:
            return voice_status(503, "transcription_unavailable")
        if not transcript or len(transcript) > 500 or contains_sensitive_data(transcript):
            return voice_status(422, "transcript_requires_manual_input")
        return {"status": "transcribed", "text": transcript}

    return voice


def voice_status(code, status):
    from fastapi.responses import JSONResponse

    return JSONResponse({"status": status}, status_code=code)
