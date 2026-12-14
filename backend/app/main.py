import json
import logging
from contextlib import asynccontextmanager
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api import MAX_QUERY_LENGTH, Claim, QueryRequest, QueryResponse, Readiness
from app.config import Settings
from app.db import database_engine
from app.g1_query import answer_g1, check_mode, ready_release
from app.g2_query import answer_g2
from app.model_adapters import ProviderUnavailable
from app.retrieval import active_release, retrieve
from app.security import contains_sensitive_data, sanitize

logger = logging.getLogger("uvicorn.error").getChild("compass")
QUERY_PATH = "/api/v1/query"
MAX_BODY_BYTES = 8192


def error_response(request_id: str, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "request_id": request_id}}, status)


class RequestBoundary:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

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
            if path == QUERY_PATH and scope["method"] == "POST":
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

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        engine.dispose()

    app = FastAPI(title="AU Compass", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestBoundary)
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
        response = error_response(
            request.state.request_id, error.status_code, "http_error", "Request unavailable."
        )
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

    @app.post(QUERY_PATH, response_model=QueryResponse)
    def query(body: QueryRequest, request: Request) -> QueryResponse | JSONResponse:
        request_id = request.state.request_id
        cleaned = sanitize(body.query)
        if not cleaned or len(cleaned) > MAX_QUERY_LENGTH:
            return error_response(request_id, 422, "invalid_request", "Send a valid query request.")
        if contains_sensitive_data(cleaned):
            return error_response(
                request_id, 422, "sensitive_input", "Remove sensitive information and try again."
            )

        def result(status, answer, release=None, citations=(), http_status=200, **extensions):
            claims = extensions.pop(
                "claims", [Claim(text=citation.excerpt, citation_ids=[citation.id]) for citation in citations]
            )
            payload = QueryResponse(
                request_id=request_id,
                session_id=body.session_id or uuid4(),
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
