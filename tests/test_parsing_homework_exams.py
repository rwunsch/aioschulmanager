"""Homework and exam parsing and their sensor views.

Ported from the Home Assistant integration's offline tests (``test_homework``
SensorTests/OverviewTests and the response/exam helpers of
``test_sensor_stability``). The integration patched its ``_today()``; here the
date is the ``today`` parameter. All data is synthetic.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest

from aioschulmanager import parsing
from aioschulmanager.parsing import (
    extract_exams,
    extract_items,
    get_exam_priority,
    homework_subject,
    homework_text,
    items_or_empty,
    schedule_views,
)
from aioschulmanager.parsing import homework as hs
from aioschulmanager.parsing.homework import OVERVIEW_MAX_ITEMS

TODAY = date(2031, 3, 5)  # a Wednesday, synthetic


def hw(day: str | None, subject: Any = "Mathematik", text: str = "Aufgabe 1", **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"subject": subject, "homework": text}
    if day is not None:
        item["date"] = day
    item.update(extra)
    return item


def student(items: list[Any], shape: str = "data") -> dict[str, Any]:
    if shape == "data":
        return {"homework": {"status": 200, "data": items}}
    if shape == "nested":
        return {"homework": {"status": 200, "data": {"homeworks": items}}}
    return {"homework": {"status": 200, "homeworks": items}}


ITEMS = [
    hw("2031-03-05", "Deutsch", "Text lesen"),
    hw("2031-03-05", "Chemie", "Arbeitsblatt"),
    hw("2031-03-06", "Biologie", "Buch S. 43"),
    hw("2031-03-10", "Englisch", "Vokabeln"),
    hw("2031-03-13", "Kunst", "Skizze"),  # beyond 7 days
    hw("2031-02-20", "Musik", "Lied üben"),  # long past
    hw("2031-03-04", "Physik", "Versuch"),
    hw(None, "Ethik", "Ohne Datum"),
    hw("kein-datum", "Religion", "Kaputtes Datum"),
]
DATA = student(ITEMS)


def subjects(attributes: dict[str, Any]) -> list[str]:
    return [item["subject"] for item in attributes["homework"]]


# --- Answer shapes -----------------------------------------------------------------


def test_list_extraction_covers_all_supported_shapes_and_valid_empty_lists() -> None:
    item = {"id": 1}
    shapes: list[Any] = [{"data": [item]}, {"data": {"homeworks": [item]}}, {"homeworks": [item]}, [item]]
    for payload in shapes:
        assert extract_items(payload, "homeworks") == [item], payload
    empty: list[Any] = [{"data": []}, {"data": {"homeworks": []}}, {"homeworks": []}]
    for payload in empty:
        assert extract_items(payload, "homeworks") == [], payload
    bad_payloads: list[Any] = [None, "x", {}, {"data": "x"}, {"data": {"other": []}}, {"homeworks": "x"}]
    for bad in bad_payloads:
        assert extract_items(bad, "homeworks") is None, bad
        assert items_or_empty(bad, "homeworks") == []


@pytest.mark.parametrize(
    ("item", "subject", "text"),
    [
        ({"subject": "Fach", "homework": "Aufgabe"}, "Fach", "Aufgabe"),
        ({"subject": {"name": "Fach", "abbreviation": "F"}, "homework": "Aufgabe"}, "Fach", "Aufgabe"),
        ({"subject": {"abbreviation": "F"}, "homework": "Aufgabe"}, "F", "Aufgabe"),
        ({"homework": {"subject": {"name": "Fach"}, "title": "Aufgabe"}}, "Fach", "Aufgabe"),
        ({"homework": {"subject": "Fach", "task": "Aufgabe"}}, "Fach", "Aufgabe"),
        ({"subject": "Fach", "description": "Aufgabe"}, "Fach", "Aufgabe"),
        ({}, "", ""),
        ({"subject": 7, "homework": 7}, "", ""),
        (None, "", ""),
    ],
)
def test_homework_item_text_and_subject_accept_documented_and_nested_shapes(item: Any, subject: str, text: str) -> None:
    assert homework_subject(item) == subject
    assert homework_text(item) == text


# --- Homework views -----------------------------------------------------------------


def test_today_and_tomorrow_count_items_dated_that_day() -> None:
    assert hs.get_homework_due_today_count(DATA, TODAY) == "2"
    assert subjects(hs.get_homework_due_today_attributes(DATA, TODAY)) == ["Chemie", "Deutsch"]
    assert hs.get_homework_due_tomorrow_count(DATA, TODAY) == "1"
    assert subjects(hs.get_homework_due_tomorrow_attributes(DATA, TODAY)) == ["Biologie"]


def test_upcoming_is_the_next_seven_days_after_today_sorted() -> None:
    attributes = hs.get_homework_upcoming_attributes(DATA, TODAY)
    assert hs.get_homework_upcoming_count(DATA, TODAY) == "2"
    assert subjects(attributes) == ["Biologie", "Englisch"]
    assert [i["days_until_date"] for i in attributes["homework"]] == [1, 5]


def test_recent_is_the_last_seven_days_newest_first() -> None:
    attributes = hs.get_homework_recent_attributes(DATA, TODAY)
    assert hs.get_homework_recent_count(DATA, TODAY) == "3"
    assert subjects(attributes) == ["Deutsch", "Chemie", "Physik"]
    assert [i["days_ago"] for i in attributes["homework"]] == [0, 0, 1]
    assert attributes["subjects"] == ["Chemie", "Deutsch", "Physik"]


def test_overdue_is_unknown_and_never_counts_past_items() -> None:
    # Past items without a completion state are not "overdue": there is no due date.
    assert hs.get_homework_overdue_count(DATA) is None
    attributes = hs.get_homework_overdue_attributes(DATA)
    assert attributes["homework"] == []
    assert attributes["count"] is None
    assert attributes["reason"] == "no_due_date_in_schulmanager_data"
    assert hs.get_homework_overdue_count(student([])) is None


def test_attributes_never_claim_a_due_date() -> None:
    views: list[Callable[[dict[str, Any]], dict[str, Any]]] = [
        lambda d: hs.get_homework_due_today_attributes(d, TODAY),
        lambda d: hs.get_homework_due_tomorrow_attributes(d, TODAY),
        lambda d: hs.get_homework_upcoming_attributes(d, TODAY),
        hs.get_homework_overdue_attributes,
        lambda d: hs.get_homework_recent_attributes(d, TODAY),
    ]
    for view in views:
        attributes = view(DATA)
        assert attributes["date_meaning"] == "lesson_date"
        assert attributes["due_date_available"] is False
        for item in attributes["homework"]:
            assert "completed" not in item
            assert "days_overdue" not in item


def test_items_without_a_valid_date_belong_to_no_day_but_are_counted() -> None:
    assert hs.get_homework_due_today_attributes(DATA, TODAY)["undated_count"] == 2
    for count in (
        hs.get_homework_due_today_count,
        hs.get_homework_due_tomorrow_count,
        hs.get_homework_upcoming_count,
        hs.get_homework_recent_count,
    ):
        count(DATA, TODAY)  # no TypeError on a missing or malformed date


def test_missing_id_completion_and_due_fields_are_not_needed() -> None:
    data = student([{"date": "2031-03-05", "subject": "Deutsch", "homework": "Text"}])
    assert hs.get_homework_due_today_count(data, TODAY) == "1"
    # Fields nobody confirmed are ignored even when present.
    data = student([hw("2031-03-05", completed=True, dueDate="2031-03-01", id="x")])
    assert hs.get_homework_due_today_count(data, TODAY) == "1"
    assert hs.get_homework_due_today_attributes(data, TODAY)["homework"][0] == {
        "subject": "Mathematik",
        "homework": "Aufgabe 1",
        "date": "2031-03-05",
    }


def test_every_answer_shape_gives_the_same_result() -> None:
    counts = {hs.get_homework_due_today_count(student(ITEMS, shape), TODAY) for shape in ("data", "nested", "top")}
    assert counts == {"2"}


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"homework": None},
        {"homework": {}},
        {"homework": {"data": []}},
        {"homework": {"data": "x"}},
        {"homework": {"data": [None, 5, "x"]}},
    ],
)
def test_empty_missing_and_malformed_homework(data: dict[str, Any]) -> None:
    assert hs.get_homework_due_today_count(data, TODAY) == "0"
    assert hs.get_homework_upcoming_attributes(data, TODAY)["count"] == 0


def test_subject_objects_are_read_like_plain_subjects() -> None:
    data = student([{"date": "2031-03-05", "subject": {"name": "Deutsch"}, "homework": "T"}])
    assert hs.get_homework_due_today_attributes(data, TODAY)["homework"][0]["subject"] == "Deutsch"


def test_grouped_by_date_newest_first_like_the_web_client() -> None:
    groups = hs.group_homework_by_date(DATA)
    assert [g["date"] for g in groups] == [
        "2031-03-13",
        "2031-03-10",
        "2031-03-06",
        "2031-03-05",
        "2031-03-04",
        "2031-02-20",
        None,
    ]
    today = next(g for g in groups if g["date"] == "2031-03-05")
    assert [i["subject"] for i in today["items"]] == ["Deutsch", "Chemie"]
    assert len(groups[-1]["items"]) == 2
    assert hs.group_homework_by_date({}) == []


def test_overview_groups_by_date_and_drops_old_items_from_the_attribute_only() -> None:
    data = student([*ITEMS, hw("2030-12-01", "Latein", "Sehr alt")])
    attributes = hs.get_homework_overview_attributes(data, TODAY)
    dates = [g["date"] for g in attributes["by_date"]]
    assert dates == ["2031-03-13", "2031-03-10", "2031-03-06", "2031-03-05", "2031-03-04", "2031-02-20", None]
    assert "2030-12-01" not in dates  # older than 28 days
    assert attributes["count"] == 10
    assert hs.get_homework_overview_count(data) == "10"
    assert attributes["shown_count"] == 9
    assert attributes["truncated"] is True
    assert attributes["due_date_available"] is False


def test_overview_is_capped() -> None:
    items = [hw("2031-03-05", f"Fach {i}", "x") for i in range(OVERVIEW_MAX_ITEMS + 10)]
    attributes = hs.get_homework_overview_attributes(student(items), TODAY)
    assert attributes["shown_count"] == OVERVIEW_MAX_ITEMS
    assert attributes["truncated"] is True


def test_empty_overview() -> None:
    attributes = hs.get_homework_overview_attributes({}, TODAY)
    assert (attributes["by_date"], attributes["count"], attributes["truncated"]) == ([], 0, False)


# --- Exams ----------------------------------------------------------------------


@pytest.mark.parametrize("value", [{}, {"exams": None}, {"exams": "unknown"}])
def test_exams_upcoming_handles_empty_and_unavailable_data(value: dict[str, Any]) -> None:
    attributes = parsing.get_exams_upcoming_attributes(value, TODAY)
    assert attributes["exams"] == []
    assert attributes["subjects"] == []
    assert attributes["count"] == 0
    assert attributes["next_exam_date"] == ""


def test_exams_upcoming_normal_data() -> None:
    upcoming_date = (TODAY + timedelta(days=1)).isoformat()
    exam = {
        "date": upcoming_date,
        "subject": {"name": "Mathematik", "abbreviation": "M"},
        "type": {"name": "Test", "color": "#f00"},
        "startClassHour": {"number": 3, "from": "09:53:00", "until": "10:38:00"},
    }
    attributes = parsing.get_exams_upcoming_attributes({"exams": {"data": [exam]}}, TODAY)
    assert attributes["count"] == 1
    info = attributes["exams"][0]
    assert info["subject"] == "Mathematik"
    assert info["is_next_exam"] is True
    assert (info["time"], info["class_hour"], info["days_until"], info["type_color"]) == ("09:53-10:38", 3, 1, "#f00")
    assert attributes["next_exam_date"] == upcoming_date


def test_exam_windows() -> None:
    def exam(day: date) -> dict[str, Any]:
        return {"date": day.isoformat(), "subject": {"name": "Bio"}}

    days = [TODAY, TODAY + timedelta(days=2), TODAY + timedelta(days=6), TODAY + timedelta(days=31)]
    data = {"exams": {"data": [exam(day) for day in days]}}
    assert parsing.get_exams_today_count(data, TODAY) == "1"
    assert parsing.get_exams_this_week_count(data, TODAY) == "2"  # Wednesday and Friday
    assert parsing.get_exams_next_week_count(data, TODAY) == "1"  # next Tuesday
    assert parsing.get_exams_upcoming_count(data, TODAY) == "3"  # 31 days ahead is outside
    assert parsing.get_exams_this_week_attributes(data, TODAY)["subjects"] == ["Bio"]


def test_exam_shapes_and_priority() -> None:
    exams = [{"id": 1}, "x"]
    for answer in ({"data": exams}, {"data": {"exams": exams}}, {"data": None, "exams": exams}):
        assert extract_exams(answer) == [{"id": 1}]
    # Behaviour kept from the integration: a top-level "exams" list is read only when
    # "data" is present and neither a list nor an object. Without "data" the answer
    # counts as an empty list.
    assert extract_exams({"exams": exams}) == []
    assert extract_exams(None) == []
    assert [get_exam_priority({"type": {"name": name}}) for name in ("Klausur", "Test", "LK", "Referat")] == [
        1,
        2,
        3,
        4,
    ]


# --- Timetable views: missing data -------------------------------------------------


@pytest.mark.parametrize("value", [{}, {"next_school_day": None}, {"next_school_day": "unavailable"}])
def test_schedule_attributes_use_empty_lists_for_missing_data(value: dict[str, Any]) -> None:
    attributes = schedule_views.get_next_school_day_lessons_attributes(value)
    assert attributes["lessons"] == []
    assert attributes["lessons_by_hour"] == {}
    assert attributes["subjects"] == []
    assert attributes["teachers"] == []


def test_week_attributes_ignore_non_list_values() -> None:
    attributes = schedule_views.get_this_week_attributes({"this_week": "unknown"})
    assert attributes["lessons"] == []
    assert attributes["lessons_by_day"] == {}
    attributes = schedule_views.get_next_week_attributes({"next_week": None})
    assert attributes["lessons"] == []
    assert attributes["lessons_by_day"] == {}


def test_changes_detected_handles_unknown_and_partial_fields() -> None:
    attributes = schedule_views.get_changes_detected_attributes({"changes_detected": "unavailable"})
    assert attributes["changes"] == []
    assert attributes["has_changes"] is False
    attributes = schedule_views.get_changes_detected_attributes(
        {
            "changes_detected": {
                "has_changes": True,
                "change_count": 1,
                "changes": [None, {"type": "modified", "field_changes": [None]}],
            }
        }
    )
    assert len(attributes["changes"]) == 1
    assert attributes["changes"][0]["type"] == "modified"
