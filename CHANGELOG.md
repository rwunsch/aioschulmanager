# Changelog

## 0.3.0 (2026-12-31)

### Added

- `SchulmanagerAPI.batched()`: reads started together inside the block share one POST to
  `/api/calls`. Each caller gets only its own results, errors, retries and logins. A POST
  the server refuses as a whole with 403 or another 4xx (except 401, 408 and 429) is sent
  again one read at a time; a 401, server error, timeout or rate limit is shared, so an
  outage never leads to more POSTs. At most 20 requests per POST. `posts_sent` counts the
  POSTs a client sent.

### Changed

- Only one login runs at a time per client. Reads that find the session missing or
  rejected while another read logs in use that login's token, or its error, instead of
  sending their own login.
- `get_letters` no longer sends `user-can-get-notifications` with the letters; its answer
  was never used. One request less per letter fetch.

## 0.2.1 (2026-12-29)

### Added

- `NOTICE`: the school event parsing and the renewal of the bearer token follow
  MichelFR/ha-schulmanager-online (MIT). The file ships in the wheel and the sdist.
  No code changes.

## 0.2.0 (2026-12-23)

### Added

- `aioschulmanager.parsing` is now a package with pure parsers of Schulmanager answers, moved
  from the Home Assistant integration with unchanged behaviour. No network access and no Home
  Assistant imports; everything is exported from `aioschulmanager.parsing`.
  - `parsing.lessons`: `process_lesson` and `process_schedule` (from `get-actual-lessons` to
    processed lessons with period times), the excluded-subjects filter, the time-derived
    selections (`time_derived_fields`, `get_current_lesson`, `get_next_lesson`, today,
    tomorrow, next school day, this and next week) and `detect_changes`.
  - `parsing.periods`: period times from the school's class hours (including per-weekday
    times), the built-in fallback table and `add_free_hours_to_schedule`.
  - `parsing.schedule_views`: timetable sensor states and attributes from processed lessons.
  - `parsing.homework`: homework item subject, text and date, grouping by date and the
    homework sensor views.
  - `parsing.exams`: exam extraction and the exam sensor views.
  - `parsing.school_events`: school calendar events with recurrence (`parse_events`,
    `parse_categories`, `SchoolEvent`), plus `holidays_on` and `next_holiday`.
  - `parsing.meetings`: parent-teacher meetings, parent talks, conferences and new learning
    units (`parse_meetings`, `parse_rounds`, `parse_conferences`, `parse_courses`,
    `parse_new_units`, `Appointment`).
  - `parsing.institution`: `build_institution_display_info`.
  - `parsing.items_or_empty`.

### Changed

- Functions whose result depends on the current date or time take it as a parameter
  (`today: date`, `now: datetime`, `zone: tzinfo`) instead of reading a clock or a configured
  time zone. `now` for the lesson selections is a naive local datetime, as the integration
  used it. `extract_items` and `parse_active_modules` are unchanged and still importable from
  `aioschulmanager.parsing`.

## 0.1.0

- First release: asynchronous client for the Schulmanager Online API (login, multi-school
  accounts, two-factor codes, batched calls, bundleVersion discovery, rolling tokens).
