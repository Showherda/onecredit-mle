"""Writes what the consumer receives to the database.

Each write is a single statement that compares source timestamps, so duplicates, late messages and several consumers
writing at once are all safe. For equal timestamps, the later arrival wins.
"""

from collections.abc import Mapping
from typing import Final

import asyncpg
import numpy as np

from app.parsing import CompanyUpsert, StrikeOff

# The WHERE clause ignores an upsert older than the stored details. A vector that was not computed this time is kept
# only if the text it came from is unchanged.
_SAVE_UPSERT: Final = """
INSERT INTO companies AS stored (
    registration_number, updated_at, details_updated_at, name, nature_of_business, state, industry, embedding_text,
    embedding_e5_small, embedding_e5_base, embedding_bge_m3
)
VALUES ($1, $2, $2, $3, $4, $5, $6, $7, $8, $9, $10)
ON CONFLICT (registration_number) DO UPDATE SET
    updated_at = greatest(stored.updated_at, excluded.updated_at),
    -- An upsert older than a strike-off fills in the details, but does not restore the company.
    struck_off = stored.struck_off AND excluded.updated_at < stored.updated_at,
    details_updated_at = excluded.details_updated_at,
    name = excluded.name,
    nature_of_business = excluded.nature_of_business,
    state = excluded.state,
    industry = excluded.industry,
    embedding_text = excluded.embedding_text,
    embedding_e5_small = coalesce(
        excluded.embedding_e5_small,
        CASE WHEN stored.embedding_text = excluded.embedding_text THEN stored.embedding_e5_small END
    ),
    embedding_e5_base = coalesce(
        excluded.embedding_e5_base,
        CASE WHEN stored.embedding_text = excluded.embedding_text THEN stored.embedding_e5_base END
    ),
    embedding_bge_m3 = coalesce(
        excluded.embedding_bge_m3,
        CASE WHEN stored.embedding_text = excluded.embedding_text THEN stored.embedding_bge_m3 END
    )
WHERE stored.details_updated_at IS NULL OR excluded.details_updated_at >= stored.details_updated_at
"""

_SAVE_STRIKE_OFF: Final = """
INSERT INTO companies AS stored (registration_number, updated_at, struck_off)
VALUES ($1, $2, true)
ON CONFLICT (registration_number) DO UPDATE SET
    updated_at = excluded.updated_at,
    struck_off = true
WHERE excluded.updated_at >= stored.updated_at
"""

_SAVE_REJECTED: Final = """
INSERT INTO rejected_messages (message_id, body, reason)
VALUES ($1, $2, $3)
ON CONFLICT (message_id) DO NOTHING
"""


async def save_upsert(pool: asyncpg.Pool, company: CompanyUpsert, vectors: Mapping[str, np.ndarray]) -> None:
    """`vectors` is keyed by model, and need not include every model."""
    await pool.execute(
        _SAVE_UPSERT,
        company.registration_number,
        company.updated_at,
        company.name,
        company.nature_of_business,
        company.state,
        company.industry,
        company.embedding_text,
        vectors.get("e5-small"),
        vectors.get("e5-base"),
        vectors.get("bge-m3"),
    )


async def save_strike_off(pool: asyncpg.Pool, event: StrikeOff) -> None:
    await pool.execute(_SAVE_STRIKE_OFF, event.registration_number, event.updated_at)


async def save_rejected(pool: asyncpg.Pool, message_id: str, body: bytes, reason: str) -> None:
    await pool.execute(_SAVE_REJECTED, message_id, body, reason)
