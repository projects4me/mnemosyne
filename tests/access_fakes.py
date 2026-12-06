"""Fakes behind the Gaia gateway interface for the access and registry tests."""

from collections.abc import Iterable

from app.adapters.gaia_errors import GaiaError, GaiaUnavailable
from app.adapters.gaia_gateway import GaiaProject, GaiaRepository, Introspection


class FakeGateway:
    """Answers introspection from a token table and lists from fixed records; `down` makes every call fail."""

    def __init__(self) -> None:
        self.tokens: dict[str, Introspection] = {}
        self.repositories: list[GaiaRepository] = []
        self.projects: list[GaiaProject] = []
        self.introspections: list[str] = []
        self.down: GaiaError | None = None

    def fail_with(self, error: GaiaError | None = None) -> None:
        self.down = error or GaiaUnavailable("Gaia could not be reached")

    async def introspect(self, token: str) -> Introspection:
        self.introspections.append(token)
        if self.down is not None:
            raise self.down
        return self.tokens.get(token, Introspection(active=False))

    async def list_repositories(self) -> list[GaiaRepository]:
        if self.down is not None:
            raise self.down
        return list(self.repositories)

    async def list_projects(self) -> list[GaiaProject]:
        if self.down is not None:
            raise self.down
        return list(self.projects)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def member(
    *project_ids: str,
    actor_type: str = "user",
    sub: str = "u1",
    readable: dict[str, frozenset[str]] | None = None,
) -> Introspection:
    return Introspection(active=True, actor_type=actor_type, sub=sub, project_ids=project_ids, readable=readable or {})


class FakeAiProjects:
    """The Projectai switches: the projects listed in `enabled` have AI on, every other project has it off."""

    def __init__(self, *enabled: str) -> None:
        self.enabled = frozenset(enabled)

    def ai_enabled_among(self, project_ids: Iterable[str]) -> frozenset[str]:
        return self.enabled & frozenset(project_ids)


# One workspace w1 with projects p1 and p2, another workspace w2 with p3.
PROJECTS = [GaiaProject("p1", "w1"), GaiaProject("p2", "w1"), GaiaProject("p3", "w2")]
REPOSITORIES = [
    GaiaRepository("r-p1", "w1", "p1", "https://git.test/p1.git", "main"),
    GaiaRepository("r-p2", "w1", "p2", "https://git.test/p2.git", "dev"),
    GaiaRepository("r-w1", "w1", None, "https://git.test/w1.git", "main"),
    GaiaRepository("r-p3", "w2", "p3", "https://git.test/p3.git", "main"),
    GaiaRepository("r-w2", "w2", None, "https://git.test/w2.git", "main"),
]
