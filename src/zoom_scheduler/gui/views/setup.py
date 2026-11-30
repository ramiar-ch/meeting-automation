"""Connect Google Calendar and iCloud. Secret values are never shown."""

from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zoom_scheduler.gui.viewmodel import icloud_help


class SetupView(QWidget):
    def __init__(self, on_google, on_icloud) -> None:
        super().__init__()
        self.setAccessibleName("Setup")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        google = QGroupBox("Google Calendar")
        google.setAccessibleName("Google Calendar")
        google_layout = QVBoxLayout(google)
        self.google_status = QLabel("Not connected.")
        self.google_status.setAccessibleName("Google Calendar Not connected.")
        intro = QLabel("Choose the OAuth client JSON. A browser opens for read-only consent.")
        intro.setWordWrap(True)
        intro.setAccessibleName(intro.text())
        self.google_button = QPushButton("Choose Google client JSON")
        self.google_button.setAccessibleName("Choose Google client JSON")
        self.google_button.clicked.connect(on_google)
        self.google_message = QLabel("")
        self.google_message.setWordWrap(True)
        self.google_message.setVisible(False)
        google_layout.addWidget(self.google_status)
        google_layout.addWidget(intro)
        google_layout.addWidget(self.google_button)
        google_layout.addWidget(self.google_message)

        icloud = QGroupBox("iCloud")
        icloud.setAccessibleName("iCloud")
        icloud_layout = QVBoxLayout(icloud)
        self.icloud_status = QLabel("Not connected.")
        self.icloud_status.setAccessibleName("iCloud Not connected.")
        help_label = QLabel(icloud_help())
        help_label.setWordWrap(True)
        help_label.setAccessibleName(icloud_help())
        form = QFormLayout()
        apple_label = QLabel("Apple ID")
        apple_label.setAccessibleName("Apple ID")
        self.apple_id = QLineEdit()
        self.apple_id.setAccessibleName("Apple ID")
        apple_label.setBuddy(self.apple_id)
        password_label = QLabel("App-specific password")
        password_label.setAccessibleName("App-specific password")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setAccessibleName("App-specific password")
        password_label.setBuddy(self.password)
        form.addRow(apple_label, self.apple_id)
        form.addRow(password_label, self.password)
        self.icloud_button = QPushButton("Save iCloud password")
        self.icloud_button.setAccessibleName("Save iCloud password")
        self.icloud_button.clicked.connect(on_icloud)
        self.icloud_message = QLabel("")
        self.icloud_message.setWordWrap(True)
        self.icloud_message.setVisible(False)
        icloud_layout.addWidget(self.icloud_status)
        icloud_layout.addWidget(help_label)
        icloud_layout.addLayout(form)
        icloud_layout.addWidget(self.icloud_button)
        icloud_layout.addWidget(self.icloud_message)

        layout.addWidget(google)
        layout.addWidget(icloud)
        layout.addStretch(1)
        QWidget.setTabOrder(self.google_button, self.apple_id)
        QWidget.setTabOrder(self.apple_id, self.password)
        QWidget.setTabOrder(self.password, self.icloud_button)

    def set_google_status(self, text: str) -> None:
        self.google_status.setText(text)
        self.google_status.setAccessibleName(f"Google Calendar {text}")

    def set_icloud_status(self, text: str) -> None:
        self.icloud_status.setText(text)
        self.icloud_status.setAccessibleName(f"iCloud {text}")

    def set_google_busy(self, busy: bool, message: str = "") -> None:
        self.google_button.setEnabled(not busy)
        if message:
            self.set_google_message(message)

    def set_icloud_busy(self, busy: bool) -> None:
        self.icloud_button.setEnabled(not busy)
        self.apple_id.setEnabled(not busy)
        self.password.setEnabled(not busy)

    def set_google_message(self, text: str) -> None:
        self.google_message.setText(text)
        self.google_message.setAccessibleName(text)
        self.google_message.setVisible(bool(text))

    def set_icloud_message(self, text: str) -> None:
        self.icloud_message.setText(text)
        self.icloud_message.setAccessibleName(text)
        self.icloud_message.setVisible(bool(text))

    def apple_id_text(self) -> str:
        return self.apple_id.text()

    def password_text(self) -> str:
        return self.password.text()

    def clear_password(self) -> None:
        self.password.clear()
