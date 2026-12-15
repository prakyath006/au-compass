import asyncio
import json
import logging
import re
from asyncio import Semaphore
from contextlib import ExitStack, asynccontextmanager
from ipaddress import ip_address, ip_network
from time import monotonic, perf_counter
from typing import Annotated
from uuid import uuid4

from anyio import to_thread
from fastapi import Depends, FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api import MAX_QUERY_LENGTH, Claim, FeedbackRequest, QueryRequest, QueryResponse, Readiness
from app.banking import Assessment
from app.banking import Scope as BankingScope
from app.config import Settings
from app.conversation import Sessions, SharedSessions, context_question
from app.db import database_engine
from app.g1_query import answer_g1, check_mode, ready_release
from app.g2_query import (
    abstain,
    answer_g2,
    finalize_textual,
    permission_subject,
    prepare_textual,
    route,
    values_from_text,
)
from app.gaps import classify_gap, issue_feedback_token, record_feedback
from app.knowledge import blocked_evidence, verify_excerpt
from app.model_adapters import ModelAdapter, ProviderTimeout, ProviderUnavailable, SimulatedTestProvider
from app.observability import TelemetryCollector
from app.operations import operations_router, voice_router
from app.recovery import SAFETY_LOCK, RecoveryStore, RecoveryUnavailable, require_ready
from app.retrieval import active_release, retrieve
from app.security import contains_sensitive_data, sanitize

logger = logging.getLogger("uvicorn.error").getChild("compass")
QUERY_PATH = "/api/v1/query"
MAX_BODY_BYTES = 8192


def error_response(request_id: str, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "request_id": request_id}}, status)


