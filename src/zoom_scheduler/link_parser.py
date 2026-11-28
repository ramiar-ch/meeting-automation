"""Extract a Zoom meeting id and passcode from URLs in calendar text.

Personal links (`/my/name`) and registration links have no meeting id.
Callers open those as https URLs.
"""

import html
import re
from dataclasses import replace
from urllib.parse import unquote, urlencode, urlparse, urlunparse

from zoom_scheduler.models import ZoomKind, ZoomTarget

_URL_RE = re.compile(
    r"(?:https?://|zoommtg://|zoomus://)[^\s<>\"']+",
    re.IGNORECASE,
)
_MEETING_ID = re.compile(r"\d{9,12}")
_ZOOM_HOST = re.compile(
    r"^(?:[a-z0-9-]+\.)*(?:zoom\.us|zoom\.com|zoom\.com\.cn|zoomgov\.com)$",
    re.IGNORECASE,
)
_PASSCODE_TEXT = re.compile(
    r"(?i)\bpasscode\s*[:=]\s*([A-Za-z0-9]{3,16})\b",
)
_TRAILING = ".,);:]>'\"*"
_KIND_RANK: dict[ZoomKind, int] = {
    "meeting": 0,
    "webinar": 1,
    "start": 2,
    "personal": 3,
    "link": 4,
}


def extract_zoom_target(
    *texts: str | None,
    plain_passcode: str | None = None,
) -> ZoomTarget | None:
    """Pick the best Zoom link from calendar fields.

    A `/j/` link wins over a personal link in the same invite. A `pwd`
    query value wins over a typed passcode. `plain_passcode` (for example
    Google's conferenceData passcode) is used only when the URL has none.
    """

    links: list[ZoomTarget] = []
    typed: list[str] = []
    for text in texts:
        if not text:
            continue
        unescaped = html.unescape(text)
        links.extend(extract_zoom_links(unescaped))
        match = _PASSCODE_TEXT.search(unescaped)
        if match:
            typed.append(match.group(1))
    target = choose_zoom_target(links)
    if target is None or target.passcode or not target.meeting_id:
        return target
    fallback = plain_passcode or (typed[0] if typed else None)
    if not fallback:
        return target
    return replace(target, passcode=fallback)


def extract_zoom_links(text: str) -> list[ZoomTarget]:
    if not text:
        return []
    found: list[ZoomTarget] = []
    for match in _URL_RE.finditer(text):
        target = parse_zoom_url(match.group(0))
        if target is not None:
            found.append(target)
    return found


def parse_zoom_url(url: str) -> ZoomTarget | None:
    """Parse one Zoom URL. Returns None when the URL is not a join link."""

    cleaned = _clean_url(html.unescape(url.strip()))
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme in {"zoommtg", "zoomus"}:
        return _from_app_scheme(parsed)
    if scheme in {"http", "https"}:
        return _from_https(parsed)
    return None


def display_url(url: str, *, reveal: bool = False) -> str:
    """Drop `pwd` and `passcode` from a URL unless the caller asked to see them."""

    if reveal or not url:
        return url
    parsed = urlparse(url)
    if not parsed.query:
        return url
    kept: list[str] = []
    for part in parsed.query.split("&"):
        key, separator, _value = part.partition("=")
        if separator and unquote(key) in {"pwd", "passcode"}:
            continue
        if part:
            kept.append(part)
    return urlunparse(parsed._replace(query="&".join(kept)))


def choose_zoom_target(links: list[ZoomTarget]) -> ZoomTarget | None:
    """Prefer a joinable meeting id, then a link that already has a passcode."""

    if not links:
        return None
    return min(
        links,
        key=lambda link: (
            _KIND_RANK[link.kind],
            0 if link.passcode else 1,
            0 if link.meeting_id else 1,
        ),
    )


def _from_https(parsed) -> ZoomTarget | None:
    host = (parsed.hostname or "").lower()
    if not _is_zoom_host(host):
        return None
    parts = [unquote(part) for part in parsed.path.split("/") if part]
    passcode = _query_value(parsed.query, "pwd") or _query_value(parsed.query, "passcode")
    canonical = urlunparse(("https", host, parsed.path, "", parsed.query, ""))

    if len(parts) >= 2 and parts[0] in {"j", "w", "s"}:
        kind: ZoomKind = {"j": "meeting", "w": "webinar", "s": "start"}[parts[0]]
        meeting_id = parts[1] if _MEETING_ID.fullmatch(parts[1]) else None
        if meeting_id is None:
            return ZoomTarget(canonical, None, passcode, "link")
        return ZoomTarget(canonical, meeting_id, passcode, kind)

    if len(parts) >= 2 and parts[0] == "my" and parts[1]:
        return ZoomTarget(canonical, None, passcode, "personal")

    if len(parts) >= 3 and parts[0] == "wc" and parts[1] == "join":
        meeting_id = parts[2] if _MEETING_ID.fullmatch(parts[2]) else None
        if meeting_id is None:
            return ZoomTarget(canonical, None, passcode, "link")
        return ZoomTarget(canonical, meeting_id, passcode, "meeting")

    confno = _query_value(parsed.query, "confno")
    if confno and _MEETING_ID.fullmatch(confno):
        return ZoomTarget(_https_join(host, confno, passcode), confno, passcode, "meeting")

    if parts and parts[0] in {"meeting", "webinar", "join"}:
        return ZoomTarget(canonical, None, passcode, "link")
    return None


def _from_app_scheme(parsed) -> ZoomTarget | None:
    meeting_id = _query_value(parsed.query, "confno")
    if not meeting_id or not _MEETING_ID.fullmatch(meeting_id):
        return None
    host = (parsed.hostname or "zoom.us").lower()
    if not _is_zoom_host(host):
        host = "zoom.us"
    passcode = _query_value(parsed.query, "pwd") or _query_value(parsed.query, "passcode")
    action = (_query_value(parsed.query, "action") or "").lower()
    kind: ZoomKind = "start" if action == "start" or parsed.path.lower().rstrip("/").endswith("/start") else "meeting"
    return ZoomTarget(_https_join(host, meeting_id, passcode), meeting_id, passcode, kind)


def _https_join(host: str, meeting_id: str, passcode: str | None) -> str:
    query = urlencode({"pwd": passcode}) if passcode else ""
    return urlunparse(("https", host, f"/j/{meeting_id}", "", query, ""))


def _query_value(query: str, name: str) -> str | None:
    """Read one query value. `+` is kept, because Zoom passcodes are not form data."""

    for part in query.split("&"):
        if not part:
            continue
        key, separator, value = part.partition("=")
        if separator and unquote(key) == name:
            decoded = unquote(value).strip()
            if decoded:
                return decoded
    return None


def _is_zoom_host(host: str) -> bool:
    return bool(_ZOOM_HOST.fullmatch(host))


def _clean_url(url: str) -> str:
    while url and url[-1] in _TRAILING:
        url = url[:-1]
    return url
