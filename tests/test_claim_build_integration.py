"""The Gaia claim build against real Postgres and a fake Gaia: the corpus gives its hand-checked claims, changed,
deleted and purged sources are re-read or dropped, subjects resolve against the indexed models, a failure rolls
back, and the scheduled jobs run it."""

import json
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from alembic import command
from sqlalchemy import Connection, Engine, select

from app.adapters.database import create_db_engine
from app.claims.extractor import ClaimExtractor
from app.config import Settings
from app.domain.claims import Claim, ClaimPredicate, SourceRef, SourceType
from app.domain.sources import RecordKey
from app.factories.claims import build_chunker, build_claim_builder, build_extractor_for
from app.repositories.claim_store import claim_builds
from app.repositories.fact_store import BuildKind
from app.repositories.source_store import source_journal
from app.repositories.unit_of_work import SqlUnitOfWork
from app.security.redaction import SecretRedactor
from app.serialisation.contract_json import claim_to_json
from app.services.builder import BuildStatus
from app.services.claim_build import GaiaClaimBuilder
from app.services.maintenance import CLAIMS_LOCK, Maintenance
from app.services.source_sync import SourceSync
from tests.claim_helpers import ClaimBench
from tests.conftest import alembic_config
from tests.corpus_helpers import EXPECTED_CLAIMS, RECORD_SOURCES, SOURCES, read_json
from tests.credential_helpers import box_with, new_key
from tests.gaia_source_fakes import FakeGaia

MODELS = SOURCES / "app/metadata/model"
VOTES_TABLE = "## Votes\n\n| Field | Type |\n|---|---|\n| deleted | boolean |\n"
T0 = "2026-12-02 10:00:00"


def keyed(claims: Iterable[Claim]) -> set[str]:
    return {json.dumps(claim_to_json(claim), sort_keys=True, ensure_ascii=False) for claim in claims}


def subjects(bench: ClaimBench) -> set[tuple[str, str, str]]:
    return {(claim.subject, claim.predicate.value, claim.source.record) for claim in bench.snapshot()}


@pytest.fixture
def bench(db_connection: Connection) -> ClaimBench:
    bench = ClaimBench.create(db_connection)
    bench.gaia.enable("p1")
    bench.gaia.enable("p2")
    return bench


def load_corpus(gaia: FakeGaia) -> None:
    """Every corpus doc as a doc and its content, every corpus issue with its comments."""
    docs = read_json(RECORD_SOURCES / "docs" / "index.json")
    assert isinstance(docs, list)
    folder = RECORD_SOURCES / "docs"
    for doc in docs:
        slug, project = str(doc["slug"]), str(doc["project"])
        gaia.put("doc", slug, T0, project=project, title=str(doc["title"]))
        gaia.put(
            "doccontent",
            f"{slug}-content",
            T0,
            project=project,
            parent=slug,
            plainText=(folder / f"{slug}.txt").read_text(encoding="utf-8"),
            html=(folder / f"{slug}.html").read_text(encoding="utf-8"),
        )
    for path in sorted((RECORD_SOURCES / "issues").glob("*.json")):
        record = read_json(path)
        assert isinstance(record, dict)
        gaia.put(
            "issue",
            path.stem,
            T0,
            project=str(record["project"]),
            subject=str(record["subject"]),
            description=str(record["description"] or ""),
        )
        comments = record["comments"]
        assert isinstance(comments, list)
        for k, comment in enumerate(comments, start=1):
            gaia.put("comment", f"{path.stem}:{k}", T0, project=None, parent=path.stem, comment=str(comment))
    for project in ("agaia", "aprom"):
        gaia.enable(project)


def expected_corpus_claims() -> set[str]:
    expected: set[str] = set()
    for kind in ("docs", "issues"):
        for path in sorted((EXPECTED_CLAIMS / kind).glob("*.json")):
            claims = read_json(path)
            assert isinstance(claims, list)
            expected |= {json.dumps(claim, sort_keys=True, ensure_ascii=False) for claim in claims}
    return expected


async def test_a_build_of_the_records_corpus_gives_the_hand_checked_claims(bench: ClaimBench) -> None:
    load_corpus(bench.gaia)
    bench.index_models(sorted(MODELS.glob("*.php")))
    await bench.sync()

    outcome = bench.incremental()

    assert (outcome.status, outcome.kind) == (BuildStatus.SUCCEEDED, BuildKind.FULL)
    got = keyed(bench.snapshot())
    expected = expected_corpus_claims()
    assert sorted(got - expected) == [], "false claims (precision)"
    assert sorted(expected - got) == [], "missed claims (recall)"
    assert len(bench.snapshot()) == 189
    assert bench.sources.pending_changes() == []
    assert bench.incremental().status is BuildStatus.UP_TO_DATE


