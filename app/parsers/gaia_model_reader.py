"""Gaia model metadata (`app/metadata/model/*.php`) read from its PHP literals into `ModelMetadata`.

Each file declares `$models['<Model>'] = array(...)`. The reader turns that structure into `ModelMetadata` (table,
view flag, fields, behaviours, relationships, ACL group, each with its line range) and notes every unexpected shape.
"""

from dataclasses import dataclass

from app.domain.conventions import FieldRole
from app.parsers.php_array import PhpArray, PhpEntry, PhpScalar, PhpValue, parse_php

MODELS_VARIABLE = "models"

# Gaia's role fields (D-008): the field name gives the role.
ROLE_FIELDS: dict[str, FieldRole] = {
    "deleted": FieldRole.SOFT_DELETE,
    "dateCreated": FieldRole.CREATION_TIME,
    "createdUser": FieldRole.CREATOR,
    "dateModified": FieldRole.MODIFICATION_TIME,
    "modifiedUser": FieldRole.MODIFIER,
}

REPLACEMENT_CHARACTER = "�"


@dataclass(frozen=True)
class Lines:
    """A 1-based inclusive line range in the source file."""

    start: int
    end: int


@dataclass(frozen=True)
class FieldMetadata:
    name: str
    type: str | None
    length: str | int | None
    null: bool | None
    role: FieldRole | None
    lines: Lines


@dataclass(frozen=True)
class RelationshipMetadata:
    name: str
    type: str
    related_model: str | None
    lines: Lines

    @property
    def target(self) -> str | None:
        """The model name after the last `\\` of `relatedModel`."""
        return None if self.related_model is None else self.related_model.rsplit("\\", 1)[-1]


@dataclass(frozen=True)
class ModelMetadata:
    name: str
    table_name: str | None
    table_lines: Lines | None
    is_view: bool
    fields: tuple[FieldMetadata, ...]
    behaviours: tuple[str, ...]
    relationships: tuple[RelationshipMetadata, ...]
    acl_group: bool | None
    lines: Lines
    # From `$models[...]` to the end of `fields` (the whole declaration when there is no `fields`): what shows
    # that the model lacks a field.
    declaration: Lines


@dataclass(frozen=True)
class ModelReading:
    models: tuple[ModelMetadata, ...]
    diagnostics: tuple[tuple[int | None, str], ...]


def _lines(item: PhpEntry | PhpValue) -> Lines:
    return Lines(item.line_start, item.line_end)


def _scalar(value: PhpValue | None) -> str | int | float | bool | None:
    return value.value if isinstance(value, PhpScalar) else None


def _string(value: PhpValue | None) -> str | None:
    found = _scalar(value)
    return found if isinstance(found, str) else None


def _bool(value: PhpValue | None) -> bool | None:
    found = _scalar(value)
    return found if isinstance(found, bool) else None


