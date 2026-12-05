"""Field-role conventions (D-008): per role, the field (name and type) most models of a repository use.

Basis: the model's metadata field. A model plays a role through the field the framework metadata gives that role
(Gaia's `deleted`, `dateCreated`, ...) or, failing that, through a lexicon variant (`isDeleted`, `created_at`, ...).
Every model of the repository counts in `total`; `support` is the models whose role field has the dominant name and
type; every other model is an exception: `{"field": null}` (evidence: its declaration up to the end of `fields`)
when it has no role field, otherwise the field and type it uses (evidence: that field). A model that lists the
role's behaviour without the field is therefore an exception without the field.
"""

from collections import Counter
from collections.abc import Mapping

from app.conventions.roles import RoleLexicon
from app.conventions.sources import ModelSource, RepositoryModels, meets_support, require_ratio
from app.domain.conventions import MAX_EVIDENCE_SAMPLE, Convention, ConventionException, FieldRole
from app.domain.facts import JsonValue
from app.parsers.gaia_model_reader import FieldMetadata

# A field's name and type: what a role convention expects.
FieldShape = tuple[str, str | None]


def role_field(source: ModelSource, lexicon: RoleLexicon) -> FieldMetadata | None:
    """The field that plays the role in this model: the framework's role field first, then the lexicon variant
    listed first, then the one declared first."""
    candidates = [
        (field.role is not lexicon.role, rank, position, field)
        for position, field in enumerate(source.model.fields)
        if (rank := lexicon.rank(field.name)) is not None or field.role is lexicon.role
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda candidate: candidate[:3])[3]


class RoleConventionMiner:
    """Mines one convention per field role from a repository's models."""

    def __init__(self, lexicon: Mapping[FieldRole, RoleLexicon], min_support: float) -> None:
        self.lexicon = lexicon
        self.min_support = require_ratio(min_support)

    def mine(self, repository: RepositoryModels) -> tuple[Convention, ...]:
        conventions = (self.mine_role(repository, self.lexicon[role]) for role in FieldRole)
        return tuple(convention for convention in conventions if convention is not None)

    def mine_role(self, repository: RepositoryModels, lexicon: RoleLexicon) -> Convention | None:
        models = repository.by_name()
        fields = [(source, role_field(source, lexicon)) for source in models]
        shapes = Counter((field.name, field.type) for _, field in fields if field is not None)
        if not shapes:
            return None
        dominant = min(shapes, key=lambda shape: self._rank(shape, shapes[shape], lexicon))
        support, total = shapes[dominant], len(models)
        if not meets_support(support, total, self.min_support):
            return None
        supporting = [
            repository.evidence(source, field.lines)
            for source, field in fields
            if field is not None and (field.name, field.type) == dominant
        ]
        exceptions = tuple(
            self._exception(repository, source, field)
            for source, field in fields
            if field is None or (field.name, field.type) != dominant
        )
        value: dict[str, JsonValue] = {"role": lexicon.role.value, "field": dominant[0], "type": dominant[1]}
        return Convention(
            subject=lexicon.role.convention_subject,
            repository=repository.repository,
            value=value,
            support=support,
            total=total,
            exceptions=exceptions,
            evidence=tuple(supporting[:MAX_EVIDENCE_SAMPLE]),
        )

    @staticmethod
    def _rank(shape: FieldShape, count: int, lexicon: RoleLexicon) -> tuple[int, int, str, str]:
        """Most models first; a tie goes to the variant listed first in the lexicon, then to the name and type."""
        name, type_ = shape
        rank = lexicon.rank(name)
        return (-count, len(lexicon.variants) if rank is None else rank, name, type_ or "")

    @staticmethod
    def _exception(
        repository: RepositoryModels, source: ModelSource, field: FieldMetadata | None
    ) -> ConventionException:
        subject = f"model:{source.model.name}"
        if field is None:
            return ConventionException(
                subject, {"field": None}, (repository.evidence(source, source.model.declaration),)
            )
        value: dict[str, JsonValue] = {"field": field.name, "type": field.type}
        return ConventionException(subject, value, (repository.evidence(source, field.lines),))
