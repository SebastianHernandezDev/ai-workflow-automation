"""Engine and session factory. No module-level engine: callers create and own it."""

import os

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def get_database_url() -> str:
    """Database URL from the ``DATABASE_URL`` environment variable.

    Credentials never live in the repository; see ``.env.example`` for the format.
    """
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set. Example: "
            "postgresql+psycopg://app:<password>@localhost:5432/app"
        )
    return url


def create_db_engine(url: str | None = None) -> Engine:
    # pool_pre_ping discards connections that the server closed (e.g. after a restart).
    return create_engine(url or get_database_url(), pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    # expire_on_commit=False lets callers read attributes after commit without
    # triggering new queries (relationships stay lazy="raise").
    return sessionmaker(engine, expire_on_commit=False)
