"""macOS notification via osascript.

Notifications may appear under Script Editor. Allow them in
System Settings → Notifications.
"""

import logging
import subprocess

from zoom_scheduler.notifier.base import escape_applescript, scrub_notification

log = logging.getLogger("zoom_scheduler.notifier")


class MacNotifier:
    def notify(self, title: str, body: str) -> None:
        script = (
            "display notification "
            f'"{escape_applescript(scrub_notification(body))}" '
            f'with title "{escape_applescript(scrub_notification(title))}"'
        )
        try:
            subprocess.run(
                ["osascript", "-e", script],
                check=False,
                capture_output=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("notification failed: %s", exc)
