"""Shared helpers for SARF AI schema modules (Python 3.10 compatible)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict


class CaseInsensitiveEnum(str, Enum):
    """`str` Enum that accepts case-insensitive values and member names.

    Lets teammates pass "critical", "CRITICAL" or "Critical" interchangeably
    without breaking validation. Serialises to the canonical `.value`.
    """

    @classmethod
    def _missing_(cls, value: object):  # type: ignore[override]
        if isinstance(value, str):
            needle = value.strip().lower().replace("-", "_").replace(" ", "_")
            for member in cls:
                if member.value.lower().replace("-", "_") == needle or member.name.lower() == needle:
                    return member
        return None

    def __str__(self) -> str:
        return str(self.value)


class SarfModel(BaseModel):
    """Base model for all SARF contracts."""

    model_config = ConfigDict(
        use_enum_values=False,
        populate_by_name=True,
        str_strip_whitespace=True,
    )


def utc_now() -> datetime:
    """Timezone-aware current UTC timestamp."""
    return datetime.now(timezone.utc)
