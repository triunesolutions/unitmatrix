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
            # A drawing index next to a plan title is context, not a text fragment
            # of the Unit Name. Keep numeric runs separate for spatial association.
            if re.fullmatch(r"\d{1,3}", text) or re.fullmatch(r"\d{1,3}", prior["text"].strip()):
                continue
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


def _scale_belongs_to_title(title: dict[str, Any], scale: dict[str, Any],
                            page: fitz.Page) -> bool:
    """Associate a scale printed under a title by its horizontal span, not left edge.

    Unit-plan titles can be wider than the scale notation, which is commonly centered
    beneath the drawing. Comparing only the two left edges misses those real pairs. PDF
    text boxes are reported in the unrotated page frame, so compare both boxes after
    transforming them into the displayed page frame.
    """
    box = fitz.Rect(title["bbox"]) * page.rotation_matrix
    scale_box = fitz.Rect(scale["bbox"]) * page.rotation_matrix
    vertical_gap = scale_box.y0 - box.y0
    title_center = (box.x0 + box.x1) / 2
    scale_center = (scale_box.x0 + scale_box.x1) / 2
    return (0 <= vertical_gap <= SCALE_DY
            and (abs(scale_box.x0 - box.x0) <= SCALE_DX
                 or abs(scale_center - title_center) <= max(SCALE_DX, box.width * 0.25)))


