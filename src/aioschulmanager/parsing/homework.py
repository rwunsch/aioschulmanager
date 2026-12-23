"""Homework items of ``classbook/get-homework``: reading, grouping and sensor views.

Ported from the Home Assistant integration (``response_utils`` and
``homework_sensors``) with unchanged behaviour. The integration took "today" from
Home Assistant's time zone (``dt_util.now().date()``); here it is the ``today``
parameter, a local date chosen by the caller.

What the data says: a homework item has a ``date``, a ``subject`` and a
``homework`` text. The ``date`` is the day of the lesson the homework was entered
for (the web client lists homework by that day). Schulmanager delivers no due date
and no completion state for homework. These functions therefore group items by
that date and never claim that something is due or overdue. "Due today" and "Due
tomorrow" count the items dated today and tomorrow, "Upcoming" the items dated
within the next 7 days. "Overdue" cannot be determined and is unknown (None).

The ``get_homework_*`` functions read a student's data dict whose ``homework`` key
holds the answer of ``get_homework`` in any of the shapes of
:func:`aioschulmanager.parsing.extract_items`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from ._responses import items_or_empty

# What the ``date`` of a homework item means. The web client shows homework grouped by
# this date as "the homework assigned on that day" and its classbook stores the homework
# with the lesson of that date; it has no due date, no completion state and no
# per-student state for homework. So ``date`` is the date of the lesson the homework was
# entered for, not a due date.
HOMEWORK_DATE_MEANING = "lesson_date"

# Why the overdue sensor has no value.
OVERDUE_UNKNOWN_REASON = "no_due_date_in_schulmanager_data"

# The overview lists the last weeks and everything ahead, newest day first.
OVERVIEW_DAYS_BACK = 28
OVERVIEW_MAX_ITEMS = 100


# --- Reading one item ---------------------------------------------------------


def _name_of(value: Any) -> str:
    """Name of a subject given as plain text or as an object with name/abbreviation."""
    if isinstance(value, dict):
        for key in ("name", "abbreviation"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key]  # type: ignore[no-any-return]
        return ""
    return value if isinstance(value, str) else ""


def homework_subject(item: Any) -> str:
    """Subject of a homework item: documented text, an object, or inside a nested homework."""
    if not isinstance(item, dict):
        return ""
    nested = item.get("homework")
    return _name_of(item.get("subject")) or (_name_of(nested.get("subject")) if isinstance(nested, dict) else "")


def homework_text(item: Any) -> str:
    """Task text of a homework item: documented text or a nested object (title/task/text)."""
    if not isinstance(item, dict):
        return ""
    task = item.get("homework")
    if isinstance(task, dict):
        for key in ("title", "task", "text", "description", "homework"):
            if isinstance(task.get(key), str) and task[key].strip():
                return task[key]  # type: ignore[no-any-return]
        task = None
    if isinstance(task, str) and task:
        return task
    description = item.get("description")
    return description if isinstance(description, str) else ""


def homework_date(item: Any) -> date | None:
    """The ``date`` of a homework item as a day, or None when missing or malformed."""
    if not isinstance(item, dict):
        return None
    value = item.get("date")
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def extract_homeworks(homework_data: Any) -> list[Any]:
    """Homework list of an answer: ``data: [...]``, ``data: {homeworks: [...]}`` or ``homeworks: [...]``."""
    return items_or_empty(homework_data, "homeworks")


# --- Sensor views -------------------------------------------------------------

_Entries = list[tuple[date, dict[str, Any]]]


def _dated(student_data: dict[str, Any]) -> tuple[_Entries, int]:
    """Items with a valid date (as pairs), and the number of items without one."""
    dated: _Entries = []
    undated = 0
    for item in extract_homeworks(student_data.get("homework", {})):
        day = homework_date(item)
        if day is None:
            undated += 1
        else:
            dated.append((day, item))
    return dated, undated


def _info(day: date, item: dict[str, Any]) -> dict[str, Any]:
    return {
        "subject": homework_subject(item) or "Unknown",
        "homework": homework_text(item) or "No homework description",
        "date": day.isoformat(),
    }


def _attributes(entries: _Entries, undated: int) -> dict[str, Any]:
    return {
        "homework": [_info(day, item) for day, item in entries],
        "count": len(entries),
        # Items of a malformed or missing date are not part of any day.
        "undated_count": undated,
        "date_meaning": HOMEWORK_DATE_MEANING,
        "due_date_available": False,
    }


def _on(student_data: dict[str, Any], day: date) -> tuple[_Entries, int]:
    dated, undated = _dated(student_data)
    return sorted(((d, i) for d, i in dated if d == day), key=lambda e: homework_subject(e[1])), undated


def get_homework_due_today_count(student_data: dict[str, Any], today: date) -> str:
    """Count of homework items dated today."""
    return str(len(_on(student_data, today)[0]))


def get_homework_due_today_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """Attributes for the sensor of today's homework."""
    return _attributes(*_on(student_data, today))


def get_homework_due_tomorrow_count(student_data: dict[str, Any], today: date) -> str:
    """Count of homework items dated tomorrow."""
    return str(len(_on(student_data, today + timedelta(days=1))[0]))


def get_homework_due_tomorrow_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """Attributes for the sensor of tomorrow's homework."""
    return _attributes(*_on(student_data, today + timedelta(days=1)))


