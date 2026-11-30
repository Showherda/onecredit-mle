"""Reads the company-events queue and keeps the database up to date.

A message is acknowledged only after its result is committed, so nothing is lost if the consumer stops part-way. A
message may therefore be delivered more than once, and every write is safe to repeat.
"""

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Final

import aio_pika
import asyncpg
from aio_pika.abc import AbstractIncomingMessage

from app import store
from app.config import CONSUMER_MODELS, DATABASE_URL, QUEUE, RABBITMQ_URL
from app.db import create_pool
from app.embedding import Embedder
from app.parsing import CompanyUpsert, Rejection, StrikeOff, parse_message

_RETRY_DELAY_SECONDS: Final = 5

log = logging.getLogger("consumer")


async def handle(body: bytes, message_id: str, pool: asyncpg.Pool, embedder: Embedder) -> None:
    """Stores the result of one message. Raises if it could not be stored."""
    result = parse_message(body)
    match result:
        case Rejection(reason):
            log.warning("Rejected message %s: %s", message_id, reason)
            await store.save_rejected(pool, message_id, body, reason)
        case StrikeOff():
            await store.save_strike_off(pool, result)
        case CompanyUpsert():
            # Embedding is slow, so it runs in a thread to keep the RabbitMQ connection responsive.
            vectors = await asyncio.to_thread(embedder.embed, result.embedding_text)
            await store.save_upsert(pool, result, vectors)


async def process(message: AbstractIncomingMessage, pool: asyncpg.Pool, embedder: Embedder) -> None:
    message_id = message.message_id or hashlib.sha256(message.body).hexdigest()
    try:
        await handle(message.body, message_id, pool, embedder)
    except Exception:
        # Unusable messages are rejected above, so a failure here is expected to pass, such as a database outage.
        log.exception("Could not store message %s. Retrying in %s seconds", message_id, _RETRY_DELAY_SECONDS)
        await asyncio.sleep(_RETRY_DELAY_SECONDS)
        await message.nack(requeue=True)
    else:
        await message.ack()


async def run() -> None:
    embedder = Embedder(CONSUMER_MODELS)  # Loaded first, so that no message is taken before it can be handled.
    pool = await _connect("Postgres", partial(create_pool, DATABASE_URL))
    connection = await _connect("RabbitMQ", partial(aio_pika.connect_robust, RABBITMQ_URL))
    async with connection:  # A robust connection reconnects and resumes consuming by itself.
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=1)  # One message at a time.
        # The registry team owns this queue: durable, no extra arguments.
        queue = await channel.declare_queue(QUEUE, durable=True)
        await queue.consume(partial(process, pool=pool, embedder=embedder))
        log.info("Consuming from %s with models: %s", QUEUE, ", ".join(CONSUMER_MODELS))
        await asyncio.Future()  # Run until stopped.


async def _connect[T](service: str, connect: Callable[[], Awaitable[T]]) -> T:
    """Keeps trying until the service is up, so the start order does not matter."""
    while True:
        try:
            return await connect()
        except Exception as error:
            log.warning("Cannot connect to %s (%s). Retrying in %s seconds", service, error, _RETRY_DELAY_SECONDS)
            await asyncio.sleep(_RETRY_DELAY_SECONDS)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)  # Silences a line for every model download check.
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("Stopped")


if __name__ == "__main__":
    main()
