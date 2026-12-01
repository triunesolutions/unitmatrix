"""Unit labels on the unit-plan sheets.

A unit-plan sheet draws one enlarged plan per unit type. Each drawing is titled underneath,
with the scale printed on the line directly below it:

    UNIT MI0.1
    1/4" = 1'-0"

So the title line is "UNIT <code>", and the scale line beneath it confirms the line is a
drawing title rather than a note that happens to mention a unit. The code must contain a
digit, which keeps the sheet heading "UNIT PLANS" and notes such as "FAN COIL UNIT" out.

A title may carry a suffix ("UNIT MA1.1A - GRP 2"); it is kept with its printed
capitalization and spacing because the suffix distinguishes two drawings of the same unit.
"""
from __future__ import annotations

import re
from typing import Any

import pymupdf as fitz

from .detect import _lines

UNIT_WORD_RE = re.compile(r"\bUNIT\b", re.I)
# 1/4" = 1'-0",  3/8" = 1'-0",  1" = 1'
SCALE_RE = re.compile(r"=\s*\d+\s*'")
# How far below the title, and how far sideways, the scale line may sit.
SCALE_DY = 40.0
SCALE_DX = 40.0


# Plan-title descriptors identify drawing discipline/scope, not a unit variant. Keep
# this anchored to a separator after the identifier so real identifier suffixes and
# labels such as "- GrP 2" remain intact.
PLAN_DESCRIPTOR_RE = re.compile(
    r"^(?:MECHANICAL|PLUMBING|ELECTRICAL|HVAC|ARCHITECTURAL|STRUCTURAL|CIVIL|"
    r"LANDSCAPE|FIRE\s+PROTECTION|LOW\s+VOLTAGE|TELECOM(?:MUNICATIONS)?|"
    r"M|P|E|A|S|C|L)$", re.I)


def _name(code: str, extra: str) -> str:
    """Return the printed identifier, omitting only a recognized plan descriptor."""
    code = code.strip()
    suffix = re.sub(r"^\s*[-–—:]\s*", "", extra).strip()
    if suffix != extra.strip() and PLAN_DESCRIPTOR_RE.fullmatch(suffix):
        return code
    return f"{code}{extra.rstrip()}" if extra.strip() else code


