from decimal import Decimal
from ipaddress import ip_network
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="COMPASS_", env_file=("../.env", ".env"), extra="ignore", hide_input_in_errors=True
    )

    database_url: SecretStr
    provider_mode: Literal["fixture", "live", "deterministic-only"]
    retrieval_profile: Literal[
        "g0", "g1-local", "g1-approved", "g2-local", "g3-local", "g4-local", "g4-approved"
    ] = "g0"
    admin_token: SecretStr | None = None
    admin_role_tokens: dict[str, SecretStr] = Field(default_factory=dict)
    recovery_store: Path | None = None
    offline_data_dir: Path | None = None
    offline_inference_release: str | None = Field(default=None, pattern=r"^approved-[0-9a-f]{64}$")
    allow_live_crawl: bool = False
    allow_speech_calls: bool = False
    speech_model: str = ""
    query_requests_per_minute: int = Field(default=60, ge=1, le=300)
    max_in_flight_requests: int = Field(default=32, ge=1, le=200)
    max_queued_requests: int = Field(default=96, ge=0, le=500)
    admission_wait_seconds: float = Field(default=4.0, ge=0.05, le=30.0)
    db_pool_size: int = Field(default=12, ge=1, le=64)
    db_max_overflow: int = Field(default=4, ge=0, le=32)
    db_pool_timeout: float = Field(default=3.0, ge=0.1, le=30.0)
    db_statement_timeout_ms: int = Field(default=3000, ge=250, le=30000)
    trusted_proxy_cidrs: list[str] = Field(default_factory=list)
    simulated_test_provider: bool = False
    simulated_provider_latency_ms: int = Field(default=0, ge=0, le=15000)
    simulated_provider_fail_every: int = Field(default=0, ge=0, le=1000)
    simulated_provider_timeout: bool = False
    telemetry_flush_seconds: float = Field(default=2.0, ge=0.2, le=60.0)
    worker_heartbeat_max_age_seconds: int = Field(default=120, ge=10, le=86400)
    refresh_max_age_seconds: int = Field(default=86400, ge=60, le=604800)
    alert_error_rate_threshold: float = Field(default=0.05, ge=0.0, le=1.0)
    model_spend_limit_usd: Decimal | None = Field(default=None, ge=0)
    gap_privacy_min_count: int = Field(default=3, ge=1, le=50)
    feedback_token_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    retrieval_k: int = Field(default=8, ge=1, le=30)
    rrf_constant: int = Field(default=60, ge=1, le=1000)
    allow_provider_calls: bool = False
    provider: Literal["openai", "bedrock"] | None = None
    embedding_model: str = ""
    generation_model: str = ""
    cost_input_per_million_usd: Decimal | None = Field(default=None, ge=0)
    cost_output_per_million_usd: Decimal | None = Field(default=None, ge=0)
    cost_embedding_per_million_usd: Decimal | None = Field(default=None, ge=0)
    cost_speech_per_minute_usd: Decimal | None = Field(default=None, ge=0)
    embedding_dimensions: int = 0
    provider_timeout: float = 10
    provider_retries: int = 1
    embedding_batch_size: int = 8
    max_output_tokens: int = 512
    max_provider_attempts_per_request: int = Field(default=4, ge=1, le=10)
    max_audio_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    enable_grounded_generation: bool = True
    enable_query_normalization: bool = False
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = None
    request_deadline_seconds: float = Field(default=12.0, ge=1.0, le=60.0)
    planner_deadline_reserve_seconds: float = Field(default=2.0, ge=0.0, le=15.0)
    openai_api_key: SecretStr | None = None
    aws_region: str = ""
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    @model_validator(mode="after")
    def verify_offline_profile(self):
        if self.offline_inference_release is not None:
            if (
                self.offline_data_dir is None or self.retrieval_profile != "g4-approved"
                or self.provider_mode != "live" or self.provider != "openai" or not self.allow_provider_calls
                or self.allow_live_crawl or self.allow_speech_calls or self.simulated_test_provider
                or self.provider_retries != 0 or self.model_spend_limit_usd is None
                or self.model_spend_limit_usd <= 0
            ):
                raise ValueError("Snapshot inference requires an approved release pin, bounded live provider and no other external adapters")
            return self
        if self.offline_data_dir is not None and (
            self.retrieval_profile != "g4-approved" or self.provider_mode != "deterministic-only"
            or self.allow_live_crawl or self.allow_provider_calls or self.allow_speech_calls
            or self.simulated_test_provider
        ):
            raise ValueError("Offline data requires g4-approved deterministic-only with all external calls disabled")
        return self

    @field_validator("database_url")
    @classmethod
    def require_postgresql(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
        except (ArgumentError, ValueError):
            raise ValueError("A valid PostgreSQL connection URL is required") from None
        if url.drivername != "postgresql+psycopg" or not url.database or not url.host:
            raise ValueError("Use postgresql+psycopg with an explicit host and database")
        return value

    @field_validator("trusted_proxy_cidrs")
    @classmethod
    def validate_trusted_proxies(cls, cidrs: list[str]) -> list[str]:
        for cidr in cidrs:
            try:
                ip_network(cidr, strict=False)
            except ValueError:
                raise ValueError("Use valid IP addresses or CIDR ranges for trusted_proxy_cidrs") from None
        return cidrs

    @field_validator("cors_origins")
    @classmethod
    def restrict_development_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme != "http"
                or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                or origin != f"http://{parsed.netloc}"
                or parsed.username is not None
                or parsed.port is None
            ):
                raise ValueError("Use explicit HTTP loopback origins with ports")
        return origins
