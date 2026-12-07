"""Per-occurrence visual markup position helpers."""

from __future__ import annotations

import math
from typing import Any


def displayed_tag(tag: dict[str, Any]) -> dict[str, Any]:
    """Copy a tag using a manual markup position when one has been saved."""
    adjusted_x, adjusted_y = tag.get("adjusted_x"), tag.get("adjusted_y")
    try:
        x, y = float(adjusted_x), float(adjusted_y)
    except (TypeError, ValueError, OverflowError):
        return dict(tag)
    if not (math.isfinite(x) and math.isfinite(y)):
        return dict(tag)
    return {**tag, "x": x, "y": y}


def move_markup(tag: dict[str, Any], center_x: float, center_y: float) -> None:
    """Save a visual position without modifying detected coordinates."""
    center_x, center_y = float(center_x), float(center_y)
    width, height = float(tag["w"]), float(tag["h"])
    if not all(math.isfinite(value) for value in (center_x, center_y, width, height)):
        raise ValueError("Markup position and dimensions must be finite")
    if width <= 0 or height <= 0:
        raise ValueError("Markup dimensions must be positive")
    tag["adjusted_x"] = center_x - width / 2
    tag["adjusted_y"] = center_y - height / 2


def restore_markup_position(tag: dict[str, Any], previous: dict[str, Any]) -> None:
    """Restore saved visual coordinates while leaving detection geometry intact."""
    for key in ("adjusted_x", "adjusted_y"):
        if previous.get(f"had_{key}"):
            tag[key] = previous.get(key)
        else:
            tag.pop(key, None)
