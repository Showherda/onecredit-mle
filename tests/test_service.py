"""What the portal gets back."""

import math
from datetime import UTC, datetime

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import store
from app.parsing import CompanyUpsert, StrikeOff
from app.service import create_app

MORNING = datetime(2026, 8, 14, 9, tzinfo=UTC)
EVENING = datetime(2026, 8, 14, 18, tzinfo=UTC)


def vector(degrees: float) -> np.ndarray:
    """A made-up embedding. The closer two angles are, the more similar the vectors."""
    result = np.zeros(384, dtype=np.float32)
    result[:2] = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return result


@pytest.fixture
def client(database_url, pool):
    with TestClient(create_app(database_url, "e5-small")) as client:
        yield client


@pytest.fixture
def add(run, pool):
    """Stores a company whose vector is at the given angle."""

    def add(number: int, degrees: float, *, struck_off: bool = False):
        registration_number = f"SYN-{number:06}"
        company = CompanyUpsert(registration_number, MORNING, f"Company {number}", "Bakery", "Johor", "Food")
        run(store.save_upsert(pool, company, {"e5-small": vector(degrees)}))
        if struck_off:
            run(store.save_strike_off(pool, StrikeOff(registration_number, EVENING)))

    return add


def similar(client: TestClient, number: int = 1, query: str = "") -> list[str]:
    response = client.get(f"/companies/SYN-{number:06}/similar{query}")
    assert response.status_code == 200
    return [company["registration_number"] for company in response.json()["similar_companies"]]


def test_returns_what_a_card_needs_most_similar_first(client, add):
    add(1, 0)
    add(2, 40)
    add(3, 10)
    add(4, 80)

    response = client.get("/companies/syn-000001/similar")

    assert response.status_code == 200
    assert response.json()["registration_number"] == "SYN-000001"
    assert response.json()["similar_companies"][0] == {
        "registration_number": "SYN-000003",
        "name": "Company 3",
        "industry": "Food",
        "state": "Johor",
        "score": 0.9848,
    }
    assert similar(client) == ["SYN-000003", "SYN-000002", "SYN-000004"]


def test_tied_companies_keep_the_same_order_between_requests(client, add):
    add(1, 0)
    for number in range(2, 8):
        add(number, 20)

    first = similar(client)

    assert similar(client) == first
    assert sorted(first) == [f"SYN-{number:06}" for number in range(2, 8)]


def test_every_company_in_a_large_tie_is_recommended_somewhere(client, add):
    numbers = range(1, 41)  # Far more identical companies than one page shows.
    for number in numbers:
        add(number, 0)

    shown = {company for number in numbers for company in similar(client, number)}

    assert shown == {f"SYN-{number:06}" for number in numbers}


def test_struck_off_companies_are_not_recommended_but_still_get_recommendations(client, add):
    add(1, 0)
    add(2, 1, struck_off=True)
    add(3, 30)

    assert similar(client, 1) == ["SYN-000003"]
    assert similar(client, 2) == ["SYN-000001", "SYN-000003"]


def test_fills_the_limit_even_when_the_closest_companies_are_struck_off(client, add):
    add(1, 0)
    for number in range(2, 22):
        add(number, 1, struck_off=True)
    for number in range(22, 34):
        add(number, 30)

    assert len(similar(client)) == 10  # The default limit.
    assert len(similar(client, query="?limit=12")) == 12


def test_company_without_an_embedding_gets_an_empty_list(client, run, pool):
    run(store.save_strike_off(pool, StrikeOff("SYN-000001", EVENING)))

    assert similar(client) == []


def test_unknown_company(client):
    assert client.get("/companies/SYN-999999/similar").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/companies/ABC/similar",
        "/companies/SYN-000001/similar?limit=0",
        "/companies/SYN-000001/similar?limit=51",
        "/companies/SYN-000001/similar?limit=ten",
    ],
)
def test_invalid_request(client, path: str):
    assert client.get(path).status_code == 422


def test_unavailable_database():
    unreachable = "postgresql://postgres:postgres@127.0.0.1:1/companies"  # Nothing listens on port 1.

    with TestClient(create_app(unreachable, "e5-small")) as client:  # Starts anyway.
        response = client.get("/companies/SYN-000001/similar")

    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}