def get_homework_overdue_count(student_data: dict[str, Any]) -> str | None:
    """Overdue homework cannot be known: Schulmanager sends neither a due date nor a state.

    Counting every past item would list all homework since the start of the
    school year as overdue. The state is unknown instead.
    """
    return None


def get_homework_overdue_attributes(student_data: dict[str, Any]) -> dict[str, Any]:
    """Attributes of the overdue sensor: why it has no value."""
    return {
        "homework": [],
        "count": None,
        "reason": OVERDUE_UNKNOWN_REASON,
        "date_meaning": HOMEWORK_DATE_MEANING,
        "due_date_available": False,
    }


def _upcoming(student_data: dict[str, Any], today: date) -> tuple[_Entries, int]:
    dated, undated = _dated(student_data)
    entries = [(d, i) for d, i in dated if today < d <= today + timedelta(days=7)]
    entries.sort(key=lambda e: (e[0], homework_subject(e[1])))
    return entries, undated


def get_homework_upcoming_count(student_data: dict[str, Any], today: date) -> str:
    """Count of homework items dated within the next 7 days (after today)."""
    return str(len(_upcoming(student_data, today)[0]))


def get_homework_upcoming_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """Attributes for the upcoming sensor, sorted by date."""
    entries, undated = _upcoming(student_data, today)
    attributes = _attributes(entries, undated)
    for info, (day, _) in zip(attributes["homework"], entries, strict=False):
        info["days_until_date"] = calculate_days_until_due(day.isoformat(), today)
        # Kept for existing templates; the value is the days until the item's date.
        info["days_until_due"] = info["days_until_date"]
    return attributes


def _recent(student_data: dict[str, Any], today: date) -> tuple[_Entries, int]:
    dated, undated = _dated(student_data)
    entries = [(d, i) for d, i in dated if today - timedelta(days=7) <= d <= today]
    entries.sort(key=lambda e: (e[0], homework_subject(e[1])), reverse=True)
    return entries, undated


def get_homework_recent_count(student_data: dict[str, Any], today: date) -> str:
    """Count of homework items dated within the last 7 days (including today)."""
    return str(len(_recent(student_data, today)[0]))


def get_homework_recent_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """Attributes for recent homework, newest first."""
    entries, undated = _recent(student_data, today)
    attributes = _attributes(entries, undated)
    attributes["subjects"] = sorted({info["subject"] for info in attributes["homework"]})
    for info, (day, _) in zip(attributes["homework"], entries, strict=False):
        info["days_ago"] = calculate_days_ago(day.isoformat(), today)
    return attributes


def group_homework_by_date(student_data: dict[str, Any]) -> list[dict[str, Any]]:
    """All homework grouped by its date, newest day first, like the web client's list.

    Items without a valid date come last in a group with ``date`` None.
    """
    dated: _Entries = []
    undated_items: list[Any] = []
    for item in extract_homeworks(student_data.get("homework", {})):
        day = homework_date(item)
        if day:
            dated.append((day, item))
        else:
            undated_items.append(item)
    groups: dict[Any, list[dict[str, Any]]] = {}
    for day, item in sorted(dated, key=lambda e: (e[0], homework_subject(e[1])), reverse=True):
        groups.setdefault(day.isoformat(), []).append(_info(day, item))
    result: list[dict[str, Any]] = [{"date": key, "items": items} for key, items in groups.items()]
    if undated_items:
        result.append(
            {
                "date": None,
                "items": [
                    {
                        "subject": homework_subject(i) or "Unknown",
                        "homework": homework_text(i) or "No homework description",
                        "date": "",
                    }
                    for i in undated_items
                ],
            }
        )
    return result


def get_homework_overview_count(student_data: dict[str, Any]) -> str:
    """Count of all homework items the last refresh delivered."""
    return str(len(extract_homeworks(student_data.get("homework", {}))))


def get_homework_overview_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """All homework grouped by its date, for dashboards; capped to a recent window."""
    oldest = (today - timedelta(days=OVERVIEW_DAYS_BACK)).isoformat()
    groups = [g for g in group_homework_by_date(student_data) if g["date"] is None or g["date"] >= oldest]
    shown = 0
    capped: list[dict[str, Any]] = []
    for group in groups:
        room = OVERVIEW_MAX_ITEMS - shown
        if room <= 0:
            break
        items = group["items"][:room]
        shown += len(items)
        capped.append({"date": group["date"], "items": items})
    total = len(extract_homeworks(student_data.get("homework", {})))
    return {
        "by_date": capped,
        "count": total,
        "shown_count": shown,
        "truncated": shown < total,
        "window_days_back": OVERVIEW_DAYS_BACK,
        "date_meaning": HOMEWORK_DATE_MEANING,
        "due_date_available": False,
    }


def calculate_days_until_due(date_str: str, today: date) -> int:
    """Days from today to the given date (negative when in the past)."""
    try:
        return (datetime.strptime(date_str, "%Y-%m-%d").date() - today).days
    except (ValueError, TypeError):
        return 0


def calculate_days_overdue(date_str: str, today: date) -> int:
    """Days since the given date."""
    try:
        return (today - datetime.strptime(date_str, "%Y-%m-%d").date()).days
    except (ValueError, TypeError):
        return 0


def calculate_days_ago(date_str: str, today: date) -> int:
    """Days since the given date."""
    return calculate_days_overdue(date_str, today)
