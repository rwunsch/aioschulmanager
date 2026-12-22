"""Shared fixtures. Every HTTP request is answered by aioresponses; nothing reaches the network."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import AsyncIterator, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from aioresponses import aioresponses

from aioschulmanager import SchulmanagerAPI
from aioschulmanager.bundle import shared_bundle_cache

FIXTURES = Path(__file__).parent / "fixtures"
# Synthetic values: no real account, school or student is used anywhere in these tests.
EMAIL = "parent@example.invalid"
PASSWORD = "synthetic-password"
SCHOOL_ID = 4711
STUDENT_ID = 1001
STUDENT: dict[str, Any] = {"id": STUDENT_ID, "firstname": "Alex", "lastname": "Example", "classId": 77}
SEEDED_VERSION = "0123456789"


def make_jwt(exp: float | None = None, **claims: Any) -> str:
    """An unsigned, structurally valid JWT (the client never verifies signatures)."""

    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    payload = dict(claims)
    if exp is not None:
        payload["exp"] = exp
    return f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part(payload)}.c2lnbmF0dXJl"


def login_body(token: str | None = None) -> dict[str, Any]:
    return {
        "jwt": token or make_jwt(exp=time.time() + 3600, sub="1"),
        "user": {
            "id": 1,
            "institutionId": SCHOOL_ID,
            "associatedParents": [{"student": STUDENT}],
        },
    }


def seed_bundle(api: SchulmanagerAPI, version: str = SEEDED_VERSION, *, age: timedelta = timedelta(0)) -> None:
    """Pretend ``version`` was discovered ``age`` ago, so no discovery runs unless due."""
    cache = shared_bundle_cache(api.session)
    cache.version = version
    cache.source = "detected"
    cache.last_discovery = datetime.now() - age


@pytest.fixture
def mock() -> Iterator[aioresponses]:
    with aioresponses() as mocked:
        yield mocked


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client_session:
        yield client_session


@pytest.fixture
def api(session: aiohttp.ClientSession) -> SchulmanagerAPI:
    client = SchulmanagerAPI(EMAIL, PASSWORD, session)
    seed_bundle(client)
    return client
