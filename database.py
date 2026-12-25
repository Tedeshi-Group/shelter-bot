from sqlalchemy import create_engine, event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from config import ASYNC_DATABASE_URL, DATABASE_URL


def _configure_sqlite_connection(dbapi_connection, _connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=15000")
    cursor.close()


if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    event.listen(engine, "connect", _configure_sqlite_connection)
else:
    engine = create_engine(DATABASE_URL)

SessionLocal = sessionmaker(bind=engine)

_async_session_factory = None


def get_async_session_factory():
    global _async_session_factory
    if _async_session_factory is None:
        if ASYNC_DATABASE_URL.startswith("sqlite"):
            async_eng = create_async_engine(
                ASYNC_DATABASE_URL,
                connect_args={"timeout": 30},
            )
            event.listen(async_eng.sync_engine, "connect", _configure_sqlite_connection)
        else:
            async_eng = create_async_engine(ASYNC_DATABASE_URL)
        _async_session_factory = async_sessionmaker(async_eng, class_=AsyncSession, expire_on_commit=False)
    return _async_session_factory


class AsyncSessionLocal:
    def __init__(self):
        self._factory = get_async_session_factory()

    async def __aenter__(self):
        self._session = self._factory()
        return self._session

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self._session.close()


class Base(DeclarativeBase):
    pass
