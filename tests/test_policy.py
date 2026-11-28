from datetime import UTC, datetime, timedelta

from tests.factories import meeting
from zoom_scheduler.policy import (
    SKIP_ALL_DAY,
    SKIP_DECLINED,
    SKIP_NO_ZOOM,
    SKIP_OPT_OUT,
    Policy,
    plan_meetings,
    visible_plans,
)


def _policy(**overrides) -> Policy:
    data = {}
    data.update(overrides)
    return Policy(**data)


def test_join_leave_and_notify_use_the_defaults():
    planned = plan_meetings(
        [meeting()],
        _policy(),
        datetime(2026, 11, 27, 8, 0, tzinfo=UTC),
    )[0]

    assert planned.skip_reason is None
    assert planned.notify_at == datetime(2026, 11, 27, 8, 54, tzinfo=UTC)
    assert planned.join_at == datetime(2026, 11, 27, 8, 59, tzinfo=UTC)
    assert planned.leave_at == datetime(2026, 11, 27, 9, 35, tzinfo=UTC)


def test_hard_cap_beats_a_long_grace_window():
    planned = plan_meetings(
        [meeting(end=datetime(2026, 11, 27, 13, 0, tzinfo=UTC))],
        _policy(),
        datetime(2026, 11, 27, 8, 0, tzinfo=UTC),
    )[0]

    assert planned.leave_at == datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


def test_opt_out_keyword_in_the_title_or_description():
    now = datetime(2026, 11, 27, 8, 0, tzinfo=UTC)
    titled = plan_meetings([meeting(title="Social #NoJoin")], _policy(), now)[0]
    described = plan_meetings([meeting(description="skip this\n#nojoin")], _policy(), now)[0]

    assert titled.skip_reason == SKIP_OPT_OUT
    assert described.skip_reason == SKIP_OPT_OUT
    assert titled.join_at is None


def test_declined_all_day_and_missing_link_are_skipped():
    now = datetime(2026, 11, 27, 8, 0, tzinfo=UTC)
    plans = plan_meetings(
        [
            meeting(declined=True),
            meeting(all_day=True, end=datetime(2026, 11, 28, 0, 0, tzinfo=UTC)),
            meeting(zoom=None, title="Lunch"),
        ],
        _policy(),
        now,
    )

    assert [plan.skip_reason for plan in plans] == [SKIP_DECLINED, SKIP_ALL_DAY, SKIP_NO_ZOOM]


def test_late_start_still_joins_and_says_so():
    item = meeting(end=datetime(2026, 11, 27, 10, 0, tzinfo=UTC))
    early = plan_meetings([item], _policy(), datetime(2026, 11, 27, 9, 10, tzinfo=UTC))[0]
    late = plan_meetings([item], _policy(), datetime(2026, 11, 27, 9, 40, tzinfo=UTC))[0]

    assert early.skip_reason is None
    assert early.notes == ("in progress",)
    assert late.skip_reason is None
    assert late.notes == ("in progress, under half remaining; still join",)


def test_overlapping_meetings_are_flagged_and_not_dropped():
    from tests.factories import zoom

    first = meeting(title="First", end=datetime(2026, 11, 27, 10, 0, tzinfo=UTC))
    second = meeting(
        title="Second",
        start=datetime(2026, 11, 27, 10, 0, tzinfo=UTC),
        end=datetime(2026, 11, 27, 11, 0, tzinfo=UTC),
        zoom=zoom(meeting_id="99999999999", url="https://lse.zoom.us/j/99999999999"),
    )
    plans = plan_meetings(
        [first, second],
        _policy(),
        datetime(2026, 11, 27, 8, 0, tzinfo=UTC),
    )

    assert all(plan.skip_reason is None for plan in plans)
    assert all(any("overlaps" in note for note in plan.notes) for plan in plans)
    assert plans[0].join_at == datetime(2026, 11, 27, 8, 59, tzinfo=UTC)
    assert plans[1].join_at == datetime(2026, 11, 27, 9, 59, tzinfo=UTC)


def test_meetings_that_only_share_a_gap_are_not_overlaps():
    first = meeting(end=datetime(2026, 11, 27, 9, 30, tzinfo=UTC))
    from tests.factories import zoom

    second = meeting(
        title="Later",
        start=datetime(2026, 11, 27, 9, 40, tzinfo=UTC),
        end=datetime(2026, 11, 27, 10, 0, tzinfo=UTC),
        zoom=zoom(meeting_id="99999999999", url="https://zoom.us/j/99999999999"),
    )
    plans = plan_meetings([first, second], _policy(), datetime(2026, 11, 27, 8, 0, tzinfo=UTC))

    assert all(plan.notes == () for plan in plans)


def test_visible_plans_hide_events_without_a_zoom_link_and_finished_ones():
    now = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    from tests.factories import zoom

    plans = plan_meetings(
        [
            meeting(title="Done", end=datetime(2026, 11, 27, 10, 0, tzinfo=UTC)),
            meeting(title="Lunch", zoom=None),
            meeting(
                title="Still on",
                start=datetime(2026, 11, 27, 12, 30, tzinfo=UTC),
                end=datetime(2026, 11, 27, 13, 0, tzinfo=UTC),
                zoom=zoom(meeting_id="88888888888", url="https://zoom.us/j/88888888888"),
            ),
            meeting(title="Declined later", declined=True, start=datetime(2026, 11, 27, 15, 0, tzinfo=UTC), end=datetime(2026, 11, 27, 16, 0, tzinfo=UTC)),
        ],
        _policy(),
        now,
    )
    visible = visible_plans(plans, now, now + timedelta(days=1))

    assert [plan.meeting.title for plan in visible] == ["Still on", "Declined later"]
