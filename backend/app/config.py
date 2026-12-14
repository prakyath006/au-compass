from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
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
    allow_speech_calls: bool = False
    speech_model: str = ""
    query_requests_per_minute: int = Field(default=60, ge=1, le=300)
    retrieval_k: int = Field(default=8, ge=1, le=30)
    rrf_constant: int = Field(default=60, ge=1, le=1000)
    allow_provider_calls: bool = False
    provider: Literal["openai", "bedrock"] | None = None
    embedding_model: str = ""
    generation_model: str = ""
    cost_input_per_million_usd: Decimal | None = Field(default=None, ge=0)
    cost_output_per_million_usd: Decimal | None = Field(default=None, ge=0)
    cost_embedding_per_million_usd: Decimal | None = Field(default=None, ge=0)
    embedding_dimensions: int = 0
    provider_timeout: float = 10
    provider_retries: int = 1
    embedding_batch_size: int = 8
    max_output_tokens: int = 256
    openai_api_key: SecretStr | None = None
    aws_region: str = ""
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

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
