"""Identity-based selection helpers shared by the Floor and Unit Plan viewers."""
from __future__ import annotations

from typing import Any, Iterable


def toggle_selection(selected_ids: Iterable[str], record_id: str, *, additive: bool) -> list[str]:
    """Select one record, or Ctrl-toggle it while preserving selection order."""
    current = list(dict.fromkeys(str(value) for value in selected_ids if str(value)))
    record_id = str(record_id or "")
    if not record_id:
        return current
    if not additive:
        return [record_id]
    if record_id in current:
        return [value for value in current if value != record_id]
    return [*current, record_id]


def visible_record_ids(markers: Iterable[dict[str, Any]]) -> list[str]:
    """Unique underlying record IDs represented by visible marker instances."""
    return list(dict.fromkeys(
        str(marker.get("record_id") or marker.get("id") or "")
        for marker in markers
        if str(marker.get("record_id") or marker.get("id") or "")))


def rectangle_selection(markers: Iterable[dict[str, Any]], bounds: tuple[float, float, float, float],
                        selected_ids: Iterable[str] = (), *, additive: bool = False
                        ) -> list[str]:
    """Select visible records whose marker centers fall inside page-space bounds."""
    x0, y0, x1, y1 = bounds
    left, right = sorted((float(x0), float(x1)))
    top, bottom = sorted((float(y0), float(y1)))
    chosen = [str(marker.get("record_id") or marker.get("id") or "")
              for marker in markers
              if left <= float(marker.get("x", 0)) <= right
              and top <= float(marker.get("y", 0)) <= bottom]
    base = list(dict.fromkeys(str(value) for value in selected_ids if str(value))) \
        if additive else []
    return list(dict.fromkeys([*base, *(value for value in chosen if value)]))


def existing_record_ids(records: Iterable[dict[str, Any]], selected_ids: Iterable[str]) -> list[str]:
    """Keep only selected IDs belonging to the supplied workflow's active records."""
    active = {str(record.get("tag_id", "")) for record in records}
    return list(dict.fromkeys(str(value) for value in selected_ids
                              if str(value) in active))
