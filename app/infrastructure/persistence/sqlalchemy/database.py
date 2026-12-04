from collections.abc import AsyncGenerator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.infrastructure.config.settings import settings


class Base(DeclarativeBase):
    pass


def build_async_database_url(raw_url: str) -> tuple[str, dict]:
    """Normaliza una URL de PostgreSQL (Neon) para SQLAlchemy + asyncpg."""
    url = raw_url.strip()
    if not url:
        raise RuntimeError("DATABASE_URL no está configurada en el entorno.")

    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    parsed = urlsplit(url)
    query_params = parse_qsl(parsed.query, keep_blank_values=True)

    connect_args: dict = {}
    filtered_params: list[tuple[str, str]] = []

    for key, value in query_params:
        lower_key = key.lower()
        if lower_key == "sslmode":
            if value.lower() not in {"disable", "false", "0"}:
                connect_args["ssl"] = True
        elif lower_key == "channel_binding":
            continue
        else:
            filtered_params.append((key, value))

    clean_query = urlencode(filtered_params)
    clean_url = urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, clean_query, parsed.fragment)
    )
    return clean_url, connect_args


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        async_url, connect_args = build_async_database_url(settings.DATABASE_URL)
        _engine = create_async_engine(
            async_url,
            connect_args=connect_args,
            pool_pre_ping=True,
            pool_recycle=300,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


AsyncSessionLocal = get_session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        yield session
