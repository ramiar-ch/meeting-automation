# Zoom scheduler

Phase 1 reads Google Calendar and iCloud and decides when a meeting would be notified, joined, and left. Milestone 2 runs that decision in a loop. It still does not open Zoom.

## Setup

```bash
uv sync
```

Settings live in `config.yaml`. Secrets go in the macOS Keychain under the service `zoom-scheduler`. If the keychain has no value, the process falls back to `ZOOM_SCHED_<NAME>` (for a future VM).

### Google Calendar

1. In Google Cloud Console, create a project and enable the Google Calendar API.
2. Configure the OAuth consent screen and add your account as a test user.
3. Create an OAuth client of type **Desktop app** and download the JSON.
4. The only scope requested is `https://www.googleapis.com/auth/calendar.readonly`.

```bash
uv run zoom-scheduler auth google --client-secrets ~/Downloads/client_secret_....json
```

A browser opens for consent. The refresh token is stored in the keychain. The JSON file is not copied into this repo.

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

## Dependencies

| Package | Why |
| --- | --- |
| `pyyaml` | `config.yaml` |
| `keyring` | macOS Keychain |
| `google-auth`, `google-auth-oauthlib` | Calendar OAuth, read-only |
| `requests` | Calendar REST calls |
| `caldav` | iCloud CalDAV |
| `icalendar` | Parse the VEVENT payloads CalDAV returns |

The scheduler uses the standard library (`sqlite3`, `logging`, `signal`, `fcntl`). It does not use APScheduler. Nothing here records, transcribes, or drives the Zoom app. Milestone 3 adds a real joiner behind the same loop.

## Tests

```bash
uv run pytest
```
