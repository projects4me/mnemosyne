"""The fact builder against real temporary git repositories and the stores in Postgres."""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import Connection

from app.adapters.git_subprocess import SubprocessGitGateway
from app.config import Settings
from app.conventions.casing import FieldCasingMiner
from app.conventions.miner import RoleConventionMiner
from app.conventions.mining import ConventionMining
from app.conventions.roles import load_lexicon
from app.domain.claims import SourceType
from app.domain.conventions import Convention, ConventionException
from app.domain.facts import Evidence
from app.domain.journal import PollStatus
from app.factories.builder import build_builder
from app.factories.claims import build_chunker, build_extractor_for
from app.parsers.base import Diagnostic, Parser, ParseResult, SourceFile
from app.parsers.gaia_metadata import GaiaModelMetadataParser
from app.parsers.registry import ParserRegistry
from app.repositories.fact_store import BuildKind
from app.services.builder import Builder, BuildStatus
from tests.build_helpers import BuildBench
from tests.corpus_helpers import EXPECTED, SOURCES, load_conventions, load_facts
from tests.git_helpers import Origin

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MODEL_DIR = "app/metadata/model"


def corpus_bytes(path: str) -> bytes:
    return (SOURCES / path).read_bytes()


def put(origin: Origin, path: str, content: bytes) -> None:
    target = origin.path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def recommit(convention: Convention, commit: str) -> Convention:
    def moved(evidence: tuple[Evidence, ...]) -> tuple[Evidence, ...]:
        return tuple(replace(item, commit=commit) for item in evidence)

    exceptions = tuple(
        ConventionException(item.subject, item.value, moved(item.evidence)) for item in convention.exceptions
    )
    return replace(convention, exceptions=exceptions, evidence=moved(convention.evidence))


@pytest.fixture
def origin(tmp_path: Path) -> Origin:
    origin = Origin(tmp_path / "origin")
    for model in ("Vote", "Membership", "Scheduletick"):
        put(origin, f"{MODEL_DIR}/{model}.php", corpus_bytes(f"{MODEL_DIR}/{model}.php"))
    put(origin, "db/manual/workspaces_default.sql", corpus_bytes("db/manual/workspaces_default.sql"))
    put(origin, "docs/architecture/rbac/decisions.md", corpus_bytes("docs/architecture/rbac/decisions.md"))
    put(origin, "README.md", b"not read by any parser\n")
    origin.commit("first")
    return origin


@pytest.fixture
def bench(db_connection: Connection, origin: Origin, tmp_path: Path) -> BuildBench:
    return BuildBench.create(db_connection, origin, tmp_path / "data", "repo-1")


def test_a_build_of_the_corpus_gives_the_hand_checked_facts_and_conventions(
    db_connection: Connection, tmp_path: Path
) -> None:
    origin = Origin(tmp_path / "gaia")
    shutil.copytree(SOURCES, origin.path, dirs_exist_ok=True)
    head = origin.commit("corpus")
    bench = BuildBench.create(db_connection, origin, tmp_path / "data", "gaia")
    bench.poll()

    outcome = bench.incremental()

    assert (outcome.status, outcome.kind, outcome.commit) == (BuildStatus.SUCCEEDED, BuildKind.FULL, head)
    assert outcome.build_id is not None
    # The one flaw in the corpus: the RBAC decision file repeats D-066 (the parser keeps the first).
    assert bench.store.diagnostics_of(outcome.build_id) == [
        Diagnostic("docs/architecture/rbac/decisions.md", 496, "D-066: id repeated in this file")
    ]
    stored = bench.snapshot()
    assert {row[1] for row in stored.files} == {head}
    rows = {(path, identity, start, end) for path, _, identity, _, _, _, _, start, end in stored.facts}
    for expected_file in sorted((EXPECTED / "models").glob("*.json")):
        expected = load_facts(expected_file)
        subjects = {fact.subject for fact in expected}
        wanted = {(e.path, f.identity, e.line_start, e.line_end) for f in expected for e in f.evidence}
        got = {
            (path, identity, start, end)
            for path, _, identity, subject, _, _, _, start, end in stored.facts
            if subject in subjects and path.startswith(MODEL_DIR)
        }
        assert got == wanted, expected_file.name
    decisions = load_facts(EXPECTED / "decisions.json")
    assert {(e.path, f.identity, e.line_start, e.line_end) for f in decisions for e in f.evidence} <= rows
    field_roles = [item for item in stored.conventions if item.subject.startswith("convention:field_role.")]
    expected_conventions = load_conventions(EXPECTED / "conventions.json")
    by_subject = {item.subject: recommit(item, head) for item in expected_conventions}
    assert by_subject == {item.subject: item for item in field_roles}
    assert any(item.subject == "convention:field_casing" for item in stored.conventions)
    assert stored.claims == []  # the corpus decision records state no claim (tests/corpus/gaia-records/README.md)
    recorded = bench.journal.head_of("gaia")
    assert recorded is not None and not recorded.full_build_requested


