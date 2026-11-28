"""Calendar sources. Each one returns Meeting objects and does not join anything."""

from zoom_scheduler.calendar_sources.base import CalendarSource, SourceBatch
from zoom_scheduler.calendar_sources.collect import FetchReport, SourceReport, fetch_meetings

__all__ = [
    "CalendarSource",
    "FetchReport",
    "SourceBatch",
    "SourceReport",
    "fetch_meetings",
]
