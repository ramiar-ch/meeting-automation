from datetime import UTC, datetime, timedelta

from tests.factories import meeting
from zoom_scheduler.calendar_sources.collect import FetchReport, SourceReport
from zoom_scheduler.cli import run
from zoom_scheduler.config import Settings


def _soon():
    start = (datetime.now(UTC) + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    return meeting(start=start, end=start + timedelta(minutes=30))


def test_upcoming_prints_the_plan_without_the_passcode(monkeypatch, capsys):
    item = _soon()
    report = FetchReport(
        meetings=(item,),
        sources=(SourceReport("google", True, ("Work",), 1),),
    )
    monkeypatch.setattr("zoom_scheduler.cli.fetch_meetings", lambda settings, start, end: report)
    monkeypatch.setattr(
        "zoom_scheduler.cli.load_settings",
        lambda path: Settings(timezone="UTC", icloud_enabled=False, lookahead_days=7),
    )

    code = run(["upcoming", "--days", "3"])

    assert code == 0
    output = capsys.readouterr().out
    assert "Seminar" in output
    assert "notify 08:54" in output
    assert "join 08:59" in output
    assert "leave 09:35" in output
    assert "passcode yes" in output
    assert "secret-pass" not in output
    assert "pwd=" not in output
    assert "google:Work" in output


def test_upcoming_json_omits_the_passcode_unless_asked(monkeypatch, capsys):
    report = FetchReport(meetings=(_soon(),), sources=(SourceReport("google", True, ("Work",), 1),))
    monkeypatch.setattr("zoom_scheduler.cli.fetch_meetings", lambda settings, start, end: report)
    monkeypatch.setattr(
        "zoom_scheduler.cli.load_settings",
        lambda path: Settings(timezone="UTC", icloud_enabled=False),
    )

    assert run(["upcoming", "--json"]) == 0
    hidden = capsys.readouterr().out
    assert "secret-pass" not in hidden
    assert '"has_passcode": true' in hidden

    assert run(["upcoming", "--json", "--show-passcodes"]) == 0
    revealed = capsys.readouterr().out
    assert "secret-pass" in revealed


def test_upcoming_fails_when_neither_calendar_is_authenticated(monkeypatch, capsys):
    monkeypatch.setattr("zoom_scheduler.secrets.keyring.get_password", lambda service, name: None)
    for name in (
        "ZOOM_SCHED_GOOGLE_CLIENT_ID",
        "ZOOM_SCHED_GOOGLE_CLIENT_SECRET",
        "ZOOM_SCHED_GOOGLE_REFRESH_TOKEN",
        "ZOOM_SCHED_ICLOUD_APPLE_ID",
        "ZOOM_SCHED_ICLOUD_APP_PASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        "zoom_scheduler.cli.load_settings",
        lambda path: Settings(timezone="UTC"),
    )

    code = run(["upcoming", "--days", "1"])

    assert code == 2
    output = capsys.readouterr().out
    assert "google: FAILED" in output
    assert "icloud: FAILED" in output
    assert "auth google" in output
    assert "auth icloud" in output


def test_later_commands_are_refused(capsys):
    assert run(["run"]) == 2
    assert "milestone 2" in capsys.readouterr().err
    assert run(["test-join", "https://zoom.us/j/12345678901"]) == 2
    assert "milestone 3" in capsys.readouterr().err


def test_partial_failure_still_shows_meetings_and_exits_1(monkeypatch, capsys):
    report = FetchReport(
        meetings=(_soon(),),
        sources=(
            SourceReport("google", True, ("Work",), 1),
            SourceReport("icloud", False, (), 0, "not authenticated", "zoom-scheduler auth icloud"),
        ),
    )
    monkeypatch.setattr("zoom_scheduler.cli.fetch_meetings", lambda settings, start, end: report)
    monkeypatch.setattr(
        "zoom_scheduler.cli.load_settings",
        lambda path: Settings(timezone="UTC"),
    )

    assert run(["upcoming"]) == 1
    output = capsys.readouterr().out
    assert "Seminar" in output
    assert "icloud: FAILED" in output
