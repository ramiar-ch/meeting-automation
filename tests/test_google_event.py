import json
from datetime import UTC, datetime

from zoom_scheduler.calendar_sources.google import (
    GoogleCalendarSource,
    iter_pages,
    parse_google_event,
)
from zoom_scheduler.errors import AuthError, SourceError


def _event(**overrides) -> dict:
    event = {
        "id": "evt-1",
        "status": "confirmed",
        "summary": "Seminar",
        "description": "Discuss the paper",
        "location": "",
        "start": {"dateTime": "2026-11-27T09:00:00Z"},
        "end": {"dateTime": "2026-11-27T09:30:00Z"},
        "attendees": [{"self": True, "responseStatus": "accepted"}],
        "updated": "2026-11-20T10:00:00Z",
    }
    event.update(overrides)
    return event


def test_conference_data_zoom_link_and_numeric_passcode():
    meeting = parse_google_event(
        _event(
            conferenceData={
                "conferenceSolution": {"name": "Zoom Meeting"},
                "entryPoints": [
                    {
                        "entryPointType": "video",
                        "uri": "https://lse.zoom.us/j/12345678901",
                        "meetingCode": "123 4567 8901",
                        "passcode": "654321",
                    }
                ],
            }
        ),
        calendar_id="primary",
        calendar_name="Work",
    )

    assert meeting is not None
    assert meeting.zoom is not None
    assert meeting.zoom.meeting_id == "12345678901"
    assert meeting.zoom.passcode == "654321"
    assert meeting.refs[0].event_uid == "evt-1"
    assert meeting.refs[0].calendar_name == "Work"
    assert meeting.declined is False


def test_description_link_is_used_when_there_is_no_conference_data():
    meeting = parse_google_event(
        _event(description="Join https://lse.zoom.us/my/rami.arshad"),
        calendar_id="primary",
        calendar_name="Work",
    )

    assert meeting is not None
    assert meeting.zoom is not None
    assert meeting.zoom.kind == "personal"
    assert meeting.zoom.meeting_id is None


def test_moved_instance_uses_the_current_start():
    meeting = parse_google_event(
        _event(
            start={"dateTime": "2026-12-01T15:00:00Z"},
            end={"dateTime": "2026-12-01T15:30:00Z"},
            originalStartTime={"dateTime": "2026-12-01T14:00:00Z"},
        ),
        calendar_id="primary",
        calendar_name="Work",
    )

    assert meeting is not None
    assert meeting.start == datetime(2026, 12, 1, 15, 0, tzinfo=UTC)


def test_cancelled_event_is_dropped_and_declined_is_kept():
    assert (
        parse_google_event(
            _event(status="cancelled"),
            calendar_id="primary",
            calendar_name="Work",
        )
        is None
    )
    declined = parse_google_event(
        _event(attendees=[{"self": True, "responseStatus": "declined"}]),
        calendar_id="primary",
        calendar_name="Work",
    )
    someone_else = parse_google_event(
        _event(
            attendees=[
                {"self": False, "responseStatus": "declined"},
                {"self": True, "responseStatus": "tentative"},
            ]
        ),
        calendar_id="primary",
        calendar_name="Work",
    )

    assert declined is not None and declined.declined is True
    assert someone_else is not None and someone_else.declined is False


def test_all_day_event():
    meeting = parse_google_event(
        _event(start={"date": "2026-11-27"}, end={"date": "2026-11-28"}),
        calendar_id="primary",
        calendar_name="Work",
    )

    assert meeting is not None
    assert meeting.all_day is True
    assert meeting.start == datetime(2026, 11, 27, tzinfo=UTC)


def test_meeting_code_without_a_url_when_the_solution_is_zoom():
    meeting = parse_google_event(
        _event(
            conferenceData={
                "conferenceSolution": {"name": "Zoom Meeting"},
                "entryPoints": [{"meetingCode": "123 4567 8901", "passcode": "111222"}],
            }
        ),
        calendar_id="primary",
        calendar_name="Work",
    )

    assert meeting is not None
    assert meeting.zoom is not None
    assert meeting.zoom.meeting_id == "12345678901"
    assert meeting.zoom.passcode == "111222"


def test_iter_pages_follows_tokens_and_rejects_a_loop():
    pages = {
        None: {"items": [{"id": "a"}], "nextPageToken": "t1"},
        "t1": {"items": [{"id": "b"}]},
    }

    assert [item["id"] for item in iter_pages(lambda token: pages[token])] == ["a", "b"]

    looping = {None: {"items": [], "nextPageToken": "t1"}, "t1": {"items": [], "nextPageToken": "t1"}}
    try:
        list(iter_pages(lambda token: looping[token]))
    except SourceError as exc:
        assert "repeated" in exc.message
    else:
        raise AssertionError("expected a repeated token to fail")


class _Response:
    def __init__(self, status: int, payload: dict):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class _Session:
    def __init__(self, routes: dict):
        self.routes = routes
        self.urls: list[str] = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.urls.append(url)
        token = (params or {}).get("pageToken")
        key = (url, token)
        if key not in self.routes:
            return _Response(500, {"error": {"message": f"unexpected {url}"}})
        return self.routes[key]


def test_fetch_skips_holiday_and_unselected_calendars_and_parses_events():
    event = _event(
        location="https://lse.zoom.us/j/12345678901?pwd=abc",
    )
    session = _Session(
        {
            ("https://www.googleapis.com/calendar/v3/users/me/calendarList", None): _Response(
                200,
                {
                    "items": [
                        {"id": "primary", "summary": "Work", "selected": True, "accessRole": "owner"},
                        {"id": "holidays", "summary": "Holidays in the UK", "selected": True, "accessRole": "reader"},
                        {"id": "hidden", "summary": "Other", "selected": False, "accessRole": "owner"},
                    ],
                    "nextPageToken": "p2",
                },
            ),
            ("https://www.googleapis.com/calendar/v3/users/me/calendarList", "p2"): _Response(
                200,
                {"items": [{"id": "personal", "summary": "Personal", "selected": True, "accessRole": "owner"}]},
            ),
            ("https://www.googleapis.com/calendar/v3/calendars/primary/events", None): _Response(
                200, {"items": [event]}
            ),
            ("https://www.googleapis.com/calendar/v3/calendars/personal/events", None): _Response(
                200, {"items": []}
            ),
        }
    )
    source = GoogleCalendarSource(
        "token",
        mode="selected",
        calendar_ids=(),
        exclude_patterns=(r"(?i)holiday",),
        session=session,
    )

    batch = source.fetch(
        datetime(2026, 11, 27, 8, 0, tzinfo=UTC),
        datetime(2026, 11, 28, 8, 0, tzinfo=UTC),
    )

    assert batch.calendars == ("Work", "Personal")
    assert len(batch.meetings) == 1
    assert batch.meetings[0].zoom is not None
    assert batch.meetings[0].zoom.meeting_id == "12345678901"
    assert "holidays" not in "".join(session.urls)


def test_rejected_token_is_an_auth_error():
    session = _Session(
        {
            ("https://www.googleapis.com/calendar/v3/users/me/calendarList", None): _Response(
                401, {"error": {"message": "Invalid credentials"}}
            )
        }
    )
    source = GoogleCalendarSource(
        "token",
        mode="selected",
        calendar_ids=(),
        exclude_patterns=(),
        session=session,
    )

    try:
        source.fetch(datetime(2026, 11, 27, tzinfo=UTC), datetime(2026, 11, 28, tzinfo=UTC))
    except AuthError as exc:
        assert exc.source == "google"
        assert "auth google" in exc.hint
    else:
        raise AssertionError("expected AuthError")
