"""One Postgres transaction with every store the scheduled jobs use, and the per-repository advisory lock."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, text

from app.repositories.activity_store import ActivityStore
from app.repositories.chunk_store import ChunkStore
from app.repositories.claim_store import ClaimStore
from app.repositories.credential_store import CredentialStore
from app.repositories.fact_store import FactStore
from app.repositories.journal_store import JournalStore
from app.repositories.registry_store import RegistryStore
from app.repositories.source_store import SourceStore
from app.security.redaction import SecretRedactor
from app.security.secret_box import SecretBox

# The first key of the two-key advisory lock: separates Mnemosyne's repository locks from other users of the database.
LOCK_NAMESPACE = 0x4D4E454D  # "MNEM"


@dataclass(frozen=True)
class SqlWork:
    """The stores of one transaction; the transaction ends, releasing its locks, when `begin()` is left."""

    connection: Connection
    registry: RegistryStore
    credentials: CredentialStore
    journal: JournalStore
    facts: FactStore
    activity_source: ActivityStore
    sources: SourceStore
    claims: ClaimStore
    chunks: ChunkStore

    def savepoint(self) -> AbstractContextManager[object]:
        return self.connection.begin_nested()

    def try_lock(self, repository_id: str) -> bool:
        """Takes the repository's build lock for this transaction without waiting; False if another holds it."""
        locked = self.connection.execute(
            text("SELECT pg_try_advisory_xact_lock(:namespace, hashtext(:repository_id))"),
            {"namespace": LOCK_NAMESPACE, "repository_id": repository_id},
        ).scalar_one()
        return bool(locked)


class SqlUnitOfWork:
    """Opens transactions on the engine; commits when the block ends normally, rolls back when it raises."""

    def __init__(self, engine: Engine, box: SecretBox, redactor: SecretRedactor) -> None:
        self._engine = engine
        self._box = box
        self._redactor = redactor

    @contextmanager
    def begin(self) -> Iterator[SqlWork]:
        with self._engine.begin() as connection:
            yield SqlWork(
                connection,
                RegistryStore(connection),
                CredentialStore(connection, self._box, self._redactor),
                JournalStore(connection),
                FactStore(connection),
                ActivityStore(connection),
                SourceStore(connection),
                ClaimStore(connection),
                ChunkStore(connection),
            )
