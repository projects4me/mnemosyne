import logging
from typing import Any

import pytest
from fastapi import FastAPI

from app import __main__ as entry
from app.log_setup import configure_logging


def test_configure_logging_sets_the_root_level(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: calls.append(kwargs))

    configure_logging("warning")

    assert calls == [{"level": "WARNING"}]


def test_main_configures_logging_then_serves_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MNEMOSYNE_LOG_LEVEL", "debug")
    monkeypatch.delenv("MNEMOSYNE_HOST", raising=False)
    levels: list[str] = []
    served: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr(entry, "configure_logging", levels.append)
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **kwargs: served.append((app, kwargs)))

    entry.main()

    assert levels == ["debug"]
    assert len(served) == 1
    assert isinstance(served[0][0], FastAPI)
    assert served[0][1] == {"host": "127.0.0.1", "port": 8000, "log_level": "debug"}


def test_main_binds_to_the_configured_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MNEMOSYNE_HOST", "0.0.0.0")
    served: list[dict[str, Any]] = []
    monkeypatch.setattr(entry, "configure_logging", lambda level: None)
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **kwargs: served.append(kwargs))

    entry.main()

    assert served[0]["host"] == "0.0.0.0"
