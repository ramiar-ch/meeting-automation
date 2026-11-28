"""Stable id for one scheduled occurrence of a Zoom meeting.

The fields match ``merge._dedup_key``. The title is not part of the key,
so a rename does not look like a new meeting and a moved event does.
"""

from datetime import UTC, datetime
from urllib.parse import urlparse

from zoom_scheduler.models import Meeting


def occurrence_key(meeting: Meeting) -> str:
    stamp = utc_stamp(meeting.start)
    zoom = meeting.zoom
    if zoom is not None and zoom.meeting_id:
        return f"{zoom.meeting_id}@{stamp}"
    if zoom is not None:
        parsed = urlparse(zoom.url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.rstrip("/").lower()
        return f"{zoom.kind}:{host}{path}@{stamp}"
    if meeting.refs:
        ref = meeting.refs[0]
        return f"nozoom:{ref.source}:{ref.event_uid}@{stamp}"
    return f"nozoom@{stamp}"


def utc_stamp(value: datetime) -> str:
    """UTC start truncated to the minute, as used in occurrence keys."""

    minute = value.astimezone(UTC).replace(second=0, microsecond=0)
    return minute.strftime("%Y-%m-%dT%H:%MZ")


def utc_iso(value: datetime) -> str:
    moment = value.astimezone(UTC).replace(microsecond=0)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def normalize_key(query: str) -> str | None:
    """Turn ``meeting_id@ISO-start`` into an occurrence key, if it is one."""

    text = query.strip()
    if "@" not in text:
        return None
    ident, _, stamp = text.rpartition("@")
    ident = ident.strip()
    if not ident:
        return None
    try:
        parsed = parse_utc(stamp)
    except ValueError:
        return None
    return f"{ident}@{utc_stamp(parsed)}"
