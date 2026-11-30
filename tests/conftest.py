"""Shared fixtures. Database tests use a database of their own, so loaded data is left alone."""

import asyncio
from urllib.parse import urlsplit

import asyncpg
import pytest

from app.config import DATABASE_URL
from app.db import create_pool

_TEST_DATABASE = "companies_test"


@pytest.fixture(scope="session")
def run():
    """Runs a coroutine to completion. One event loop is used throughout, because a connection pool belongs to one."""
    with asyncio.Runner() as runner:
        yield runner.run


@pytest.fixture(scope="session")
def database_url(run) -> str:
    """A new, empty test database. Tests that need it are skipped if Postgres is not running."""
    try:
        connection = run(asyncpg.connect(DATABASE_URL, timeout=5))
    except (OSError, asyncpg.PostgresError) as error:
        pytest.skip(f"cannot connect to Postgres ({error!r}). Start it with `just up`, then run `just test`")
    try:
        # Recreated every time, so that it always has the current schema.
        run(connection.execute(f"DROP DATABASE IF EXISTS {_TEST_DATABASE} WITH (FORCE)"))
        run(connection.execute(f"CREATE DATABASE {_TEST_DATABASE}"))
    finally:
        run(connection.close())
    return urlsplit(DATABASE_URL)._replace(path=f"/{_TEST_DATABASE}").geturl()


@pytest.fixture
def pool(database_url, run):
    """A connection pool for the test database, with empty tables."""
    pool = run(create_pool(database_url))
    run(pool.execute("TRUNCATE companies, rejected_messages"))
    yield pool
    run(pool.close())
