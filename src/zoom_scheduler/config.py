"""Load and save config.yaml. Defaults match the scheduling policy in the spec."""

import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from zoom_scheduler.errors import ConfigError
from zoom_scheduler.policy import Policy

OVERLAP_STRATEGIES = ("finish_current", "switch_on_start")
JOINERS = ("dry_run",)

_TOP_LEVEL = {
    "poll_interval_minutes",
    "lookahead_days",
    "join_lead_minutes",
    "notify_lead_minutes",
    "leave_grace_minutes",
    "hard_cap_hours",
    "late_join_remaining_fraction",
    "overlap_strategy",
    "opt_out_keyword",
    "timezone",
    "exclude_calendar_name_patterns",
    "log_path",
    "tick_seconds",
    "state_path",
    "notifications_enabled",
    "joiner",
    "google",
    "icloud",
}
_GOOGLE = {"enabled", "mode", "calendar_ids"}
_ICLOUD = {"enabled", "calendar_names"}


@dataclass(frozen=True)
class Settings:
    poll_interval_minutes: int = 5
    lookahead_days: int = 7
    join_lead_minutes: int = 1
    notify_lead_minutes: int = 5
    leave_grace_minutes: int = 5
    hard_cap_hours: float = 3
    late_join_remaining_fraction: float = 0.5
    overlap_strategy: str = "finish_current"
    opt_out_keyword: str = "#nojoin"
    timezone: str | None = None
    exclude_calendar_name_patterns: tuple[str, ...] = (
        r"(?i)^birthdays?$",
        r"(?i)holiday",
        r"(?i)^siri suggestions$",
    )
    log_path: str = "~/Library/Logs/zoom-scheduler/scheduler.log"
    tick_seconds: int = 15
    state_path: str = "~/Library/Application Support/zoom-scheduler/state.db"
    notifications_enabled: bool = True
    joiner: str = "dry_run"
    google_enabled: bool = True
    google_mode: str = "selected"
    google_calendar_ids: tuple[str, ...] = ()
    icloud_enabled: bool = True
    icloud_calendar_names: tuple[str, ...] = ()

    def policy(self) -> Policy:
        return Policy(
            join_lead=timedelta(minutes=self.join_lead_minutes),
            notify_lead=timedelta(minutes=self.notify_lead_minutes),
            leave_grace=timedelta(minutes=self.leave_grace_minutes),
            hard_cap=timedelta(seconds=self.hard_cap_hours * 3600),
            opt_out_keyword=self.opt_out_keyword,
            late_join_remaining_fraction=self.late_join_remaining_fraction,
            overlap_strategy=self.overlap_strategy,
        )


