"""The database schema and connections."""

from pathlib import Path
from typing import Final

import asyncpg
from pgvector.asyncpg import register_vector

_SCHEMA: Final = Path(__file__).with_name("schema.sql")
_SCHEMA_LOCK: Final = 1  # Any number, as long as everything that applies the schema uses the same one.


async def create_pool(url: str, timeout: float = 60) -> asyncpg.Pool:
    """Applies the schema, then returns a pool of connections that can read and write vectors.

    `timeout` is the limit, in seconds, for each connection attempt and each query.
    """
    await _apply_schema(url, timeout)
    return await asyncpg.create_pool(url, timeout=timeout, command_timeout=timeout, init=register_vector)


async def _apply_schema(url: str, timeout: float) -> None:
    connection = await asyncpg.connect(url, timeout=timeout, command_timeout=timeout)
    try:
        async with connection.transaction():
            # The consumer and service may start together. The lock makes one wait until the other has finished.
            await connection.execute("SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK)
            await connection.execute(_SCHEMA.read_text(encoding="utf-8"))
    finally:
        await connection.close()
