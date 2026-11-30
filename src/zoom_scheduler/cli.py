"""Command line."""

import argparse
import getpass
import json
import logging
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError

from zoom_scheduler.audit import configure_logging, log_decision
from zoom_scheduler.calendar_sources.collect import fetch_meetings
from zoom_scheduler.calendar_sources.google import GOOGLE_SCOPE
from zoom_scheduler.config import find_config, load_settings, resolve_timezone
from zoom_scheduler.daemon import Daemon
from zoom_scheduler.errors import ConfigError
from zoom_scheduler.joiners.dry_run import DryRunJoiner
from zoom_scheduler.matching import match_plans, match_skips
from zoom_scheduler.notifier.mac import MacNotifier
from zoom_scheduler.notifier.null import NullNotifier
from zoom_scheduler.occurrence import occurrence_key, utc_iso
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
from zoom_scheduler.state import Skip, State, daemon_running, read_skip_keys
from zoom_scheduler.status_view import format_status, status_json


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
    except OSError as exc:
        print(f"Could not open the scheduler state: {exc}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, help="config.yaml. Default: ./config.yaml")

    parser = argparse.ArgumentParser(
        prog="zoom-scheduler",
        description="Notify, join, and leave Zoom meetings from your calendars. Milestone 2 does not open Zoom.",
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

    for name, help_text, warn in (
        ("dry-run", "Run the scheduler and log joins without opening Zoom", False),
        ("run", "Run the scheduler. Milestone 2 still only logs joins", True),
    ):
        command = commands.add_parser(name, parents=[common], help=help_text)
        command.add_argument("--once", action="store_true", help="Poll, tick once, print the plan, then exit")
        command.add_argument("--debug", action="store_true", help="Log passcodes")
        command.set_defaults(func=cmd_run, warn_real_join=warn)

    status = commands.add_parser("status", parents=[common], help="Show the daemon, the plan, skips, and conflicts")
    status.add_argument("--json", action="store_true", help="Print JSON")
    status.set_defaults(func=cmd_status)

    skip = commands.add_parser("skip", parents=[common], help="Don't join one occurrence")
    skip.add_argument("meeting", help="Occurrence key, meeting id and start, or a title")
    skip.set_defaults(func=cmd_skip)

    unskip = commands.add_parser("unskip", parents=[common], help="Join an occurrence that was skipped")
    unskip.add_argument("meeting", help="Occurrence key, meeting id and start, or a title")
    unskip.set_defaults(func=cmd_unskip)

    test_join = commands.add_parser("test-join", help="Not built yet (milestone 3, the Zoom client)")
    test_join.add_argument("url", help="Zoom URL to join")
    test_join.set_defaults(func=lambda _args: _not_yet("milestone 3, the Zoom client"))
    return parser


def cmd_upcoming(args: argparse.Namespace) -> int:
    settings = load_settings(find_config(args.config))
    if args.days is not None and args.days < 1:
        raise ConfigError("--days must be >= 1")
    now = datetime.now().astimezone()
    days = settings.lookahead_days if args.days is None else args.days
    horizon = now + timedelta(days=days)
    zone = resolve_timezone(settings.timezone)
    report = fetch_meetings(settings, now - timedelta(minutes=1), horizon)
    plans = visible_plans(
        plan_meetings(list(report.meetings), settings.policy(), now),
        now,
        horizon,
    )
    skipped = read_skip_keys(settings.state_path)
    if args.json:
        print(
            render_json(
                plans,
                report,
                zone=zone,
                now=now,
                reveal_passcodes=args.show_passcodes,
                overlap_strategy=settings.overlap_strategy,
                skipped_keys=skipped,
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
                skipped_keys=skipped,
            )
        )
    failures = [source for source in report.sources if not source.ok]
    if failures and len(failures) == len(report.sources):
        return 2
    if failures:
        return 1
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings(find_config(args.config))
    configure_logging(settings.log_path, foreground=True, debug=bool(args.debug))
    if args.warn_real_join:
        logging.getLogger("zoom_scheduler").warning(
            "joining not enabled until Milestone 3; using the dry-run joiner"
        )
    notifier = MacNotifier() if settings.notifications_enabled else NullNotifier()
    daemon = Daemon(
        settings,
        joiner=DryRunJoiner(debug=bool(args.debug)),
        notifier=notifier,
        state=State(settings.state_path),
        once=bool(args.once),
        debug=bool(args.debug),
        fetch=fetch_meetings,
    )
    return daemon.serve()


def cmd_status(args: argparse.Namespace) -> int:
    settings = load_settings(find_config(args.config))
    now = datetime.now().astimezone()
    zone = resolve_timezone(settings.timezone)
    running = daemon_running(settings.state_path)
    payload = None
    skips: list[Skip] = []
    path = Path(settings.state_path).expanduser()
    if path.is_file():
        state = State(path)
        try:
            payload = state.read_snapshot()
            skips = state.skips()
        finally:
            state.close()
    if args.json:
        print(status_json(payload, running=running, skips=skips))
    else:
        print(format_status(payload, running=running, skips=skips, zone=zone, now=now))
    return 0


def cmd_skip(args: argparse.Namespace) -> int:
    return _change_skip(args, remove=False)


def cmd_unskip(args: argparse.Namespace) -> int:
    return _change_skip(args, remove=True)


def skip_record(plan, now: datetime) -> Skip:
    """The skip row stored for one occurrence. The title is not part of the key."""

    leave_at = plan.leave_at or plan.meeting.end
    return Skip(
        occurrence_key=occurrence_key(plan.meeting),
        title=plan.meeting.title,
        start_utc=utc_iso(plan.meeting.start),
        leave_at_utc=utc_iso(leave_at),
        created_at=utc_iso(now),
    )


def _change_skip(args: argparse.Namespace, *, remove: bool) -> int:
    settings = load_settings(find_config(args.config))
    configure_logging(settings.log_path, foreground=True, debug=False)
    now = datetime.now().astimezone()
    state = State(settings.state_path)
    try:
        if remove:
            matches = match_skips(args.meeting, state.skips())
            if not matches:
                print(f"No skipped meeting matches {args.meeting!r}.", file=sys.stderr)
                return 1
            if len(matches) > 1:
                print("Ambiguous query. Candidates:")
                for skip in matches:
                    print(f"  {skip.occurrence_key}  {skip.title}")
                return 1
            chosen = matches[0]
            state.remove_skip(chosen.occurrence_key)
            state.clear_attendance(chosen.occurrence_key)
            log_decision(f"UNSKIP key={chosen.occurrence_key}")
            print(f"Restored {chosen.title} ({chosen.occurrence_key})")
            return 0
        plans = _plans_for_skip(settings, now)
        matches = match_plans(args.meeting, plans)
        if not matches:
            print(f"No meeting matches {args.meeting!r}.", file=sys.stderr)
            return 1
        if len(matches) > 1:
            print("Ambiguous query. Candidates:")
            for plan in matches:
                print(f"  {occurrence_key(plan.meeting)}  {plan.meeting.title}")
            return 1
        plan = matches[0]
        record = skip_record(plan, now)
        key = record.occurrence_key
        if key in state.skip_keys():
            print(f"Already skipped {plan.meeting.title} ({key})")
            return 0
        state.add_skip(record)
        log_decision(f"SKIP_USER key={key}")
        print(f"Skipped {plan.meeting.title} ({key})")
        return 0
    finally:
        state.close()


def _plans_for_skip(settings, now: datetime):
    horizon = now + timedelta(days=7)
    report = fetch_meetings(settings, now - timedelta(hours=1), horizon)
    return visible_plans(
        plan_meetings(list(report.meetings), settings.policy(), now),
        now,
        horizon,
    )


@dataclass(frozen=True)
class CommandResult:
    """Exit code and the exact lines a command prints."""

    code: int
    stdout: str = ""
    stderr: str = ""


ICLOUD_SETUP_LINES = (
    "Create an app-specific password at https://account.apple.com",
    "Sign-In and Security → App-Specific Passwords.",
)


def _print_result(result: CommandResult) -> int:
    if result.stdout:
        sys.stdout.write(result.stdout if result.stdout.endswith("\n") else result.stdout + "\n")
    if result.stderr:
        sys.stderr.write(result.stderr if result.stderr.endswith("\n") else result.stderr + "\n")
    return result.code


def auth_google(client_secrets: Path, *, timeout_seconds: int | None = None) -> CommandResult:
    """Store Google Calendar credentials. The CLI passes no timeout."""

    path = Path(client_secrets)
    if not path.is_file():
        return CommandResult(2, stderr=f"Client secrets file not found: {path}\n")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return CommandResult(2, stderr=f"Could not parse {path}: {exc}\n")
    block = data.get("installed") or data.get("web") if isinstance(data, dict) else None
    if not isinstance(block, dict) or "client_id" not in block or "client_secret" not in block:
        return CommandResult(
            2,
            stderr="Expected a Google OAuth client JSON (desktop or web) with client_id and client_secret.\n",
        )
    flow = InstalledAppFlow.from_client_config(data, [GOOGLE_SCOPE])
    try:
        credentials = flow.run_local_server(
            port=0,
            access_type="offline",
            prompt="consent",
            open_browser=True,
            timeout_seconds=timeout_seconds,
        )
    except WSGITimeoutError as exc:
        return CommandResult(2, stderr=f"{exc}\n")
    if not credentials.refresh_token:
        return CommandResult(
            2,
            stderr=(
                "Google did not return a refresh token.\n"
                "Remove this app at https://myaccount.google.com/permissions and run the command again.\n"
            ),
        )
    client_id = credentials.client_id or block["client_id"]
    client_secret = credentials.client_secret or block["client_secret"]
    try:
        set_secret(GOOGLE_CLIENT_ID, client_id)
        set_secret(GOOGLE_CLIENT_SECRET, client_secret)
        set_secret(GOOGLE_REFRESH_TOKEN, credentials.refresh_token)
    except RuntimeError as exc:
        return CommandResult(2, stderr=f"{exc}\n")
    return CommandResult(
        0,
        stdout=(
            "Stored Google Calendar credentials in the macOS Keychain (service: zoom-scheduler).\n"
            "Scope: calendar.readonly. The client JSON is not saved.\n"
        ),
    )


def auth_icloud(apple_id: str, password: str) -> CommandResult:
    """Store an Apple ID and app-specific password. Callers collect the values."""

    apple_id = apple_id.strip()
    password = password.strip()
    if not apple_id or not password:
        return CommandResult(2, stderr="Both an Apple ID and an app-specific password are required.\n")
    try:
        set_secret(ICLOUD_APPLE_ID, apple_id)
        set_secret(ICLOUD_APP_PASSWORD, password)
    except RuntimeError as exc:
        return CommandResult(2, stderr=f"{exc}\n")
    return CommandResult(
        0,
        stdout="Stored iCloud CalDAV credentials in the macOS Keychain (service: zoom-scheduler).\n",
    )


def cmd_auth_google(args: argparse.Namespace) -> int:
    return _print_result(auth_google(args.client_secrets))


def cmd_auth_icloud(args: argparse.Namespace) -> int:
    for line in ICLOUD_SETUP_LINES:
        print(line)
    apple_id = (args.apple_id or input("Apple ID: ")).strip()
    password = getpass.getpass("App-specific password: ").strip()
    return _print_result(auth_icloud(apple_id, password))


def _not_yet(milestone: str) -> int:
    print(f"Not built yet. This lands in {milestone}.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    main()
