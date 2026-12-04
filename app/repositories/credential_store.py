"""The repository credential store: encrypted secrets per Gaia Repository id in `repository_credentials`.

The store works on a connection the caller opened and owns the transaction of (unit of work), so one command's
writes commit or roll back together.
"""

import logging
from typing import Protocol

from sqlalchemy import Column, Connection, DateTime, LargeBinary, MetaData, Table, Text, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.security.secret import Secret
from app.security.secret_box import SealedSecret, SecretBox

logger = logging.getLogger(__name__)

metadata = MetaData()

repository_credentials = Table(
    "repository_credentials",
    metadata,
    Column("repository_id", Text, primary_key=True),
    Column("key_id", Text, nullable=False),
    Column("nonce", LargeBinary, nullable=False),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("rotated_at", DateTime(timezone=True), nullable=True),
)


class SecretSink(Protocol):
    """Told about every secret the store handles, so log redaction can mask it."""

    def remember(self, secret: Secret) -> None: ...


class CredentialStore:
    """Sets, gets, deletes and re-keys repository credentials; plaintext never reaches the database."""

    def __init__(self, connection: Connection, box: SecretBox, sink: SecretSink) -> None:
        self._connection = connection
        self._box = box
        self._sink = sink

    def set(self, repository_id: str, secret: Secret) -> None:
        """Stores `secret` for the repository, replacing any earlier one."""
        require_repository_id(repository_id)
        self._sink.remember(secret)
        sealed = self._box.seal(repository_id, secret)
        values = {"key_id": sealed.key_id, "nonce": sealed.nonce, "ciphertext": sealed.ciphertext}
        statement = insert(repository_credentials).values(repository_id=repository_id, **values)
        statement = statement.on_conflict_do_update(
            index_elements=[repository_credentials.c.repository_id],
            set_={**values, "created_at": func.now(), "rotated_at": None},
        )
        self._connection.execute(statement)
        logger.info("Stored the credential for repository %s with key id %s", repository_id, sealed.key_id)

    def get(self, repository_id: str) -> Secret | None:
        """The repository's secret, or None when none is stored."""
        require_repository_id(repository_id)
        row = self._connection.execute(
            select(
                repository_credentials.c.key_id, repository_credentials.c.nonce, repository_credentials.c.ciphertext
            ).where(repository_credentials.c.repository_id == repository_id)
        ).one_or_none()
        if row is None:
            return None
        secret = self._box.open(repository_id, SealedSecret(row.key_id, bytes(row.nonce), bytes(row.ciphertext)))
        self._sink.remember(secret)
        return secret

    def delete(self, repository_id: str) -> bool:
        """Removes the repository's secret; False when there was none."""
        require_repository_id(repository_id)
        result = self._connection.execute(
            delete(repository_credentials).where(repository_credentials.c.repository_id == repository_id)
        )
        deleted = result.rowcount > 0
        logger.info("Deleted the credential for repository %s: %s", repository_id, deleted)
        return deleted

    def rotate(self) -> int:
        """Re-encrypts every secret sealed with an older key under the current key; returns how many."""
        rows = self._connection.execute(
            select(
                repository_credentials.c.repository_id,
                repository_credentials.c.key_id,
                repository_credentials.c.nonce,
                repository_credentials.c.ciphertext,
            )
            .where(repository_credentials.c.key_id != self._box.current_key_id)
            .with_for_update()
        ).all()
        for row in rows:
            old = SealedSecret(row.key_id, bytes(row.nonce), bytes(row.ciphertext))
            secret = self._box.open(row.repository_id, old)
            self._sink.remember(secret)
            new = self._box.seal(row.repository_id, secret)
            self._connection.execute(
                update(repository_credentials)
                .where(repository_credentials.c.repository_id == row.repository_id)
                .values(key_id=new.key_id, nonce=new.nonce, ciphertext=new.ciphertext, rotated_at=func.now())
            )
            logger.info("Re-encrypted the credential for repository %s with key id %s", row.repository_id, new.key_id)
        return len(rows)


def require_repository_id(repository_id: str) -> None:
    """Raises ValueError for an empty id or one with surrounding whitespace (it would never match a Gaia id)."""
    if not repository_id.strip():
        raise ValueError("A repository id is required")
    if repository_id != repository_id.strip():
        raise ValueError(f"The repository id {repository_id!r} has leading or trailing whitespace")
