from alembic import context

from app.config import Settings
from app.db import database_engine

if context.is_offline_mode():
    raise RuntimeError("G0 migrations require a database connection to check pgvector availability.")

engine = database_engine(Settings())
try:
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
