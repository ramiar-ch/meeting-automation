"""Failures the CLI can explain without a traceback."""


class ZoomSchedulerError(Exception):
    """Base for expected failures."""


class ConfigError(ZoomSchedulerError):
    """config.yaml is missing or invalid."""


class AuthError(ZoomSchedulerError):
    """Credentials are missing or no longer accepted."""

    def __init__(self, source: str, message: str, hint: str) -> None:
        self.source = source
        self.message = message
        self.hint = hint
        super().__init__(f"{source}: {message}")


class SourceError(ZoomSchedulerError):
    """A calendar source failed after authentication."""

    def __init__(self, source: str, message: str) -> None:
        self.source = source
        self.message = message
        super().__init__(f"{source}: {message}")
