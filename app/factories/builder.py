"""Builds the fact builder from the settings: the v1 parsers with the configured globs and the convention miners."""

from app.adapters.git_gateway import GitGateway
from app.config import Settings
from app.conventions.casing import FieldCasingMiner
from app.conventions.miner import RoleConventionMiner
from app.conventions.mining import ConventionMining
from app.conventions.roles import load_lexicon
from app.parsers.registry import default_registry
from app.services.builder import Builder


def build_builder(settings: Settings, git: GitGateway) -> Builder:
    mining = ConventionMining(
        RoleConventionMiner(load_lexicon(), settings.convention_min_support),
        FieldCasingMiner(settings.convention_min_support),
    )
    return Builder(git, default_registry(settings.parser_globs), mining)
