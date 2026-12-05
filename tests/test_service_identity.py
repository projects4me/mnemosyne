import asyncio
import json
import logging
import os
import stat
import sys
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.adapters.gaia_auth import GaiaAuth
from app.adapters.gaia_client import GaiaClient
from app.config import Settings
from app.domain.service_credential import ServiceCredential
from app.factories.gaia import build_gaia_client
from app.factories.identity import build_service_identity, enrollment_enabled, fixed_credential_set
from app.factories.schedule import scheduler_configured
from app.main import create_app
from app.repositories.service_credential_file import FILE_NAME, CredentialFileError, FileServiceCredentialStore
from app.security.secret import Secret
from app.security.secret_box import CredentialDecryptionError, CredentialKeyError
from app.services.health_check import HealthCheck, IdentityState
from app.services.service_identity import ServiceIdentity
from tests.credential_helpers import box_with, keys_spec, new_key
from tests.enrollment_fakes import BASE, CLIENT_ID, CLIENT_SECRET, ENROLLMENT_TOKEN, FakeEnrollmentGaia, Sleeps

KEY = new_key()
OLD_KEY = new_key()


def credential(service_client_id: str | None = "sc-0001") -> ServiceCredential:
    return ServiceCredential(CLIENT_ID, Secret(CLIENT_SECRET), service_client_id)


def store_in(tmp_path: Path, current: str = "k1", **keys: bytes) -> FileServiceCredentialStore:
    return FileServiceCredentialStore(tmp_path / "data" / FILE_NAME, box_with(current, **(keys or {"k1": KEY})))


def settings_for(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "gaia_url": BASE,
        "credential_keys": SecretStr(keys_spec(k1=KEY)),
        "credential_key_id": "k1",
        "data_dir": tmp_path / "data",
        "gaia_enrollment_token": SecretStr(ENROLLMENT_TOKEN),
    }
    values.update(overrides)
    return Settings(_env_file=None).model_copy(update=values)


# --- the credential file ---


def test_a_saved_credential_loads_back_and_the_file_holds_no_secret(tmp_path: Path) -> None:
    store = store_in(tmp_path)

    store.save(credential())

    assert store.load() == credential()
    raw = store.path.read_text(encoding="utf-8")
    assert CLIENT_SECRET not in raw
    assert json.loads(raw)["clientId"] == CLIENT_ID
    assert [p.name for p in store.path.parent.iterdir()] == [FILE_NAME]


@pytest.mark.skipif(sys.platform == "win32", reason="file modes are POSIX")
def test_the_credential_file_is_readable_by_the_service_only(tmp_path: Path) -> None:
    store = store_in(tmp_path)

    store.save(credential())

    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600


def test_a_missing_file_means_no_credential(tmp_path: Path) -> None:
    assert store_in(tmp_path).load() is None


def test_a_credential_without_a_service_client_id_round_trips(tmp_path: Path) -> None:
    store = store_in(tmp_path)

    store.save(credential(None))

    assert store.load() == credential(None)


def test_a_credential_sealed_with_an_older_key_is_sealed_again_with_the_current_one(tmp_path: Path) -> None:
    store_in(tmp_path, "old", old=OLD_KEY).save(credential())
    rotated = store_in(tmp_path, "k1", old=OLD_KEY, k1=KEY)

    assert rotated.load() == credential()

    assert json.loads(rotated.path.read_text(encoding="utf-8"))["secret"]["keyId"] == "k1"
    assert store_in(tmp_path, "k1", k1=KEY).load() == credential()


