"""D-006's invariant extended to claims (D-012), property-tested: after any sequence of Gaia changes, syncs and claim
builds, the incremental claims equal a full rebuild at the same source copy.

Hypothesis creates, updates and deletes issues, comments, docs and doc contents in a fake Gaia, switches projects'
AI off and on (a purge, then a read from the start), and syncs and builds in between. After each incremental build
a full rebuild runs in a savepoint and is rolled back once compared. Models are indexed in between too, so a claim
read before its model existed must re-resolve at the next build.
"""

import asyncio
import uuid

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, rule, run_state_machine_as_test
from sqlalchemy import Engine

from app.services.builder import BuildStatus
from tests.claim_helpers import ClaimBench
from tests.corpus_helpers import RECORD_SOURCES, SOURCES

DOCS = RECORD_SOURCES / "docs"
TEXTS: tuple[tuple[str, str | None], ...] = (
    ("`Vote` has `deleted` and `dateCreated`.", None),
    ("`Membership` has `role`. `dateCreated` is a datetime.", None),
    ("## Votes\n\n| Field | Type |\n|---|---|\n| deleted | boolean |\n", None),
    ("Nothing about the code here.", None),
    *(
        ((DOCS / f"{slug}.txt").read_text(encoding="utf-8"), (DOCS / f"{slug}.html").read_text(encoding="utf-8"))
        for slug in ("issue-model-reference", "wiki-locking", "project-fields-no-types")
    ),
)
PROJECTS = ("p1", "p2")
# source type, id, parent id (a comment's issue, a content's doc)
SLOTS = (
    ("issue", "i1", None),
    ("issue", "i2", None),
    ("comment", "c1", "i1"),
    ("comment", "c2", "i2"),
    ("doc", "d1", None),
    ("doc", "d2", None),
    ("doccontent", "x1", "d1"),
    ("doccontent", "x2", "d2"),
)

MODEL_FILES = ("Vote.php", "Membership.php")

texts = st.integers(min_value=0, max_value=len(TEXTS) - 1)
slots = st.sampled_from(SLOTS)
projects = st.sampled_from(PROJECTS)


# 200 examples in all, as eight runs the workers can take in parallel. Each run draws its own random seed, as
# before (Hypothesis prints a @seed to reproduce a failure).
SHARDS = 8
EXAMPLES_PER_SHARD = 25


class IncrementalClaimsEqualFull(RuleBasedStateMachine):
    def __init__(self, engine: Engine, loop: asyncio.AbstractEventLoop) -> None:
        super().__init__()
        self.loop = loop
        self.connection = engine.connect()
        self.transaction = self.connection.begin()
        self.bench = ClaimBench.create(self.connection)
        self.tick = 0
        self.prefix = uuid.uuid4().hex[:8]

    def teardown(self) -> None:
        self.transaction.rollback()
        self.connection.close()

    def _now(self) -> str:
        self.tick += 1
        return f"2026-12-02 {self.tick // 3600:02}:{self.tick // 60 % 60:02}:{self.tick % 60:02}"

    def _put(self, slot: tuple[str, str, str | None], text: int, project: str, deleted: bool = False) -> None:
        resource, record_id, parent = slot
        plain, html = TEXTS[text]
        fields = {
            "issue": {"subject": "Subject", "description": plain},
            "comment": {"comment": plain},
            "doc": {"title": plain[:40]},
            "doccontent": {"plainText": plain, **({"html": html} if html is not None else {})},
        }[resource]
        self.bench.gaia.put(
            resource,
            f"{self.prefix}-{record_id}",
            self._now(),
            project=None if resource == "comment" else project,
            parent=None if parent is None else f"{self.prefix}-{parent}",
            deleted=deleted,
            **({} if deleted else fields),
        )

    def _sync(self) -> None:
        self.loop.run_until_complete(self.bench.sync())

    def _build_and_compare(self) -> None:
        outcome = self.bench.incremental()
        assert outcome.status in (BuildStatus.SUCCEEDED, BuildStatus.UP_TO_DATE), outcome.error
        assert self.bench.snapshot() == self.bench.full_rebuild_snapshot()

    @initialize()
    def seed(self) -> None:
        for project in PROJECTS:
            self.bench.gaia.enable(project)
        for index, slot in enumerate(SLOTS):
            self._put(slot, index % len(TEXTS), PROJECTS[index % 2])
        self._sync()
        self._build_and_compare()

    @rule(slot=slots, text=texts, project=projects)
    def write(self, slot: tuple[str, str, str | None], text: int, project: str) -> None:
        """Creates a source, or updates it (moving it to another project included)."""
        self._put(slot, text, project)

    @rule(slot=slots, project=projects)
    def delete(self, slot: tuple[str, str, str | None], project: str) -> None:
        self._put(slot, 0, project, deleted=True)

    @rule(project=projects, enabled=st.booleans())
    def switch_ai(self, project: str, enabled: bool) -> None:
        self.bench.gaia.enable(project, enabled)

    @rule(model=st.sampled_from(MODEL_FILES))
    def index_model(self, model: str) -> None:
        """Indexes a model, as a repository build would; the claims read before it must re-resolve."""
        self.bench.index_models([SOURCES / "app/metadata/model" / model])

    @rule()
    def sync(self) -> None:
        """Journals the changes without building, so one build may consume several syncs."""
        self._sync()

    @rule()
    def sync_and_build(self) -> None:
        self._sync()
        self._build_and_compare()

    @rule()
    def build(self) -> None:
        self._build_and_compare()


@pytest.mark.integration
@pytest.mark.parametrize("shard", range(SHARDS))
def test_incremental_claims_always_equal_a_full_rebuild(migrated_engine: Engine, shard: int) -> None:
    # shard only makes the parametrized cases; each case runs EXAMPLES_PER_SHARD fresh examples.
    loop = asyncio.new_event_loop()
    try:
        run_state_machine_as_test(
            lambda: IncrementalClaimsEqualFull(migrated_engine, loop),
            settings=settings(
                max_examples=EXAMPLES_PER_SHARD,
                stateful_step_count=10,
                deadline=None,
                database=None,
                suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
            ),
        )
    finally:
        loop.close()
