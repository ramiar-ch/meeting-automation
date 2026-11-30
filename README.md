# Zoom scheduler

Phase 1 reads Google Calendar and iCloud and decides when a meeting would be notified, joined, and left. Milestone 2 runs that decision in a loop. It still does not open Zoom.

## Setup

```bash
uv sync
```

Settings live in `config.yaml`. Calendar credentials live in `~/.config/zoom-scheduler/secrets.yaml` (mode `0600`) or as environment variables `ZOOM_SCHED_<NAME>`. The environment overrides the file. Override the file path with `ZOOM_SCHED_SECRETS`.

### Google Calendar

1. In Google Cloud Console, create a project and enable the Google Calendar API.
2. Configure the OAuth consent screen and add your account as a test user.
3. Create an OAuth client of type **Desktop app** and download the JSON.
4. The only scope requested is `https://www.googleapis.com/auth/calendar.readonly`.

```bash
uv run zoom-scheduler auth google --client-secrets ~/Downloads/client_secret_....json
```

A browser opens for consent. The refresh token is stored in the secrets file. The JSON file is not copied into this repo.

### iCloud

Create an app-specific password at <https://account.apple.com> (Sign-In and Security → App-Specific Passwords), then:

```bash
uv run zoom-scheduler auth icloud
```

CalDAV uses `https://caldav.icloud.com/`.

## Usage

```bash
uv run zoom-scheduler upcoming
uv run zoom-scheduler upcoming --days 2
uv run zoom-scheduler upcoming --json
uv run zoom-scheduler upcoming --show-passcodes
```

Passcodes are hidden unless you pass `--show-passcodes`. A meeting that is on both calendars is shown once, matched on Zoom meeting id and start time. A meeting you have skipped is marked `user-skipped`.

`upcoming` still only lists the policy. The daemon is what applies `overlap_strategy`.

## Milestone 2: dry-run daemon

The daemon polls your calendars and, on each tick, derives what is due. It does not store jobs. A small SQLite ledger remembers what already happened, so a restart or a wake does not join twice. Joins and leaves are logged only. The Zoom app is not touched.

```bash
uv run zoom-scheduler dry-run          # stay in the foreground
uv run zoom-scheduler dry-run --once   # poll, tick once, print the plan
uv run zoom-scheduler run              # same loop; joining is still dry-run until Milestone 3
uv run zoom-scheduler status
uv run zoom-scheduler status --json
uv run zoom-scheduler skip "Seminar"
uv run zoom-scheduler unskip "Seminar"
```

`run` prints a warning: real joining arrives in Milestone 3, which adds a joiner and nothing else in the loop.

Logs: `~/Library/Logs/zoom-scheduler/scheduler.log` (5 MB × 5 files). The path is `log_path`.

State: `~/Library/Application Support/zoom-scheduler/state.db`. The path is `state_path`. It holds the action ledger, skips, and the snapshot `status` reads. A second daemon exits if `state.db.lock` is already held.

Notifications are macOS notifications through `osascript`. They may show up under **Script Editor**, which has to be allowed in System Settings → Notifications. They are sent for an upcoming join, an overlap, and a total calendar outage. Passcodes and `pwd=` links are never included. Set `notifications_enabled: false` to turn them off.

`overlap_strategy` is `finish_current` (stay until the current meeting ends, then join the next one that is still open) or `switch_on_start` (leave when the next meeting's join time arrives).

Ctrl-C finishes the current tick, writes the snapshot, and exits.

## Window

The desktop window does the same things as the commands above: it shows what the scheduler will do, skips and restores a meeting, edits `config.yaml`, connects the calendars, and starts or stops the scheduler. It does not open Zoom. While `joiner` is `dry_run`, Home says it is in practice mode.

PySide6 is optional so a normal install stays small. The pin is `PySide6>=6.12.0` because 6.12 is the current 6.x release: it follows the Mac's light and dark appearance, and the wheel is a universal2 abi3 build that runs on this project's Python.

```bash
uv run --extra gui zoom-scheduler-gui
uv run --extra gui zoom-scheduler-gui --config /path/to/config.yaml
```

Double-click `scripts/Open Zoom Scheduler.command` in Finder. It changes into this repo and runs the same command. The config path is the repo `config.yaml` when you launch it from here, because that file is in the working directory. The path is shown at the top of Settings. Passcodes stay hidden unless you turn on Reveal for that window. Reveal is not saved.

Saving Settings rewrites that file. Comments are not kept. The previous file is copied to `config.yaml.bak` first.

A scheduler this window starts stops when the window closes, after a confirmation. One started in a terminal is left alone.

Check the window by hand:

1. With no scheduler and no snapshot, Home says the calendars have not been checked, and Start is available.
2. Start runs one practice-mode scheduler. Starting again does not run a second one.
3. Stop ends that process. Home says Not running, and the last snapshot is still readable.
4. A scheduler started in a terminal shows as already running. The window does not stop it.
5. Closing the window while it owns a scheduler asks first, then stops it.
6. A config both calendars turned off shows the reason instead of a running scheduler.
7. Schedule matches `upcoming` for the same number of days, grouped by day, with notify, join, and leave times.
8. Declined, all-day, and `#nojoin` meetings are visible and marked as not joined. A meeting with no Zoom link is absent.
9. The same Zoom meeting on both calendars is one row, with both calendar names.
10. Skip stores the occurrence and says Skipped by you. Restore removes it and clears that occurrence's join and leave rows.
11. Passcodes and `pwd` values stay hidden until Reveal, and they are absent from the log of a scheduler the window starts.
12. Settings rejects a bad timezone, a bad regular expression, an unknown overlap choice, and a non-boolean, and a failed save leaves the file unchanged.
13. Saving while a scheduler is running says that scheduler is still on the old settings.
14. Google and iCloud setup writes the secrets file and never shows the values.
15. Refresh and Google sign-in leave the window responsive.

## Dependencies

| Package | Why |
| --- | --- |
| `pyyaml` | `config.yaml` |
| `google-auth`, `google-auth-oauthlib` | Calendar OAuth, read-only |
| `requests` | Calendar REST calls |
| `caldav` | iCloud CalDAV |
| `icalendar` | Parse the VEVENT payloads CalDAV returns |
| `PySide6` (extra `gui`) | The desktop window. Not installed by `uv sync` alone |

The scheduler uses the standard library (`sqlite3`, `logging`, `signal`, `fcntl`). It does not use APScheduler. Nothing here records, transcribes, or drives the Zoom app. Milestone 3 adds a real joiner behind the same loop.

## Tests

```bash
uv run pytest
```
