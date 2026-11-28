"""Notifiers."""

from zoom_scheduler.notifier.mac import MacNotifier
from zoom_scheduler.notifier.null import NullNotifier

__all__ = ["MacNotifier", "NullNotifier"]
