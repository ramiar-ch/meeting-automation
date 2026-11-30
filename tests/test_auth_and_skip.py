import json
from datetime import UTC, datetime, timedelta

from tests.factories import meeting
from zoom_scheduler.cli import (
    ICLOUD_SETUP_LINES,
    auth_google,
    auth_icloud,
    run,
    skip_record,
)
from zoom_scheduler.config import Settings
from zoom_scheduler.occurrence import occurrence_key, utc_iso
from zoom_scheduler.policy import plan_meetings
from zoom_scheduler.secrets import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN


def test_skip_record_matches_the_cli_row():
    start = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    item = meeting(start=start, end=start + timedelta(minutes=30))
    plan = plan_meetings([item], Settings().policy(), start)[0]
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

    record = skip_record(plan, now)

    assert record.occurrence_key == occurrence_key(item)
    assert record.title == "Seminar"
    assert record.start_utc == utc_iso(item.start)
    assert record.leave_at_utc == utc_iso(plan.leave_at)
    assert record.created_at == utc_iso(now)


def test_auth_google_reports_a_missing_file(tmp_path):
    missing = tmp_path / "missing.json"

    result = auth_google(missing)

    assert result.code == 2
    assert result.stderr == f"Client secrets file not found: {missing}\n"
    assert result.stdout == ""


def test_the_cli_still_prints_the_missing_client_file(tmp_path, capsys):
    missing = tmp_path / "missing.json"

    assert run(["auth", "google", "--client-secrets", str(missing)]) == 2
    assert f"Client secrets file not found: {missing}" in capsys.readouterr().err


def test_auth_google_stores_credentials_without_echoing_them(tmp_path, monkeypatch):
    path = tmp_path / "client.json"
    path.write_text(
        json.dumps({"installed": {"client_id": "cid", "client_secret": "csec"}}),
        encoding="utf-8",
    )
    stored: dict[str, str] = {}

    class Credentials:
        refresh_token = "refresh-token"
        client_id = "cid"
        client_secret = "csec"

    class Flow:
        def run_local_server(self, **kwargs):
            assert kwargs["timeout_seconds"] is None
            assert kwargs["port"] == 0
            return Credentials()

    monkeypatch.setattr(
        "zoom_scheduler.cli.InstalledAppFlow.from_client_config",
        lambda data, scopes: Flow(),
    )
    monkeypatch.setattr("zoom_scheduler.cli.set_secret", lambda name, value: stored.__setitem__(name, value))

    result = auth_google(path)

    assert result.code == 0
    assert "Stored Google Calendar credentials in" in result.stdout
    assert "calendar.readonly" in result.stdout
    assert "not saved" in result.stdout
    assert "refresh-token" not in result.stdout
    assert "csec" not in result.stdout
    assert stored[GOOGLE_REFRESH_TOKEN] == "refresh-token"
    assert stored[GOOGLE_CLIENT_ID] == "cid"
    assert stored[GOOGLE_CLIENT_SECRET] == "csec"


def test_auth_google_keeps_the_missing_refresh_token_message(tmp_path, monkeypatch):
    path = tmp_path / "client.json"
    path.write_text(
        json.dumps({"installed": {"client_id": "cid", "client_secret": "csec"}}),
        encoding="utf-8",
    )

    class Credentials:
        refresh_token = ""
        client_id = "cid"
        client_secret = "csec"

    class Flow:
        def run_local_server(self, **kwargs):
            return Credentials()

    monkeypatch.setattr(
        "zoom_scheduler.cli.InstalledAppFlow.from_client_config",
        lambda data, scopes: Flow(),
    )

    result = auth_google(path)

    assert result.code == 2
    assert "Google did not return a refresh token." in result.stderr
    assert "https://myaccount.google.com/permissions" in result.stderr


def test_auth_google_reports_a_timeout(tmp_path, monkeypatch):
    from google_auth_oauthlib.flow import WSGITimeoutError

    path = tmp_path / "client.json"
    path.write_text(
        json.dumps({"installed": {"client_id": "cid", "client_secret": "csec"}}),
        encoding="utf-8",
    )

    class Flow:
        def run_local_server(self, **kwargs):
            assert kwargs["timeout_seconds"] == 300
            raise WSGITimeoutError("Timed out waiting for response from authorization server")

    monkeypatch.setattr(
        "zoom_scheduler.cli.InstalledAppFlow.from_client_config",
        lambda data, scopes: Flow(),
    )

    result = auth_google(path, timeout_seconds=300)

    assert result.code == 2
    assert "Timed out waiting for response from authorization server" in result.stderr


def test_auth_icloud_stores_both_values_and_rejects_a_blank(monkeypatch):
    stored: dict[str, str] = {}
    monkeypatch.setattr("zoom_scheduler.cli.set_secret", lambda name, value: stored.__setitem__(name, value))

    blank = auth_icloud("  ", "secret")
    assert blank.code == 2
    assert "Apple ID" in blank.stderr
    assert "secret" not in blank.stderr

    saved = auth_icloud("me@icloud.com", "app-pass")
    assert saved.code == 0
    assert "Stored iCloud CalDAV credentials in" in saved.stdout
    assert "app-pass" not in saved.stdout
    assert stored == {"icloud_apple_id": "me@icloud.com", "icloud_app_password": "app-pass"}


def test_icloud_help_lines_are_the_cli_text():
    assert ICLOUD_SETUP_LINES == (
        "Create an app-specific password at https://account.apple.com",
        "Sign-In and Security → App-Specific Passwords.",
    )


def test_skip_record_uses_the_meeting_end_when_leave_is_absent():
    start = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    item = meeting(title="Away", start=start, end=start + timedelta(hours=8), all_day=True, zoom=None)
    plan = plan_meetings([item], Settings().policy(), start)[0]
    assert plan.leave_at is None

    record = skip_record(plan, start)

    assert record.leave_at_utc == utc_iso(item.end)
