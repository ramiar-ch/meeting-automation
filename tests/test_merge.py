from datetime import UTC, datetime

from tests.factories import meeting, zoom
from zoom_scheduler.calendar_sources.merge import merge_meetings
from zoom_scheduler.models import CalendarRef


def test_same_meeting_id_and_start_collapse_and_keep_both_calendars():
    google = meeting(
        title="Busy",
        description="https://lse.zoom.us/j/12345678901",
        zoom=zoom(passcode=None, url="https://lse.zoom.us/j/12345678901"),
        refs=(CalendarRef("google", "primary", "Work", "g1"),),
    )
    icloud = meeting(
        title="Seminar on methods",
        description="Bring the draft\n#nojoin",
        zoom=zoom(),
        refs=(CalendarRef("icloud", "home", "Home", "i1"),),
        declined=True,
    )

    merged = merge_meetings([google, icloud])

    assert len(merged) == 1
    assert merged[0].title == "Seminar on methods"
    assert merged[0].declined is True
    assert merged[0].zoom is not None
    assert merged[0].zoom.passcode == "secret-pass"
    assert "#nojoin" in merged[0].description
    assert [ref.source for ref in merged[0].refs] == ["google", "icloud"]


def test_same_id_at_a_different_start_stays_separate():
    earlier = meeting()
    later = meeting(start=datetime(2026, 11, 27, 11, 0, tzinfo=UTC), end=datetime(2026, 11, 27, 11, 30, tzinfo=UTC))

    assert len(merge_meetings([earlier, later])) == 2


def test_personal_links_merge_on_host_path_and_start():
    left = meeting(
        zoom=zoom(
            url="https://lse.zoom.us/my/rami",
            meeting_id=None,
            passcode=None,
            kind="personal",
        )
    )
    right = meeting(
        zoom=zoom(
            url="https://LSE.zoom.us/my/rami/",
            meeting_id=None,
            passcode="123456",
            kind="personal",
        ),
        refs=(CalendarRef("icloud", "home", "Home", "i1"),),
    )

    merged = merge_meetings([left, right])

    assert len(merged) == 1
    assert merged[0].zoom is not None
    assert merged[0].zoom.passcode == "123456"


def test_different_personal_links_do_not_merge():
    one = meeting(
        zoom=zoom(url="https://lse.zoom.us/my/rami", meeting_id=None, passcode=None, kind="personal")
    )
    other = meeting(
        zoom=zoom(url="https://lse.zoom.us/my/ada", meeting_id=None, passcode=None, kind="personal")
    )

    assert len(merge_meetings([one, other])) == 2


def test_events_without_a_zoom_link_are_not_merged_on_title():
    lunch = meeting(title="Lunch", zoom=None)
    again = meeting(title="Lunch", zoom=None, refs=(CalendarRef("icloud", "home", "Home", "i1"),))

    assert len(merge_meetings([lunch, again])) == 2
