"""The scheduler loop with a fake clock, fake jobs and a fake sleeper: no real time passes."""

import asyncio
from datetime import UTC, datetime, time, timedelta

from app.services.schedule import Scheduler, latest_slot, next_slot

AT_0200 = time(2, 0)


def utc(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class Jobs:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.slots: list[datetime] = []
        self.fail: set[str] = set()

    async def _do(self, name: str) -> None:
        self.calls.append(name)
        if name in self.fail:
            raise RuntimeError(name)

    async def sync_registry(self) -> None:
        await self._do("sync")

    async def poll(self) -> None:
        await self._do("poll")

    async def build_requested(self) -> None:
        await self._do("requested")

    async def build_nightly(self, slot: datetime) -> None:
        self.slots.append(slot)
        await self._do("nightly")


async def no_sleep(_seconds: float) -> None:
    return None


def test_slots_across_midnight() -> None:
    assert latest_slot(utc(5, 23, 59), AT_0200) == utc(5, 2)
    assert next_slot(utc(5, 23, 59), AT_0200) == utc(6, 2)
    assert latest_slot(utc(6, 1, 59), AT_0200) == utc(5, 2)
    assert latest_slot(utc(6, 2), AT_0200) == utc(6, 2)
    assert next_slot(utc(6, 2), AT_0200) == utc(7, 2)
    just_after_midnight = time(0, 10)
    assert next_slot(utc(5, 23, 59), just_after_midnight) == utc(6, 0, 10)
    assert latest_slot(utc(6, 0, 5), just_after_midnight) == utc(5, 0, 10)


def test_the_sleep_is_the_poll_interval_or_the_time_to_the_next_slot() -> None:
    scheduler = Scheduler(Jobs(), 300, AT_0200, Clock(utc(5, 12)), no_sleep)
    assert scheduler.seconds_until_next_tick() == 300
    close = Scheduler(Jobs(), 300, AT_0200, Clock(utc(6, 1, 58)), no_sleep)
    assert close.seconds_until_next_tick() == 120
    on_the_slot = Scheduler(Jobs(), 300, AT_0200, Clock(utc(6, 2)), no_sleep)
    assert on_the_slot.seconds_until_next_tick() == 300


async def test_a_tick_runs_the_jobs_in_order_and_the_nightly_slot_once() -> None:
    jobs, clock = Jobs(), Clock(utc(5, 12))
    scheduler = Scheduler(jobs, 300, AT_0200, clock, no_sleep)

    await scheduler.tick()
    await scheduler.tick()

    assert jobs.calls == ["sync", "poll", "requested", "nightly", "sync", "poll", "requested"]
    assert jobs.slots == [utc(5, 2)]


async def test_a_missed_nightly_run_happens_once_on_start_and_the_next_slot_runs_again() -> None:
    jobs, clock = Jobs(), Clock(utc(5, 23, 0))  # the service was down at 02:00
    scheduler = Scheduler(jobs, 300, AT_0200, clock, no_sleep)

    await scheduler.tick()
    clock.now = utc(6, 2, 1)
    await scheduler.tick()
    await scheduler.tick()

    assert jobs.slots == [utc(5, 2), utc(6, 2)]


async def test_a_failing_job_is_logged_and_does_not_stop_the_others_or_the_loop() -> None:
    jobs, clock = Jobs(), Clock(utc(5, 12))
    jobs.fail = {"sync", "poll"}
    scheduler = Scheduler(jobs, 300, AT_0200, clock, no_sleep)

    await scheduler.tick()

    assert jobs.calls == ["sync", "poll", "requested", "nightly"]


async def test_a_failed_nightly_run_is_retried_on_the_next_tick() -> None:
    jobs, clock = Jobs(), Clock(utc(5, 12))
    jobs.fail = {"nightly"}
    scheduler = Scheduler(jobs, 300, AT_0200, clock, no_sleep)

    await scheduler.tick()
    jobs.fail = set()
    await scheduler.tick()
    await scheduler.tick()

    assert jobs.slots == [utc(5, 2), utc(5, 2)]


async def test_stop_cancels_the_loop_and_waits_for_it() -> None:
    jobs, clock = Jobs(), Clock(utc(5, 12))
    slept: list[float] = []
    release = asyncio.Event()

    async def sleeper(seconds: float) -> None:
        slept.append(seconds)
        await release.wait()

    scheduler = Scheduler(jobs, 300, AT_0200, clock, sleeper)
    scheduler.start()
    scheduler.start()  # a second start does not run a second loop
    while not slept:
        await asyncio.sleep(0)

    await scheduler.stop()
    await scheduler.stop()

    assert slept == [300]
    assert jobs.calls.count("sync") == 1
    assert scheduler._task is None


async def test_the_loop_keeps_ticking_until_stopped() -> None:
    jobs, clock = Jobs(), Clock(utc(5, 12))
    ticks = 0

    async def sleeper(_seconds: float) -> None:
        nonlocal ticks
        ticks += 1
        clock.now += timedelta(seconds=300)
        await asyncio.sleep(0)

    scheduler = Scheduler(jobs, 300, AT_0200, clock, sleeper)
    scheduler.start()
    while ticks < 3:
        await asyncio.sleep(0)
    await scheduler.stop()

    assert jobs.calls.count("poll") >= 3
