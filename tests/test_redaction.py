import io
import logging
from collections.abc import Iterator

import pytest

from app.log_setup import configure_logging
from app.security.redaction import RedactingFilter, SecretRedactor
from app.security.secret import Secret


@pytest.fixture
def captured() -> Iterator[tuple[logging.Logger, io.StringIO, SecretRedactor]]:
    redactor = SecretRedactor()
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    handler.addFilter(RedactingFilter(redactor))
    logger = logging.getLogger("tests.redaction")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    yield logger, stream, redactor
    logger.removeHandler(handler)


def test_redact_masks_every_known_secret() -> None:
    redactor = SecretRedactor()
    redactor.remember(Secret("abc"))
    redactor.remember(Secret("abcdef"))

    assert redactor.redact("x abcdef y abc z") == "x *** y *** z"


def test_messages_and_arguments_are_redacted(captured: tuple[logging.Logger, io.StringIO, SecretRedactor]) -> None:
    logger, stream, redactor = captured
    redactor.remember(Secret("s3cr3t-token"))

    for level in (logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR, logging.CRITICAL):
        logger.log(level, "token %s in message s3cr3t-token", "s3cr3t-token")

    output = stream.getvalue()
    assert "s3cr3t-token" not in output
    assert output.count("token *** in message ***") == 5


def test_exception_text_and_stack_are_redacted(captured: tuple[logging.Logger, io.StringIO, SecretRedactor]) -> None:
    logger, stream, redactor = captured
    redactor.remember(Secret("s3cr3t-token"))

    try:
        raise RuntimeError("failed with s3cr3t-token")
    except RuntimeError:
        logger.exception("boom", stack_info=True)

    output = stream.getvalue()
    assert "RuntimeError: failed with ***" in output
    assert "s3cr3t-token" not in output


def test_a_preformatted_exception_text_is_redacted() -> None:
    redactor = SecretRedactor()
    redactor.remember(Secret("s3cr3t-token"))
    record = logging.LogRecord("x", logging.ERROR, __file__, 1, "msg", None, None)
    record.exc_text = "Traceback: s3cr3t-token"

    assert RedactingFilter(redactor).filter(record) is True
    assert record.exc_text == "Traceback: ***"


def test_configure_logging_installs_the_filter_on_root_handlers() -> None:
    root = logging.getLogger()
    handler = logging.StreamHandler(io.StringIO())
    root.addHandler(handler)
    try:
        configure_logging("info", SecretRedactor())

        assert any(isinstance(item, RedactingFilter) for item in handler.filters)
    finally:
        root.removeHandler(handler)


def test_configure_logging_twice_keeps_one_filter_per_handler() -> None:
    root = logging.getLogger()
    handler = logging.StreamHandler(io.StringIO())
    root.addHandler(handler)
    try:
        configure_logging("info", SecretRedactor())
        configure_logging("info", SecretRedactor())

        assert sum(isinstance(item, RedactingFilter) for item in handler.filters) == 1
    finally:
        root.removeHandler(handler)
