"""The HTTP service behind the portal's "Similar companies" panel.

It only reads stored data and vectors, so it does not load an embedding model.
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Annotated, Final

import asyncpg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.config import DATABASE_URL, EMBEDDING_MODELS, SERVING_MODEL
from app.db import create_pool
from app.parsing import normalise_registration_number
from app.search import find_similar

_TIMEOUT_SECONDS: Final = 3  # A page is waiting, so fail quickly.
_DATABASE_UNAVAILABLE: Final = (
    OSError,  # Includes refused connections and timeouts.
    asyncpg.InterfaceError,
    asyncpg.PostgresConnectionError,
    asyncpg.exceptions.OperatorInterventionError,  # Starting up or shutting down.
    asyncpg.exceptions.InsufficientResourcesError,  # Such as too many connections.
)

log = logging.getLogger("service")


class SimilarCompany(BaseModel):
    registration_number: str
    name: str
    industry: str | None
    state: str | None
    score: float  # Cosine similarity. Higher is more similar.


class SimilarCompanies(BaseModel):
    registration_number: str
    similar_companies: list[SimilarCompany]


class _Database:
    """A connection pool made on first use, so that the service can start before the database does."""

    def __init__(self, url: str):
        self._url = url
        self._pool: asyncpg.Pool | None = None
        self._lock = asyncio.Lock()

    async def pool(self) -> asyncpg.Pool:
        async with self._lock:
            if self._pool is None:
                self._pool = await create_pool(self._url, _TIMEOUT_SECONDS)
        return self._pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()


def create_app(database_url: str = DATABASE_URL, model_key: str = SERVING_MODEL) -> FastAPI:
    database = _Database(database_url)
    column = EMBEDDING_MODELS[model_key].column

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            await database.pool()  # Connect now, so that the first visitor does not wait.
        except _DATABASE_UNAVAILABLE as error:
            log.warning("Database unavailable at startup: %r. Will connect on the first request", error)
        yield
        await database.close()

    app = FastAPI(title="Similar companies", lifespan=lifespan)

    @app.get("/companies/{registration_number}/similar")
    async def similar_companies(
        registration_number: str, limit: Annotated[int, Query(ge=1, le=50)] = 10
    ) -> SimilarCompanies:
        normalised = normalise_registration_number(registration_number)
        if normalised is None:
            raise HTTPException(422, "invalid registration number")
        pool = await database.pool()
        async with pool.acquire(timeout=_TIMEOUT_SECONDS) as connection:
            rows = await find_similar(connection, normalised, column, limit)
        if rows is None:
            raise HTTPException(404, "unknown company")
        return SimilarCompanies(
            registration_number=normalised,
            similar_companies=[SimilarCompany(**dict(row)) for row in rows],
        )

    for error in _DATABASE_UNAVAILABLE:
        app.add_exception_handler(error, _database_unavailable)
    return app


async def _database_unavailable(_: Request, error: Exception) -> JSONResponse:
    log.warning("Database unavailable: %r", error)
    return JSONResponse({"detail": "database unavailable"}, status_code=503)


app = create_app()
