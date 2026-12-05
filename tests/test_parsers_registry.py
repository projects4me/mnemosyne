"""Which parser reads which file: globs, per-repository overrides and the model files."""

import pytest

from app.config import Settings
from app.parsers.decision_records import DecisionRecordParser
from app.parsers.gaia_metadata import GaiaModelMetadataParser
from app.parsers.registry import ParserRegistry, default_registry, matches


@pytest.mark.parametrize(
    ("path", "glob", "expected"),
    [
        ("app/metadata/model/Issue.php", "app/metadata/model/*.php", True),
        ("app/metadata/model/sub/Issue.php", "app/metadata/model/*.php", False),
        ("x/app/metadata/model/Issue.php", "app/metadata/model/*.php", False),
        ("db/manual/a.sql", "db/manual/**/*.sql", True),
        ("db/manual/2026/12/a.sql", "db/manual/**/*.sql", True),
        ("db/manualx/a.sql", "db/manual/**/*.sql", False),
        ("docs/architecture/decisions.md", "docs/architecture/**/decisions.md", True),
        ("docs/architecture/rbac/decisions.md", "docs/architecture/**/decisions.md", True),
        ("docs/architecture/rbac/old-decisions.md", "docs/architecture/**/decisions.md", False),
        ("a/b/c.txt", "a/**", True),
        ("a1.txt", "a?.txt", True),
        ("a/1.txt", "a?.txt", False),
        ("a+b.txt", "a+b.txt", True),
        ("aab.txt", "a+b.txt", False),
    ],
)
def test_globs_keep_single_stars_inside_one_segment(path: str, glob: str, expected: bool) -> None:
    assert matches(path, (glob,)) is expected


def test_every_repository_gets_the_gaia_defaults() -> None:
    parsers = default_registry().for_repository("any")

    assert parsers.parser_for("app/metadata/model/Issue.php") is not None
    assert parsers.parser_for("db/manual/x.sql") is not None
    assert parsers.parser_for("docs/architecture/x/decisions.md") is not None
    assert parsers.parser_for("README.md") is None
    assert parsers.is_model_file("app/metadata/model/Issue.php")
    assert not parsers.is_model_file("db/manual/x.sql")
    assert not parsers.is_model_file("README.md")


def test_an_override_replaces_one_parsers_globs_for_one_repository_only() -> None:
    registry = default_registry({"r1": {"gaia-model-metadata": ["models/**/*.php"]}})

    overridden = registry.for_repository("r1")
    assert overridden.is_model_file("models/a/B.php")
    assert overridden.parser_for("app/metadata/model/Issue.php") is None
    assert overridden.parser_for("db/manual/x.sql") is not None
    assert registry.for_repository("r2").is_model_file("app/metadata/model/Issue.php")


def test_the_settings_read_the_overrides_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MNEMOSYNE_PARSER_GLOBS", '{"r1": {"sql-ddl": ["sql/*.sql"]}}')

    assert Settings(_env_file=None).parser_globs == {"r1": {"sql-ddl": ["sql/*.sql"]}}


def test_an_override_naming_an_unknown_parser_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown parsers"):
        default_registry({"r1": {"sql": ["*.sql"]}})


def test_parser_names_are_unique_and_include_the_model_parser() -> None:
    metadata = GaiaModelMetadataParser()
    with pytest.raises(ValueError, match="unique"):
        ParserRegistry((metadata, GaiaModelMetadataParser()), metadata.name)
    with pytest.raises(ValueError, match="model parser"):
        ParserRegistry((DecisionRecordParser(),), metadata.name)
