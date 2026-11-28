"""Calendar events reduced to the fields the scheduler needs."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

ZoomKind = Literal["meeting", "webinar", "start", "personal", "link"]


@dataclass(frozen=True)
class ZoomTarget:
    """How to join. A missing meeting id means the https URL is opened instead."""

    url: str
    meeting_id: str | None
    passcode: str | None
    kind: ZoomKind

    @property
    def direct_join(self) -> bool:
        return self.meeting_id is not None


@dataclass(frozen=True)
class CalendarRef:
    """One copy of an event on one calendar. Stable across a time change."""

    source: str
    calendar_id: str
    calendar_name: str
    event_uid: str


@dataclass(frozen=True)
class Meeting:
    title: str
    start: datetime
    end: datetime
    all_day: bool
    declined: bool
    description: str
    location: str
    zoom: ZoomTarget | None
    refs: tuple[CalendarRef, ...]
    updated: datetime | None = None

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("Meeting times must be timezone-aware")
        if self.end < self.start:
            raise ValueError("Meeting end is before start")
