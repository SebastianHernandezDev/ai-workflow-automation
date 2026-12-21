"""Engine and session factory. No module-level engine: callers create and own it."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def create_db_engine(url: str | None = None) -> Engine:
    """Engine for ``url``, or for ``DATABASE_URL`` from the settings when omitted."""
    if url is None:
        url = get_settings().database_url.get_secret_value()
    # pool_pre_ping discards connections that the server closed (e.g. after a restart).
    return create_engine(url, pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    # expire_on_commit=False lets callers read attributes after commit without
    # triggering new queries (relationships stay lazy="raise").
    return sessionmaker(engine, expire_on_commit=False)
