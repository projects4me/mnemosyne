"""The candidate_rules table (migration 0008): a project's rules, replaced as a whole when they are recomputed."""

from collections.abc import Collection
from typing import Any

from sqlalchemy import Column, Connection, DateTime, Integer, MetaData, Table, Text, delete, func, insert, select
from sqlalchemy.dialects.postgresql import JSONB

from app.domain.candidate_rule import CandidateRule, RuleExample

_metadata = MetaData()
candidate_rules = Table(
    "candidate_rules",
    _metadata,
    Column("project_id", Text, nullable=False),
    Column("from_token", Text, nullable=False),
    Column("to_token", Text, nullable=False),
    Column("support", Integer, nullable=False),
    Column("contradictions", Integer, nullable=False),
    Column("examples", JSONB, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


class CandidateRuleStore:
    """Writes candidate rules on a connection the caller owns the transaction of."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def replace(self, project_id: str, rules: list[CandidateRule]) -> None:
        """Makes `rules` the project's only candidate rules."""
        self._connection.execute(delete(candidate_rules).where(candidate_rules.c.project_id == project_id))
        rows = [_row(rule) for rule in rules if rule.project_id == project_id]
        if rows:
            self._connection.execute(insert(candidate_rules), rows)

    def for_projects(self, project_ids: Collection[str], limit: int) -> list[CandidateRule]:
        """The rules of `project_ids`, highest support first, fewest contradictions first, at most `limit`."""
        if not project_ids or limit <= 0:
            return []
        rows = self._connection.execute(
            select(candidate_rules)
            .where(candidate_rules.c.project_id.in_(sorted(set(project_ids))))
            .order_by(
                candidate_rules.c.support.desc(),
                candidate_rules.c.contradictions,
                candidate_rules.c.project_id,
                candidate_rules.c.from_token,
                candidate_rules.c.to_token,
            )
            .limit(limit)
        )
        return [_rule(row) for row in rows]


def _rule(row: Any) -> CandidateRule:
    examples = tuple(
        RuleExample(item["suggestionId"], item["docId"], item["suggested"], item["kept"]) for item in row.examples
    )
    return CandidateRule(
        row.project_id, row.from_token, row.to_token, row.support, row.contradictions, examples, row.updated_at
    )


def _row(rule: CandidateRule) -> dict[str, Any]:
    return {
        "project_id": rule.project_id,
        "from_token": rule.source,
        "to_token": rule.target,
        "support": rule.support,
        "contradictions": rule.contradictions,
        "examples": [_example(example) for example in rule.examples],
    }


def _example(example: RuleExample) -> dict[str, str]:
    return {
        "suggestionId": example.suggestion_id,
        "docId": example.doc_id,
        "suggested": example.suggested,
        "kept": example.kept,
    }
