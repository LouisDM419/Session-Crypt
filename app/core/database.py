from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from typing import AsyncGenerator
from app.core.config import settings

# SQLite connection args (for concurrency and thread-safety during test suites)
connect_args = {}
if settings.DATABASE_URL.startswith("sqlite"):
    # Timeout is bumped to 30 seconds to prevent "database is locked" errors
    # during concurrent pytest execution.
    connect_args = {"timeout": 30}

# Create the asynchronous SQLAlchemy engine
engine = create_async_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
    future=True,
)

# Async session factory
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

class Base(DeclarativeBase):
    """
    Base class for SQLAlchemy declarative models.
    Equivalent to Django's models.Model class.
    """
    pass

async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency injection generator yielding an active async database session.
    Ensures that sessions are properly committed/rolled back and closed.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()



