"""D-006's invariant, property-tested: after any sequence of changes, polls and builds, the incremental store equals a
full rebuild at the same commit (files, facts by identity with their evidence, conventions, and the claims of the
decision records, whose subjects depend on the models the repository has).

A temporary git repository is seeded from the corpus; hypothesis adds, modifies, deletes and renames model metadata,
SQL and decision files (and files no parser reads), commits, polls and builds in between. After each incremental
build a full rebuild runs in a savepoint (the second store) and is rolled back once compared.
"""

import shutil
import tempfile
import uuid
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, precondition, rule, run_state_machine_as_test
from sqlalchemy import Engine

from app.services.builder import BuildStatus
from tests.build_helpers import BuildBench
from tests.corpus_helpers import SOURCES
from tests.git_helpers import Origin

FIXTURES = Path(__file__).resolve().parent / "fixtures"

CONTENTS: tuple[bytes, ...] = (
    *((SOURCES / f"app/metadata/model/{name}.php").read_bytes() for name in ("Vote", "Membership", "Scheduletick")),
    (SOURCES / "db/manual/workspaces_default.sql").read_bytes(),
    (SOURCES / "docs/architecture/rbac/decisions.md").read_bytes(),
    (SOURCES / "docs/architecture/docs/decisions.md").read_bytes(),
    (FIXTURES / "metadata/truncated.php").read_bytes(),
    (FIXTURES / "metadata/two_models.php").read_bytes(),
    (FIXTURES / "sql/mixed_ddl_dml.sql").read_bytes(),
    (FIXTURES / "adr/broken_row.md").read_bytes(),
    (FIXTURES / "adr/claims.md").read_bytes(),
)
PATHS = (
    "app/metadata/model/Alpha.php",
    "app/metadata/model/Beta.php",
    "app/metadata/model/Gamma.php",
    "app/metadata/model/Delta.php",
    "db/manual/a.sql",
    "db/manual/2026/b.sql",
    "docs/architecture/decisions.md",
    "docs/architecture/rbac/decisions.md",
    "notes/model.php",
    "attic/decisions.md",
)
SEED = {PATHS[0]: 0, PATHS[1]: 1, PATHS[2]: 2, PATHS[4]: 3, PATHS[6]: 10, PATHS[7]: 4}

contents = st.integers(min_value=0, max_value=len(CONTENTS) - 1)
paths = st.sampled_from(PATHS)


# 200 examples in all, as ten runs the workers can take in parallel. Each run draws its own random seed, as
# before (Hypothesis prints a @seed to reproduce a failure).
SHARDS = 10
EXAMPLES_PER_SHARD = 20


class IncrementalEqualsFull(RuleBasedStateMachine):
    def __init__(self, engine: Engine) -> None:
        super().__init__()
        self.directory = Path(tempfile.mkdtemp(prefix="mnemosyne-build-"))
        self.files: dict[str, int] = {}
        # One short transaction per example, rolled back at teardown: a single transaction for all examples would
        # pile up thousands of savepoints (subtransactions), which slows every Postgres query down.
        self.connection = engine.connect()
        self.transaction = self.connection.begin()
        self.bench = BuildBench.create(
            self.connection, Origin(self.directory / "origin"), self.directory / "data", f"repo-{uuid.uuid4().hex[:12]}"
        )

    def teardown(self) -> None:
        self.transaction.rollback()
        self.connection.close()
        shutil.rmtree(self.directory, ignore_errors=True)

    def _put(self, path: str, content: int) -> None:
        target = self.bench.origin.path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(CONTENTS[content])
        self.files[path] = content

    def _build_and_compare(self) -> None:
        outcome = self.bench.incremental()
        assert outcome.status in (BuildStatus.SUCCEEDED, BuildStatus.UP_TO_DATE), outcome.error
        assert self.bench.snapshot() == self.bench.full_rebuild_snapshot()

    @initialize()
    def seed(self) -> None:
        for path, content in SEED.items():
            self._put(path, content)
        self.bench.origin.commit("seed")
        self.bench.poll()
        self._build_and_compare()

    @rule(path=paths, content=contents)
    def write(self, path: str, content: int) -> None:
        """Adds a file or modifies one (writing the same content again is no change)."""
        self._put(path, content)

    @precondition(lambda self: bool(self.files))
    @rule(data=st.data())
    def delete(self, data: st.DataObject) -> None:
        path = data.draw(st.sampled_from(sorted(self.files)))
        (self.bench.origin.path / path).unlink()
        del self.files[path]

    @precondition(lambda self: bool(self.files) and len(self.files) < len(PATHS))
    @rule(data=st.data())
    def rename(self, data: st.DataObject) -> None:
        old = data.draw(st.sampled_from(sorted(self.files)))
        new = data.draw(st.sampled_from(sorted(set(PATHS) - self.files.keys())))
        # Committed with `git add --all`: git sees a rename whenever the content is unchanged.
        target = self.bench.origin.path / new
        target.parent.mkdir(parents=True, exist_ok=True)
        (self.bench.origin.path / old).rename(target)
        self.files[new] = self.files.pop(old)

    @rule()
    def commit_and_poll(self) -> None:
        """Journals the changes without building, so one build may consume several polls."""
        self.bench.origin.commit()
        self.bench.poll()

    @rule()
    def commit_poll_and_build(self) -> None:
        self.bench.origin.commit()
        self.bench.poll()
        self._build_and_compare()

    @rule()
    def build(self) -> None:
        self._build_and_compare()


@pytest.mark.integration
@pytest.mark.parametrize("shard", range(SHARDS))
def test_an_incremental_build_always_equals_a_full_rebuild(migrated_engine: Engine, shard: int) -> None:
    # shard only makes the parametrized cases; each case runs EXAMPLES_PER_SHARD fresh examples.
    run_state_machine_as_test(
        lambda: IncrementalEqualsFull(migrated_engine),
        settings=settings(
            max_examples=EXAMPLES_PER_SHARD,
            stateful_step_count=8,
            deadline=None,
            database=None,
            suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
        ),
    )
