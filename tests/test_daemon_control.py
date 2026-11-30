import signal
import subprocess
from pathlib import Path

from zoom_scheduler.gui.daemon_control import DaemonControl, redact_process_output


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeProcess:
    def __init__(self) -> None:
        self.pid = 4321
        self.code: int | None = None
        self.signals: list[int] = []
        self.killed = False

    def poll(self) -> int | None:
        return self.code

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)

    def kill(self) -> None:
        self.killed = True
        self.code = -9


def _config(tmp_path: Path, text: str | None = None) -> Path:
    path = tmp_path / "config.yaml"
    body = text or "\n".join(
        [
            f"state_path: {tmp_path / 'state.db'}",
            f"log_path: {tmp_path / 'scheduler.log'}",
            "tick_seconds: 15",
            "notifications_enabled: false",
            "icloud:",
            "  enabled: false",
            "",
        ]
    )
    path.write_text(body, encoding="utf-8")
    return path


def _control(tmp_path: Path, *, running, clock: Clock | None = None):
    spawned: list[tuple] = []

    def popen(command, **kwargs):
        proc = FakeProcess()
        spawned.append((command, kwargs, proc))
        return proc

    control = DaemonControl(
        popen=popen,
        running=running,
        stderr_path=tmp_path / "stderr.log",
        monotonic=clock or Clock(),
    )
    return control, spawned


def test_start_spawns_one_dry_run_and_a_second_start_does_nothing(tmp_path):
    flag = {"on": False}
    control, spawned = _control(tmp_path, running=lambda path: flag["on"])
    path = _config(tmp_path)

    control.start(path)
    control.start(path)

    assert len(spawned) == 1
    command, kwargs, _proc = spawned[0]
    assert command[1:] == ["-m", "zoom_scheduler.cli", "run", "--config", str(path.resolve())]
    assert "--debug" not in command
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is not subprocess.PIPE
    assert kwargs["start_new_session"] is True
    assert control.state().phase == "starting"

    flag["on"] = True
    control.tick()
    assert control.state().phase == "running"
    assert control.state().owns is True


def test_an_outside_daemon_is_not_started_or_signalled(tmp_path):
    control, spawned = _control(tmp_path, running=lambda path: True)

    control.start(_config(tmp_path))
    control.stop()
    control.force_stop()

    assert spawned == []
    assert control.state().phase == "external"
    assert control.state().owns is False


def test_a_bad_config_is_not_started(tmp_path):
    control, spawned = _control(tmp_path, running=lambda path: False)

    control.start(_config(tmp_path, "overlap_strategy: nope\n"))

    assert spawned == []
    assert control.state().phase == "failed"
    assert "overlap_strategy" in control.state().detail


def test_exit_and_stderr_are_redacted_and_already_running_is_marked(tmp_path):
    control, spawned = _control(tmp_path, running=lambda path: False)
    control.start(_config(tmp_path))
    _command, _kwargs, proc = spawned[0]
    (tmp_path / "stderr.log").write_text(
        "\n".join(
            [
                "zoom-scheduler is already running (lock: state.db.lock)",
                "https://zoom.us/j/123?pwd=secret-pass",
                "passcode secret-pass",
            ]
        ),
        encoding="utf-8",
    )
    proc.code = 2

    control.tick()
    state = control.state()

    assert state.phase == "failed"
    assert state.exit_code == 2
    assert state.already_running_exit is True
    assert "secret-pass" not in state.stderr_tail
    assert "pwd=" not in state.stderr_tail
    assert "passcode ***" in state.stderr_tail


def test_start_is_reported_when_the_daemon_never_takes_the_lock(tmp_path):
    clock = Clock()
    control, spawned = _control(tmp_path, running=lambda path: False, clock=clock)
    control.start(_config(tmp_path))
    clock.now = 4.9
    control.tick()
    assert control.state().phase == "starting"

    clock.now = 5
    control.tick()

    assert control.state().phase == "failed"
    assert control.state().detail == "The scheduler did not start."
    assert control.state().owns is True


def test_stop_sends_sigterm_and_force_stop_waits_for_an_explicit_request(tmp_path):
    clock = Clock()
    flag = {"on": False}
    control, spawned = _control(tmp_path, running=lambda path: flag["on"], clock=clock)
    control.start(_config(tmp_path))
    _command, _kwargs, proc = spawned[0]
    flag["on"] = True
    control.tick()
    assert control.state().phase == "running"

    control.stop()
    assert proc.signals == [signal.SIGTERM]
    assert control.state().phase == "stopping"
    clock.now = control.stop_timeout_seconds - 0.1
    control.tick()
    assert control.state().force_stop_available is False

    clock.now = control.stop_timeout_seconds
    control.tick()
    assert control.state().force_stop_available is True
    control.force_stop()
    assert proc.killed is True
    flag["on"] = False
    control.tick()

    state = control.state()
    assert state.phase == "idle"
    assert state.owns is False
    assert state.killed is True


def test_force_stop_does_nothing_before_the_wait(tmp_path):
    control, spawned = _control(tmp_path, running=lambda path: True)
    control.watch(str(tmp_path / "state.db"))
    control.start(_config(tmp_path))
    assert spawned == []
    control.force_stop()
    assert control.state().killed is False


def test_an_unreadable_lock_does_not_start_a_second_scheduler(tmp_path):
    def blocked(path):
        raise PermissionError(path)

    control, spawned = _control(tmp_path, running=blocked)
    control.watch(str(tmp_path / "state.db"))
    control.tick()
    control.start(_config(tmp_path))

    assert spawned == []
    assert control.state().phase == "failed"
    assert "already running" in control.state().detail


def test_redact_process_output_hides_query_secrets():
    text = redact_process_output("join https://zoom.us/j/1?pwd=hunter2&from=pwa passcode hunter2")

    assert "hunter2" not in text
    assert "pwd=" not in text
    assert "passcode ***" in text
