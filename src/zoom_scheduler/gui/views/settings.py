"""Settings form. Validation and wording stay in the view model."""

from pathlib import Path

from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from zoom_scheduler.gui.viewmodel import flat_form_values, settings_sections


class _Editor:
    def __init__(self, container: QWidget, focus: list[QWidget], getter, setter) -> None:
        self.container = container
        self.focus = focus
        self._getter = getter
        self._setter = setter

    def get(self):
        return self._getter()

    def set(self, value) -> None:
        self._setter(value)


class SettingsView(QWidget):
    def __init__(self, config_path: str, on_save, on_restart) -> None:
        super().__init__()
        self.setAccessibleName("Settings")
        self.editors: dict[str, _Editor] = {}
        self.field_errors: dict[str, QLabel] = {}
        self._baseline: dict = {}
        self._focus: list[QWidget] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)

        path_label = QLabel("Config file")
        path_label.setAccessibleName("Config file")
        self.path = QLabel(config_path)
        self.path.setWordWrap(True)
        self.path.setAccessibleName(config_path)
        layout.addWidget(path_label)
        layout.addWidget(self.path)

        self.form_error = QLabel("")
        self.form_error.setWordWrap(True)
        self.form_error.setVisible(False)
        layout.addWidget(self.form_error)

        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        self.banner.setVisible(False)
        self.restart = QPushButton("Restart")
        self.restart.setAccessibleName("Restart")
        self.restart.setVisible(False)
        self.restart.clicked.connect(on_restart)
        banner_row = QHBoxLayout()
        banner_row.addWidget(self.banner, 1)
        banner_row.addWidget(self.restart)
        layout.addLayout(banner_row)

        self.advanced_box: QGroupBox | None = None
        for section in settings_sections(Path(config_path)):
            if section.advanced:
                self.advanced_button = QPushButton("Advanced")
                self.advanced_button.setCheckable(True)
                self.advanced_button.setChecked(False)
                self.advanced_button.setAccessibleName("Advanced, collapsed")
                self.advanced_button.toggled.connect(self._toggle_advanced)
                layout.addWidget(self.advanced_button)
                self._focus.append(self.advanced_button)
            box = QGroupBox(section.title)
            box.setAccessibleName(section.title)
            inner = QVBoxLayout(box)
            if section.help:
                help_label = QLabel(section.help)
                help_label.setWordWrap(True)
                help_label.setAccessibleName(section.help)
                inner.addWidget(help_label)
            for control in section.controls:
                inner.addWidget(self._control(control))
            if section.advanced:
                box.setVisible(False)
                self.advanced_box = box
            layout.addWidget(box)

        self.save = QPushButton("Save")
        self.save.setAccessibleName("Save")
        self.save.clicked.connect(on_save)
        layout.addWidget(self.save)
        self._focus.append(self.save)
        layout.addStretch(1)
        self._order_tabs()

    def _toggle_advanced(self, expanded: bool) -> None:
        if self.advanced_box is not None:
            self.advanced_box.setVisible(expanded)
        state = "expanded" if expanded else "collapsed"
        self.advanced_button.setAccessibleName(f"Advanced, {state}")

    def _control(self, control) -> QWidget:
        if control.read_only:
            text = f"{control.label}\n{control.help}" if control.help else control.label
            label = QLabel(text)
            label.setWordWrap(True)
            label.setAccessibleName(text)
            return label
        editor = self._editor(control)
        self.editors[control.key] = editor
        self._focus.extend(editor.focus)
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(editor.container)
        error = QLabel("")
        error.setWordWrap(True)
        error.setVisible(False)
        self.field_errors[control.key] = error
        column.addWidget(error)
        return holder

    def _editor(self, control) -> _Editor:
        if control.kind == "bool":
            box = QCheckBox(control.label)
            box.setAccessibleName(control.label)
            return _Editor(box, [box], box.isChecked, box.setChecked)
        if control.kind == "int":
            return self._number(control, integer=True)
        if control.kind == "float":
            return self._number(control, integer=False)
        if control.kind == "choice":
            return self._choice(control)
        if control.kind == "lines":
            return self._lines(control)
        return self._text(control)

    def _number(self, control, *, integer: bool) -> _Editor:
        holder = QWidget()
        form = QFormLayout(holder)
        form.setContentsMargins(0, 0, 0, 0)
        if integer:
            field = QSpinBox()
            field.setRange(int(control.minimum or 0), 1_000_000)
        else:
            field = QDoubleSpinBox()
            field.setDecimals(2)
            upper = 1_000_000.0 if control.maximum is None else float(control.maximum)
            field.setRange(float(control.minimum or 0), upper)
        field.setAccessibleName(control.label)
        label = QLabel(control.label)
        label.setWordWrap(True)
        label.setAccessibleName(control.label)
        label.setBuddy(field)
        form.addRow(label, field)
        if control.help:
            help_label = QLabel(control.help)
            help_label.setWordWrap(True)
            help_label.setAccessibleName(control.help)
            form.addRow(help_label)
        return _Editor(holder, [field], field.value, field.setValue)

    def _text(self, control) -> _Editor:
        holder = QWidget()
        form = QFormLayout(holder)
        form.setContentsMargins(0, 0, 0, 0)
        field = QLineEdit()
        field.setAccessibleName(control.label)
        if control.help:
            field.setPlaceholderText(control.help)
        label = QLabel(control.label)
        label.setWordWrap(True)
        label.setAccessibleName(control.label)
        label.setBuddy(field)
        form.addRow(label, field)
        return _Editor(holder, [field], field.text, field.setText)

    def _lines(self, control) -> _Editor:
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        label = QLabel(control.label)
        label.setWordWrap(True)
        label.setAccessibleName(control.label)
        field = QPlainTextEdit()
        field.setAccessibleName(control.label)
        field.setTabChangesFocus(True)
        field.setFixedHeight(90)
        column.addWidget(label)
        column.addWidget(field)
        if control.help:
            help_label = QLabel(control.help)
            help_label.setWordWrap(True)
            help_label.setAccessibleName(control.help)
            column.addWidget(help_label)
        return _Editor(holder, [field], field.toPlainText, field.setPlainText)

    def _choice(self, control) -> _Editor:
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        label = QLabel(control.label)
        label.setWordWrap(True)
        label.setAccessibleName(control.label)
        column.addWidget(label)
        group = QButtonGroup(holder)
        buttons: dict[str, QRadioButton] = {}
        focus: list[QWidget] = []
        for value, text in control.choices:
            radio = QRadioButton(text)
            radio.setAccessibleName(text)
            group.addButton(radio)
            buttons[value] = radio
            column.addWidget(radio)
            focus.append(radio)

        def get() -> str:
            for value, radio in buttons.items():
                if radio.isChecked():
                    return value
            return control.choices[0][0]

        def set_value(value: str) -> None:
            button = buttons.get(str(value))
            if button is not None:
                button.setChecked(True)

        if buttons:
            next(iter(buttons.values())).setChecked(True)
        return _Editor(holder, focus, get, set_value)

    def load(self, settings) -> None:
        values = flat_form_values(settings)
        for key, editor in self.editors.items():
            if key in values:
                editor.set(values[key])
        self._baseline = self.values()
        self.clear_error()

    def values(self) -> dict:
        return {key: editor.get() for key, editor in self.editors.items()}

    def is_dirty(self) -> bool:
        if not self._baseline:
            return False
        return self.values() != self._baseline

    def revert(self) -> None:
        for key, editor in self.editors.items():
            if key in self._baseline:
                editor.set(self._baseline[key])

    def show_error(self, message: str, field: str | None) -> None:
        self.form_error.setText(message)
        self.form_error.setAccessibleName(message)
        self.form_error.setVisible(True)
        for key, label in self.field_errors.items():
            show = key == field
            label.setText(message if show else "")
            label.setAccessibleName(message if show else "")
            label.setVisible(show)

    def clear_error(self) -> None:
        self.form_error.setVisible(False)
        self.form_error.setText("")
        for label in self.field_errors.values():
            label.setVisible(False)
            label.setText("")

    def show_banner(self, text: str, *, restart: bool) -> None:
        self.banner.setText(text)
        self.banner.setAccessibleName(text)
        self.banner.setVisible(bool(text))
        self.restart.setVisible(restart)

    def _order_tabs(self) -> None:
        for left, right in zip(self._focus, self._focus[1:]):
            QWidget.setTabOrder(left, right)
