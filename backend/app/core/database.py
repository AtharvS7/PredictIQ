"""
Predictify Database Layer
Async connection pool for Neon PostgreSQL via asyncpg.
Includes exponential backoff retry and lazy reconnection for resilience.
"""
import asyncio

import asyncpg
import structlog

from app.core.config import settings

logger = structlog.get_logger()

_pool: asyncpg.Pool | None = None
_db_available: bool = False

# Retry configuration
_MAX_RETRIES = 3
_BASE_DELAY_SECONDS = 1.0  # doubles each retry: 1, 2, 4

# Lock to prevent concurrent reconnection attempts
_reconnect_lock = asyncio.Lock()


async def _try_create_pool(max_retries: int = _MAX_RETRIES) -> bool:
    """Attempt to create the asyncpg connection pool.

    Returns True on success, False on failure (does NOT raise).
    """
    global _pool, _db_available

    last_error = None
    for attempt in range(1, max_retries + 1):
        try:
            _pool = await asyncpg.create_pool(
                dsn=settings.DATABASE_URL,
                min_size=settings.DB_POOL_MIN_SIZE,
                max_size=settings.DB_POOL_MAX_SIZE,
                command_timeout=settings.DB_COMMAND_TIMEOUT,
            )
            _db_available = True
            logger.info(
                "database_pool_created",
                min_size=settings.DB_POOL_MIN_SIZE,
                max_size=settings.DB_POOL_MAX_SIZE,
                attempt=attempt,
            )
            return True
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
            last_error = exc
            delay = _BASE_DELAY_SECONDS * (2 ** (attempt - 1))
            logger.warning(
                "database_connection_retry",
                attempt=attempt,
                max_retries=max_retries,
                delay_seconds=delay,
                error_type=type(exc).__name__,
            )
            if attempt < max_retries:
                await asyncio.sleep(delay)

    # All retries exhausted
    logger.error(
        "database_connection_failed",
        max_retries=max_retries,
        error_type=type(last_error).__name__ if last_error else "Unknown",
    )
    return False


async def init_db_pool():
    """Create the asyncpg connection pool (non-fatal on failure).

    If the database is unreachable the app still starts; get_db() will
    attempt lazy reconnection on the first request that needs it.
    """
    global _pool
    if _pool is not None:
        return

    success = await _try_create_pool()
    if not success:
        logger.warning(
            "database_unavailable_at_startup",
            message="App will start without database — lazy reconnect enabled",
        )


async def close_db_pool():
    """Close the connection pool. Called during app shutdown."""
    global _pool, _db_available
    if _pool is not None:
        await _pool.close()
        _pool = None
        _db_available = False
        logger.info("database_pool_closed")


async def get_db() -> asyncpg.Pool:
    """FastAPI dependency — returns the asyncpg connection pool.

    If the pool is not yet created (e.g. DB was down at startup),
    attempts a single lazy reconnection before raising an error.
    """
    global _pool
    if _pool is not None:
        return _pool

    # Lazy reconnection — try once per request (serialized via lock)
    async with _reconnect_lock:
        # Double-check after acquiring lock
        if _pool is not None:
            return _pool

        logger.info("database_lazy_reconnect", message="Attempting lazy DB reconnection...")
        success = await _try_create_pool(max_retries=2)
        if success and _pool is not None:
            return _pool

    from fastapi import HTTPException
    raise HTTPException(
        status_code=503,
        detail="Database is currently unavailable. Please try again in a moment.",
    )
