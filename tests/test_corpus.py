"""The frozen Gaia corpus: sources match their manifest, and the hand-checked expected facts are well formed."""

import shutil
from pathlib import Path

import pytest

from app.domain.facts import Evidence, Kind
from tests.corpus_helpers import (
    EXPECTED,
    SOURCES,
    load_conventions,
    load_facts,
    load_manifest,
    manifest_problems,
    read_json,
)

COMMIT, HASHES = load_manifest()
MODEL_FILES = sorted((EXPECTED / "models").glob("*.json"))
FIELD_ROLE_CONVENTIONS = {"soft_delete", "creation_time", "creator", "modification_time", "modifier"}


def test_corpus_matches_its_manifest() -> None:
    assert manifest_problems(SOURCES, HASHES) == []


def test_manifest_covers_every_model_and_the_other_sources() -> None:
    models = [path for path in HASHES if path.startswith("app/metadata/model/")]
    assert len(models) == 87
    assert {
        "docs/architecture/rbac/decisions.md",
        "docs/architecture/docs/decisions.md",
        "db/manual/workspaces_default.sql",
    } <= HASHES.keys()
    assert len(COMMIT) == 40


@pytest.fixture
def corpus_copy(tmp_path: Path) -> Path:
    target = tmp_path / "gaia"
    shutil.copytree(SOURCES, target)
    return target


def test_a_one_byte_change_is_reported(corpus_copy: Path) -> None:
    file = corpus_copy / "app/metadata/model/Repository.php"
    data = bytearray(file.read_bytes())
    data[100] ^= 0x01
    file.write_bytes(bytes(data))
    assert manifest_problems(corpus_copy, HASHES) == ["changed: app/metadata/model/Repository.php"]


def test_a_missing_and_an_added_file_are_reported(corpus_copy: Path) -> None:
    (corpus_copy / "app/metadata/model/Vote.php").unlink()
    (corpus_copy / "app/metadata/model/Extra.php").write_text("<?php\n")
    assert manifest_problems(corpus_copy, HASHES) == [
        "missing: app/metadata/model/Vote.php",
        "unlisted: app/metadata/model/Extra.php",
    ]


def _check_evidence(evidence: tuple[Evidence, ...], subject: str | None = None) -> None:
    for item in evidence:
        assert item.repository == "gaia"
        assert item.commit == COMMIT
        assert item.path in HASHES, item.path
        lines = (SOURCES / item.path).read_text(encoding="utf-8").split("\n")
        assert 1 <= item.line_start <= item.line_end <= len(lines), f"{item.path}: bad range"
        block = lines[item.line_start - 1 : item.line_end]
        if subject is not None and subject.startswith("decision:"):
            assert block[0].startswith("### D-"), f"{item.path}:{item.line_start} is not a decision heading"
        elif subject is not None and subject.startswith("field:"):
            name = subject.rsplit(".", 1)[1]
            assert any(f"'{name}'" in line for line in block), f"{item.path}:{item.line_start} lacks {name}"


def test_ten_models_are_hand_picked() -> None:
    assert [path.stem for path in MODEL_FILES] == sorted(
        [
            "Repository",
            "Issue",
            "Doc",
            "Workspace",
            "Scheduletick",
            "Agentcredential",
            "Workspacemember",
            "Membership",
            "Vote",
            "Project",
        ]
    )


@pytest.mark.parametrize("path", MODEL_FILES, ids=lambda path: path.stem)
def test_model_facts_load_and_point_into_the_corpus(path: Path) -> None:
    facts = load_facts(path)
    assert facts
    for fact in facts:
        _check_evidence(fact.evidence, fact.subject)
        assert fact.subject.split(":", 1)[1].split(".")[0] == path.stem
    tables = [fact for fact in facts if fact.predicate == "table"]
    assert len(tables) == 1


def test_models_without_deleted_have_no_soft_delete_role() -> None:
    for name in ("Membership", "Vote", "Workspacemember"):
        facts = load_facts(EXPECTED / "models" / f"{name}.json")
        assert not [fact for fact in facts if fact.subject == f"field:{name}.deleted"], name
    assert [f.value for f in load_facts(EXPECTED / "models" / "Vote.json") if f.predicate == "field_role"]


def test_a_view_and_a_model_with_relationships_are_covered() -> None:
    view = load_facts(EXPECTED / "models" / "Workspacemember.json")
    assert any(f.predicate == "table" and f.value == {"table": "workspace_members"} for f in view)
    project = load_facts(EXPECTED / "models" / "Project.json")
    kinds = {f.value["type"] for f in project if f.predicate == "relation_type" and isinstance(f.value, dict)}
    assert kinds == {"hasOne", "hasMany", "hasManyToMany"}


def test_ten_decision_records_with_title_and_status() -> None:
    facts = load_facts(EXPECTED / "decisions.json")
    subjects = {fact.subject for fact in facts}
    assert len(subjects) == 10
    assert {fact.predicate for fact in facts} == {"title", "status"}
    assert all(fact.kind is Kind.DECISION for fact in facts)
    by_path: dict[str, set[str]] = {}
    for fact in facts:
        _check_evidence(fact.evidence, fact.subject)
        by_path.setdefault(fact.evidence[0].path, set()).add(fact.subject)
    assert sorted(len(v) for v in by_path.values()) == [5, 5]
    for subject in subjects:
        assert sorted(f.predicate for f in facts if f.subject == subject) == ["status", "title"], subject


def test_field_role_conventions_have_counts_and_exceptions() -> None:
    conventions = {c.subject: c for c in load_conventions(EXPECTED / "conventions.json")}
    assert set(conventions) == {f"convention:field_role.{role}" for role in FIELD_ROLE_CONVENTIONS}
    expected_counts = {"soft_delete": 58, "creation_time": 66, "creator": 59, "modification_time": 56, "modifier": 51}
    for role, support in expected_counts.items():
        convention = conventions[f"convention:field_role.{role}"]
        assert (convention.support, convention.total) == (support, 87)
        assert len(convention.exceptions) == 87 - support
        assert len({e.subject for e in convention.exceptions}) == len(convention.exceptions)
        _check_evidence(convention.evidence)
        for exception in convention.exceptions:
            _check_evidence(exception.evidence)
    creation = conventions["convention:field_role.creation_time"]
    assert any(
        e.subject == "model:Userecentactivity" and isinstance(e.value, dict) and e.value["type"] == "varchar"
        for e in creation.exceptions
    )


def test_sql_expectation_lists_tables_and_columns() -> None:
    data = read_json(EXPECTED / "sql_workspaces_default.json")
    assert isinstance(data, dict)
    assert data["path"] in HASHES
    entries = data["tables"]
    assert isinstance(entries, list)
    tables = {entry["table"]: entry["columns"] for entry in entries}
    assert set(tables) == {
        "agents",
        "memberships",
        "projects",
        "skills",
        "tool_servers",
        "users",
        "workflows",
        "workspaces",
    }
    assert all(columns == sorted(columns) for columns in tables.values())
    assert "managerId" in tables["workspaces"]
