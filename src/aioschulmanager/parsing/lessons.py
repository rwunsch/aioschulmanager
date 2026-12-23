"""Timetable lessons: from the ``get-actual-lessons`` answer to processed lessons.

Ported from the Home Assistant integration, where this logic lived as methods of
the data update coordinator (``_process_schedule_data``, ``_process_lesson``, the
time-derived selectors and the change detection) and in ``schedule_filter``. The
behaviour is unchanged. Two differences in form only:

* The current time is a parameter. The integration read it from Home Assistant's
  configured time zone and dropped the tzinfo (``dt_util.now().replace(tzinfo=None)``),
  because lesson dates and times are the school's local wall-clock values. ``now``
  must therefore be a **naive** local datetime; ``today`` a local date.
* Change detection takes the previous schedule as a parameter instead of reading
  the coordinator's ``previous_data``.

A processed lesson is a plain dict with snake_case keys (``date``,
``class_hour_number``, ``start_time``, ``end_time``, ``subject``, ``subject_name``,
``subject_abbreviation``, ``room``, ``teachers``, ``is_substitution``, ``type``,
``comment``, ``course_id`` and, when the API names them, ``original_*`` values).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from .periods import (
    class_hour_for_date,
    find_class_hour,
    find_period_times,
    is_active_lesson,
    is_free_hour,
)

_LOGGER = logging.getLogger(__name__)

# Option key of the integration that names subjects a student does not take.
OPT_EXCLUDED_SUBJECTS = "excluded_subjects"

# Fields of a student's data that depend on the current time, not only on the server's answer.
TIME_DERIVED_FIELDS = (
    "current_lesson",
    "next_lesson",
    "today_lessons",
    "today_changes",
    "tomorrow_lessons",
    "next_school_day",
    "this_week",
    "next_week",
)


# --- Excluded subjects --------------------------------------------------------


def excluded_subjects(options: Any) -> set[str]:
    """Abbreviations (or names) from the comma-separated option, case-insensitive."""
    value = (options or {}).get(OPT_EXCLUDED_SUBJECTS) or ""
    if not isinstance(value, str):
        return set()
    return {part.strip().casefold() for part in value.split(",") if part.strip()}


def is_excluded(lesson: dict[str, Any], excluded: set[str]) -> bool:
    """A lesson whose current or (when it has none) original subject is excluded."""
    if not excluded:
        return False
    current = [lesson.get("subject_abbreviation"), lesson.get("subject_name")]
    if not any(isinstance(value, str) and value.strip() for value in current):
        current = [lesson.get("original_subject_abbreviation"), lesson.get("original_subject")]
    return any(isinstance(value, str) and value.strip().casefold() in excluded for value in current)


def filter_excluded(lessons: list[dict[str, Any]], options: Any) -> list[dict[str, Any]]:
    """Leave out lessons of the subjects named in ``options["excluded_subjects"]``."""
    excluded = excluded_subjects(options)
    if not excluded:
        return lessons
    return [lesson for lesson in lessons if not is_excluded(lesson, excluded)]


# --- Processing ---------------------------------------------------------------


def format_teacher_info(teachers: Any) -> list[dict[str, Any]]:
    """Normalize teacher lists to the integration's attribute shape."""
    teacher_info: list[dict[str, Any]] = []
    if not isinstance(teachers, list):
        return teacher_info

    for teacher in teachers:
        if isinstance(teacher, dict):
            firstname = teacher.get("firstname", "")
            lastname = teacher.get("lastname", "")
            full_name = teacher.get("name") or f"{firstname} {lastname}".strip()
            abbrev = teacher.get("abbreviation", "")
            teacher_info.append(
                {
                    "name": full_name,
                    "firstname": firstname,
                    "lastname": lastname,
                    "abbreviation": abbrev,
                }
            )

    return teacher_info


