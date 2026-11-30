from datetime import UTC, datetime, timedelta
from pathlib import Path

from tests.factories import meeting, zoom
from zoom_scheduler.config import Settings
from zoom_scheduler.gui.daemon_control import ProcessState
from zoom_scheduler.gui.viewmodel import (
    ALREADY_RUNNING,
    PRACTICE_MODE,
    config_path_for_launch,
    credentials_present,
    field_for_config_error,
    google_connected,
    home_view,
    icloud_connected,
    icloud_help,
    schedule_page,
    settings_form_data,
    settings_saved_banner,
    settings_sections,
    skip_effect,
)
from zoom_scheduler.models import CalendarRef
from zoom_scheduler.policy import plan_meetings
from zoom_scheduler.secrets import GOOGLE_SECRET_NAMES, ICLOUD_SECRET_NAMES

SECRET = "secret-pass"
NOW = datetime(2026, 11, 28, 17, 0, 12, tzinfo=UTC)


def _settings() -> Settings:
    return Settings(timezone="UTC", icloud_enabled=False)


def _text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (tuple, list)):
        return "\n".join(_text(item) for item in value)
    if hasattr(value, "__dataclass_fields__"):
        return "\n".join(_text(getattr(value, name)) for name in value.__dataclass_fields__)
    return ""


def test_home_with_no_snapshot_says_nothing_has_been_checked():
    view = home_view(
        None,
        settings=_settings(),
        now=NOW,
        updated_at=None,
        read_failed=False,
        process=ProcessState(),
    )

    assert view.running_line == "Not running."
    assert view.last_check == "Has not checked yet."
    assert view.active_line == "Not in a meeting."
    assert view.practice_line == ""
    assert view.start_enabled is True
    assert view.stop_enabled is False
    assert view.actions == ()


def test_home_shows_the_practice_sentence_only_while_running_in_dry_run():
    snapshot = {
        "last_poll_at": "2026-11-28T17:00:00Z",
        "outage": False,
        "sources": [{"source": "google", "ok": True, "detail": "", "hint": "", "meeting_count": 3}],
        "active": {
            "key": "123@2026-11-28T18:00Z",
            "title": "Seminar",
            "leave_at": "2026-11-28T18:05:00Z",
            "zoom": {"url": f"https://zoom.us/j/123?pwd={SECRET}", "passcode": SECRET, "meeting_id": "123"},
        },
        "planned_actions": [
            {"key": f"k{i}", "action": "notify", "at": "2026-11-28T17:55:00Z", "title": f"Meeting {i}"}
            for i in range(11)
        ],
        "plans": [{"zoom": {"passcode": SECRET, "url": f"https://zoom.us/j/9?pwd={SECRET}"}}],
    }

    view = home_view(
        snapshot,
        settings=_settings(),
        now=NOW,
        updated_at=NOW,
        read_failed=False,
        process=ProcessState(phase="running", owns=True),
    )

    assert view.running_line == "Checking calendars"
    assert view.practice_line == PRACTICE_MODE
    assert view.last_check == "Last check: 2026-11-28 17:00:00 (12s ago)"
    assert view.sources == ("Google: Working, 3 events.",)
    assert "Seminar would stay until" in view.active_line
    assert view.active_line.endswith("18:05.")
    assert len(view.actions) == 11
    assert view.actions[0] == "Notify Meeting 0 at 17:55"
    assert SECRET not in _text(view)
    assert "pwd=" not in _text(view)
    assert view.start_enabled is False
    assert view.stop_enabled is True


def test_a_failed_read_keeps_wording_and_shows_when_it_was_updated():
    view = home_view(
        {"last_poll_at": "2026-11-28T16:00:00Z", "sources": [], "planned_actions": []},
        settings=_settings(),
        now=NOW,
        updated_at=datetime(2026, 11, 28, 17, 0, 0, tzinfo=UTC),
        read_failed=True,
        process=ProcessState(),
    )

    assert view.stale_line == "Updated 12s ago."
    assert view.last_check.startswith("Last check:")
    assert "sqlite" not in _text(view).lower()


