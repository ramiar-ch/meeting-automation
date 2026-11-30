"""SQLite ledger, skips, and the status snapshot.

The daemon holds an exclusive flock on ``state.db.lock``. Status tries the
same lock without blocking. flock is per process, so a status check has to
be a different process from the daemon.
"""

import fcntl
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from zoom_scheduler.occurrence import utc_iso

GC_DAYS = 7


@dataclass(frozen=True)
class Skip:
    occurrence_key: str
    title: str
    start_utc: str
    leave_at_utc: str
    created_at: str


class State:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self._lock_fd: int | None = None
        parent = self.path.parent
        created = not parent.exists()
        parent.mkdir(parents=True, exist_ok=True)
        if created:
            try:
                parent.chmod(0o700)
            except OSError:
                pass
        self._conn = sqlite3.connect(self.path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._migrate()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def close(self) -> None:
        self.release_lock()
        self._conn.close()

    @property
    def lock_path(self) -> Path:
        return Path(str(self.path) + ".lock")

    def acquire_lock(self) -> bool:
        if self._lock_fd is not None:
            return True
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        self._lock_fd = fd
        return True

    def release_lock(self) -> None:
        if self._lock_fd is None:
            return
        fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
        os.close(self._lock_fd)
        self._lock_fd = None

    def ledger(self) -> set[tuple[str, str]]:
        rows = self._conn.execute("SELECT occurrence_key, action FROM action_ledger")
        return {(row["occurrence_key"], row["action"]) for row in rows}

    def record(
        self,
        occurrence_key: str,
        action: str,
        fired_at: datetime,
        details: str,
        leave_at: datetime | None,
    ) -> bool:
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO action_ledger
                (occurrence_key, action, fired_at, details, leave_at_utc)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                occurrence_key,
                action,
                utc_iso(fired_at),
                details,
                utc_iso(leave_at) if leave_at is not None else None,
            ),
        )
        return cursor.rowcount == 1

    def skips(self) -> list[Skip]:
        rows = self._conn.execute(
            """
            SELECT occurrence_key, title, start_utc, leave_at_utc, created_at
            FROM skips
            ORDER BY start_utc, occurrence_key
            """
        )
        return [
            Skip(
                occurrence_key=row["occurrence_key"],
                title=row["title"],
                start_utc=row["start_utc"],
                leave_at_utc=row["leave_at_utc"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def skip_keys(self) -> set[str]:
        return {skip.occurrence_key for skip in self.skips()}

    def add_skip(self, skip: Skip) -> None:
        self._conn.execute(
            """
            INSERT INTO skips (occurrence_key, title, start_utc, leave_at_utc, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(occurrence_key) DO UPDATE SET
                title = excluded.title,
                start_utc = excluded.start_utc,
                leave_at_utc = excluded.leave_at_utc
            """,
            (skip.occurrence_key, skip.title, skip.start_utc, skip.leave_at_utc, skip.created_at),
        )

    def remove_skip(self, occurrence_key: str) -> bool:
        cursor = self._conn.execute("DELETE FROM skips WHERE occurrence_key = ?", (occurrence_key,))
        return cursor.rowcount == 1

    def clear_attendance(self, occurrence_key: str) -> None:
        """Forget a join and leave so unskip can put the meeting back on the schedule."""

        self._conn.execute(
            "DELETE FROM action_ledger WHERE occurrence_key = ? AND action IN ('join', 'leave')",
            (occurrence_key,),
        )

    def read_snapshot(self) -> dict | None:
        import json

        row = self._conn.execute("SELECT payload FROM snapshot WHERE id = 1").fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload"])
        if not isinstance(payload, dict):
            return None
        return payload

    def write_snapshot(self, payload: dict) -> None:
        import json

        text = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        self._conn.execute(
            """
            INSERT INTO snapshot (id, payload) VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET payload = excluded.payload
            """,
            (text,),
        )

    def gc(self, now: datetime) -> None:
        cutoff = utc_iso(now - timedelta(days=GC_DAYS))
        self._conn.execute(
            "DELETE FROM action_ledger WHERE leave_at_utc IS NOT NULL AND leave_at_utc < ?",
            (cutoff,),
        )
        self._conn.execute("DELETE FROM skips WHERE leave_at_utc < ?", (cutoff,))

    def _migrate(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS action_ledger (
                occurrence_key TEXT NOT NULL,
                action TEXT NOT NULL,
                fired_at TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                leave_at_utc TEXT,
                PRIMARY KEY (occurrence_key, action)
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS skips (
                occurrence_key TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                start_utc TEXT NOT NULL,
                leave_at_utc TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                payload TEXT NOT NULL
            )
            """
        )


def daemon_running(state_path: str | Path) -> bool:
    """True when another process holds the daemon lock.

    Must be called from a process that is not the daemon. On macOS a second
    flock in the same process succeeds and unlocking it would drop the
    daemon's lock.
    """

    path = Path(str(Path(state_path).expanduser()) + ".lock")
    if not path.exists():
        return False
    fd = os.open(path, os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def read_snapshot(state_path: str | Path) -> dict | None:
    """Read the status snapshot without creating a database or taking the lock.

    Returns ``None`` when the database file is missing or has no snapshot row.
    A locked or unreadable database raises, so the caller can keep the last
    good copy instead of treating the failure as a first run.
    """

    import json

    path = Path(state_path).expanduser()
    if not path.is_file():
        return None
    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=1.0)
    try:
        connection.execute("PRAGMA busy_timeout=1000")
        row = connection.execute("SELECT payload FROM snapshot WHERE id = 1").fetchone()
        if row is None:
            return None
        payload = json.loads(row[0])
        if not isinstance(payload, dict):
            return None
        return payload
    finally:
        connection.close()


def read_skip_keys(state_path: str | Path) -> set[str]:
    """Read skip keys without creating a database or taking the daemon lock."""

    path = Path(state_path).expanduser()
    if not path.is_file():
        return set()
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        return set()
    try:
        rows = connection.execute("SELECT occurrence_key FROM skips")
        return {row[0] for row in rows}
    except sqlite3.Error:
        return set()
    finally:
        connection.close()
