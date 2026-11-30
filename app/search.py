"""Finds the companies most similar to a given one."""

import asyncpg


async def find_similar(
    connection: asyncpg.Connection, registration_number: str, column: str, limit: int
) -> list[asyncpg.Record] | None:
    """The most similar companies that are not struck off, most similar first. None if the company is unknown.

    `column` is the vector column to compare. It goes into the query text, so it must come from app/config.py and never
    from a request.
    """
    company = await connection.fetchrow(
        f"SELECT {column} AS vector FROM companies WHERE registration_number = $1", registration_number
    )
    if company is None:
        return None
    if company["vector"] is None:  # For example, a strike-off arrived and no upsert has.
        return []
    # <=> is cosine distance, so 1 minus it is cosine similarity. Ties are common, because many companies share a
    # description. Ordering them by registration number would show the same few on every page and never the rest.
    # Hashing both numbers gives each page its own order of the tied companies, the same on every request.
    return await connection.fetch(
        f"""
        SELECT registration_number, name, industry, state,
               round((1 - ({column} <=> $2))::numeric, 4)::float8 AS score
        FROM companies
        WHERE NOT struck_off AND registration_number <> $1 AND {column} IS NOT NULL
        ORDER BY {column} <=> $2, md5($1 || registration_number)
        LIMIT $3
        """,
        registration_number,
        company["vector"],
        limit,
    )