def test_home_redacts_a_passcode_in_the_process_tail():
    view = home_view(
        None,
        settings=_settings(),
        now=NOW,
        updated_at=None,
        read_failed=False,
        process=ProcessState(
            phase="failed",
            exit_code=2,
            stderr_tail=f"zoom-scheduler is already running\nhttps://zoom.us/j/1?pwd={SECRET}",
            already_running_exit=True,
        ),
    )

    assert view.notice == ALREADY_RUNNING
    assert SECRET not in _text(view)


def test_outage_and_a_failed_source_use_plain_words():
    view = home_view(
        {
            "last_poll_at": "2026-11-28T17:00:00Z",
            "outage": True,
            "sources": [
                {
                    "source": "icloud",
                    "ok": False,
                    "detail": "not authenticated",
                    "hint": "zoom-scheduler auth icloud",
                    "meeting_count": 0,
                }
            ],
            "planned_actions": [],
        },
        settings=_settings(),
        now=NOW,
        updated_at=NOW,
        read_failed=False,
        process=ProcessState(phase="external"),
    )

    assert view.outage_line == "All calendars failed. Still using the last schedule."
    assert view.sources == ("iCloud: Not working. not authenticated zoom-scheduler auth icloud",)
    assert view.notice == ALREADY_RUNNING
    assert view.start_enabled is False
    assert view.practice_line == PRACTICE_MODE


def test_schedule_rows_group_by_day_and_hide_passcodes_until_reveal():
    start = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)
    later = start + timedelta(days=1)
    seminar = meeting(
        title="Seminar",
        start=start,
        end=start + timedelta(minutes=30),
        zoom=zoom(),
        refs=(
            CalendarRef("google", "primary", "Work", "a"),
            CalendarRef("icloud", "home", "Home", "b"),
        ),
    )
    declined = meeting(
        title="Declined",
        start=start + timedelta(hours=2),
        end=start + timedelta(hours=3),
        declined=True,
    )
    all_day = meeting(
        title="Holiday",
        start=start,
        end=start + timedelta(days=1),
        all_day=True,
    )
    opted = meeting(
        title="Workshop #nojoin",
        start=later,
        end=later + timedelta(minutes=30),
    )
    personal = meeting(
        title="Office hours",
        start=later + timedelta(hours=2),
        end=later + timedelta(hours=3),
        zoom=zoom(url="https://zoom.us/my/rami", meeting_id=None, passcode=None, kind="personal"),
    )
    settings = _settings()
    plans = plan_meetings([seminar, declined, all_day, opted, personal], settings.policy(), NOW)
    skipped = set()
    page = schedule_page(plans, skipped, settings, reveal=False, running=True)

    assert len(page.groups) == 2
    assert all(row.day == page.groups[0].day for row in page.groups[0].rows)
    flat = _text(page)
    assert SECRET not in flat
    assert "pwd=" not in flat
    seminar_row = page.groups[0].rows[0]
    assert seminar_row.title == "Seminar"
    assert seminar_row.status == "Will join."
    assert seminar_row.passcode_line == "Has a passcode."
    assert seminar_row.revealed_passcode == ""
    assert seminar_row.open_line == "By meeting id"
    assert seminar_row.calendars == "google:Work, icloud:Home"
    assert seminar_row.button == "Skip"
    assert "notify " in seminar_row.times
    assert page.footnote.startswith("This list was just read")
    statuses = [row.status for group in page.groups for row in group.rows]
    assert "You declined" in statuses
    assert "All-day" in statuses
    assert "Marked don't join" in statuses
    declined_row = next(row for group in page.groups for row in group.rows if row.title == "Declined")
    assert declined_row.times == ""
    personal_row = next(row for group in page.groups for row in group.rows if row.title == "Office hours")
    assert personal_row.open_line == "By opening the link."
    assert personal_row.passcode_line == "No passcode."

    revealed = schedule_page(plans, skipped, settings, reveal=True, running=False)
    shown = _text(revealed)
    assert SECRET in shown
    assert "pwd=" in shown
    assert revealed.footnote == ""


