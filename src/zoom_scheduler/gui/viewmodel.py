"""Sentences, rows, and badges for the window. No Qt imports."""

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from zoom_scheduler.calendar_sources.collect import fetch_meetings
from zoom_scheduler.cli import ICLOUD_SETUP_LINES, skip_record
from zoom_scheduler.config import find_config
from zoom_scheduler.gui.daemon_control import ProcessState, redact_process_output
from zoom_scheduler.link_parser import display_url
from zoom_scheduler.occurrence import parse_utc
from zoom_scheduler.policy import SKIP_ALL_DAY, SKIP_DECLINED, SKIP_OPT_OUT, plan_meetings, visible_plans
from zoom_scheduler.render import clock, day, hm
from zoom_scheduler.secrets import GOOGLE_SECRET_NAMES, ICLOUD_SECRET_NAMES
from zoom_scheduler.state import read_skip_keys
from zoom_scheduler.status_view import age, status_json

PRACTICE_MODE = "Practice mode. Zoom is not opened. The scheduler is only deciding and logging."
ALREADY_RUNNING = "Already running (started outside this window)."
CLOSE_WARNING = "Closing the window stops the scheduler."
CLOSE_STOP = "Stop and close"
CLOSE_CANCEL = "Cancel"
FORCE_STOP_NOTE = "The scheduler is still running. Force stop skips the final snapshot save."
KILLED_NOTE = "The scheduler was force-stopped. The final snapshot save was skipped."
SAVED_TAKES_EFFECT = "Saved. Takes effect when the scheduler starts."
UNSAVED_CHANGES = "You have unsaved changes."
SETTINGS_SAVED = "Saved. The running scheduler still uses the old settings."
SETTINGS_SAVED_ELSEWHERE = (
    "Saved. The running scheduler still uses the old settings. Restart it where it was started."
)
SCHEDULE_EMPTY = "No upcoming Zoom meetings in this window."
SCHEDULE_FOOTNOTE = (
    "This list was just read from your calendars. The home screen shows the last check by the scheduler."
)
CALENDARS_UNREADABLE = "No calendars could be read."
WAITING_FOR_GOOGLE = "Waiting for you to finish signing in in your browser…"
READING_CALENDARS = "Reading your calendars…"
REVEAL_HELP = "Shows passcodes for this window only. It is not saved."
JOINER_LABEL = "Practice mode (Zoom is not opened)"
NAV = ("Home", "Schedule", "Settings", "Setup")

_SOURCE_NAMES = {"google": "Google", "icloud": "iCloud"}
_STATUS = {
    SKIP_DECLINED: "You declined",
    SKIP_ALL_DAY: "All-day",
    SKIP_OPT_OUT: "Marked don't join",
}
_ACTIONS = {"notify": "Notify", "join": "Join", "leave": "Leave"}
_OVERLAP_NOTE = "overlaps another Zoom meeting"
_UNDER_HALF = "in progress, under half remaining; still join"
_IN_PROGRESS = "in progress"
_ERROR_FIELDS = (
    "exclude_calendar_name_patterns",
    "late_join_remaining_fraction",
    "poll_interval_minutes",
    "lookahead_days",
    "join_lead_minutes",
    "notify_lead_minutes",
    "leave_grace_minutes",
    "hard_cap_hours",
    "notifications_enabled",
    "overlap_strategy",
    "opt_out_keyword",
    "tick_seconds",
    "state_path",
    "log_path",
    "google.calendar_ids",
    "google.enabled",
    "google.mode",
    "icloud.calendar_names",
    "icloud.enabled",
    "timezone",
    "joiner",
)


@dataclass(frozen=True)
class HomeView:
    running_line: str
    practice_line: str
    last_check: str
    stale_line: str
    outage_line: str
    sources: tuple[str, ...]
    active_line: str
    actions: tuple[str, ...]
    notice: str
    start_enabled: bool
    stop_enabled: bool
    force_stop_enabled: bool


