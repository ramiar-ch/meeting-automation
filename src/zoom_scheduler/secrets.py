"""Secrets in the macOS Keychain, with an environment-variable fallback.

Keychain is preferred. The environment variable is `ZOOM_SCHED_` plus the
secret name in upper case, which is the path a cloud VM will use later.
"""

import os

import keyring

SERVICE = "zoom-scheduler"

GOOGLE_CLIENT_ID = "google_client_id"
GOOGLE_CLIENT_SECRET = "google_client_secret"
GOOGLE_REFRESH_TOKEN = "google_refresh_token"
ICLOUD_APPLE_ID = "icloud_apple_id"
ICLOUD_APP_PASSWORD = "icloud_app_password"

GOOGLE_SECRET_NAMES = (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN)
ICLOUD_SECRET_NAMES = (ICLOUD_APPLE_ID, ICLOUD_APP_PASSWORD)


def env_var(name: str) -> str:
    return "ZOOM_SCHED_" + name.upper()


def get_secret(name: str) -> str | None:
    value = _keyring_get(name)
    if value:
        return value
    env = os.environ.get(env_var(name), "").strip()
    return env or None


def set_secret(name: str, value: str) -> None:
    if not value:
        raise ValueError(f"{name} is empty")
    try:
        keyring.set_password(SERVICE, name, value)
    except Exception as exc:
        raise RuntimeError(
            f"Could not store {name} in the keychain ({exc.__class__.__name__}: {exc}). "
            f"Export {env_var(name)} instead."
        ) from exc


def redact(text: str, *secrets: str | None) -> str:
    redacted = text
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "***")
    return redacted


def _keyring_get(name: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, name)
    except Exception:
        return None
