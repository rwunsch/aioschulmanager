"""Timetable parsing: lesson processing, period times, free hours, time-derived views and changes.

Ported from the Home Assistant integration's offline tests (``test_sensor_stability``
LessonTimesTest, ``test_weekday_times`` and the excluded-subjects test). Where the
integration drove these through its coordinator, ``refresh`` below runs the same
pipeline the coordinator runs: process, add free hours, time-derived fields, changes.
All data is synthetic.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest

from aioschulmanager.parsing import (
    TIME_DERIVED_FIELDS,
    add_free_hours_to_schedule,
    detect_changes,
    filter_excluded,
    find_period_times,
    process_lesson,
    process_schedule,
    schedule_views,
    time_derived_fields,
)

DAY = "2999-01-01"
T1 = datetime(2999, 1, 1, 8, 0)
T2 = datetime(2999, 1, 1, 8, 15)
LOOKAHEAD_WEEKS = 2  # the integration's default


def grid(*hours: tuple[int, str, str]) -> list[dict[str, Any]]:
    return [{"number": str(n), "from": start, "until": end} for n, start, end in hours]


def lesson(number: int, **class_hour: Any) -> dict[str, Any]:
    """A documented lesson: the API gives the hour number, usually without times."""
    return {
        "date": DAY,
        "type": "regularLesson",
        "classHour": {"id": number, "number": str(number), **class_hour},
        "actualLesson": {"lessonId": number, "subject": {"name": f"Fach {number}"}},
    }


def refresh(
    lessons: list[dict[str, Any]],
    class_hours: list[dict[str, Any]],
    now: datetime,
    previous: list[dict[str, Any]] | None = None,
    options: Any = None,
) -> dict[str, Any]:
    """The integration coordinator's schedule pipeline for one student."""
    today = now.date()
    start = today - timedelta(days=today.weekday())
    end = start + timedelta(weeks=LOOKAHEAD_WEEKS)
    schedule = process_schedule({"lessons": lessons}, class_hours, options)
    schedule = add_free_hours_to_schedule(schedule, class_hours, start, end)
    return {
        "schedule": schedule,
        **time_derived_fields(schedule, now),
        "changes_detected": detect_changes(previous, schedule),
    }


def times(data: dict[str, Any], lesson_type: str = "regularLesson") -> dict[int, tuple[str, str]]:
    """Times by hour number on DAY, for either lessons or interior gaps."""
    return {
        row["class_hour_number"]: (row["start_time"], row["end_time"])
        for row in data["schedule"]
        if row["type"] == lesson_type and row["date"] == DAY
    }


# --- Period times --------------------------------------------------------------


def test_lesson_times_come_from_the_given_class_hours() -> None:
    data = refresh([lesson(2)], grid((1, "08:00:00", "08:45:00"), (2, "09:10:00", "09:55:00")), T1)
    assert times(data) == {2: ("09:10:00", "09:55:00")}
    assert times(data, "freeHour") == {}


def test_explicit_api_times_are_kept_and_only_missing_values_are_filled() -> None:
    class_hours = grid((1, "08:00:00", "08:45:00"), (2, "09:10:00", "09:55:00"))
    extra = lesson(2, until="09:50:00")  # start missing
    extra["date"] = "2999-01-02"
    data = refresh(
        [
            lesson(1, **{"from": "08:02:00", "until": "08:40:00"}),  # both given: untouched
            lesson(2, **{"from": "09:20:00"}),  # end missing
            extra,
        ],
        class_hours,
        T1,
    )
    by_key = {
        (row["date"], row["class_hour_number"]): (row["start_time"], row["end_time"])
        for row in data["schedule"]
        if row["type"] == "regularLesson"
    }
    assert by_key[(DAY, 1)] == ("08:02:00", "08:40:00")
    assert by_key[(DAY, 2)] == ("09:20:00", "09:55:00")
    assert by_key[("2999-01-02", 2)] == ("09:10:00", "09:50:00")


def test_built_in_table_fills_hours_the_school_grid_does_not_provide() -> None:
    class_hours = [
        {"number": "1", "from": "08:00:00", "until": "08:45:00"},
        {"number": "2", "until": "09:55:00"},  # no start for hour 2
    ]
    data = refresh([lesson(2), lesson(3)], class_hours, T1)  # hour 3 not in the grid
    assert times(data) == {2: ("08:48:00", "09:55:00"), 3: ("09:53:00", "10:38:00")}