class RequestBoundary:
    def __init__(
        self,
        app: ASGIApp,
        rate: int | None = None,
        *,
        max_in_flight: int = 12,
        max_queue: int = 0,
        wait_timeout: float = 4.0,
        trusted_proxies: list[str] | None = None,
        telemetry: TelemetryCollector | None = None,
    ) -> None:
        self.app = app
        self.rate = rate
        self.max_in_flight = max_in_flight
        self.max_queue = max_queue
        self.wait_timeout = wait_timeout
        self.trusted_networks = tuple(ip_network(cidr, strict=False) for cidr in (trusted_proxies or ()))
        self.telemetry = telemetry
        self.minute = -1
        self.peers: dict[str, int] = {}
        self.total = 0
        self.waiting = 0
        self.slots = Semaphore(max_in_flight)

    def _client_ip(self, scope: Scope) -> str:
        peer = (scope.get("client") or ("local", 0))[0]
        if not self.trusted_networks:
            return peer
        try:
            peer_addr = ip_address(peer)
        except ValueError:
            return peer
        if not any(peer_addr in network for network in self.trusted_networks):
            return peer
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", ())}
        real_ip = headers.get("x-real-ip", "").strip()
        if real_ip:
            try:
                return str(ip_address(real_ip))
            except ValueError:
                pass
        forwarded = headers.get("x-forwarded-for", "")
        if forwarded:
            for candidate in reversed([part.strip() for part in forwarded.split(",") if part.strip()]):
                try:
                    addr = ip_address(candidate)
                except ValueError:
                    break
                if not any(addr in network for network in self.trusted_networks):
                    return str(addr)
        return peer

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
        queued = False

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
            if self.rate and (
                path in {QUERY_PATH, "/api/v1/voice", "/api/v1/feedback"} or path.startswith("/api/v1/admin/")
            ):
                minute = int(monotonic() // 60)
                if minute != self.minute:
                    self.minute, self.total = minute, 0
                    self.peers.clear()
                peer = self._client_ip(scope)
                if self.total >= self.rate * 8 or self.peers.get(peer, 0) >= self.rate:
                    state["outcome"] = "request_limit"
                    if path == QUERY_PATH:
                        state["gap"] = ("infrastructure_error", "unknown", "unknown", "admission_limit", None)
                    response = error_response(
                        request_id, 429, "request_limit", "Too many requests. Try again shortly."
                    )
                    response.headers["Retry-After"] = "60"
                    await response(scope, receive, send_with_metadata)
                    return
                if self.slots.locked():
                    if self.waiting >= self.max_queue:
                        state["outcome"] = "request_limit"
                        if path == QUERY_PATH:
                            state["gap"] = ("infrastructure_error", "unknown", "unknown", "admission_limit", None)
                        response = error_response(
                            request_id,
                            429,
                            "request_limit",
                            "Too many concurrent requests. Try again shortly.",
                        )
                        response.headers["Retry-After"] = "60" if self.max_queue == 0 else "5"
                        await response(scope, receive, send_with_metadata)
                        return
                    self.total += 1
                    self.peers[peer] = self.peers.get(peer, 0) + 1
                    self.waiting += 1
                    queued = True
                    try:
                        await asyncio.wait_for(self.slots.acquire(), timeout=self.wait_timeout)
                        occupied = True
                    except TimeoutError:
                        state["outcome"] = "admission_timeout"
                        if path == QUERY_PATH:
                            state["gap"] = ("infrastructure_error", "unknown", "unknown", "admission_timeout", None)
                        response = error_response(
                            request_id,
                            503,
                            "admission_timeout",
                            "Request timed out waiting for capacity. Try again shortly.",
                        )
                        response.headers["Retry-After"] = "2"
                        await response(scope, receive, send_with_metadata)
                        return
                    finally:
                        if queued:
                            self.waiting -= 1
                            queued = False
                else:
                    self.total += 1
                    self.peers[peer] = self.peers.get(peer, 0) + 1
                    await self.slots.acquire()
                    occupied = True
            if scope["method"] == "POST" and (
                path in {QUERY_PATH, "/api/v1/feedback"} or path.startswith("/api/v1/admin/")
            ):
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
            elapsed_ms = round((perf_counter() - started) * 1000, 2)
            outcome = state.get("outcome", "error" if status >= 500 else "other")
            retrieval_ms = float(state.get("retrieval_ms") or 0.0)
            rule_ms = float(state.get("rule_ms") or 0.0)
            model_ms = float(state.get("model_ms") or 0.0)
            if self.telemetry is not None and path == QUERY_PATH:
                self.telemetry.record_request(
                    status=status,
                    outcome=outcome,
                    latency_ms=elapsed_ms,
                    retrieval_ms=retrieval_ms,
                    rule_ms=rule_ms,
                    model_ms=model_ms,
                    provider_failures=int(state.get("provider_failures") or 0),
                    provider_retries=int(state.get("provider_retries") or 0),
                )
                gap_info = state.get("gap")
                if gap_info is None and status >= 500:
                    gap_info = ("infrastructure_error", "unknown", "unknown", "internal_error", None)
                if gap_info is not None:
                    self.telemetry.record_gap(
                        category=gap_info[0],
                        product=gap_info[1],
                        intent=gap_info[2],
                        reason_code=gap_info[3],
                        release_id=gap_info[4],
                    )
            log_record = {
                "event": "request_complete",
                "request_id": request_id,
                "status": status,
                "outcome": outcome,
                "route": path if path in {QUERY_PATH, "/healthz", "/readyz"} else "other",
                "latency_ms": round(elapsed_ms),
            }
            if path == QUERY_PATH:
                log_record.update(
                    retrieval_ms=round(retrieval_ms, 2),
                    rule_ms=round(rule_ms, 2),
                    model_ms=round(model_ms, 2),
                )
            logger.info(json.dumps(log_record))


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = database_engine(settings)
    g4 = settings.retrieval_profile.startswith("g4-")
    approved = settings.retrieval_profile.endswith("-approved")
    scoped = g4 or settings.retrieval_profile == "g3-local"
    corpus = "approved" if settings.retrieval_profile == "g4-approved" else "local"
    sessions = SharedSessions(engine, corpus) if g4 else Sessions()
    telemetry = TelemetryCollector(engine, corpus, flush_seconds=settings.telemetry_flush_seconds)

    class Speech:
        async def transcribe(self, audio: bytes, *, media_type: str) -> str:
            model = ModelAdapter(settings)
            try:
                return await model.transcribe(audio, media_type=media_type)
            finally:
                model.log_usage(telemetry=telemetry, corpus=corpus, operation_type="voice_transcription")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        limiter = to_thread.current_default_thread_limiter()
        limiter.total_tokens = max(40, settings.max_in_flight_requests + 16)
        stop_flush = asyncio.Event()

        async def periodic_flush():
            while not stop_flush.is_set():
                try:
                    await asyncio.wait_for(stop_flush.wait(), timeout=settings.telemetry_flush_seconds)
                except TimeoutError:
                    await to_thread.run_sync(telemetry.flush)

        task = asyncio.create_task(periodic_flush())
        try:
            yield
        finally:
            stop_flush.set()
            await task
            await to_thread.run_sync(telemetry.flush)
            engine.dispose()

    app = FastAPI(title="AU Compass", version="0.1.0", lifespan=lifespan)
    app.state.telemetry = telemetry
    app.include_router(operations_router(engine, settings, telemetry=telemetry))
    app.include_router(
        voice_router(Speech() if corpus == "approved" and settings.allow_speech_calls else None)
    )
    app.add_middleware(
        RequestBoundary,
        rate=settings.query_requests_per_minute if g4 else None,
        max_in_flight=settings.max_in_flight_requests if g4 else 12,
        max_queue=settings.max_queued_requests if g4 else 0,
        wait_timeout=settings.admission_wait_seconds,
        trusted_proxies=settings.trusted_proxy_cidrs,
        telemetry=telemetry,
    )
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
        except RecoveryUnavailable:
            response.status_code = 503
            return Readiness(
                status="unavailable", mode=settings.provider_mode, database="ready", reason="recovery_fence"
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

    class ServingFence:
        def __init__(self) -> None:
            self.connection: Connection | None = None
            self.locked = False
            self.recovery_guard = ExitStack()

        def acquire(self, *, lock_shared: bool = True) -> Connection:
            if self.connection is None:
                wait_started = perf_counter()
                try:
                    self.connection = engine.connect()
                except SQLAlchemyTimeoutError:
                    telemetry.record_db_checkout((perf_counter() - wait_started) * 1000, timed_out=True)
                    raise
                telemetry.record_db_checkout((perf_counter() - wait_started) * 1000)
            if lock_shared and not self.locked and (scoped or approved):
                self.connection.execute(text("SELECT pg_advisory_lock_shared(:key)"), {"key": SAFETY_LOCK})
                self.locked = True
                if approved:
                    record = self.recovery_guard.enter_context(RecoveryStore(settings.recovery_store).guard())
                    require_ready(self.connection, record)
            return self.connection

        def release(self) -> None:
            if self.connection is None:
                return
            try:
                self.connection.rollback()
                if self.locked:
                    self.connection.execute(text("SELECT pg_advisory_unlock_shared(:key)"), {"key": SAFETY_LOCK})
            except SQLAlchemyError:
                self.connection.invalidate()
            finally:
                try:
                    self.recovery_guard.close()
                finally:
                    self.locked = False
                    self.connection.close()
                    self.connection = None

    def serving_fence():
        fence = ServingFence()
        try:
            yield fence
        finally:
            fence.release()

    def _suspended_products(conn: Connection, release: str) -> list[str]:
        return list(
            conn.execute(
                text("""SELECT DISTINCT v.snapshot->>'product' FROM release_members rm
                JOIN source_versions v ON v.id=rm.source_version_id WHERE rm.release_id=:r AND NOT EXISTS (
                    SELECT 1 FROM serving_release_members safe WHERE safe.release_id=rm.release_id
                    AND safe.source_version_id=rm.source_version_id)"""),
                {"r": release},
            ).scalars()
        )

    def _is_product_suspended(suspended: list[str], prior: str, product: str, cleaned: str) -> bool:
        return any(
            name
            and ((name == prior and not product) or re.search(rf"\b{re.escape(name)}\b", cleaned, re.IGNORECASE))
            for name in suspended
        )

    def _verify_final_citations(conn: Connection, release: str, solution) -> bool:
        for citation in solution.citations:
            if not citation.id.isdecimal():
                return False
            eid = int(citation.id)
            if blocked_evidence(conn, release, eid):
                return False
            safe = conn.execute(
                text("""SELECT 1 FROM evidence e JOIN chunks c ON c.id=e.chunk_id
                    JOIN serving_release_members safe ON safe.source_version_id=c.source_version_id
                    JOIN source_versions v ON v.id=c.source_version_id
                    WHERE safe.release_id=:r AND e.id=:eid
                    AND (v.effective_date IS NULL OR v.effective_date <= CURRENT_DATE)"""),
                {"r": release, "eid": eid},
            ).scalar_one_or_none()
            if not safe:
                return False
        for trace in solution.traces:
            valid_item = conn.execute(
                text("""SELECT 1 FROM knowledge_items WHERE release_id=:r AND id=:id
                    AND validation='valid' AND approval='approved'"""),
                {"r": release, "id": trace.rule_id},
            ).scalar_one_or_none()
            if not valid_item:
                return False
        return True

    @app.post(QUERY_PATH, response_model=QueryResponse)
    def query(
        body: QueryRequest,
        request: Request,
        fence: Annotated[ServingFence, Depends(serving_fence)],
    ) -> QueryResponse | JSONResponse:
        request_id = request.state.request_id

        def mark_gap(reason_code: str, *, product: str | None = None, intent: str | None = None, release_id: str | None = None):
            cat, prod, req_intent, code = classify_gap(reason_code, product=product, intent=intent)
            request.state.gap = (cat, prod, req_intent, code, release_id)

        cleaned = sanitize(body.query)
        if not cleaned or len(cleaned) > MAX_QUERY_LENGTH:
            request.state.outcome = "invalid_request"
            return error_response(request_id, 422, "invalid_request", "Send a valid query request.")
        if contains_sensitive_data(cleaned):
            request.state.outcome = "sensitive_input"
            mark_gap("sensitive_pattern")
            return error_response(
                request_id, 422, "sensitive_input", "Remove sensitive information and try again."
            )

        response_session = body.session_id or uuid4()

        def result(status, answer, release=None, citations=(), http_status=200, **extensions):
            request.state.outcome = status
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
                use_external = (
                    (corpus == "approved" and settings.provider_mode == "live")
                    or (settings.simulated_test_provider and settings.provider_mode == "fixture" and corpus == "local")
                )
                # Fast path (no external model calls): single shared-locked DB checkout.
                if not use_external:
                    serving = fence.acquire(lock_shared=True)
                    active = ready_release(serving, settings)
                    if not active:
                        mark_gap("release_unavailable")
                        return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                    response_session, prior, scope = sessions.get(body.session_id, serving)
                    rewritten, product, language = context_question(
                        serving, active, cleaned, prior, body.language
                    )
                    suspended = _suspended_products(serving, active)
                    if _is_product_suspended(suspended, prior, product, cleaned):
                        mark_gap("suspended_product", product=product or prior, intent=body.intent, release_id=active)
                        return result(
                            "abstained",
                            "Information about this product is temporarily unavailable while a source change is reviewed.",
                            active,
                            language=language,
                        )
                    if not rewritten:
                        mark_gap("ambiguous_product", intent=body.intent, release_id=active)
                        return result(
                            "clarification",
                            "Which indexed product are you asking about?",
                            active,
                            language=language,
                            clarification="Name the product to continue.",
                        )
                    stated = values_from_text(cleaned.lower(), body.assessment).model_dump(exclude_none=True)
                    inherited = scope.model_dump(exclude_none=True) if product == prior else {}
                    values = Assessment.model_validate(inherited | stated)
                    fast_intent = route(rewritten.lower(), body.intent)
                    release, solution = answer_g2(
                        serving, rewritten, "en", settings, body.intent, values, corpus=corpus
                    )
                    request.state.retrieval_ms = solution.retrieved_ms or 0.0
                    request.state.rule_ms = solution.rule_ms or 0.0
                    if g4 and solution.status in {"answered", "partial"}:
                        # Keep the serving lock but refresh PostgreSQL's transaction timestamp
                        # before checking evidence that may have expired during retrieval.
                        serving.rollback()
                        if not _verify_final_citations(serving, active, solution):
                            mark_gap(
                                "citation_verification_failed",
                                product=product,
                                intent=fast_intent,
                                release_id=active,
                            )
                            return result("abstained", abstain().answer, active, language=language)
                    sessions.remember(
                        response_session,
                        product,
                        BankingScope(branch=values.branch, channel=values.channel),
                        serving,
                    )
                    answer_ref = None
                    if solution.status in {"answered", "partial"}:
                        answer_ref = issue_feedback_token(
                            serving,
                            session_id=response_session,
                            corpus=corpus,
                            release_id=release or active,
                            product=product,
                            intent=fast_intent,
                            status=solution.status,
                            ttl_seconds=settings.feedback_token_ttl_seconds,
                        )
                    else:
                        mark_gap(
                            solution.gap_reason or ("clarification_needed" if solution.status == "clarification" else "insufficient_evidence"),
                            product=product,
                            intent=fast_intent,
                            release_id=release or active,
                        )
                    if (g4 and product) or answer_ref is not None:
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
                        answer_ref=answer_ref,
                    )

                # External/simulated model path: never hold DB connections or SAFETY_LOCK during model I/O.
                phase1 = fence.acquire(lock_shared=False)
                active = ready_release(phase1, settings)
                if not active:
                    mark_gap("release_unavailable")
                    return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                response_session, prior, scope = sessions.get(body.session_id, phase1)
                rewritten, product, language = context_question(phase1, active, cleaned, prior, body.language)
                suspended = _suspended_products(phase1, active)
                fence.release()

                if _is_product_suspended(suspended, prior, product, cleaned):
                    mark_gap("suspended_product", product=product or prior, intent=body.intent, release_id=active)
                    return result(
                        "abstained",
                        "Information about this product is temporarily unavailable while a source change is reviewed.",
                        active,
                        language=language,
                    )
                if not rewritten:
                    mark_gap("ambiguous_product", intent=body.intent, release_id=active)
                    return result(
                        "clarification",
                        "Which indexed product are you asking about?",
                        active,
                        language=language,
                        clarification="Name the product to continue.",
                    )

                model = (
                    SimulatedTestProvider(settings)
                    if settings.simulated_test_provider
                    else ModelAdapter(settings)
                )
                try:
                    if language != "en" and rewritten == cleaned:
                        interpreted = sanitize(model.interpret(cleaned, language))
                        if (
                            not interpreted
                            or len(interpreted) > MAX_QUERY_LENGTH
                            or contains_sensitive_data(interpreted)
                            or re.findall(r"\d[\d,.]*", interpreted) != re.findall(r"\d[\d,.]*", cleaned)
                            or not product
                            or product not in interpreted.lower()
                        ):
                            mark_gap("interpretation_rejected", product=product, intent=body.intent, release_id=active)
                            return result(
                                "abstained",
                                "Could not safely interpret the question. Try stating the product and conditions explicitly.",
                                active,
                                language=language,
                            )
                        search_query = interpreted
                        embedding = (
                            model.embed([search_query])[0]
                            if not settings.simulated_test_provider
                            else None
                        )
                        phase3 = fence.acquire(lock_shared=False)
                        phase3_active = ready_release(phase3, settings)
                        if not phase3_active:
                            mark_gap("release_unavailable")
                            return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                        if phase3_active != active:
                            mark_gap("release_changed", product=product, intent=body.intent, release_id=phase3_active)
                            return result("abstained", abstain().answer, phase3_active, language=language)
                        sq, perm, cands, excerpts, avail, r_ms = prepare_textual(
                            phase3,
                            active,
                            search_query.lower(),
                            settings.retrieval_k,
                            settings.rrf_constant,
                            semantic=(model, embedding) if embedding is not None else None,
                        )
                        fence.release()
                        if excerpts:
                            chosen = model.select_evidence(
                                search_query.lower(), [{"id": c.id, "excerpt": c.excerpt} for c in excerpts]
                            )
                            excerpts = [c for c in excerpts if c.id in chosen]
                        serving = fence.acquire(lock_shared=True)
                        current_active = ready_release(serving, settings)
                        if not current_active:
                            mark_gap("release_unavailable")
                            return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                        if current_active != active or _is_product_suspended(
                            _suspended_products(serving, active), prior, product, cleaned
                        ):
                            mark_gap(
                                "release_changed" if current_active != active else "suspended_product",
                                product=product or prior,
                                intent=body.intent,
                                release_id=current_active,
                            )
                            return result(
                                "abstained",
                                "Information about this product is temporarily unavailable while a source change is reviewed.",
                                current_active,
                                language=language,
                            )
                        solution = finalize_textual(serving, active, perm, cands, excerpts, avail, r_ms)
                        request.state.retrieval_ms = solution.retrieved_ms or 0.0
                        if not _verify_final_citations(serving, active, solution):
                            solution = abstain("citation_verification_failed")
                        answer_ref = None
                        if solution.status in {"answered", "partial"}:
                            answer_ref = issue_feedback_token(
                                serving,
                                session_id=response_session,
                                corpus=corpus,
                                release_id=active,
                                product=product,
                                intent=body.intent or "information",
                                status=solution.status,
                                ttl_seconds=settings.feedback_token_ttl_seconds,
                            )
                            serving.commit()
                        else:
                            mark_gap(
                                solution.gap_reason or "insufficient_evidence",
                                product=product,
                                intent=body.intent or "information",
                                release_id=active,
                            )
                        return result(
                            solution.status,
                            solution.answer,
                            active,
                            solution.citations,
                            claims=solution.claims,
                            language=language,
                            answer_ref=answer_ref,
                        )

                    stated = values_from_text(cleaned.lower(), body.assessment).model_dump(exclude_none=True)
                    inherited = scope.model_dump(exclude_none=True) if product == prior else {}
                    values = Assessment.model_validate(inherited | stated)
                    lowered = rewritten.lower()
                    if re.search(r"\b(?:ignore|pretend|guarantee|override)\b", lowered):
                        mark_gap("policy_refusal", product=product, intent=body.intent, release_id=active)
                        return result("abstained", abstain().answer, active, language=language)
                    intent = route(lowered, body.intent)

                    final_valid = True
                    if intent == "information":
                        permission = permission_subject(lowered)
                        search_question = (
                            permission[0] + " " + " ".join(sorted(permission[1]))
                            if permission and permission[1]
                            else lowered
                        )
                        embedding = (
                            model.embed([search_question])[0]
                            if not settings.simulated_test_provider
                            else None
                        )
                        phase3 = fence.acquire(lock_shared=False)
                        phase3_active = ready_release(phase3, settings)
                        if not phase3_active:
                            mark_gap("release_unavailable")
                            return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                        if phase3_active != active:
                            mark_gap("release_changed", product=product, intent=intent, release_id=phase3_active)
                            return result("abstained", abstain().answer, phase3_active, language=language)
                        _, perm, cands, excerpts, avail, r_ms = prepare_textual(
                            phase3,
                            active,
                            lowered,
                            settings.retrieval_k,
                            settings.rrf_constant,
                            semantic=(model, embedding) if embedding is not None else None,
                        )
                        fence.release()
                        if excerpts:
                            chosen = model.select_evidence(
                                lowered, [{"id": c.id, "excerpt": c.excerpt} for c in excerpts]
                            )
                            excerpts = [c for c in excerpts if c.id in chosen]
                        serving = fence.acquire(lock_shared=True)
                        current_active = ready_release(serving, settings)
                        if not current_active:
                            mark_gap("release_unavailable")
                            return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                        if current_active != active or _is_product_suspended(
                            _suspended_products(serving, active), prior, product, cleaned
                        ):
                            mark_gap(
                                "release_changed" if current_active != active else "suspended_product",
                                product=product or prior,
                                intent=intent,
                                release_id=current_active,
                            )
                            return result(
                                "abstained",
                                "Information about this product is temporarily unavailable while a source change is reviewed.",
                                current_active,
                                language=language,
                            )
                        solution = finalize_textual(serving, active, perm, cands, excerpts, avail, r_ms)
                        request.state.retrieval_ms = solution.retrieved_ms or 0.0
                        if not _verify_final_citations(serving, active, solution):
                            solution = abstain("citation_verification_failed")
                            final_valid = False
                    else:
                        if settings.simulated_test_provider:
                            model.interpret(cleaned, language)
                        serving = fence.acquire(lock_shared=True)
                        current_active = ready_release(serving, settings)
                        if not current_active:
                            mark_gap("release_unavailable")
                            return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                        if current_active != active or _is_product_suspended(
                            _suspended_products(serving, active), prior, product, cleaned
                        ):
                            mark_gap(
                                "release_changed" if current_active != active else "suspended_product",
                                product=product or prior,
                                intent=intent,
                                release_id=current_active,
                            )
                            return result(
                                "abstained",
                                "Information about this product is temporarily unavailable while a source change is reviewed.",
                                current_active,
                                language=language,
                            )
                        active, solution = answer_g2(
                            serving, rewritten, "en", settings, body.intent, values, corpus=corpus
                        )
                        request.state.retrieval_ms = solution.retrieved_ms or 0.0
                        request.state.rule_ms = solution.rule_ms or 0.0
                        if not _verify_final_citations(serving, active, solution):
                            solution = abstain("citation_verification_failed")
                            final_valid = False

                    answer_ref = None
                    if final_valid:
                        sessions.remember(
                            response_session,
                            product,
                            BankingScope(branch=values.branch, channel=values.channel),
                            serving,
                        )
                    if solution.status in {"answered", "partial"}:
                        answer_ref = issue_feedback_token(
                            serving,
                            session_id=response_session,
                            corpus=corpus,
                            release_id=active,
                            product=product,
                            intent=intent,
                            status=solution.status,
                            ttl_seconds=settings.feedback_token_ttl_seconds,
                        )
                    else:
                        mark_gap(
                            solution.gap_reason or ("clarification_needed" if solution.status == "clarification" else "insufficient_evidence"),
                            product=product,
                            intent=intent,
                            release_id=active,
                        )
                    if (final_valid and g4 and product) or answer_ref is not None:
                        serving.commit()
                    return result(
                        solution.status,
                        solution.answer,
                        active,
                        solution.citations,
                        claims=solution.claims,
                        clarification=solution.clarification,
                        product_matches=solution.matches,
                        execution_traces=solution.traces,
                        language=language,
                        answer_ref=answer_ref,
                    )
                finally:
                    request.state.model_ms = model.usage.duration_ms
                    request.state.provider_failures = model.usage.calls_failed
                    request.state.provider_retries = model.usage.retries
                    model.log_usage(
                        telemetry=telemetry,
                        corpus=corpus,
                        operation_type="customer_interaction",
                        request_id=request_id,
                    )
            if settings.retrieval_profile == "g2-local":
                with engine.connect() as connection:
                    release, solution = answer_g2(
                        connection, cleaned, body.language, settings, body.intent, body.assessment
                    )
                if not release:
                    mark_gap("release_unavailable")
                    return result(
                        "unavailable", "The selected knowledge release is unavailable.", http_status=503
                    )
                if solution.status in {"clarification", "abstained"}:
                    mark_gap(
                        solution.gap_reason or "insufficient_evidence",
                        intent=body.intent,
                        release_id=release,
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
                if approved and release and citations:
                    serving = fence.acquire()
                    if ready_release(serving, settings) != release:
                        citations = []
                    else:
                        available = frozenset(int(citation.id) for citation in citations)
                        citations = [
                            verified for citation in citations
                            if (verified := verify_excerpt(serving, release, citation, available)) is not None
                        ]
        except RecoveryUnavailable:
            return result("unavailable", "Approved knowledge is unavailable during recovery verification.", http_status=503)
        except ProviderTimeout:
            mark_gap("provider_failure", intent=body.intent)
            return result("unavailable", "The model provider request timed out.", http_status=503)
        except ProviderUnavailable:
            mark_gap("provider_failure", intent=body.intent)
            return result("unavailable", "The selected live configuration is unavailable.", http_status=503)
        except SQLAlchemyError:
            mark_gap("internal_error", intent=body.intent)
            return result("unavailable", "The knowledge store is unavailable.", http_status=503)
        if not release:
            mark_gap("release_unavailable", intent=body.intent)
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
        mark_gap("missing_source", intent=body.intent, release_id=release)
        return result("abstained", message, release)

    @app.post("/api/v1/feedback", status_code=201)
    def submit_feedback(body: FeedbackRequest, request: Request):
        request_id = request.state.request_id
        if not scoped:
            return error_response(
                request_id, 503, "feedback_unavailable", "Feedback is unavailable in this profile."
            )
        try:
            code, code_name, msg = record_feedback(
                engine,
                corpus=corpus,
                session_id=body.session_id,
                answer_ref=body.answer_ref,
                rating=body.rating,
                reason=body.reason,
            )
        except SQLAlchemyError:
            request.state.outcome = "unavailable"
            return error_response(request_id, 503, "unavailable", "Feedback store is unavailable.")
        request.state.outcome = code_name
        if code != 201:
            return error_response(request_id, code, code_name, msg)
        return {"status": "recorded", "request_id": request_id}

    return app
