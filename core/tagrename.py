"""Helpers for safely renaming detected tag groups."""
from __future__ import annotations

from typing import Any


def normalised_original(tag: dict[str, Any]) -> str:
    """Exact immutable source spelling used as the rename group identity."""
    return str(tag.get("original_unit") or "")


def propagate_rename(tags: list[dict[str, Any]], current: dict[str, Any],
                     new_name: str, case_sensitive: bool = False) -> None:
    """Update editable names for this list's records in the same original-name group."""
    group = normalised_original(current)
    if case_sensitive:
        group = str(current.get("original_unit") or "").strip()
    if not group:
        current["unit"] = new_name
        return
    for tag in tags:
        other = normalised_original(tag)
        if other == group:
            tag["unit"] = new_name
