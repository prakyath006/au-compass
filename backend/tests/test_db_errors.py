import traceback

import psycopg
import pytest
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.db import database_engine


def test_connection_failure_discards_driver_secrets_and_keeps_safe_reason(monkeypatch):
    def fail(**params):
        raise psycopg.OperationalError("connection refused with password " + params["password"])

    monkeypatch.setattr("app.db.psycopg.connect", fail)
    settings = Settings(
        database_url="postgresql+psycopg://compass:fixture-private-marker@localhost/test",
        provider_mode="fixture",
    )
    engine = database_engine(settings)
    try:
        with pytest.raises(OperationalError) as caught:
            engine.connect()
        assert "connection refused" in str(caught.value)
        assert caught.value.orig.__context__ is None
        assert engine.url.password is None
        assert "fixture-private-marker" not in "".join(traceback.format_exception(caught.value))
    finally:
        engine.dispose()