class _ModelReader:
    """Reads one `$models['X']` array into `ModelMetadata`, noting what does not have the expected shape."""

    def __init__(self, name: str, body: PhpArray, notes: list[tuple[int | None, str]]) -> None:
        self.name = name
        self.body = body
        self.notes = notes

    def _note(self, line: int, message: str) -> None:
        self.notes.append((line, f"model {self.name}: {message}"))

    def _duplicate(self, what: str, first: Lines, last: PhpEntry) -> None:
        self._note(last.line_start, f"{what} is declared again (first on line {first.start}); the last one is kept")

    def read(self, lines: Lines) -> ModelMetadata:
        table = self.body.entry("tableName")
        table_name = None if table is None else _string(table.value)
        if table is None:
            self._note(self.body.line_start, "no 'tableName'")
        elif table_name is None:
            self._note(table.line_start, "'tableName' is not a string")
        acl = self.body.get("acl")
        fields = self.body.entry("fields")
        return ModelMetadata(
            name=self.name,
            table_name=table_name,
            table_lines=None if table is None or table_name is None else _lines(table),
            is_view=_bool(self.body.get("isView")) is True,
            fields=self._fields(),
            behaviours=self._behaviours(),
            relationships=self._relationships(),
            acl_group=_bool(acl.get("group")) if isinstance(acl, PhpArray) else None,
            lines=lines,
            declaration=lines if fields is None else Lines(lines.start, fields.line_end),
        )

    def _section(self, key: str, required: bool) -> PhpArray | None:
        found = self.body.get(key)
        if isinstance(found, PhpArray):
            return found
        if found is not None or required:
            self._note(self.body.line_start if found is None else found.line_start, f"'{key}' is not an array")
        return None

    def _fields(self) -> tuple[FieldMetadata, ...]:
        section = self._section("fields", required=True)
        if section is None:
            return ()
        fields: dict[str, FieldMetadata] = {}
        for entry in section.entries:
            name = _string(entry.key)
            if name is None or not isinstance(entry.value, PhpArray):
                self._note(entry.line_start, "a field that is not a 'name' => array(...) entry")
                continue
            length = _scalar(entry.value.get("length"))
            if name in fields:
                self._duplicate(f"field {name}", fields[name].lines, entry)
            fields[name] = FieldMetadata(
                name=name,
                type=_string(entry.value.get("type")),
                length=length if isinstance(length, str | int) and not isinstance(length, bool) else None,
                null=_bool(entry.value.get("null")),
                role=ROLE_FIELDS.get(name),
                lines=_lines(entry),
            )
        return tuple(fields.values())

    def _behaviours(self) -> tuple[str, ...]:
        section = self._section("behaviors", required=False)
        if section is None:
            return ()
        behaviours = []
        for entry in section.entries:
            name = _string(entry.value)
            if name is None:
                self._note(entry.line_start, "a behaviour that is not a string")
            else:
                behaviours.append(name)
        return tuple(behaviours)

    def _relationships(self) -> tuple[RelationshipMetadata, ...]:
        section = self._section("relationships", required=False)
        if section is None:
            return ()
        relationships: dict[tuple[str, str], RelationshipMetadata] = {}
        for group in section.entries:
            kind = _string(group.key)
            if kind is None or not isinstance(group.value, PhpArray):
                self._note(group.line_start, "a relationship group that is not a 'type' => array(...) entry")
                continue
            for entry in group.value.entries:
                name = _string(entry.key)
                if name is None or not isinstance(entry.value, PhpArray):
                    self._note(entry.line_start, f"a {kind} relationship that is not a 'name' => array(...) entry")
                    continue
                related = _string(entry.value.get("relatedModel"))
                if related is None:
                    self._note(entry.line_start, f"relationship {name} has no 'relatedModel' string")
                if (kind, name) in relationships:
                    self._duplicate(f"{kind} relationship {name}", relationships[kind, name].lines, entry)
                relationships[kind, name] = RelationshipMetadata(name, kind, related, _lines(entry))
        return tuple(relationships.values())


def read_models(text: str) -> ModelReading:
    """Every `$models['X'] = array(...)` of a metadata file; never raises."""
    notes: list[tuple[int | None, str]] = []
    if not text.strip():
        return ModelReading((), ((None, "empty file"),))
    for number, line in enumerate(text.split("\n"), start=1):
        if REPLACEMENT_CHARACTER in line:
            notes.append((number, "bytes that are not valid UTF-8 (read as U+FFFD)"))
    php = parse_php(text)
    notes.extend((item.line, item.message) for item in php.diagnostics)
    models = []
    for assignment in php.assignments:
        if assignment.variable != MODELS_VARIABLE:
            continue
        name = _string(assignment.keys[0]) if len(assignment.keys) == 1 else None
        if name is None or not name:
            notes.append((assignment.line_start, "a $models assignment whose key is not one model name"))
            continue
        if not isinstance(assignment.value, PhpArray):
            notes.append((assignment.line_start, f"model {name}: the declaration is not an array"))
            continue
        lines = Lines(assignment.line_start, assignment.line_end)
        models.append(_ModelReader(name, assignment.value, notes).read(lines))
    if not models and not php.diagnostics:
        notes.append((None, "no $models['<Model>'] = array(...) declaration"))
    if len(models) > 1:
        names = ", ".join(model.name for model in models)
        notes.append((models[1].lines.start, f"{len(models)} models in one file ({names}); Gaia declares one per file"))
    return ModelReading(tuple(models), tuple(notes))