async def test_changed_deleted_and_purged_sources_are_re_read_or_dropped(bench: ClaimBench) -> None:
    gaia = bench.gaia
    gaia.put("issue", "i1", T0, subject="S", description="`Vote` has `deleted`.")
    gaia.put("comment", "c1", T0, project=None, parent="i1", comment="`Vote` has `dateCreated`.")
    gaia.put("issue", "i2", T0, project="p2", subject="S", description="`Membership` has `role`.")
    gaia.put("doc", "d1", T0, title="Notes")
    gaia.put("doccontent", "x1", T0, parent="d1", plainText="`Issue` has `subject`.")
    await bench.sync()
    first = bench.incremental()
    assert subjects(bench) == {
        ("model:Vote", "has_field", "i1"),
        ("model:Vote", "has_field", "c1"),
        ("model:Membership", "has_field", "i2"),
        ("model:Issue", "has_field", "d1"),
    }

    gaia.put("issue", "i1", "2026-12-02 11:00:00", subject="S", description="Nothing about code.")  # updated
    gaia.put("comment", "c1", "2026-12-02 11:00:00", project=None, parent="i1", deleted=True)  # deleted
    gaia.enable("p2", enabled=False)  # purged
    await bench.sync()
    outcome = bench.incremental()

    assert (outcome.status, outcome.kind) == (BuildStatus.SUCCEEDED, BuildKind.INCREMENTAL)
    assert subjects(bench) == {("model:Issue", "has_field", "d1")}
    assert bench.snapshot() == bench.full_rebuild_snapshot()
    with_build = bench.connection.execute(select(source_journal.c.consumed_by_build)).scalars().all()
    assert set(with_build) == {first.build_id, outcome.build_id}

    gaia.enable("p2")  # back on: read from the start again
    await bench.sync()
    bench.incremental()

    assert ("model:Membership", "has_field", "i2") in subjects(bench)
    assert bench.snapshot() == bench.full_rebuild_snapshot()


async def test_a_doc_body_points_at_its_doc_and_a_content_without_a_doc_gives_nothing(bench: ClaimBench) -> None:
    bench.gaia.put("doccontent", "x1", T0, parent="d1", plainText="`Issue` has `subject`.", html="")
    await bench.sync()
    bench.incremental()

    (claim,) = bench.snapshot()
    assert (claim.source.type.value, claim.source.gaia_id, claim.source.field) == ("doc", "d1", "plainText")
    assert (claim.source.project_id, claim.quote) == ("p1", "`Issue` has `subject`.")


async def test_a_model_indexed_later_resolves_at_the_next_incremental_build(bench: ClaimBench) -> None:
    bench.gaia.put("doccontent", "x1", T0, parent="d1", plainText=VOTES_TABLE)
    await bench.sync()
    bench.incremental()
    assert bench.snapshot() == []

    bench.index_models([MODELS / "Vote.php"])
    rebuilt = bench.incremental()  # the source did not change, the models did: the build runs in full

    assert (rebuilt.status, rebuilt.kind) == (BuildStatus.SUCCEEDED, BuildKind.FULL)
    assert subjects(bench) == {("model:Vote", "has_field", "d1"), ("field:Vote.deleted", "field_type", "d1")}
    assert bench.incremental().status is BuildStatus.UP_TO_DATE


async def test_a_repeated_consume_keeps_the_first_build(bench: ClaimBench) -> None:
    bench.gaia.enable("p1")
    bench.gaia.put("issue", "i1", T0, subject="S", description="Nothing.")
    await bench.sync()
    entries = [entry.id for entry in bench.sources.pending_changes()]
    first = bench.claims.start_build(BuildKind.INCREMENTAL)
    bench.sources.mark_consumed(entries, first)
    bench.sources.mark_consumed(entries, bench.claims.start_build(BuildKind.INCREMENTAL))

    consumed_by = bench.connection.execute(
        select(source_journal.c.consumed_by_build).where(source_journal.c.id.in_(entries))
    ).scalars()
    assert set(consumed_by) == {first}
    assert bench.claims.last_built_models() is None


class ExplodingExtractors:
    """An extractor factory with a bug: the extractors it makes raise while `armed`."""

    def __init__(self) -> None:
        self.armed = False
        self._make = build_extractor_for()

    def __call__(self, known_models: Iterable[str]) -> ClaimExtractor:
        if self.armed:
            raise RuntimeError("extractor broke")
        return self._make(known_models)


