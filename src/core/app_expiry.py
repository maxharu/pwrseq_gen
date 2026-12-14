"""Application expiry — block GUI use after the trial end date."""
from __future__ import annotations

from datetime import date

# Last valid calendar day (inclusive). Expired from the next day onward.
EXPIRY_LAST_VALID = date(2027, 6, 30)


def is_expired(today: date | None = None) -> bool:
    today = today or date.today()
    return today > EXPIRY_LAST_VALID
