"""Redaction of known secrets from log records: a registry of secrets and the logging filter that applies it."""

import logging
import threading

from app.security.secret import MASK, Secret


class SecretRedactor:
    """Remembers the secrets the process has handled and masks them in any text."""

    def __init__(self) -> None:
        self._values: set[str] = set()
        self._lock = threading.Lock()

    def remember(self, secret: Secret) -> None:
        with self._lock:
            self._values.add(secret.reveal())

    def redact(self, text: str) -> str:
        with self._lock:
            # Longest first, so a secret that contains another is masked whole.
            values = sorted(self._values, key=len, reverse=True)
        for value in values:
            text = text.replace(value, MASK)
        return text


class RedactingFilter(logging.Filter):
    """Masks known secrets in a record's message, exception text and stack before any handler formats it."""

    def __init__(self, redactor: SecretRedactor) -> None:
        super().__init__()
        self._redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._redactor.redact(record.getMessage())
        record.args = None
        if record.exc_info:
            record.exc_text = self._redactor.redact(logging.Formatter().formatException(record.exc_info))
            # The formatter would render the traceback again from exc_info; the redacted exc_text replaces it.
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = self._redactor.redact(record.exc_text)
        if record.stack_info:
            record.stack_info = self._redactor.redact(record.stack_info)
        return True
