import psycopg
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, Engine, make_url

from app.config import Settings


def _connect(settings: Settings):
    try:
        return _driver_connect(settings)
    except psycopg.OperationalError as failure:
        state = failure.sqlstate
        message = str(failure).lower()
        if state == "28P01" or "authentication failed" in message:
            reason = "authentication failed"
        elif "refused" in message:
            reason = "connection refused"
        elif "timeout" in message or "timed out" in message:
            reason = "connection timed out"
        else:
            reason = "database connection failed"
        del message
    # Raise after leaving the handler so the driver traceback and connection parameters are discarded.
    raise psycopg.OperationalError(f"PostgreSQL {reason}" + (f" (SQLSTATE {state})" if state else ""))


def _driver_connect(settings: Settings):
    url = make_url(settings.database_url.get_secret_value())
    params = dict(url.query)
    params.update(url.translate_connect_args(database="dbname", username="user"))
    params.update(
        connect_timeout=3,
        options=f"-c statement_timeout={settings.db_statement_timeout_ms} -c timezone=UTC",
    )
    return psycopg.connect(**params)


def database_engine(
    settings: Settings,
    *,
    pool_size: int | None = None,
    max_overflow: int | None = None,
    pool_timeout: float | None = None,
) -> Engine:
    url = make_url(settings.database_url.get_secret_value())
    identity = URL.create(
        url.drivername, username=url.username, host=url.host, port=url.port, database=url.database
    )
    return create_engine(
        identity,
        creator=lambda: _connect(settings),
        pool_pre_ping=True,
        pool_size=settings.db_pool_size if pool_size is None else pool_size,
        max_overflow=settings.db_max_overflow if max_overflow is None else max_overflow,
        pool_timeout=settings.db_pool_timeout if pool_timeout is None else pool_timeout,
        pool_recycle=1800,
        hide_parameters=True,
    )