def test_schedule_badges_for_overlap_and_a_meeting_already_under_way():
    start = datetime(2026, 11, 28, 16, 0, tzinfo=UTC)
    first = meeting(title="First", start=start, end=start + timedelta(hours=2), zoom=zoom(meeting_id="111"))
    second = meeting(
        title="Second",
        start=start + timedelta(minutes=30),
        end=start + timedelta(hours=2),
        zoom=zoom(meeting_id="222", url="https://zoom.us/j/222"),
    )
    settings = _settings()
    now = start + timedelta(minutes=80)
    plans = plan_meetings([first, second], settings.policy(), now)
    page = schedule_page(plans, set(), settings, reveal=False, running=False)
    first_row = page.groups[0].rows[0]

    assert "Overlaps" in first_row.badges
    assert "Already started" in first_row.badges
    assert first_row.still_join == "It will still join."
    assert "stay until the current one ends" in first_row.overlap_line


def test_a_user_skip_wins_the_status_line():
    start = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)
    item = meeting(start=start, end=start + timedelta(minutes=30))
    settings = _settings()
    plan = plan_meetings([item], settings.policy(), NOW)[0]
    from zoom_scheduler.occurrence import occurrence_key

    page = schedule_page([plan], {occurrence_key(item)}, settings, reveal=False, running=True)
    row = page.groups[0].rows[0]

    assert row.status == "Skipped by you"
    assert row.button == "Restore"
    assert skip_effect(running=True, tick_seconds=15) == (
        "Applies at the scheduler's next check, within 15 seconds."
    )
    assert skip_effect(running=False, tick_seconds=15) == "Saved. Takes effect when the scheduler starts."


def test_settings_wording_and_where_a_config_error_belongs():
    sections = settings_sections(Path("/tmp/zoom-scheduler-config.yaml"))
    advanced = sections[-1]

    assert advanced.title == "Advanced"
    assert advanced.advanced is True
    assert any(control.key == "exclude_calendar_name_patterns" for control in advanced.controls)
    joiner = next(control for control in advanced.controls if control.key == "joiner")
    assert joiner.read_only is True
    assert joiner.label == "Practice mode (Zoom is not opened)"
    overlap = next(section for section in sections if section.title == "Overlaps").controls[0]
    assert overlap.choices[0] == ("finish_current", "Staying in the current meeting until it ends.")
    assert overlap.choices[1][1] == "Switching to the one that is starting."
    notify = sections[0].controls[0]
    assert notify.minimum == 0
    assert settings_saved_banner(running=True, owns=True) == (
        "Saved. The running scheduler still uses the old settings."
    )
    assert "where it was started" in settings_saved_banner(running=True, owns=False)
    assert field_for_config_error("unknown timezone Not/AZone") == "timezone"
    assert field_for_config_error("exclude_calendar_name_patterns has an invalid pattern '('") == (
        "exclude_calendar_name_patterns"
    )
    assert field_for_config_error("overlap_strategy must be one of: finish_current, switch_on_start") == (
        "overlap_strategy"
    )
    assert field_for_config_error("notifications_enabled must be true or false") == "notifications_enabled"


def test_form_data_round_trips_and_a_blank_timezone_stays_blank():
    settings = Settings(timezone=None, opt_out_keyword="#nojoin")
    data = settings_form_data(settings)

    assert data["timezone"] == ""
    assert data["joiner"] == "dry_run"
    assert data["google"]["enabled"] is True


def test_connection_labels_do_not_carry_secret_values():
    secret = "super-secret-token"
    present = credentials_present(GOOGLE_SECRET_NAMES, lambda name: secret)
    assert present == {name: True for name in GOOGLE_SECRET_NAMES}
    assert secret not in repr(present)
    assert google_connected(present) == "Connected"
    assert icloud_connected({name: False for name in ICLOUD_SECRET_NAMES}) == "Not connected."
    assert "account.apple.com" in icloud_help()


def test_launch_config_uses_an_absolute_fallback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ZOOM_SCHED_CONFIG", raising=False)
    fallback = config_path_for_launch(None)

    assert fallback.is_absolute()
    assert fallback == (Path.home() / ".config" / "zoom-scheduler" / "config.yaml").resolve()

    explicit = tmp_path / "custom.yaml"
    assert config_path_for_launch(explicit) == explicit.resolve()
