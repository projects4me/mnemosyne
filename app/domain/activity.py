"""What the scheduled poll and build did last, per repository; shown by /health and used to find overdue builds."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RepositoryActivity:
    """The last poll and the last build of one repository; every field is None until it happened."""

    repository_id: str
    last_polled_at: datetime | None = None
    last_poll_error: str | None = None
    last_build_at: datetime | None = None  # when the latest build, whatever its outcome, started
    last_build_status: str | None = None  # running, succeeded or failed
    full_build_requested: bool = False
