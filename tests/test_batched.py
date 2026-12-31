"""Requests started together inside batched() share one POST to /api/calls."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
import pytest
from aioresponses import CallbackResult, aioresponses
from yarl import URL

from aioschulmanager import SchulmanagerAPI, SchulmanagerAPIError
from aioschulmanager.const import CALLS_URL, LOGIN_URL
from conftest import STUDENT_ID, login_body

HOURS = [{"id": 1, "number": "1", "from": "08:00:00", "until": "08:45:00"}]


def posts(mock: aioresponses, url: str = CALLS_URL) -> list[Any]:
    return list(mock.requests.get(("POST", URL(url)), []))


def endpoints(call: Any) -> list[str]:
    return [request["endpointName"] for request in call.kwargs["json"]["requests"]]


def results(*items: Any) -> dict[str, Any]:
    return {"results": list(items)}


async def logged_in(api: SchulmanagerAPI, mock: aioresponses) -> None:
    mock.post(LOGIN_URL, payload=login_body())
    await api.authenticate()


async def test_requests_started_together_share_one_post(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload=results({"status": 200, "data": HOURS}, {"status": 200, "data": [{"id": 7}]}))

    async with api.batched():
        hours, homework = await asyncio.gather(api.get_class_hours(), api.get_homework(STUDENT_ID))

    assert hours == HOURS
    assert isinstance(homework, dict)
    assert [endpoints(call) for call in posts(mock)] == [["get-class-hours", "get-homework"]]
    assert api.posts_sent == 1


async def test_without_batched_each_request_has_its_own_post(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload=results({"status": 200, "data": HOURS}), repeat=True)

    await asyncio.gather(api.get_class_hours(), api.get_class_hours())

    assert api.posts_sent == 2


async def test_one_failed_result_does_not_fail_the_other(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload=results({"status": 500}, {"status": 200, "data": HOURS}))

    async with api.batched():
        homework, hours = await asyncio.gather(
            api.get_homework(STUDENT_ID), api.get_class_hours(), return_exceptions=True
        )

    assert isinstance(homework, SchulmanagerAPIError)
    assert hours == HOURS
    assert api.posts_sent == 1


async def test_refused_shared_post_is_sent_again_one_by_one(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=400, payload={})
    mock.post(CALLS_URL, status=400, payload={})  # the request that caused it
    mock.post(CALLS_URL, payload=results({"status": 200, "data": HOURS}))

    async with api.batched():
        homework, hours = await asyncio.gather(
            api.get_homework(STUDENT_ID), api.get_class_hours(), return_exceptions=True
        )

    assert isinstance(homework, SchulmanagerAPIError)
    assert hours == HOURS
    assert [endpoints(call) for call in posts(mock)] == [
        ["get-homework", "get-class-hours"],
        ["get-homework"],
        ["get-class-hours"],
    ]


async def test_expired_session_leads_to_one_login(api: SchulmanagerAPI, mock: aioresponses) -> None:
    mock.post(LOGIN_URL, payload=login_body())
    mock.post(CALLS_URL, payload=results({"status": 200, "data": HOURS}, {"status": 200, "data": HOURS}))

    async with api.batched():
        first, second = await asyncio.gather(api.get_class_hours(), api.get_class_hours())

    assert first == second == HOURS
    assert len(posts(mock, LOGIN_URL)) == 1
    assert api.posts_sent == 1


async def test_rejected_shared_post_logs_in_once_and_retries(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=401, payload={})
    mock.post(LOGIN_URL, payload=login_body())
    mock.post(CALLS_URL, payload=results({"status": 200, "data": HOURS}, {"status": 200, "data": HOURS}))

    async with api.batched():
        first, second = await asyncio.gather(api.get_class_hours(), api.get_class_hours())

    assert first == second == HOURS
    assert len(posts(mock, LOGIN_URL)) == 2  # the first login and one more, not one per request
    assert api.posts_sent == 2


async def test_a_failed_login_is_shared_not_repeated(api: SchulmanagerAPI, mock: aioresponses) -> None:
    async def slow_refusal(url: Any, **kwargs: Any) -> CallbackResult:
        await asyncio.sleep(0.01)  # a real login takes a moment; the other request arrives meanwhile
        return CallbackResult(status=503, payload={})

    mock.post(LOGIN_URL, callback=slow_refusal)

    async with api.batched():
        answers = await asyncio.gather(api.get_class_hours(), api.get_class_hours(), return_exceptions=True)

    assert all(isinstance(answer, SchulmanagerAPIError) for answer in answers)
    assert len(posts(mock, LOGIN_URL)) == 1
    assert api.posts_sent == 0


async def test_connection_error_reaches_every_caller(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, exception=aiohttp.ClientConnectionError("down"))

    async with api.batched():
        answers = await asyncio.gather(api.get_class_hours(), api.get_class_hours(), return_exceptions=True)

    assert all(isinstance(answer, Exception) for answer in answers)
    assert api.posts_sent == 1


async def test_later_requests_in_the_block_get_their_own_post(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload=results({"status": 200, "data": HOURS}), repeat=True)

    async with api.batched():
        await api.get_class_hours()
        await api.get_class_hours()

    assert api.posts_sent == 2


@pytest.mark.parametrize("count", [25])
async def test_large_batches_are_split(api: SchulmanagerAPI, mock: aioresponses, count: int) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, payload=results(*[{"status": 200, "data": HOURS}] * 20))
    mock.post(CALLS_URL, payload=results(*[{"status": 200, "data": HOURS}] * 5))

    async with api.batched():
        answers = await asyncio.gather(*[api.get_class_hours() for _ in range(count)])

    assert all(answer == HOURS for answer in answers)
    assert [len(endpoints(call)) for call in posts(mock)] == [20, 5]


async def test_shared_403_is_resent_one_by_one_without_another_login(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=403, payload={})
    mock.post(CALLS_URL, payload=results({"status": 200, "data": HOURS}))
    mock.post(CALLS_URL, status=403, payload={})  # the letters alone: refused, an optional read

    async with api.batched():
        hours, letters = await asyncio.gather(api.get_class_hours(), api.get_letters(), return_exceptions=True)

    assert hours == HOURS
    assert isinstance(letters, SchulmanagerAPIError)
    assert len(posts(mock, LOGIN_URL)) == 1  # only the first login
    assert api.posts_sent == 3


@pytest.mark.parametrize("status", [429, 503])
async def test_server_error_or_rate_limit_is_shared_not_resent(
    api: SchulmanagerAPI, mock: aioresponses, status: int
) -> None:
    await logged_in(api, mock)
    mock.post(CALLS_URL, status=status, payload={})

    async with api.batched():
        answers = await asyncio.gather(*[api.get_class_hours() for _ in range(4)], return_exceptions=True)

    assert all(isinstance(answer, SchulmanagerAPIError) for answer in answers)
    assert api.posts_sent == 1


async def test_cancelled_send_leaves_no_caller_waiting(api: SchulmanagerAPI, mock: aioresponses) -> None:
    await logged_in(api, mock)
    sent = asyncio.Event()

    async def never_answers(url: Any, **kwargs: Any) -> CallbackResult:
        sent.set()
        await asyncio.sleep(3600)
        return CallbackResult(payload={})

    mock.post(CALLS_URL, callback=never_answers)
    async with api.batched():
        callers = [asyncio.ensure_future(api.get_class_hours()) for _ in range(3)]
        await sent.wait()
        assert api._batch_flush is not None
        api._batch_flush.cancel()
        answers = await asyncio.wait_for(asyncio.gather(*callers, return_exceptions=True), 1)

    assert all(isinstance(answer, BaseException) for answer in answers)
