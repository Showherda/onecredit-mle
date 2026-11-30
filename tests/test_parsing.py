import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.parsing import (
    MAX_DESCRIPTION_LENGTH,
    MAX_FIELD_LENGTH,
    CompanyUpsert,
    Rejection,
    StrikeOff,
    parse_message,
)

FEED = Path(__file__).parent.parent / "data" / "feed.jsonl"


def upsert(updated_at: object = "2026-08-14T09:00:00+08:00", registration_number: object = "SYN-000001", **data):
    """A valid upsert message, with any part replaced."""
    return json.dumps(
        {
            "type": "company-upserted",
            "registrationNumber": registration_number,
            "updatedAt": updated_at,
            "data": {"companyName": "Example Sdn. Bhd."} | data,
        }
    ).encode()


def test_valid_upsert():
    message = upsert(natureOfBusiness="Hotel butik di Ipoh", state="Perak", industry="Hospitality")

    assert parse_message(message) == CompanyUpsert(
        registration_number="SYN-000001",
        updated_at=datetime(2026, 8, 14, 1, tzinfo=UTC),
        name="Example Sdn. Bhd.",
        nature_of_business="Hotel butik di Ipoh",
        state="Perak",
        industry="Hospitality",
    )


def test_struck_off():
    message = (
        b'{"type": "company-struck-off", "registrationNumber": "SYN-001748", "updatedAt": "2026-08-14T16:00:33+08:00"}'
    )

    assert parse_message(message) == StrikeOff("SYN-001748", datetime(2026, 8, 14, 8, 0, 33, tzinfo=UTC))


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        # Cut off mid-way, as in the feed.
        (b'{"type": "company-upserted", "registrationNumber": "SYN-000509", "data": {"companyName": "Bes ', "invalid JSON"),
        (b"\xff\xfe\xfa", "invalid JSON"),
        (b"", "invalid JSON"),
        (b"null", "not a JSON object"),
        (b"[]", "not a JSON object"),
        (b'{"type": "company-renamed"}', "unknown type"),
        (
            b'{"type": "company-upserted", "updatedAt": "2026-08-14T09:20:07+08:00", '
            b'"data": {"companyName": "No Reg Sdn. Bhd."}}',
            "missing or invalid registrationNumber",
        ),
        (upsert(registration_number="SYN-12"), "missing or invalid registrationNumber"),
        (upsert(registration_number=1550), "missing or invalid registrationNumber"),
        (
            b'{"type": "company-upserted", "registrationNumber": "SYN-000829", "data": {"companyName": "Unknown"}}',
            "missing or invalid updatedAt",
        ),
        (upsert(updated_at="yesterday"), "missing or invalid updatedAt"),
        (upsert(updated_at=True), "missing or invalid updatedAt"),
        (upsert(updated_at=10**30), "missing or invalid updatedAt"),
        (upsert(updated_at="2062-08-14T09:00:00+08:00"), "updatedAt is in the future"),
        (
            b'{"type": "company-upserted", "registrationNumber": "SYN-000737", '
            b'"updatedAt": "2026-08-14T11:05:08+08:00", "data": "companyName=Foo; state=Perak"}',
            "data is not an object",
        ),
        (upsert(companyName="  "), "missing companyName"),
    ],
)
def test_rejects_unusable_messages(message: bytes, reason: str):
    assert parse_message(message) == Rejection(reason)


@pytest.mark.parametrize("raw", ["syn-001988", " SYN-001988 "])
def test_normalises_registration_number(raw: str):
    assert parse_message(upsert(registration_number=raw)).registration_number == "SYN-001988"


@pytest.mark.parametrize(
    "raw",
    ["2026-08-14T09:30:38+08:00", "2026-08-14T01:30:38Z", "2026-08-14T09:30:38", 1786671038000],
)
def test_reads_every_timestamp_format(raw: object):
    assert parse_message(upsert(updated_at=raw)).updated_at == datetime(2026, 8, 14, 1, 30, 38, tzinfo=UTC)


def test_allows_a_source_clock_that_is_slightly_ahead():
    soon = (datetime.now(UTC) + timedelta(hours=1)).isoformat()

    assert isinstance(parse_message(upsert(updated_at=soon)), CompanyUpsert)


@pytest.mark.parametrize(("raw", "state"),[("SELANGOR", "Selangor"), ("negeri sembilan", "Negeri Sembilan")])
def test_normalises_state(raw: str, state: str):
    assert parse_message(upsert(state=raw)).state == state


def test_empty_optional_fields_become_none():
    company = parse_message(upsert(natureOfBusiness="", state=None, industry="   "))

    assert (company.nature_of_business, company.state, company.industry) == (None, None, None)


def test_collapses_a_repeated_description():
    company = parse_message(upsert(natureOfBusiness=" ".join(["Hotel butik di Seremban"] * 50)))

    assert company.nature_of_business == "Hotel butik di Seremban"


def test_trims_a_very_long_description():
    company = parse_message(upsert(natureOfBusiness=" ".join(str(number) for number in range(5000))))

    assert len(company.nature_of_business) == MAX_DESCRIPTION_LENGTH


def test_trims_very_long_fields():
    long = "x" * 5000
    company = parse_message(upsert(companyName=long, state=long, industry=long))

    assert [len(company.name), len(company.state), len(company.industry)] == [MAX_FIELD_LENGTH] * 3


def test_removes_characters_postgres_cannot_store():
    company = parse_message(upsert(companyName="Bad\x00 Name\ud800"))

    assert company.name == "Bad Name"


def test_ignores_extra_fields():
    message = json.loads(upsert()) | {"source": "partner-api", "ingestedBy": "someone"}

    assert isinstance(parse_message(json.dumps(message).encode()), CompanyUpsert)


@pytest.mark.parametrize(
    ("data", "text"),
    [
        ({"natureOfBusiness": "Hotel butik di Ipoh", "industry": "Hospitality"}, "Hotel butik di Ipoh"),
        ({"industry": "Hospitality"}, "Example Sdn. Bhd., Hospitality"),
        ({}, "Example Sdn. Bhd."),
    ],
)
def test_embedding_text(data: dict, text: str):
    assert parse_message(upsert(**data)).embedding_text == text


def test_whole_feed():
    results = [parse_message(line) for line in FEED.read_bytes().split(b"\n") if line]
    rejected = Counter(result.reason for result in results if isinstance(result, Rejection))
    accepted = [result for result in results if not isinstance(result, Rejection)]

    assert rejected == {
        "invalid JSON": 5,
        "not a JSON object": 6,
        "missing or invalid registrationNumber": 10,
        "missing or invalid updatedAt": 7,
        "data is not an object": 9,
    }
    assert len({result.registration_number for result in accepted}) == 2000  # No company is lost.
    assert all(result.embedding_text for result in accepted if isinstance(result, CompanyUpsert))
