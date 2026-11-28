"""Command line. Milestone 1 implements `upcoming` and `auth`."""

import argparse
import getpass
import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from google_auth_oauthlib.flow import InstalledAppFlow

from zoom_scheduler.calendar_sources.collect import fetch_meetings
from zoom_scheduler.calendar_sources.google import GOOGLE_SCOPE
from zoom_scheduler.config import find_config, load_settings
from zoom_scheduler.errors import ConfigError
from zoom_scheduler.policy import plan_meetings, visible_plans
from zoom_scheduler.render import render_json, render_text
from zoom_scheduler.secrets import (
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GOOGLE_REFRESH_TOKEN,
    ICLOUD_APPLE_ID,
    ICLOUD_APP_PASSWORD,
    set_secret,
)


def main(argv: list[str] | None = None) -> None:
    sys.exit(run(argv))


def run(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, help="config.yaml. Default: ./config.yaml")

    parser = argparse.ArgumentParser(
        prog="zoom-scheduler",
        description="Read Zoom meetings from Google Calendar and iCloud. Joining is not built yet.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    upcoming = commands.add_parser("upcoming", parents=[common], help="Show meetings and planned join/leave times")
    upcoming.add_argument("--days", type=int, help="How many days ahead. Default: lookahead_days")
    upcoming.add_argument("--json", action="store_true", help="Print JSON")
    upcoming.add_argument("--show-passcodes", action="store_true", help="Print Zoom passcodes")
    upcoming.set_defaults(func=cmd_upcoming)

    auth = commands.add_parser("auth", help="Store calendar credentials in the macOS Keychain")
    auth_commands = auth.add_subparsers(dest="provider", required=True)

    google = auth_commands.add_parser("google", help="OAuth for Google Calendar, read-only")
    google.add_argument("--client-secrets", required=True, type=Path, help="Desktop OAuth client JSON")
    google.set_defaults(func=cmd_auth_google)

    icloud = auth_commands.add_parser("icloud", help="Apple ID and an app-specific password for CalDAV")
    icloud.add_argument("--apple-id", help="Apple ID email. Prompted when omitted")
    icloud.set_defaults(func=cmd_auth_icloud)

    for name, milestone in (
        ("run", "milestone 2, the dry-run scheduler"),
        ("dry-run", "milestone 2, the dry-run scheduler"),
        ("status", "milestone 2"),
        ("skip", "milestone 2"),
        ("test-join", "milestone 3, the Zoom client"),
    ):
        command = commands.add_parser(name, help=f"Not built yet ({milestone})")
        if name == "skip":
            command.add_argument("meeting", help="Meeting to skip")
        if name == "test-join":
            command.add_argument("url", help="Zoom URL to join")
        command.set_defaults(func=lambda _args, milestone=milestone: _not_yet(milestone))
    return parser


def cmd_upcoming(args: argparse.Namespace) -> int:
    settings = load_settings(find_config(args.config))
    if args.days is not None and args.days < 1:
        raise ConfigError("--days must be >= 1")
    now = datetime.now().astimezone()
    days = settings.lookahead_days if args.days is None else args.days
    horizon = now + timedelta(days=days)
    zone = _zone(settings.timezone)
    report = fetch_meetings(settings, now - timedelta(minutes=1), horizon)
    plans = visible_plans(
        plan_meetings(list(report.meetings), settings.policy(), now),
        now,
        horizon,
    )
    if args.json:
        print(
            render_json(
                plans,
                report,
                zone=zone,
                now=now,
                reveal_passcodes=args.show_passcodes,
                overlap_strategy=settings.overlap_strategy,
            )
        )
    else:
        print(
            render_text(
                plans,
                report,
                zone=zone,
                now=now,
                horizon=horizon,
                overlap_strategy=settings.overlap_strategy,
                reveal_passcodes=args.show_passcodes,
            )
        )
    failures = [source for source in report.sources if not source.ok]
    if failures and len(failures) == len(report.sources):
        return 2
    if failures:
        return 1
    return 0


def cmd_auth_google(args: argparse.Namespace) -> int:
    path: Path = args.client_secrets
    if not path.is_file():
        print(f"Client secrets file not found: {path}", file=sys.stderr)
        return 2
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"Could not parse {path}: {exc}", file=sys.stderr)
        return 2
    block = data.get("installed") or data.get("web") if isinstance(data, dict) else None
    if not isinstance(block, dict) or "client_id" not in block or "client_secret" not in block:
        print("Expected a Google OAuth client JSON (desktop or web) with client_id and client_secret.", file=sys.stderr)
        return 2
    flow = InstalledAppFlow.from_client_config(data, [GOOGLE_SCOPE])
    credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent", open_browser=True)
    if not credentials.refresh_token:
        print("Google did not return a refresh token.", file=sys.stderr)
        print("Remove this app at https://myaccount.google.com/permissions and run the command again.", file=sys.stderr)
        return 2
    client_id = credentials.client_id or block["client_id"]
    client_secret = credentials.client_secret or block["client_secret"]
    try:
        set_secret(GOOGLE_CLIENT_ID, client_id)
        set_secret(GOOGLE_CLIENT_SECRET, client_secret)
        set_secret(GOOGLE_REFRESH_TOKEN, credentials.refresh_token)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2
    print("Stored Google Calendar credentials in the macOS Keychain (service: zoom-scheduler).")
    print("Scope: calendar.readonly. The client JSON is not saved.")
    return 0


def cmd_auth_icloud(args: argparse.Namespace) -> int:
    print("Create an app-specific password at https://account.apple.com")
    print("Sign-In and Security → App-Specific Passwords.")
    apple_id = (args.apple_id or input("Apple ID: ")).strip()
    password = getpass.getpass("App-specific password: ").strip()
    if not apple_id or not password:
        print("Both an Apple ID and an app-specific password are required.", file=sys.stderr)
        return 2
    try:
        set_secret(ICLOUD_APPLE_ID, apple_id)
        set_secret(ICLOUD_APP_PASSWORD, password)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2
    print("Stored iCloud CalDAV credentials in the macOS Keychain (service: zoom-scheduler).")
    return 0


def _not_yet(milestone: str) -> int:
    print(f"Not built yet. This lands in {milestone}.", file=sys.stderr)
    return 2


def _zone(name: str | None):
    if not name:
        return datetime.now().astimezone().tzinfo
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"unknown timezone {name}") from exc
