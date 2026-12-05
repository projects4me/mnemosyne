"""All conventions of one repository at one commit, mined from the text of its model metadata files."""

from collections.abc import Mapping

from app.conventions.casing import FieldCasingMiner
from app.conventions.miner import RoleConventionMiner
from app.conventions.sources import ModelSource, RepositoryModels
from app.domain.conventions import Convention
from app.parsers.gaia_model_reader import read_models


class ConventionMining:
    """Reads the models of every model file and runs the field-role miner, then the field-casing miner."""

    def __init__(self, roles: RoleConventionMiner, casing: FieldCasingMiner) -> None:
        self._roles = roles
        self._casing = casing

    def mine(self, repository_id: str, commit: str, model_files: Mapping[str, str]) -> tuple[Convention, ...]:
        """`model_files` maps each model metadata path to its text; unreadable models are left out (the parser
        reports them as diagnostics)."""
        models = tuple(
            ModelSource(path, model) for path, text in model_files.items() for model in read_models(text).models
        )
        repository = RepositoryModels(repository_id, commit, models)
        casing = self._casing.mine(repository)
        return self._roles.mine(repository) + (() if casing is None else (casing,))