def test_built_in_table_is_the_fallback_without_any_grid() -> None:
    data = refresh([lesson(2)], [], T1)
    assert times(data) == {2: ("08:48:00", "09:33:00")}
    assert times(data, "freeHour") == {}  # no grid, no free hours


SUNDAY, MONDAY, FRIDAY = "2030-01-06", "2030-01-07", "2030-01-11"
WEEKDAY_GRID: list[dict[str, Any]] = [
    {
        "number": "1",
        "from": "08:00:00",
        "until": "08:45:00",
        "fromByDay": ["07:00:00", None, None, None, None, "09:00:00", None],
        "untilByDay": [None, None, None, None, None, "09:30:00", None],
    }
]


def test_only_the_named_weekday_changes() -> None:
    assert find_period_times(WEEKDAY_GRID, 1, MONDAY) == ("08:00:00", "08:45:00")
    assert find_period_times(WEEKDAY_GRID, 1, FRIDAY) == ("09:00:00", "09:30:00")
    assert find_period_times(WEEKDAY_GRID, 1, SUNDAY) == ("07:00:00", "08:45:00")


@pytest.mark.parametrize("by_day", [None, [], {}, "x", [1, 2, 3, 4, 5, 6, 7]])
def test_missing_or_odd_weekday_values_keep_the_normal_time(by_day: Any) -> None:
    odd = [{**WEEKDAY_GRID[0], "fromByDay": by_day, "untilByDay": by_day}]
    assert find_period_times(odd, 1, FRIDAY) == ("08:00:00", "08:45:00")
    assert find_period_times(WEEKDAY_GRID, 1, None) == ("08:00:00", "08:45:00")


def test_a_lesson_takes_the_weekday_time_of_its_period() -> None:
    raw = {
        "date": FRIDAY,
        "type": "regularLesson",
        "classHour": {"number": "1", "from": "08:00:00", "until": "08:45:00"},
        "actualLesson": {"subject": {"name": "Mathe", "abbreviation": "M"}},
    }
    processed = process_lesson(raw, WEEKDAY_GRID)
    assert processed is not None
    assert (processed["start_time"], processed["end_time"]) == ("09:00:00", "09:30:00")


# --- Processing ----------------------------------------------------------------


def test_substitution_with_original_values_and_teachers() -> None:
    raw = {
        "id": 99,
        "date": DAY,
        "type": "substitution",
        "classHour": {"number": "3", "from": "09:53:00", "until": "10:38:00"},
        "actualLesson": {
            "lessonId": 7,
            "courseId": 12,
            "subject": {"name": "Deutsch", "abbreviation": "D"},
            "room": {"name": "R 101"},
            "teachers": [{"firstname": "Eva", "lastname": "Lehrer", "abbreviation": "LEH"}],
        },
        "originalLessons": [
            {
                "subject": {"name": "Mathe", "abbreviation": "M"},
                "room": {"name": "R 202"},
                "teachers": [{"name": "Herr X", "abbreviation": "X"}],
            }
        ],
        "originalTeacher": {"abbreviation": "X"},
    }
    processed = process_lesson(raw)
    assert processed == {
        "id": 7,
        "date": DAY,
        "class_hour_number": 3,
        "start_time": "09:53:00",
        "end_time": "10:38:00",
        "subject": "Deutsch",
        "subject_name": "Deutsch",
        "subject_abbreviation": "D",
        "room": "R 101",
        "teachers": [{"name": "Eva Lehrer", "firstname": "Eva", "lastname": "Lehrer", "abbreviation": "LEH"}],
        "is_substitution": True,
        "type": "substitution",
        "comment": "",
        "course_id": 12,
        "original_subject": "Mathe",
        "original_subject_abbreviation": "M",
        "original_room": "R 202",
        "original_teachers": [{"name": "Herr X", "abbreviation": "X"}],
        "teacher": "LEH",
        "teacher_firstname": "Eva",
        "teacher_lastname": "Lehrer",
        "teacher_abbreviation": "LEH",
        "original_teacher": {"abbreviation": "X"},
    }


def test_event_uses_its_text_room_and_teachers() -> None:
    raw = {
        "date": DAY,
        "type": "event",
        "event": {"text": "School open day", "rooms": [{"name": "Aula"}], "teachers": [{"abbreviation": "AB"}]},
        "classHour": {"from": "11:15:00", "until": "12:45:00"},
    }
    processed = process_lesson(raw)
    assert processed is not None
    assert (processed["subject"], processed["room"], processed["teacher"]) == ("School open day", "Aula", "AB")
    assert processed["class_hour_number"] is None
    assert processed["is_substitution"] is False


