"""Read-only iCloud calendar via CalDAV.

Authentication is the Apple ID plus an app-specific password, stored in
the secrets file or env. The server is https://caldav.icloud.com/.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import caldav

from zoom_scheduler.calendar_sources.base import SourceBatch, include_calendar
from zoom_scheduler.config import Settings
from zoom_scheduler.errors import AuthError, SourceError
from zoom_scheduler.link_parser import extract_zoom_target
from zoom_scheduler.models import CalendarRef, Meeting
from zoom_scheduler.secrets import ICLOUD_APPLE_ID, ICLOUD_APP_PASSWORD, get_secret, redact

log = logging.getLogger(__name__)

_CALDAV_URL = "https://caldav.icloud.com/"
_AUTH_HINT = (
    "Create an app-specific password at https://account.apple.com "
    "(Sign-In and Security → App-Specific Passwords) and run:\n"
    "  uv run zoom-scheduler auth icloud"
)


class ICloudCalendarSource:
    name = "icloud"

    def __init__(
        self,
        apple_id: str,
        app_password: str,
        *,
        calendar_names: tuple[str, ...],
        exclude_patterns: tuple[str, ...],
        floating_tz: datetime.tzinfo,
        client=None,
    ) -> None:
        self._apple_id = apple_id
        self._app_password = app_password
        self._calendar_names = calendar_names
        self._exclude_patterns = exclude_patterns
        self._floating_tz = floating_tz
        self._client = client

    @classmethod
    def from_settings(cls, settings: Settings) -> "ICloudCalendarSource":
        apple_id = get_secret(ICLOUD_APPLE_ID)
        password = get_secret(ICLOUD_APP_PASSWORD)
        if not apple_id or not password:
            raise AuthError("icloud", "not authenticated", _AUTH_HINT)
        if settings.timezone:
            try:
                floating = ZoneInfo(settings.timezone)
            except ZoneInfoNotFoundError as exc:
                raise SourceError("icloud", f"unknown timezone {settings.timezone}") from exc
        else:
            floating = datetime.now().astimezone().tzinfo or UTC
        return cls(
            apple_id,
            password,
            calendar_names=settings.icloud_calendar_names,
            exclude_patterns=settings.exclude_calendar_name_patterns,
            floating_tz=floating,
        )

    def fetch(self, start: datetime, end: datetime) -> SourceBatch:
        client = self._client or _dav_client(self._apple_id, self._app_password)
        try:
            calendars = client.principal().calendars()
        except AuthError:
            raise
        except Exception as exc:
            raise _classify(exc, self._app_password) from exc

        names: list[str] = []
        meetings: list[Meeting] = []
        warnings: list[str] = []
        for calendar in calendars:
            name = _calendar_name(calendar)
            if not include_calendar(name, self._calendar_names, self._exclude_patterns):
                log.debug("skipping icloud calendar %s", name)
                continue
            names.append(name)
            try:
                events, expansion_warning = load_events(calendar, start, end)
            except Exception as exc:
                warnings.append(f"{name}: {redact(str(exc), self._app_password)[:300]}")
                continue
            if expansion_warning:
                warnings.append(f"{name}: {expansion_warning}")
            calendar_id = str(getattr(calendar, "url", name))
            for event in events:
                component = getattr(event, "icalendar_component", None)
                if component is None:
                    continue
                meeting = parse_vevent(
                    component,
                    calendar_id=calendar_id,
                    calendar_name=name,
                    self_emails={self._apple_id},
                    floating_tz=self._floating_tz,
                )
                if meeting is not None:
                    meetings.append(meeting)
        return SourceBatch("icloud", tuple(names), tuple(meetings), tuple(warnings))


def parse_vevent(
    component,
    *,
    calendar_id: str,
    calendar_name: str,
    self_emails: set[str],
    floating_tz: datetime.tzinfo,
) -> Meeting | None:
    """Turn one VEVENT into a Meeting. Cancelled events are dropped."""

    status = str(component.get("status") or "").upper()
    if status == "CANCELLED":
        return None
    start_prop = component.get("dtstart")
    if start_prop is None:
        return None
    try:
        start, start_all_day = _ical_time(start_prop, floating_tz)
        end_prop = component.get("dtend")
        if end_prop is not None:
            end, end_all_day = _ical_time(end_prop, floating_tz)
            all_day = start_all_day and end_all_day
        else:
            duration = component.get("duration")
            span = getattr(duration, "dt", None) if duration is not None else None
            end = start + span if isinstance(span, timedelta) else start + timedelta(hours=1)
            all_day = start_all_day
    except ValueError:
        log.warning("skipping ics event %s: bad start or end", component.get("uid"))
        return None
    if end < start:
        return None
    title = " ".join(str(component.get("summary") or "(untitled)").split())
    description = str(component.get("description") or "")
    location = str(component.get("location") or "")
    zoom = extract_zoom_target(location, description)
    uid = str(component.get("uid") or "")
    recurrence = component.get("recurrence-id")
    if recurrence is not None:
        stamp = getattr(recurrence, "dt", recurrence)
        uid = f"{uid}#{stamp}"
    try:
        return Meeting(
            title=title,
            start=start,
            end=end,
            all_day=all_day,
            declined=_declined(component, self_emails),
            description=description,
            location=location,
            zoom=zoom,
            refs=(
                CalendarRef(
                    source="icloud",
                    calendar_id=calendar_id,
                    calendar_name=calendar_name,
                    event_uid=uid,
                ),
            ),
            updated=_updated(component),
        )
    except ValueError:
        return None


def _declined(component, self_emails: set[str]) -> bool:
    """Declined only when an attendee matching the Apple ID has PARTSTAT=DECLINED.

    Other guests declining does not count. If the Apple ID is not among the
    attendees, the event is not treated as declined.
    """

    emails = {email.strip().lower() for email in self_emails if email and email.strip()}
    if not emails:
        return False
    for attendee in _multi(component, "attendee"):
        addresses = set()
        addresses.add(_address(str(attendee)))
        params = getattr(attendee, "params", None)
        if params is not None:
            extra = params.get("EMAIL")
            if extra:
                addresses.add(str(extra).strip().lower())
            partstat = str(params.get("PARTSTAT") or "").upper()
        else:
            partstat = ""
        if addresses & emails and partstat == "DECLINED":
            return True
    return False


def _ical_time(prop, floating_tz: datetime.tzinfo) -> tuple[datetime, bool]:
    value = prop.dt
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value, False
        tzid = None
        params = getattr(prop, "params", None)
        if params is not None:
            tzid = params.get("TZID")
        if tzid:
            try:
                return value.replace(tzinfo=ZoneInfo(str(tzid))), False
            except ZoneInfoNotFoundError:
                log.warning("unknown TZID %s; using the floating timezone", tzid)
        return value.replace(tzinfo=floating_tz), False
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC), True
    raise ValueError(f"unsupported time {value!r}")


def _updated(component) -> datetime | None:
    prop = component.get("last-modified") or component.get("dtstamp")
    if prop is None:
        return None
    value = getattr(prop, "dt", None)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
    return None


def _multi(component, name: str) -> list:
    value = component.get(name)
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    return [value]


def _address(value: str) -> str:
    text = value.strip()
    if text.lower().startswith("mailto:"):
        text = text[7:]
    return text.strip().lower()


def load_events(calendar, start: datetime, end: datetime) -> tuple[list, str | None]:
    """Expand recurrences when the server can. Otherwise return the master events."""

    try:
        return list(calendar.search(start=start, end=end, event=True, expand=True)), None
    except Exception as expanded_error:
        try:
            events = list(calendar.search(start=start, end=end, event=True, expand=False))
        except Exception:
            raise expanded_error
        return events, (
            f"recurrence expansion failed ({expanded_error.__class__.__name__}); "
            "showing master events only"
        )


def _calendar_name(calendar) -> str:
    try:
        name = calendar.get_display_name()
    except Exception:
        name = None
    if isinstance(name, str) and name.strip():
        return name.strip()
    url = str(getattr(calendar, "url", "")).rstrip("/")
    return url.rsplit("/", 1)[-1] or "untitled"


def _dav_client(apple_id: str, app_password: str):
    return caldav.DAVClient(
        url=_CALDAV_URL,
        username=apple_id,
        password=app_password,
        auth_type="basic",
        timeout=30,
        enable_rfc6764=False,
    )


def _classify(exc: Exception, secret: str) -> Exception:
    status = getattr(getattr(exc, "response", None), "status_code", None)
    text = redact(str(exc), secret).lower()
    if status in {401, 403} or "401" in text or "unauthorized" in text or "forbidden" in text:
        return AuthError("icloud", "CalDAV login was rejected", _AUTH_HINT)
    return SourceError("icloud", redact(str(exc), secret)[:300])
