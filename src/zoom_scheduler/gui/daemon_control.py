"""Start and stop the scheduler process this window owns.

The daemon is a child process. This module does not import Qt. It never
signals a process it did not start, and it never connects the child to a pipe.
"""

import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from zoom_scheduler.config import load_settings
from zoom_scheduler.errors import ConfigError
from zoom_scheduler.link_parser import display_url
from zoom_scheduler.state import daemon_running

CONFIRM_SECONDS = 5
_URL = re.compile(r"https?://\S+")
_SECRET = re.compile(r"(?i)\b(pwd|passcode)(\s*(?::|=)\s*|\s+)(\S+)")
DEFAULT_STDERR = Path.home() / "Library" / "Logs" / "zoom-scheduler" / "daemon-stderr.log"


def redact_process_output(text: str) -> str:
    """Remove passcodes and ``pwd`` values from text the window might show."""

    cleaned = _URL.sub(lambda match: display_url(match.group(0), reveal=False), text)
    return _SECRET.sub(r"\1\2***", cleaned)


@dataclass(frozen=True)
class ProcessState:
    phase: str = "idle"
    owns: bool = False
    exit_code: int | None = None
    detail: str = ""
    stderr_tail: str = ""
    already_running_exit: bool = False
    force_stop_available: bool = False
    killed: bool = False


class DaemonControl:
    """Ownership of one scheduler child. Call ``tick`` from a timer."""

    def __init__(
        self,
        *,
        popen=None,
        running=daemon_running,
        load=load_settings,
        stderr_path: Path | None = None,
        monotonic=None,
        confirm_seconds: float = CONFIRM_SECONDS,
    ) -> None:
        self._popen = popen or subprocess.Popen
        self._running = running
        self._load = load
        self._stderr_path = Path(stderr_path) if stderr_path is not None else DEFAULT_STDERR
        self._monotonic = monotonic or time.monotonic
        self._confirm_seconds = confirm_seconds
        self._child = None
        self._settings = None
        self._state_path = ""
        self._started_at = 0.0
        self._deadline = 0.0
        self.phase = "idle"
        self.exit_code: int | None = None
        self.detail = ""
        self.stderr_tail = ""
        self.already_running_exit = False
        self.force_stop_available = False
        self.killed = False

    def watch(self, state_path: str) -> None:
        self._state_path = state_path

    @property
    def stop_timeout_seconds(self) -> float:
        tick = self._settings.tick_seconds if self._settings is not None else 15
        return float(tick + 10)

    def state(self) -> ProcessState:
        return ProcessState(
            phase=self.phase,
            owns=self._alive(),
            exit_code=self.exit_code,
            detail=self.detail,
            stderr_tail=self.stderr_tail,
            already_running_exit=self.already_running_exit,
            force_stop_available=self.force_stop_available,
            killed=self.killed,
        )

    def start(self, config_path: Path) -> None:
        if self.phase == "starting" or self._alive():
            return
        self.killed = False
        self.force_stop_available = False
        self.already_running_exit = False
        self.exit_code = None
        self.stderr_tail = ""
        try:
            settings = self._load(Path(config_path))
        except ConfigError as exc:
            self.phase = "failed"
            self.detail = str(exc)
            return
        self._settings = settings
        self._state_path = settings.state_path
        running = self._is_running()
        if running is None:
            self.phase = "failed"
            self.detail = "Could not check whether the scheduler is already running."
            return
        if running:
            self.phase = "external"
            self.detail = ""
            return
        command = [
            sys.executable,
            "-m",
            "zoom_scheduler.cli",
            "run",
            "--config",
            str(Path(config_path).expanduser().resolve()),
        ]
        self._stderr_path.parent.mkdir(parents=True, exist_ok=True)
        handle = self._stderr_path.open("w", encoding="utf-8")
        try:
            self._child = self._popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=handle,
                start_new_session=True,
            )
        except OSError as exc:
            self._child = None
            self.phase = "failed"
            self.detail = f"Could not start the scheduler. {exc}"
            return
        finally:
            handle.close()
        self.phase = "starting"
        self.detail = ""
        self._started_at = self._monotonic()

    def stop(self) -> None:
        """SIGTERM a child this window started. Does nothing otherwise."""

        if not self._alive():
            return
        self._child.send_signal(signal.SIGTERM)
        self.phase = "stopping"
        self.force_stop_available = False
        self._deadline = self._monotonic() + self.stop_timeout_seconds

    def force_stop(self) -> None:
        """SIGKILL after Stop has already waited. The final snapshot is skipped."""

        if not self.force_stop_available or not self._alive():
            return
        try:
            self._child.kill()
        except ProcessLookupError:
            pass
        self.killed = True

    def tick(self) -> None:
        moment = self._monotonic()
        if self.phase == "external":
            if self._is_running() is False:
                self._become_idle()
            return
        if self.phase == "failed" and self._alive():
            code = self._child.poll()
            if code is not None:
                self._fail_exit(code)
                return
            if self._is_running() is True:
                self.phase = "running"
                self.detail = ""
                self.stderr_tail = ""
            return
        if self.phase in {"idle", "failed"} and not self._alive():
            if self._is_running() is True:
                self.phase = "external"
                self.detail = ""
                self.exit_code = None
                self.stderr_tail = ""
                self.already_running_exit = False
            return
        if self._child is None:
            return
        code = self._child.poll()
        running = self._is_running()
        if self.phase == "starting":
            if code is not None:
                self._fail_exit(code)
                return
            if running is True:
                self.phase = "running"
                self.detail = ""
                return
            if moment - self._started_at >= self._confirm_seconds:
                self.phase = "failed"
                self.detail = "The scheduler did not start."
                self.stderr_tail = self._tail()
            return
        if self.phase == "running":
            if code is not None:
                self._fail_exit(code)
            return
        if self.phase == "stopping":
            if code is not None and running is False:
                self._become_idle()
                return
            if moment >= self._deadline:
                self.force_stop_available = True

    def _alive(self) -> bool:
        return self._child is not None and self._child.poll() is None

    def _is_running(self) -> bool | None:
        """True, false, or None when the lock file cannot be checked."""

        if not self._state_path:
            return False
        try:
            return bool(self._running(self._state_path))
        except OSError:
            return None

    def _fail_exit(self, code: int) -> None:
        tail = self._tail()
        self.phase = "failed"
        self.exit_code = code
        self.stderr_tail = tail
        self.detail = ""
        self.already_running_exit = code == 2 and "already running" in tail.lower()
        self._child = None
        self.force_stop_available = False

    def _become_idle(self) -> None:
        self.phase = "idle"
        self._child = None
        self.force_stop_available = False
        self.exit_code = None
        self.detail = ""
        self.stderr_tail = ""
        self.already_running_exit = False

    def _tail(self) -> str:
        if not self._stderr_path.is_file():
            return ""
        lines = self._stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return redact_process_output("\n".join(lines[-20:]))
