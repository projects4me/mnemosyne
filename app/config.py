"""Settings read from the environment (prefix MNEMOSYNE_); never hard-code configuration."""

from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error", "critical"]


class Settings(BaseSettings):
    """The service's configuration, read once by the entry point and passed on."""

    model_config = SettingsConfigDict(env_prefix="MNEMOSYNE_", env_file=".env", extra="ignore")

    log_level: LogLevel = "info"

    # The Gaia service client (kind mnemosyne). The secret is never shown by repr() or logged.
    gaia_url: str = ""
    gaia_client_id: str = ""
    gaia_client_secret: SecretStr = SecretStr("")
    gaia_timeout_seconds: float = Field(default=10.0, gt=0)