async def test_a_failed_build_rolls_back_and_is_recorded_and_the_next_one_catches_up(
    db_connection: Connection,
) -> None:
    extractors = ExplodingExtractors()
    bench = ClaimBench.create(
        db_connection, GaiaClaimBuilder(extractors, build_chunker(Settings(_env_file=None)).chunks)
    )
    bench.gaia.enable("p1")
    bench.gaia.put("issue", "i1", T0, subject="S", description="`Vote` has `deleted`.")
    await bench.sync()
    bench.incremental()
    before = bench.snapshot()
    bench.gaia.put("issue", "i1", "2026-12-02 11:00:00", subject="S", description="Nothing.")
    await bench.sync()
    extractors.armed = True

    failed = bench.incremental()

    assert (failed.status, failed.error) == (BuildStatus.FAILED, "RuntimeError: extractor broke")
    assert bench.snapshot() == before
    assert len(bench.sources.pending_changes()) == 1
    status = db_connection.execute(select(claim_builds.c.status).where(claim_builds.c.id == failed.build_id))
    assert status.scalar_one() == "failed"

    extractors.armed = False
    retried = bench.incremental()

    assert (retried.status, retried.kind) == (BuildStatus.SUCCEEDED, BuildKind.INCREMENTAL)
    assert bench.snapshot() == []
    assert bench.sources.pending_changes() == []


def test_a_finished_claim_build_cannot_be_finished_again(bench: ClaimBench) -> None:
    build_id = bench.claims.start_build(BuildKind.FULL)
    bench.claims.finish_build(build_id)
    with pytest.raises(ValueError, match="not a running build"):
        bench.claims.finish_build(build_id)


def test_the_store_keeps_decision_and_gaia_claims_apart(bench: ClaimBench) -> None:
    value = {"field": "deleted"}
    decision_ref = SourceRef(SourceType.DECISION, "body", 0, 20, path="docs/architecture/decisions.md")
    decision = Claim("model:Vote", ClaimPredicate.HAS_FIELD, value, "`Vote` has `deleted`", decision_ref)
    with pytest.raises(ValueError, match="no decision-record claims"):
        bench.claims.replace_record_claims(RecordKey("issue", "i1"), [decision])
    gaia_ref = SourceRef(SourceType.ISSUE, "description", 0, 20, gaia_id="i1", project_id="p1")
    gaia = Claim("model:Vote", ClaimPredicate.HAS_FIELD, value, "`Vote` has `deleted`", gaia_ref)
    with pytest.raises(ValueError, match="decision-record claims only"):
        bench.claims.replace_repository_claims("repo-1", [gaia])


@pytest.fixture
def engine(scratch_database_url: str) -> Iterator[Engine]:
    command.upgrade(alembic_config(scratch_database_url), "head")
    engine = create_db_engine(scratch_database_url)
    yield engine
    engine.dispose()


async def test_the_poll_builds_the_claims_of_what_it_synced_and_the_nightly_build_rebuilds_them(
    engine: Engine,
) -> None:
    gaia = FakeGaia()
    gaia.enable("p1")
    gaia.put("issue", "i1", T0, subject="S", description="`Vote` has `deleted`.")
    uow = SqlUnitOfWork(engine, box_with("k1", k1=new_key()), SecretRedactor())
    poller = cast(Any, type("P", (), {"run": lambda self, *a: None})())
    activity = cast(Any, type("B", (), {})())
    maintenance = Maintenance(
        uow,
        cast(Any, None),
        poller,
        activity,
        SourceSync(cast(Any, gaia), 0),
        build_claim_builder(Settings(_env_file=None)),
    )

    await maintenance.poll()

    with engine.begin() as connection:
        bench = ClaimBench.create(connection)
        assert subjects(bench) == {("model:Vote", "has_field", "i1")}
        kinds = connection.execute(select(claim_builds.c.kind).order_by(claim_builds.c.id)).scalars().all()
    assert kinds == ["full"]

    await maintenance.build_nightly(datetime(2026, 12, 5, 2, 0, tzinfo=UTC))

    with engine.begin() as connection:
        kinds = connection.execute(select(claim_builds.c.kind).order_by(claim_builds.c.id)).scalars().all()
    assert kinds == ["full", "full"]


async def test_a_claim_build_another_instance_is_running_is_skipped(engine: Engine) -> None:
    gaia = FakeGaia()
    gaia.enable("p1")
    gaia.put("issue", "i1", T0, subject="S", description="`Vote` has `deleted`.")
    uow = SqlUnitOfWork(engine, box_with("k1", k1=new_key()), SecretRedactor())
    poller = cast(Any, type("P", (), {"run": lambda self, *a: None})())
    maintenance = Maintenance(
        uow,
        cast(Any, None),
        poller,
        cast(Any, None),
        SourceSync(cast(Any, gaia), 0),
        build_claim_builder(Settings(_env_file=None)),
    )

    with uow.begin() as other:
        assert other.try_lock(CLAIMS_LOCK)
        await maintenance.poll()

    with engine.begin() as connection:
        assert connection.execute(select(claim_builds.c.id)).first() is None
