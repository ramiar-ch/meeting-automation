"""Read-only Google Calendar client.

OAuth scope is calendar.readonly. Credentials come from the secrets file or env.
Zoom links are read from conferenceData, then location, then description.
"""

import logging
from datetime import UTC, date, datetime
from typing import Callable
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from zoom_scheduler.calendar_sources.base import SourceBatch, include_calendar
from zoom_scheduler.config import Settings
from zoom_scheduler.errors import AuthError, SourceError
from zoom_scheduler.link_parser import extract_zoom_target
from zoom_scheduler.models import CalendarRef, Meeting, ZoomTarget
from zoom_scheduler.secrets import (
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GOOGLE_REFRESH_TOKEN,
    get_secret,
    redact,
)

log = logging.getLogger(__name__)

GOOGLE_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
_API = "https://www.googleapis.com/calendar/v3"
_AUTH_HINT = (
    "Create a desktop OAuth client with the Google Calendar API enabled "
    "(read-only scope) and run:\n"
    "  uv run zoom-scheduler auth google --client-secrets /path/to/client_secret.json"
)
_EVENT_FIELDS = (
    "items(id,status,summary,description,location,start,end,attendees(self,responseStatus),"
    "conferenceData,updated,eventType),nextPageToken"
)
_CALENDAR_FIELDS = "items(id,summary,selected,accessRole),nextPageToken"


def load_google_credentials() -> Credentials:
    client_id = get_secret(GOOGLE_CLIENT_ID)
    client_secret = get_secret(GOOGLE_CLIENT_SECRET)
    refresh_token = get_secret(GOOGLE_REFRESH_TOKEN)
    missing = [
        name
        for name, value in (
            (GOOGLE_CLIENT_ID, client_id),
            (GOOGLE_CLIENT_SECRET, client_secret),
            (GOOGLE_REFRESH_TOKEN, refresh_token),
        )
        if not value
    ]
    if missing:
        raise AuthError("google", "not authenticated", _AUTH_HINT)
    credentials = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=[GOOGLE_SCOPE],
    )
    try:
        credentials.refresh(Request())
    except Exception as exc:
        detail = redact(str(exc), client_id, client_secret, refresh_token)[:300]
        raise AuthError("google", f"token refresh failed ({detail})", _AUTH_HINT) from exc
    if not credentials.token:
        raise AuthError("google", "token refresh returned no access token", _AUTH_HINT)
    return credentials