@pytest.mark.parametrize("raw", [None, "x", 5, []])
def test_unusable_lessons_are_none(raw: Any) -> None:
    assert process_lesson(raw) is None


@pytest.mark.parametrize("answer", [None, [], {}, {"lessons": "x"}, {"lessons": [None, "x"]}])
def test_unusable_schedules_are_empty(answer: Any) -> None:
    assert process_schedule(answer) == []


def test_excluded_subjects_by_abbreviation_or_name_case_insensitive() -> None:
    lessons: list[dict[str, Any]] = [
        {"subject_abbreviation": "Ku", "subject_name": "Kunst"},
        {"subject_abbreviation": "M", "subject_name": "Mathe"},
        {"subject_abbreviation": "", "subject_name": "", "original_subject_abbreviation": "MU"},
        {"type": "freeHour"},
    ]
    kept = filter_excluded(lessons, {"excluded_subjects": " ku, mu ,mathe"})
    assert kept == [{"type": "freeHour"}]
    assert filter_excluded(lessons, {}) == lessons
    assert filter_excluded(lessons, {"excluded_subjects": 5}) == lessons


def test_process_schedule_applies_the_excluded_subjects_option() -> None:
    data = refresh([lesson(1), lesson(2)], [], T1, options={"excluded_subjects": "fach 2"})
    assert [row["subject"] for row in data["schedule"]] == ["Fach 1"]


# --- Free hours and time-derived views ----------------------------------------


def test_interior_gap_is_visible_but_does_not_count_or_become_a_lesson() -> None:
    class_hours = grid(*[(n, f"{n + 6:02}:00:00", f"{n + 6:02}:45:00") for n in range(1, 6)])
    lessons = [lesson(2), lesson(4)]
    before = refresh(lessons, class_hours, datetime(2998, 12, 31, 16))
    assert schedule_views.get_tomorrow_lessons_count(before) == "2"
    assert schedule_views.get_tomorrow_lessons_attributes(before)["free_hours"] == 1

    during = refresh(lessons, class_hours, datetime(2999, 1, 1, 9, 15))
    attributes = schedule_views.get_today_lessons_attributes(during)
    assert schedule_views.get_today_lessons_count(during) == "2"
    assert attributes["total_lessons"] == 2
    assert attributes["free_hours"] == 1
    assert [row["class_hour"] for row in attributes["lessons"]] == [2, 3, 4]
    assert attributes["lessons"][1]["type"] == "freeHour"
    assert schedule_views.get_current_lesson_state(during) == "No current lesson"
    assert schedule_views.get_next_lesson_state(during) == "Fach 4 at 10:00"

    after = refresh(lessons, class_hours, datetime(2999, 1, 1, 10, 50))
    assert schedule_views.get_next_lesson_state(after) == "No upcoming lessons"
    assert schedule_views.get_tomorrow_lessons_count(after) == "0"
    assert schedule_views.get_next_school_day_lessons_count(after) == "No upcoming school day"


def test_current_lesson_during_its_period() -> None:
    class_hours = grid((1, "08:00:00", "08:45:00"), (2, "09:00:00", "09:45:00"))
    data = refresh([lesson(1), lesson(2)], class_hours, datetime(2999, 1, 1, 8, 30))
    assert schedule_views.get_current_lesson_state(data) == "Fach 1"
    assert schedule_views.get_current_lesson_attributes(data)["status"] == "in_lesson"
    assert schedule_views.get_next_lesson_state(data) == "Fach 2 at 09:00"


def test_next_school_day_skips_empty_and_cancelled_days_but_keeps_weekend_event() -> None:
    class_hours = grid((1, "08:00:00", "08:45:00"), (2, "09:00:00", "09:45:00"), (3, "10:00:00", "10:45:00"))
    cancelled_day = "2026-10-23"  # Friday
    weekend = "2026-10-24"
    event = {
        "date": weekend,
        "type": "event",
        "event": {"text": "School open day"},
        "classHour": {"from": "11:15:00", "until": "12:45:00"},
    }
    lessons = [
        dict(lesson(1), date="2026-10-21"),
        dict(lesson(1), date=cancelled_day, type="cancelledLesson"),
        dict(lesson(3), date=cancelled_day, type="cancelledLesson"),
        event,
    ]
    data = refresh(lessons, class_hours, datetime(2026, 10, 21, 12))
    assert schedule_views.get_tomorrow_lessons_count(data) == "0"
    assert [row["date"] for row in data["next_school_day"]] == [weekend]
    assert schedule_views.get_next_lesson_state(data) == "School open day at 11:15"

    data = refresh(lessons, class_hours, datetime(2026, 10, 23, 8, 15))
    assert schedule_views.get_current_lesson_state(data) == "No current lesson"
    assert [row["type"] for row in data["today_lessons"]] == ["cancelledLesson"] * 2
    assert len(data["today_changes"]) == 2


