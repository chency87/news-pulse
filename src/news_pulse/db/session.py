"""Database engine and session helpers."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from news_pulse.config import get_settings
from news_pulse.db.base import Base


def _connect_args(database_url: str) -> dict[str, object]:
    if database_url.startswith("sqlite"):
        return {"check_same_thread": False, "timeout": 30}
    return {}


def create_app_engine() -> Engine:
    """Create the SQLAlchemy engine from settings with strict pooling for Postgres."""

    settings = get_settings()
    is_sqlite = settings.database_url.startswith("sqlite")
    
    if is_sqlite and settings.database_url.startswith("sqlite:///./"):
        db_path = settings.database_url.removeprefix("sqlite:///")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    # Tuning: For small resources, we want a strict cap on connections per worker process
    # If using multiprocess workers, each process gets its own pool.
    pool_size = 20 if not is_sqlite else 5
    max_overflow = 10 if not is_sqlite else 0

    engine = create_engine(
        settings.database_url,
        connect_args=_connect_args(settings.database_url),
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_recycle=3600,
    )
    if is_sqlite:
        _configure_sqlite(engine)
    return engine


def _configure_sqlite(engine: Engine) -> None:
    """Tune SQLite for local multi-component runtime access."""

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, connection_record) -> None:  # type: ignore[no-untyped-def]
        del connection_record
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


engine = create_app_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


@contextmanager
def get_session() -> Iterator[Session]:
    """Yield a database session for dependency injection."""

    with SessionLocal() as session:
        yield session


def init_db() -> None:
    """Create all tables for local development."""

    import news_pulse.db.models  # noqa: F401
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(bind=engine)
