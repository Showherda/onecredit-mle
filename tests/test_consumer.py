"""What the consumer stores. Messages are handed to it directly, so no queue is needed."""

import hashlib
import json
from itertools import permutations
from pathlib import Path

import numpy as np
import pytest

from app import consumer
from app.config import EMBEDDING_MODELS

FEED = Path(__file__).parent.parent / "data" / "feed.jsonl"


class FakeEmbedder:
    """Stands in for the model: the same text always gets the same vector, and nothing is downloaded."""

    def __init__(self, *model_keys: str):
        self._model_keys = model_keys or ("e5-small",)

    def embed(self, text: str) -> dict[str, np.ndarray]:
        seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8])
        return {
            key: np.random.default_rng(seed).random(EMBEDDING_MODELS[key].dimensions, dtype=np.float32)
            for key in self._model_keys
        }


class FakeMessage:
    """Records what the consumer told the queue to do with it."""

    def __init__(self, body: bytes):
        self.body = body
        self.message_id = "message-1"
        self.outcome = None

    async def ack(self):
        self.outcome = "acknowledged"

    async def nack(self, requeue: bool):
        self.outcome = "requeued" if requeue else "dropped"


def upsert(at: str, description: str = "Hotel butik di Ipoh", name: str = "Example Sdn. Bhd.") -> bytes:
    return json.dumps(
        {
            "type": "company-upserted",
            "registrationNumber": "SYN-000001",
            "updatedAt": f"2026-08-14T{at}:00+08:00",
            "data": {"companyName": name, "natureOfBusiness": description},
        }
    ).encode()


def strike_off(at: str) -> bytes:
    return json.dumps(
        {
            "type": "company-struck-off",
            "registrationNumber": "SYN-000001",
            "updatedAt": f"2026-08-14T{at}:00+08:00",
        }
    ).encode()


@pytest.fixture
def deliver(run, pool):
    """Handles messages in the order given."""

    def deliver(*bodies: bytes, embedder: FakeEmbedder | None = None):
        for body in bodies:
            message_id = hashlib.sha256(body).hexdigest()
            run(consumer.handle(body, message_id, pool, embedder or FakeEmbedder()))

    return deliver


@pytest.fixture
def stored(run, pool):
    """Everything in the companies table."""

    def stored() -> list[dict]:
        rows = run(
            pool.fetch(
                """
                SELECT registration_number, updated_at, struck_off, details_updated_at, name, nature_of_business,
                       state, industry, embedding_text, embedding_e5_small::text, embedding_e5_base::text
                FROM companies ORDER BY registration_number
                """
            )
        )
        return [dict(row) for row in rows]

    return stored


def test_older_message_does_not_overwrite_a_newer_one(deliver, stored):
    deliver(upsert("11:00", "Bakery", name="New Name"))
    newer = stored()

    deliver(upsert("10:00", "Hardware shop", name="Old Name"))

    assert stored() == newer


def test_repeated_delivery_changes_nothing(deliver, stored):
    deliver(upsert("10:00"))
    once = stored()

    deliver(upsert("10:00"))

    assert stored() == once


def test_equal_times_take_the_later_arrival(deliver, stored):
    deliver(upsert("10:00", name="First"), upsert("10:00", name="Second"))

    assert stored()[0]["name"] == "Second"


@pytest.mark.parametrize(
    ("messages", "struck_off", "name"),
    [
        ([upsert("09:00", name="A"), upsert("10:00", name="B"), strike_off("11:00")], True, "B"),
        ([upsert("09:00", name="A"), strike_off("10:00"), upsert("11:00", name="B")], False, "B"),
    ],
    ids=["ends struck off", "restored by a newer upsert"],
)
def test_every_arrival_order_gives_the_same_result(run, pool, deliver, stored, messages, struck_off, name):
    results = []
    for order in permutations(messages):
        run(pool.execute("TRUNCATE companies"))
        deliver(*order)
        results.append(stored()[0])

    assert all(result == results[0] for result in results)
    assert (results[0]["struck_off"], results[0]["name"]) == (struck_off, name)


def test_strike_off_for_an_unseen_company_is_kept(deliver, stored):
    deliver(strike_off("10:00"))

    company = stored()[0]
    assert (company["struck_off"], company["name"], company["embedding_e5_small"]) == (True, None, None)


def test_changed_description_gets_a_new_vector(deliver, stored):
    deliver(upsert("10:00", "Bakery"))
    before = stored()[0]["embedding_e5_small"]

    deliver(upsert("11:00", "Hardware shop"))

    assert stored()[0]["embedding_e5_small"] != before


@pytest.mark.parametrize(("description", "kept"), [("Bakery", True), ("Hardware shop", False)])
def test_vector_from_another_model_is_kept_only_while_the_text_is_unchanged(deliver, stored, description, kept):
    deliver(upsert("10:00", "Bakery"), embedder=FakeEmbedder("e5-small", "e5-base"))

    deliver(upsert("11:00", description), embedder=FakeEmbedder("e5-small"))

    assert (stored()[0]["embedding_e5_base"] is not None) == kept


def test_bad_message_is_stored_once(run, pool, deliver, stored):
    deliver(b"not json", b"not json")

    rows = run(pool.fetch("SELECT body, reason FROM rejected_messages"))
    assert [tuple(row) for row in rows] == [(b"not json", "invalid JSON")]
    assert stored() == []


def test_acknowledges_a_stored_message(run, pool):
    message = FakeMessage(upsert("10:00"))

    run(consumer.process(message, pool, FakeEmbedder()))

    assert message.outcome == "acknowledged"


@pytest.mark.parametrize("body", [upsert("10:00"), strike_off("10:00"), b"not json"])
def test_returns_the_message_to_the_queue_if_the_database_fails(run, monkeypatch, body):
    class UnavailablePool:
        async def execute(self, *_):
            raise ConnectionRefusedError

    monkeypatch.setattr(consumer, "_RETRY_DELAY_SECONDS", 0)
    message = FakeMessage(body)

    run(consumer.process(message, UnavailablePool(), FakeEmbedder()))

    assert message.outcome == "requeued"


def test_whole_feed_in_any_order(run, pool, deliver, stored):
    feed = [line for line in FEED.read_bytes().split(b"\n") if line]

    deliver(*feed)
    first = stored()

    assert len(first) == 2000  # No company is lost.
    assert sum(company["struck_off"] for company in first) == 8
    assert all(company["embedding_e5_small"] for company in first)
    assert run(pool.fetchval("SELECT count(*) FROM rejected_messages")) == 32  # Identical bad lines share a row.

    deliver(*feed)  # Replaying changes nothing.
    assert stored() == first

    run(pool.execute("TRUNCATE companies"))
    deliver(*reversed(feed))  # Nor does the order of arrival.
    assert stored() == first
