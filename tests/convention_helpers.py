"""Small hand-built repositories for the convention miner tests."""

from app.conventions.sources import ModelSource, RepositoryModels
from app.parsers.gaia_model_reader import ROLE_FIELDS, FieldMetadata, Lines, ModelMetadata

COMMIT = "c0ffee"


def field(name: str, type_: str | None = "varchar", line: int = 10) -> FieldMetadata:
    return FieldMetadata(name, type_, None, None, ROLE_FIELDS.get(name), Lines(line, line + 4))


def model(name: str, *fields: FieldMetadata, behaviours: tuple[str, ...] = ()) -> ModelSource:
    metadata = ModelMetadata(
        name=name,
        table_name=name.lower(),
        table_lines=Lines(2, 2),
        is_view=False,
        fields=fields,
        behaviours=behaviours,
        relationships=(),
        acl_group=None,
        lines=Lines(1, 90),
        declaration=Lines(1, 40),
    )
    return ModelSource(f"app/metadata/model/{name}.php", metadata)


def repository(*models: ModelSource, name: str = "repo") -> RepositoryModels:
    return RepositoryModels(name, COMMIT, models)
