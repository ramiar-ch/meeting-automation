from pathlib import Path

import pytest

from zoom_scheduler.config import load_settings, save_settings
from zoom_scheduler.errors import ConfigError

KEY_ORDER = [
    "poll_interval_minutes",
    "lookahead_days",
    "join_lead_minutes",
    "notify_lead_minutes",
    "leave_grace_minutes",
    "hard_cap_hours",
    "late_join_remaining_fraction",
    "overlap_strategy",
    "opt_out_keyword",
    "exclude_calendar_name_patterns",
    "log_path",
    "tick_seconds",
    "state_path",
    "notifications_enabled",
    "joiner",
    "google",
    "icloud",
]


def _sample() -> dict:
    return {
        "lookahead_days": 3,
        "timezone": "Europe/London",
        "overlap_strategy": "switch_on_start",
        "notifications_enabled": False,
        "exclude_calendar_name_patterns": ["(?i)holiday"],
        "google": {"enabled": True, "mode": "ids", "calendar_ids": ["primary"]},
        "icloud": {"enabled": False, "calendar_names": ["Home"]},
    }


def test_save_round_trips_through_load_settings(tmp_path: Path):
    path = tmp_path / "config.yaml"
    saved = save_settings(path, _sample())

    assert load_settings(path) == saved
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# The Zoom scheduler window manages this file.\n")
    assert "# Comments are not preserved.\n" in text
    positions = [text.index(key) for key in KEY_ORDER]
    assert positions == sorted(positions)
    assert "timezone: Europe/London" in text
    assert "\nswitch_on_start" not in text or "overlap_strategy: switch_on_start" in text


def test_an_empty_timezone_is_omitted(tmp_path: Path):
    path = tmp_path / "config.yaml"
    saved = save_settings(path, {"timezone": ""})

    assert saved.timezone is None
    assert load_settings(path).timezone is None
    assert "timezone" not in path.read_text(encoding="utf-8")


def test_unknown_keys_are_rejected_and_the_file_is_not_written(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("poll_interval_minutes: 5\n", encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(ConfigError, match="Unknown config keys"):
        save_settings(path, {"timezone_name": "UTC"})

    assert path.read_bytes() == before
    assert not (tmp_path / "config.yaml.tmp").exists()


def test_bad_timezone_regex_strategy_and_bool_use_the_existing_messages(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_bytes(b"original\n")
    before = path.read_bytes()
    cases = [
        ({"timezone": "Not/AZone"}, "unknown timezone"),
        ({"exclude_calendar_name_patterns": ["("]}, "invalid pattern"),
        ({"overlap_strategy": "always"}, "overlap_strategy"),
        ({"notifications_enabled": "yes"}, "true or false"),
    ]

    for data, message in cases:
        with pytest.raises(ConfigError, match=message):
            save_settings(path, data)
        assert path.read_bytes() == before


def test_a_failed_replace_leaves_the_file_unchanged(tmp_path: Path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("lookahead_days: 4\n", encoding="utf-8")
    before = path.read_bytes()

    def fail(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr("zoom_scheduler.config.os.replace", fail)

    with pytest.raises(OSError, match="disk full"):
        save_settings(path, {"lookahead_days": 2})

    assert path.read_bytes() == before
    assert not (tmp_path / "config.yaml.tmp").exists()


def test_a_second_save_keeps_the_previous_file_as_a_backup(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text("lookahead_days: 4\n", encoding="utf-8")

    save_settings(path, {"lookahead_days": 2})

    assert (tmp_path / "config.yaml.bak").read_text(encoding="utf-8") == "lookahead_days: 4\n"
    assert load_settings(path).lookahead_days == 2