def _join_title_fragments(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join adjacent same-baseline PDF blocks (PDFs often split a printed title)."""
    ordered = sorted(lines, key=lambda line: (round(line["bbox"].y0, 1), line["bbox"].x0))
    merged: list[dict[str, Any]] = []
    for line in ordered:
        box = line["bbox"]
        text = line["text"].strip()
        size = float(line.get("font_size") or 0)
        target = None
        for prior in reversed(merged[-8:]):
            pbox = prior["bbox"]
            same_baseline = abs(pbox.y0 - box.y0) <= max(3.0, min(pbox.height, box.height) * 0.45)
            gap = box.x0 - pbox.x1
            max_gap = max(8.0, float(prior.get("font_size") or 0) * 1.25, size * 1.25)
            if same_baseline and 0 <= gap <= max_gap:
                target = prior
                break
        if target is None:
            merged.append({**line, "bbox": fitz.Rect(box), "text": text})
            continue
        target["text"] = f"{target['text']} {text}".strip()
        target["bbox"] |= box
        target["font_size"] = max(float(target.get("font_size") or 0), size)
        if target.get("source") != line.get("source"):
            target["source"] = "Mixed"
    return merged


def _unit_name(text: str) -> tuple[str, bool] | None:
    """Extract a unit name without restricting the project's naming convention.

    The bool marks titles explicitly labelled with the word UNIT. Such titles retain
    the legacy no-scale fallback; unlabelled names require stronger spatial evidence.
    """
    value = re.sub(r"\s+", " ", text).strip().strip(" :–—-")
    marker = list(UNIT_WORD_RE.finditer(value))
    if marker:
        value = value[marker[-1].end():].strip(" :–—-")
        # A legacy trailing discipline descriptor is not part of the unit name.
        suffix_match = re.match(r"^(.*?)(?:\s+[-–—:]\s*)([^-–—:]+)$", value)
        if suffix_match and PLAN_DESCRIPTOR_RE.fullmatch(suffix_match.group(2).strip()):
            value = suffix_match.group(1).strip()
        return (value, True) if value else None
    # A plain title can use any project-specific name; contextual checks validate it.
    if not value or len(value) > 64 or not re.search(r"[A-Za-z0-9]", value):
        return None
    if re.search(r"[.!?;]", value):
        return None
    return value, False


def detect_unit_labels(page: fitz.Page, page_number: int) -> list[dict[str, Any]]:
    """One tag per unit plan drawn on the sheet, placed on its title."""
    lines = _join_title_fragments(_lines(page))
    scales = [l for l in lines if SCALE_RE.search(l["text"])]
    typical_size = sorted(float(line.get("font_size") or 0) for line in lines
                          if float(line.get("font_size") or 0) > 0)
    median_size = typical_size[len(typical_size) // 2] if typical_size else 0.0
    found: list[dict[str, Any]] = []
    for line in lines:
        if SCALE_RE.search(line["text"]):
            continue
        parsed = _unit_name(line["text"])
        if not parsed:
            continue
        unit, explicit_unit = parsed
        box = line["bbox"]
        scaled = any(0 <= s["bbox"].y0 - box.y0 <= SCALE_DY
                     and abs(s["bbox"].x0 - box.x0) <= SCALE_DX for s in scales)
        size = float(line.get("font_size") or 0)
        prominent = not median_size or not size or size >= median_size * 0.9
        title_aligned = any(
            0 <= s["bbox"].y0 - box.y0 <= SCALE_DY
            and abs(s["bbox"].x0 - box.x0) <= max(8.0, size * 0.75)
            for s in scales
        )
        # Explicit UNIT titles preserve the old behavior. Unlabelled names need both
        # scale alignment and title-like typography, which filters ordinary plan notes.
        if not title_aligned and not explicit_unit:
            continue
        if not prominent and not explicit_unit:
            continue
        # Reject an isolated unit-like annotation unless it has the scale/title context.
        if explicit_unit and not scaled and size and median_size and size < median_size * 1.5:
            continue
        found.append({
            "page": page_number, "unit": unit,
            "original_unit": unit,
            "source_text": line["text"].strip(),
            "tag_id": f"{page_number}:{round(box.x0, 1)}:{round(box.y0, 1)}:{round(box.width, 1)}:{round(box.height, 1)}",
            "unit_no": "", "matched_text": line["text"].strip(),
            "x": round(box.x0, 1), "y": round(box.y0, 1),
            "w": round(box.width, 1), "h": round(box.height, 1),
            "source": line["source"], "floor_level": "",
            "scale_confirmed": scaled,
            # A line that carried a suffix is the drawing's title, not a tag inside it.
            "titled": True,
        })
    # Prefer the titles the scale line confirms. If none on the sheet carries one (a set that
    # prints the scale elsewhere), keep them all rather than return nothing.
    confirmed = [f for f in found if f["scale_confirmed"]]
    found = confirmed or found

    # One drawing often carries its name twice: the title underneath ("UNIT A3b -
    # MECHANICAL") and the same name again as a room tag inside it ("UNIT A3b"). That is
    # one unit plan, not two, so keep a single entry per name per sheet — the title line,
    # which is the one a takeoff marks.
    best: dict[str, dict[str, Any]] = {}
    for entry in found:
        kept = best.get(entry["unit"])
        if kept is None or (entry["titled"], entry["scale_confirmed"]) > (kept["titled"],
                                                                         kept["scale_confirmed"]):
            best[entry["unit"]] = entry
    return list(best.values())


def suggest_unit_label_pages(doc: fitz.Document) -> dict[int, int]:
    """Sheets that look like unit-plan sheets -> how many unit plans they draw."""
    pages: dict[int, int] = {}
    for number, page in enumerate(doc, start=1):
        if not re.search(r"\bUNIT\s+[A-Z]{0,4}\d", page.get_text(), re.I):
            continue
        count = len(detect_unit_labels(page, number))
        if count:
            pages[number] = count
    return pages
