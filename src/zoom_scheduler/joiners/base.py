"""How to join and leave. Milestone 2 only logs."""

from typing import Protocol

from zoom_scheduler.models import Meeting, ZoomTarget


class Joiner(Protocol):
    def join(self, meeting: Meeting, target: ZoomTarget) -> None:
        """Enter the meeting."""

    def leave(self, meeting: Meeting, reason: str) -> None:
        """Exit the meeting."""

    def current(self) -> Meeting | None:
        """The meeting we are in, if any."""

    def restore(self, meeting: Meeting | None) -> None:
        """Remember a meeting after a restart without joining again."""
