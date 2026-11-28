"""JSON snapshot of the last poll, the active meeting, and planned actions."""

from datetime import datetime

from zoom_scheduler.actions import Active, Scheduled
from zoom_scheduler.calendar_sources.collect import SourceReport
from zoom_scheduler.models import CalendarRef, Meeting, ZoomTarget
from zoom_scheduler.occurrence import occurrence_key, parse_utc, utc_iso
from zoom_scheduler.policy import Plan


def empty_snapshot() -> dict:
    return {
        "last_poll_at": None,
        "outage": False,
        "sources": [],
        "plans": [],
        "active": None,
        "planned_actions": [],
        "recent_conflicts": [],
    }


def source_to_json(source: SourceReport) -> dict:
    return {
        "source": source.source,
        "ok": source.ok,
        "detail": source.detail,
        "hint": source.hint,
        "calendars": list(source.calendars),
        "meeting_count": source.meeting_count,
    }


def plan_to_json(plan: Plan) -> dict:
    meeting = plan.meeting
    zoom = meeting.zoom
    return {
        "title": meeting.title,
        "start": utc_iso(meeting.start),
        "end": utc_iso(meeting.end),
        "all_day": meeting.all_day,
        "declined": meeting.declined,
        "description": meeting.description,
        "location": meeting.location,
        "skip_reason": plan.skip_reason,
        "notify_at": utc_iso(plan.notify_at) if plan.notify_at else None,
        "join_at": utc_iso(plan.join_at) if plan.join_at else None,
        "leave_at": utc_iso(plan.leave_at) if plan.leave_at else None,
        "notes": list(plan.notes),
        "zoom": None
        if zoom is None
        else {
            "url": zoom.url,
            "meeting_id": zoom.meeting_id,
            "passcode": zoom.passcode,
            "kind": zoom.kind,
        },
        "refs": [
            {
                "source": ref.source,
                "calendar_id": ref.calendar_id,
                "calendar_name": ref.calendar_name,
                "event_uid": ref.event_uid,
            }
            for ref in meeting.refs
        ],
    }


def plans_from_snapshot(payload: dict) -> list[Plan]:
    plans: list[Plan] = []
    for raw in payload.get("plans", []):
        if isinstance(raw, dict):
            plans.append(_plan_from_json(raw))
    return plans


def active_to_json(active: Active | None) -> dict | None:
    if active is None:
        return None
    meeting = active.meeting
    zoom = meeting.zoom
    return {
        "key": active.key,
        "meeting_id": active.meeting_id,
        "leave_at": utc_iso(active.leave_at),
        "title": meeting.title,
        "start": utc_iso(meeting.start),
        "end": utc_iso(meeting.end),
        "zoom": None
        if zoom is None
        else {
            "url": zoom.url,
            "meeting_id": zoom.meeting_id,
            "passcode": zoom.passcode,
            "kind": zoom.kind,
        },
    }


def active_from_snapshot(payload: dict) -> Active | None:
    raw = payload.get("active")
    if not isinstance(raw, dict) or "key" not in raw or "leave_at" not in raw:
        return None
    meeting = _meeting_from_active(raw)
    meeting_id = raw.get("meeting_id")
    if meeting_id is not None and not isinstance(meeting_id, str):
        meeting_id = None
    return Active(
        key=str(raw["key"]),
        meeting_id=meeting_id,
        leave_at=parse_utc(str(raw["leave_at"])),
        meeting=meeting,
    )


def scheduled_to_json(items: list[Scheduled]) -> list[dict]:
    return [
        {
            "key": item.key,
            "action": item.action,
            "at": utc_iso(item.at),
            "title": item.title,
        }
        for item in items
    ]


def _plan_from_json(raw: dict) -> Plan:
    zoom_raw = raw.get("zoom")
    zoom = None
    if isinstance(zoom_raw, dict):
        zoom = ZoomTarget(
            url=str(zoom_raw.get("url") or ""),
            meeting_id=zoom_raw.get("meeting_id"),
            passcode=zoom_raw.get("passcode"),
            kind=zoom_raw.get("kind") or "link",
        )
    refs = []
    for ref in raw.get("refs", []):
        if isinstance(ref, dict):
            refs.append(
                CalendarRef(
                    source=str(ref.get("source") or ""),
                    calendar_id=str(ref.get("calendar_id") or ""),
                    calendar_name=str(ref.get("calendar_name") or ""),
                    event_uid=str(ref.get("event_uid") or ""),
                )
            )
    meeting = Meeting(
        title=str(raw.get("title") or ""),
        start=parse_utc(str(raw["start"])),
        end=parse_utc(str(raw["end"])),
        all_day=bool(raw.get("all_day")),
        declined=bool(raw.get("declined")),
        description=str(raw.get("description") or ""),
        location=str(raw.get("location") or ""),
        zoom=zoom,
        refs=tuple(refs),
    )
    return Plan(
        meeting=meeting,
        notify_at=_optional_time(raw.get("notify_at")),
        join_at=_optional_time(raw.get("join_at")),
        leave_at=_optional_time(raw.get("leave_at")),
        skip_reason=raw.get("skip_reason"),
        notes=tuple(raw.get("notes") or ()),
    )


def _meeting_from_active(raw: dict) -> Meeting:
    zoom_raw = raw.get("zoom")
    zoom = None
    if isinstance(zoom_raw, dict):
        zoom = ZoomTarget(
            url=str(zoom_raw.get("url") or ""),
            meeting_id=zoom_raw.get("meeting_id"),
            passcode=zoom_raw.get("passcode"),
            kind=zoom_raw.get("kind") or "link",
        )
    return Meeting(
        title=str(raw.get("title") or ""),
        start=parse_utc(str(raw["start"])),
        end=parse_utc(str(raw["end"])),
        all_day=False,
        declined=False,
        description="",
        location="",
        zoom=zoom,
        refs=(),
    )


def _optional_time(value: object) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    return parse_utc(value)


def meeting_id_of(meeting: Meeting) -> str | None:
    if meeting.zoom is None:
        return None
    return meeting.zoom.meeting_id


def active_for(plan: Plan) -> Active:
    if plan.leave_at is None:
        raise ValueError("cannot activate a plan with no leave time")
    return Active(
        key=occurrence_key(plan.meeting),
        meeting_id=meeting_id_of(plan.meeting),
        leave_at=plan.leave_at,
        meeting=plan.meeting,
    )
