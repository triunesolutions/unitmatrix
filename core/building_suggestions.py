"""Evidence-based building-name suggestions from drawing text."""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Iterable

from .detect import detect_floor_level, page_title
from .sheets import sheet_number
from .sorting import natural_key

_NUMBERED_FLOOR = re.compile(
    r"^\s*(LEVEL|FLOOR)\s*[-:#]?\s*(\d{1,3})([A-Z]?)\b", re.IGNORECASE)
_BUILDING_IDENTIFIER = re.compile(
    r"^\s*(BUILDING|BLDG\.?|TOWER|WING)\s*(?:NO\.?\s*)?[:#-]?\s*"
    r"([A-Z0-9]+(?:[.-][A-Z0-9]+)*)\b", re.IGNORECASE)
_NON_IDENTIFIERS = {"PLAN", "SCHEDULE", "TYPE", "TYP", "SECTION", "DETAIL",
                    "ELEVATION", "NOTES", "MATRIX", "LEVEL", "FLOOR"}
_SEQUENCE_FLOOR = re.compile(r"^(LEVEL|FLOOR)\s+(\d{1,3})$", re.IGNORECASE)


def _lines(page: Any) -> list[str]:
    return [" ".join(span.get("text", "") for span in line.get("spans", [])).strip()
            for block in page.get_text("dict").get("blocks", [])
            for line in block.get("lines", [])]


def _page_reference(page_number: int, sheet: str) -> str:
    return f"Page {page_number}" + (f" · Sheet {sheet}" if sheet else "")


def suggest_building_names(document: Any) -> list[dict[str, Any]]:
    """Find explicit floor/building labels and conservative, clearly marked gaps.

    Every result has a ``kind`` of ``direct`` or ``inferred``, an evidence string,
    and source page references. Sequence gaps are proposed only when a single missing
    integer is bounded by at least two directly observed values on each side.
    """
    evidence_by_name: dict[str, dict[str, Any]] = {}

    def add(name: str, page_number: int, sheet: str, evidence: str) -> None:
        clean = " ".join(name.upper().split())
        if not clean:
            return
        item = evidence_by_name.setdefault(
            clean, {"pages": set(), "sheets": {}, "evidence": set()})
        item["pages"].add(page_number)
        item["sheets"][page_number] = sheet
        item["evidence"].add(evidence)

    for page_number, page in enumerate(document, start=1):
        title = " ".join(page_title(page).upper().split())
        sheet = sheet_number(page)
        detected_floor = " ".join(detect_floor_level(page).upper().split())
        for line in _lines(page):
            clean_line = " ".join(line.upper().split())
            title_line = bool(title and clean_line == title)
            floor_match = _NUMBERED_FLOOR.match(clean_line)
            if floor_match:
                prefix, number, suffix = floor_match.groups()
                name = f"{prefix.upper()} {number}{suffix.upper()}"
                source = "Drawing title" if title_line else "Explicit floor/level label"
                if detected_floor == f"{prefix.upper()} {number}{suffix.upper()}":
                    source += "; confirmed by page floor-title extraction"
                add(name, page_number, sheet, source)
            elif detected_floor and clean_line.startswith(detected_floor):
                # The existing floor-title extractor recognizes named floors too.
                source = "Drawing title" if title_line else "Explicit floor/level label"
                add(detected_floor, page_number, sheet, source)

            building_match = _BUILDING_IDENTIFIER.match(clean_line)
            if building_match:
                prefix, identifier = building_match.groups()
                if identifier not in _NON_IDENTIFIERS:
                    canonical_prefix = "BLDG" if prefix.startswith("BLDG") else prefix
                    source = ("Drawing title" if title_line
                              else "Explicit building identifier")
                    add(f"{canonical_prefix.upper()} {identifier.upper()}",
                        page_number, sheet, source)

    results: list[dict[str, Any]] = []
    for name, evidence in evidence_by_name.items():
        pages = sorted(evidence["pages"])
        page_refs = [_page_reference(number, evidence["sheets"].get(number, ""))
                     for number in pages]
        evidence_labels = sorted(evidence["evidence"])
        if len(pages) > 1:
            evidence_labels.append(f"repeated on {len(pages)} pages")
        results.append({"name": name, "kind": "direct",
                        "evidence": "; ".join(evidence_labels),
                        "source_pages": pages, "source_refs": page_refs})

    numeric: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    for item in results:
        match = _SEQUENCE_FLOOR.fullmatch(item["name"])
        if match:
            prefix, number = match.groups()
            numeric[prefix.upper()][int(number)] = item
    inferred: list[dict[str, Any]] = []
    for prefix, values in numeric.items():
        numbers = sorted(values)
        if len(numbers) < 4 or numbers[-1] - numbers[0] + 1 - len(numbers) != 1:
            continue
        missing = next((value for value in range(numbers[0], numbers[-1] + 1)
                        if value not in values), None)
        if (missing is None or any(value not in values
                                   for value in (missing - 2, missing - 1,
                                                 missing + 1, missing + 2))):
            continue
        left, right = values[missing - 1], values[missing + 1]
        source_pages = sorted(set(left["source_pages"] + right["source_pages"]))
        refs = sorted(set(left["source_refs"] + right["source_refs"]))
        name = f"{prefix} {missing}"
        inferred.append({"name": name, "kind": "inferred",
                         "evidence": ("Sequence inference only; not directly found in text. "
                                      f"Gap bounded by {left['name']} and {right['name']}."),
                         "source_pages": source_pages, "source_refs": refs})

    return sorted([*results, *inferred],
                  key=lambda item: (item["name"].casefold(),
                                   item["kind"] != "direct"))


def selected_suggestion_names(suggestions: list[dict[str, Any]],
                              selected_names: Iterable[str]) -> list[str]:
    """Return selected suggestion labels once, in the displayed suggestion order."""
    selected = {" ".join(str(name or "").split()).casefold()
                for name in selected_names}
    result = []
    seen = set()
    for item in suggestions:
        name = " ".join(str(item.get("name") or "").split())
        key = name.casefold()
        if key in selected and key not in seen:
            result.append(name)
            seen.add(key)
    return result
