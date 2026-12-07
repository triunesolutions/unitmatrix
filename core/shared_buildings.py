"""Shared-building configuration, quantities, and derived annotation records."""
from __future__ import annotations

import hashlib
import colorsys
from typing import Any

from .summary import build_summary, group_id

ALL_BUILDINGS = "__UNIT_MATRIX_ALL_BUILDINGS__"
BUILDING_MARKER_OFFSET_PT = 20.0


def sync_shared_building_page_selection(state: Any, selected_page: Any,
                                        available_pages: list[int],
                                        page_count: int) -> int | None:
    """Update review navigation state for a valid, changed Shared Buildings page."""
    try:
        target = int(selected_page)
        total = int(page_count)
    except (TypeError, ValueError, OverflowError):
        return None
    if not 1 <= target <= total or target not in set(available_pages):
        return None
    try:
        current = int(state.get("review_page_tags"))
    except (TypeError, ValueError, OverflowError):
        current = None
    if target == current:
        return None
    view_state = state.setdefault(
        "review_view_tags", {"mode": "context", "focus_request": 0})
    view_state.setdefault("focus_request", 0)
    state["review_page_tags"] = target
    view_state["page_navigation"] = True
    view_state["focus_request"] += 1
    return target


def building_marker_color(building: str) -> str:
    """Return a stable, distinct marker color for a configured building name."""
    digest = hashlib.sha256(str(building).casefold().encode("utf-8")).digest()
    hue = int.from_bytes(digest[:4], "big") / 2**32
    red, green, blue = colorsys.hsv_to_rgb(hue, 0.76, 0.88)
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in (red, green, blue))


def normalise_building_names(names: list[Any] | tuple[Any, ...]) -> list[str]:
    """Trim building names and remove duplicates without losing entered spelling."""
    result: list[str] = []
    seen: set[str] = set()
    for value in names:
        name = " ".join(str(value or "").split())
        key = name.casefold()
        if name and key not in seen:
            result.append(name)
            seen.add(key)
    return result


def parse_building_names(text: str) -> list[str]:
    """Parse a newline-separated building list, trimming and deduplicating names."""
    return normalise_building_names(str(text or "").splitlines())


def apply_bulk_building_names(configuration: dict[Any, Any], page: int,
                              names: list[Any] | tuple[Any, ...],
                              mode: str) -> dict[str, list[str]]:
    """Apply bulk names to one page while preserving the page-to-list data model."""
    unique_names = normalise_building_names(names)
    if not unique_names:
        raise ValueError("At least one nonblank building name is required.")
    if mode == "add":
        unique_names = normalise_building_names(
            [*assigned_buildings(configuration, page), *unique_names])
    elif mode != "replace":
        raise ValueError("Bulk assignment mode must be 'add' or 'replace'.")
    return set_page_buildings(configuration, page, unique_names)


def set_page_buildings(configuration: dict[Any, Any], page: int,
                       names: list[Any] | tuple[Any, ...]) -> dict[str, list[str]]:
    """Return a cleaned copy of the page-to-buildings configuration."""
    cleaned: dict[str, list[str]] = {}
    for page_key, values in (configuration or {}).items():
        try:
            page_number = str(int(page_key))
        except (TypeError, ValueError):
            continue
        if isinstance(values, (list, tuple)):
            unique = normalise_building_names(values)
            if unique:
                cleaned[page_number] = unique
    page_key = str(int(page))
    unique = normalise_building_names(names)
    if unique:
        cleaned[page_key] = unique
    else:
        cleaned.pop(page_key, None)
    return cleaned


def assigned_buildings(configuration: dict[Any, Any], page: int) -> list[str]:
    """Get the configured building names for a page, with duplicates removed."""
    values = (configuration or {}).get(str(int(page)))
    if values is None:
        values = (configuration or {}).get(int(page), [])
    return normalise_building_names(values if isinstance(values, (list, tuple)) else [])


def all_building_names(configuration: dict[Any, Any]) -> list[str]:
    names = [name for values in (configuration or {}).values()
             if isinstance(values, (list, tuple)) for name in values]
    return sorted(normalise_building_names(names), key=str.casefold)


def build_shared_summary(records: list[dict[str, Any]], corrections: dict[str, int],
                         configuration: dict[Any, Any]) -> list[dict[str, Any]]:
    """Build label summaries with sharing applied once and corrections kept final.

    A corrected group quantity is authoritative, matching the existing correction
    semantics. Otherwise each physical occurrence contributes once per assigned
    building, or once when its page has no building assignment.
    """
    rows = build_summary(records, corrections, "floor")
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(group_id(record, "floor"), []).append(record)
    for row in rows:
        identifier = row["Group ID"]
        if identifier in corrections:
            calculated = int(corrections[identifier])
        else:
            calculated = sum(max(1, len(assigned_buildings(configuration, int(record["page"]))))
                             for record in grouped.get(identifier, []))
        row["Calculated Qty"] = calculated
    return rows


def build_annotation_records(tags: list[dict[str, Any]],
                             configuration: dict[Any, Any]) -> list[dict[str, Any]]:
    """Derive one viewer/export record per building without duplicating detections."""
    annotations: list[dict[str, Any]] = []
    for tag in tags:
        original_id = str(tag.get("tag_id") or "")
        buildings = assigned_buildings(configuration, int(tag["page"]))
        if not buildings:
            annotations.append({**tag, "annotation_id": original_id,
                                "original_tag_id": original_id,
                                "generated_annotation_id": "",
                                "building": "", "generated": False})
            continue
        for position, building in enumerate(buildings):
            generated = position > 0
            suffix = hashlib.sha256(building.casefold().encode("utf-8")).hexdigest()[:16]
            annotation_id = f"shared:{original_id}:{suffix}" if generated else original_id
            annotations.append({**tag, "annotation_id": annotation_id,
                                "original_tag_id": original_id,
                                "generated_annotation_id": annotation_id if generated else "",
                                "building": building, "generated": generated,
                                # Used only by viewer/export drawing; physical coordinates
                                # on this derived record remain identical to the source.
                                "display_offset_x": position * BUILDING_MARKER_OFFSET_PT,
                                "building_color": building_marker_color(building)})
    return annotations


def visible_annotation_records(annotations: list[dict[str, Any]],
                               selected_building: str = ALL_BUILDINGS,
                               page: int | None = None) -> list[dict[str, Any]]:
    """Filter derived viewer records while preserving each annotation identity."""
    return [record for record in annotations
            if (page is None or int(record.get("page", 0)) == int(page))
            and (selected_building == ALL_BUILDINGS
                 or str(record.get("building") or "").casefold()
                 == str(selected_building).casefold())]


def original_tag_id(annotation_id: str, annotations: list[dict[str, Any]]) -> str:
    """Resolve a generated annotation identity to its original physical tag ID."""
    record = next((item for item in annotations
                   if str(item.get("annotation_id")) == str(annotation_id)), None)
    return str(record.get("original_tag_id") or record.get("tag_id") or "") if record else str(annotation_id)
