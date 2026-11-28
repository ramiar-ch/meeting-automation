"""Daemon ticks against a fake clock, a fake calendar, and a temp database."""

from datetime import UTC, datetime, timedelta

from tests.factories import meeting, zoom
from zoom_scheduler.calendar_sources.collect import FetchReport, SourceReport
from zoom_scheduler.config import Settings
from zoom_scheduler.daemon import Daemon
from zoom_scheduler.joiners.dry_run import DryRunJoiner
from zoom_scheduler.notifier.null import NullNotifier
from zoom_scheduler.occurrence import occurrence_key, utc_iso
from zoom_scheduler.state import Skip, State


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 1, hour, minute, tzinfo=UTC)


def _item(title: str, meeting_id: str, start: datetime, end: datetime):
    return meeting(
        title=title,
        start=start,
        end=end,
        zoom=zoom(meeting_id=meeting_id, url=f"https://zoom.us/j/{meeting_id}?pwd=secret-pass"),
    )


class Feed:
    def __init__(self, meetings):
        self.meetings = list(meetings)
        self.sources = None
        self.calls = 0

    def __call__(self, settings, start, end):
        self.calls += 1
        if self.sources is None:
            sources = (SourceReport("google", True, ("Work",), len(self.meetings)),)
        else:
            sources = self.sources
        return FetchReport(tuple(self.meetings), tuple(sources))


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


def _settings(tmp_path, **overrides) -> Settings:
    data = dict(
        tick_seconds=15,
        poll_interval_minutes=5,
        lookahead_days=7,
        state_path=str(tmp_path / "state.db"),
        log_path=str(tmp_path / "scheduler.log"),
        notifications_enabled=False,
        timezone="UTC",
        google_enabled=True,
        icloud_enabled=False,
        joiner="dry_run",
        overlap_strategy="finish_current",
    )
    data.update(overrides)
    return Settings(**data)


def _daemon(tmp_path, feed, clock, **overrides):
    settings = _settings(tmp_path, **overrides)
    notifier = NullNotifier()
    joiner = DryRunJoiner()
    daemon = Daemon(
        settings,
        joiner=joiner,
        notifier=notifier,
        state=State(settings.state_path),
        fetch=feed,
        clock=clock,
    )
    return daemon, joiner, notifier


def test_tick_twice_joins_once_and_a_restart_does_not_join_again(tmp_path, caplog):
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    feed = Feed([item])
    clock = Clock(_at(9, 10))
    daemon, joiner, notifier = _daemon(tmp_path, feed, clock)
    daemon.poll(clock.now)
    daemon.tick(clock.now)
    daemon.tick(clock.now)

    assert len(joiner.joined) == 1
    assert notifier.messages == []
    assert "NOTIFY_MISSED" in caplog.text
    assert "JOIN_DRY" in caplog.text
    assert "late=true" in caplog.text
    assert "secret-pass" not in caplog.text

    restarted, again, _notifier = _daemon(tmp_path, feed, clock)
    restarted.bootstrap()
    restarted.tick(clock.now)

    assert again.joined == []
    assert again.current() is not None
    assert again.current().title == "Seminar"


def test_wake_into_a_window_joins_late_and_logs_the_gap(tmp_path, caplog):
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    feed = Feed([item])
    clock = Clock(_at(8))
    daemon, joiner, notifier = _daemon(tmp_path, feed, clock)
    calls = {"n": 0}

    def sleep(_seconds: float) -> None:
        if calls["n"] == 0:
            calls["n"] = 1
            clock.advance(hours=1, minutes=10)
        else:
            daemon.request_stop()

    daemon._sleep_fn = sleep
    assert daemon.serve() == 0
    assert "WAKE_DETECTED" in caplog.text
    assert len(joiner.joined) == 1
    assert notifier.messages == []
    assert feed.calls == 2


