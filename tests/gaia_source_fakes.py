"""A fake Gaia for the source sync: records and Projectai rows kept in memory, listed as the gateway lists them."""

from app.adapters.gaia_gateway import ChangeCursor, ChangedRecord, GaiaAiProject


class FakeGaia:
    """Lists the records at or after the cursor's dateModified in (dateModified, id) order, as the gateway does."""

    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ChangedRecord] = {}
        self.ai: list[GaiaAiProject] = []
        self.reads: list[tuple[str, ChangeCursor | None]] = []

    def enable(self, project_id: str, enabled: bool = True) -> None:
        self.ai = [row for row in self.ai if row.project_id != project_id]
        self.ai.append(GaiaAiProject(f"ai-{project_id}", project_id, enabled, False, "2026-12-01 00:00:00"))

    def put(
        self,
        resource: str,
        record_id: str,
        modified: str,
        *,
        project: str | None = "p1",
        parent: str | None = None,
        deleted: bool = False,
        **fields: str,
    ) -> None:
        self.records[(resource, record_id)] = ChangedRecord(
            resource, record_id, project, parent, modified, deleted, dict(fields)
        )

    async def list_changed(
        self, resource: str, since: ChangeCursor | None = None, overlap_seconds: int = 0
    ) -> list[ChangedRecord]:
        self.reads.append((resource, since))
        rows = [r for (kind, _), r in self.records.items() if kind == resource]
        if since is not None:
            rows = [r for r in rows if r.date_modified >= since.date_modified]
        return sorted(rows, key=lambda r: (r.date_modified, r.id))

    async def list_ai_projects(self) -> list[GaiaAiProject]:
        return list(self.ai)
