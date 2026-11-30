"""The Zoom scheduler window."""

import argparse
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEventLoop, Qt, QThreadPool, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from zoom_scheduler.cli import auth_google, auth_icloud
from zoom_scheduler.config import load_settings, save_settings
from zoom_scheduler.errors import ConfigError
from zoom_scheduler.gui.daemon_control import DaemonControl, redact_process_output
from zoom_scheduler.gui.viewmodel import (
    CLOSE_CANCEL,
    CLOSE_STOP,
    CLOSE_WARNING,
    NAV,
    UNSAVED_CHANGES,
    WAITING_FOR_GOOGLE,
    config_path_for_launch,
    credentials_present,
    google_connected,
    home_view,
    icloud_connected,
    load_schedule,
    schedule_page,
    settings_dict_from_form,
    settings_saved_banner,
    skip_effect,
    store_skip,
    restore_skip,
    widget_for_config_error,
)
from zoom_scheduler.gui.views.home import HomePage
from zoom_scheduler.gui.views.schedule import ScheduleView
from zoom_scheduler.gui.views.settings import SettingsView
from zoom_scheduler.gui.views.setup import SetupView
from zoom_scheduler.gui.workers import Task
from zoom_scheduler.occurrence import occurrence_key
from zoom_scheduler.secrets import GOOGLE_SECRET_NAMES, ICLOUD_SECRET_NAMES, get_secret
from zoom_scheduler.state import State, daemon_running, read_snapshot

HOME, SCHEDULE, SETTINGS, SETUP = 0, 1, 2, 3


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    application = QApplication(sys.argv if argv is None else [sys.argv[0]])
    application.setApplicationName("Zoom scheduler")
    font = application.font()
    if font.pointSize() < 14:
        font.setPointSize(14)
        application.setFont(font)
    window = MainWindow(config_path_for_launch(args.config))
    window.show()
    sys.exit(application.exec())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zoom-scheduler-gui",
        description="See and control the Zoom scheduler.",
    )
    parser.add_argument("--config", type=Path, help="config.yaml. Default: ./config.yaml")
    return parser


