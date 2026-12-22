"""Behaviour of the client against a simulated Schulmanager server."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from aioresponses import aioresponses
from yarl import URL

from aioschulmanager import (
    SchulmanagerAPI,
    SchulmanagerAPIError,
    SchulmanagerAuthError,
    SchulmanagerTwoFactorError,
    detect_bundle_version,
)
from aioschulmanager.bundle import shared_bundle_cache
from aioschulmanager.const import API_BASE_URL, CALLS_URL, LOGIN_URL
from conftest import (
    EMAIL,
    FIXTURES,
    PASSWORD,
    SCHOOL_ID,
    SEEDED_VERSION,
    STUDENT,
    STUDENT_ID,
    login_body,
    make_jwt,
    seed_bundle,
)

FIXTURE_VERSION = "e3cf8c0506"


def sent(mock: aioresponses, method: str, url: str) -> list[Any]:
    """The requests the client sent to ``url``, in order."""
    return list(mock.requests.get((method, URL(url)), []))


def ok(*items: Any) -> dict[str, Any]:
    """A /api/calls answer whose results all have status 200."""
    return {"results": [{"status": 200, "data": item} for item in items]}


async def logged_in(api: SchulmanagerAPI, mock: aioresponses, token: str | None = None) -> None:
    mock.post(LOGIN_URL, payload=login_body(token))
    await api.authenticate()


# --- login ------------------------------------------------------------------------------


async def test_login_success(api: SchulmanagerAPI, mock: aioresponses) -> None:
    exp = time.time() + 1800
    token = make_jwt(exp=exp, sub="1")
    await logged_in(api, mock, token)

    assert api.token == token
    assert api.token_expires is not None
    assert abs((api.token_expires - datetime.fromtimestamp(exp)).total_seconds()) < 1
    assert api.institution_id == SCHOOL_ID
    assert api.login_count == 1
    assert not api.auth_rejected
    assert await api.get_students() == [STUDENT]

    (request,) = sent(mock, "POST", LOGIN_URL)
    assert request.kwargs["json"] == {
        "emailOrUsername": EMAIL,
        "password": PASSWORD,
        "mobileApp": False,
        "institutionId": None,
    }


async def test_login_without_exp_lasts_one_hour(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock, make_jwt(sub="1"))
    assert api.token_expires is not None
    remaining = api.token_expires - datetime.now()
    assert timedelta(minutes=59) < remaining <= timedelta(hours=1)


async def test_multi_school_login_returns_accounts(api: SchulmanagerAPI, mock: aioresponses) -> None:
    accounts = [{"id": 1, "label": "School A"}, {"id": 2, "label": "School B"}]
    mock.post(LOGIN_URL, payload={"multipleAccounts": accounts})
    await api.authenticate()
    assert api.get_multiple_accounts() == accounts
    assert api.token is None


@pytest.mark.parametrize("status", [401, 403])
async def test_login_rejection_is_auth_error_and_final(api: SchulmanagerAPI, mock: aioresponses, status: int) -> None:
    mock.post(LOGIN_URL, status=status, payload={})
    with pytest.raises(SchulmanagerAuthError) as err:
        await api.authenticate()
    assert err.value.reason == "invalid_auth"
    assert api.auth_rejected
    # A rejected login is never sent again with the same credentials.
    with pytest.raises(SchulmanagerAuthError):
        await api.authenticate()
    assert len(sent(mock, "POST", LOGIN_URL)) == 1


async def test_login_403_untrusted_network_is_not_auth_error(api: SchulmanagerAPI, mock: aioresponses) -> None:
    mock.post(LOGIN_URL, status=403, payload={"untrustedNetwork": True})
    with pytest.raises(SchulmanagerAPIError) as err:
        await api.authenticate()
    assert not isinstance(err.value, SchulmanagerAuthError)
    assert err.value.reason == "untrusted_network"
    assert err.value.retryable
    assert err.value.api_status == 403
    assert not api.auth_rejected
    assert api.untrusted_blocked
    # During the backoff no login is sent; the cached refusal is raised instead.
    with pytest.raises(SchulmanagerAPIError):
        await api.authenticate()
    assert len(sent(mock, "POST", LOGIN_URL)) == 1


@pytest.mark.parametrize("status", [500, 503, 429])
async def test_login_server_error_is_retryable_not_auth(api: SchulmanagerAPI, mock: aioresponses, status: int) -> None:
    mock.post(LOGIN_URL, status=status, payload={})
    with pytest.raises(SchulmanagerAPIError) as err:
        await api.authenticate()
    assert not isinstance(err.value, SchulmanagerAuthError)
    assert err.value.retryable
    assert not api.auth_rejected


async def test_login_two_factor(api: SchulmanagerAPI, mock: aioresponses) -> None:
    mock.post(LOGIN_URL, payload={"requireTwoFactorEmailCode": True})
    with pytest.raises(SchulmanagerTwoFactorError) as err:
        await api.authenticate()
    assert err.value.method == "email"
    assert err.value.reason == "two_factor_required"
    assert api.two_factor_required


# --- 401 / 403 on /api/calls ------------------------------------------------------------


async def test_http_401_on_calls_logs_in_again_once(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=401, payload={})
    mock.post(LOGIN_URL, payload=login_body())
    mock.post(CALLS_URL, payload=ok({"id": SCHOOL_ID, "name": "Synthetic School"}))

    institution = await api.get_institution()

    assert institution["name"] == "Synthetic School"
    assert api.login_count == 2
    assert not api.auth_rejected


async def test_nested_401_always_relogs(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload={"results": [{"status": 401}]})
    mock.post(LOGIN_URL, payload=login_body())
    mock.post(CALLS_URL, payload=ok({"id": SCHOOL_ID, "name": "Synthetic School"}))

    await api.get_institution()
    assert api.login_count == 2


async def test_nested_403_right_after_login_is_permission_not_reauth(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload={"results": [{"status": 403}]})

    with pytest.raises(SchulmanagerAPIError) as err:
        await api.get_homework(STUDENT_ID)

    assert not isinstance(err.value, SchulmanagerAuthError)
    assert err.value.reason == "access_denied"
    assert err.value.api_status == 403
    # The token is fresh, so a new login could not change a module permission.
    assert api.login_count == 1
    assert not api.auth_rejected


async def test_http_403_surviving_relogin_is_access_denied(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=403, payload={})
    mock.post(LOGIN_URL, payload=login_body())
    mock.post(CALLS_URL, status=403, payload={})

    with pytest.raises(SchulmanagerAPIError) as err:
        await api.get_homework(STUDENT_ID)

    assert not isinstance(err.value, SchulmanagerAuthError)
    assert err.value.reason == "access_denied"
    assert err.value.api_status == 403
    assert api.login_count == 2
    assert len(sent(mock, "POST", CALLS_URL)) == 2
    assert not api.auth_rejected


# --- bundle version ---------------------------------------------------------------------


def mock_public_app(mock: aioresponses) -> None:
    """Serve the public-app fixture; every other asset fails like a missing file."""
    origin = API_BASE_URL + "/"
    mock.get(origin, body=(FIXTURES / "bundle/index.html").read_text())
    mock.get(origin + "static/main-3NS7PKZO.js", body=(FIXTURES / "bundle/main.js").read_text())
    mock.get(origin + "static/chunk-VHWXMUR6.js", body=(FIXTURES / "bundle/api-chunk.js").read_text())


async def test_detect_bundle_version_from_public_fixture(session: Any, mock: aioresponses) -> None:
    mock_public_app(mock)
    assert await detect_bundle_version(session, API_BASE_URL + "/") == FIXTURE_VERSION


async def test_bundle_version_rediscovered_after_rejection(api: SchulmanagerAPI, mock: aioresponses) -> None:
    # The seeded version was discovered long enough ago that a rejection may rediscover.
    seed_bundle(api, age=timedelta(hours=2))
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=400, payload={"code": "BUNDLE_VERSION_OUTDATED"})
    mock_public_app(mock)
    mock.post(CALLS_URL, payload=ok({"id": SCHOOL_ID, "name": "Synthetic School"}))

    await api.get_institution()

    first, second = sent(mock, "POST", CALLS_URL)
    assert first.kwargs["json"]["bundleVersion"] == SEEDED_VERSION
    assert second.kwargs["json"]["bundleVersion"] == FIXTURE_VERSION
    assert api.bundle_version == FIXTURE_VERSION
    assert api.bundle_version_source == "detected"
    # Every result answered 200: the server confirmed the new version.
    assert api.last_successful_bundle_version == FIXTURE_VERSION


async def test_bundle_rejection_within_gap_is_not_retried(api: SchulmanagerAPI, mock: aioresponses) -> None:
    # Discovered a moment ago: the rate-limited public page is not asked again yet.
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=400, payload={"code": "BUNDLE_VERSION_OUTDATED"})

    with pytest.raises(SchulmanagerAPIError) as err:
        await api.get_institution()

    assert err.value.reason == "request_error"
    assert len(sent(mock, "POST", CALLS_URL)) == 1
    assert not sent(mock, "GET", API_BASE_URL + "/")


async def test_bundle_discovery_failure_uses_emergency_fallback(session: Any, mock: aioresponses) -> None:
    api = SchulmanagerAPI(EMAIL, PASSWORD, session)
    await logged_in(api, mock)
    mock.get(API_BASE_URL + "/", status=503)
    mock.post(CALLS_URL, payload=ok({"id": SCHOOL_ID}))

    await api.get_institution()

    assert api.bundle_version_source == "emergency_fallback"
    assert shared_bundle_cache(session).discoveries == 1


# --- rolling token ----------------------------------------------------------------------


async def test_renewed_token_from_header_is_adopted(api: SchulmanagerAPI, mock: aioresponses) -> None:
    old = make_jwt(exp=time.time() + 600, sub="1")
    await logged_in(api, mock, old)
    renewed_exp = time.time() + 7200
    renewed = make_jwt(exp=renewed_exp, sub="1", n=2)
    mock.post(CALLS_URL, payload=ok({"id": SCHOOL_ID}), headers={"x-new-bearer-token": renewed})
    mock.post(CALLS_URL, payload=ok({"id": SCHOOL_ID}))

    await api.get_institution()
    assert api.token == renewed
    assert api.token_renewals == 1
    assert api.token_expires is not None
    assert abs((api.token_expires - datetime.fromtimestamp(renewed_exp)).total_seconds()) < 1

    await api.get_institution()
    first, second = sent(mock, "POST", CALLS_URL)
    assert first.kwargs["headers"]["Authorization"] == f"Bearer {old}"
    assert second.kwargs["headers"]["Authorization"] == f"Bearer {renewed}"
    assert api.login_count == 1


@pytest.mark.parametrize(
    "header",
    [
        "not-a-jwt",
        make_jwt(exp=time.time() - 60, sub="1"),  # already expired
    ],
)
async def test_unusable_renewed_token_is_ignored(api: SchulmanagerAPI, mock: aioresponses, header: str) -> None:
    await logged_in(api, mock)
    token = api.token
    mock.post(CALLS_URL, payload=ok({"id": SCHOOL_ID}), headers={"x-new-bearer-token": header})

    await api.get_institution()
    assert api.token == token
    assert api.token_renewals == 0


async def test_renewed_token_on_error_response_is_ignored(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    token = api.token
    renewed = make_jwt(exp=time.time() + 7200, sub="1", n=2)
    mock.post(CALLS_URL, status=500, payload={}, headers={"x-new-bearer-token": renewed})

    with pytest.raises(SchulmanagerAPIError):
        await api.get_institution()
    assert api.token == token


# --- batched /api/calls ------------------------------------------------------------------


async def test_batched_module_availability(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(
        CALLS_URL,
        payload={
            "results": [
                {"status": 200, "data": [{"name": "classbook"}, {"name": "grades"}]},
                {"status": 403},
            ]
        },
    )

    result = await api.get_module_availability()

    assert result["active_modules"] == frozenset({"classbook", "grades"})
    assert result["settings"] is None
    assert result["errors"] == {"settings": "access_denied"}
    # An optional read never logs in, even for a refusal.
    assert api.login_count == 1
    (request,) = sent(mock, "POST", CALLS_URL)
    body = request.kwargs["json"]
    assert body["bundleVersion"] == SEEDED_VERSION
    assert body["requests"] == [
        {"moduleName": "main", "endpointName": "get-active-modules"},
        {"moduleName": "main", "endpointName": "get-settings"},
    ]
    # The refused part is not asked again for a while.
    again = await api.get_module_availability()
    assert again["errors"]["settings"] == "access_denied"


async def test_batched_grades_flow(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload=ok({"id": 9}))
    mock.post(
        CALLS_URL,
        payload=ok(
            [{"id": 1, "type": "entireYear", "start": "2026-08-01", "end": "2027-07-31"}],
            {"status": 200, "data": {"gradeLevel": 7, "branchId": None}},
            [{"id": 11, "name": "Mathematik", "abbreviation": "M"}],
            [{"gradingSystem": 0, "settings": {"tendencyValue": 0.25}}],
        ),
    )
    mock.post(
        CALLS_URL,
        payload=ok(
            {
                "courses": [{"id": 21, "subjectId": 11}],
                "indiviualGrades": [
                    {"id": 31, "courseId": 21, "studentId": STUDENT_ID, "value": "0~2+", "date": "2026-10-05"},
                    {"id": 32, "courseId": 21, "studentId": 9999, "value": "0~1", "date": "2026-10-06"},
                ],
                "gradingEvents": [],
                "finalGrades": [],
            }
        ),
    )

    grades = await api.get_grades(STUDENT_ID, today=date(2026, 12, 1))

    assert grades["grading_period_type"] == "entireYear"
    (grade,) = grades["grades"]
    assert grade["value"] == "2+"
    assert grade["numeric_value"] == pytest.approx(1.75)
    assert grade["subject"] == {"name": "Mathematik", "abbreviation": "M"}

    term_call, batch_call, info_call = sent(mock, "POST", CALLS_URL)
    batch = batch_call.kwargs["json"]["requests"]
    assert [r["endpointName"] for r in batch] == [
        "get-grading-periods-for-term",
        "poqa",
        "poqa",
        "get-grading-system-settings-of-term",
    ]
    assert batch[0]["parameters"] == {"termId": 9}
    params = info_call.kwargs["json"]["requests"][0]["parameters"]
    assert params == {
        "studentId": STUDENT_ID,
        "termId": 9,
        "start": "2026-08-01",
        "end": "2027-07-31",
        "gradingPeriodType": "entireYear",
    }
    assert api.last_successful_bundle_version == SEEDED_VERSION


async def test_missing_result_is_typed_error(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload={"results": []})
    with pytest.raises(SchulmanagerAPIError) as err:
        await api.get_homework(STUDENT_ID)
    assert err.value.reason == "missing_result"


async def test_non_json_answer_is_typed_error(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=502, body="<html>Bad Gateway</html>", content_type="text/html")
    with pytest.raises(SchulmanagerAPIError) as err:
        await api.get_institution()
    assert err.value.reason == "cannot_connect"
    assert err.value.api_status == 502