def test_jumping_past_leave_while_active_leaves(tmp_path):
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    feed = Feed([item])
    clock = Clock(_at(9, 10))
    daemon, joiner, _notifier = _daemon(tmp_path, feed, clock)
    daemon.poll(clock.now)
    daemon.tick(clock.now)
    daemon.tick(_at(9, 40))

    assert [reason for _meeting, reason in joiner.left] == ["scheduled_end"]

    feed.meetings = []
    daemon.poll(_at(9, 20))
    # The plan is gone, but the stored leave time has not arrived yet: this is a removal.
    # Re-join first so the active meeting is the one that disappears.
    fresh, joiner, _notifier = _daemon(tmp_path / "other", feed, clock)
    feed.meetings = [item]
    fresh.poll(_at(9, 10))
    fresh.tick(_at(9, 10))
    feed.meetings = []
    fresh.poll(_at(9, 20))
    fresh.tick(_at(9, 20))
    assert [reason for _meeting, reason in joiner.left] == ["removed"]


def test_end_time_extended_leaves_at_the_new_time(tmp_path):
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    longer = _item("Seminar", "111", _at(9), _at(10))
    feed = Feed([item])
    clock = Clock(_at(9, 10))
    daemon, joiner, _notifier = _daemon(tmp_path, feed, clock)
    daemon.poll(clock.now)
    daemon.tick(clock.now)
    feed.meetings = [longer]
    daemon.poll(_at(9, 20))
    daemon.tick(_at(9, 40))

    assert joiner.left == []
    assert joiner.current() is not None

    daemon.tick(_at(10, 6))
    assert [reason for _meeting, reason in joiner.left] == ["scheduled_end"]


def test_a_slight_move_is_adopted_without_a_second_join(tmp_path, caplog):
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    moved = _item("Seminar", "111", _at(9, 2), _at(9, 32))
    feed = Feed([item])
    clock = Clock(_at(9, 10))
    daemon, joiner, _notifier = _daemon(tmp_path, feed, clock)
    daemon.poll(clock.now)
    daemon.tick(clock.now)
    feed.meetings = [moved]
    daemon.poll(_at(9, 12))
    daemon.tick(_at(9, 12))

    assert len(joiner.joined) == 1
    assert joiner.left == []
    assert joiner.current() is not None
    assert joiner.current().start == moved.start
    assert "ADOPT" in caplog.text


def test_finish_current_and_switch_on_start(tmp_path):
    first = _item("First", "111", _at(9), _at(9, 30))
    second = _item("Second", "222", _at(9, 10), _at(9, 40))
    feed = Feed([first, second])

    finish, finisher, notices = _daemon(tmp_path, feed, Clock(_at(8, 59)))
    finish.poll(_at(8, 59))
    finish.tick(_at(8, 59))
    assert [item.title for item in finisher.joined] == ["First"]
    finish.tick(_at(9, 9))
    assert len(finisher.joined) == 1
    overlap = [body for title, body in notices.messages if title == "Overlapping Zoom meetings"]
    assert len(overlap) == 1
    finish.tick(_at(9, 10))
    assert len([body for title, body in notices.messages if title == "Overlapping Zoom meetings"]) == 1
    finish.tick(_at(9, 35))
    assert [item.title for item in finisher.joined] == ["First", "Second"]

    feed = Feed([first, second])
    switch, switcher, switch_notes = _daemon(
        tmp_path / "switch",
        feed,
        Clock(_at(8, 59)),
        overlap_strategy="switch_on_start",
    )
    switch.poll(_at(8, 59))
    switch.tick(_at(8, 59))
    switch.tick(_at(9, 9))
    assert [item.title for item in switcher.joined] == ["First", "Second"]
    assert switcher.left[0][1] == f"switched_to:{occurrence_key(second)}"
    assert len([title for title, _body in switch_notes.messages if title == "Overlapping Zoom meetings"]) == 1
    switch.tick(_at(9, 12))
    assert len(switcher.joined) == 2
    assert len([title for title, _body in switch_notes.messages if title == "Overlapping Zoom meetings"]) == 1