def test_an_incremental_build_equals_a_full_rebuild_after_every_kind_of_change(bench: BuildBench) -> None:
    bench.poll()
    first = bench.incremental()
    origin = bench.origin
    put(origin, f"{MODEL_DIR}/Vote.php", corpus_bytes(f"{MODEL_DIR}/Repository.php"))  # modified
    origin.remove(f"{MODEL_DIR}/Membership.php")  # deleted
    (origin.path / "attic").mkdir()
    (origin.path / "db/manual/2026").mkdir()
    origin.move(f"{MODEL_DIR}/Scheduletick.php", "attic/Scheduletick.php")  # renamed out of the parser's globs
    origin.move("db/manual/workspaces_default.sql", "db/manual/2026/workspaces.sql")  # renamed within them
    origin.move("README.md", f"{MODEL_DIR}/Readme.php")  # renamed into them
    put(origin, "docs/architecture/docs/decisions.md", corpus_bytes("docs/architecture/docs/decisions.md"))  # added
    head = origin.commit("everything")
    assert bench.poll().with_status(PollStatus.CHANGED) == ("repo-1",)

    outcome = bench.incremental()

    assert (outcome.status, outcome.kind, outcome.commit) == (BuildStatus.SUCCEEDED, BuildKind.INCREMENTAL, head)
    assert bench.snapshot() == bench.full_rebuild_snapshot()
    paths = {row[0] for row in bench.snapshot().files}
    assert f"{MODEL_DIR}/Membership.php" not in paths
    assert f"{MODEL_DIR}/Scheduletick.php" not in paths
    assert {"db/manual/2026/workspaces.sql", f"{MODEL_DIR}/Readme.php", "docs/architecture/docs/decisions.md"} <= paths
    assert bench.journal.entries("repo-1") == []
    consumed = {entry.consumed_by_build for entry in bench.journal.entries("repo-1", pending_only=False)}
    assert consumed == {outcome.build_id}
    built = bench.store.latest_successful_builds(["repo-1"])["repo-1"]
    assert (built.id, built.from_commit, built.to_commit) == (outcome.build_id, first.commit, head)


def test_nothing_new_is_up_to_date_and_a_commit_without_changes_moves_the_facts_to_the_head(
    bench: BuildBench,
) -> None:
    bench.poll()
    first = bench.incremental()
    bench.poll()

    assert bench.incremental().status is BuildStatus.UP_TO_DATE

    head = bench.origin.commit("empty")
    bench.poll()
    outcome = bench.incremental()

    assert (outcome.status, outcome.kind, outcome.commit) == (BuildStatus.SUCCEEDED, BuildKind.INCREMENTAL, head)
    assert first.commit != head
    stored = bench.snapshot()
    assert {row[1] for row in stored.files} == {head}
    assert stored == bench.full_rebuild_snapshot()


def test_a_repository_no_poll_has_seen_has_nothing_to_build(bench: BuildBench) -> None:
    assert bench.incremental().status is BuildStatus.NOT_POLLED
    assert bench.full().status is BuildStatus.NOT_POLLED


def test_a_rewritten_history_falls_back_to_a_full_build(bench: BuildBench) -> None:
    bench.poll()
    bench.incremental()
    bench.origin.write("other.txt", "x\n")
    bench.origin.commit("second")
    bench.poll()
    bench.incremental()
    head = bench.origin.rewrite_last_commit()
    assert bench.poll().with_status(PollStatus.REWRITTEN) == ("repo-1",)

    outcome = bench.incremental()

    assert (outcome.status, outcome.kind, outcome.commit) == (BuildStatus.SUCCEEDED, BuildKind.FULL, head)
    assert bench.snapshot() == bench.full_rebuild_snapshot()


def test_parser_diagnostics_are_stored_with_the_build_and_never_fail_it(bench: BuildBench) -> None:
    bench.poll()
    bench.incremental()
    put(bench.origin, f"{MODEL_DIR}/Broken.php", (FIXTURES / "metadata/truncated.php").read_bytes())
    put(bench.origin, "db/manual/broken.sql", (FIXTURES / "sql/unterminated_string.sql").read_bytes())
    bench.origin.commit("broken")
    bench.poll()

    outcome = bench.incremental()

    assert outcome.status is BuildStatus.SUCCEEDED
    assert outcome.build_id is not None and outcome.diagnostics >= 2
    diagnostics = bench.store.diagnostics_of(outcome.build_id)
    assert len(diagnostics) == outcome.diagnostics
    assert {item.path for item in diagnostics} == {f"{MODEL_DIR}/Broken.php", "db/manual/broken.sql"}
    assert f"{MODEL_DIR}/Broken.php" in {row[0] for row in bench.snapshot().files}


