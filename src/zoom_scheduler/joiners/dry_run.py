"""Joiner that logs instead of touching Zoom."""

import logging

from zoom_scheduler.link_parser import display_url
from zoom_scheduler.models import Meeting, ZoomTarget
from zoom_scheduler.occurrence import occurrence_key

log = logging.getLogger("zoom_scheduler.joiner")


class DryRunJoiner:
    def __init__(self, *, debug: bool = False) -> None:
        self.debug = debug
        self.joined: list[Meeting] = []
        self.left: list[tuple[Meeting, str]] = []
        self._current: Meeting | None = None

    def join(self, meeting: Meeting, target: ZoomTarget) -> None:
        self._current = meeting
        self.joined.append(meeting)
        self._log("would join", meeting, target)

    def leave(self, meeting: Meeting, reason: str) -> None:
        self.left.append((meeting, reason))
        if self._current is not None and occurrence_key(self._current) == occurrence_key(meeting):
            self._current = None
        log.info("would leave key=%s reason=%s", occurrence_key(meeting), reason)

    def current(self) -> Meeting | None:
        return self._current

    def restore(self, meeting: Meeting | None) -> None:
        self._current = meeting

    def _log(self, action: str, meeting: Meeting, target: ZoomTarget) -> None:
        title = " ".join(meeting.title.split())
        if self.debug:
            log.info(
                "%s key=%s title=%s url=%s",
                action,
                occurrence_key(meeting),
                title,
                display_url(target.url, reveal=True),
            )
            return
        log.info("%s key=%s title=%s", action, occurrence_key(meeting), title)
