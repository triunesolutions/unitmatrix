"""Non-UI PDF workflows shared by the Streamlit app and the API adapter.

Keep these adapters deliberately thin: detection results are the records produced by
the existing core functions, with no normalization or result rewriting here.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

import pymupdf as fitz

from .detect import detect_unit_tags, detect_unit_types, page_title
from .sheets import sheet_index
from .unitlabels import detect_unit_labels, suggest_unit_label_pages


# One room tag is one unit; nearby typed and bedroom-stack tags belong to the same unit.
SAME_UNIT = 90.0


def count_page(page: fitz.Page, pn: int) -> list[dict[str, Any]]:
    """Return Floor Plan records using the existing detection and merge order."""
    found = detect_unit_types(page, pn)
    for tag in detect_unit_tags(page, pn, [t["unit"] for t in found]):
        cx, cy = tag["x"] + tag["w"] / 2, tag["y"] + tag["h"] / 2
        if not any(math.hypot(o["x"] + o["w"] / 2 - cx,
                              o["y"] + o["h"] / 2 - cy) < SAME_UNIT
                   for o in found):
            found.append(tag)
    return found


def scan_pdf(pdf_bytes: bytes) -> tuple[int, dict[int, str], dict[int, dict[str, Any]],
                                         dict[int, tuple[float, float]]]:
    """Return the same scan metadata tuple used by the existing Streamlit cache."""
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        return (len(doc),
                {i: page_title(page) for i, page in enumerate(doc, start=1)},
                sheet_index(doc),
                {i: (page.rect.width, page.rect.height)
                 for i, page in enumerate(doc, start=1)})


def suggest_floor_plan_pages(doc: fitz.Document) -> dict[int, int]:
    """Count candidate pages with the exact per-page workflow used by the UI."""
    suggestions: dict[int, int] = {}
    for page_number, page in enumerate(doc, start=1):
        count = len(count_page(page, page_number))
        if count:
            suggestions[page_number] = count
    return suggestions


def detect_floor_plan_pages(doc: fitz.Document,
                            page_numbers: Iterable[int]) -> list[dict[str, Any]]:
    """Run the existing Floor Plan page wrapper for each selected page in order."""
    found: list[dict[str, Any]] = []
    for page_number in page_numbers:
        found.extend(count_page(doc[int(page_number) - 1], int(page_number)))
    return found


def detect_unit_label_pages(doc: fitz.Document,
                            page_numbers: Iterable[int]) -> list[dict[str, Any]]:
    """Run the existing Unit Label detector for each independently selected page."""
    found: list[dict[str, Any]] = []
    for page_number in page_numbers:
        number = int(page_number)
        found.extend(detect_unit_labels(doc[number - 1], number))
    return found


def suggest_unit_pages(doc: fitz.Document) -> dict[int, int]:
    """Expose the existing Unit Label page suggestion function unchanged."""
    return suggest_unit_label_pages(doc)