class MainWindow(QMainWindow):
    def __init__(self, config_path: Path) -> None:
        super().__init__()
        self.config_path = config_path
        self.control = DaemonControl()
        self._settings = None
        self._config_error = ""
        self._snapshot = None
        self._updated_at: datetime | None = None
        self._read_failed = False
        self._close_in_progress = False
        self._tab_guard = False
        self._current_tab = HOME
        self._form_ready = False
        self._schedule_once = False
        self._restart_when_stopped = False
        self._busy: set[str] = set()
        self._schedule_plans = None
        self._schedule_sources = ()
        self._skipped: set[str] = set()
        self._plans_by_key: dict = {}

        self.setWindowTitle("Zoom scheduler")
        self.setAccessibleName("Zoom scheduler")
        self.resize(780, 720)
        self.setMinimumWidth(640)

        self.home = HomePage(self.start_scheduler, self.stop_scheduler, self.force_stop_scheduler)
        self.schedule = ScheduleView(self.refresh_schedule, self.skip_meeting, self.restore_meeting)
        self.schedule.set_reveal_handler(self._on_reveal)
        self.settings = SettingsView(str(config_path), self.save_settings_form, self.restart_scheduler)
        self.setup = SetupView(self.connect_google, self.connect_icloud)

        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("Sections")
        self.tabs.addTab(_scroll(self.home), NAV[0])
        self.tabs.addTab(_scroll(self.schedule), NAV[1])
        self.tabs.addTab(_scroll(self.settings), NAV[2])
        self.tabs.addTab(_scroll(self.setup), NAV[3])
        self.tabs.currentChanged.connect(self._on_tab)
        self.setCentralWidget(self.tabs)

        QShortcut(QKeySequence("Ctrl+1"), self, lambda: self.tabs.setCurrentIndex(HOME))
        QShortcut(QKeySequence("Ctrl+2"), self, lambda: self.tabs.setCurrentIndex(SCHEDULE))
        QShortcut(QKeySequence("Ctrl+3"), self, lambda: self.tabs.setCurrentIndex(SETTINGS))
        QShortcut(QKeySequence("Ctrl+4"), self, lambda: self.tabs.setCurrentIndex(SETUP))
        QShortcut(QKeySequence("Ctrl+,"), self, lambda: self.tabs.setCurrentIndex(SETTINGS))
        QShortcut(QKeySequence("Ctrl+R"), self, self.refresh_schedule)
        QShortcut(QKeySequence("Ctrl+W"), self, self.close)

        self._child_timer = QTimer(self)
        self._child_timer.setInterval(400)
        self._child_timer.timeout.connect(self._on_child)
        self._child_timer.start()
        self._home_timer = QTimer(self)
        self._home_timer.setInterval(3000)
        self._home_timer.timeout.connect(self.refresh_home)
        self._home_timer.start()
        self.refresh_home()
        self.refresh_connections()

    def start_scheduler(self) -> None:
        self.control.start(self.config_path)
        self._apply()

    def stop_scheduler(self) -> None:
        self.control.stop()
        self._apply()

    def force_stop_scheduler(self) -> None:
        self.control.force_stop()
        self._apply()

    def restart_scheduler(self) -> None:
        if not self.control.state().owns:
            return
        self._restart_when_stopped = True
        self.control.stop()
        self._apply()

    def refresh_schedule(self) -> None:
        self._schedule_once = True
        if "schedule" in self._busy:
            return
        if self._settings is None:
            self.schedule.set_notice(self._config_error or "Could not read the config file.")
            return
        settings = self._settings
        days = self.schedule.days_ahead()
        now = datetime.now().astimezone()
        self.schedule.set_busy(True)

        def work():
            return load_schedule(settings, days=days, now=now)

        self._start_task("schedule", work, self._schedule_ready, self._schedule_failed)

    def skip_meeting(self, key: str) -> None:
        plan = self._plans_by_key.get(key)
        if plan is None or self._settings is None:
            return
        state = State(self._settings.state_path)
        try:
            already = store_skip(state, plan, datetime.now().astimezone())
        finally:
            state.close()
        if already:
            self._render_schedule(already)
            return
        self._skipped.add(key)
        self._render_schedule(self._saved_line())

    def restore_meeting(self, key: str) -> None:
        if self._settings is None:
            return
        state = State(self._settings.state_path)
        try:
            restore_skip(state, key)
        finally:
            state.close()
        self._skipped.discard(key)
        self._render_schedule(self._saved_line())

    def save_settings_form(self) -> bool:
        try:
            saved = save_settings(self.config_path, settings_dict_from_form(self.settings.values()))
        except ConfigError as exc:
            self.settings.show_error(str(exc), widget_for_config_error(str(exc)))
            return False
        self._settings = saved
        self._config_error = ""
        self.control.watch(saved.state_path)
        self.settings.load(saved)
        self._form_ready = True
        if not self.schedule.days_changed:
            self.schedule.set_days(saved.lookahead_days)
        running = self._scheduler_running()
        owns = self.control.state().owns
        self.settings.show_banner(
            settings_saved_banner(running=running, owns=owns),
            restart=running and owns,
        )
        return True

    def connect_google(self) -> None:
        if "google" in self._busy:
            return
        chosen, _selected = QFileDialog.getOpenFileName(
            self,
            "Google client JSON",
            str(Path.home()),
            "JSON (*.json)",
        )
        if not chosen:
            return
        self.setup.set_google_busy(True, WAITING_FOR_GOOGLE)

        def work(path=chosen):
            return auth_google(Path(path), timeout_seconds=300)

        self._start_task("google", work, self._google_done, self._google_failed)

    def connect_icloud(self) -> None:
        if "icloud" in self._busy:
            return
        apple_id = self.setup.apple_id_text()
        password = self.setup.password_text()
        self.setup.clear_password()
        self.setup.set_icloud_busy(True)

        def work():
            return auth_icloud(apple_id, password)

        self._start_task("icloud", work, self._icloud_done, self._icloud_failed)

    def refresh_connections(self) -> None:
        try:
            google = credentials_present(GOOGLE_SECRET_NAMES, get_secret)
            icloud = credentials_present(ICLOUD_SECRET_NAMES, get_secret)
        except Exception as exc:
            self.setup.set_google_message(redact_process_output(str(exc)))
            return
        self.setup.set_google_status(google_connected(google))
        self.setup.set_icloud_status(icloud_connected(icloud))

    def refresh_home(self) -> None:
        try:
            self._settings = load_settings(self.config_path)
            self._config_error = ""
        except ConfigError as exc:
            self._settings = None
            self._config_error = str(exc)
        if self._settings is not None:
            self.control.watch(self._settings.state_path)
            if not self.schedule.days_changed:
                self.schedule.set_days(self._settings.lookahead_days)
            if not self._form_ready:
                self.settings.load(self._settings)
                self._form_ready = True
            try:
                self._snapshot = read_snapshot(self._settings.state_path)
                self._updated_at = datetime.now().astimezone()
                self._read_failed = False
            except Exception:
                self._read_failed = True
        self.control.tick()
        self._apply()

    def closeEvent(self, event) -> None:
        if self._close_in_progress:
            event.ignore()
            return
        if self.settings.is_dirty():
            choice = _ask_unsaved(self)
            if choice == "cancel" or (choice == "save" and not self.save_settings_form()):
                event.ignore()
                return
            if choice == "discard":
                self.settings.revert()
        if not self.control.state().owns:
            event.accept()
            return
        if not _confirm_close(self):
            event.ignore()
            return
        self._close_in_progress = True
        try:
            self._restart_when_stopped = False
            self.control.stop()
            stopped = self._wait_until_stopped()
        finally:
            self._close_in_progress = False
        if stopped:
            event.accept()
            return
        event.ignore()
        self._apply()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            focus = QApplication.focusWidget()
            if not isinstance(focus, (QPlainTextEdit, QPushButton)):
                button = self._default_button()
                if button is not None and button.isEnabled():
                    button.click()
                    return
        super().keyPressEvent(event)

    def _default_button(self) -> QPushButton | None:
        if self._current_tab == HOME:
            if self.home.start.isEnabled():
                return self.home.start
            if self.home.stop.isEnabled():
                return self.home.stop
        if self._current_tab == SCHEDULE:
            return self.schedule.refresh
        if self._current_tab == SETTINGS:
            return self.settings.save
        if self._current_tab == SETUP:
            return self.setup.icloud_button
        return None

    def _on_tab(self, index: int) -> None:
        if self._tab_guard:
            return
        previous = self._current_tab
        if previous == SETTINGS and index != SETTINGS and self.settings.is_dirty():
            choice = _ask_unsaved(self)
            if choice == "cancel" or (choice == "save" and not self.save_settings_form()):
                self._return_to(SETTINGS)
                return
            if choice == "discard":
                self.settings.revert()
        if previous == SETUP and index != SETUP:
            self.setup.clear_password()
        self._current_tab = index
        if index == SCHEDULE and not self._schedule_once:
            self.refresh_schedule()
        if index == SETUP:
            self.refresh_connections()

    def _return_to(self, index: int) -> None:
        self._tab_guard = True
        self.tabs.setCurrentIndex(index)
        self._tab_guard = False
        self._current_tab = index

    def _on_child(self) -> None:
        before = self.control.state()
        self.control.tick()
        state = self.control.state()
        if self._restart_when_stopped and state.phase == "idle" and not state.owns:
            self._restart_when_stopped = False
            self.control.start(self.config_path)
            state = self.control.state()
        if state != before:
            self._apply()

    def _apply(self) -> None:
        view = home_view(
            self._snapshot,
            settings=self._settings,
            now=datetime.now().astimezone(),
            updated_at=self._updated_at,
            read_failed=self._read_failed,
            process=self.control.state(),
            config_error=self._config_error,
        )
        self.home.apply(view)

    def _on_reveal(self) -> None:
        self._render_schedule()

    def _saved_line(self) -> str:
        tick = self._settings.tick_seconds if self._settings is not None else 15
        return skip_effect(running=self._scheduler_running(), tick_seconds=tick)

    def _scheduler_running(self) -> bool:
        if self._settings is None:
            return self.control.state().phase in {"running", "external"}
        try:
            return daemon_running(self._settings.state_path)
        except OSError:
            return self.control.state().phase in {"running", "external"}

    def _render_schedule(self, notice: str | None = None) -> None:
        if self._schedule_plans is None or self._settings is None:
            if notice:
                self.schedule.set_notice(notice)
            return
        page = schedule_page(
            self._schedule_plans,
            self._skipped,
            self._settings,
            reveal=self.schedule.reveal_on(),
            running=self._scheduler_running(),
            sources=self._schedule_sources,
        )
        self.schedule.show_page(page)
        if notice is not None:
            self.schedule.set_notice(notice)

    def _schedule_ready(self, result) -> None:
        plans, skipped, report = result
        self._schedule_plans = list(plans)
        self._skipped = set(skipped)
        self._schedule_sources = report.sources
        self._plans_by_key = {occurrence_key(plan.meeting): plan for plan in plans}
        self.schedule.set_busy(False)
        self.schedule.set_notice("")
        self._render_schedule()

    def _schedule_failed(self, message: str) -> None:
        self.schedule.set_busy(False)
        self.schedule.set_notice(redact_process_output(message))

    def _google_done(self, result) -> None:
        self.setup.set_google_busy(False)
        self.setup.set_google_message(f"{result.stdout}{result.stderr}".strip())
        self.refresh_connections()

    def _google_failed(self, message: str) -> None:
        self.setup.set_google_busy(False)
        self.setup.set_google_message(redact_process_output(message))

    def _icloud_done(self, result) -> None:
        self.setup.set_icloud_busy(False)
        self.setup.clear_password()
        self.setup.set_icloud_message(f"{result.stdout}{result.stderr}".strip())
        self.refresh_connections()

    def _icloud_failed(self, message: str) -> None:
        self.setup.set_icloud_busy(False)
        self.setup.clear_password()
        self.setup.set_icloud_message(redact_process_output(message))

    def _start_task(self, name: str, work, on_ok, on_err) -> None:
        if name in self._busy:
            return
        self._busy.add(name)
        task = Task(work, self)

        def finish(result, name=name) -> None:
            self._busy.discard(name)
            on_ok(result)

        def fail(message, name=name) -> None:
            self._busy.discard(name)
            on_err(message)

        task.signals.finished.connect(finish)
        task.signals.failed.connect(fail)
        QThreadPool.globalInstance().start(task)

    def _wait_until_stopped(self) -> bool:
        loop = QEventLoop(self)
        timer = QTimer(self)
        timer.setInterval(200)

        def tick() -> None:
            self.control.tick()
            self._apply()
            if not self.control.state().owns:
                loop.quit()

        timer.timeout.connect(tick)
        timer.start()
        QTimer.singleShot(int(self.control.stop_timeout_seconds * 1000), loop.quit)
        loop.exec()
        timer.stop()
        return not self.control.state().owns


