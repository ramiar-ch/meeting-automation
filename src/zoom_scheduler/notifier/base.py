"""Notification text shared by every notifier."""

import re
from typing import Protocol

_SECRET_URL = re.compile(r"(?i)\b(?:https?|zoommtg|zoomus)://\S*(?:pwd|passcode)=[^)\s]*")


class Notifier(Protocol):
    def notify(self, title: str, body: str) -> None:
        """Show a short message. Never include a passcode or a pwd= URL."""


def scrub_notification(text: str) -> str:
    return _SECRET_URL.sub("[link]", text)


def escape_applescript(text: str) -> str:
    cleaned = "".join(ch if ch >= " " else " " for ch in text)
    return cleaned.replace("\\", "\\\\").replace('"', '\\"')
