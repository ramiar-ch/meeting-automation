"""Schedule screen. Rows come from the view model."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from zoom_scheduler.gui.viewmodel import READING_CALENDARS, REVEAL_HELP, SchedulePage


class ScheduleView(QWidget):
    def __init__(self, on_refresh, on_skip, on_restore) -> None:
        super().__init__()
        self.setAccessibleName("Schedule")
        self._on_skip = on_skip
        self._on_restore = on_restore
        self._buttons: list[QPushButton] = []
        self.days_changed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)

        controls = QHBoxLayout()
        days_label = QLabel("Days ahead")
        days_label.setAccessibleName("Days ahead")
        self.days = QSpinBox()
        self.days.setRange(1, 365)
        self.days.setValue(7)
        self.days.setAccessibleName("Days ahead")
        days_label.setBuddy(self.days)
        self.days.valueChanged.connect(self._mark_days)
        self.refresh = QPushButton("Refresh")
        self.refresh.setAccessibleName("Refresh")
        self.refresh.clicked.connect(on_refresh)
        self.reveal = QCheckBox("Reveal passcodes")
        self.reveal.setAccessibleName("Reveal passcodes")
        self.reveal.setToolTip(REVEAL_HELP)
        reveal_help = QLabel(REVEAL_HELP)
        reveal_help.setWordWrap(True)
        reveal_help.setAccessibleName(REVEAL_HELP)
        controls.addWidget(days_label)
        controls.addWidget(self.days)
        controls.addWidget(self.refresh)
        controls.addWidget(self.reveal)
        controls.addStretch(1)
        layout.addLayout(controls)
        layout.addWidget(reveal_help)

        self.notice = QLabel("")
        self.notice.setWordWrap(True)
        self.notice.setVisible(False)
        layout.addWidget(self.notice)

        self._host = QVBoxLayout()
        layout.addLayout(self._host)
        self._body = QWidget()
        self._host.addWidget(self._body)
        layout.addStretch(1)
        self.reveal.toggled.connect(self._reveal_toggled)
        self._on_reveal = None

    def set_reveal_handler(self, handler) -> None:
        self._on_reveal = handler

    def _reveal_toggled(self, _checked: bool) -> None:
        if self._on_reveal is not None:
            self._on_reveal()

    def _mark_days(self, _value: int) -> None:
        self.days_changed = True

    def set_days(self, days: int) -> None:
        self.days.blockSignals(True)
        self.days.setValue(max(1, days))
        self.days.blockSignals(False)

    def days_ahead(self) -> int:
        return self.days.value()

    def reveal_on(self) -> bool:
        return self.reveal.isChecked()

    def set_busy(self, busy: bool) -> None:
        self.refresh.setEnabled(not busy)
        if busy:
            self.set_notice(READING_CALENDARS)

    def set_notice(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.setAccessibleName(text)
        self.notice.setVisible(bool(text))

    def show_page(self, page: SchedulePage) -> None:
        self._host.removeWidget(self._body)
        self._body.deleteLater()
        self._body = QWidget()
        self._host.addWidget(self._body)
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        self._buttons = []
        if page.empty:
            empty = QLabel(page.empty)
            empty.setWordWrap(True)
            empty.setAccessibleName(page.empty)
            layout.addWidget(empty)
        for line in page.failures:
            label = QLabel(line)
            label.setWordWrap(True)
            label.setAccessibleName(line)
            layout.addWidget(label)
        for group in page.groups:
            heading = QLabel(group.day)
            heading.setAccessibleName(group.day)
            heading_font = heading.font()
            heading_font.setBold(True)
            heading.setFont(heading_font)
            layout.addWidget(heading)
            for row in group.rows:
                layout.addWidget(self._row(row))
        if page.footnote:
            note = QLabel(page.footnote)
            note.setWordWrap(True)
            note.setAccessibleName(page.footnote)
            layout.addWidget(note)
        self._order_tabs()

    def _row(self, row) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 8)
        layout.setSpacing(2)
        title_row = QHBoxLayout()
        title = QLabel(row.title)
        title.setWordWrap(True)
        title.setAccessibleName(row.title)
        title_font = title.font()
        title_font.setBold(True)
        title.setFont(title_font)
        button = QPushButton(row.button)
        button.setAccessibleName(f"{row.button} {row.title}")
        if row.button == "Restore":
            button.clicked.connect(lambda _checked=False, key=row.occurrence_key: self._on_restore(key))
        else:
            button.clicked.connect(lambda _checked=False, key=row.occurrence_key: self._on_skip(key))
        self._buttons.append(button)
        title_row.addWidget(title, 1)
        title_row.addWidget(button)
        layout.addLayout(title_row)
        lines = [row.clock, row.status, *row.badges, row.overlap_line, row.still_join, row.times]
        lines.append(row.passcode_line)
        if row.revealed_passcode:
            lines.append(f"Passcode: {row.revealed_passcode}")
        lines.extend((row.open_line, row.link, row.calendars))
        for text in lines:
            if not text:
                continue
            label = QLabel(text)
            label.setWordWrap(True)
            label.setAccessibleName(text)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(label)
        return widget

    def _order_tabs(self) -> None:
        widgets = [self.days, self.refresh, self.reveal, *self._buttons]
        for left, right in zip(widgets, widgets[1:]):
            QWidget.setTabOrder(left, right)
