"""Exams of ``exams/get-exams``: reading and sensor views.

Ported from the Home Assistant integration (``exam_sensors``) with unchanged
behaviour. The integration took "today" from Home Assistant's time zone
(``dt_util.now().date()``); here it is the ``today`` parameter, a local date
chosen by the caller.

The ``get_exams_*`` functions read a student's data dict whose ``exams`` key holds
the answer of ``get_exams`` (``data: [...]``, ``data: {exams: [...]}`` or
``exams: [...]``). Missing or odd values are treated as empty, never raised.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any


def _as_dict(value: Any) -> dict[str, Any]:
    """Return value as a dict, treating unavailable states as empty."""
    return value if isinstance(value, dict) else {}


def _as_exam_list(value: Any) -> list[dict[str, Any]]:
    """Return only dict exams from a value that should be a list."""
    if not isinstance(value, list):
        return []
    return [exam for exam in value if isinstance(exam, dict)]


def extract_exams(exams_data: Any) -> list[dict[str, Any]]:
    """Exam list of an answer; anything unusable is an empty list."""
    exams_data = _as_dict(exams_data)

    # Handle different data structures
    data = exams_data.get("data", [])
    if isinstance(data, list):
        return _as_exam_list(data)
    elif isinstance(data, dict):
        return _as_exam_list(data.get("exams", []))
    else:
        return _as_exam_list(exams_data.get("exams", []))


def format_exam_info(exam: dict[str, Any], today: date) -> dict[str, Any]:
    """Format exam data for consistent output."""
    exam = _as_dict(exam)

    # Extract subject name
    subject = exam.get("subject", {})
    subject_name = subject.get("name", "Unknown") if isinstance(subject, dict) else str(subject)

    # Extract exam type
    exam_type = exam.get("type", {})
    type_name = exam_type.get("name", "Exam") if isinstance(exam_type, dict) else str(exam_type)

    # Extract time from startClassHour
    start_class_hour = exam.get("startClassHour", {})
    time_str = ""
    class_hour_number = ""

    if isinstance(start_class_hour, dict):
        time_from = start_class_hour.get("from", "")
        time_until = start_class_hour.get("until", "")
        if time_from and time_until:
            time_str = f"{time_from[:5]}-{time_until[:5]}"  # Format: HH:MM-HH:MM
        elif time_from:
            time_str = time_from[:5]
        class_hour_number = start_class_hour.get("number", "")

    return {
        "subject": subject_name,
        "subject_abbreviation": subject.get("abbreviation", "") if isinstance(subject, dict) else "",
        "title": exam.get("title", exam.get("name", type_name)),
        "date": exam.get("date", ""),
        "time": time_str,
        "class_hour": class_hour_number,
        "room": exam.get("room", ""),  # May be empty in current data
        "teacher": exam.get("teacher", ""),  # May be empty in current data
        "type": type_name,
        "type_color": exam_type.get("color", "") if isinstance(exam_type, dict) else "",
        "comment": exam.get("comment", ""),
        "days_until": calculate_days_until(exam.get("date", ""), today),
    }


def _exams_of(student_data: dict[str, Any]) -> list[dict[str, Any]]:
    return extract_exams(_as_dict(student_data).get("exams", {}))


def _subjects(exams: list[dict[str, Any]]) -> list[str]:
    subjects = set()
    for exam in exams:
        subject = exam.get("subject", {})
        if isinstance(subject, dict):
            subjects.add(subject.get("name", "Unknown"))
        else:
            subjects.add(str(subject))
    return sorted(subjects)


def _between(exams: list[dict[str, Any]], first: date, last: date) -> list[dict[str, Any]]:
    first_str, last_str = first.isoformat(), last.isoformat()
    return [exam for exam in exams if first_str <= exam.get("date", "") <= last_str]


def _this_week(today: date) -> tuple[date, date]:
    monday = today - timedelta(days=today.weekday())
    return monday, monday + timedelta(days=4)


def _next_week(today: date) -> tuple[date, date]:
    next_monday = today + timedelta(days=(7 - today.weekday()))
    return next_monday, next_monday + timedelta(days=4)


def _upcoming_window(today: date) -> tuple[date, date]:
    return today, today + timedelta(days=30)


def get_exams_today_count(student_data: dict[str, Any], today: date) -> str:
    """Count of exams today."""
    today_str = today.isoformat()
    return str(len([exam for exam in _exams_of(student_data) if exam.get("date") == today_str]))


def get_exams_today_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """Attributes for the exams today sensor."""
    today_str = today.isoformat()
    exams_today = [exam for exam in _exams_of(student_data) if exam.get("date") == today_str]
    return {
        "exams": [format_exam_info(exam, today) for exam in exams_today],
        "count": len(exams_today),
    }


def get_exams_this_week_count(student_data: dict[str, Any], today: date) -> str:
    """Count of exams this week (Monday to Friday)."""
    return str(len(_between(_exams_of(student_data), *_this_week(today))))


def get_exams_this_week_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """Attributes for the exams this week sensor."""
    exams = _between(_exams_of(student_data), *_this_week(today))
    exams.sort(key=lambda x: x.get("date", ""))
    return {
        "exams": [format_exam_info(exam, today) for exam in exams],
        "count": len(exams),
        "subjects": _subjects(exams),
    }


def get_exams_next_week_count(student_data: dict[str, Any], today: date) -> str:
    """Count of exams next week (Monday to Friday)."""
    return str(len(_between(_exams_of(student_data), *_next_week(today))))


def get_exams_next_week_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """Attributes for the exams next week sensor."""
    exams = _between(_exams_of(student_data), *_next_week(today))
    exams.sort(key=lambda x: x.get("date", ""))
    return {
        "exams": [format_exam_info(exam, today) for exam in exams],
        "count": len(exams),
        "subjects": _subjects(exams),
    }


def get_exams_upcoming_count(student_data: dict[str, Any], today: date) -> str:
    """Count of upcoming exams (today and the next 30 days)."""
    return str(len(_between(_exams_of(student_data), *_upcoming_window(today))))


def get_exams_upcoming_attributes(student_data: dict[str, Any], today: date) -> dict[str, Any]:
    """Attributes for the upcoming exams sensor; the first exam is marked as the next one."""
    upcoming_exams = _between(_exams_of(student_data), *_upcoming_window(today))
    upcoming_exams.sort(key=lambda x: x.get("date", ""))

    attributes: dict[str, Any] = {
        "exams": [format_exam_info(exam, today) for exam in upcoming_exams],
        "count": len(upcoming_exams),
        "subjects": _subjects(upcoming_exams),
        "next_exam_date": upcoming_exams[0].get("date", "") if upcoming_exams else "",
    }

    # Mark the next exam
    for i, exam_info in enumerate(attributes["exams"]):
        exam_info["is_next_exam"] = i == 0

    return attributes


def calculate_days_until(date_str: str, today: date) -> int:
    """How many days from today until the exam date (0 for an unreadable date)."""
    try:
        exam_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        return (exam_date - today).days
    except (ValueError, TypeError):
        return 0


def get_exam_priority(exam: dict[str, Any]) -> int:
    """Exam priority for sorting (lower number = higher priority)."""
    exam_type = exam.get("type", {})
    if isinstance(exam_type, dict):
        type_name = exam_type.get("name", "").lower()
    else:
        type_name = str(exam_type).lower()

    # Priority order: Klassenarbeit > Test > Lernkontrolle > other
    if "klassenarbeit" in type_name or "klausur" in type_name:
        return 1
    elif "test" in type_name:
        return 2
    elif "lernkontrolle" in type_name or "lk" in type_name:
        return 3
    else:
        return 4


def format_exam_time_range(start_class_hour: dict[str, Any]) -> str:
    """Format exam time range for display."""
    if not isinstance(start_class_hour, dict):
        return ""

    time_from = start_class_hour.get("from", "")
    time_until = start_class_hour.get("until", "")

    if time_from and time_until:
        return f"{time_from[:5]}-{time_until[:5]}"
    elif time_from:
        return time_from[:5]  # type: ignore[no-any-return]
    else:
        return ""