def test_a_failed_re_seal_still_returns_the_credential(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store_in(tmp_path, "old", old=OLD_KEY).save(credential())
    rotated = store_in(tmp_path, "k1", old=OLD_KEY, k1=KEY)

    def broken_replace(_src: str, _dst: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(os, "replace", broken_replace)

    assert rotated.load() == credential()
    assert json.loads(rotated.path.read_text(encoding="utf-8"))["secret"]["keyId"] == "old"


def test_a_file_sealed_with_an_unknown_key_does_not_load(tmp_path: Path) -> None:
    store_in(tmp_path, "old", old=OLD_KEY).save(credential())

    with pytest.raises(CredentialKeyError):
        store_in(tmp_path).load()


def test_a_tampered_client_id_does_not_open_the_secret(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.save(credential())
    document = json.loads(store.path.read_text(encoding="utf-8"))
    document["clientId"] = "someone-else"
    store.path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(CredentialDecryptionError):
        store.load()


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        "{}",
        '{"clientId": "c", "secret": {"keyId": "k1", "nonce": "!!", "ciphertext": "AA=="}}',
        '{"clientId": "", "secret": {"keyId": "k1", "nonce": "AA==", "ciphertext": "AA=="}}',
        '{"clientId": "c", "serviceClientId": 7, "secret": {"keyId": "k1", "nonce": "AA==", "ciphertext": "AA=="}}',
    ],
)
def test_an_unreadable_file_raises_a_credential_file_error(tmp_path: Path, content: str) -> None:
    store = store_in(tmp_path)
    store.path.parent.mkdir(parents=True)
    store.path.write_text(content, encoding="utf-8")

    with pytest.raises(CredentialFileError) as raised:
        store.load()

    assert content not in str(raised.value) or len(content) < 3


def test_a_path_that_cannot_be_read_raises_a_credential_file_error(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.path.mkdir(parents=True)

    with pytest.raises(CredentialFileError):
        store.load()


def test_a_failed_save_leaves_no_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = store_in(tmp_path)

    def broken_replace(_src: str, _dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError):
        store.save(credential())

    assert list(store.path.parent.iterdir()) == []
    assert "FileServiceCredentialStore" in repr(store)


# --- the identity use case ---


class FakeEnroller:
    def __init__(self) -> None:
        self.calls = 0

    async def enroll(self) -> ServiceCredential:
        self.calls += 1
        return credential()


class FlakyStore:
    def __init__(self, failures: int, stored: ServiceCredential | None = None, broken: bool = False) -> None:
        self.failures = failures
        self.stored = stored
        self.broken = broken
        self.saved: list[ServiceCredential] = []

    def load(self) -> ServiceCredential | None:
        if self.broken:
            raise CredentialFileError("unreadable")
        return self.stored

    def save(self, value: ServiceCredential) -> None:
        if self.failures:
            self.failures -= 1
            raise OSError("disk full")
        self.saved.append(value)


async def test_fixed_credentials_are_ready_at_once_and_never_enroll() -> None:
    enroller = FakeEnroller()
    identity = ServiceIdentity(lambda _c: None, fixed=True, store=FlakyStore(0), enroller=enroller)

    identity.start()
    await asyncio.wait_for(identity.wait_ready(), 1)
    await identity.stop()

    assert identity.state == "ready"
    assert enroller.calls == 0


async def test_without_a_store_or_enroller_the_identity_is_not_configured() -> None:
    identity = ServiceIdentity(lambda _c: None)

    identity.start()
    await identity.run()
    await identity.stop()

    assert identity.state == "not_configured"


async def test_a_stored_credential_is_used_without_enrolling() -> None:
    enroller = FakeEnroller()
    received: list[ServiceCredential] = []
    identity = ServiceIdentity(received.append, store=FlakyStore(0, stored=credential()), enroller=enroller)

    await identity.run()

    assert (identity.state, received, enroller.calls) == ("ready", [credential()], 0)


async def test_an_enrolled_credential_is_handed_on_then_saved_with_retries() -> None:
    store = FlakyStore(failures=2)
    received: list[ServiceCredential] = []
    sleeps = Sleeps()
    identity = ServiceIdentity(received.append, store=store, enroller=FakeEnroller(), retry_seconds=7, sleeper=sleeps)
    assert identity.state == "pending"

    await identity.run()

    assert identity.state == "ready"
    assert received == [credential()]
    assert store.saved == [credential()]
    assert sleeps.waits == [7, 7]


class BrokenEnroller:
    async def enroll(self) -> ServiceCredential:
        raise ValueError("bug")


async def test_an_unexpected_enrollment_error_fails_instead_of_hanging(caplog: pytest.LogCaptureFixture) -> None:
    identity = ServiceIdentity(lambda _c: None, store=FlakyStore(0), enroller=BrokenEnroller())

    await identity.run()

    assert identity.state == "failed"
    assert "failed unexpectedly" in caplog.text


async def test_an_unreadable_stored_credential_fails_without_enrolling(caplog: pytest.LogCaptureFixture) -> None:
    enroller = FakeEnroller()
    identity = ServiceIdentity(lambda _c: None, store=FlakyStore(0, broken=True), enroller=enroller)

    await identity.run()

    assert (identity.state, enroller.calls) == ("failed", 0)
    assert "delete the file to enroll again" in caplog.text


async def test_stop_cancels_a_pending_enrollment() -> None:
    class Hanging:
        async def enroll(self) -> ServiceCredential:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    identity = ServiceIdentity(lambda _c: None, store=FlakyStore(0), enroller=Hanging())
    identity.start()
    identity.start()
    await asyncio.sleep(0)

    await identity.stop()

    assert identity.state == "pending"


# --- wiring: settings, the Gaia client and restarts ---


def test_fixed_settings_win_over_enrollment(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, gaia_client_id="fixed-id", gaia_client_secret=SecretStr("fixed-secret"))

    assert fixed_credential_set(settings)
    assert not enrollment_enabled(settings)
    assert build_service_identity(settings, build_gaia_client(settings)).state == "ready"


@pytest.mark.parametrize(
    "overrides",
    [{"gaia_enroll": False}, {"gaia_url": ""}, {"credential_keys": None}, {"credential_key_id": None}],
)
def test_enrollment_needs_gaia_the_keys_and_no_opt_out(tmp_path: Path, overrides: dict[str, object]) -> None:
    settings = settings_for(tmp_path, **overrides)

    assert not enrollment_enabled(settings)
    assert build_service_identity(settings, build_gaia_client(settings)).state == "not_configured"


def test_the_scheduler_is_configured_for_enrollment_without_a_fixed_client(tmp_path: Path) -> None:
    with_db = {"database_url": "postgresql+psycopg://u:p@127.0.0.1:1/none"}

    assert scheduler_configured(settings_for(tmp_path, **with_db))
    assert not scheduler_configured(settings_for(tmp_path, gaia_enroll=False, **with_db))
    assert scheduler_configured(settings_for(tmp_path, gaia_enroll=False, gaia_client_id="id", **with_db))


async def test_enrollment_then_a_restart_reuses_the_stored_credential(tmp_path: Path) -> None:
    gaia = FakeEnrollmentGaia()
    transport = httpx.MockTransport(gaia)
    settings = settings_for(tmp_path)

    http = httpx.AsyncClient(transport=transport)
    client = GaiaClient(http, GaiaAuth(http, settings.gaia_url, settings.gaia_client_id, ""))
    identity = build_service_identity(settings, client, transport)
    await identity.run()
    await client.introspect("caller-token")
    await client.aclose()

    assert identity.state == "ready"
    assert gaia.sign_ins[0]["client_id"] == CLIENT_ID
    assert gaia.sign_ins[0]["client_secret"] == CLIENT_SECRET
    assert (tmp_path / "data" / FILE_NAME).exists()

    restarted = FakeEnrollmentGaia()
    again = build_service_identity(settings, build_gaia_client(settings), httpx.MockTransport(restarted))
    await again.run()

    assert again.state == "ready"
    assert restarted.requests == []


# --- health ---


class StaticIdentity:
    def __init__(self, state: IdentityState) -> None:
        self.state = state


@pytest.mark.parametrize(("state", "status"), [("pending", "ok"), ("ready", "ok"), ("failed", "degraded")])
def test_health_reports_the_identity_state(state: IdentityState, status: str) -> None:
    report = HealthCheck(None, identity=StaticIdentity(state)).report()

    assert (report.status, report.gaia_identity) == (status, state)


async def test_the_app_answers_health_while_enrollment_is_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    for name in ("MNEMOSYNE_DATABASE_URL", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    settings = settings_for(
        tmp_path, gaia_url="http://127.0.0.1:1", database_url="postgresql+psycopg://u:p@127.0.0.1:1/none"
    )
    app = create_app(settings)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        body = (await client.get("/health")).json()

    assert body["gaiaIdentity"] == "pending"
    assert ENROLLMENT_TOKEN not in caplog.text
