"""CLI commands that talk to the scheduler state."""

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tests.factories import meeting, zoom
from zoom_scheduler.calendar_sources.collect import FetchReport, SourceReport
from zoom_scheduler.cli import run
from zoom_scheduler.occurrence import occurrence_key
from zoom_scheduler.state import State


def _config(tmp_path: Path) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(
        "\n".join(
            [
                "tick_seconds: 15",
                "poll_interval_minutes: 5",
                "lookahead_days: 7",
                f"state_path: {tmp_path / 'state.db'}",
                f"log_path: {tmp_path / 'scheduler.log'}",
                "notifications_enabled: false",
                "joiner: dry_run",
                "timezone: UTC",
                "google:",
                "  enabled: true",
                "icloud:",
                "  enabled: false",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def _soon(title: str = "Seminar", meeting_id: str = "12345678901"):
    start = (datetime.now(UTC) + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    return meeting(
        title=title,
        start=start,
        end=start + timedelta(minutes=30),
        zoom=zoom(meeting_id=meeting_id, url=f"https://zoom.us/j/{meeting_id}?pwd=secret-pass"),
    )


def _report(*items):
    return FetchReport(
        meetings=tuple(items),
        sources=(SourceReport("google", True, ("Work",), len(items)),),
    )


def test_dry_run_once_prints_the_plan_and_logs_the_poll(tmp_path, monkeypatch, capsys):
    item = _soon()
    monkeypatch.setattr("zoom_scheduler.cli.fetch_meetings", lambda settings, start, end: _report(item))
    config = _config(tmp_path)

    assert run(["dry-run", "--once", "--config", str(config)]) == 0
    output = capsys.readouterr().out
    assert "Seminar" in output
    assert "join" in output
    assert "secret-pass" not in output
    assert "POLL " in (tmp_path / "scheduler.log").read_text(encoding="utf-8")

    assert run(["dry-run", "--once", "--config", str(config)]) == 0


def test_run_once_warns_that_joining_is_not_enabled(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("zoom_scheduler.cli.fetch_meetings", lambda settings, start, end: _report(_soon()))

    assert run(["run", "--once", "--config", str(_config(tmp_path))]) == 0
    assert "Milestone 3" in capsys.readouterr().err


def test_status_when_stopped_and_when_another_process_holds_the_lock(tmp_path):
    config = _config(tmp_path)
    assert run(["status", "--config", str(config)]) == 0

    state = State(tmp_path / "state.db")
    assert state.acquire_lock()
    try:
        completed = _cli(["status", "--config", str(config)])
        assert completed.returncode == 0
        assert "Daemon: running" in completed.stdout
        payload = json.loads(_cli(["status", "--json", "--config", str(config)]).stdout)
        assert payload["running"] is True
    finally:
        state.release_lock()
        state.close()

    stopped = _cli(["status", "--config", str(config)])
    assert stopped.returncode == 0
    assert "Daemon: stopped" in stopped.stdout


def test_a_second_daemon_exits_2(tmp_path):
    config = _config(tmp_path)
    state = State(tmp_path / "state.db")
    assert state.acquire_lock()
    try:
        completed = _cli(["dry-run", "--once", "--config", str(config)])
    finally:
        state.release_lock()
        state.close()

    assert completed.returncode == 2
    assert "already running" in completed.stderr


def test_skip_unskip_and_an_ambiguous_query(tmp_path, monkeypatch, capsys):
    seminar = _soon("Seminar", "111")
    later = seminar.start + timedelta(hours=2)
    standup = meeting(
        title="Standup",
        start=later,
        end=later + timedelta(minutes=30),
        zoom=zoom(meeting_id="222", url="https://zoom.us/j/222?pwd=secret-pass"),
    )
    standing = meeting(
        title="Standing review",
        start=later + timedelta(hours=1),
        end=later + timedelta(hours=1, minutes=30),
        zoom=zoom(meeting_id="333", url="https://zoom.us/j/333?pwd=secret-pass"),
    )
    monkeypatch.setattr(
        "zoom_scheduler.cli.fetch_meetings",
        lambda settings, start, end: _report(seminar, standup, standing),
    )
    config = _config(tmp_path)

    assert run(["skip", "Stand", "--config", str(config)]) == 1
    ambiguous = capsys.readouterr().out
    assert occurrence_key(standup) in ambiguous
    assert occurrence_key(standing) in ambiguous
    assert "secret-pass" not in ambiguous

    assert run(["skip", "Seminar", "--config", str(config)]) == 0
    assert "Skipped" in capsys.readouterr().out
    assert "SKIP_USER" in (tmp_path / "scheduler.log").read_text(encoding="utf-8")
    assert run(["skip", occurrence_key(seminar), "--config", str(config)]) == 0
    assert "Already skipped" in capsys.readouterr().out

    assert run(["upcoming", "--config", str(config), "--days", "3"]) == 0
    assert "user-skipped" in capsys.readouterr().out

    assert run(["unskip", "Seminar", "--config", str(config)]) == 0
    assert "Restored" in capsys.readouterr().out
    assert run(["unskip", "Seminar", "--config", str(config)]) == 1


def _cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    root = Path(__file__).resolve().parents[1]
    return subprocess.run(
        [sys.executable, "-m", "zoom_scheduler.cli", *args],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=root,
        check=False,
    )
