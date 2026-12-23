"""Pure helpers that read the shapes of Schulmanager answers.

``extract_items`` is the one definition of the list shapes Schulmanager answers
use, so an answer the client accepts as valid is also readable by its callers.
Supported shapes, in this order: ``data: [...]``, ``data: {key: [...]}`` and
``key: [...]`` on the top level.
"""

from __future__ import annotations

from typing import Any


def extract_items(payload: Any, key: str | None = None) -> list[Any] | None:
    """Return the item list of an answer, or None when it holds no list at all.

    An empty list is a valid answer and is returned as an empty list.
    """
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if isinstance(data, list):
        return data
    if key is not None:
        if isinstance(data, dict) and isinstance(data.get(key), list):
            return data[key]  # type: ignore[no-any-return]
        if isinstance(payload.get(key), list):
            return payload[key]  # type: ignore[no-any-return]
    return None


def items_or_empty(payload: Any, key: str | None = None) -> list[Any]:
    """extract_items for consumers that treat anything unusable as no items."""
    items = extract_items(payload, key)
    return items if items is not None else []


def parse_active_modules(data: Any) -> frozenset[str] | None:
    """Names of the school's active modules, or None when the answer is unusable.

    An empty list is a usable answer (no module active). Entries are objects with
    a ``name``; plain strings are accepted as well. Anything else means unknown.
    """
    if not isinstance(data, list):
        return None
    names = set()
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.add(item["name"])
        elif isinstance(item, str):
            names.add(item)
        else:
            return None
    return frozenset(names)
