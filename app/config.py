"""Settings read from the environment (prefix MNEMOSYNE_); never hard-code configuration."""

from datetime import time
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error", "critical"]


class Settings(BaseSettings):
    """The service's configuration, read once by the entry point and passed on."""

    model_config = SettingsConfigDict(env_prefix="MNEMOSYNE_", env_file=".env", extra="ignore", populate_by_name=True)

    log_level: LogLevel = "info"

    # The address the service binds to; the container image sets 0.0.0.0 so the stack's proxy can reach it.
    host: str = "127.0.0.1"

    # The Gaia service client (kind mnemosyne). The secret is never shown by repr() or logged.
    gaia_url: str = ""
    gaia_client_id: str = ""
    gaia_client_secret: SecretStr = SecretStr("")
    gaia_timeout_seconds: float = Field(default=10.0, gt=0)
    # Enrollment (decision D-009): without a fixed client id and secret, Mnemosyne enrolls itself with Gaia and keeps
    # the credential in MNEMOSYNE_DATA_DIR, sealed with the credential keys. The single-use enrollment token (Gaia
    # D-070) skips the admin approval; without it an admin approves the logged user code in Settings > Services.
    gaia_enroll: bool = True
    gaia_enrollment_token: SecretStr | None = None
    gaia_service_name: str = "Mnemosyne"
    gaia_enroll_poll_seconds: float = Field(default=5.0, gt=0)
    gaia_enroll_retry_seconds: float = Field(default=30.0, gt=0)
    # How long an introspected caller is reused (decision D-003); never more than 30 seconds, 0 turns caching off.
    access_cache_seconds: float = Field(default=30.0, ge=0, le=30)

    # SQLAlchemy URL, e.g. postgresql+psycopg://user:password@host:5432/mnemosyne; read from DATABASE_URL.
    # Treat it as a secret: never log it.
    database_url: str | None = Field(
        default=None, validation_alias=AliasChoices("MNEMOSYNE_DATABASE_URL", "DATABASE_URL")
    )
    # Repository credential keys (decision D-004): `<key id>:<base64 32-byte key>` entries, comma separated. Keep
    # retired keys listed until `python -m app.cli credentials rotate` has re-encrypted everything sealed with them.
    credential_keys: SecretStr | None = None
    # The key id new credentials are sealed with; must be one of credential_keys.
    credential_key_id: str | None = None

    # Where Mnemosyne keeps its bare repository mirrors and the git askpass helper.
    data_dir: Path = Path("data")
    # How long one git command (a fetch, a diff) may run before it is stopped.
    git_timeout_seconds: float = Field(default=300.0, gt=0)

    # The scheduler inside the service (off unless the Gaia, database and credential settings are all present):
    # seconds between registry syncs and polls, and the UTC time of day of the nightly incremental build.
    poll_seconds: float = Field(default=300.0, gt=0)
    build_at: time = time(2, 0)
    # How far back, in seconds, each read of Gaia's changed records starts before its cursor, so rows saved in the
    # same second as the cursor are not missed (decision D-010); rows read twice are told apart by content hash.
    gaia_poll_overlap_seconds: int = Field(default=2, ge=0)

    # The share of a repository's subjects that must follow a convention before it is emitted (decision D-008).
    convention_min_support: float = Field(default=0.5, gt=0, le=1)

    # How old an index may get before answers say `index_old` (decision D-007); exactly this old is still fresh.
    stale_after_hours: float = Field(default=36.0, gt=0)

    # Per repository, the path globs that replace a parser's Gaia defaults, as JSON:
    # {"<repository id>": {"sql-ddl": ["db/**/*.sql"]}}. Parser names: gaia-model-metadata, sql-ddl, decision_records.
    parser_globs: dict[str, dict[str, list[str]]] = Field(default_factory=dict)

    # Search chunks: the most characters one chunk holds, and the embedding model (fastembed; the vectors are 768
    # dimensions, so a model of another size needs a migration). `embedder` off keeps keyword search only.
    chunk_max_chars: int = Field(default=1200, gt=0)
    embedder: Literal["fastembed", "off"] = "off"
    embedding_model: str = "nomic-ai/nomic-embed-text-v1.5"
    embedding_batch_size: int = Field(default=32, gt=0)
    # The most hits one GET /search may ask for (the contract's maximum is 50).
    search_max_limit: int = Field(default=50, gt=0)

    # The longest draft POST /validate accepts, in characters; a longer one is answered with 413.
    max_draft_chars: int = Field(default=100_000, gt=0)

    # The longest `suggested` or `kept` text POST /learn accepts, in characters; a longer one is answered with 413.
    max_learn_chars: int = Field(default=20_000, gt=0)

    # How many distinct suggestions of a project must make a substitution before it is a candidate rule (D-014).
    learn_min_support: int = Field(default=3, gt=0)

    # The most candidate rules one GET /facts answer lists, highest support first (D-014).
    max_candidate_rules: int = Field(default=20, gt=0)

    # The browser origins the REST routes answer cross-origin (D-016): comma-separated, exact, no wildcards; empty
    # turns CORS off.
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip().rstrip("/") for item in value.split(",") if item.strip()]
        return value

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_origins(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("CORS origins are exact: a wildcard is not allowed")
        return value