def set_primary_teacher_fields(lesson: dict[str, Any]) -> None:
    """Set convenience fields from the first teacher."""
    teachers = lesson.get("teachers", [])
    if not teachers:
        return

    primary_teacher = teachers[0]
    lesson["teacher"] = primary_teacher.get("abbreviation", "")
    lesson["teacher_firstname"] = primary_teacher.get("firstname", "")
    lesson["teacher_lastname"] = primary_teacher.get("lastname", "")
    lesson["teacher_abbreviation"] = primary_teacher.get("abbreviation", "")


def _get_named_value(value: Any) -> str:
    """Return the display name from API objects or plain strings."""
    if isinstance(value, dict):
        return value.get("name", "")  # type: ignore[no-any-return]
    if isinstance(value, str):
        return value
    return ""


def _get_abbreviation_value(value: Any) -> str:
    """Return the abbreviation from API objects."""
    if isinstance(value, dict):
        return value.get("abbreviation", "")  # type: ignore[no-any-return]
    return ""


def _get_original_lesson_data(lesson: dict[str, Any], actual_lesson: dict[str, Any]) -> dict[str, Any]:
    """Extract original lesson details from known Schulmanager API shapes."""
    original_lessons = lesson.get("originalLessons")
    if isinstance(original_lessons, list) and original_lessons:
        first_lesson = original_lessons[0]
        if isinstance(first_lesson, dict):
            return first_lesson

    for key in ("originalLesson", "lesson"):
        candidate = lesson.get(key)
        if isinstance(candidate, dict) and candidate is not actual_lesson:
            return candidate

    return lesson


def calculate_times_for_hour(
    hour_number: Any,
    class_hours: list[dict[str, Any]] | None = None,
    lesson_date: Any = None,
) -> tuple[str, str]:
    """Start and end time of an hour from the given school's class hours.

    class_hours must be the grid of the school the lesson belongs to. Without a
    matching value the built-in table applies.
    """
    try:
        # Convert hour_number to int if it's a string
        if isinstance(hour_number, str):
            hour_number = int(hour_number)
        elif hour_number is None:
            hour_number = 1
    except (ValueError, TypeError):
        hour_number = 1

    return find_period_times(class_hours, hour_number, lesson_date)


