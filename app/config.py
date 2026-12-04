"""Settings read from the environment (prefix MNEMOSYNE_); never hard-code configuration."""

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error", "critical"]


class Settings(BaseSettings):
    """The service's configuration, read once by the entry point and passed on."""

    model_config = SettingsConfigDict(env_prefix="MNEMOSYNE_", env_file=".env", extra="ignore")

    log_level: LogLevel = "info"
