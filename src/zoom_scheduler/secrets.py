"""Calendar credentials in a secrets file or environment variables.

Values are never written to ``config.yaml``. The default file is
``~/.config/zoom-scheduler/secrets.yaml`` (mode 0600). Override the path with
``ZOOM_SCHED_SECRETS``. Each secret may also be set as ``ZOOM_SCHED_<NAME>`` in
upper case; the environment overrides the file.
"""

import os
from pathlib import Path

import yaml

GOOGLE_CLIENT_ID = "google_client_id"
GOOGLE_CLIENT_SECRET = "google_client_secret"
GOOGLE_REFRESH_TOKEN = "google_refresh_token"
ICLOUD_APPLE_ID = "icloud_apple_id"
ICLOUD_APP_PASSWORD = "icloud_app_password"

GOOGLE_SECRET_NAMES = (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN)
ICLOUD_SECRET_NAMES = (ICLOUD_APPLE_ID, ICLOUD_APP_PASSWORD)

_ALL_NAMES = frozenset(
    {
        GOOGLE_CLIENT_ID,
        GOOGLE_CLIENT_SECRET,
        GOOGLE_REFRESH_TOKEN,
        ICLOUD_APPLE_ID,
        ICLOUD_APP_PASSWORD,
    }
)

_FILE_HEADER = (
    "# Calendar credentials for zoom-scheduler.\n"
    "# Do not commit this file. Mode 0600.\n"
)


def secrets_path() -> Path:
    override = os.environ.get("ZOOM_SCHED_SECRETS", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "zoom-scheduler" / "secrets.yaml"


def env_var(name: str) -> str:
    return "ZOOM_SCHED_" + name.upper()


def get_secret(name: str) -> str | None:
    if name not in _ALL_NAMES:
        return None
    env = os.environ.get(env_var(name), "").strip()
    if env:
        return env
    return _read_file().get(name) or None


def set_secret(name: str, value: str) -> None:
    if name not in _ALL_NAMES:
        raise ValueError(f"unknown secret name {name}")
    if not value:
        raise ValueError(f"{name} is empty")
    path = secrets_path()
    data = _read_file()
    data[name] = value
    try:
        _write_file(path, data)
    except OSError as exc:
        raise RuntimeError(
            f"Could not store {name} in {path} ({exc.__class__.__name__}: {exc}). "
            f"Export {env_var(name)} instead."
        ) from exc


def redact(text: str, *secrets: str | None) -> str:
    redacted = text
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "***")
    return redacted


def _read_file() -> dict[str, str]:
    path = secrets_path()
    if not path.is_file():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        key: value.strip()
        for key, value in raw.items()
        if isinstance(key, str)
        and key in _ALL_NAMES
        and isinstance(value, str)
        and value.strip()
    }


def _write_file(path: Path, data: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    ordered = {name: data[name] for name in sorted(data) if name in _ALL_NAMES and data[name]}
    body = _FILE_HEADER + yaml.safe_dump(ordered, sort_keys=False, allow_unicode=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(body, encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)
    try:
        path.chmod(0o600)
    except OSError:
        pass