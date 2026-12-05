"""The Gaia model metadata parser against the frozen corpus (hand-checked facts) and malformed fixtures."""

from pathlib import Path

import pytest

from app.domain.conventions import FieldRole
from app.parsers.base import ParseResult, SourceFile
from app.parsers.gaia_metadata import GaiaModelMetadataParser
from app.parsers.gaia_model_reader import Lines, ModelMetadata, read_models
from app.serialisation.contract_json import fact_to_json
from tests.corpus_helpers import EXPECTED, SOURCES, load_manifest, read_json

COMMIT, HASHES = load_manifest()
MODEL_DIR = "app/metadata/model"
CORPUS_MODELS = sorted(path for path in HASHES if path.startswith(f"{MODEL_DIR}/"))
EXPECTED_MODELS = sorted((EXPECTED / "models").glob("*.json"))
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "metadata"
PARSER = GaiaModelMetadataParser()


def source_of(path: str, data: bytes, repository: str = "gaia") -> SourceFile:
    # Files reach parsers as text; bytes that are not UTF-8 become U+FFFD, which the parser reports.
    return SourceFile(repository, COMMIT, path, data.decode("utf-8", errors="replace"))


def parse_corpus(path: str) -> ParseResult:
    return PARSER.parse(source_of(path, (SOURCES / path).read_bytes()))


def read_corpus(name: str) -> ModelMetadata:
    reading = read_models((SOURCES / MODEL_DIR / f"{name}.php").read_bytes().decode("utf-8"))
    assert reading.diagnostics == ()
    (model,) = reading.models
    return model


def test_parser_names_its_files() -> None:
    assert PARSER.name == "gaia-model-metadata"
    assert PARSER.path_globs == ("app/metadata/model/*.php",)


@pytest.mark.parametrize("expected", EXPECTED_MODELS, ids=lambda path: path.stem)
def test_facts_equal_the_hand_checked_facts(expected: Path) -> None:
    result = parse_corpus(f"{MODEL_DIR}/{expected.stem}.php")
    assert result.diagnostics == ()
    assert [fact_to_json(fact) for fact in result.facts] == read_json(expected)


def test_every_corpus_file_parses_without_diagnostics() -> None:
    assert len(CORPUS_MODELS) == 87
    problems = {path: parse_corpus(path).diagnostics for path in CORPUS_MODELS}
    assert {path: found for path, found in problems.items() if found} == {}


def test_corpus_field_role_counts_match_the_corpus_readme() -> None:
    models = [model for path in CORPUS_MODELS for model in read_models((SOURCES / path).read_text("utf-8")).models]
    assert len(models) == 87
    counts = {role: sum(any(f.role is role for f in m.fields) for m in models) for role in FieldRole}
    assert counts[FieldRole.SOFT_DELETE] == 58
    assert counts[FieldRole.CREATOR] == 59
    assert counts[FieldRole.MODIFICATION_TIME] == 56
    assert counts[FieldRole.MODIFIER] == 51
    # The corpus README says 54 (a grep count); Userskill's `// 'softDeleteBehavior',` is commented out, so 53 list it.
    assert sum("softDeleteBehavior" in m.behaviours for m in models) == 53


def test_model_metadata_keeps_behaviours_view_flag_acl_and_field_details() -> None:
    project = read_corpus("Project")
    assert (project.name, project.table_name) == ("Project", "projects")
    assert (project.is_view, project.acl_group) == (False, True)
    assert project.behaviours[0] == "auditBehavior" and "softDeleteBehavior" in project.behaviours
    assert len(project.behaviours) == 10
    field = next(f for f in project.fields if f.name == "shortCode")
    assert (field.type, field.length, field.null, field.role) == ("varchar", "50", False, None)
    assert not any(f.name == "openIssueCount" for f in project.fields)  # computed values are not fields
    members = next(r for r in project.relationships if r.name == "members")
    assert (members.type, members.target, members.lines) == ("hasManyToMany", "Membership", Lines(307, 314))
    assert read_corpus("Conversationroomcount").is_view is True


def read_fixture(name: str) -> ParseResult:
    return PARSER.parse(source_of(f"{MODEL_DIR}/{name}", (FIXTURES / name).read_bytes(), repository="fixtures"))


@pytest.mark.parametrize(
    ("name", "fragment"),
    [
        ("truncated.php", "unterminated string"),
        ("unbalanced.php", "expected ')'"),
        ("unknown_construct.php", "opaque value: STATUS_TYPE"),
        ("empty.php", "empty file"),
        ("two_models.php", "2 models in one file"),
        ("non_utf8.php", "not valid UTF-8"),
    ],
)
def test_each_malformed_fixture_gives_a_diagnostic(name: str, fragment: str) -> None:
    result = read_fixture(name)
    assert any(fragment in d.message for d in result.diagnostics), result.diagnostics
    assert all(d.path == f"{MODEL_DIR}/{name}" for d in result.diagnostics)


