# aioschulmanager

Asynchronous Python client for the [Schulmanager Online](https://www.schulmanager-online.de/)
API, built on `aiohttp`. It is the API layer of the
[Schulmanager Online integration for Home Assistant](https://github.com/rwunsch/schulmanager-online-hass),
split out so it can be used and tested without Home Assistant.

Schulmanager Online has no documented public API. This client follows what the public web
client sends; the server can change without notice.

## Installation

```bash
pip install aioschulmanager
```

Requires Python 3.12 or newer. The only dependency is `aiohttp`.

## Usage

```python
import asyncio
from datetime import date, timedelta

import aiohttp

from aioschulmanager import SchulmanagerAPI, SchulmanagerAuthError


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        api = SchulmanagerAPI("parent@example.com", "password", session)
        try:
            await api.authenticate()
        except SchulmanagerAuthError:
            print("Login rejected")
            return

        if accounts := api.get_multiple_accounts():
            # The account belongs to several schools: pick one by its user id.
            await api.authenticate(user_id=accounts[0]["id"])

        for student in await api.get_students():
            today = date.today()
            schedule = await api.get_schedule(student["id"], today, today + timedelta(days=7))
            print(student["id"], len(schedule["lessons"]), "lessons")


asyncio.run(main())
```

Pass the `aiohttp.ClientSession` of your application. Clients that share a session also share
the discovered `bundleVersion` (see below), so the public web app is not fetched once per client.

## What the client handles

- **Login** with e-mail or username and password, multi-school accounts (`multipleAccounts`),
  two-factor codes (`SchulmanagerTwoFactorError` names the method, `email` or `totp`) and
  remembered devices (`user_device`, with `on_device_update` called on every change).
- **Batched calls** to `/api/calls`: every read is one or more `{moduleName, endpointName,
  parameters}` requests sent together, and every result is checked on its own status.
  Inside `async with api.batched():`, reads started together (for example with
  `asyncio.gather`) share one POST, as the web client does. Each caller still gets only its
  own results and errors. When the server refuses a shared POST as a whole with 403 or another
  4xx (except 401, 408 and 429), each read is sent again on its own; a 401, server error,
  timeout or rate limit is given to every caller, so an outage never leads to more POSTs. At
  most 20 requests go in one POST.

  ```python
  async with api.batched():
      hours, homework = await asyncio.gather(api.get_class_hours(), api.get_homework(student_id))
  ```
- **One login at a time**: when several reads find the session missing or rejected at once,
  one of them logs in and the others use its token, or its error, instead of logging in too.
- **bundleVersion discovery**: the API rejects requests without the current version of the web
  client. The client reads it from the public web app (bounded: at most 96 resources, two import
  levels, 30 seconds) and discovers it again only after the server rejected it, at most once an
  hour. When discovery fails it falls back to the last version the server accepted.
- **Rolling tokens**: a token the server renews in the `x-new-bearer-token` response header is
  taken over when it is a plausible, unexpired JWT.
- **401 and 403 are told apart.** Only a rejected login raises `SchulmanagerAuthError`. A 401 or
  403 from a module after a successful login is a permission problem and raises
  `SchulmanagerAPIError` with `reason == "access_denied"`; the client logs in again at most once
  per request, and not at all where a new login cannot change the answer. A login refused because
  the school blocks the network raises `SchulmanagerAPIError` with
  `reason == "untrusted_network"`.

Every error carries a fixed `reason` category and a `retryable` flag; messages never contain
server responses, tokens or personal data.

## Parsing answers

`aioschulmanager.parsing` holds pure functions that turn answers into plain dicts, lists and
dataclasses: no network and no clock. Where a result depends on the date, time or time zone,
the caller passes it (`today`, `now`, `zone`).

```python
from datetime import datetime, timedelta

from aioschulmanager.parsing import (
    add_free_hours_to_schedule,
    process_schedule,
    schedule_views,
    time_derived_fields,
)

now = datetime.now()  # naive local wall-clock time, like the school's lesson times
class_hours = await api.get_class_hours()
answer = await api.get_schedule(student_id, start, end)
lessons = add_free_hours_to_schedule(process_schedule(answer, class_hours), class_hours, start, end)
fields = time_derived_fields(lessons, now)
print(schedule_views.get_next_lesson_state(fields))  # e.g. "M at 09:53"
```

Modules: `lessons` (timetable lessons, today/next lesson/week selections, change detection),
`periods` (class-hour times and free hours), `schedule_views`, `homework`, `exams`,
`school_events` (school calendar with recurrence), `meetings` (parent-teacher meetings, parent
talks, conferences, learning units) and `institution`. The parsers came from the Home Assistant
integration unchanged; the views keep its English state texts.

## Errors

| Exception | Meaning |
| --- | --- |
| `SchulmanagerAPIError` | Base class. `reason`, `retryable`, `api_status`. |
| `SchulmanagerAuthError` | The login was rejected: new credentials are needed. |
| `SchulmanagerTwoFactorError` | The password was accepted; a two-factor code is needed. |
| `BundleDetectionError` | `detect_bundle_version` could not find the version. The client itself never raises it. |

## Development

```bash
python -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/pytest
.venv/bin/ruff check src tests
.venv/bin/mypy
```

The tests answer every request with [aioresponses](https://github.com/pnuckowski/aioresponses);
they use no account and no network. The bundle fixtures in `tests/fixtures/bundle` are small
excerpts of the public, unauthenticated web app (see their README).

## Licence

Apache License 2.0, see [LICENSE](LICENSE).
