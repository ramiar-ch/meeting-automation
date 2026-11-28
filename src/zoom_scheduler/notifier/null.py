"""Notifier that records messages. Used in tests and when notifications are off."""

from zoom_scheduler.notifier.base import scrub_notification


class NullNotifier:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def notify(self, title: str, body: str) -> None:
        self.messages.append((scrub_notification(title), scrub_notification(body)))
