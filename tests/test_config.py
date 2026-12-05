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


def test_database_url_is_read_from_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MNEMOSYNE_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a/b")

    assert Settings(_env_file=None).database_url == "postgresql+psycopg://a/b"


def test_database_url_defaults_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MNEMOSYNE_DATABASE_URL", raising=False)

    assert Settings(_env_file=None).database_url is None


def test_convention_min_support_defaults_to_half_and_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MNEMOSYNE_CONVENTION_MIN_SUPPORT", raising=False)
    assert Settings(_env_file=None).convention_min_support == 0.5
    monkeypatch.setenv("MNEMOSYNE_CONVENTION_MIN_SUPPORT", "0.8")
    assert Settings(_env_file=None).convention_min_support == 0.8


@pytest.mark.parametrize("value", ["0", "1.5"])
def test_convention_min_support_must_be_a_share(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("MNEMOSYNE_CONVENTION_MIN_SUPPORT", value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_host_defaults_to_localhost_and_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MNEMOSYNE_HOST", raising=False)
    assert Settings(_env_file=None).host == "127.0.0.1"

    monkeypatch.setenv("MNEMOSYNE_HOST", "0.0.0.0")
    assert Settings(_env_file=None).host == "0.0.0.0"