def find_config(explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit
    env = os.environ.get("ZOOM_SCHED_CONFIG", "").strip()
    if env:
        return Path(env).expanduser()
    cwd = Path.cwd() / "config.yaml"
    if cwd.is_file():
        return cwd
    home = Path.home() / ".config" / "zoom-scheduler" / "config.yaml"
    if home.is_file():
        return home
    return None


def load_settings(path: Path | None) -> Settings:
    if path is None:
        return Settings()
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Could not parse {path}: {exc}") from exc
    if loaded is None:
        return Settings()
    if not isinstance(loaded, dict):
        raise ConfigError(f"{path} must be a mapping")
    return settings_from_dict(loaded)


def settings_from_dict(data: dict) -> Settings:
    _reject_unknown(data, _TOP_LEVEL, "config")
    google = _section(data, "google", _GOOGLE)
    icloud = _section(data, "icloud", _ICLOUD)
    patterns = tuple(_string_list(data.get("exclude_calendar_name_patterns", None), "exclude_calendar_name_patterns"))
    if "exclude_calendar_name_patterns" not in data:
        patterns = Settings.exclude_calendar_name_patterns
    for pattern in patterns:
        _compile(pattern, "exclude_calendar_name_patterns")
    strategy = _string(data.get("overlap_strategy", "finish_current"), "overlap_strategy")
    if strategy not in OVERLAP_STRATEGIES:
        raise ConfigError(
            f"overlap_strategy must be one of: {', '.join(OVERLAP_STRATEGIES)}"
        )
    mode = _string(google.get("mode", "selected"), "google.mode")
    if mode not in {"selected", "ids"}:
        raise ConfigError("google.mode must be 'selected' or 'ids'")
    joiner = _string(data.get("joiner", "dry_run"), "joiner")
    if joiner not in JOINERS:
        raise ConfigError(f"joiner must be one of: {', '.join(JOINERS)}")
    state_path = _string(data.get("state_path", Settings.state_path), "state_path")
    if not state_path.strip():
        raise ConfigError("state_path must not be empty")
    timezone = data.get("timezone", None)
    if timezone is not None:
        timezone = _string(timezone, "timezone") or None
    keyword = data.get("opt_out_keyword", "#nojoin")
    if keyword is None:
        keyword = ""
    keyword = _string(keyword, "opt_out_keyword")
    return Settings(
        poll_interval_minutes=_int_in(data, "poll_interval_minutes", 5, minimum=1),
        lookahead_days=_int_in(data, "lookahead_days", 7, minimum=1),
        join_lead_minutes=_int_in(data, "join_lead_minutes", 1, minimum=0),
        notify_lead_minutes=_int_in(data, "notify_lead_minutes", 5, minimum=0),
        leave_grace_minutes=_int_in(data, "leave_grace_minutes", 5, minimum=0),
        hard_cap_hours=_float_in(data, "hard_cap_hours", 3, minimum=0.01),
        late_join_remaining_fraction=_float_in(
            data, "late_join_remaining_fraction", 0.5, minimum=0, maximum=1
        ),
        overlap_strategy=strategy,
        opt_out_keyword=keyword,
        timezone=timezone,
        exclude_calendar_name_patterns=patterns,
        log_path=_string(data.get("log_path", Settings.log_path), "log_path"),
        tick_seconds=_int_in(data, "tick_seconds", 15, minimum=1),
        state_path=state_path,
        notifications_enabled=_bool(data.get("notifications_enabled", True), "notifications_enabled"),
        joiner=joiner,
        google_enabled=_bool(google.get("enabled", True), "google.enabled"),
        google_mode=mode,
        google_calendar_ids=tuple(_string_list(google.get("calendar_ids", []), "google.calendar_ids")),
        icloud_enabled=_bool(icloud.get("enabled", True), "icloud.enabled"),
        icloud_calendar_names=tuple(
            _string_list(icloud.get("calendar_names", []), "icloud.calendar_names")
        ),
    )


def _section(data: dict, name: str, allowed: set[str]) -> dict:
    raw = data.get(name, {})
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{name} must be a mapping")
    _reject_unknown(raw, allowed, name)
    return raw


def _reject_unknown(data: dict, allowed: set[str], where: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(f"Unknown {where} keys: {', '.join(unknown)}")


def _int_in(data: dict, name: str, default: int, *, minimum: int) -> int:
    if name not in data or data[name] is None:
        return default
    value = data[name]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an integer")
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    return value


def _float_in(
    data: dict,
    name: str,
    default: float,
    *,
    minimum: float,
    maximum: float | None = None,
) -> float:
    if name not in data or data[name] is None:
        return default
    value = data[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} must be a number")
    number = float(value)
    if number < minimum or (maximum is not None and number > maximum):
        upper = "" if maximum is None else f" and <= {maximum}"
        raise ConfigError(f"{name} must be >= {minimum}{upper}")
    return number


def _bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be true or false")
    return value


def _string(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be a string")
    return value


def _string_list(value: object, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{name} must be a list of strings")
    return list(value)


def save_settings(path: Path, data: dict) -> Settings:
    """Validate ``data`` and replace ``path``.

    A ``ConfigError`` writes nothing. An empty timezone is omitted, because
    loading treats a missing timezone and an empty one the same way: the Mac's
    local zone. The previous file is kept as ``<name>.bak``.
    """

    settings = settings_from_dict(data)
    resolve_timezone(settings.timezone)
    text = _dump_settings(settings)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    payload = text.encode("utf-8")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    except Exception:
        os.close(fd)
        temporary.unlink(missing_ok=True)
        raise
    os.close(fd)
    try:
        if destination.is_file():
            backup = destination.with_name(destination.name + ".bak")
            _copy_bytes(destination, backup)
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return settings


def _copy_bytes(source: Path, dest: Path) -> None:
    dest.write_bytes(source.read_bytes())


def _dump_settings(settings: Settings) -> str:
    document: dict = {
        "poll_interval_minutes": settings.poll_interval_minutes,
        "lookahead_days": settings.lookahead_days,
        "join_lead_minutes": settings.join_lead_minutes,
        "notify_lead_minutes": settings.notify_lead_minutes,
        "leave_grace_minutes": settings.leave_grace_minutes,
        "hard_cap_hours": settings.hard_cap_hours,
        "late_join_remaining_fraction": settings.late_join_remaining_fraction,
        "overlap_strategy": settings.overlap_strategy,
        "opt_out_keyword": settings.opt_out_keyword,
    }
    if settings.timezone:
        document["timezone"] = settings.timezone
    document.update(
        {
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
    )
    body = yaml.safe_dump(document, sort_keys=False, allow_unicode=True, width=1000)
    header = (
        "# The Zoom scheduler window manages this file.\n"
        "# Comments are not preserved.\n"
        "\n"
    )
    return header + body


def resolve_timezone(name: str | None) -> tzinfo:
    """Zone used when printing times. An empty name means the local zone."""

    if not name:
        local = datetime.now().astimezone().tzinfo
        return local if local is not None else UTC
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"unknown timezone {name}") from exc


def _compile(pattern: str, name: str) -> None:
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ConfigError(f"{name} has an invalid pattern {pattern!r}: {exc}") from exc
