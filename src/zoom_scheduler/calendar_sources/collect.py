"""Fetch every enabled calendar and merge the results."""

from dataclasses import dataclass
from datetime import datetime

from zoom_scheduler.calendar_sources.base import SourceBatch
from zoom_scheduler.calendar_sources.google import GoogleCalendarSource
from zoom_scheduler.calendar_sources.icloud import ICloudCalendarSource
from zoom_scheduler.calendar_sources.merge import merge_meetings
from zoom_scheduler.config import Settings
from zoom_scheduler.errors import AuthError, ConfigError, SourceError
from zoom_scheduler.models import Meeting
from zoom_scheduler.secrets import redact


@dataclass(frozen=True)
class SourceReport:
    source: str
    ok: bool
    calendars: tuple[str, ...]
    meeting_count: int
    detail: str = ""
    hint: str = ""
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class FetchReport:
    meetings: tuple[Meeting, ...]
    sources: tuple[SourceReport, ...]


def fetch_meetings(settings: Settings, start: datetime, end: datetime) -> FetchReport:
    jobs = []
    if settings.google_enabled:
        jobs.append(("google", lambda: GoogleCalendarSource.from_settings(settings).fetch(start, end)))
    if settings.icloud_enabled:
        jobs.append(("icloud", lambda: ICloudCalendarSource.from_settings(settings).fetch(start, end)))
    if not jobs:
        raise ConfigError("Both google and icloud are disabled in config.yaml.")

    reports: list[SourceReport] = []
    meetings: list[Meeting] = []
    for name, fetch in jobs:
        try:
            batch = fetch()
        except AuthError as exc:
            reports.append(SourceReport(name, False, (), 0, exc.message, exc.hint))
            continue
        except SourceError as exc:
            reports.append(SourceReport(name, False, (), 0, exc.message))
            continue
        except Exception as exc:
            reports.append(SourceReport(name, False, (), 0, redact(str(exc))[:300]))
            continue
        reports.append(_report(batch))
        meetings.extend(batch.meetings)
    return FetchReport(tuple(merge_meetings(meetings)), tuple(reports))


def _report(batch: SourceBatch) -> SourceReport:
    return SourceReport(
        source=batch.source,
        ok=True,
        calendars=batch.calendars,
        meeting_count=len(batch.meetings),
        warnings=batch.warnings,
    )
