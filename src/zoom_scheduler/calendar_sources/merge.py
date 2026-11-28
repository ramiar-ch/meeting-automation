"""Merge the same Zoom meeting when it appears on more than one calendar.

Match key: Zoom meeting id plus the start time, truncated to the minute
in UTC. Links with no meeting id (personal links, registration links)
match on host, path, and that same start minute.
"""

from datetime import UTC, datetime
from urllib.parse import urlparse

from zoom_scheduler.link_parser import choose_zoom_target
from zoom_scheduler.models import CalendarRef, Meeting

_GENERIC_TITLES = {"busy", "untitled", "(untitled)", "no title"}


def merge_meetings(meetings: list[Meeting]) -> list[Meeting]:
    groups: dict[tuple, list[Meeting]] = {}
    standalone: list[Meeting] = []
    for meeting in meetings:
        key = _dedup_key(meeting)
        if key is None:
            standalone.append(meeting)
        else:
            groups.setdefault(key, []).append(meeting)
    merged = [_merge_group(group) for group in groups.values()]
    return sorted(standalone + merged, key=lambda meeting: (meeting.start, meeting.title.casefold()))


def _dedup_key(meeting: Meeting) -> tuple | None:
    zoom = meeting.zoom
    if zoom is None:
        return None
    start = meeting.start.astimezone(UTC).replace(second=0, microsecond=0)
    if zoom.meeting_id:
        return ("id", zoom.meeting_id, start)
    parsed = urlparse(zoom.url)
    return (
        zoom.kind,
        (parsed.hostname or "").lower(),
        parsed.path.rstrip("/").lower(),
        start,
    )


def _merge_group(group: list[Meeting]) -> Meeting:
    if len(group) == 1:
        return group[0]
    timed = [meeting for meeting in group if not meeting.all_day]
    chosen = timed or group
    title = _best_title(group)
    description = _join_unique(meeting.description for meeting in group)
    location = _best_location(group)
    zoom = choose_zoom_target([meeting.zoom for meeting in group if meeting.zoom is not None])
    updated_values = [meeting.updated for meeting in group if meeting.updated is not None]
    return Meeting(
        title=title,
        start=min(meeting.start for meeting in chosen),
        end=max(meeting.end for meeting in chosen),
        all_day=all(meeting.all_day for meeting in group),
        declined=any(meeting.declined for meeting in group),
        description=description,
        location=location,
        zoom=zoom,
        refs=_merge_refs(group),
        updated=max(updated_values) if updated_values else None,
    )


def _best_title(group: list[Meeting]) -> str:
    titles = [meeting.title.strip() for meeting in group if meeting.title.strip()]
    if not titles:
        return "(untitled)"

    def rank(title: str) -> tuple:
        return (title.casefold() in _GENERIC_TITLES, -len(title))

    return min(titles, key=rank)


def _best_location(group: list[Meeting]) -> str:
    locations = [meeting.location.strip() for meeting in group if meeting.location.strip()]
    if not locations:
        return ""
    with_zoom = [location for location in locations if "zoom." in location.casefold() or "zoomgov." in location.casefold()]
    pool = with_zoom or locations
    return max(pool, key=len)


def _join_unique(values) -> str:
    unique: list[str] = []
    for value in values:
        text = value.strip()
        if text and text not in unique:
            unique.append(text)
    return "\n\n".join(unique)


def _merge_refs(group: list[Meeting]) -> tuple[CalendarRef, ...]:
    refs: list[CalendarRef] = []
    for meeting in group:
        for ref in meeting.refs:
            if ref not in refs:
                refs.append(ref)
    return tuple(sorted(refs, key=lambda ref: (ref.source, ref.calendar_name, ref.event_uid)))
