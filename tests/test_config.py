import pytest
from pydantic import ValidationError

from app.config import Settings


def test_settings_read_the_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MNEMOSYNE_LOG_LEVEL", "debug")

    assert Settings(_env_file=None).log_level == "debug"


def test_settings_default_to_info(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MNEMOSYNE_LOG_LEVEL", raising=False)

    assert Settings(_env_file=None).log_level == "info"


def test_settings_reject_an_unknown_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MNEMOSYNE_LOG_LEVEL", "verbose")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
