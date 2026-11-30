from datetime import UTC, datetime, timedelta

from tests.factories import meeting
from zoom_scheduler.calendar_sources.collect import FetchReport
from zoom_scheduler.config import Settings, load_settings, save_settings
from zoom_scheduler.gui.viewmodel import (
    flat_form_values,
    load_schedule,
    restore_skip,
    settings_dict_from_form,
    store_skip,
    widget_for_config_error,
)
from zoom_scheduler.occurrence import occurrence_key
from zoom_scheduler.policy import plan_meetings
from zoom_scheduler.state import State


def _plan():
    start = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    item = meeting(start=start, end=start + timedelta(minutes=30))
    return plan_meetings([item], Settings().policy(), start)[0], start


def test_store_skip_and_restore_round_trip_the_ledger(tmp_path):
    plan, start = _plan()
    state = State(tmp_path / "state.db")
    try:
        assert store_skip(state, plan, start) is None
        assert state._lock_fd is None
        key = occurrence_key(plan.meeting)
        assert key in state.skip_keys()
        again = store_skip(state, plan, start)
        assert again is not None
        assert again.startswith("Already skipped")
        assert len(state.skips()) == 1
        state.record(key, "join", start, "", plan.leave_at)
        state.record(key, "leave", start, "", plan.leave_at)
        state.record(key, "notify", start, "", plan.leave_at)
        restore_skip(state, key)
        assert key not in state.skip_keys()
        assert (key, "join") not in state.ledger()
        assert (key, "leave") not in state.ledger()
        assert (key, "notify") in state.ledger()
    finally:
        state.close()


def test_form_values_round_trip_through_save_settings(tmp_path):
    settings = Settings(
        timezone="Europe/London",
        lookahead_days=3,
        overlap_strategy="switch_on_start",
        notifications_enabled=False,
        google_mode="ids",
        google_calendar_ids=("primary",),
        icloud_enabled=False,
        icloud_calendar_names=("Home",),
    )
    path = tmp_path / "config.yaml"
    saved = save_settings(path, settings_dict_from_form(flat_form_values(settings)))

    assert saved == settings
    assert load_settings(path) == settings
    text = path.read_text(encoding="utf-8")
    assert "secret" not in text
    assert "joiner: dry_run" in text


def test_a_blank_timezone_in_the_form_stays_the_local_zone(tmp_path):
    settings = Settings(timezone=None)
    path = tmp_path / "config.yaml"
    saved = save_settings(path, settings_dict_from_form(flat_form_values(settings)))

    assert saved.timezone is None
    assert "timezone:" not in path.read_text(encoding="utf-8")


def test_load_schedule_uses_the_upcoming_window(monkeypatch):
    seen = {}

    def fetch(settings, start, end):
        seen["start"] = start
        seen["end"] = end
        return FetchReport(meetings=(), sources=())

    monkeypatch.setattr("zoom_scheduler.gui.viewmodel.fetch_meetings", fetch)
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    plans, skipped, report = load_schedule(Settings(icloud_enabled=False), days=2, now=now)

    assert plans == []
    assert skipped == set()
    assert report.sources == ()
    assert seen["start"] == now - timedelta(minutes=1)
    assert seen["end"] == now + timedelta(days=2)


def test_config_errors_point_at_the_widget():
    assert widget_for_config_error("unknown timezone Not/AZone") == "timezone"
    assert widget_for_config_error("google.mode must be 'selected' or 'ids'") == "google_mode"
    assert widget_for_config_error("notifications_enabled must be true or false") == "notifications_enabled"
    assert widget_for_config_error("something else") is None