class ExplodingParser(Parser):
    """A parser with a bug: it raises (parsers must not) while `armed`."""

    def __init__(self) -> None:
        self.armed = False

    @property
    def name(self) -> str:
        return "exploding"

    @property
    def path_globs(self) -> tuple[str, ...]:
        return ("zz/*.txt",)

    def parse(self, source: SourceFile) -> ParseResult:
        if self.armed:
            raise RuntimeError(f"cannot read {source.path}")
        return ParseResult()


def test_a_parser_exception_mid_build_rolls_back_and_records_the_failed_build(
    db_connection: Connection, origin: Origin, tmp_path: Path
) -> None:
    exploding = ExplodingParser()
    metadata = GaiaModelMetadataParser()
    mining = ConventionMining(RoleConventionMiner(load_lexicon(), 0.5), FieldCasingMiner(0.5))

    def builder(git: SubprocessGitGateway) -> Builder:
        return Builder(
            git,
            ParserRegistry((metadata, exploding), metadata.name),
            mining,
            build_extractor_for(),
            build_chunker(Settings(_env_file=None)),
        )

    bench = BuildBench.create(db_connection, origin, tmp_path / "data", "repo-1", builder)
    bench.poll()
    first = bench.incremental()
    before = bench.snapshot()
    # The model file sorts before zz/: it is re-parsed, then the exploding parser raises.
    put(origin, f"{MODEL_DIR}/Vote.php", corpus_bytes(f"{MODEL_DIR}/Repository.php"))
    put(origin, "zz/a.txt", b"boom\n")
    origin.commit("boom")
    bench.poll()
    exploding.armed = True

    failed = bench.incremental()

    assert failed.status is BuildStatus.FAILED
    assert failed.error == "RuntimeError: cannot read zz/a.txt"
    assert bench.snapshot() == before
    assert len(bench.journal.entries("repo-1")) == 2
    assert bench.store.latest_successful_builds(["repo-1"])["repo-1"].id == first.build_id

    exploding.armed = False
    retried = bench.incremental()

    assert (retried.status, retried.kind) == (BuildStatus.SUCCEEDED, BuildKind.INCREMENTAL)
    assert bench.snapshot() == bench.full_rebuild_snapshot()
    assert bench.journal.entries("repo-1") == []


def test_the_parser_globs_of_the_settings_replace_the_defaults_for_that_repository(
    db_connection: Connection, origin: Origin, tmp_path: Path
) -> None:
    put(origin, "sql/extra.sql", corpus_bytes("db/manual/workspaces_default.sql"))
    origin.commit("extra")
    settings = Settings(parser_globs={"repo-1": {"sql-ddl": ["sql/*.sql"]}})
    bench = BuildBench.create(
        db_connection, origin, tmp_path / "data", "repo-1", lambda git: build_builder(settings, git)
    )
    bench.poll()

    assert bench.incremental().status is BuildStatus.SUCCEEDED

    paths = {path for path, *_ in bench.snapshot().files}
    assert "sql/extra.sql" in paths
    assert "db/manual/workspaces_default.sql" not in paths


def claim_rows(bench: BuildBench) -> set[tuple[str, str, str]]:
    return {
        (claim.subject, claim.predicate.value, json.dumps(claim.value, sort_keys=True))
        for claim in bench.snapshot().claims
    }


def test_decision_record_claims_are_read_at_every_build_against_the_models_of_the_head(bench: BuildBench) -> None:
    put(bench.origin, "docs/architecture/decisions.md", (FIXTURES / "adr/claims.md").read_bytes())
    bench.origin.commit("claims")
    bench.poll()
    bench.incremental()

    claims = bench.snapshot().claims
    assert {(claim.source.type, claim.source.path, claim.source.field) for claim in claims} == {
        (SourceType.DECISION, "docs/architecture/decisions.md", "body")
    }
    vote = ("model:Vote", "has_field", json.dumps({"field": "deleted"}))
    assert vote in claim_rows(bench)
    assert ("model:Membership", "has_field", json.dumps({"field": "deleted"})) in claim_rows(bench)

    # Only a model file changes: the decision file is re-read, and its "Votes" table no longer names a model.
    bench.origin.remove(f"{MODEL_DIR}/Vote.php")
    bench.origin.commit("no votes")
    bench.poll()
    assert bench.incremental().status is BuildStatus.SUCCEEDED

    assert vote not in claim_rows(bench)
    assert ("model:Membership", "has_field", json.dumps({"field": "deleted"})) in claim_rows(bench)
    assert bench.snapshot() == bench.full_rebuild_snapshot()

    bench.origin.remove("docs/architecture/decisions.md")
    bench.origin.commit("no decisions")
    bench.poll()
    bench.incremental()

    assert bench.snapshot().claims == []
