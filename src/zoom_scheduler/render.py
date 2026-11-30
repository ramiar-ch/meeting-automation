"""Text and JSON views of the upcoming plan. Passcodes stay hidden by default."""

import json
from datetime import datetime, tzinfo

from zoom_scheduler.calendar_sources.collect import FetchReport, SourceReport
from zoom_scheduler.link_parser import display_url
from zoom_scheduler.occurrence import occurrence_key
from zoom_scheduler.policy import Plan


def render_text(
    plans: list[Plan],
    report: FetchReport,
    *,
    zone: tzinfo,
    now: datetime,
    horizon: datetime,
    overlap_strategy: str,
    reveal_passcodes: bool,
    skipped_keys: set[str] | None = None,
) -> str:
    lines: list[str] = []
    lines.append(f"Upcoming Zoom meetings through {_when(horizon, zone)} ({_zone_name(zone, now)})")
    lines.append(
        f"Overlap strategy {overlap_strategy} is saved. Overlaps are marked; "
        "the scheduler that acts on them is not built yet."
    )
    lines.extend(_source_lines(report))
    if report.sources and all(not source.ok for source in report.sources):
        lines.append("")
        lines.append("No calendars could be read.")
        return "\n".join(lines)
    zoom_count = sum(1 for plan in plans if plan.meeting.zoom is not None)
    lines.append(f"{zoom_count} Zoom meeting{'s' if zoom_count != 1 else ''} in this window.")
    if not plans:
        lines.append("")
        lines.append("No upcoming Zoom meetings in this window.")
        return "\n".join(lines)

    current_day = None
    for plan in plans:
        day = plan.meeting.start.astimezone(zone).date()
        if day != current_day:
            current_day = day
            lines.append("")
            lines.append(_day(plan.meeting.start, zone))
        lines.extend(
            _meeting_lines(
                plan,
                zone,
                reveal_passcodes,
                user_skipped=occurrence_key(plan.meeting) in (skipped_keys or set()),
            )
        )
    return "\n".join(lines)


def render_json(
    plans: list[Plan],
    report: FetchReport,
    *,
    zone: tzinfo,
    now: datetime,
    reveal_passcodes: bool,
    overlap_strategy: str,
    skipped_keys: set[str] | None = None,
) -> str:
    payload = {
        "generated_at": now.isoformat(),
        "timezone": _zone_name(zone, now),
        "overlap_strategy": overlap_strategy,
        "sources": [_source_json(source) for source in report.sources],
        "meetings": [
            _meeting_json(
                plan,
                zone,
                reveal_passcodes,
                user_skipped=occurrence_key(plan.meeting) in (skipped_keys or set()),
            )
            for plan in plans
        ],
    }
    return json.dumps(payload, indent=2)


def _source_lines(report: FetchReport) -> list[str]:
    lines = ["", "Sources"]
    for source in report.sources:
        if source.ok:
            calendars = ", ".join(source.calendars) if source.calendars else "(none)"
            lines.append(f"  {source.source}: {calendars} ({source.meeting_count} events)")
            for warning in source.warnings:
                lines.append(f"    warning: {warning}")
        else:
            lines.append(f"  {source.source}: FAILED — {source.detail}")
            if source.hint:
                for hint_line in source.hint.splitlines():
                    lines.append(f"    {hint_line}")
    return lines


def _meeting_lines(plan: Plan, zone: tzinfo, reveal: bool, *, user_skipped: bool = False) -> list[str]:
    meeting = plan.meeting
    title = " ".join(meeting.title.split()) or "(untitled)"
    clock = f"{_clock(meeting.start, meeting.end, zone)}  {title}"
    if user_skipped and not plan.skip_reason:
        clock = f"{clock}  user-skipped"
    if plan.skip_reason:
        lines = [f"  {clock}  skipped: {plan.skip_reason}"]
    else:
        lines = [f"  {clock}"]
        lines.append(
            "    "
            f"notify {_hm(plan.notify_at, zone)}  "
            f"join {_hm(plan.join_at, zone)}  "
            f"leave {_hm(plan.leave_at, zone)}"
        )
    zoom = meeting.zoom
    if zoom is not None:
        how = "direct" if zoom.direct_join else "open URL"
        identity = zoom.meeting_id or zoom.kind
        if reveal and zoom.passcode:
            secret = f"passcode {zoom.passcode}"
        elif zoom.passcode:
            secret = "passcode yes"
        else:
            secret = "no passcode"
        lines.append(f"    {how}  {identity}  {secret}")
        lines.append(f"    {display_url(zoom.url, reveal=reveal)}")
    labels = ", ".join(f"{ref.source}:{ref.calendar_name}" for ref in meeting.refs)
    if labels:
        lines.append(f"    {labels}")
    for note in plan.notes:
        lines.append(f"    note: {note}")
    return lines


def _meeting_json(plan: Plan, zone: tzinfo, reveal: bool, *, user_skipped: bool = False) -> dict:
    meeting = plan.meeting
    zoom = meeting.zoom
    body = {
        "title": meeting.title,
        "start": meeting.start.astimezone(zone).isoformat(),
        "end": meeting.end.astimezone(zone).isoformat(),
        "all_day": meeting.all_day,
        "declined": meeting.declined,
        "skip_reason": plan.skip_reason,
        "user_skipped": user_skipped,
        "notify_at": _iso(plan.notify_at, zone),
        "join_at": _iso(plan.join_at, zone),
        "leave_at": _iso(plan.leave_at, zone),
        "notes": list(plan.notes),
        "sources": [f"{ref.source}:{ref.calendar_name}" for ref in meeting.refs],
    }
    if zoom is None:
        body["zoom"] = None
    else:
        zoom_body = {
            "url": display_url(zoom.url, reveal=reveal),
            "meeting_id": zoom.meeting_id,
            "kind": zoom.kind,
            "has_passcode": bool(zoom.passcode),
        }
        if reveal:
            zoom_body["passcode"] = zoom.passcode
        body["zoom"] = zoom_body
    return body


def _source_json(source: SourceReport) -> dict:
    return {
        "source": source.source,
        "ok": source.ok,
        "calendars": list(source.calendars),
        "meeting_count": source.meeting_count,
        "detail": source.detail,
        "hint": source.hint,
        "warnings": list(source.warnings),
    }


def _clock(start: datetime, end: datetime, zone: tzinfo) -> str:
    left = start.astimezone(zone)
    right = end.astimezone(zone)
    if left.date() == right.date():
        return f"{left:%H:%M}–{right:%H:%M}"
    return f"{left.day} {left:%b %H:%M}–{right.day} {right:%b %H:%M}"


def _hm(value: datetime | None, zone: tzinfo) -> str:
    if value is None:
        return "--:--"
    return value.astimezone(zone).strftime("%H:%M")


def _iso(value: datetime | None, zone: tzinfo) -> str | None:
    if value is None:
        return None
    return value.astimezone(zone).isoformat()


def _day(value: datetime, zone: tzinfo) -> str:
    local = value.astimezone(zone)
    return f"{local:%a} {local.day} {local:%b}"


def _when(value: datetime, zone: tzinfo) -> str:
    local = value.astimezone(zone)
    return f"{_day(value, zone)} {local:%H:%M}"


clock = _clock
day = _day
hm = _hm


def _zone_name(zone: tzinfo, now: datetime) -> str:
    key = getattr(zone, "key", None)
    if isinstance(key, str) and key:
        return key
    return now.astimezone(zone).tzname() or "local"
