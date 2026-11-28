# Zoom scheduler

Phase 1 reads Google Calendar and iCloud and prints when a later daemon would notify, join, and leave. It does not join Zoom, schedule jobs, or touch sleep.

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

Passcodes are hidden unless you pass `--show-passcodes`. A meeting that is on both calendars is shown once, matched on Zoom meeting id and start time.

`run`, `dry-run`, `status`, `skip`, and `test-join` are reserved and not built yet.

## Dependencies

| Package | Why |
| --- | --- |
| `pyyaml` | `config.yaml` |
| `keyring` | macOS Keychain |
| `google-auth`, `google-auth-oauthlib` | Calendar OAuth, read-only |
| `requests` | Calendar REST calls |
| `caldav` | iCloud CalDAV |
| `icalendar` | Parse the VEVENT payloads CalDAV returns |

APScheduler and its SQLite job store arrive with the scheduler. Nothing here records, transcribes, or drives the Zoom app.

## Tests

```bash
uv run pytest
```
