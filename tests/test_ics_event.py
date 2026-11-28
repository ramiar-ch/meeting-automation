from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from icalendar import Calendar

from zoom_scheduler.calendar_sources.icloud import load_events, parse_vevent


def _event(body: str):
    calendar = Calendar.from_ical(
        "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\n"
        + body
        + "\nEND:VEVENT\nEND:VCALENDAR\n"
    )
    events = [component for component in calendar.walk() if component.name == "VEVENT"]
    assert len(events) == 1
    return events[0]


def _parse(body: str, emails: set[str] | None = None):
    return parse_vevent(
        _event(body),
        calendar_id="https://caldav.icloud.com/1/calendar/",
        calendar_name="Home",
        self_emails=emails or {"me@icloud.com"},
        floating_tz=ZoneInfo("America/New_York"),
    )


def test_zoom_link_in_the_location_and_a_matching_declined_attendee():
    meeting = _parse(
        "\n".join(
            [
                "UID:abc@icloud",
                "DTSTART;TZID=Europe/London:20261127T090000",
                "DTEND;TZID=Europe/London:20261127T093000",
                "SUMMARY:Seminar",
                "LOCATION:https://lse.zoom.us/j/12345678901?pwd=abc",
                "ATTENDEE;PARTSTAT=DECLINED;EMAIL=me@icloud.com:mailto:me@icloud.com",
                "ATTENDEE;PARTSTAT=ACCEPTED:mailto:other@example.com",
            ]
        )
    )

    assert meeting is not None
    assert meeting.zoom is not None
    assert meeting.zoom.meeting_id == "12345678901"
    assert meeting.zoom.passcode == "abc"
    assert meeting.declined is True
    assert meeting.start == datetime(2026, 11, 27, 9, 0, tzinfo=ZoneInfo("Europe/London"))
    assert meeting.refs[0].source == "icloud"
    assert meeting.refs[0].event_uid == "abc@icloud"


def test_someone_else_declining_does_not_decline_the_event():
    meeting = _parse(
        "\n".join(
            [
                "UID:abc",
                "DTSTART:20261127T090000Z",
                "DTEND:20261127T100000Z",
                "SUMMARY:Seminar",
                "ATTENDEE;PARTSTAT=DECLINED:mailto:other@example.com",
            ]
        )
    )

    assert meeting is not None
    assert meeting.declined is False


def test_cancelled_event_is_dropped():
    assert (
        _parse(
            "\n".join(
                [
                    "UID:gone",
                    "DTSTART:20261127T090000Z",
                    "DTEND:20261127T100000Z",
                    "SUMMARY:Seminar",
                    "STATUS:CANCELLED",
                ]
            )
        )
        is None
    )


def test_moved_event_uses_dtstart_and_keeps_the_uid():
    meeting = _parse(
        "\n".join(
            [
                "UID:series-1",
                "DTSTART:20261201T150000Z",
                "DTEND:20261201T160000Z",
                "SUMMARY:Moved instance",
                "RECURRENCE-ID:20261201T140000Z",
            ]
        )
    )

    assert meeting is not None
    assert meeting.start == datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    assert meeting.refs[0].event_uid.startswith("series-1#")


def test_floating_time_uses_the_supplied_zone_and_duration_when_dtend_is_missing():
    meeting = _parse(
        "\n".join(
            [
                "UID:float",
                "DTSTART:20261127T090000",
                "DURATION:PT45M",
                "SUMMARY:Floating",
                "DESCRIPTION:https://lse.zoom.us/my/rami",
            ]
        )
    )

    assert meeting is not None
    assert meeting.start == datetime(2026, 11, 27, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    assert meeting.end == datetime(2026, 11, 27, 9, 45, tzinfo=ZoneInfo("America/New_York"))
    assert meeting.zoom is not None
    assert meeting.zoom.kind == "personal"


def test_recurrence_expansion_falls_back_to_master_events():
    class _Calendar:
        def __init__(self):
            self.expanded: list[bool] = []

        def search(self, **kwargs):
            self.expanded.append(kwargs["expand"])
            if kwargs["expand"]:
                raise RuntimeError("server refused expand")
            return ["master"]

    calendar = _Calendar()
    events, warning = load_events(
        calendar,
        datetime(2026, 11, 27, tzinfo=UTC),
        datetime(2026, 11, 28, tzinfo=UTC),
    )

    assert events == ["master"]
    assert calendar.expanded == [True, False]
    assert warning is not None
    assert "master events" in warning


def test_all_day_event():
    meeting = _parse(
        "\n".join(
            [
                "UID:day",
                "DTSTART;VALUE=DATE:20261127",
                "DTEND;VALUE=DATE:20261128",
                "SUMMARY:Away",
            ]
        )
    )

    assert meeting is not None
    assert meeting.all_day is True