def test_cancellation_inside_day_occupies_its_period_without_creating_a_gap() -> None:
    class_hours = grid(
        (1, "08:00:00", "08:45:00"),
        (2, "09:00:00", "09:45:00"),
        (3, "10:00:00", "10:45:00"),
        (4, "11:00:00", "11:45:00"),
    )
    lessons = [
        lesson(1),
        dict(lesson(2), type="cancelledLesson"),
        lesson(3),
        dict(lesson(4), type="cancelledLesson"),
    ]
    data = refresh(lessons, class_hours, datetime(2999, 1, 1, 9, 15))
    assert [row["type"] for row in data["today_lessons"]] == [
        "regularLesson",
        "cancelledLesson",
        "regularLesson",
        "cancelledLesson",
    ]
    assert schedule_views.get_current_lesson_state(data) == "No current lesson"
    assert schedule_views.get_next_lesson_state(data) == "Fach 3 at 10:00"


def test_time_derived_fields_are_the_documented_set() -> None:
    assert set(time_derived_fields([], T1)) == set(TIME_DERIVED_FIELDS)


def test_week_selections_are_monday_to_friday() -> None:
    rows = [{"date": (date(2999, 1, 5) + timedelta(days=n)).isoformat(), "type": "regularLesson"} for n in range(14)]
    fields = time_derived_fields(rows, datetime(2999, 1, 9, 12))  # Wednesday; Monday is 2999-01-07
    assert [row["date"] for row in fields["this_week"]] == [f"2999-01-{d:02}" for d in range(7, 12)]
    assert [row["date"] for row in fields["next_week"]] == [f"2999-01-{d:02}" for d in range(14, 19)]


# --- Change detection ------------------------------------------------------------


def test_extending_a_school_day_does_not_report_the_new_gap_as_an_added_lesson() -> None:
    class_hours = grid((1, "08:00:00", "08:45:00"), (2, "09:00:00", "09:45:00"), (3, "10:00:00", "10:45:00"))
    first = refresh([lesson(1)], class_hours, T1)
    data = refresh([lesson(1), lesson(3)], class_hours, T2, previous=first["schedule"])
    assert len(data["today_lessons"]) == 3
    assert [(row["type"], row["class_hour"]) for row in data["changes_detected"]["changes"]] == [("added", 3)]


def test_removed_and_modified_lessons() -> None:
    class_hours = grid((1, "08:00:00", "08:45:00"), (2, "09:00:00", "09:45:00"))
    first = refresh([lesson(1), lesson(2)], class_hours, T1)
    moved = lesson(1)
    moved["actualLesson"]["room"] = {"name": "R 9"}
    data = refresh([moved], class_hours, T2, previous=first["schedule"])
    changes = data["changes_detected"]
    assert (changes["has_changes"], changes["change_count"]) == (True, 2)
    assert [change["type"] for change in changes["changes"]] == ["modified", "removed"]
    assert changes["changes"][0]["field_changes"] == [
        {"field": "room", "display_name": "Room", "previous": "", "current": "R 9"}
    ]
    assert schedule_views.get_changes_detected_state(data) == "2 changes detected"
    attributes = schedule_views.get_changes_detected_attributes(data)
    assert (attributes["changes"][0]["room_old"], attributes["changes"][0]["room_new"]) == ("", "R 9")


def test_without_a_previous_poll_only_api_before_values_are_changes() -> None:
    changed = lesson(1)
    changed["originalLessons"] = [{"room": {"name": "R 1"}}]
    changed["actualLesson"]["room"] = {"name": "R 2"}
    data = refresh([changed, lesson(2)], [], T1)
    [change] = data["changes_detected"]["changes"]
    assert change["type"] == "modified"
    assert change["previous"]["room"] == "R 1"
    assert change["description"] == "Changes in Fach 1: Room"
