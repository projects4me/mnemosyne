"""Process-wide logging configuration, kept apart from building the application."""

import logging

from app.config import LogLevel
from app.security.redaction import RedactingFilter, SecretRedactor


def configure_logging(level: LogLevel, redactor: SecretRedactor | None = None) -> None:
    """Sets the root logger's level; with a redactor, every root handler masks the secrets it knows."""
    logging.basicConfig(level=level.upper())
    # httpx logs every request URL at INFO; the enrollment poll token travels in a query string (D-009).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if redactor is None:
        return
    redacting_filter = RedactingFilter(redactor)
    for handler in logging.getLogger().handlers:
        # Replace the filter of an earlier call instead of stacking another one.
        for earlier in [f for f in handler.filters if isinstance(f, RedactingFilter)]:
            handler.removeFilter(earlier)
        handler.addFilter(redacting_filter)
