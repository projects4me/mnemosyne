"""Settings read from the environment (prefix MNEMOSYNE_); never hard-code configuration."""

from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error", "critical"]


class Settings(BaseSettings):
    """The service's configuration, read once by the entry point and passed on."""

    model_config = SettingsConfigDict(env_prefix="MNEMOSYNE_", env_file=".env", extra="ignore", populate_by_name=True)

    log_level: LogLevel = "info"

    # The Gaia service client (kind mnemosyne). The secret is never shown by repr() or logged.
    gaia_url: str = ""
    gaia_client_id: str = ""
    gaia_client_secret: SecretStr = SecretStr("")
    gaia_timeout_seconds: float = Field(default=10.0, gt=0)

    # SQLAlchemy URL, e.g. postgresql+psycopg://user:password@host:5432/mnemosyne; read from DATABASE_URL.
    # Treat it as a secret: never log it.
    database_url: str | None = Field(
        default=None, validation_alias=AliasChoices("MNEMOSYNE_DATABASE_URL", "DATABASE_URL")
    )