class GoogleCalendarSource:
    name = "google"

    def __init__(
        self,
        access_token: str,
        *,
        mode: str,
        calendar_ids: tuple[str, ...],
        exclude_patterns: tuple[str, ...],
        session: requests.Session | None = None,
    ) -> None:
        self._token = access_token
        self._mode = mode
        self._calendar_ids = calendar_ids
        self._exclude_patterns = exclude_patterns
        self._session = session or requests.Session()

    @classmethod
    def from_settings(cls, settings: Settings) -> "GoogleCalendarSource":
        credentials = load_google_credentials()
        return cls(
            credentials.token,
            mode=settings.google_mode,
            calendar_ids=settings.google_calendar_ids,
            exclude_patterns=settings.exclude_calendar_name_patterns,
        )

    def fetch(self, start: datetime, end: datetime) -> SourceBatch:
        warnings: list[str] = []
        calendars = self._calendars(warnings)
        meetings: list[Meeting] = []
        for calendar in calendars:
            calendar_id = calendar["id"]
            calendar_name = calendar.get("summary") or calendar_id
            try:
                events = list(self._events(calendar_id, start, end))
            except SourceError as exc:
                warnings.append(f"{calendar_name}: {exc.message}")
                continue
            for event in events:
                meeting = parse_google_event(
                    event,
                    calendar_id=calendar_id,
                    calendar_name=calendar_name,
                )
                if meeting is not None:
                    meetings.append(meeting)
        names = tuple(calendar.get("summary") or calendar["id"] for calendar in calendars)
        return SourceBatch("google", names, tuple(meetings), tuple(warnings))

    def _calendars(self, warnings: list[str]) -> list[dict]:
        if self._mode == "ids":
            if not self._calendar_ids:
                raise SourceError("google", "google.mode is ids but calendar_ids is empty")
            found = []
            for calendar_id in self._calendar_ids:
                payload = self._get(f"{_API}/calendars/{quote(calendar_id, safe='')}")
                found.append({"id": payload.get("id", calendar_id), "summary": payload.get("summary") or calendar_id})
            return found

        selected = []
        for item in iter_pages(lambda token: self._get(f"{_API}/users/me/calendarList", _page_params(token, _CALENDAR_FIELDS))):
            if not item.get("selected"):
                continue
            if item.get("accessRole") == "freeBusyReader":
                continue
            name = item.get("summary") or item.get("id") or ""
            if not include_calendar(name, (), self._exclude_patterns):
                log.debug("skipping google calendar %s", name)
                continue
            selected.append(item)
        if not selected:
            warnings.append("no selected calendars left after filters; falling back to primary")
            selected = [{"id": "primary", "summary": "primary"}]
        return selected

    def _events(self, calendar_id: str, start: datetime, end: datetime):
        url = f"{_API}/calendars/{quote(calendar_id, safe='')}/events"

        def fetch(token: str | None) -> dict:
            params = _page_params(token, _EVENT_FIELDS)
            params.update(
                {
                    "singleEvents": "true",
                    "orderBy": "startTime",
                    "showDeleted": "false",
                    "maxResults": "250",
                    "timeMin": _rfc3339(start),
                    "timeMax": _rfc3339(end),
                }
            )
            return self._get(url, params)

        yield from iter_pages(fetch)

    def _get(self, url: str, params: dict | None = None) -> dict:
        try:
            response = self._session.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=30,
            )
        except requests.RequestException as exc:
            raise SourceError("google", redact(str(exc), self._token)) from exc
        if response.status_code == 401:
            raise AuthError("google", "access token was rejected", _AUTH_HINT)
        if response.status_code >= 400:
            message = _error_message(response)
            if response.status_code == 403:
                raise AuthError("google", message, _AUTH_HINT)
            raise SourceError("google", f"HTTP {response.status_code}: {message}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SourceError("google", "response was not JSON") from exc
        if not isinstance(payload, dict):
            raise SourceError("google", "response was not a JSON object")
        return payload


def iter_pages(fetch: Callable[[str | None], dict]):
    """Yield items across Google's nextPageToken pages."""

    seen: set[str] = set()
    token: str | None = None
    while True:
        page = fetch(token)
        yield from page.get("items") or []
        token = page.get("nextPageToken")
        if not token:
            return
        if token in seen:
            raise SourceError("google", "pagination token repeated")
        seen.add(token)


def parse_google_event(event: dict, *, calendar_id: str, calendar_name: str) -> Meeting | None:
    """Turn one Calendar API event into a Meeting. Cancelled events are dropped."""

    if event.get("status") == "cancelled":
        return None
    start_raw = event.get("start") or {}
    end_raw = event.get("end") or {}
    if "dateTime" not in start_raw and "date" not in start_raw:
        return None
    try:
        start, all_day = _google_time(start_raw)
        if "dateTime" in end_raw or "date" in end_raw:
            end, end_all_day = _google_time(end_raw)
            all_day = all_day and end_all_day
        else:
            end = start
    except ValueError:
        log.warning("skipping google event %s: bad start or end", event.get("id"))
        return None
    if end < start:
        return None
    title = " ".join(str(event.get("summary") or "(untitled)").split())
    description = str(event.get("description") or "")
    location = str(event.get("location") or "")
    plain_passcode = _conference_passcode(event)
    zoom = extract_zoom_target(
        *(_conference_uris(event)),
        location,
        description,
        plain_passcode=plain_passcode,
    )
    if zoom is None:
        zoom = _zoom_from_meeting_code(event, plain_passcode)
    updated = _parse_updated(event.get("updated"))
    try:
        return Meeting(
            title=title,
            start=start,
            end=end,
            all_day=all_day,
            declined=_google_declined(event),
            description=description,
            location=location,
            zoom=zoom,
            refs=(
                CalendarRef(
                    source="google",
                    calendar_id=calendar_id,
                    calendar_name=calendar_name,
                    event_uid=str(event.get("id") or ""),
                ),
            ),
            updated=updated,
        )
    except ValueError:
        return None


def _google_declined(event: dict) -> bool:
    for attendee in event.get("attendees") or []:
        if attendee.get("self") and attendee.get("responseStatus") == "declined":
            return True
    return False


def _google_time(value: dict) -> tuple[datetime, bool]:
    if "dateTime" in value:
        text = str(value["dateTime"])
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            zone = value.get("timeZone")
            if not zone:
                raise ValueError("naive dateTime without timeZone")
            parsed = parsed.replace(tzinfo=ZoneInfo(str(zone)))
        return parsed, False
    day = date.fromisoformat(str(value["date"]))
    return datetime(day.year, day.month, day.day, tzinfo=UTC), True


def _conference_uris(event: dict) -> list[str]:
    uris = []
    for entry in (event.get("conferenceData") or {}).get("entryPoints") or []:
        uri = entry.get("uri")
        if uri:
            uris.append(str(uri))
    return uris


def _conference_passcode(event: dict) -> str | None:
    for entry in (event.get("conferenceData") or {}).get("entryPoints") or []:
        passcode = entry.get("passcode")
        if passcode:
            return str(passcode)
    return None


def _zoom_from_meeting_code(event: dict, plain_passcode: str | None):
    conference = event.get("conferenceData") or {}
    solution = ((conference.get("conferenceSolution") or {}).get("name") or "").lower()
    if "zoom" not in solution:
        return None
    for entry in conference.get("entryPoints") or []:
        code = entry.get("meetingCode")
        if not code:
            continue
        digits = "".join(character for character in str(code) if character.isdigit())
        if 9 <= len(digits) <= 12:
            return ZoomTarget(
                url=f"https://zoom.us/j/{digits}",
                meeting_id=digits,
                passcode=plain_passcode,
                kind="meeting",
            )
    return None


def _parse_updated(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _rfc3339(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("aware datetime required")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _page_params(token: str | None, fields: str) -> dict:
    params = {"fields": fields}
    if token:
        params["pageToken"] = token
    return params


def _error_message(response: requests.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return (response.text or "request failed")[:200]
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])[:300]
        if isinstance(error, str):
            return error[:300]
    return "request failed"
