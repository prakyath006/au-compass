import asyncio
import inspect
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
    answer_direct_fact,
    answer_exact_faq,
    abstain,
    answer_g2,
    clarify,
    conversational_answer,
    execute_structured_plan,
    finalize_textual,
    join_verified_answers,
    permission_subject,
    prepare_textual,
    render_social_prefix,
)
from app.gaps import classify_gap, issue_feedback_token, record_feedback
from app.grounded import (
    GroundedSelection,
    NormalizedQuery,
    assemble_grounded,
    evidence_shortlist,
    explicit_followup,
    personal_assessment,
    refusal_reason,
    refusal_text,
    uncertain_product_type,
    unindexed_branded_product,
    validate_normalized_query,
)
from app.knowledge import blocked_evidence, verify_excerpt
from app.model_adapters import (
    ModelAdapter,
    ProviderTimeout,
    ProviderUnavailable,
    RequestDeadline,
    SimulatedTestProvider,
    prewarm_sdk,
)
from app.observability import TelemetryCollector
from app.operations import operations_router, voice_router
from app.planner import (
    direct_fact_kind,
    direct_fee_kinds,
    RawModelPlan,
    default_followups,
    load_release_products,
    plan_deterministic,
    resolve_products,
    should_use_model_planner,
    validate_model_plan,
    verify_generated_explanation,
)
from app.published_deposits import answer_published_deposit
from app.recovery import SAFETY_LOCK, RecoveryStore, RecoveryUnavailable, require_ready
from app.retrieval import active_release, retrieve
from app.search import search, unmapped_unicode_terms
from app.security import contains_sensitive_data, sanitize

logger = logging.getLogger("uvicorn.error").getChild("compass")
QUERY_PATH = "/api/v1/query"
MAX_BODY_BYTES = 8192


def error_response(request_id: str, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "request_id": request_id}}, status)