def enhance_lesson_with_calculated_times(
    lesson: dict[str, Any], class_hours: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Fill in missing start/end times from the school's class hours.

    Times the API gave explicitly are kept; only missing values are added.
    Lessons without an hour number (AGs, special events) keep what the API gave.
    The lesson is changed in place and returned.
    """
    hour_number = lesson.get("class_hour_number")
    if hour_number and (not lesson.get("start_time") or not lesson.get("end_time")):
        start_time, end_time = calculate_times_for_hour(hour_number, class_hours, lesson.get("date"))
        lesson["start_time"] = lesson.get("start_time") or start_time
        lesson["end_time"] = lesson.get("end_time") or end_time

    return lesson


def process_lesson(lesson: Any, class_hours: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Process a single lesson of a ``get-actual-lessons`` answer; None when unusable."""
    try:
        if not isinstance(lesson, dict):
            return None

        # Extract actual lesson data (API structure: lesson.actualLesson contains the details)
        actual_lesson = lesson.get("actualLesson", {}) or {}
        event_data = lesson.get("event", {}) or {}
        class_hour = lesson.get("classHour", {}) or {}
        lesson_type = lesson.get("type", "regularLesson")
        if not isinstance(actual_lesson, dict):
            actual_lesson = {}
        if not isinstance(event_data, dict):
            event_data = {}
        if not isinstance(class_hour, dict):
            class_hour = {}

        # Extract basic information
        class_hour_num = class_hour.get("number")
        if class_hour_num:
            try:
                class_hour_num = int(class_hour_num)
            except (ValueError, TypeError):
                class_hour_num = None

        # Safely extract subject and room (handle None values)
        subject_data = actual_lesson.get("subject", {}) or {}
        room_data = actual_lesson.get("room", {}) or {}
        event_title = event_data.get("text", "") if lesson.get("type") == "event" else ""
        event_rooms = event_data.get("rooms", [])
        event_room = ""
        if isinstance(event_rooms, list) and event_rooms and isinstance(event_rooms[0], dict):
            event_room = event_rooms[0].get("name", "")
        lesson_teachers = (
            event_data.get("teachers", []) if lesson.get("type") == "event" else actual_lesson.get("teachers", [])
        )
        original_lesson = _get_original_lesson_data(lesson, actual_lesson)
        original_subject_data = original_lesson.get("subject") or lesson.get("originalSubject") or {}
        original_room_data = original_lesson.get("room") or lesson.get("originalRoom") or {}
        original_subject = _get_named_value(original_subject_data)
        original_room = _get_named_value(original_room_data)
        is_cancelled = lesson_type == "cancelledLesson"
        # A lesson names its period with the normal times. The school's grid may
        # have other times for this weekday.
        grid_hour = find_class_hour(class_hours, class_hour_num) if class_hour_num else None
        weekday_times = class_hour_for_date(grid_hour, lesson.get("date")) if grid_hour else {}
        if grid_hour:
            class_hour = {
                **class_hour,
                **{
                    field: weekday_times[field]
                    for field in ("from", "until")
                    if weekday_times.get(field) != grid_hour.get(field)
                    and class_hour.get(field) in (None, "", grid_hour.get(field))
                },
            }
        display_subject = event_title or subject_data.get("name", "")

        processed: dict[str, Any] = {
            "id": actual_lesson.get("lessonId", lesson.get("id")),
            "date": lesson.get("date"),
            "class_hour_number": class_hour_num,
            "start_time": class_hour.get("from"),
            "end_time": class_hour.get("until"),
            "subject": display_subject,
            "subject_name": display_subject,
            "subject_abbreviation": subject_data.get("abbreviation", ""),
            "room": event_room or room_data.get("name", ""),
            "teachers": lesson_teachers or [],
            "is_substitution": (
                not is_cancelled and (lesson_type == "substitution" or lesson.get("isSubstitution", False))
            ),
            "type": lesson_type,
            "comment": lesson.get("comment", ""),
            # Course of the lesson (get_schedule; parallel courses of one subject)
            "course_id": actual_lesson.get("courseId") or original_lesson.get("courseId"),
        }

        if original_subject:
            processed["original_subject"] = original_subject
            processed["original_subject_abbreviation"] = _get_abbreviation_value(original_subject_data)

        if original_room:
            processed["original_room"] = original_room

        original_teachers = original_lesson.get("teachers") or lesson.get("originalTeachers")
        if not original_teachers and lesson.get("originalTeacher"):
            original_teachers = [lesson["originalTeacher"]]
        if original_teachers:
            processed["original_teachers"] = original_teachers

        original_comment = original_lesson.get("comment") or lesson.get("originalComment")
        if original_comment:
            processed["original_comment"] = original_comment

        # If class_hour_number or times are missing, calculate them
        processed = enhance_lesson_with_calculated_times(processed, class_hours)

        # Handle teacher information
        teachers = processed["teachers"]
        if teachers and isinstance(teachers, list):
            # Extract teacher names and abbreviations
            teacher_info = format_teacher_info(teachers)
            processed["teachers"] = teacher_info

            # Add primary teacher info for easy access
            set_primary_teacher_fields(processed)

        # Handle original teacher for substitutions
        if processed["is_substitution"] and lesson.get("originalTeacher"):
            processed["original_teacher"] = lesson["originalTeacher"]

        return processed

    except Exception as e:  # noqa: BLE001  one odd lesson must not break the schedule
        _LOGGER.warning("Failed to process lesson (%s)", type(e).__name__)
        return None


def process_schedule(
    schedule_data: Any,
    class_hours: list[dict[str, Any]] | None = None,
    options: Any = None,
) -> list[dict[str, Any]]:
    """Process and normalize a schedule answer (``{"lessons": [...]}``).

    class_hours is the grid of the school this schedule belongs to; lessons
    without times get theirs from it. ``options`` may carry the integration's
    ``excluded_subjects`` option (see :func:`filter_excluded`). Free hours are not
    added here: see :func:`aioschulmanager.parsing.add_free_hours_to_schedule`.
    """
    if not isinstance(schedule_data, dict):
        return []

    lessons = schedule_data.get("lessons", [])
    if not isinstance(lessons, list):
        return []

    processed_lessons = []

    for lesson in lessons:
        if not isinstance(lesson, dict):
            continue
        processed_lesson = process_lesson(lesson, class_hours)
        if processed_lesson:
            processed_lessons.append(processed_lesson)

    # Subjects the student does not take (option), for every schedule output
    processed_lessons = filter_excluded(processed_lessons, options)

    # Sort by date and time
    processed_lessons.sort(key=lambda x: (x.get("date") or "", x.get("start_time") or ""))

    # Ensure lessons have times based on their API-provided period numbers. The API
    # already provides the correct class_hour_number in classHour.number; only
    # missing times are set from the school's class hours.
    for lesson in processed_lessons:
        enhance_lesson_with_calculated_times(lesson, class_hours)

    return processed_lessons


# --- Time-derived views -------------------------------------------------------


def parse_lesson_datetime(lesson: dict[str, Any]) -> datetime | None:
    """Parse lesson date and start time into a naive (school-local) datetime."""
    try:
        date_str = lesson["date"]
        time_str = lesson["start_time"]

        if not date_str or not time_str:
            return None

        datetime_str = f"{date_str} {time_str}"
        return datetime.strptime(datetime_str, "%Y-%m-%d %H:%M:%S")

    except (ValueError, KeyError) as e:
        _LOGGER.debug("Failed to parse lesson datetime (%s)", type(e).__name__)
        return None


def parse_lesson_end_datetime(lesson: dict[str, Any]) -> datetime | None:
    """Parse lesson date and end time into a naive (school-local) datetime."""
    try:
        date_str = lesson["date"]
        time_str = lesson["end_time"]

        if not date_str or not time_str:
            return None

        datetime_str = f"{date_str} {time_str}"
        return datetime.strptime(datetime_str, "%Y-%m-%d %H:%M:%S")

    except (ValueError, KeyError) as e:
        _LOGGER.debug("Failed to parse lesson end datetime (%s)", type(e).__name__)
        return None


def get_current_lesson(lessons: list[dict[str, Any]], now: datetime) -> dict[str, Any] | None:
    """The currently active lesson. ``now`` is a naive local datetime."""
    for lesson in lessons:
        if not is_active_lesson(lesson):
            continue
        lesson_start = parse_lesson_datetime(lesson)
        lesson_end = parse_lesson_end_datetime(lesson)

        if lesson_start and lesson_end and lesson_start <= now <= lesson_end:
            return lesson

    return None


def get_next_lesson(lessons: list[dict[str, Any]], now: datetime) -> dict[str, Any] | None:
    """The next upcoming lesson. ``now`` is a naive local datetime."""
    for lesson in lessons:
        if not is_active_lesson(lesson):
            continue
        lesson_datetime = parse_lesson_datetime(lesson)
        if lesson_datetime and lesson_datetime > now:
            return lesson

    return None


def get_today_lessons(lessons: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Lessons of ``today``."""
    today_str = today.isoformat()
    return [lesson for lesson in lessons if lesson.get("date") == today_str]


def get_tomorrow_lessons(lessons: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Lessons of the day after ``today`` (literal next calendar day)."""
    tomorrow = (today + timedelta(days=1)).isoformat()
    return [lesson for lesson in lessons if lesson.get("date") == tomorrow]


def get_today_changes(lessons: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Lessons of ``today`` that have changes (substitutions, cancellations)."""
    today_str = today.isoformat()
    changes = []

    for lesson in lessons:
        if lesson.get("date") == today_str and (
            lesson.get("is_substitution") or lesson.get("type") in ["changedLesson", "cancelledLesson"]
        ):
            changes.append(lesson)

    return changes


def get_this_week_lessons(lessons: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """All lessons of the week of ``today`` (Monday to Friday)."""
    monday = today - timedelta(days=today.weekday())
    friday = monday + timedelta(days=4)

    monday_str = monday.isoformat()
    friday_str = friday.isoformat()

    week_lessons = []
    for lesson in lessons:
        lesson_date = lesson.get("date", "")
        if monday_str <= lesson_date <= friday_str:
            week_lessons.append(lesson)

    return week_lessons


def get_next_week_lessons(lessons: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """All lessons of the week after the week of ``today`` (Monday to Friday)."""
    next_monday = today + timedelta(days=(7 - today.weekday()))
    next_friday = next_monday + timedelta(days=4)

    monday_str = next_monday.isoformat()
    friday_str = next_friday.isoformat()

    week_lessons = []
    for lesson in lessons:
        lesson_date = lesson.get("date", "")
        if monday_str <= lesson_date <= friday_str:
            week_lessons.append(lesson)

    return week_lessons


def get_next_school_day_lessons(lessons: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Lessons of the next day after ``today`` with an active lesson or event, within seven days."""
    for days_ahead in range(1, 8):
        date_str = (today + timedelta(days=days_ahead)).isoformat()
        day_lessons = [lesson for lesson in lessons if lesson.get("date") == date_str]
        if any(is_active_lesson(lesson) for lesson in day_lessons):
            return day_lessons
    return []


def time_derived_fields(schedule: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Every field of :data:`TIME_DERIVED_FIELDS` for a processed schedule.

    ``now`` is a naive local datetime; its date is "today".
    """
    today = now.date()
    return {
        "current_lesson": get_current_lesson(schedule, now),
        "next_lesson": get_next_lesson(schedule, now),
        "today_lessons": get_today_lessons(schedule, today),
        "today_changes": get_today_changes(schedule, today),
        "tomorrow_lessons": get_tomorrow_lessons(schedule, today),
        "next_school_day": get_next_school_day_lessons(schedule, today),
        "this_week": get_this_week_lessons(schedule, today),
        "next_week": get_next_week_lessons(schedule, today),
    }


# --- Change detection ---------------------------------------------------------


def compare_lessons(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any] | None:
    """Compare two lessons and return change information if different."""
    changes_found: list[dict[str, Any]] = []

    # Check key fields for changes
    fields_to_check = [
        ("subject", "Subject"),
        ("room", "Room"),
        ("start_time", "Start time"),
        ("end_time", "End time"),
        ("teachers", "Teachers"),
        ("is_substitution", "Substitution status"),
        ("type", "Lesson type"),
        ("comment", "Comment"),
    ]

    for field, display_name in fields_to_check:
        prev_value = previous.get(field)
        curr_value = current.get(field)

        # Special handling for teachers (list comparison)
        if field == "teachers":
            prev_teachers = [t.get("abbreviation", "") for t in (prev_value or [])]
            curr_teachers = [t.get("abbreviation", "") for t in (curr_value or [])]
            if prev_teachers != curr_teachers:
                changes_found.append(
                    {
                        "field": field,
                        "display_name": display_name,
                        "previous": ", ".join(prev_teachers),
                        "current": ", ".join(curr_teachers),
                    }
                )
        else:
            if prev_value != curr_value:
                changes_found.append(
                    {
                        "field": field,
                        "display_name": display_name,
                        "previous": prev_value,
                        "current": curr_value,
                    }
                )

    if changes_found:
        return {
            "type": "modified",
            "date": current.get("date", ""),
            "class_hour": current.get("class_hour_number", ""),
            "current": current,
            "previous": previous,
            "field_changes": changes_found,
            "description": (
                f"Changes in {current.get('subject', 'Unknown')}: "
                f"{', '.join([c['display_name'] for c in changes_found])}"
            ),
        }

    return None


def has_original_lesson_values(lesson: dict[str, Any]) -> bool:
    """Return true when the API exposed any before-value for the lesson."""
    return any(
        lesson.get(key) is not None
        for key in (
            "original_subject",
            "original_room",
            "original_teachers",
            "original_comment",
        )
    )


def build_original_lesson_change(current: dict[str, Any]) -> dict[str, Any] | None:
    """Build a synthetic previous lesson from API original_* values."""
    if current.get("type") in ("cancelledLesson", "event"):
        return None

    if not has_original_lesson_values(current):
        return None

    previous = dict(current)

    if "original_subject" in current:
        previous["subject"] = current["original_subject"]
        previous["subject_name"] = current["original_subject"]
        previous["subject_abbreviation"] = current.get("original_subject_abbreviation", "")

    if "original_room" in current:
        previous["room"] = current["original_room"]

    if "original_teachers" in current:
        previous["teachers"] = format_teacher_info(current["original_teachers"])
        set_primary_teacher_fields(previous)

    if "original_comment" in current:
        previous["comment"] = current["original_comment"]

    change = compare_lessons(previous, current)
    if change:
        change["previous"] = previous
        change["description"] = (
            f"Changes in {current.get('subject', 'Unknown')}: "
            f"{', '.join([c['display_name'] for c in change['field_changes']])}"
        )

    return change


def detect_original_lesson_changes(current_schedule: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect API-provided changes when no previous poll is available."""
    changes = []

    for current_lesson in current_schedule:
        change = build_original_lesson_change(current_lesson)
        if change:
            changes.append(change)

    return changes


def detect_changes(
    previous_schedule: list[dict[str, Any]] | None, current_schedule: list[dict[str, Any]]
) -> dict[str, Any]:
    """Detect changes between the previous and the current processed schedule.

    ``previous_schedule`` is None when there is no previous poll; then only the
    before-values the API names on the lessons themselves are reported.
    """
    if previous_schedule is None:
        changes = detect_original_lesson_changes(current_schedule)
        return {"has_changes": len(changes) > 0, "changes": changes, "change_count": len(changes)}

    changes = []

    # Create lookup dictionaries for easier comparison
    previous_lookup = {}
    for lesson in previous_schedule:
        if is_free_hour(lesson):
            continue
        key = f"{lesson.get('date', '')}_{lesson.get('class_hour_number', '')}"
        previous_lookup[key] = lesson

    current_lookup = {}
    for lesson in current_schedule:
        if is_free_hour(lesson):
            continue
        key = f"{lesson.get('date', '')}_{lesson.get('class_hour_number', '')}"
        current_lookup[key] = lesson

    # Check for changes in existing lessons
    for key, current_lesson in current_lookup.items():
        # Cancellations and school events are explicit schedule entries, not
        # field edits to the original lesson. Their original values remain
        # available on the schedule item and are rendered as such.
        if current_lesson.get("type") in ("cancelledLesson", "event"):
            continue

        original_change = build_original_lesson_change(current_lesson)
        if original_change:
            changes.append(original_change)
            continue

        if key in previous_lookup:
            previous_lesson = previous_lookup[key]
            change = compare_lessons(previous_lesson, current_lesson)
            if change:
                changes.append(change)
        else:
            # New lesson added
            changes.append(
                {
                    "type": "added",
                    "date": current_lesson.get("date", ""),
                    "class_hour": current_lesson.get("class_hour_number", ""),
                    "current": current_lesson,
                    "previous": None,
                    "description": f"New lesson added: {current_lesson.get('subject', 'Unknown')}",
                }
            )

    # Check for removed lessons
    for key, previous_lesson in previous_lookup.items():
        if key not in current_lookup:
            changes.append(
                {
                    "type": "removed",
                    "date": previous_lesson.get("date", ""),
                    "class_hour": previous_lesson.get("class_hour_number", ""),
                    "current": None,
                    "previous": previous_lesson,
                    "description": f"Lesson removed: {previous_lesson.get('subject', 'Unknown')}",
                }
            )

    return {"has_changes": len(changes) > 0, "changes": changes, "change_count": len(changes)}
