"""Use case: get Mnemosyne its Gaia service credential and say when it is there (decision D-009).

The fixed MNEMOSYNE_GAIA_CLIENT_ID/SECRET win when set (`fixed`: the Gaia gateway already holds them). Otherwise
the stored credential is used, and only when there is none does the service enroll. A delivered credential is handed
on (`on_ready`) before it is saved, and a failed save is retried in the background, so a disk problem never leads to
a second enrollment while the service runs.
`wait_ready()` lets the scheduler start only once the credential exists; `state` is what GET /health reports.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Protocol

from app.domain.service_credential import ServiceCredential
from app.services.health_check import IdentityState

logger = logging.getLogger(__name__)

Sleeper = Callable[[float], Awaitable[None]]


class CredentialStore(Protocol):
    """Where the enrolled credential is kept; FileServiceCredentialStore is the implementation."""

    def load(self) -> ServiceCredential | None: ...

    def save(self, credential: ServiceCredential) -> None: ...


class CredentialSource(Protocol):
    """How a credential is obtained when none is stored; Enroller is the implementation."""

    async def enroll(self) -> ServiceCredential: ...


class ServiceIdentity:
    """Owns the background task that resolves the credential, and the state it is in."""

    def __init__(
        self,
        on_ready: Callable[[ServiceCredential], None],
        *,
        fixed: bool = False,
        store: CredentialStore | None = None,
        enroller: CredentialSource | None = None,
        retry_seconds: float = 30.0,
        sleeper: Sleeper = asyncio.sleep,
    ) -> None:
        self._on_ready = on_ready
        self._store = store
        self._enroller = enroller
        self._retry_seconds = retry_seconds
        self._sleeper = sleeper
        self._ready = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        if fixed:
            self._state: IdentityState = "ready"
            self._ready.set()
        elif store is not None and enroller is not None:
            self._state = "pending"
        else:
            self._state = "not_configured"

    @property
    def state(self) -> IdentityState:
        return self._state

    async def wait_ready(self) -> None:
        await self._ready.wait()

    def start(self) -> None:
        if self._state == "pending" and self._task is None:
            self._task = asyncio.create_task(self.run(), name="mnemosyne-identity")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def run(self) -> None:
        if self._store is None or self._enroller is None:
            return
        try:
            stored = self._store.load()
        except Exception:
            # Enrolling again would leave a second service client in Gaia; the operator decides.
            logger.exception(
                "The stored Gaia service credential cannot be read; fix the credential keys, or delete the file to "
                "enroll again"
            )
            self._state = "failed"
            return
        if stored is not None:
            logger.info("Using the stored Gaia service credential for %s", stored.client_id)
            self._become_ready(stored)
            return
        try:
            credential = await self._enroller.enroll()
            self._become_ready(credential)
        except Exception:
            # The enroller retries every Gaia error itself; anything else is a bug that must not hang in "pending".
            logger.exception("Enrolling Mnemosyne with Gaia failed unexpectedly")
            self._state = "failed"
            return
        await self._save(self._store, credential)

    def _become_ready(self, credential: ServiceCredential) -> None:
        self._on_ready(credential)
        self._state = "ready"
        self._ready.set()

    async def _save(self, store: CredentialStore, credential: ServiceCredential) -> None:
        while True:
            try:
                store.save(credential)
            except Exception as error:
                logger.error(
                    "Saving the Gaia service credential failed (%s); retrying in %ss",
                    type(error).__name__,
                    self._retry_seconds,
                )
                await self._sleeper(self._retry_seconds)
            else:
                return
