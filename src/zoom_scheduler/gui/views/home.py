"""Home screen. It renders a HomeView and does not decide policy."""

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zoom_scheduler.gui.viewmodel import HomeView


class HomePage(QWidget):
    def __init__(self, on_start, on_stop, on_force) -> None:
        super().__init__()
        self.setAccessibleName("Home")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)

        self.running = self._line()
        self.practice = self._line()
        self.last_check = self._line()
        self.stale = self._line()
        self.outage = self._line()
        self.notice = self._line()
        running_font = self.running.font()
        running_font.setPointSize(max(running_font.pointSize(), 14) + 2)
        self.running.setFont(running_font)

        self.calendars_label = QLabel("Calendars")
        self.calendars_label.setAccessibleName("Calendars")
        self.sources = self._line()

        self.meeting_label = QLabel("Meeting")
        self.meeting_label.setAccessibleName("Meeting")
        self.active = self._line()

        self.actions_label = QLabel("What the scheduler will do")
        self.actions_label.setAccessibleName("What the scheduler will do")
        self.actions = self._line()

        self.start = QPushButton("Start")
        self.stop = QPushButton("Stop")
        self.force = QPushButton("Force stop")
        for button in (self.start, self.stop, self.force):
            button.setAccessibleName(button.text())
        self.start.clicked.connect(on_start)
        self.stop.clicked.connect(on_stop)
        self.force.clicked.connect(on_force)
        self.start.setDefault(True)
        self.start.setAutoDefault(True)
        self.force.setVisible(False)

        buttons = QHBoxLayout()
        buttons.addWidget(self.start)
        buttons.addWidget(self.stop)
        buttons.addWidget(self.force)
        buttons.addStretch(1)

        for widget in (
            self.running,
            self.practice,
            self.last_check,
            self.stale,
            self.outage,
            self.notice,
            self.calendars_label,
            self.sources,
            self.meeting_label,
            self.active,
            self.actions_label,
            self.actions,
        ):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        layout.addStretch(1)

    def apply(self, view: HomeView) -> None:
        self._show(self.running, view.running_line, always=True)
        self._show(self.practice, view.practice_line)
        self._show(self.last_check, view.last_check, always=True)
        self._show(self.stale, view.stale_line)
        self._show(self.outage, view.outage_line)
        self._show(self.notice, view.notice)
        self._show(self.sources, "\n".join(view.sources))
        self.calendars_label.setVisible(bool(view.sources))
        self._show(self.active, view.active_line, always=True)
        self._show(self.actions, "\n".join(view.actions))
        self.actions_label.setVisible(bool(view.actions))
        self.start.setEnabled(view.start_enabled)
        self.start.setDefault(view.start_enabled)
        self.stop.setEnabled(view.stop_enabled)
        self.stop.setDefault(view.stop_enabled and not view.start_enabled)
        self.force.setVisible(view.force_stop_enabled)
        self.force.setEnabled(view.force_stop_enabled)

    def _line(self) -> QLabel:
        label = QLabel("")
        label.setWordWrap(True)
        return label

    def _show(self, label: QLabel, text: str, *, always: bool = False) -> None:
        label.setText(text)
        label.setAccessibleName(text)
        label.setVisible(always or bool(text))
