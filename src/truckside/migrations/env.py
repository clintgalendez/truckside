"""Alembic environment: migrations run online against DATABASE_URL."""

from alembic import context
from sqlalchemy import create_engine

from truckside import models  # noqa: F401  # registers tables on Base.metadata
from truckside.config import load_settings
from truckside.db import Base

config = context.config
target_metadata = Base.metadata

if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) migrations are not supported; run them online.")

url = config.attributes.get("database_url") or load_settings().database_url
engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
