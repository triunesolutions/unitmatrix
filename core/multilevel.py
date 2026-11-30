"""Isolated multilevel range parsing and quantity calculations."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

import pymupdf as fitz

from .detect import _lines
from .export import label_of
from .sorting import natural_key

RANGE_RE = re.compile(
    r"\b(?:LEVELS?|FLOORS?)\s*(\d{1,2})\s*[-\u2010-\u2015]\s*(\d{1,2})\b", re.I)
RANGE_CUE_RE = re.compile(r"\b(?:LEVELS?|FLOORS?)\b[^\n]{0,40}\d{1,2}\s*[-\u2010-\u2015]\s*\d{1,2}\b", re.I)
COMBINED_RE = re.compile(r"\b(?:COMBINED|TOTAL(?:ED)?|AGGREGATE(?:D)?|MULTIPLE LEVELS)\b", re.I)


def parse_level_range(text: str) -> dict[str, Any]:
    """Parse explicit numeric floor/level ranges; never infer from bare numbers."""
    matches = list(RANGE_RE.finditer(str(text or "")))
    if len(matches) != 1:
        return {"status": "ambiguous" if matches else "unavailable", "start_level": None,
                "end_level": None, "multiplier": 1, "matched_text": str(text or "")}
    match = matches[0]
    start, end = (int(match.group(1)), int(match.group(2)))
    valid = start > 0 and end > 0 and abs(end - start) <= 99
    if not valid:
        status, multiplier = "invalid", 1
    else:
        status, multiplier = "candidate", abs(end - start) + 1
    return {"status": status, "start_level": start, "end_level": end,
            "multiplier": multiplier, "matched_text": match.group(0)}


def detect_page_range(page: fitz.Page) -> dict[str, Any]:
    """Find one plausible range in extracted/OCR title text, otherwise require review."""
    lines = _lines(page)
    candidates = []
    for line in lines:
        text = line["text"]
        if RANGE_CUE_RE.search(text):
            candidates.append(text)
    combined = " ".join(line["text"] for line in lines)
    parsed = parse_level_range(" | ".join(dict.fromkeys(candidates)))
    parsed["title_text"] = next((line["text"] for line in lines
                                 if RANGE_CUE_RE.search(line["text"])), "")
    parsed["source"] = "OCR" if any(line.get("source") == "OCR" for line in lines if RANGE_CUE_RE.search(line["text"])) else "PDF text"
    parsed["double_count_warning"] = bool(COMBINED_RE.search(combined))
    if parsed["status"] == "candidate" and parsed["double_count_warning"]:
        parsed["status"] = "review"
    parsed["approved"] = False
    parsed["suggested_multiplier"] = parsed["multiplier"]
    return parsed


def range_review_reason(record: dict[str, Any]) -> str:
    """Explain why the automatic result needs a person's review."""
    status = record.get("status")
    if status == "ambiguous":
        return ("More than one level range or range candidate was found. Choose the intended "
                "range and enter its multiplier manually.")
    if status == "invalid":
        return "The detected level endpoints are invalid or outside the supported numeric range."
    if record.get("double_count_warning"):
        return ("The page text includes a combined/aggregate quantity cue. Confirm whether the "
                "drawing already includes all represented levels.")
    if status == "review":
        return "The detected range needs manual confirmation before it can be used."
    if status == "unavailable":
        return "No unambiguous level range was detected. Enter a multiplier manually if needed."
    return "Confirm the detected level range and multiplier before applying it."


def validate_multiplier_approval(multiplier: Any, already_combined: bool | None,
                                 confirmed: bool) -> dict[str, Any]:
    """Validate explicit UI approval without changing multiplier calculation semantics."""
    try:
        value = int(multiplier)
        valid_integer = float(multiplier) == value
    except (TypeError, ValueError):
        value, valid_integer = 0, False
    if not valid_integer or not 1 <= value <= 100:
        return {"approved": False, "status": "Pending Review",
                "message": "Enter a whole-number multiplier from 1 to 100."}
    if already_combined is None:
        return {"approved": False, "status": "Pending Review",
                "message": "Answer whether the drawing quantity is already combined across all levels."}
    if already_combined:
        return {"approved": False, "status": "Not Applied",
                "message": "This quantity already covers the levels; the multiplier was not applied."}
    if not confirmed:
        return {"approved": False, "status": "Pending Review",
                "message": "Check the confirmation before approving this multiplier."}
    return {"approved": True, "status": "Approved", "message": "Multiplier approved."}


def apply_quantities(tags: list[dict[str, Any]], page_ranges: dict[int, dict[str, Any]],
                     corrections: dict[str, int] | None = None) -> tuple[list[dict[str, Any]], list[tuple[str, int]]]:
    """Return per-occurrence audit rows and calculated label totals.

    Existing corrected quantities remain an authoritative group-level override. When there
    is no correction, approved page/tag factors expand actual occurrences individually.
    """
    corrections = corrections or {}
    rows = []
    totals: Counter[str] = Counter()
    for tag in tags:
        page = int(tag["page"])
        record = page_ranges.get(page, {})
        selection = record.get("tag_multipliers", {}).get(str(tag.get("tag_id")), {})
        multiplier = int(selection.get("multiplier", record.get("multiplier", 1))) if record.get("approved") or selection.get("approved") else 1
        base = 1
        calculated = base * multiplier
        rows.append({"Tag ID": tag.get("tag_id", ""), "Floor Tag": label_of(tag),
                     "Page": page, "Base Qty": base, "Multiplier": multiplier,
                     "Calculated Qty": calculated,
                     "Status": "applied" if multiplier != 1 else record.get("status", "unavailable"),
                     "Range": record.get("matched_text", ""),
                     "Override": selection.get("manual", record.get("manual", False)),
                     "Override Reason": selection.get("reason", record.get("reason", "")),
                     "Double Count Confirmed": bool(record.get("double_count_confirmed"))})
        totals[label_of(tag)] += calculated
    # Existing summary corrections are global by original-name group; retain their current
    # final-value semantics rather than silently multiplying a user-entered corrected total.
    from .summary import group_id
    grouped: dict[str, list[dict[str, Any]]] = {}
    for tag in tags:
        grouped.setdefault(group_id(tag, "floor"), []).append(tag)
    totals = Counter()
    for identifier, group in grouped.items():
        label = label_of(group[0])
        totals[label] += int(corrections[identifier]) if identifier in corrections else sum(
            row["Calculated Qty"] for row in rows
            if row["Tag ID"] in {str(tag.get("tag_id", "")) for tag in group})
    return rows, sorted(totals.items(), key=lambda item: natural_key(item[0]))

