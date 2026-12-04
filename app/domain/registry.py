"""Value types of the repository registry, shared by the sync use case and the store."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SyncReport:
    """Which repository ids a sync added, changed (any mirrored field) and removed."""

    added: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
