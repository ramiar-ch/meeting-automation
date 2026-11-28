"""The calendar source interface and shared calendar-name filtering."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from zoom_scheduler.models import Meeting


@dataclass(frozen=True)
class SourceBatch:
    source: str
    calendars: tuple[str, ...]
    meetings: tuple[Meeting, ...]
    warnings: tuple[str, ...] = ()


class CalendarSource(Protocol):
    name: str

    def fetch(self, start: datetime, end: datetime) -> SourceBatch:
        """Events that overlap ``[start, end)``. Cancelled events are omitted."""


def include_calendar(
    name: str,
    allowlist: tuple[str, ...],
    exclude_patterns: tuple[str, ...],
) -> bool:
    """An allowlist is exact and wins. Otherwise the exclude patterns apply."""

    if allowlist:
        allowed = {item.casefold() for item in allowlist}
        return name.casefold() in allowed
    return not any(re.search(pattern, name) for pattern in exclude_patterns)
