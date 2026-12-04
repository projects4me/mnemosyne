"""Process-wide logging configuration, kept apart from building the application."""

import logging

from app.config import LogLevel


def configure_logging(level: LogLevel) -> None:
    """Sets the root logger's level for the running process."""
    logging.basicConfig(level=level.upper())