@dataclass(frozen=True)
class ScheduleRow:
    occurrence_key: str
    day: str
    title: str
    clock: str
    status: str
    badges: tuple[str, ...]
    overlap_line: str
    still_join: str
    times: str
    passcode_line: str
    revealed_passcode: str
    open_line: str
    link: str
    calendars: str
    button: str


@dataclass(frozen=True)
class DayGroup:
    day: str
    rows: tuple[ScheduleRow, ...]


@dataclass(frozen=True)
class SchedulePage:
    groups: tuple[DayGroup, ...]
    empty: str
    failures: tuple[str, ...]
    footnote: str


@dataclass(frozen=True)
class Control:
    key: str
    label: str
    kind: str
    minimum: float | None = None
    maximum: float | None = None
    help: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    read_only: bool = False


@dataclass(frozen=True)
class Section:
    title: str
    advanced: bool
    help: str
    controls: tuple[Control, ...]


def config_path_for_launch(explicit: Path | None) -> Path:
    """Resolve the config once. A missing file is created on the first save."""

    found = find_config(explicit)
    if found is None:
        found = Path.home() / ".config" / "zoom-scheduler" / "config.yaml"
    return found.expanduser().resolve()


def home_view(
    snapshot: dict | None,
    *,
    settings,
    now: datetime,
    updated_at: datetime | None,
    read_failed: bool,
    process: ProcessState,
    config_error: str = "",
) -> HomeView:
    zone = _zone(settings)
    body = _loads(status_json(snapshot, running=process.phase in {"running", "external"}, skips=[]))
    running = process.phase in {"running", "external", "starting", "stopping"}
    practice = ""
    if settings is not None and settings.joiner == "dry_run" and process.phase in {"running", "external"}:
        practice = PRACTICE_MODE
    last = _last_check(body.get("last_poll_at"), zone, now)
    stale = ""
    if read_failed and updated_at is not None:
        stale = f"Updated {age(updated_at, now)}."
    outage = ""
    if body.get("outage"):
        outage = "All calendars failed. Still using the last schedule."
    actions = tuple(_action_lines(body.get("planned_actions") or [], zone))
    if not actions and last != "Has not checked yet.":
        actions = ("Nothing is scheduled.",)
    return HomeView(
        running_line=_running_line(process.phase, running),
        practice_line=practice,
        last_check=last,
        stale_line=stale,
        outage_line=outage,
        sources=tuple(describe_source(source) for source in body.get("sources") or []),
        active_line=_active_line(body.get("active"), zone),
        actions=actions,
        notice=_notice(process, config_error),
        start_enabled=process.phase in {"idle", "failed"} and not process.owns,
        stop_enabled=process.owns and process.phase != "stopping",
        force_stop_enabled=process.force_stop_available,
    )


def schedule_page(plans, skipped_keys, settings, *, reveal: bool, running: bool, sources=()) -> SchedulePage:
    zone = _zone(settings)
    strategy = settings.overlap_strategy if settings is not None else "finish_current"
    rows = [
        _row(plan, zone, strategy, skipped_keys, reveal=reveal)
        for plan in plans
    ]
    groups: list[DayGroup] = []
    for row in rows:
        if groups and groups[-1].day == row.day:
            groups[-1] = DayGroup(row.day, groups[-1].rows + (row,))
        else:
            groups.append(DayGroup(row.day, (row,)))
    failures = tuple(describe_source(source) for source in sources if not _source_ok(source))
    empty = ""
    if not rows:
        empty = CALENDARS_UNREADABLE if failures and len(failures) == len(tuple(sources)) and sources else SCHEDULE_EMPTY
    footnote = SCHEDULE_FOOTNOTE if running else ""
    return SchedulePage(tuple(groups), empty, failures, footnote)


