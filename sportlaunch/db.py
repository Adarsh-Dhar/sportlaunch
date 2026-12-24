"""Database engine/session management.

DATABASE_URL selects the backend (PostgreSQL in normal operation, e.g.
postgresql+psycopg://user:pass@host:5432/sportlaunch). Passing a plain file
path to Store() keeps the SQLite test/dev adapter on the same schema.
"""
import os
import threading
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from .models import Base

_engines = {}
_sessionmakers = {}
_lock = threading.Lock()


def resolve_url(path=None):
    """Store() argument -> SQLAlchemy URL.

    - None: DATABASE_URL env var (required).
    - a string containing '://': used as the URL directly.
    - anything else: treated as a SQLite file path (test/dev adapter).
    """
    if path is None:
        url = os.environ.get("DATABASE_URL")
        if not url:
            raise RuntimeError(
                "No database configured. Set DATABASE_URL "
                "(e.g. postgresql+psycopg://sportlaunch:...@localhost:5432/sportlaunch) "
                "or pass a SQLite file path for the test adapter.")
        return url
    path = str(path)
    if "://" in path:
        return path
    return "sqlite:///" + str(Path(path).expanduser().resolve())


def connect_args_for(url):
    if url.startswith("sqlite"):
        # Concurrent workers share the SQLite file: wait out brief write
        # contention instead of failing with "database is locked".
        return {"check_same_thread": False, "timeout": 30}
    return {}


def _sqlite_pragmas(dbapi_conn, _):
    cur = dbapi_conn.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
    finally:
        cur.close()


def engine_for(url):
    with _lock:
        eng = _engines.get(url)
        if eng is None:
            eng = sa.create_engine(url, connect_args=connect_args_for(url),
                                   pool_pre_ping=True)
            if url.startswith("sqlite"):
                from sqlalchemy import event
                event.listens_for(eng, "connect")(_sqlite_pragmas)
            _engines[url] = eng
            _sessionmakers[url] = sessionmaker(bind=eng, expire_on_commit=False)
        return eng


def session_factory(url):
    engine_for(url)
    return _sessionmakers[url]


def ensure_schema(engine):
    """Create tables on SQLite (test/dev adapter). PostgreSQL schema is owned
    by Alembic migrations (`python -m sportlaunch migrate`)."""
    if engine.dialect.name == "sqlite":
        Base.metadata.create_all(engine)
