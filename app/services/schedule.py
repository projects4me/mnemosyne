"""Use case: run the registry sync, the poller and the nightly build on a timer inside the service (no cron).

One loop. Every tick it syncs the registry, polls, and builds at once the repositories a poll asked a full build of;
once per nightly slot (MNEMOSYNE_BUILD_AT, UTC) it builds the repositories no build started in since that slot, so a
run missed while the service was down happens once on start. The clock and the sleeper are injected. A failing job
is logged and never stops the loop; cancelling the task (`stop`) ends it.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta
from typing import Protocol

from app.services.registry_sync import utc_now

logger = logging.getLogger(__name__)

Sleeper = Callable[[float], Awaitable[None]]


class ScheduledJobs(Protocol):
    """What one tick does; `Maintenance` is the implementation."""

    async def sync_registry(self) -> None: ...

    async def poll(self) -> None: ...

    async def build_requested(self) -> None: ...

    async def build_nightly(self, slot: datetime) -> None: ...


def latest_slot(now: datetime, build_at: time) -> datetime:
    """The most recent nightly slot at or before `now` (UTC, so a day always has exactly one)."""
    today = datetime.combine(now.astimezone(UTC).date(), build_at, tzinfo=UTC)
    return today if today <= now else today - timedelta(days=1)


def next_slot(now: datetime, build_at: time) -> datetime:
    """The first nightly slot after `now`."""
    return latest_slot(now, build_at) + timedelta(days=1)


class Scheduler:
    """Runs the jobs on the poll interval and the nightly slot."""

    def __init__(
        self,
        jobs: ScheduledJobs,
        poll_seconds: float,
        build_at: time,
        clock: Callable[[], datetime] = utc_now,
        sleeper: Sleeper = asyncio.sleep,
    ) -> None:
        self._jobs = jobs
        self._poll_seconds = poll_seconds
        self._build_at = build_at
        self._clock = clock
        self._sleeper = sleeper
        self._done_slot: datetime | None = None
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run(), name="mnemosyne-scheduler")

    async def stop(self) -> None:
        """Cancels the loop and waits until it has ended."""
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def run(self) -> None:
        while True:
            await self.tick()
            await self._sleeper(self.seconds_until_next_tick())

    async def tick(self) -> None:
        await self._guarded("registry sync", self._jobs.sync_registry())
        await self._guarded("poll", self._jobs.poll())
        await self._guarded("requested builds", self._jobs.build_requested())
        slot = latest_slot(self._clock(), self._build_at)
        if slot != self._done_slot and await self._guarded("nightly build", self._jobs.build_nightly(slot)):
            self._done_slot = slot

    def seconds_until_next_tick(self) -> float:
        """The poll interval, shortened so the loop wakes at the next nightly slot."""
        now = self._clock()
        until_slot = (next_slot(now, self._build_at) - now).total_seconds()
        return max(0.0, min(self._poll_seconds, until_slot))

    @staticmethod
    async def _guarded(name: str, job: Awaitable[None]) -> bool:
        try:
            await job
        except Exception:  # a failing job must not stop the loop; the next tick retries
            logger.exception("Scheduled %s failed", name)
            return False
        return True