def skip_effect(*, running: bool, tick_seconds: int) -> str:
    if running:
        return f"Applies at the scheduler's next check, within {tick_seconds} seconds."
    return SAVED_TAKES_EFFECT


def describe_source(source) -> str:
    name = _SOURCE_NAMES.get(_source_field(source, "source", ""), _source_field(source, "source", ""))
    if _source_ok(source):
        return f"{name}: Working, {_source_field(source, 'meeting_count', 0)} events."
    detail = str(_source_field(source, "detail", "") or "")
    hint = str(_source_field(source, "hint", "") or "")
    line = f"{name}: Not working."
    if detail:
        line = f"{line} {detail}"
    if hint and hint not in line:
        line = f"{line} {hint}"
    return line


def settings_sections(config_path: Path) -> tuple[Section, ...]:
    finish = "Staying in the current meeting until it ends."
    switch = "Switching to the one that is starting."
    return (
        Section(
            "Timing",
            False,
            "",
            (
                Control("notify_lead_minutes", "Notify this many minutes before joining", "int", minimum=0),
                Control("join_lead_minutes", "Join this many minutes before the start", "int", minimum=0),
                Control("leave_grace_minutes", "Stay this many minutes after the scheduled end", "int", minimum=0),
                Control("hard_cap_hours", "Never stay longer than this many hours after the start", "float", minimum=0.01),
                Control("lookahead_days", "How many days ahead to look", "int", minimum=1),
                Control("poll_interval_minutes", "How often to re-read calendars, in minutes", "int", minimum=1),
            ),
        ),
        Section(
            "Overlaps",
            False,
            "",
            (
                Control(
                    "overlap_strategy",
                    "When two Zoom meetings overlap",
                    "choice",
                    choices=(("finish_current", finish), ("switch_on_start", switch)),
                ),
            ),
        ),
        Section(
            "Don't join",
            False,
            "",
            (
                Control(
                    "opt_out_keyword",
                    "If the title or description contains this, skip the meeting.",
                    "text",
                ),
            ),
        ),
        Section(
            "Calendars",
            False,
            "Google, in Selected mode, uses the calendars checked in Google Calendar. "
            "Ids mode uses only the ids listed here. "
            "iCloud uses every calendar except the exclude patterns, unless names are listed. "
            "A list of names is the whole set.",
            (
                Control("google_enabled", "Google Calendar", "bool"),
                Control(
                    "google_mode",
                    "Which Google calendars",
                    "choice",
                    choices=(
                        ("selected", "Calendars checked in Google Calendar"),
                        ("ids", "Only the ids listed below"),
                    ),
                ),
                Control("google_calendar_ids", "Google calendar ids", "lines"),
                Control("icloud_enabled", "iCloud", "bool"),
                Control("icloud_calendar_names", "iCloud calendar names", "lines"),
            ),
        ),
        Section(
            "Notifications",
            False,
            "Notifications may appear as Script Editor. Allow Script Editor in System Settings → Notifications.",
            (Control("notifications_enabled", "Notify me", "bool"),),
        ),
        Section(
            "Time zone",
            False,
            "Blank means this Mac.",
            (Control("timezone", "Time zone", "text", help="Blank means this Mac."),),
        ),
        Section(
            "Advanced",
            True,
            "These are here so a problem can be diagnosed.",
            (
                Control("tick_seconds", "How often the scheduler wakes, in seconds", "int", minimum=1),
                Control(
                    "late_join_remaining_fraction",
                    "Still join when this fraction of the meeting remains",
                    "float",
                    minimum=0,
                    maximum=1,
                    help="If a meeting is already going and less than this fraction remains, still join.",
                ),
                Control(
                    "exclude_calendar_name_patterns",
                    "Calendar names to ignore",
                    "lines",
                    help="Each line is a regular expression. Used when that calendar has no explicit list.",
                ),
                Control("log_path", "Log file", "text"),
                Control("state_path", "State file", "text"),
                Control("config_path", "Config file", "text", help=str(config_path), read_only=True),
                Control("joiner", JOINER_LABEL, "text", read_only=True),
            ),
        ),
    )


