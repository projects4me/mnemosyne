"""Gaia model metadata as v1 facts: `table`, `has_field`, `has_relation`, `type`, `field_role`, `relation_type`
and `target` (docs/contract.md), mapped from the models `gaia_model_reader` reads.

Behaviours, the view flag and the ACL group have no v1 predicate: they stay on `ModelMetadata` for the miner.
"""

from app.domain.facts import Evidence, Fact, JsonValue, Kind
from app.parsers.base import Diagnostic, Parser, ParseResult, SourceFile
from app.parsers.gaia_model_reader import FieldMetadata, Lines, ModelMetadata, RelationshipMetadata, read_models


class ModelFacts:
    """Turns one model's metadata into its v1 facts, with evidence in one source file."""

    def __init__(self, source: SourceFile) -> None:
        self.source = source

    def _evidence(self, lines: Lines) -> tuple[Evidence, ...]:
        return (Evidence(self.source.repository, self.source.commit, self.source.path, lines.start, lines.end),)

    def _fact(self, subject: str, predicate: str, value: JsonValue, kind: Kind, lines: Lines) -> Fact:
        return Fact(subject, predicate, value, kind, self._evidence(lines))

    def facts(self, model: ModelMetadata) -> list[Fact]:
        subject = f"{Kind.MODEL.value}:{model.name}"
        facts = []
        if model.table_name is not None and model.table_lines is not None:
            facts.append(self._fact(subject, "table", {"table": model.table_name}, Kind.MODEL, model.table_lines))
        for field in model.fields:
            facts.extend(self._field_facts(subject, model.name, field))
        for relation in model.relationships:
            facts.extend(self._relation_facts(subject, model.name, relation))
        return facts

    def _field_facts(self, model_subject: str, model: str, field: FieldMetadata) -> list[Fact]:
        subject = f"{Kind.FIELD.value}:{model}.{field.name}"
        summary: dict[str, JsonValue] = {"field": field.name, "type": field.type}
        if field.role is not None:
            summary["role"] = field.role.value
        facts = [
            self._fact(model_subject, "has_field", summary, Kind.MODEL, field.lines),
            self._fact(subject, "type", {"type": field.type}, Kind.FIELD, field.lines),
        ]
        if field.role is not None:
            facts.append(self._fact(subject, "field_role", {"role": field.role.value}, Kind.FIELD, field.lines))
        return facts

    def _relation_facts(self, model_subject: str, model: str, relation: RelationshipMetadata) -> list[Fact]:
        subject = f"{Kind.RELATION.value}:{model}.{relation.name}"
        summary: dict[str, JsonValue] = {"relation": relation.name, "type": relation.type, "target": relation.target}
        return [
            self._fact(model_subject, "has_relation", summary, Kind.MODEL, relation.lines),
            self._fact(subject, "relation_type", {"type": relation.type}, Kind.RELATION, relation.lines),
            self._fact(subject, "target", {"model": relation.target}, Kind.RELATION, relation.lines),
        ]


class GaiaModelMetadataParser(Parser):
    @property
    def name(self) -> str:
        return "gaia-model-metadata"

    @property
    def path_globs(self) -> tuple[str, ...]:
        return ("app/metadata/model/*.php",)

    def parse(self, source: SourceFile) -> ParseResult:
        reading = read_models(source.text)
        to_facts = ModelFacts(source)
        facts = [fact for model in reading.models for fact in to_facts.facts(model)]
        diagnostics = tuple(Diagnostic(source.path, line, message) for line, message in reading.diagnostics)
        return ParseResult(facts=tuple(facts), diagnostics=diagnostics)
