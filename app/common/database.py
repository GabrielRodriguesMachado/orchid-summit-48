import re
from contextlib import AbstractContextManager
from pathlib import Path
from threading import Lock

import psycopg
from psycopg_pool import ConnectionPool

from .settings import get_settings

_pool: ConnectionPool | None = None
_lock = Lock()


def connection() -> AbstractContextManager[psycopg.Connection]:
    global _pool
    with _lock:
        if _pool is None:
            settings = get_settings()
            _pool = ConnectionPool(settings.database_url, min_size=0, max_size=settings.database_pool_size, open=True)
        return _pool.connection()


def close_pool() -> None:
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def migrate(directory: Path | None = None) -> list[str]:
    directory = directory or Path(__file__).resolve().parents[2] / "db/migrations"
    applied = []
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtextextended('schema_migrations', 0))")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        existing = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        for path in sorted(directory.glob("*.sql")):
            if path.stem in existing or not re.fullmatch(r"[0-9]{4}_.+", path.stem):
                continue
            with conn.transaction():
                conn.execute(path.read_bytes())
                conn.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (path.stem,))
            applied.append(path.stem)
    return applied