def load_schedule(settings, *, days: int, now: datetime):
    """The same window as ``upcoming``: from one minute ago through ``days``."""

    horizon = now + timedelta(days=days)
    report = fetch_meetings(settings, now - timedelta(minutes=1), horizon)
    plans = visible_plans(
        plan_meetings(list(report.meetings), settings.policy(), now),
        now,
        horizon,
    )
    skipped = read_skip_keys(settings.state_path)
    return plans, skipped, report


def store_skip(state, plan, now: datetime) -> str | None:
    """Store one skip. Returns the already-skipped sentence, or None when it is new."""

    record = skip_record(plan, now)
    if record.occurrence_key in state.skip_keys():
        return f"Already skipped {plan.meeting.title} ({record.occurrence_key})"
    state.add_skip(record)
    return None


def restore_skip(state, occurrence_key: str) -> None:
    """Remove the skip and the join and leave ledger rows for that occurrence."""

    state.remove_skip(occurrence_key)
    state.clear_attendance(occurrence_key)


def flat_form_values(settings) -> dict:
    """Widget values. Lists are one entry per line. An empty timezone is blank."""

    data = settings_form_data(settings)
    google = data.pop("google")
    icloud = data.pop("icloud")
    data["exclude_calendar_name_patterns"] = "\n".join(data["exclude_calendar_name_patterns"])
    data["google_enabled"] = google["enabled"]
    data["google_mode"] = google["mode"]
    data["google_calendar_ids"] = "\n".join(google["calendar_ids"])
    data["icloud_enabled"] = icloud["enabled"]
    data["icloud_calendar_names"] = "\n".join(icloud["calendar_names"])
    return data


def settings_dict_from_form(values: dict) -> dict:
    """The mapping ``save_settings`` accepts. Secrets are not part of it."""

    def lines(value: object) -> list[str]:
        return [line.strip() for line in str(value).splitlines() if line.strip()]

    return {
        "poll_interval_minutes": int(values["poll_interval_minutes"]),
        "lookahead_days": int(values["lookahead_days"]),
        "join_lead_minutes": int(values["join_lead_minutes"]),
        "notify_lead_minutes": int(values["notify_lead_minutes"]),
        "leave_grace_minutes": int(values["leave_grace_minutes"]),
        "hard_cap_hours": float(values["hard_cap_hours"]),
        "late_join_remaining_fraction": float(values["late_join_remaining_fraction"]),
        "overlap_strategy": values["overlap_strategy"],
        "opt_out_keyword": values.get("opt_out_keyword", ""),
        "timezone": values.get("timezone") or "",
        "exclude_calendar_name_patterns": lines(values.get("exclude_calendar_name_patterns", "")),
        "log_path": values["log_path"],
        "tick_seconds": int(values["tick_seconds"]),
        "state_path": values["state_path"],
        "notifications_enabled": bool(values["notifications_enabled"]),
        "joiner": "dry_run",
        "google": {
            "enabled": bool(values["google_enabled"]),
            "mode": values["google_mode"],
            "calendar_ids": lines(values.get("google_calendar_ids", "")),
        },
        "icloud": {
            "enabled": bool(values["icloud_enabled"]),
            "calendar_names": lines(values.get("icloud_calendar_names", "")),
        },
    }


def widget_for_config_error(message: str) -> str | None:
    field = field_for_config_error(message)
    if field is None:
        return None
    return {
        "google.enabled": "google_enabled",
        "google.mode": "google_mode",
        "google.calendar_ids": "google_calendar_ids",
        "icloud.enabled": "icloud_enabled",
        "icloud.calendar_names": "icloud_calendar_names",
    }.get(field, field)


