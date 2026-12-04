"""Settings read from the environment (prefix MNEMOSYNE_); never hard-code configuration."""

from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error", "critical"]


class Settings(BaseSettings):
    """The service's configuration, read once by the entry point and passed on."""

    model_config = SettingsConfigDict(env_prefix="MNEMOSYNE_", env_file=".env", extra="ignore", populate_by_name=True)

    log_level: LogLevel = "info"
    # SQLAlchemy URL, e.g. postgresql+psycopg://user:password@host:5432/mnemosyne; read from DATABASE_URL.
    # Treat it as a secret: never log it.
    database_url: str | None = Field(
        default=None, validation_alias=AliasChoices("MNEMOSYNE_DATABASE_URL", "DATABASE_URL")
    )
