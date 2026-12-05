import logging

import httpx
import pytest

from app.adapters.gaia_enrollment import GaiaEnrollmentClient
from app.adapters.gaia_errors import GaiaAuthError, GaiaConfigError, GaiaRequestRejected, GaiaUnavailable
from app.log_setup import configure_logging
from app.security.secret import Secret
from app.services.enrollment import REQUEST_LIFETIME_SECONDS, Enroller
from tests.enrollment_fakes import (
    BASE,
    CLIENT_ID,
    CLIENT_SECRET,
    ENROLLMENT_TOKEN,
    POLL_TOKEN,
    SERVICE_CLIENT_ID,
    USER_CODE,
    Clock,
    FakeEnrollmentGaia,
    Handler,
    Sleeps,
    delivered,
    polled,
    unreachable,
)


def client_for(gaia: FakeEnrollmentGaia, base: str = BASE) -> GaiaEnrollmentClient:
    return GaiaEnrollmentClient(base + "/", 5.0, httpx.MockTransport(gaia))


def enroller_for(
    gaia: FakeEnrollmentGaia, token: str | None = None, clock: Clock | None = None, sleeps: Sleeps | None = None
) -> Enroller:
    clock = clock or Clock()
    return Enroller(
        client_for(gaia),
        "Mnemosyne",
        Secret(token) if token else None,
        poll_seconds=5.0,
        retry_seconds=30.0,
        clock=clock,
        sleeper=sleeps or Sleeps(clock),
    )


# --- the HTTP gateway ---


async def test_request_enrollment_posts_the_kind_name_and_token_and_reads_the_request() -> None:
    gaia = FakeEnrollmentGaia()

    request = await client_for(gaia).request_enrollment("Mnemosyne", "mnemosyne", Secret(ENROLLMENT_TOKEN))

    assert gaia.enrollment_bodies == [
        {
            "data": {
                "type": "serviceenrollment",
                "attributes": {"name": "Mnemosyne", "kind": "mnemosyne", "enrollmentToken": ENROLLMENT_TOKEN},
            }
        }
    ]
    assert str(gaia.requests[0].url) == BASE + "/api/v1/serviceenrollment"
    assert (request.id, request.status, request.user_code) == ("enr-1", "approved", USER_CODE)
    assert request.poll_token.reveal() == POLL_TOKEN
    assert POLL_TOKEN not in repr(request)


async def test_request_enrollment_without_a_token_sends_no_token() -> None:
    gaia = FakeEnrollmentGaia()

    request = await client_for(gaia).request_enrollment("Mnemosyne", "mnemosyne", None)

    assert "enrollmentToken" not in gaia.enrollment_bodies[0]["data"]["attributes"]
    assert request.status == "pending"


async def test_poll_sends_the_poll_token_and_returns_the_delivered_credential() -> None:
    gaia = FakeEnrollmentGaia()

    poll = await client_for(gaia).poll_enrollment("enr-1", Secret(POLL_TOKEN))

    sent = gaia.requests[0]
    assert sent.url.path == "/api/v1/serviceenrollment/enr-1"
    assert sent.url.params["pollToken"] == POLL_TOKEN
    assert sent.headers["Cache-Control"] == "no-store"
    assert poll.status == "delivered"
    assert poll.credential is not None
    assert (poll.credential.client_id, poll.credential.service_client_id) == (CLIENT_ID, SERVICE_CLIENT_ID)
    assert poll.credential.client_secret.reveal() == CLIENT_SECRET
    assert CLIENT_SECRET not in repr(poll)


async def test_a_pending_poll_has_no_credential() -> None:
    gaia = FakeEnrollmentGaia()
    gaia.poll_answers = [polled("pending")]

    poll = await client_for(gaia).poll_enrollment("enr-1", Secret(POLL_TOKEN))

    assert (poll.status, poll.credential) == ("pending", None)


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(201, json={"data": {"id": "enr-1", "attributes": {}}}), GaiaUnavailable),
        (httpx.Response(201, json={"data": []}), GaiaUnavailable),
        (httpx.Response(200, text="not json"), GaiaUnavailable),
        (httpx.Response(503), GaiaUnavailable),
        (httpx.Response(400, json={"errors": []}), GaiaRequestRejected),
        (httpx.Response(403), GaiaAuthError),
        (unreachable, GaiaUnavailable),
    ],
)
async def test_failed_enrollment_requests_raise_the_gaia_error(
    answer: Handler | httpx.Response, error: type[Exception]
) -> None:
    gaia = FakeEnrollmentGaia()
    gaia.request_answers = [answer]

    with pytest.raises(error) as raised:
        await client_for(gaia).request_enrollment("Mnemosyne", "mnemosyne", Secret(ENROLLMENT_TOKEN))

    assert ENROLLMENT_TOKEN not in str(raised.value)


async def test_a_failed_poll_never_names_the_poll_token() -> None:
    gaia = FakeEnrollmentGaia()
    gaia.poll_answers = [unreachable]

    with pytest.raises(GaiaUnavailable) as raised:
        await client_for(gaia).poll_enrollment("enr-1", Secret(POLL_TOKEN))

    assert POLL_TOKEN not in str(raised.value)


@pytest.mark.parametrize("url", ["", "gaia.test", "ftp://gaia.test"])
async def test_a_gaia_url_without_http_is_a_config_error(url: str) -> None:
    with pytest.raises(GaiaConfigError):
        await client_for(FakeEnrollmentGaia(), url).request_enrollment("Mnemosyne", "mnemosyne", None)