def settings_form_data(settings) -> dict:
    return {
        "poll_interval_minutes": settings.poll_interval_minutes,
        "lookahead_days": settings.lookahead_days,
        "join_lead_minutes": settings.join_lead_minutes,
        "notify_lead_minutes": settings.notify_lead_minutes,
        "leave_grace_minutes": settings.leave_grace_minutes,
        "hard_cap_hours": settings.hard_cap_hours,
        "late_join_remaining_fraction": settings.late_join_remaining_fraction,
        "overlap_strategy": settings.overlap_strategy,
        "opt_out_keyword": settings.opt_out_keyword,
        "timezone": settings.timezone or "",
        "exclude_calendar_name_patterns": list(settings.exclude_calendar_name_patterns),
        "log_path": settings.log_path,
        "tick_seconds": settings.tick_seconds,
        "state_path": settings.state_path,
        "notifications_enabled": settings.notifications_enabled,
        "joiner": settings.joiner,
        "google": {
            "enabled": settings.google_enabled,
            "mode": settings.google_mode,
            "calendar_ids": list(settings.google_calendar_ids),
        },
        "icloud": {
            "enabled": settings.icloud_enabled,
            "calendar_names": list(settings.icloud_calendar_names),
        },
    }


def settings_saved_banner(*, running: bool, owns: bool) -> str:
    if not running:
        return "Saved."
    if owns:
        return SETTINGS_SAVED
    return SETTINGS_SAVED_ELSEWHERE


def field_for_config_error(message: str) -> str | None:
    for key in _ERROR_FIELDS:
        if key in message:
            return key
    return None


def source_connected(present: dict[str, bool], names: tuple[str, ...]) -> str:
    if names and all(present.get(name) for name in names):
        return "Connected"
    return "Not connected."


def google_connected(present: dict[str, bool]) -> str:
    return source_connected(present, GOOGLE_SECRET_NAMES)


def icloud_connected(present: dict[str, bool]) -> str:
    return source_connected(present, ICLOUD_SECRET_NAMES)


def credentials_present(names: tuple[str, ...], getter) -> dict[str, bool]:
    """Whether each keychain item exists. Values are never returned."""

    return {name: bool(getter(name)) for name in names}


def icloud_help() -> str:
    return "\n".join(ICLOUD_SETUP_LINES)


def overlap_sentence(strategy: str) -> str:
    if strategy == "switch_on_start":
        return "If this overlaps another Zoom meeting, switch when the next one starts."
    return "If this overlaps another Zoom meeting, stay until the current one ends."


def _running_line(phase: str, running: bool) -> str:
    if phase == "starting":
        return "Starting the scheduler…"
    if phase == "stopping":
        return "Stopping the scheduler…"
    if running:
        return "Checking calendars"
    return "Not running."


def _notice(process: ProcessState, config_error: str) -> str:
    if process.phase == "external" or process.already_running_exit:
        return ALREADY_RUNNING
    if process.killed and process.phase == "idle":
        return KILLED_NOTE
    if process.force_stop_available:
        return FORCE_STOP_NOTE
    parts: list[str] = []
    if process.phase == "failed":
        if process.exit_code is not None:
            parts.append(f"The scheduler stopped (exit {process.exit_code}).")
        elif process.detail:
            parts.append(process.detail)
        tail = redact_process_output(process.stderr_tail).strip()
        if tail:
            parts.append(tail)
    elif config_error:
        parts.append(config_error)
    return "\n".join(parts)


def _last_check(last, zone: tzinfo, now: datetime) -> str:
    if not isinstance(last, str) or not last:
        return "Has not checked yet."
    when = parse_utc(last)
    local = when.astimezone(zone)
    return f"Last check: {local:%Y-%m-%d %H:%M:%S} ({age(when, now)})"


