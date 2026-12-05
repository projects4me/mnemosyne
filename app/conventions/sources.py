"""What the convention miners read: a repository's models at one commit, and the rules they share."""

from dataclasses import dataclass

from app.domain.facts import Evidence
from app.parsers.gaia_model_reader import Lines, ModelMetadata


@dataclass(frozen=True)
class ModelSource:
    """One model and the file it is declared in."""

    path: str
    model: ModelMetadata


@dataclass(frozen=True)
class RepositoryModels:
    """Every model of one repository at one commit: the population a convention counts."""

    repository: str
    commit: str
    models: tuple[ModelSource, ...]

    def evidence(self, source: ModelSource, lines: Lines) -> Evidence:
        return Evidence(self.repository, self.commit, source.path, lines.start, lines.end)

    def by_name(self) -> list[ModelSource]:
        """The models in alphabetical order of their names (the order of exceptions and of the evidence sample)."""
        return sorted(self.models, key=lambda source: (source.model.name, source.path))


def require_ratio(min_support: float) -> float:
    if not 0 < min_support <= 1:
        raise ValueError(f"the minimum support ratio {min_support} is not in (0, 1]")
    return min_support


def meets_support(support: int, total: int, min_support: float) -> bool:
    """A convention is emitted only when some subject follows it and the share that does reaches the minimum."""
    return support > 0 and support >= min_support * total