async def test_an_invalid_gaia_url_is_a_config_error() -> None:
    client = client_for(FakeEnrollmentGaia(), "http://\x00")

    with pytest.raises(GaiaConfigError):
        await client.request_enrollment("Mnemosyne", "mnemosyne", None)
    assert repr(client).startswith("GaiaEnrollmentClient(")


# --- the enrollment use case ---


async def test_enroll_with_a_token_is_approved_at_once_and_delivers_on_the_first_poll() -> None:
    gaia = FakeEnrollmentGaia()

    credential = await enroller_for(gaia, ENROLLMENT_TOKEN).enroll()

    assert credential.client_id == CLIENT_ID
    assert credential.client_secret.reveal() == CLIENT_SECRET
    assert credential.service_client_id == SERVICE_CLIENT_ID
    assert len(gaia.enrollment_bodies) == 1
    assert len(gaia.polls) == 1


async def test_enroll_with_approval_logs_the_user_code_and_polls_until_delivered(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gaia = FakeEnrollmentGaia()
    gaia.poll_answers = [polled("pending"), polled("pending"), delivered()]
    sleeps = Sleeps()
    caplog.set_level(logging.INFO)

    credential = await enroller_for(gaia, sleeps=sleeps).enroll()

    assert credential.client_id == CLIENT_ID
    assert len(gaia.polls) == 3
    assert sleeps.waits == [5.0, 5.0]
    assert "enrollmentToken" not in gaia.enrollment_bodies[0]["data"]["attributes"]
    assert sum(USER_CODE in r.getMessage() for r in caplog.records) == 1


async def test_a_refused_enrollment_token_falls_back_to_approval_and_is_never_sent_again() -> None:
    gaia = FakeEnrollmentGaia()
    gaia.request_answers = [httpx.Response(400, json={"errors": [{"code": "invalid_token"}]})]

    credential = await enroller_for(gaia, ENROLLMENT_TOKEN).enroll()

    assert credential.client_id == CLIENT_ID
    attributes = [body["data"]["attributes"] for body in gaia.enrollment_bodies]
    assert [("enrollmentToken" in a) for a in attributes] == [True, False]


async def test_an_enrollment_token_is_kept_when_gaia_never_answered() -> None:
    gaia = FakeEnrollmentGaia()
    gaia.request_answers = [unreachable, httpx.Response(503)]

    credential = await enroller_for(gaia, ENROLLMENT_TOKEN, sleeps=Sleeps()).enroll()

    assert credential.client_id == CLIENT_ID
    attributes = [body["data"]["attributes"] for body in gaia.enrollment_bodies]
    assert [a.get("enrollmentToken") for a in attributes] == [ENROLLMENT_TOKEN] * 3


async def test_gaia_unreachable_is_retried_without_crashing() -> None:
    gaia = FakeEnrollmentGaia()
    gaia.request_answers = [unreachable, httpx.Response(503)]
    gaia.poll_answers = [unreachable, httpx.Response(429), polled("pending"), delivered()]
    sleeps = Sleeps()

    credential = await enroller_for(gaia, sleeps=sleeps).enroll()

    assert credential.client_id == CLIENT_ID
    assert len(gaia.enrollment_bodies) == 3
    assert sleeps.waits == [30.0, 30.0, 5.0, 5.0, 5.0]


async def test_a_refused_request_without_a_token_is_retried() -> None:
    gaia = FakeEnrollmentGaia()
    gaia.request_answers = [httpx.Response(422, json={"errors": []})]
    sleeps = Sleeps()

    credential = await enroller_for(gaia, sleeps=sleeps).enroll()

    assert credential.client_id == CLIENT_ID
    assert sleeps.waits == [30.0]


@pytest.mark.parametrize("status", ["denied", "expired", "delivered"])
async def test_an_ended_request_without_a_credential_files_a_new_one(status: str) -> None:
    gaia = FakeEnrollmentGaia()
    gaia.poll_answers = [polled(status), delivered()]

    credential = await enroller_for(gaia).enroll()

    assert credential.client_id == CLIENT_ID
    assert len(gaia.enrollment_bodies) == 2


async def test_a_refused_poll_ends_the_request_and_files_a_new_one() -> None:
    gaia = FakeEnrollmentGaia()
    gaia.poll_answers = [httpx.Response(404), delivered()]

    credential = await enroller_for(gaia).enroll()

    assert credential.client_id == CLIENT_ID
    assert len(gaia.enrollment_bodies) == 2


async def test_a_request_still_pending_after_its_lifetime_is_given_up() -> None:
    gaia = FakeEnrollmentGaia()
    clock = Clock()
    polls_per_request = int(REQUEST_LIFETIME_SECONDS / 5.0)
    gaia.poll_answers = [polled("pending")] * polls_per_request + [delivered()]

    credential = await enroller_for(gaia, clock=clock).enroll()

    assert credential.client_id == CLIENT_ID
    assert len(gaia.enrollment_bodies) == 2
    assert gaia.requests[-2].method == "POST"


async def test_no_secret_or_token_reaches_the_logs(caplog: pytest.LogCaptureFixture) -> None:
    configure_logging("debug")
    caplog.set_level(logging.DEBUG)
    gaia = FakeEnrollmentGaia()
    gaia.request_answers = [httpx.Response(400), unreachable]
    gaia.poll_answers = [httpx.Response(503), polled("pending"), delivered()]

    await enroller_for(gaia, ENROLLMENT_TOKEN).enroll()

    logged = caplog.text + "".join(str(r.args) for r in caplog.records)
    for value in (CLIENT_SECRET, POLL_TOKEN, ENROLLMENT_TOKEN):
        assert value not in logged