def test_three_meeting_chain_under_finish_current(tmp_path):
    first = _item("First", "111", _at(10), _at(10, 30))
    second = _item("Second", "222", _at(10, 20), _at(10, 50))
    third = _item("Third", "333", _at(10, 40), _at(11, 10))
    feed = Feed([first, second, third])
    daemon, joiner, notifier = _daemon(tmp_path, feed, Clock(_at(9, 59)))
    daemon.poll(_at(9, 50))
    daemon.tick(_at(9, 59))
    daemon.tick(_at(10, 19))
    daemon.tick(_at(10, 35))
    daemon.tick(_at(10, 39))
    daemon.tick(_at(10, 55))
    daemon.tick(_at(11, 15))

    assert [item.title for item in joiner.joined] == ["First", "Second", "Third"]
    conflicts = [body for title, body in notifier.messages if title == "Overlapping Zoom meetings"]
    assert len(conflicts) == 2
    assert "First" in conflicts[0] and "Second" in conflicts[0]
    assert "Second" in conflicts[1] and "Third" in conflicts[1]


def test_skips_block_join_and_unskip_restores_it(tmp_path):
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    key = occurrence_key(item)
    feed = Feed([item])
    clock = Clock(_at(9, 10))
    daemon, joiner, _notifier = _daemon(tmp_path, feed, clock)
    daemon.poll(clock.now)
    daemon.state.add_skip(
        Skip(key, "Seminar", utc_iso(item.start), utc_iso(_at(9, 35)), utc_iso(clock.now))
    )
    daemon.tick(clock.now)
    assert joiner.joined == []

    daemon.state.remove_skip(key)
    daemon.state.clear_attendance(key)
    daemon.tick(clock.now)
    assert [item.title for item in joiner.joined] == ["Seminar"]


def test_skip_while_active_leaves(tmp_path):
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    key = occurrence_key(item)
    feed = Feed([item])
    clock = Clock(_at(9, 10))
    daemon, joiner, _notifier = _daemon(tmp_path, feed, clock)
    daemon.poll(clock.now)
    daemon.tick(clock.now)
    daemon.state.add_skip(
        Skip(key, "Seminar", utc_iso(item.start), utc_iso(_at(9, 35)), utc_iso(clock.now))
    )
    daemon.tick(clock.now)

    assert [reason for _meeting, reason in joiner.left] == ["skipped"]
    assert joiner.current() is None


def test_one_source_down_continues_and_all_down_notifies_once(tmp_path, caplog):
    item = _item("Seminar", "111", _at(9), _at(9, 30))
    feed = Feed([item])
    feed.sources = (
        SourceReport("google", True, ("Work",), 1),
        SourceReport("icloud", False, (), 0, "not authenticated"),
    )
    clock = Clock(_at(8))
    daemon, _joiner, notifier = _daemon(tmp_path, feed, clock)

    assert daemon.poll(clock.now) == 1
    assert any(plan.meeting.title == "Seminar" for plan in daemon.plans)
    assert notifier.messages == []

    feed.sources = (
        SourceReport("google", False, (), 0, "down"),
        SourceReport("icloud", False, (), 0, "down"),
    )
    assert daemon.poll(clock.now) == 2
    assert daemon.poll(clock.now) == 2
    assert any(plan.meeting.title == "Seminar" for plan in daemon.plans)
    assert len(notifier.messages) == 1
    assert "failed" in notifier.messages[0][1].casefold()

    feed.sources = (SourceReport("google", True, ("Work",), 1),)
    assert daemon.poll(clock.now) == 0
    assert daemon.poll(clock.now) == 0
    assert caplog.text.count("RECOVERED") == 1
    assert caplog.text.count("OUTAGE") == 1


def test_old_ledger_rows_are_garbage_collected(tmp_path):
    state = State(tmp_path / "state.db")
    old = datetime(2026, 1, 1, tzinfo=UTC)
    recent = datetime(2026, 1, 9, tzinfo=UTC)
    state.record("old", "join", old, "", old)
    state.record("recent", "join", recent, "", recent)
    state.add_skip(Skip("old", "Old", utc_iso(old), utc_iso(old), utc_iso(old)))
    state.add_skip(Skip("recent", "Recent", utc_iso(recent), utc_iso(recent), utc_iso(recent)))

    state.gc(datetime(2026, 1, 10, tzinfo=UTC))

    assert state.ledger() == {("recent", "join")}
    assert [skip.occurrence_key for skip in state.skips()] == ["recent"]
    state.close()
