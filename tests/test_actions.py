"""Pure decisions: what a tick should do, with no clock and no database."""

from datetime import UTC, datetime, timedelta

from tests.factories import meeting, zoom
from zoom_scheduler.actions import Active, conflict_identity, due_actions
from zoom_scheduler.events import Bus
from zoom_scheduler.occurrence import occurrence_key
from zoom_scheduler.policy import Policy, plan_meetings


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 1, hour, minute, tzinfo=UTC)


def _item(title: str, meeting_id: str, start: datetime, end: datetime):
    return meeting(
        title=title,
        start=start,
        end=end,
        zoom=zoom(meeting_id=meeting_id, url=f"https://zoom.us/j/{meeting_id}?pwd=secret-pass"),
    )


def _plans(*items, now: datetime | None = None):
    return plan_meetings(list(items), Policy(), now or _at(8))


def test_occurrence_key_uses_the_meeting_id_and_utc_minute_not_the_title():
    start = datetime(2026, 12, 1, 14, 0, 45, tzinfo=UTC)
    first = meeting(title="Seminar", start=start, end=start + timedelta(minutes=30))
    renamed = meeting(title="Renamed", start=start, end=start + timedelta(minutes=30))

    assert occurrence_key(first) == "12345678901@2026-12-01T14:00Z"
    assert occurrence_key(renamed) == occurrence_key(first)


def test_occurrence_key_without_a_meeting_id_uses_kind_host_and_path():
    target = zoom(meeting_id=None, kind="personal", url="https://zoom.us/my/Rami", passcode=None)
    start = _at(14)
    item = meeting(title="Office hours", start=start, end=start + timedelta(minutes=30), zoom=target)

    assert occurrence_key(item) == "personal:zoom.us/my/rami@2026-12-01T14:00Z"


def test_one_meeting_notifies_then_joins_then_leaves():
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    plans = _plans(item)
    key = occurrence_key(item)
    strategy = "finish_current"

    assert due_actions(plans, set(), None, set(), _at(8, 30), strategy) == []

    notified = due_actions(plans, set(), None, set(), _at(8, 54), strategy)
    assert [due.kind for due in notified] == ["notify"]
    assert notified[0].key == key

    joined = due_actions(plans, {(key, "notify")}, None, set(), _at(8, 59), strategy)
    assert [due.kind for due in joined] == ["join"]

    active = Active(key, "111", plans[0].leave_at, item)
    left = due_actions(plans, {(key, "notify"), (key, "join")}, active, set(), _at(9, 35), strategy)
    assert [(due.kind, due.reason) for due in left] == [("leave", "scheduled_end")]


def test_a_second_tick_does_not_join_again():
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    plans = _plans(item)
    key = occurrence_key(item)
    active = Active(key, "111", plans[0].leave_at, item)
    ledger = {(key, "notify"), (key, "join")}

    assert due_actions(plans, ledger, active, set(), _at(9, 10), "finish_current") == []


def test_startup_inside_the_window_is_a_late_join_and_a_missed_notify():
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    plans = _plans(item, now=_at(9, 10))

    dues = due_actions(plans, set(), None, set(), _at(9, 10), "finish_current")

    assert [due.kind for due in dues] == ["notify_missed", "join"]


def test_a_moved_event_drops_the_old_actions():
    original = _item("Seminar", "111", _at(9), _at(9, 30))
    moved = _item("Seminar", "111", _at(11), _at(11, 30))
    old_key = occurrence_key(original)
    new_key = occurrence_key(moved)

    old = due_actions(_plans(original), set(), None, set(), _at(8, 54), "finish_current")
    new = due_actions(_plans(moved), set(), None, set(), _at(10, 54), "finish_current")

    assert old_key != new_key
    assert {due.key for due in old} == {old_key}
    assert {due.key for due in new} == {new_key}
    assert due_actions([], set(), None, set(), _at(8, 54), "finish_current") == []


def test_deleted_active_meeting_leaves():
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    plans = _plans(item)
    key = occurrence_key(item)
    active = Active(key, "111", plans[0].leave_at, item)

    dues = due_actions([], {(key, "join")}, active, set(), _at(9, 10), "finish_current")

    assert [(due.kind, due.reason) for due in dues] == [("leave", "removed")]


def test_a_slight_move_with_the_same_meeting_id_is_adopted():
    original = _item("Seminar", "111", _at(9), _at(9, 30))
    moved = _item("Seminar", "111", _at(9, 2), _at(9, 32))
    plans = _plans(moved, now=_at(9, 12))
    active = Active(occurrence_key(original), "111", _at(9, 35), original)

    dues = due_actions(plans, {(active.key, "join")}, active, set(), _at(9, 12), "finish_current")

    assert [due.kind for due in dues] == ["adopt", "notify_missed"]
    assert dues[0].key == occurrence_key(moved)
    assert not any(due.kind == "join" for due in dues)


def test_finish_current_stays_and_switch_on_start_moves():
    first = _item("First", "111", _at(9), _at(9, 30))
    second = _item("Second", "222", _at(9, 10), _at(9, 40))
    plans = _plans(first, second, now=_at(9, 15))
    now = _at(9, 15)

    stayed = due_actions(plans, set(), None, set(), now, "finish_current")
    assert [due.kind for due in stayed] == ["notify_missed", "notify_missed", "join", "conflict"]
    assert stayed[2].key == occurrence_key(first)

    switched = due_actions(plans, set(), None, set(), now, "switch_on_start")
    assert [due.kind for due in switched] == ["notify_missed", "notify_missed", "join"]
    assert switched[-1].key == occurrence_key(second)
    assert not any(due.kind == "conflict" for due in switched)


def test_one_conflict_slot_per_pair():
    first = _item("First", "111", _at(9), _at(9, 30))
    second = _item("Second", "222", _at(9, 10), _at(9, 40))
    plans = _plans(first, second)
    left, right = plans[0], plans[1]
    if left.meeting.title != "First":
        left, right = right, left
    forward = conflict_identity(left, right)
    backward = conflict_identity(right, left)

    assert forward == backward
    assert forward[1].startswith("conflict:")


def test_a_skipped_meeting_has_no_actions_and_an_active_one_leaves():
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    plans = _plans(item)
    key = occurrence_key(item)

    assert due_actions(plans, set(), None, {key}, _at(8, 59), "finish_current") == []

    active = Active(key, "111", plans[0].leave_at, item)
    dues = due_actions(plans, {(key, "join")}, active, {key}, _at(9, 10), "finish_current")
    assert [(due.kind, due.reason) for due in dues] == [("leave", "skipped")]


def test_a_handler_that_raises_does_not_escape():
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    bus = Bus()

    def explode(event):
        raise RuntimeError("boom")

    bus.subscribe(explode)
    bus.emit("meeting_joined", item, None, occurrence_key(item))
