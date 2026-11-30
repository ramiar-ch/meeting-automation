"""Text and JSON for `zoom-scheduler status`."""

import json
from datetime import datetime, tzinfo

from zoom_scheduler.link_parser import display_url
from zoom_scheduler.occurrence import parse_utc
from zoom_scheduler.snapshot import empty_snapshot
from zoom_scheduler.state import Skip


def format_status(
    payload: dict | None,
    *,
    running: bool,
    skips: list[Skip],
    zone: tzinfo,
    now: datetime,
) -> str:
    data = payload or empty_snapshot()
    lines = [f"Daemon: {'running' if running else 'stopped'}"]
    last = data.get("last_poll_at")
    if isinstance(last, str) and last:
        when = parse_utc(last)
        local = when.astimezone(zone)
        lines.append(f"Last poll: {local:%Y-%m-%d %H:%M:%S} ({_age(when, now)})")
    else:
        lines.append("Last poll: never")
    if data.get("outage"):
        lines.append("Calendars: all failed, using the last good plans")
    lines.append("")
    lines.append("Sources")
    sources = data.get("sources") or []
    if not sources:
        lines.append("  (none)")
    for source in sources:
        if source.get("ok"):
            lines.append(f"  {source.get('source')}: ok ({source.get('meeting_count', 0)} events)")
        else:
            detail = source.get("detail") or "unknown"
            lines.append(f"  {source.get('source')}: FAILED — {detail}")
    lines.append("")
    active = data.get("active")
    if isinstance(active, dict) and active.get("key"):
        leave = parse_utc(str(active["leave_at"])).astimezone(zone)
        lines.append(
            f"Active: {active.get('title')} until {leave:%Y-%m-%d %H:%M}  {active.get('key')}"
        )
    else:
        lines.append("Active: none")
    lines.append("")
    lines.append("Next actions")
    actions = data.get("planned_actions") or []
    if not actions:
        lines.append("  (none)")
    for item in actions[:10]:
        when = parse_utc(str(item["at"])).astimezone(zone)
        lines.append(
            f"  {when:%Y-%m-%d %H:%M}  {item['action']:<6}  {item.get('title')}  {item['key']}"
        )
    if len(actions) > 10:
        lines.append(f"  ... {len(actions) - 10} more")
    lines.append("")
    lines.append("Skips")
    if not skips:
        lines.append("  (none)")
    for skip in skips:
        lines.append(f"  {skip.title}  {skip.occurrence_key}  until {skip.leave_at_utc}")
    lines.append("")
    lines.append("Conflicts")
    conflicts = data.get("recent_conflicts") or []
    if not conflicts:
        lines.append("  (none)")
    for conflict in conflicts[-10:]:
        lines.append(
            f"  {conflict.get('at')}  {conflict.get('a_title')} / {conflict.get('b_title')}  {conflict.get('strategy')}"
        )
    return "\n".join(lines)


def status_json(payload: dict | None, *, running: bool, skips: list[Skip]) -> str:
    data = payload or empty_snapshot()
    body = {
        "running": running,
        "last_poll_at": data.get("last_poll_at"),
        "outage": bool(data.get("outage")),
        "sources": data.get("sources") or [],
        "active": _public_active(data.get("active")),
        "planned_actions": data.get("planned_actions") or [],
        "skips": [
            {
                "occurrence_key": skip.occurrence_key,
                "title": skip.title,
                "start_utc": skip.start_utc,
                "leave_at_utc": skip.leave_at_utc,
                "created_at": skip.created_at,
            }
            for skip in skips
        ],
        "recent_conflicts": data.get("recent_conflicts") or [],
    }
    return json.dumps(body, indent=2)


def _public_active(active: object) -> dict | None:
    if not isinstance(active, dict) or not active.get("key"):
        return None
    zoom = active.get("zoom")
    public_zoom = None
    if isinstance(zoom, dict):
        url = str(zoom.get("url") or "")
        public_zoom = {
            "meeting_id": zoom.get("meeting_id"),
            "kind": zoom.get("kind"),
            "has_passcode": bool(zoom.get("passcode")),
            "url": display_url(url, reveal=False),
        }
    return {
        "key": active.get("key"),
        "title": active.get("title"),
        "start": active.get("start"),
        "end": active.get("end"),
        "leave_at": active.get("leave_at"),
        "zoom": public_zoom,
    }


def _age(then: datetime, now: datetime) -> str:
    seconds = int((now - then).total_seconds())
    if seconds < 60:
        return "just now" if seconds < 5 else f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    return f"{seconds // 3600}h ago"


age = _age
