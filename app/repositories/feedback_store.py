"""The feedback table (migration 0007): one row per suggestion id in a project, written once."""

from typing import Any

from sqlalchemy import Boolean, Column, Connection, DateTime, Engine, MetaData, Row, Table, Text, func, select
from sqlalchemy.dialects.postgresql import insert

from app.domain.feedback import Feedback, Mode, Outcome

_metadata = MetaData()
feedback = Table(
    "feedback",
    _metadata,
    Column("suggestion_id", Text, nullable=False),
    Column("project_id", Text, nullable=False),
    Column("doc_id", Text, nullable=False),
    Column("mode", Text, nullable=False),
    Column("outcome", Text, nullable=False),
    Column("grounded", Boolean, nullable=False),
    Column("suggested", Text, nullable=False),
    Column("kept", Text, nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("caller_sub", Text, nullable=True),
)


class FeedbackStore:
    """Stores feedback on a connection the caller owns the transaction of."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def add(self, item: Feedback, caller_sub: str | None) -> Feedback | None:
        """Stores `item`; when its suggestion id is already stored, returns the stored one and changes nothing."""
        inserted = self._connection.execute(
            insert(feedback)
            .values(
                suggestion_id=item.suggestion_id,
                project_id=item.project_id,
                doc_id=item.doc_id,
                mode=item.mode.value,
                outcome=item.outcome.value,
                grounded=item.grounded,
                suggested=item.suggested,
                kept=item.kept,
                caller_sub=caller_sub,
            )
            .on_conflict_do_nothing(index_elements=["project_id", "suggestion_id"])
            .returning(feedback.c.suggestion_id)
        ).first()
        if inserted is not None:
            return None
        row = self._connection.execute(
            select(feedback).where(
                feedback.c.project_id == item.project_id, feedback.c.suggestion_id == item.suggestion_id
            )
        ).one()
        return _feedback(row)

    def list_project(self, project_id: str) -> list[Feedback]:
        """Every outcome stored for the project, by suggestion id."""
        result = self._connection.execute(
            select(feedback).where(feedback.c.project_id == project_id).order_by(feedback.c.suggestion_id)
        )
        return [_feedback(row) for row in result]


def _feedback(row: Row[Any]) -> Feedback:
    return Feedback(
        row.suggestion_id,
        row.project_id,
        row.doc_id,
        Mode(row.mode),
        Outcome(row.outcome),
        row.grounded,
        row.suggested,
        row.kept,
    )


class SqlFeedbackWriter:
    """Stores feedback in its own transaction on the engine."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, item: Feedback, caller_sub: str | None) -> Feedback | None:
        with self._engine.begin() as connection:
            return FeedbackStore(connection).add(item, caller_sub)
