"""Turns a raw feed message into a clean record, or a reason for rejecting it.

The feed is not validated at the source, so nothing in a message is trusted. Nothing here uses a database, queue or
model.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Final

MAX_DESCRIPTION_LENGTH: Final = 1000
MAX_FIELD_LENGTH: Final = 200  # Name, state and industry.
# Longer descriptions are cut before the repetition check, which gets slow on very large input.
_MAX_RAW_DESCRIPTION_LENGTH: Final = 10_000
# A source time further ahead than this is wrong. Accepting it would block every later, genuine change to the company.
_MAX_TIME_AHEAD: Final = timedelta(days=1)

_MALAYSIA_TIME: Final = timezone(timedelta(hours=8))
_REGISTRATION_NUMBER: Final = re.compile(r"SYN-[0-9]{6}")
_REPEATED_PHRASE: Final = re.compile(r"(.+?)(?: \1)+")  # A whole string that is one phrase over and over.


@dataclass(frozen=True)
class CompanyUpsert:
    registration_number: str
    updated_at: datetime
    name: str
    nature_of_business: str | None
    state: str | None
    industry: str | None

    @property
    def embedding_text(self) -> str:
        """The description, or the name and industry when there is none, so every company can be recommended."""
        if self.nature_of_business:
            return self.nature_of_business
        return ", ".join(part for part in (self.name, self.industry) if part)


@dataclass(frozen=True)
class StrikeOff:
    registration_number: str
    updated_at: datetime


@dataclass(frozen=True)
class Rejection:
    reason: str


def parse_message(body: bytes) -> CompanyUpsert | StrikeOff | Rejection:
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return Rejection("invalid JSON")
    if not isinstance(payload, dict):
        return Rejection("not a JSON object")

    kind = payload.get("type")
    if kind not in ("company-upserted", "company-struck-off"):
        return Rejection("unknown type")
    registration_number = normalise_registration_number(payload.get("registrationNumber"))
    if registration_number is None:
        return Rejection("missing or invalid registrationNumber")
    updated_at = _parse_timestamp(payload.get("updatedAt"))
    if updated_at is None:
        return Rejection("missing or invalid updatedAt")
    if updated_at > datetime.now(UTC) + _MAX_TIME_AHEAD:
        return Rejection("updatedAt is in the future")
    if kind == "company-struck-off":
        return StrikeOff(registration_number, updated_at)

    data = payload.get("data")
    if not isinstance(data, dict):
        return Rejection("data is not an object")
    name = _clean_field(data.get("companyName"))
    if name is None:
        return Rejection("missing companyName")
    state = _clean_field(data.get("state"))
    return CompanyUpsert(
        registration_number=registration_number,
        updated_at=updated_at,
        name=name,
        nature_of_business=_clean_description(data.get("natureOfBusiness")),
        state=state.title() if state else None,
        industry=_clean_field(data.get("industry")),
    )


def normalise_registration_number(value: object) -> str | None:
    """`" syn-000001 "` becomes `"SYN-000001"`. Returns None if it is not a registration number."""
    if not isinstance(value, str):
        return None
    normalised = value.strip().upper()
    return normalised if _REGISTRATION_NUMBER.fullmatch(normalised) else None


def _parse_timestamp(value: object) -> datetime | None:
    """Accepts ISO 8601 text or epoch milliseconds, and returns the time in UTC."""
    try:
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.strip())
            if parsed.tzinfo is None:  # Assumption: a time without a timezone is Malaysian time.
                parsed = parsed.replace(tzinfo=_MALAYSIA_TIME)
        elif isinstance(value, int | float) and not isinstance(value, bool):
            parsed = datetime.fromtimestamp(value / 1000, UTC)
        else:
            return None
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _clean_text(value: object) -> str | None:
    """Collapses whitespace. Anything empty or not text becomes None."""
    if not isinstance(value, str):
        return None
    # Postgres cannot store null characters or unpaired surrogates, so a message with one would never save.
    storable = value.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")
    return " ".join(storable.split()) or None


def _clean_field(value: object) -> str | None:
    """A short text field, cut if it is too long."""
    text = _clean_text(value)
    return text[:MAX_FIELD_LENGTH].rstrip() if text else None


def _clean_description(value: object) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    text = text[:_MAX_RAW_DESCRIPTION_LENGTH]
    if repeated := _REPEATED_PHRASE.fullmatch(text):
        text = repeated[1]
    return text[:MAX_DESCRIPTION_LENGTH]
