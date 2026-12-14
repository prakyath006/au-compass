import json
import logging
import re
from asyncio import Semaphore
from contextlib import asynccontextmanager
from time import monotonic, perf_counter
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api import MAX_QUERY_LENGTH, Claim, QueryRequest, QueryResponse, Readiness
from app.banking import Assessment
from app.banking import Scope as BankingScope
from app.config import Settings
from app.conversation import Sessions, SharedSessions, context_question
from app.db import database_engine
from app.evolve import SAFETY_LOCK
from app.g1_query import answer_g1, check_mode, ready_release
from app.g2_query import answer_g2, values_from_text
from app.model_adapters import ModelAdapter, ProviderUnavailable
from app.operations import operations_router, voice_router
from app.retrieval import active_release, retrieve
from app.security import contains_sensitive_data, sanitize

logger = logging.getLogger("uvicorn.error").getChild("compass")
QUERY_PATH = "/api/v1/query"
MAX_BODY_BYTES = 8192


def error_response(request_id: str, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "request_id": request_id}}, status)


class RequestBoundary:
    def __init__(self, app: ASGIApp, rate: int | None = None) -> None:
        self.app = app
        self.rate = rate
        self.minute = -1
        self.peers = {}
        self.total = 0
        self.slots = Semaphore(12)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = perf_counter()
        request_id = uuid4().hex
        state = scope.setdefault("state", {})
        state.update(request_id=request_id, started=started)
        status = 500
        response_started = False
        path = scope["path"]
        occupied = False

        async def send_with_metadata(message):
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status, response_started = message["status"], True
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", request_id.encode()),
                    (b"cache-control", b"no-store"),
                ]
            await send(message)

        try:
            if self.rate and (path in {QUERY_PATH, "/api/v1/voice"} or path.startswith("/api/v1/admin/")):
                minute = int(monotonic() // 60)
                if minute != self.minute:
                    self.minute, self.total = minute, 0
                    self.peers.clear()
                peer = (scope.get("client") or ("local", 0))[0]
                if self.total >= self.rate * 8 or self.peers.get(peer, 0) >= self.rate or self.slots.locked():
                    response = error_response(
                        request_id, 429, "request_limit", "Too many requests. Try again shortly."
                    )
                    response.headers["Retry-After"] = "60"
                    await response(scope, receive, send_with_metadata)
                    return
                self.total += 1
                self.peers[peer] = self.peers.get(peer, 0) + 1
                await self.slots.acquire()
                occupied = True
            if scope["method"] == "POST" and (path == QUERY_PATH or path.startswith("/api/v1/admin/")):
                payload = bytearray()
                while True:
                    event = await receive()
                    if event["type"] == "http.disconnect":
                        return
                    part = event.get("body", b"")
                    if len(payload) + len(part) > MAX_BODY_BYTES:
                        response = error_response(
                            request_id, 413, "payload_too_large", "The request is too large."
                        )
                        await response(scope, receive, send_with_metadata)
                        return
                    payload.extend(part)
                    if not event.get("more_body", False):
                        break
                delivered = False

                async def replay():
                    nonlocal delivered
                    if delivered:
                        return await receive()
                    delivered = True
                    return {"type": "http.request", "body": bytes(payload), "more_body": False}

                await self.app(scope, replay, send_with_metadata)
            else:
                await self.app(scope, receive, send_with_metadata)
        except Exception as error:  # noqa: BLE001 - The HTTP boundary must suppress arbitrary internal details.
            logger.error(
                json.dumps(
                    {"event": "request_failed", "request_id": request_id, "error_type": type(error).__name__}
                )
            )
            if not response_started:
                response = error_response(
                    request_id, 500, "internal_error", "The request could not be completed."
                )
                await response(scope, receive, send_with_metadata)
        finally:
            if occupied:
                self.slots.release()
            logger.info(
                json.dumps(
                    {
                        "event": "request_complete",
                        "request_id": request_id,
                        "status": status,
                        "route": path if path in {QUERY_PATH, "/healthz", "/readyz"} else "other",
                        "latency_ms": round((perf_counter() - started) * 1000),
                    }
                )
            )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = database_engine(settings)
    g4 = settings.retrieval_profile.startswith("g4-")
    scoped = g4 or settings.retrieval_profile == "g3-local"
    corpus = "approved" if settings.retrieval_profile == "g4-approved" else "local"
    sessions = SharedSessions(engine, corpus) if g4 else Sessions()

    class Speech:
        async def transcribe(self, audio: bytes, *, media_type: str) -> str:
            model = ModelAdapter(settings)
            try:
                return await model.transcribe(audio, media_type=media_type)
            finally:
                model.log_usage()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        engine.dispose()

    app = FastAPI(title="AU Compass", version="0.1.0", lifespan=lifespan)
    app.include_router(operations_router(engine, settings))
    app.include_router(
        voice_router(Speech() if corpus == "approved" and settings.allow_speech_calls else None)
    )
    app.add_middleware(RequestBoundary, rate=settings.query_requests_per_minute if g4 else None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        expose_headers=["X-Request-ID"],
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        return error_response(request.state.request_id, 422, "invalid_request", "Send a valid query request.")

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        message = error.detail if request.url.path.startswith("/api/v1/admin/") else "Request unavailable."
        response = error_response(request.state.request_id, error.status_code, "http_error", message)
        if error.headers:
            response.headers.update(error.headers)
        return response

    @app.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", response_model=Readiness)
    def readiness(response: Response) -> Readiness:
        try:
            check_mode(settings)
        except ProviderUnavailable:
            response.status_code = 503
            return Readiness(
                status="unavailable",
                mode=settings.provider_mode,
                database="not_checked",
                reason="live_provider_unavailable",
            )
        try:
            with engine.connect() as connection:
                release = (
                    active_release(connection)
                    if settings.retrieval_profile == "g0"
                    else ready_release(connection, settings)
                )
        except ProviderUnavailable:
            response.status_code = 503
            return Readiness(
                status="unavailable",
                mode=settings.provider_mode,
                database="ready",
                reason="embeddings_unavailable",
            )
        except SQLAlchemyError:
            response.status_code = 503
            return Readiness(
                status="unavailable",
                mode=settings.provider_mode,
                database="unavailable",
                reason="database_unavailable",
            )
        if release is None:
            response.status_code = 503
            return Readiness(
                status="unavailable",
                mode=settings.provider_mode,
                database="ready",
                reason="knowledge_release_missing",
            )
        return Readiness(
            status="ready", mode=settings.provider_mode, database="ready", knowledge_release=release
        )

    @app.get("/api/v1/capabilities")
    def capabilities():
        return {"scope": "approved" if settings.retrieval_profile.endswith("-approved") else "fixture"}

    def serving_connection():
        if not scoped:
            yield None
            return
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT pg_advisory_lock_shared(:key)"), {"key": SAFETY_LOCK})
                try:
                    yield connection
                finally:
                    # Session writes can commit before the reply without dropping the serving fence.
                    try:
                        connection.rollback()
                        connection.execute(
                            text("SELECT pg_advisory_unlock_shared(:key)"), {"key": SAFETY_LOCK}
                        )
                        connection.commit()
                    except SQLAlchemyError:
                        connection.invalidate()
        except SQLAlchemyError:
            raise HTTPException(503, "Knowledge store unavailable") from None

    @app.post(QUERY_PATH, response_model=QueryResponse)
    def query(
        body: QueryRequest,
        request: Request,
        serving: Annotated[Connection | None, Depends(serving_connection)],
    ) -> QueryResponse | JSONResponse:
        request_id = request.state.request_id
        cleaned = sanitize(body.query)
        if not cleaned or len(cleaned) > MAX_QUERY_LENGTH:
            return error_response(request_id, 422, "invalid_request", "Send a valid query request.")
        if contains_sensitive_data(cleaned):
            return error_response(
                request_id, 422, "sensitive_input", "Remove sensitive information and try again."
            )

        response_session = body.session_id or uuid4()

        def result(status, answer, release=None, citations=(), http_status=200, **extensions):
            claims = extensions.pop(
                "claims", [Claim(text=citation.excerpt, citation_ids=[citation.id]) for citation in citations]
            )
            payload = QueryResponse(
                request_id=request_id,
                session_id=response_session,
                status=status,
                answer=answer,
                knowledge_release=release,
                citations=list(citations),
                claims=claims,
                mode=settings.provider_mode,
                latency_ms=round((perf_counter() - request.state.started) * 1000),
                **extensions,
            )
            return payload if http_status == 200 else JSONResponse(jsonable_encoder(payload), http_status)

        try:
            check_mode(settings)
            if scoped:
                active = ready_release(serving, settings)
                if not active:
                    return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                response_session, prior, scope = sessions.get(body.session_id, serving)
                rewritten, product, language = context_question(
                    serving, active, cleaned, prior, body.language
                )
                suspended = serving.execute(
                    text("""SELECT DISTINCT v.snapshot->>'product' FROM release_members rm
                    JOIN source_versions v ON v.id=rm.source_version_id WHERE rm.release_id=:r AND NOT EXISTS (
                        SELECT 1 FROM serving_release_members safe WHERE safe.release_id=rm.release_id
                        AND safe.source_version_id=rm.source_version_id)"""),
                    {"r": active},
                ).scalars()
                if any(
                    name
                    and (
                        (name == prior and not product)
                        or re.search(rf"\b{re.escape(name)}\b", cleaned, re.IGNORECASE)
                    )
                    for name in suspended
                ):
                    return result(
                        "abstained",
                        "Information about this product is temporarily unavailable while a source change is reviewed.",
                        active,
                        language=language,
                    )
                if not rewritten:
                    return result(
                        "clarification",
                        "Which indexed product are you asking about?",
                        active,
                        language=language,
                        clarification="Name the product to continue.",
                    )
                if (
                    corpus == "approved"
                    and settings.provider_mode == "live"
                    and language != "en"
                    and rewritten == cleaned
                ):
                    model = ModelAdapter(settings)
                    try:
                        interpreted = sanitize(model.interpret(cleaned, language))
                    finally:
                        model.log_usage()
                    if (
                        not interpreted
                        or len(interpreted) > MAX_QUERY_LENGTH
                        or contains_sensitive_data(interpreted)
                        or re.findall(r"\d[\d,.]*", interpreted) != re.findall(r"\d[\d,.]*", cleaned)
                        or not product
                        or product not in interpreted.lower()
                    ):
                        return result(
                            "abstained",
                            "Could not safely interpret the question. Try stating the product and conditions explicitly.",
                            active,
                            language=language,
                        )
                    # Retain original excerpts. A translation may guide factual retrieval, never set rule inputs.
                    release, solution = answer_g2(
                        serving, interpreted, "en", settings, "information", corpus=corpus
                    )
                    return result(
                        solution.status,
                        solution.answer,
                        release,
                        solution.citations,
                        claims=solution.claims,
                        language=language,
                    )
                stated = values_from_text(cleaned.lower(), body.assessment).model_dump(exclude_none=True)
                inherited = scope.model_dump(exclude_none=True) if product == prior else {}
                values = Assessment.model_validate(inherited | stated)
                release, solution = answer_g2(
                    serving, rewritten, "en", settings, body.intent, values, corpus=corpus
                )
                sessions.remember(
                    response_session,
                    product,
                    BankingScope(branch=values.branch, channel=values.channel),
                    serving,
                )
                if g4 and product:
                    serving.commit()
                return result(
                    solution.status,
                    solution.answer,
                    release,
                    solution.citations,
                    claims=solution.claims,
                    clarification=solution.clarification,
                    product_matches=solution.matches,
                    execution_traces=solution.traces,
                    language=language,
                )
            if settings.retrieval_profile == "g2-local":
                with engine.connect() as connection:
                    release, solution = answer_g2(
                        connection, cleaned, body.language, settings, body.intent, body.assessment
                    )
                if not release:
                    return result(
                        "unavailable", "The selected knowledge release is unavailable.", http_status=503
                    )
                return result(
                    solution.status,
                    solution.answer,
                    release,
                    solution.citations,
                    claims=solution.claims,
                    clarification=solution.clarification,
                    product_matches=solution.matches,
                    execution_traces=solution.traces,
                )
            if settings.retrieval_profile == "g0":
                with engine.connect() as connection:
                    release = active_release(connection)
                    citation = (
                        retrieve(connection, release, cleaned)
                        if release and body.language in {"auto", "en"}
                        else None
                    )
                citations = [citation] if citation else []
            else:
                release, citations = answer_g1(engine, settings, cleaned, body.language)
        except ProviderUnavailable:
            return result("unavailable", "The selected live configuration is unavailable.", http_status=503)
        except SQLAlchemyError:
            return result("unavailable", "The knowledge store is unavailable.", http_status=503)
        if not release:
            return result("unavailable", "The selected knowledge release is unavailable.", http_status=503)
        if citations:
            return result(
                "answered", "\n\n".join(citation.excerpt for citation in citations), release, citations
            )
        message = (
            "The approved evidence does not support an answer to this question."
            if settings.retrieval_profile == "g1-approved"
            else "The synthetic sources do not support an answer to this question."
        )
        return result("abstained", message, release)

    return app
