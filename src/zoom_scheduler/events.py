"""Synchronous pub/sub for scheduler decisions.

Recording and transcription can subscribe later. A handler that raises is
logged and does not stop the daemon.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from zoom_scheduler.models import Meeting
from zoom_scheduler.policy import Plan

log = logging.getLogger("zoom_scheduler.events")

Handler = Callable[["Event"], None]


@dataclass(frozen=True)
class Event:
    name: str
    meeting: Meeting
    plan: Plan | None
    key: str


class Bus:
    def __init__(self) -> None:
        self._handlers: list[Handler] = []

    def subscribe(self, handler: Handler) -> None:
        self._handlers.append(handler)

    def emit(self, name: str, meeting: Meeting, plan: Plan | None, key: str) -> None:
        event = Event(name, meeting, plan, key)
        for handler in list(self._handlers):
            try:
                handler(event)
            except Exception:
                log.exception("event handler failed for %s", name)


def log_event(event: Event) -> None:
    title = " ".join(event.meeting.title.split()) or "(untitled)"
    log.info('event=%s key=%s title="%s"', event.name, event.key, title.replace('"', "'"))
