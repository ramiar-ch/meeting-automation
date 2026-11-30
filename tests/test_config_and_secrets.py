import os
import stat
from pathlib import Path

import pytest

from zoom_scheduler.config import find_config, load_settings, settings_from_dict
from zoom_scheduler.errors import ConfigError
from zoom_scheduler.secrets import (
    GOOGLE_REFRESH_TOKEN,
    env_var,
    get_secret,
    redact,
    secrets_path,
    set_secret,
)

ROOT = Path(__file__).resolve().parents[1]


def test_repo_config_matches_the_spec_defaults():
    settings = load_settings(ROOT / "config.yaml")

    assert settings.join_lead_minutes == 1
    assert settings.notify_lead_minutes == 5
    assert settings.leave_grace_minutes == 5
    assert settings.hard_cap_hours == 3
    assert settings.late_join_remaining_fraction == 0.5
    assert settings.overlap_strategy == "finish_current"
    assert settings.opt_out_keyword == "#nojoin"
    assert settings.poll_interval_minutes == 5
    assert settings.tick_seconds == 15
    assert settings.notifications_enabled is True
    assert settings.joiner == "dry_run"
    assert settings.state_path == "~/Library/Application Support/zoom-scheduler/state.db"
    assert settings.google_enabled is True
    assert settings.icloud_enabled is True
    policy = settings.policy()
    assert policy.join_lead.total_seconds() == 60
    assert policy.hard_cap.total_seconds() == 3 * 3600


def test_unknown_key_and_bad_strategy_are_rejected():
    with pytest.raises(ConfigError, match="Unknown"):
        settings_from_dict({"timezone_name": "UTC"})
    with pytest.raises(ConfigError, match="overlap_strategy"):
        settings_from_dict({"overlap_strategy": "always"})
    with pytest.raises(ConfigError, match="joiner"):
        settings_from_dict({"joiner": "zoom"})


def test_find_config_prefers_the_explicit_path(tmp_path, monkeypatch):
    explicit = tmp_path / "custom.yaml"
    explicit.write_text("lookahead_days: 2\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert find_config(explicit) == explicit
    assert load_settings(explicit).lookahead_days == 2


def test_environment_overrides_the_secrets_file(tmp_path, monkeypatch):
    file_path = tmp_path / "secrets.yaml"
    monkeypatch.setenv("ZOOM_SCHED_SECRETS", str(file_path))
    set_secret(GOOGLE_REFRESH_TOKEN, "from-file")
    monkeypatch.setenv(env_var("google_refresh_token"), "from-env")

    assert get_secret("google_refresh_token") == "from-env"


def test_the_secrets_file_is_used_when_the_environment_is_empty(tmp_path, monkeypatch):
    file_path = tmp_path / "secrets.yaml"
    monkeypatch.setenv("ZOOM_SCHED_SECRETS", str(file_path))
    monkeypatch.delenv(env_var("google_refresh_token"), raising=False)
    set_secret(GOOGLE_REFRESH_TOKEN, "file-token")

    assert get_secret("google_refresh_token") == "file-token"
    mode = stat.S_IMODE(file_path.stat().st_mode)
    assert mode == 0o600
    assert "file-token" not in (ROOT / "config.yaml").read_text()


def test_set_secret_writes_only_known_keys(tmp_path, monkeypatch):
    file_path = tmp_path / "secrets.yaml"
    monkeypatch.setenv("ZOOM_SCHED_SECRETS", str(file_path))
    set_secret(GOOGLE_REFRESH_TOKEN, "token-a")
    set_secret("google_client_id", "cid")
    loaded = file_path.read_text(encoding="utf-8")
    assert "google_client_id" in loaded
    assert "google_refresh_token" in loaded
    assert secrets_path() == file_path


def test_redact_hides_secret_values():
    assert redact("token env-token leaked", "env-token") == "token *** leaked"