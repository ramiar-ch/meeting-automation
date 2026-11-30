import sqlite3
from pathlib import Path

import pytest

from zoom_scheduler.state import State, read_snapshot


def test_a_missing_database_returns_none_and_creates_nothing(tmp_path: Path):
    path = tmp_path / "absent" / "state.db"

    assert read_snapshot(path) is None
    assert not path.parent.exists()


def test_read_snapshot_returns_the_stored_payload(tmp_path: Path):
    path = tmp_path / "state.db"
    state = State(path)
    state.write_snapshot({"last_poll_at": "2026-11-28T17:00:00Z", "outage": False, "plans": []})
    state.close()

    assert read_snapshot(path)["last_poll_at"] == "2026-11-28T17:00:00Z"


def test_a_database_with_no_snapshot_row_returns_none(tmp_path: Path):
    path = tmp_path / "state.db"
    State(path).close()

    assert read_snapshot(path) is None


def test_an_unreadable_database_raises(tmp_path: Path):
    path = tmp_path / "state.db"
    path.write_text("not a database", encoding="utf-8")

    with pytest.raises(sqlite3.DatabaseError):
        read_snapshot(path)