def _supports_kwarg(fn, name: str) -> bool:
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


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
                    queue_started = perf_counter()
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
                        state["admission_wait_ms"] = (perf_counter() - queue_started) * 1000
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
                    admission_wait_ms=round(float(state.get("admission_wait_ms") or 0.0), 2),
                    answer_path=state.get("answer_path"),
                    gap_reason=state.get("gap_reason"),
                    rendering_mode=state.get("rendering_mode"),
                    shortlist_ids=state.get("shortlist_ids"),
                    semantic_top_ids=state.get("semantic_top_ids"),
                    retrieval_ms=round(retrieval_ms, 2),
                    rule_ms=round(rule_ms, 2),
                    model_ms=round(model_ms, 2),
                    db_phase1_ms=round(float(state.get("db_phase1_ms") or 0.0), 2),
                    plan_ms=round(float(state.get("plan_ms") or 0.0), 2),
                    db_phase3_ms=round(float(state.get("db_phase3_ms") or 0.0), 2),
                    final_verify_ms=round(float(state.get("final_verify_ms") or 0.0), 2),
                    sdk_init_ms=round(float(state.get("sdk_init_ms") or 0.0), 2),
                    skipped_selection=bool(state.get("skipped_selection") or False),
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
        async def transcribe(self, audio: bytes, *, media_type: str, request_id: str | None = None) -> str:
            model = ModelAdapter(settings, engine=engine, corpus=corpus)
            try:
                return await model.transcribe(audio, media_type=media_type)
            finally:
                model.log_usage(telemetry=telemetry, corpus=corpus, operation_type="voice_transcription",
                                request_id=request_id)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        limiter = to_thread.current_default_thread_limiter()
        limiter.total_tokens = max(40, settings.max_in_flight_requests + 16)
        await to_thread.run_sync(prewarm_sdk, settings)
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
        voice_router(
            Speech() if settings.allow_speech_calls and (settings.provider_mode == "live" or corpus == "approved") else None,
            max_audio_seconds=settings.max_audio_seconds,
        )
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
                    require_ready(self.connection, record, offline=settings.offline_data_dir is not None)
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
        verified_ids: set[str] = set()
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
            verified_ids.add(citation.id)
        for claim in getattr(solution, "claims", ()):
            if any(cid not in verified_ids for cid in claim.citation_ids):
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
            request.state.gap_reason = code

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
                deadline = RequestDeadline(settings.request_deadline_seconds, started=request.state.started)
                use_external = (
                    settings.provider_mode == "live"
                    or (settings.simulated_test_provider and settings.provider_mode == "fixture" and corpus == "local")
                )

                # Phase 1: fast release + session + product resolution (short read; release before model I/O).
                db1_t0 = perf_counter()
                phase1 = fence.acquire(lock_shared=True)
                active = ready_release(phase1, settings)
                if not active:
                    mark_gap("release_unavailable")
                    return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                sess_state = sessions.get_state(body.session_id, current_release=active, connection=phase1)
                response_session = sess_state.session_id
                release_products = load_release_products(phase1, active)
                suspended = _suspended_products(phase1, active)
                resolution = resolve_products(cleaned, release_products, suspended_products=suspended)
                plan_t0 = perf_counter()
                plan = plan_deterministic(
                    cleaned,
                    body.language,
                    resolution,
                    sess_state,
                    body.assessment,
                    explicit_intent=body.intent,
                )
                request.state.plan_ms = round((perf_counter() - plan_t0) * 1000, 2)
                offline_approved = g4 and approved and settings.offline_data_dir is not None
                if g4:
                    refusal = refusal_reason(cleaned)
                    if refusal or (approved and plan.policy_blocked):
                        mark_gap("policy_refusal", intent=plan.intent, release_id=active)
                        return result("abstained", refusal_text(refusal or "source", plan.language),
                                      active, language=plan.language)
                    if approved and unindexed_branded_product(cleaned, release_products + suspended):
                        mark_gap("missing_source", intent=plan.intent, release_id=active)
                        return result("abstained", abstain("missing_source", language=plan.language).answer,
                                      active, language=plan.language)
                recover_information = bool(
                    g4 and approved and use_external
                    and plan.intent in {"information", "out_of_scope", "comparison", "eligibility", "clarification"}
                )
                direct_answer = None
                direct_path = "verified_structured_fact"
                if g4 and not settings.simulated_test_provider:
                    fee_kinds = direct_fee_kinds(cleaned, plan, resolution)
                    if fee_kinds and plan.products[0] not in suspended:
                        fees = [answer_direct_fact(phase1, active, plan.products[0], fee, plan.language)
                                for fee in fee_kinds]
                        if all(fee is not None for fee in fees):
                            direct_answer = join_verified_answers(fees, plan.language)
                    kind = direct_fact_kind(cleaned, plan, resolution)
                    if direct_answer is None and kind and plan.products[0] not in suspended:
                        direct_answer = answer_direct_fact(phase1, active, plan.products[0], kind, plan.language, plan.operands)
                    if (direct_answer is None and offline_approved and plan.intent == "information"
                            and not plan.policy_blocked):
                        direct_answer = answer_exact_faq(phase1, active, cleaned, plan.products)
                        direct_path = "local_retrieval"
                    if direct_answer is None and settings.offline_data_dir is not None:
                        prior_renewal = (
                            sess_state.last_attribute == "renewal" and
                            re.search(r"\b(?:lien|maturity|instructions)\b", cleaned, re.I) is not None
                        )
                        direct_answer = answer_published_deposit(
                            phase1, active, cleaned, plan, follows_renewal=prior_renewal
                        )
                        if direct_answer is not None:
                            direct_path = "local_retrieval"
                if use_external and direct_answer is None:
                    fence.release()
                request.state.db_phase1_ms = round((perf_counter() - db1_t0) * 1000, 2)

                model = None
                try:
                    # Unified bounded LLM planner when deterministic interpretation leaves open NLP work.
                    if (direct_answer is None and use_external and not recover_information
                            and should_use_model_planner(plan, cleaned, use_external)):
                        model = (
                            SimulatedTestProvider(settings)
                            if settings.simulated_test_provider
                            else ModelAdapter(
                                settings,
                                engine=engine,
                                corpus=corpus,
                                max_attempts=settings.max_provider_attempts_per_request,
                            )
                        )
                        request.state.sdk_init_ms = getattr(model, "sdk_init_ms", 0.0)
                        plan_budget = deadline.budget_for(
                            reserve_downstream=settings.planner_deadline_reserve_seconds, min_stage=0.8
                        )
                        if plan_budget is None:
                            raise ProviderTimeout("request deadline exhausted before query planning")
                        pt0 = perf_counter()
                        raw_plan = model.plan_query(
                            cleaned,
                            plan.language,
                            candidate_products=release_products,
                            prior_products=sess_state.products,
                            prior_attribute=sess_state.last_attribute,
                            schema=RawModelPlan.model_json_schema(),
                            timeout_override=plan_budget,
                        )
                        plan = validate_model_plan(raw_plan, cleaned, release_products, plan, body.assessment)
                        request.state.plan_ms = round((perf_counter() - pt0) * 1000, 2)
                        if plan.source == "rejected_model":
                            mark_gap(
                                "interpretation_rejected",
                                product=plan.products[0] if len(plan.products) == 1 else None,
                                intent=plan.intent,
                                release_id=active,
                            )
                            return result(
                                "abstained",
                                abstain("interpretation_rejected", language=plan.language).answer,
                                active,
                                language=plan.language,
                            )

                    # Check quarantine/suspended products across both directly resolved and planned products.
                    if any(p in suspended for p in plan.products) or _is_product_suspended(
                        suspended, sess_state.product, plan.products[0] if len(plan.products) == 1 else "", cleaned
                    ):
                        gap_prod = next((p for p in plan.products if p in suspended), None) or sess_state.product
                        mark_gap("suspended_product", product=gap_prod, intent=body.intent, release_id=active)
                        return result(
                            "abstained",
                            {
                                "en": "Information about this product is temporarily unavailable while a source change is reviewed.",
                                "hi": "स्रोत परिवर्तन की समीक्षा के दौरान इस उत्पाद की जानकारी अस्थायी रूप से अनुपलब्ध है।",
                                "hinglish": "Source change review hone tak is product ki jaankari temporarily unavailable hai.",
                            }.get(
                                plan.language,
                                "Information about this product is temporarily unavailable while a source change is reviewed.",
                            ),
                            active,
                            language=plan.language,
                        )

                    # Conversational greetings / gratitude / capabilities: respond naturally without gap logging.
                    if plan.intent in {"greeting", "gratitude", "capabilities"}:
                        conv = conversational_answer(plan.intent, plan.language, query=cleaned)
                        followups = default_followups(plan, conv, release_products)
                        return result(
                            conv.status,
                            conv.answer,
                            active,
                            language=plan.language,
                            suggested_followups=followups,
                        )

                    # Explicit unknown product: abstain cleanly with zero unrelated evidence.
                    if plan.unknown_product_mention and direct_answer is None and not recover_information:
                        mark_gap(
                            "missing_source",
                            product=plan.unknown_product_mention,
                            intent=plan.intent,
                            release_id=active,
                        )
                        msg = abstain("missing_source", language=plan.language).answer
                        return result("abstained", msg, active, language=plan.language)

                    # Ambiguous alias / ambiguous multi-product reference: clarify candidates safely.
                    if plan.intent == "clarification" or plan.ambiguous_candidates:
                        cand_list = ", ".join(name.title() for name in plan.ambiguous_candidates)
                        clarification_q = (
                            {
                                "en": f"Did you mean one of these indexed products: {cand_list}?",
                                "hi": f"क्या आपका आशय इनमें से किसी उत्पाद से है: {cand_list}?",
                                "hinglish": f"Kya aap in products mein se kisi ek ki baat kar rahe hain: {cand_list}?",
                            }.get(plan.language, f"Did you mean one of these indexed products: {cand_list}?")
                            if cand_list
                            else {
                                "en": "Which indexed product are you asking about?",
                                "hi": "आप किस अनुक्रमित उत्पाद के बारे में पूछ रहे हैं?",
                                "hinglish": "Aap kis indexed product ke baare mein poochh rahe hain?",
                            }.get(plan.language, "Which indexed product are you asking about?")
                        )
                        mark_gap("ambiguous_product", intent=body.intent, release_id=active)
                        return result(
                            "clarification",
                            clarify(clarification_q, language=plan.language).answer,
                            active,
                            language=plan.language,
                            clarification=clarification_q,
                            suggested_followups=default_followups(plan, None, release_products),
                        )

                    # Policy refusal or unsupported domain.
                    if plan.policy_blocked or (
                        plan.intent == "out_of_scope" and not recover_information
                        and (direct_answer is None or direct_answer.status != "answered")
                    ):
                        gap_code = "policy_refusal" if plan.policy_blocked else "unsupported_banking_domain"
                        mark_gap(
                            gap_code,
                            product=plan.products[0] if len(plan.products) == 1 else None,
                            intent=body.intent,
                            release_id=active,
                        )
                        return result(
                            "abstained",
                            abstain(gap_code, language=plan.language).answer,
                            active,
                            language=plan.language,
                        )

                    # Missing product for bare contextual follow-up ("apply jointly", "what is its balance").
                    if not plan.products and plan.intent in {"fee", "eligibility"} and not recover_information:
                        mark_gap("ambiguous_product", intent=plan.intent, release_id=active)
                        q_msg = {
                            "en": "Which indexed product should I assess?",
                            "hi": "मुझे किस अनुक्रमित उत्पाद की जांच करनी चाहिए?",
                            "hinglish": "Mujhe kis indexed product ki jaanch karni chahiye?",
                        }.get(plan.language, "Which indexed product should I assess?")
                        return result(
                            "clarification",
                            clarify(q_msg, language=plan.language).answer,
                            active,
                            language=plan.language,
                            clarification=q_msg,
                        )

                    final_valid = True
                    explicit_products = plan.products if plan.products else None
                    if (recover_information and direct_answer is None and plan.products
                            and plan.intent in {"comparison", "eligibility"}):
                        phase1 = fence.acquire(lock_shared=True)
                        probe_release = ready_release(phase1, settings)
                        if not probe_release:
                            mark_gap("release_unavailable")
                            return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                        if probe_release != active:
                            mark_gap("release_changed", intent=plan.intent, release_id=probe_release)
                            return result("abstained", abstain("release_changed", language=plan.language).answer,
                                          probe_release, language=plan.language)
                        typed = execute_structured_plan(phase1, active, plan, explicit_intent=body.intent)
                        if typed.status != "abstained" and (plan.intent != "eligibility" or typed.traces or typed.claims):
                            direct_answer, direct_path = typed, "structured_plan"
                        else:
                            fence.release()
                    # Unified retrieval / rule execution across ALL languages (no bypass on translation!).
                    if direct_answer is not None:
                        serving = phase1
                        solution = direct_answer
                        request.state.answer_path = direct_path
                        request.state.rule_ms = solution.rule_ms or 0.0
                    elif recover_information:
                        # P4: Direct deterministic clarification for unambiguous multi-type product uncertainty.
                        if not explicit_products and uncertain_product_type(cleaned):
                            request.state.answer_path = "deterministic_clarification"
                            mark_gap("ambiguous_product", intent=plan.intent, release_id=active)
                            clarify_msg = {
                                "en": "Is this a fixed deposit, recurring deposit, or savings account?",
                                "hi": "क्या यह सावधि जमा, आवर्ती जमा या बचत खाता है?",
                                "hinglish": "Ye FD, RD ya savings account hai?",
                            }.get(plan.language, "Is this a fixed deposit, recurring deposit, or savings account?")
                            return result(
                                "clarification",
                                clarify_msg,
                                active,
                                language=plan.language,
                                clarification=clarify_msg,
                            )
                        request.state.answer_path = "grounded_information"
                        model = ModelAdapter(settings, engine=engine, corpus=corpus,
                                             max_attempts=settings.max_provider_attempts_per_request)
                        search_question = cleaned
                        prior_scope = sess_state.products if not plan.products and explicit_followup(cleaned) else []
                        context_scope = plan.products if plan.uses_session_context else prior_scope
                        if context_scope:
                            search_question = f"{' '.join(context_scope)} {cleaned}"
                        embedding_question = search_question
                        # Optional P5 (disabled by default): bounded retrieval-only cross-lingual normalization.
                        if settings.enable_query_normalization and plan.language != "en":
                            norm_budget = deadline.budget_for(reserve_downstream=2.0, min_stage=0.8)
                            if norm_budget is not None:
                                try:
                                    raw_norm = model.normalize_query(
                                        cleaned, plan.language,
                                        schema=NormalizedQuery.model_json_schema(),
                                        timeout_override=norm_budget,
                                    )
                                    norm_q = validate_normalized_query(raw_norm, cleaned)
                                    if norm_q:
                                        embedding_question = f"{search_question} {norm_q}"
                                except (ProviderUnavailable, ProviderTimeout):
                                    pass
                        embed_budget = deadline.budget_for(reserve_downstream=1.0, min_stage=0.5)
                        embedding = None
                        if embed_budget is not None:
                            try:
                                embedding = model.embed([embedding_question], timeout_override=embed_budget)[0]
                            except (ProviderUnavailable, ProviderTimeout):
                                request.state.skipped_selection = True
                        serving = fence.acquire(lock_shared=True)
                        current_active = ready_release(serving, settings)
                        if not current_active:
                            mark_gap("release_unavailable")
                            return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                        if current_active != active:
                            mark_gap("release_changed", intent=plan.intent, release_id=current_active)
                            return result("abstained", abstain("release_changed", language=plan.language).answer,
                                          current_active, language=plan.language)
                        retrieve_started = perf_counter()
                        resolved_exact = bool(resolution.resolution_notes) and all(
                            note in {"exact", "alias"} for note in resolution.resolution_notes
                        )
                        scope = explicit_products if (resolved_exact or plan.uses_session_context) else prior_scope
                        search_options = {
                            "limit": settings.retrieval_k,
                            "constant": settings.rrf_constant,
                            "semantic": (model, embedding) if embedding is not None else None,
                            "prefer_semantic": True,
                        }
                        candidates = [
                            candidate
                            for product_scope in ([[product] for product in scope] if scope else [None])
                            for candidate in search(serving, active, search_question,
                                                    explicit_products=product_scope, **search_options)
                        ]
                        requested_scope = scope or []
                        offered = evidence_shortlist(serving, active, candidates, cleaned, requested_scope)
                        request.state.semantic_top_ids = [
                            c.citation.id
                            for c in sorted((x for x in candidates if x.semantic_rank is not None),
                                            key=lambda x: x.semantic_rank)[:5]  # type: ignore[arg-type]
                        ]
                        request.state.shortlist_ids = [c.citation.id for c in offered]
                        request.state.retrieval_ms = (perf_counter() - retrieve_started) * 1000
                        solution = abstain("insufficient_evidence" if candidates else "missing_source", language=plan.language)
                        decision_budget = deadline.budget_for(reserve_downstream=0.25, min_stage=1.0)
                        if offered and decision_budget is not None:
                            fence.release()
                            try:
                                requires_conditions = plan.intent == "eligibility" or personal_assessment(cleaned)
                                raw = model.ground_information(
                                    cleaned, plan.language,
                                    [{"id": item.citation.id, "product": item.product, "excerpt": item.citation.excerpt}
                                     for item in offered],
                                    schema=GroundedSelection.model_json_schema(),
                                    clarification_only=requires_conditions,
                                    timeout_override=decision_budget,
                                )
                            except (ProviderUnavailable, ProviderTimeout):
                                raw = None
                                request.state.skipped_selection = True
                            serving = fence.acquire(lock_shared=True)
                            current_active = ready_release(serving, settings)
                            if not current_active:
                                mark_gap("release_unavailable")
                                return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                            if current_active != active or any(p in _suspended_products(serving, active) for p in plan.products):
                                mark_gap("release_changed", intent=plan.intent, release_id=current_active)
                                return result("abstained", abstain("release_changed", language=plan.language).answer,
                                              current_active, language=plan.language)
                            if raw:
                                solution = assemble_grounded(
                                    serving, active, raw, offered, plan.language,
                                    clarification_only=requires_conditions,
                                    ambiguous_product=bool(plan.ambiguous_candidates or plan.intent == "clarification"
                                                           or uncertain_product_type(cleaned)),
                                    products=tuple(requested_scope),
                                    comparison=plan.intent == "comparison",
                                    question=cleaned,
                                )
                                request.state.rendering_mode = solution.rendering_mode
                                if solution.status == "answered" and not plan.products:
                                    cited_ids = {citation.id for citation in solution.citations}
                                    matched = {item.product for item in offered if item.citation.id in cited_ids and item.product}
                                    if len(matched) == 1:
                                        plan = plan.model_copy(update={"products": list(matched)})
                    elif not use_external:
                        serving = phase1
                        request.state.answer_path = "local_retrieval" if plan.intent == "information" else "structured_plan"
                        if plan.intent == "information":
                            if approved and plan.language != "en" and unmapped_unicode_terms(cleaned):
                                solution = abstain("insufficient_evidence", language=plan.language)
                            else:
                                _, solution = answer_g2(
                                    serving,
                                    plan.english_query,
                                    "en",
                                    settings,
                                    body.intent,
                                    plan.operands,
                                    corpus=corpus,
                                    explicit_products=explicit_products,
                                )
                                if solution.status == "abstained" and plan.language != "en":
                                    solution = abstain(solution.gap_reason, language=plan.language)
                        else:
                            solution = execute_structured_plan(
                                serving, active, plan, explicit_intent=body.intent
                            )
                        request.state.retrieval_ms = solution.retrieved_ms or 0.0
                        request.state.rule_ms = solution.rule_ms or 0.0
                    else:
                        if model is None and (plan.intent == "information" or settings.simulated_test_provider):
                            model = (
                                SimulatedTestProvider(settings)
                                if settings.simulated_test_provider
                                else ModelAdapter(
                                    settings,
                                    engine=engine,
                                    corpus=corpus,
                                    max_attempts=settings.max_provider_attempts_per_request,
                                )
                            )
                            request.state.sdk_init_ms = getattr(model, "sdk_init_ms", 0.0)
                        if plan.intent == "information":
                            request.state.answer_path = "hybrid_retrieval"
                            lowered_q = plan.english_query.lower()
                            permission = permission_subject(lowered_q)
                            search_question = (
                                permission[0] + " " + " ".join(sorted(permission[1]))
                                if permission and permission[1]
                                else lowered_q
                            )
                            embedding = None
                            if not settings.simulated_test_provider:
                                embed_budget = deadline.budget_for(reserve_downstream=0.4, min_stage=0.5)
                                if embed_budget is None:
                                    raise ProviderTimeout("request deadline exhausted before embedding")
                                embedding = model.embed([search_question], timeout_override=embed_budget)[0]

                            db3_t0 = perf_counter()
                            phase3 = fence.acquire(lock_shared=False)
                            phase3_active = ready_release(phase3, settings)
                            if not phase3_active:
                                mark_gap("release_unavailable")
                                return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                            if phase3_active != active:
                                mark_gap("release_changed", product=plan.products[0] if len(plan.products) == 1 else None, intent=plan.intent, release_id=phase3_active)
                                return result("abstained", abstain(language=plan.language).answer, phase3_active, language=plan.language)
                            _, perm, cands, excerpts, avail, r_ms = prepare_textual(
                                phase3,
                                active,
                                lowered_q,
                                settings.retrieval_k,
                                settings.rrf_constant,
                                semantic=(model, embedding) if embedding is not None else None,
                                explicit_products=explicit_products,
                            )
                            fence.release()
                            request.state.db_phase3_ms = round((perf_counter() - db3_t0) * 1000, 2)

                            if excerpts:
                                sel_budget = deadline.budget_for(reserve_downstream=0.25, min_stage=1.0)
                                if sel_budget is not None:
                                    ex_payload = [{"id": c.id, "excerpt": c.excerpt} for c in excerpts]
                                    try:
                                        if _supports_kwarg(model.select_evidence, "timeout_override"):
                                            chosen = model.select_evidence(
                                                lowered_q, ex_payload, timeout_override=sel_budget
                                            )
                                        else:
                                            chosen = model.select_evidence(lowered_q, ex_payload)
                                    except (ProviderUnavailable, ProviderTimeout):
                                        request.state.skipped_selection = True
                                    else:
                                        excerpts = [c for c in excerpts if c.id in chosen]
                                else:
                                    # Budget near limit: skip optional selector; retain only deterministic safe_evidence verified below.
                                    request.state.skipped_selection = True

                            fv_t0 = perf_counter()
                            serving = fence.acquire(lock_shared=True)
                            current_active = ready_release(serving, settings)
                            if not current_active:
                                mark_gap("release_unavailable")
                                return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                            if current_active != active or any(
                                p in _suspended_products(serving, active) for p in plan.products
                            ):
                                mark_gap(
                                    "release_changed" if current_active != active else "suspended_product",
                                    product=plan.products[0] if len(plan.products) == 1 else sess_state.product,
                                    intent=plan.intent,
                                    release_id=current_active,
                                )
                                return result(
                                    "abstained",
                                    "Information about this product is temporarily unavailable while a source change is reviewed.",
                                    current_active,
                                    language=plan.language,
                                )
                            solution = finalize_textual(
                                serving, active, perm, cands, excerpts, avail, r_ms, language=plan.language
                            )
                            request.state.retrieval_ms = solution.retrieved_ms or 0.0
                            request.state.final_verify_ms = round((perf_counter() - fv_t0) * 1000, 2)
                        else:
                            request.state.answer_path = "structured_plan"
                            if settings.simulated_test_provider and model.usage.requests == 0:
                                sim_budget = deadline.budget_for(reserve_downstream=0.1, min_stage=0.1)
                                if sim_budget is None:
                                    raise ProviderTimeout("request deadline exhausted")
                                model.interpret(cleaned, plan.language, timeout_override=sim_budget)
                            fv_t0 = perf_counter()
                            serving = fence.acquire(lock_shared=True)
                            current_active = ready_release(serving, settings)
                            if not current_active:
                                mark_gap("release_unavailable")
                                return result("unavailable", "The knowledge release is unavailable.", http_status=503)
                            if current_active != active or any(
                                p in _suspended_products(serving, active) for p in plan.products
                            ):
                                mark_gap(
                                    "release_changed" if current_active != active else "suspended_product",
                                    product=plan.products[0] if len(plan.products) == 1 else sess_state.product,
                                    intent=plan.intent,
                                    release_id=current_active,
                                )
                                return result(
                                    "abstained",
                                    "Information about this product is temporarily unavailable while a source change is reviewed.",
                                    current_active,
                                    language=plan.language,
                                )
                            solution = execute_structured_plan(serving, active, plan, explicit_intent=body.intent)
                            request.state.retrieval_ms = solution.retrieved_ms or 0.0
                            request.state.rule_ms = solution.rule_ms or 0.0
                            request.state.final_verify_ms = round((perf_counter() - fv_t0) * 1000, 2)

                    if plan.social_prefix and solution.status == "answered" and solution.citations:
                        prefix_str = render_social_prefix(plan.social_prefix, plan.language)
                        if prefix_str and not solution.answer.startswith(prefix_str):
                            if solution.claims and solution.rendering_mode != "language_fallback":
                                solution.claims[0] = Claim(
                                    text=prefix_str + solution.claims[0].text,
                                    citation_ids=solution.claims[0].citation_ids,
                                    kind=solution.claims[0].kind,
                                )
                                solution.answer = "\n".join(c.text for c in solution.claims)
                            else:
                                solution.answer = prefix_str + solution.answer

                    if g4 and solution.status in {"answered", "partial"}:
                        verify_started = perf_counter()
                        if not use_external and direct_answer is None:
                            serving.rollback()
                        if not _verify_final_citations(serving, active, solution):
                            solution = abstain("citation_verification_failed", language=plan.language)
                            final_valid = False
                        request.state.final_verify_ms = getattr(request.state, "final_verify_ms", 0.0) + (
                            perf_counter() - verify_started
                        ) * 1000

                    remembered_products = (
                        [m.product for m in solution.matches]
                        if solution.matches and plan.intent == "comparison"
                        else (list(plan.products) if len(plan.products) <= 1 else [])
                    )
                    single_product = remembered_products[0] if len(remembered_products) == 1 else ""
                    last_attr = (
                        "renewal" if "renewal" in plan.attributes
                        else (plan.attributes[0] if len(plan.attributes) == 1 else sess_state.last_attribute)
                    )
                    if final_valid and (remembered_products or last_attr):
                        sessions.remember_state(
                            response_session,
                            single_product,
                            remembered_products,
                            BankingScope(
                                branch=plan.operands.branch,
                                channel=plan.operands.channel,
                                customer_category=plan.operands.customer_category,
                            ),
                            release_id=active,
                            last_attribute=last_attr,
                            last_intent=plan.intent,
                            connection=serving,
                        )
                    gap_product = single_product or (
                        plan.products[0] if len(plan.products) == 1 else sess_state.product
                    )
                    answer_ref = None
                    if solution.status in {"answered", "partial"}:
                        answer_ref = issue_feedback_token(
                            serving,
                            session_id=response_session,
                            corpus=corpus,
                            release_id=active,
                            product=gap_product,
                            intent=plan.intent,
                            status=solution.status,
                            ttl_seconds=settings.feedback_token_ttl_seconds,
                        )
                    else:
                        mark_gap(
                            solution.gap_reason
                            or ("clarification_needed" if solution.status == "clarification" else "insufficient_evidence"),
                            product=gap_product,
                            intent=plan.intent,
                            release_id=active,
                        )
                    if (final_valid and g4 and (remembered_products or last_attr)) or answer_ref is not None:
                        serving.commit()

                    followups = default_followups(plan, solution, release_products)
                    if (
                        settings.provider_mode == "live"
                        and settings.enable_grounded_generation
                        and request.state.answer_path == "hybrid_retrieval"
                        and solution.status in {"answered", "partial", "clarification"}
                        and solution.citations
                        and model is not None
                        and model.usage.requests < settings.max_provider_attempts_per_request
                    ):
                        # Release DB connection & shared lock cleanly before external generation call.
                        fence.release()
                        explain_budget = deadline.budget_for(reserve_downstream=0.15, min_stage=1.2)
                        if explain_budget is not None:
                            try:
                                raw_exp = model.explain_answer(
                                    question=cleaned,
                                    verified_claims=[
                                        {"text": c.text, "citation_ids": c.citation_ids}
                                        for c in solution.claims
                                    ],
                                    timeout_override=explain_budget,
                                )
                                verified = verify_generated_explanation(
                                    raw_exp,
                                    user_query=cleaned,
                                    release_products=release_products,
                                    solution=solution,
                                )
                                if verified is not None:
                                    ordered_claims, _ = verified
                                    # Keep the deterministic answer text, including scope and qualifications.
                                    solution.claims = ordered_claims
                            except (ProviderUnavailable, ProviderTimeout):
                                # Preserve verified deterministic answer cleanly on optional explanation timeout/budget limit.
                                pass
                            serving = fence.acquire(lock_shared=True)
                            current_active = ready_release(serving, settings)
                            if current_active != active or not _verify_final_citations(serving, active, solution):
                                mark_gap("release_changed" if current_active != active else "citation_verification_failed",
                                         intent=plan.intent, release_id=current_active)
                                return result("abstained", abstain().answer, current_active, language=plan.language)

                    return result(
                        solution.status,
                        solution.answer,
                        active,
                        solution.citations,
                        claims=solution.claims,
                        clarification=solution.clarification,
                        product_matches=solution.matches,
                        execution_traces=solution.traces,
                        language=plan.language,
                        answer_ref=answer_ref,
                        suggested_followups=followups,
                    )
                finally:
                    if model is not None:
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