def test_a_truncated_file_still_gives_the_fields_before_the_cut() -> None:
    reading = read_models((FIXTURES / "truncated.php").read_text("utf-8"))
    (model,) = reading.models
    assert [(f.name, f.type) for f in model.fields] == [("id", "varchar"), ("name", None)]
    assert model.table_name == "brokens"


def test_unknown_constructs_keep_the_field_with_an_unknown_type() -> None:
    result = read_fixture("unknown_construct.php")
    status = [fact_to_json(f) for f in result.facts if f.subject == "field:Broken.status"]
    assert [fact["value"] for fact in status] == [{"type": None}]
    assert len(result.diagnostics) == 3


def test_two_models_in_one_file_are_both_read() -> None:
    reading = read_models((FIXTURES / "two_models.php").read_text("utf-8"))
    first, second = reading.models
    assert (first.name, first.table_name, first.is_view, first.acl_group) == ("First", "firsts", False, None)
    assert (second.name, second.table_name, second.is_view, second.acl_group) == ("Second", "seconds", True, False)
    assert second.lines.start > first.lines.end


def test_non_utf8_bytes_are_reported_on_their_line() -> None:
    result = read_fixture("non_utf8.php")
    assert [(d.line, "UTF-8" in d.message) for d in result.diagnostics] == [(6, True)]
    assert {f.subject for f in result.facts if f.predicate == "type"} == {"field:Broken.na��me"}


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ("$models[MODEL] = array();", "key is not one model name"),
        ("$models[''] = array();", "key is not one model name"),
        ("$models['M'] = 'nope';", "the declaration is not an array"),
        ("$models['M'] = array('fields' => array());", "no 'tableName'"),
        ("$models['M'] = array('tableName' => 1, 'fields' => array());", "'tableName' is not a string"),
        ("$models['M'] = array('tableName' => 't');", "'fields' is not an array"),
        ("$models['M'] = array('tableName' => 't', 'fields' => array('f' => 1));", "a field that is not"),
        ("$models['M'] = array('tableName' => 't', 'fields' => [], 'behaviors' => 'x');", "'behaviors' is not"),
        ("$models['M'] = array('tableName' => 't', 'fields' => [], 'behaviors' => [1]);", "behaviour that is not"),
        ("$models['M'] = array('tableName' => 't', 'fields' => [], 'relationships' => [1]);", "relationship group"),
        (
            "$models['M'] = array('tableName' => 't', 'fields' => [], 'relationships' => ['hasOne' => [1]]);",
            "a hasOne relationship that is not",
        ),
        (
            "$models['M'] = array('tableName' => 't', 'fields' => [], 'relationships' => ['hasOne' => ['r' => []]]);",
            "relationship r has no 'relatedModel'",
        ),
        ("$other['M'] = array();", "no $models['<Model>']"),
    ],
)
def test_unexpected_shapes_are_diagnostics(body: str, fragment: str) -> None:
    reading = read_models(f"<?php\n{body}\n")
    assert any(fragment in message for _, message in reading.diagnostics), reading.diagnostics


def test_a_relationship_without_related_model_has_no_target() -> None:
    relationships = "'relationships' => ['hasOne' => ['r' => []]]"
    source = f"<?php\n$models['M'] = ['tableName' => 't', 'fields' => [], {relationships}];\n"
    result = PARSER.parse(SourceFile("gaia", COMMIT, f"{MODEL_DIR}/M.php", source))
    assert [fact_to_json(f)["value"] for f in result.facts if f.predicate == "target"] == [{"model": None}]
    assert any(f.predicate == "table" for f in result.facts)


def test_a_duplicate_field_or_relationship_keeps_the_last_and_is_reported() -> None:
    source = (
        "<?php\n$models['A'] = array(\n'tableName' => 'a',\n'fields' => array(\n"
        "'x' => array('type' => 'int'),\n'x' => array('type' => 'varchar'),\n),\n"
        "'relationships' => array('hasMany' => array(\n"
        "'r' => array('relatedModel' => 'B'),\n'r' => array('relatedModel' => 'C'),\n)),\n);\n"
    )
    reading = read_models(source)
    (model,) = reading.models
    assert [(field.name, field.type) for field in model.fields] == [("x", "varchar")]
    assert [(rel.name, rel.related_model) for rel in model.relationships] == [("r", "C")]
    messages = [message for _, message in reading.diagnostics]
    assert "model A: field x is declared again (first on line 5); the last one is kept" in messages
    assert "model A: hasMany relationship r is declared again (first on line 9); the last one is kept" in messages


def test_the_declaration_runs_from_the_model_to_the_end_of_its_fields() -> None:
    converser = read_corpus("Converser")
    assert (converser.lines.start, converser.declaration) == (7, Lines(7, 32))
    (model,) = read_models("<?php\n$models['A'] = array(\n  'tableName' => 'a',\n);\n").models
    assert model.declaration == model.lines
