"""Meeting fixtures for policy and merge tests."""

from datetime import UTC, datetime

from zoom_scheduler.models import CalendarRef, Meeting, ZoomTarget


def zoom(**overrides) -> ZoomTarget:
    data = {
        "url": "https://lse.zoom.us/j/12345678901?pwd=secret-pass",
        "meeting_id": "12345678901",
        "passcode": "secret-pass",
        "kind": "meeting",
    }
    data.update(overrides)
    return ZoomTarget(**data)


def meeting(**overrides) -> Meeting:
    data = {
        "title": "Seminar",
        "start": datetime(2026, 11, 27, 9, 0, tzinfo=UTC),
        "end": datetime(2026, 11, 27, 9, 30, tzinfo=UTC),
        "all_day": False,
        "declined": False,
        "description": "",
        "location": "",
        "zoom": zoom(),
        "refs": (CalendarRef("google", "primary", "Work", "evt-1"),),
    }
    data.update(overrides)
    return Meeting(**data)