def _active_line(active, zone: tzinfo) -> str:
    if not isinstance(active, dict) or not active.get("key"):
        return "Not in a meeting."
    title = " ".join(str(active.get("title") or "").split()) or "(untitled)"
    leave = active.get("leave_at")
    if not isinstance(leave, str) or not leave:
        return f"{title} would stay until the scheduled end."
    try:
        when = parse_utc(leave)
    except ValueError:
        return f"{title} would stay until the scheduled end."
    return f"{title} would stay until {day(when, zone)} {hm(when, zone)}."


def _action_lines(items, zone: tzinfo) -> tuple[str, ...]:
    lines: list[str] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("at"):
            continue
        try:
            lines.append(_action_sentence(item, zone))
        except (TypeError, ValueError):
            continue
    return tuple(lines)


def _action_sentence(item: dict, zone: tzinfo) -> str:
    when = parse_utc(str(item["at"]))
    title = " ".join(str(item.get("title") or "").split()) or "(untitled)"
    label = _ACTIONS.get(str(item.get("action")), str(item.get("action") or "Do"))
    return f"{label} {title} at {hm(when, zone)}"


def _row(plan, zone: tzinfo, strategy: str, skipped_keys, *, reveal: bool) -> ScheduleRow:
    meeting = plan.meeting
    key = _occurrence(meeting)
    title = " ".join(meeting.title.split()) or "(untitled)"
    user_skipped = key in skipped_keys
    if user_skipped:
        status = "Skipped by you"
    elif plan.skip_reason in _STATUS:
        status = _STATUS[plan.skip_reason]
    elif plan.skip_reason:
        status = plan.skip_reason
    else:
        status = "Will join."
    notes = plan.notes
    badges: list[str] = []
    overlap_line = ""
    still_join = ""
    if any(_OVERLAP_NOTE in note for note in notes):
        badges.append("Overlaps")
        overlap_line = overlap_sentence(strategy)
    if any(note == _UNDER_HALF or note == _IN_PROGRESS for note in notes):
        badges.append("Already started")
    if any(note == _UNDER_HALF for note in notes):
        still_join = "It will still join."
    times = ""
    if plan.skip_reason is None:
        times = (
            f"notify {hm(plan.notify_at, zone)}  "
            f"join {hm(plan.join_at, zone)}  "
            f"leave {hm(plan.leave_at, zone)}"
        )
    zoom = meeting.zoom
    if zoom is not None and zoom.passcode:
        passcode_line = "Has a passcode."
        revealed = zoom.passcode if reveal else ""
    elif zoom is not None:
        passcode_line = "No passcode."
        revealed = ""
    else:
        passcode_line = ""
        revealed = ""
    if zoom is None:
        open_line = ""
        link = ""
    else:
        open_line = "By meeting id" if zoom.direct_join else "By opening the link."
        link = display_url(zoom.url, reveal=reveal)
    calendars = ", ".join(f"{ref.source}:{ref.calendar_name}" for ref in meeting.refs)
    return ScheduleRow(
        occurrence_key=key,
        day=day(meeting.start, zone),
        title=title,
        clock=clock(meeting.start, meeting.end, zone),
        status=status,
        badges=tuple(badges),
        overlap_line=overlap_line,
        still_join=still_join,
        times=times,
        passcode_line=passcode_line,
        revealed_passcode=revealed,
        open_line=open_line,
        link=link,
        calendars=calendars,
        button="Restore" if user_skipped else "Skip",
    )


def _occurrence(meeting) -> str:
    from zoom_scheduler.occurrence import occurrence_key

    return occurrence_key(meeting)


def _zone(settings) -> tzinfo:
    from zoom_scheduler.config import resolve_timezone

    name = settings.timezone if settings is not None else None
    return resolve_timezone(name)


def _loads(text: str) -> dict:
    import json

    body = json.loads(text)
    if not isinstance(body, dict):
        return {}
    return body


def _source_field(source, name: str, default):
    if isinstance(source, dict):
        return source.get(name, default)
    return getattr(source, name, default)


def _source_ok(source) -> bool:
    return bool(_source_field(source, "ok", False))