def _vector_scale_evidence(title: dict[str, Any], page: fitz.Page,
                           vector_rects: list[fitz.Rect]) -> dict[str, float] | None:
    """Recognize a vector-outlined scale line beneath a prominent plan title.

    CAD PDFs sometimes outline small labels instead of retaining text spans. This
    fallback looks for a compact run of similarly aligned glyph-sized paths directly
    below the title, plus substantial plan linework above it. It does not treat a
    nearby line or dimension as scale evidence.
    """
    size = float(title.get("font_size") or 0)
    if size <= 0:
        return None
    box = fitz.Rect(title["bbox"]) * page.rotation_matrix
    # Work in the displayed page frame; only a horizontal title has an unambiguous
    # "printed beneath" region in this axis-aligned vector fallback.
    if box.width < box.height * 2:
        return None

    scale_band = fitz.Rect(box.x0 - size * 0.1, box.y1 + size * 0.1,
                           box.x1 + box.width * 0.1, box.y1 + size * 1.3)
    glyph_paths = []
    for rect in vector_rects:
        if not scale_band.intersects(rect):
            continue
        if (1.0 <= rect.width <= size * 0.75
                and 1.0 <= rect.height <= size * 0.75
                and rect.get_area() >= 0.5):
            glyph_paths.append(rect)
    if len(glyph_paths) < 8:
        return None

    # Outlined characters can consist of several paths at almost the same baseline.
    # Select the densest baseline cluster, then count distinct character positions.
    y_centers = sorted((rect.y0 + rect.y1) / 2 for rect in glyph_paths)
    y_tolerance = max(2.0, size * 0.14)
    best_y = max(y_centers, key=lambda center: sum(
        abs(other - center) <= y_tolerance for other in y_centers))
    row = [rect for rect in glyph_paths
           if abs((rect.y0 + rect.y1) / 2 - best_y) <= y_tolerance]
    x_centers = sorted((rect.x0 + rect.x1) / 2 for rect in row)
    x_tolerance = max(1.5, size * 0.14)
    glyph_columns: list[list[float]] = []
    for center in x_centers:
        if not glyph_columns or center - glyph_columns[-1][-1] > x_tolerance:
            glyph_columns.append([center])
        else:
            glyph_columns[-1].append(center)
    if len(glyph_columns) < 8:
        return None

    first_x, last_x = glyph_columns[0][0], glyph_columns[-1][-1]
    line_span = last_x - first_x
    if line_span < max(size * 2.0, box.width * 0.2):
        return None
    if first_x < box.x0 - box.width * 0.2 or last_x > box.x1 + box.width * 0.2:
        return None

    row_y = [(rect.y0 + rect.y1) / 2 for rect in row]
    baseline = sorted(row_y)[len(row_y) // 2]
    baseline_offset = baseline - box.y1
    if not size * 0.1 <= baseline_offset <= size * 1.3:
        return None

    # A true unit-plan caption sits just below an enlarged drawing. Ignore the
    # page-wide border and title block by measuring bounded vector structure above it.
    plan_band = fitz.Rect(box.x0 - box.width * 0.5, box.y0 - size * 8,
                          box.x1 + box.width * 0.5, box.y0 - size * 2)
    plan_paths = sum(
        1 for rect in vector_rects
        if plan_band.intersects(rect)
        and rect.width < box.width * 2
        and rect.height < box.width * 2
    )
    if plan_paths < 20:
        return None

    heights = sorted(rect.height for rect in row)
    glyph_height = heights[len(heights) // 2]
    return {
        "glyph_count": float(len(glyph_columns)),
        "line_span": line_span,
        "baseline_offset": baseline_offset / size,
        "glyph_height": glyph_height / size,
    }


def _associated_sequence_number(title: dict[str, Any], lines: list[dict[str, Any]]) -> str | None:
    """Find a drawing index immediately left of an explicitly named plan title."""
    if not UNIT_WORD_RE.search(title["text"]):
        return None
    box = title["bbox"]
    candidates: list[tuple[float, str]] = []
    for line in lines:
        text = line["text"].strip()
        if not re.fullmatch(r"\d{1,3}", text):
            continue
        number_box = line["bbox"]
        gap = box.x0 - number_box.x1
        size = max(float(title.get("font_size") or 0), float(line.get("font_size") or 0))
        baseline_delta = abs(number_box.y1 - box.y1)
        if 0 <= gap <= max(18.0, size * 1.5) and baseline_delta <= max(8.0, size * 0.8):
            candidates.append((gap + baseline_delta, text))
    return min(candidates)[1] if candidates else None


def _unit_name(text: str) -> tuple[str, bool] | None:
    """Extract a unit name without restricting the project's naming convention.

    The bool marks titles explicitly labelled with the word UNIT. Physical unit-plan
    titles are validated separately by their relationship to a scale line below.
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
    vector_scale_titles: set[tuple[float, float]] = set()
    vector_candidates = []
    for line in lines:
        parsed = _unit_name(line["text"])
        size = float(line.get("font_size") or 0)
        if (parsed and parsed[1] and median_size > 0 and size >= median_size * 1.5
                and not any(_scale_belongs_to_title(line, scale, page) for scale in scales)):
            vector_candidates.append(line)
    if vector_candidates:
        vector_rects = [fitz.Rect(drawing["rect"]) * page.rotation_matrix
                        for drawing in page.get_drawings()]
        profiles = []
        for title in vector_candidates:
            evidence = _vector_scale_evidence(title, page, vector_rects)
            if evidence:
                profiles.append((title, evidence))
        # Repeated Unit Plan sheets use the same scale lettering and placement.
        # Require matching local vector signatures on at least two separate titles;
        # a lone ambiguous path cluster remains unclassified.
        for title, evidence in profiles:
            has_peer = any(
                other is not title
                and abs(evidence["baseline_offset"] - peer["baseline_offset"]) <= 0.25
                and abs(evidence["glyph_height"] - peer["glyph_height"]) <= 0.2
                and max(evidence["line_span"], peer["line_span"])
                    <= min(evidence["line_span"], peer["line_span"]) * 1.35
                for other, peer in profiles
            )
            if has_peer:
                box = title["bbox"]
                vector_scale_titles.add((round(box.x0, 1), round(box.y0, 1)))
    sequence_lines: dict[tuple[float, float], str] = {}
    for title in lines:
        if not UNIT_WORD_RE.search(title["text"]):
            continue
        if not any(_scale_belongs_to_title(title, scale, page) for scale in scales):
            continue
        number = _associated_sequence_number(title, lines)
        if number:
            title_box = title["bbox"]
            for candidate in lines:
                if candidate["text"].strip() == number:
                    number_box = candidate["bbox"]
                    if number_box.x1 <= title_box.x0 and abs(number_box.y1 - title_box.y1) <= max(
                            8.0, float(title.get("font_size") or 0) * 0.8):
                        sequence_lines[(round(number_box.x0, 1), round(number_box.y0, 1))] = number
    found: list[dict[str, Any]] = []
    for line in lines:
        if SCALE_RE.search(line["text"]):
            continue
        if (round(line["bbox"].x0, 1), round(line["bbox"].y0, 1)) in sequence_lines:
            continue
        # A colon-terminated drawing field (for example, "Scale:") is a field name,
        # not a plan title, even when its value is a scale notation directly below it.
        if line["text"].strip().endswith(":"):
            continue
        parsed = _unit_name(line["text"])
        if not parsed:
            continue
        unit, explicit_unit = parsed
        box = line["bbox"]
        title_key = (round(box.x0, 1), round(box.y0, 1))
        scaled = (any(_scale_belongs_to_title(line, scale, page) for scale in scales)
                  or title_key in vector_scale_titles)
        size = float(line.get("font_size") or 0)
        prominent = not median_size or not size or size >= median_size * 0.9
        title_aligned = any(_scale_belongs_to_title(line, scale, page) for scale in scales)
        # A plan title must be tied to a nearby scale line. The fallback that accepted
        # every plausible UNIT line on a sheet without scale matches also admitted
        # ordinary floor-plan room tags as Unit Plan parents.
        if not title_aligned and not explicit_unit:
            continue
        if not prominent and not explicit_unit:
            continue
        # Reject an isolated unit-like annotation unless it has the scale/title context.
        if explicit_unit and not scaled and size and median_size and size < median_size * 1.5:
            continue
        found.append({
            "page": page_number, "unit": unit,
            "explicit_unit": explicit_unit,
            "font_size": size,
            "original_unit": unit,
            "source_text": line["text"].strip(),
            "tag_id": f"{page_number}:{round(box.x0, 1)}:{round(box.y0, 1)}:{round(box.width, 1)}:{round(box.height, 1)}",
            "unit_no": "", "matched_text": line["text"].strip(),
            "x": round(box.x0, 1), "y": round(box.y0, 1),
            "w": round(box.width, 1), "h": round(box.height, 1),
            "source": line["source"], "floor_level": "",
            "scale_confirmed": scaled,
            "sequence_number": _associated_sequence_number(line, lines) if explicit_unit else "",
            # A line that carried a suffix is the drawing's title, not a tag inside it.
            "titled": True,
        })
    # Only title/scale pairs represent enlarged Unit Plan drawings. Without this, the
    # no-scale fallback mistakes ordinary UNIT room labels on Floor Plan sheets for parents.
    confirmed = [f for f in found if f["scale_confirmed"]]
    explicit_titles = sum(bool(f["explicit_unit"]) for f in confirmed)
    found = [f for f in confirmed if f["explicit_unit"]
             or (explicit_titles >= 2)
             or (median_size > 0
                 and float(f.get("font_size") or 0) >= median_size * 1.5)]
    for entry in found:
        entry.pop("explicit_unit", None)
        entry.pop("font_size", None)

    # One drawing often carries its name twice: the title underneath ("UNIT A3b -
    # MECHANICAL") and the same name again as a room tag inside it ("UNIT A3b"). That is
    # one unit plan, not two, so keep a single entry per name per sheet — the title line,
    # which is the one a takeoff marks.
    best: list[dict[str, Any]] = []
    for entry in found:
        box = fitz.Rect(entry["x"], entry["y"], entry["x"] + entry["w"], entry["y"] + entry["h"])
        duplicate_index = None
        for index, kept in enumerate(best):
            if entry["unit"] != kept["unit"]:
                continue
            kept_box = fitz.Rect(kept["x"], kept["y"], kept["x"] + kept["w"], kept["y"] + kept["h"])
            intersection = box & kept_box
            smaller_area = min(box.get_area(), kept_box.get_area())
            if smaller_area and intersection.get_area() / smaller_area >= 0.7:
                duplicate_index = index
                break
        if duplicate_index is None:
            best.append(entry)
        elif (entry["titled"], entry["scale_confirmed"]) > (
                best[duplicate_index]["titled"], best[duplicate_index]["scale_confirmed"]):
            best[duplicate_index] = entry
    return best


def suggest_unit_label_pages(doc: fitz.Document) -> dict[int, int]:
    """Sheets that look like unit-plan sheets -> how many unit plans they draw."""
    pages: dict[int, int] = {}
    for number, page in enumerate(doc, start=1):
        if not UNIT_WORD_RE.search(page.get_text()):
            continue
        count = len(detect_unit_labels(page, number))
        if count:
            pages[number] = count
    return pages