def _scroll(page: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    holder = QWidget()
    layout = QVBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(page)
    scroll.setWidget(holder)
    scroll.setAccessibleName(page.accessibleName())
    return scroll


def _confirm_close(parent: QWidget) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle("Zoom scheduler")
    box.setText(CLOSE_WARNING)
    box.setAccessibleName(CLOSE_WARNING)
    stop = box.addButton(CLOSE_STOP, QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(CLOSE_CANCEL, QMessageBox.ButtonRole.RejectRole)
    stop.setAccessibleName(CLOSE_STOP)
    cancel.setAccessibleName(CLOSE_CANCEL)
    box.setDefaultButton(stop)
    box.exec()
    return box.clickedButton() is stop


def _ask_unsaved(parent: QWidget) -> str:
    box = QMessageBox(parent)
    box.setWindowTitle("Zoom scheduler")
    box.setText(UNSAVED_CHANGES)
    box.setAccessibleName(UNSAVED_CHANGES)
    save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
    discard = box.addButton("Don't save", QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    save.setAccessibleName("Save")
    discard.setAccessibleName("Don't save")
    cancel.setAccessibleName("Cancel")
    box.setDefaultButton(save)
    box.exec()
    clicked = box.clickedButton()
    if clicked is save:
        return "save"
    if clicked is discard:
        return "discard"
    return "cancel"
