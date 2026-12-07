from __future__ import annotations

import io
import math
import re
from difflib import SequenceMatcher
from typing import Any

import pymupdf as fitz
import pytesseract
from PIL import Image

# Floor-plan room tags may contain project-specific words and suffixes. The whole line after
# a structural UNIT prefix is retained; candidate selection uses page context, not a name list.
UNIT_LABEL_RE = re.compile(r"^\s*UNIT\s+(.+?)\s*$", re.I)
UNIT_TYPE_LABEL_RE = re.compile(r"^\s*UNIT\s+TYPE\s+(.+?)\s*$", re.I)
INLINE_BED_RE =re.compile(r"-\s*(\d)\s*(?:BD|BED|BR|BEDROOM)S?\b", re.I)
BED_LINE_RE = re.compile(r"^(\d)\s*(?:BD|BED|BR|BEDROOM)S?$", re.I)
STUDIO_LINE_RE = re.compile(r"^(STUDIO|STU)$", re.I)
UNIT_NO_RE = re.compile(r"^\d{3,5}[A-Z]?$")
# A unit number as printed in a room tag: 2101, MA-405, MI-501.
UNIT_NUMBER_RE = re.compile(r"^[A-Z]{1,3}[-.]?\d{2,4}[A-Z]?$")
# A unit type code in a room tag: MA1.2, MI2.2B, A1.0, 2C. Letters then a digit, so the
# hyphenated unit number (MA-405) does not qualify.
TYPE_CODE_RE = re.compile(r"^[A-Z]{0,4}\d[A-Z0-9.]*$")
UNIT_DOCUMENT_TERMS = {"KEY", "LEGEND", "MATRIX", "NOTE", "NOTES",
                       "SCHEDULE", "SCHEDULES", "INDEX"}

# How far (PDF points) around a UNIT TYPE line to look for the rest of its label stack.
STACK_DX = 90
STACK_DY = 75
LABEL_STYLE_TOLERANCE = 0.15


def display_unit_type(text: str) -> str | None:
    """Remove the structural UNIT / UNIT TYPE prefix and retain the printed name."""
    type_match = UNIT_TYPE_LABEL_RE.match(str(text or "").strip())
    if type_match:
        return type_match.group(1)
    match = UNIT_LABEL_RE.match(str(text or "").strip())
    if not match:
        return None
    return match.group(1)


def _is_unit_document_heading(text: str) -> bool:
    """Reject UNIT-prefixed document headings and notes as physical plan labels."""
    descriptor = display_unit_type(text)
    if descriptor is None:
        return False
    words = re.findall(r"[A-Z]+", descriptor.upper())
    return bool(words and words[0] in UNIT_DOCUMENT_TERMS)


def _lines(page: fitz.Page) -> list[dict[str, Any]]:
    """Text lines with page-space bbox and rotation; OCR when the page has no text layer."""
    out = []
    for block_number, block in enumerate(page.get_text("dict").get("blocks", [])):
        for line_number, line in enumerate(block.get("lines", [])):
            text = " ".join(span["text"] for span in line.get("spans", [])).strip()
            if not text:
                continue
            dx, dy = line.get("dir", (1.0, 0.0))
            rotation = int(round(math.degrees(math.atan2(dy, dx)) / 90.0) * 90) % 360
            fragments = [{"text": span["text"], "bbox": fitz.Rect(span["bbox"]),
                          "font_size": span.get("size", 0.0),
                          "font": span.get("font", ""), "reading_order": span_index,
                          "confidence": None}
                         for span_index, span in enumerate(line.get("spans", []))
                         if span.get("text", "").strip()]
            out.append({"text": re.sub(r"\s+", " ", text), "bbox": fitz.Rect(line["bbox"]),
                        "rotation": rotation, "source": "PDF text",
                        "fragments": fragments,
                        "block_id": block_number,
                        "line_id": line_number,
                        "reading_order": len(out),
                        "confidence": None,
                        "font": tuple(sorted({f["font"] for f in fragments if f["font"]})),
                        "font_size": max((span.get("size", 0.0)
                                          for span in line.get("spans", [])), default=0.0)})
    if len(out) < 5:
        out.extend(_ocr_lines(page))
    return out


def _ocr_lines(page: fitz.Page) -> list[dict[str, Any]]:
    """OCR a page in four orientations so sideways and upside-down plan labels are found."""
    pix = page.get_pixmap(matrix=fitz.Matrix(2.4, 2.4), alpha=False)
    original = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    ow, oh = original.size
    sx, sy = page.rect.width / ow, page.rect.height / oh
    found: list[dict[str, Any]] = []
    try:
        for angle in (0, 90, 180, 270):
            rotated = original if angle == 0 else original.rotate(angle, expand=True)
            data = pytesseract.image_to_data(rotated, config="--psm 11", output_type=pytesseract.Output.DICT)
            grouped: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
            for i, text in enumerate(data.get("text", [])):
                text = str(text).strip()
                try:
                    confidence = float(data["conf"][i])
                except (ValueError, TypeError, KeyError):
                    confidence = -1
                if not text or confidence < 25:
                    continue
                key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
                grouped.setdefault(key, []).append({
                    "text": text, "x": int(data["left"][i]), "y": int(data["top"][i]),
                    "w": int(data["width"][i]), "h": int(data["height"][i]), "order": i,
                })
            for group in grouped.values():
                group.sort(key=lambda item: item["order"])
                boxes = []
                for item in group:
                    x, y, w, h = item["x"], item["y"], item["w"], item["h"]
                    # Map the box from rotated-image pixels back to original page pixels.
                    if angle == 0:
                        box = (x, y, x + w, y + h)
                    elif angle == 90:  # PIL rotates counter-clockwise
                        box = (ow - (y + h), x, ow - y, x + w)
                    elif angle == 180:
                        box = (ow - (x + w), oh - (y + h), ow - x, oh - y)
                    else:
                        box = (y, oh - (x + w), y + h, oh - x)
                    boxes.append(fitz.Rect(box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy))
                rect = fitz.Rect(boxes[0])
                for b in boxes[1:]:
                    rect |= b
                found.append({"text": " ".join(i["text"] for i in group), "bbox": rect,
                              "rotation": angle, "source": "OCR",
                              "fragments": [{"text": item["text"], "bbox": box,
                                             "reading_order": item["order"],
                                             "confidence": float(data["conf"][item["order"]])}
                                            for item, box in zip(group, boxes)],
                              "reading_order": min(item["order"] for item in group),
                              "confidence": sum(float(data["conf"][item["order"]])
                                                for item in group) / len(group),
                              "font": (),
                              "font_size": rect.height})
    except pytesseract.TesseractNotFoundError:
        return []
    return found


def _centre(rect: fitz.Rect) -> tuple[float, float]:
    return (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2


def _near(a: fitz.Rect, b: fitz.Rect) -> float | None:
    """Distance between two lines if b is inside a's label stack, else None."""
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    if abs(ax - bx) > STACK_DX or abs(ay - by) > STACK_DY:
        return None
    return math.hypot(ax - bx, ay - by)


def _typical_font_size(lines: list[dict[str, Any]]) -> float:
    """Estimate drawing text size without letting corrupt near-zero spans dominate."""
    sizes = [float(line.get("font_size") or 0.0) for line in lines
             if float(line.get("font_size") or 0.0) >= 1.0]
    if not sizes:
        return 0.0
    sizes.sort()
    return sizes[(len(sizes) - 1) // 2]


def _has_label_stack_peer(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """A label may have a closely aligned line above or below it in the same text stack."""
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    cx = (box.x0 + box.x1) / 2
    for other in lines:
        if other is line or other.get("source") != line.get("source"):
            continue
        peer = other["bbox"]
        peer_cx = (peer.x0 + peer.x1) / 2
        gap = max(peer.y0 - box.y1, box.y0 - peer.y1, 0.0)
        same_style = (not line.get("font") or not other.get("font")
                      or line.get("font") == other.get("font"))
        peer_size = max(float(other.get("font_size") or peer.height), 1.0)
        comparable = min(size, peer_size) / max(size, peer_size) >= 0.5
        aligned = (abs(box.x0 - peer.x0) <= size * 0.45
                   or abs(cx - peer_cx) <= max(size * 0.75,
                                               min(box.width, peer.width) * 0.2))
        if same_style and comparable and gap <= size * 0.8 and aligned:
            return True
    return False


def _mixed_inline_typography(line: dict[str, Any]) -> bool:
    """Flag a text line assembled from unrelated spans with sharply different sizes."""
    sizes = [float(fragment.get("font_size") or 0.0)
             for fragment in line.get("fragments", [])
             if float(fragment.get("font_size") or 0.0) >= 1.0]
    return len(sizes) > 1 and min(sizes) / max(sizes) < 0.55


def _has_repeated_unit_style(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """Repeated explicit unit labels establish a page-local label style cohort."""
    size = float(line.get("font_size") or line["bbox"].height)
    peers = 0
    for other in lines:
        if other is line or not UNIT_LABEL_RE.match(other["text"]):
            continue
        if other.get("source") != line.get("source"):
            continue
        other_size = float(other.get("font_size") or other["bbox"].height)
        if (line.get("font") and other.get("font") and line["font"] != other["font"]):
            continue
        if min(size, other_size) / max(size, other_size, 1.0) >= 0.85:
            peers += 1
            if peers:
                return True
    return False


def _prominent_cohort_members(lines: list[dict[str, Any]], typical_size: float
                              ) -> list[dict[str, Any]]:
    """Find repeated, prominent text groups distributed through the drawing region."""
    candidates = [line for line in lines
                  if typical_size > 0
                  and float(line.get("font_size") or line["bbox"].height) >= typical_size * 2.0]
    adjacency: dict[int, set[int]] = {i: set() for i in range(len(candidates))}
    for i, line in enumerate(candidates):
        size = float(line.get("font_size") or line["bbox"].height)
        cx, cy = _centre(line["bbox"])
        for j in range(i + 1, len(candidates)):
            other = candidates[j]
            other_size = float(other.get("font_size") or other["bbox"].height)
            if other.get("source") != line.get("source"):
                continue
            if line.get("font") and other.get("font") and line["font"] != other["font"]:
                continue
            if abs(size - other_size) / max(size, other_size) > LABEL_STYLE_TOLERANCE:
                continue
            ox, oy = _centre(other["bbox"])
            if math.hypot(cx - ox, cy - oy) <= max(size, other_size) * 28:
                adjacency[i].add(j)
                adjacency[j].add(i)
    selected: list[dict[str, Any]] = []
    unseen = set(adjacency)
    while unseen:
        start = unseen.pop()
        group, pending = {start}, [start]
        while pending:
            current = pending.pop()
            for neighbor in adjacency[current] & unseen:
                unseen.remove(neighbor)
                group.add(neighbor)
                pending.append(neighbor)
        if len(group) < 3:
            continue
        xs = [_centre(candidates[i]["bbox"])[0] for i in group]
        size = max(float(candidates[i].get("font_size") or candidates[i]["bbox"].height)
                   for i in group)
        if max(xs) - min(xs) >= size * 4:
            selected.extend(candidates[i] for i in group)
    return selected


def _label_structure(line: dict[str, Any]) -> str | None:
    """Return the typography-independent shape of a compact identifier token."""
    match = re.match(r"\s*([A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*(?:\([A-Za-z0-9]+\))?)",
                     line["text"])
    if not match:
        return None
    token = match.group(1)
    if not any(ch.isalpha() for ch in token) or not any(ch.isdigit() for ch in token):
        return None
    identifiers = re.findall(r"(?<![A-Za-z0-9])[A-Za-z]+\d+[A-Za-z0-9]*(?:\([A-Za-z0-9]+\))?",
                             line["text"])
    if len(identifiers) != 1:
        return None
    return re.sub(r"[A-Za-z]+", "L", re.sub(r"\d+", "D", token.upper()))


def _adaptive_cohort_candidates(lines: list[dict[str, Any]], typical_size: float
                                ) -> list[list[dict[str, Any]]]:
    """Find repeated, consistently styled identifiers distributed across a plan.

    This is deliberately only a provisional cohort. The caller additionally requires
    local plan geometry for the group before any member can become a candidate.
    """
    grouped: dict[tuple[str, tuple[str, ...], str], list[dict[str, Any]]] = {}
    minimum_size = max(4.0, typical_size * 1.1)
    for line in lines:
        size = float(line.get("font_size") or line["bbox"].height)
        structure = _label_structure(line)
        font = tuple(line.get("font") or ())
        if (not structure or size < minimum_size or line.get("source") != "PDF text"
                or not font):
            continue
        grouped.setdefault((structure, font, line.get("source", "")), []).append(line)

    qualified: list[list[dict[str, Any]]] = []
    for cohort in grouped.values():
        sizes = [float(line.get("font_size") or line["bbox"].height) for line in cohort]
        median_size = sorted(sizes)[len(sizes) // 2]
        members = [line for line in cohort
                   if min(median_size, float(line.get("font_size")
                                             or line["bbox"].height))
                   / max(median_size, float(line.get("font_size")
                                            or line["bbox"].height), 1.0) >= 0.8]
        if len(members) < 6:
            continue
        centres = [_centre(line["bbox"]) for line in members]
        member_sizes = [float(line.get("font_size") or line["bbox"].height)
                        for line in members]
        median_size = sorted(member_sizes)[len(member_sizes) // 2]
        xs, ys = [point[0] for point in centres], [point[1] for point in centres]
        if (max(xs) - min(xs) < max(120.0, median_size * 8.0)
                or max(ys) - min(ys) < max(60.0, median_size * 4.0)):
            continue
        # A spatially distributed cohort must still have repeated nearby labels,
        # with similar scale and orientation, rather than isolated text in notes.
        nearby_members = 0
        radius = median_size * 16.0
        for index, point in enumerate(centres):
            if any(other != index and math.hypot(point[0] - peer[0], point[1] - peer[1])
                   <= radius for other, peer in enumerate(centres)):
                nearby_members += 1
        if nearby_members < max(6, math.ceil(len(members) * 0.8)):
            continue
        qualified.append(members)
    return qualified


def _has_dwelling_stack_peer(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """Require a peer that looks like another part of a unit label stack."""
    if not _has_label_stack_peer(line, lines):
        return False
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    cx = (box.x0 + box.x1) / 2
    for other in lines:
        if other is line or other.get("source") != line.get("source"):
            continue
        peer = other["bbox"]
        gap = max(peer.y0 - box.y1, box.y0 - peer.y1, 0.0)
        if abs((peer.x0 + peer.x1) / 2 - cx) > max(12.0, size * 0.75) \
                or gap > size * 0.8:
            continue
        text = other["text"].strip()
        if (UNIT_NO_RE.fullmatch(text) or UNIT_NUMBER_RE.fullmatch(text)
                or BED_LINE_RE.fullmatch(text) or STUDIO_LINE_RE.fullmatch(text)
                or UNIT_TYPE_LABEL_RE.match(text)):
            return True
    return False


def _is_annotation_layout(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """Reject candidates embedded in schedules, notes, grids, and plan captions.

    These contexts are identified from their local text geometry: a dense aligned
    continuation block, repeated numeric rows, or a scale line immediately below a
    drawing caption. No drawing vocabulary or unit-name format is assumed.
    """
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    cx, cy = _centre(box)
    peers = [other for other in lines if other is not line
             and other.get("source") == line.get("source")]

    # PDF text blocks usually preserve the authoring layout: a heading in a
    # multi-row note/table block is not an independent physical label.
    if line.get("block_id") is not None and sum(
            other.get("block_id") == line["block_id"] for other in peers) >= 3:
        return True

    # Unit-plan captions sit immediately above their printed scale. Room tags do not.
    if _is_scale_caption(line, peers):
        return True

    # A note heading or table header usually has several smaller, aligned text rows
    # directly beneath it. A physical unit label may have one unit number below it.
    rotated = int(line.get("rotation", 0)) % 180 == 90
    row_axis = "x0" if rotated else "y0"
    reading_axis = "y0" if rotated else "x0"
    continuation_rows = sum(
        1 for other in peers
        if abs(getattr(other["bbox"], row_axis) - getattr(box, row_axis))
           <= max(8.0, size * 1.6)
        and abs(getattr(other["bbox"], reading_axis) - getattr(box, reading_axis))
           <= max(180.0, size * 8.0)
        and abs(getattr(other["bbox"], row_axis) - getattr(box, row_axis))
           > max(10.0, size * 0.6)
        and float(other.get("font_size") or other["bbox"].height) <= size * 0.78
    )
    if continuation_rows >= 3:
        return True

    # Text in table cells, legends, and compact note blocks has much more neighboring
    # text than a room label. The window scales with the printed text size.
    rotated = int(line.get("rotation", 0)) % 180 == 90
    rx, ry = ((max(80.0, size * 3.0), max(60.0, size * 30.0)) if rotated
              else (max(80.0, size * 30.0), max(60.0, size * 3.0)))
    local = [other for other in peers
             if abs(_centre(other["bbox"])[0] - cx) <= rx
             and abs(_centre(other["bbox"])[1] - cy) <= ry]
    if len(local) >= 7:
        return True

    # Numeric strings are valid printed names. Suppress them only when their positions
    # form a regular axis/grid sequence, rather than because they contain digits.
    if re.fullmatch(r"\d{1,5}", line["text"].strip()):
        aligned = []
        for other in peers:
            if not re.fullmatch(r"\d{1,5}", other["text"].strip()):
                continue
            other_size = max(float(other.get("font_size") or other["bbox"].height), 1.0)
            if min(size, other_size) / max(size, other_size) < 0.85:
                continue
            ox, oy = _centre(other["bbox"])
            if abs(ox - cx) <= size * 0.45 and 0 < abs(oy - cy) <= size * 12:
                aligned.append(oy)
        if len(aligned) >= 2:
            return True
    return False


def _is_sheet_grid_label(line: dict[str, Any], lines: list[dict[str, Any]],
                         page: fitz.Page) -> bool:
    """Identify short labels repeated at regular intervals along a sheet edge."""
    text = line["text"].strip()
    if not re.fullmatch(r"[A-Za-z]|\d{1,2}", text):
        return False
    transform = page.rotation_matrix
    rect = (fitz.Rect(line["bbox"]) * transform).normalize()
    cx, cy = _centre(rect)
    margin_x, margin_y = page.rect.width * 0.08, page.rect.height * 0.08
    near_edge = min(cx, page.rect.width - cx) <= margin_x \
        or min(cy, page.rect.height - cy) <= margin_y
    if not near_edge:
        return False
    size = max(float(line.get("font_size") or rect.height), 1.0)
    peers = []
    axis_value = None
    for other in lines:
        if other is line or other.get("source") != line.get("source"):
            continue
        if not re.fullmatch(r"[A-Za-z]|\d{1,2}", other["text"].strip()):
            continue
        other_size = max(float(other.get("font_size") or other["bbox"].height), 1.0)
        if min(size, other_size) / max(size, other_size) < 0.8:
            continue
        obox = (fitz.Rect(other["bbox"]) * transform).normalize()
        ox, oy = _centre(obox)
        if abs(ox - cx) <= size * 1.5 and abs(oy - cy) > size * 3:
            peers.append(oy)
            axis_value = cy
        elif abs(oy - cy) <= size * 1.5 and abs(ox - cx) > size * 3:
            peers.append(ox)
            axis_value = cx
    if len(peers) < 3:
        return False
    peers.append(axis_value)
    peers.sort()
    gaps = [b - a for a, b in zip(peers, peers[1:]) if b > a]
    return len(gaps) >= 2 and max(gaps) / max(min(gaps), 1.0) <= 1.35


def _has_adjacent_unit_number(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """Find a number printed as part of the same compact label stack."""
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    cx, cy = _centre(box)
    for other in lines:
        if other is line or not UNIT_NO_RE.fullmatch(other["text"].strip()):
            continue
        obox = other["bbox"]
        ox, oy = _centre(obox)
        vertical_gap = max(obox.y0 - box.y1, box.y0 - obox.y1, 0.0)
        horizontal_gap = max(obox.x0 - box.x1, box.x0 - obox.x1, 0.0)
        vertical_stack = (abs(ox - cx) <= max(12.0, size * 1.1)
                          and vertical_gap <= max(10.0, size * 1.1))
        horizontal_stack = (abs(oy - cy) <= max(12.0, size * 1.1)
                            and horizontal_gap <= max(10.0, size * 1.1))
        if vertical_stack or horizontal_stack:
            return True
    return False


def _paired_prominent_identifier(line: dict[str, Any], lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Find a larger printed identifier paired with a smaller structural unit label.

    Some plans print a prominent apartment number beside a smaller unit-type
    descriptor. The number is the physical identity; the descriptor describes the
    plan. Relative typography and tight alignment identify that relationship without
    relying on particular identifier words or formats.
    """
    if not UNIT_LABEL_RE.match(line["text"]):
        return None
    box = line["bbox"]
    line_size = max(float(line.get("font_size") or box.height), 1.0)
    for other in lines:
        if other is line or not re.fullmatch(r"\d{1,5}[A-Z]?", other["text"].strip()):
            continue
        other_box = other["bbox"]
        other_size = max(float(other.get("font_size") or other_box.height), 1.0)
        if other_size < line_size * 1.5:
            continue
        y_overlap = max(0.0, min(box.y1, other_box.y1) - max(box.y0, other_box.y0))
        x_overlap = max(0.0, min(box.x1, other_box.x1) - max(box.x0, other_box.x0))
        x_gap = max(0.0, max(box.x0, other_box.x0) - min(box.x1, other_box.x1))
        y_gap = max(0.0, max(box.y0, other_box.y0) - min(box.y1, other_box.y1))
        if ((y_overlap >= min(box.height, other_box.height) * 0.35 and x_gap <= line_size * 0.2)
                or (x_overlap >= min(box.width, other_box.width) * 0.35
                    and y_gap <= line_size * 0.2)):
            return other
    return None


def _unit_descriptor_for_identifier(line: dict[str, Any], lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the adjacent smaller UNIT descriptor associated with a numeric ID."""
    for other in lines:
        if other is line or not UNIT_LABEL_RE.match(other["text"]):
            continue
        if _paired_prominent_identifier(other, [line]):
            return other
    return None


def _has_incomplete_unit_type_descriptor(line: dict[str, Any],
                                         lines: list[dict[str, Any]]) -> bool:
    """Avoid inventing a numeric name beside a visibly clipped UNIT TYPE label."""
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    cx, cy = _centre(box)
    for other in lines:
        if other is line or not re.fullmatch(r"\s*UNIT\s+TY(?:P(?:E)?)?\s*", other["text"], re.I):
            continue
        obox = other["bbox"]
        ox, oy = _centre(obox)
        y_overlap = max(0.0, min(box.y1, obox.y1) - max(box.y0, obox.y0))
        x_gap = max(0.0, max(box.x0, obox.x0) - min(box.x1, obox.x1))
        if y_overlap >= min(box.height, obox.height) * 0.35 and x_gap <= size * 1.5 \
                and abs(oy - cy) <= max(size, obox.height):
            return True
    return False


def _is_scale_caption(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    if re.search(r"\bNOT\s+TO\s+SCALE\b", line["text"], re.I):
        return True
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    return any(re.search(r"=\s*\d+\s*'", other["text"])
               and 0 <= other["bbox"].y0 - box.y1 <= max(40.0, size * 1.6)
               and abs(other["bbox"].x0 - box.x0) <= max(100.0, size * 8.0)
               for other in lines if other is not line)


def _is_metadata_value(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """Recognize a value placed immediately after a colon-ended drawing field."""
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    for other in lines:
        if other is line or not other["text"].rstrip().endswith(":"):
            continue
        label = other["bbox"]
        gap = box.y0 - label.y1
        horizontal_overlap = (label.x0 - max(12.0, size) <= box.x1
                              and box.x0 <= label.x1 + max(12.0, size))
        if 0 <= gap <= max(30.0, size * 1.5) and horizontal_overlap:
            return True
    return False


def _is_unit_number_for_label(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """A number directly below an explicit UNIT name is its unit number, not its name."""
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    cx = (box.x0 + box.x1) / 2
    for other in lines:
        if other is line or not UNIT_LABEL_RE.match(other["text"]):
            continue
        obox = other["bbox"]
        gap = box.y0 - obox.y1
        other_cx = (obox.x0 + obox.x1) / 2
        if gap >= -size * 0.25 and gap <= max(20.0, size * 2.0) \
                and abs(cx - other_cx) <= max(12.0, size * 1.1):
            return True
    return False


def _is_numbered_room_or_drawing_value(line: dict[str, Any], lines: list[dict[str, Any]]) -> bool:
    """Reject a numeric value serving an adjacent room/caption label.

    Apartment identifiers paired with an explicit UNIT descriptor are handled
    separately. Other numbers stacked with ordinary text are dimensions, room
    numbers, and drawing values rather than standalone physical-unit labels.
    """
    if not re.fullmatch(r"\d{1,5}", line["text"].strip()):
        return False
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    for other in lines:
        if other is line or UNIT_LABEL_RE.match(other["text"]):
            continue
        if not re.search(r"[A-Za-z]", other["text"]):
            continue
        peer = other["bbox"]
        dx = max(peer.x0 - box.x1, box.x0 - peer.x1, 0.0)
        dy = max(peer.y0 - box.y1, box.y0 - peer.y1, 0.0)
        if math.hypot(dx, dy) <= max(20.0, size * 1.2):
            return True
    return False


def _inside_detail_bubble(line: dict[str, Any], index: tuple[list[fitz.Rect], dict,
                                                               int, list[fitz.Rect]]) -> bool:
    """A small numeric label enclosed by a drawn circle is a detail reference."""
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    marker = box + (-size * 0.2, -size * 0.2, size * 0.2, size * 0.2)
    return any(curve.intersects(marker) and 5.0 <= curve.width <= size * 3.0
               and 5.0 <= curve.height <= size * 3.0
               and 0.55 <= curve.width / max(curve.height, 1.0) <= 1.8
               for curve in index[3])


def _overlaps_long_vector_line(line: dict[str, Any],
                              index: tuple[list[tuple[fitz.Point, fitz.Point]],
                                           dict[tuple[int, int], list[int]], float]
                              ) -> bool:
    """Text crossed by a long drawn line is an annotation/leader, not a unit label.

    Use the actual segment rather than its axis-aligned bounding box: a diagonal wall
    or leader can have a large bounding box that covers nearby text it never touches.
    """
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    segments, buckets, cell = index
    ids: set[int] = set()
    for gx in range(math.floor(box.x0 / cell), math.floor(box.x1 / cell) + 1):
        for gy in range(math.floor(box.y0 / cell), math.floor(box.y1 / cell) + 1):
            ids.update(buckets.get((gx, gy), ()))
    return any(math.hypot(segments[i][1].x - segments[i][0].x,
                          segments[i][1].y - segments[i][0].y) >= size * 3
               and _segment_intersects_rect(*segments[i], box) for i in ids)


def _segment_intersects_rect(start: fitz.Point, end: fitz.Point,
                             rect: fitz.Rect) -> bool:
    """Return whether a finite line segment touches a PDF text rectangle."""
    rect = fitz.Rect(rect).normalize()
    dx, dy = end.x - start.x, end.y - start.y
    lower, upper = 0.0, 1.0
    for p, q in ((-dx, start.x - rect.x0), (dx, rect.x1 - start.x),
                 (-dy, start.y - rect.y0), (dy, rect.y1 - start.y)):
        if p == 0:
            if q < 0:
                return False
            continue
        fraction = q / p
        if p < 0:
            lower = max(lower, fraction)
        else:
            upper = min(upper, fraction)
        if lower > upper:
            return False
    return True


def _drawing_spatial_index(page: fitz.Page
                          ) -> tuple[list[fitz.Rect], dict[tuple[int, int], list[int]], int,
                                     list[fitz.Rect],
                                     tuple[list[tuple[fitz.Point, fitz.Point]],
                                           dict[tuple[int, int], list[int]], float]]:
    """Index small vector shapes so local room-plan geometry can corroborate a label."""
    cell = 100.0
    boxes: list[fitz.Rect] = []
    curve_boxes: list[fitz.Rect] = []
    buckets: dict[tuple[int, int], list[int]] = {}
    vector_segments: list[tuple[fitz.Point, fitz.Point]] = []
    vector_buckets: dict[tuple[int, int], list[int]] = {}
    drawings = page.get_drawings()
    for drawing in drawings:
        box = fitz.Rect(drawing["rect"])
        for item in drawing["items"]:
            if item[0] != "l":
                continue
            a, b = item[1], item[2]
            bounds = fitz.Rect(min(a.x, b.x), min(a.y, b.y),
                               max(a.x, b.x), max(a.y, b.y))
            if bounds.width == 0:
                bounds.x0 -= 0.25
                bounds.x1 += 0.25
            if bounds.height == 0:
                bounds.y0 -= 0.25
                bounds.y1 += 0.25
            if math.hypot(b.x - a.x, b.y - a.y) < 30.0:
                continue
            segment_index = len(vector_segments)
            vector_segments.append((fitz.Point(a), fitz.Point(b)))
            gx0, gx1 = math.floor(bounds.x0 / cell), math.floor(bounds.x1 / cell)
            gy0, gy1 = math.floor(bounds.y0 / cell), math.floor(bounds.y1 / cell)
            if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) <= 50:
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1):
                        vector_buckets.setdefault((gx, gy), []).append(segment_index)
        if any(item[0] == "c" for item in drawing["items"]):
            curve_boxes.append(box)
        if not (1.0 < box.width <= 100.0 and 1.0 < box.height <= 100.0):
            continue
        index = len(boxes)
        boxes.append(box)
        for gx in range(math.floor(box.x0 / cell), math.floor(box.x1 / cell) + 1):
            for gy in range(math.floor(box.y0 / cell), math.floor(box.y1 / cell) + 1):
                buckets.setdefault((gx, gy), []).append(index)
    return boxes, buckets, len(drawings), curve_boxes, (vector_segments, vector_buckets, cell)


def _local_plan_geometry(line: dict[str, Any], index: tuple[list[fitz.Rect], dict[tuple[int, int], list[int]], int,
                                                          list[fitz.Rect]]
                         ) -> bool:
    """A label inside an apartment plan is surrounded by small vector furniture/details."""
    cell = 100.0
    box = line["bbox"]
    region = box + (-100.0, -80.0, 100.0, 80.0)
    boxes, buckets = index[0], index[1]
    ids: set[int] = set()
    for gx in range(math.floor(region.x0 / cell), math.floor(region.x1 / cell) + 1):
        for gy in range(math.floor(region.y0 / cell), math.floor(region.y1 / cell) + 1):
            ids.update(buckets.get((gx, gy), ()))
    return sum(1 for i in ids if boxes[i].width > 5.0 and boxes[i].height > 5.0
               and boxes[i].width < 60.0 and boxes[i].height < 60.0
               and boxes[i].intersects(region)) >= 4


def _explicit_unit_geometry_cohort_members(
        lines: list[dict[str, Any]],
        index: tuple[list[fitz.Rect], dict[tuple[int, int], list[int]], int,
                     list[fitz.Rect]]) -> set[int]:
    """Return explicit UNIT labels corroborated by a repeated, distributed plan cohort.

    This path supports sheets where UNIT labels have no adjacent apartment number and
    use ordinary drawing text size. A cohort must be consistently styled, spread across
    the drawing, locally dense enough to be a real repeated group, and supported by
    vector plan details at each accepted label.
    """
    grouped: dict[tuple[str, tuple[str, ...]], list[dict[str, Any]]] = {}
    for line in lines:
        if not UNIT_LABEL_RE.match(line["text"]):
            continue
        font = tuple(line.get("font") or ())
        if line.get("source") != "PDF text" or not font:
            continue
        grouped.setdefault((line["source"], font), []).append(line)

    selected: set[int] = set()
    for cohort in grouped.values():
        if len(cohort) < 6:
            continue
        sizes = [float(line.get("font_size") or line["bbox"].height) for line in cohort]
        median_size = sorted(sizes)[len(sizes) // 2]
        members = [line for line in cohort
                   if min(median_size, float(line.get("font_size")
                                             or line["bbox"].height))
                   / max(median_size, float(line.get("font_size")
                                            or line["bbox"].height), 1.0) >= 0.85]
        if len(members) < 6:
            continue
        centres = [_centre(line["bbox"]) for line in members]
        sizes = [float(line.get("font_size") or line["bbox"].height) for line in members]
        median_size = sorted(sizes)[len(sizes) // 2]
        xs, ys = [point[0] for point in centres], [point[1] for point in centres]
        if (max(xs) - min(xs) < max(120.0, median_size * 8.0)
                or max(ys) - min(ys) < max(60.0, median_size * 4.0)):
            continue

        # These labels can be spread across separate apartments, so local proximity
        # is not evidence of a cohort. Distribution across both axes plus local plan
        # vectors at most members provides the stronger generic check.
        geometric_members = [line for line in members
                             if _local_plan_geometry(line, index)]
        if len(geometric_members) >= max(6, math.ceil(len(members) * 0.8)):
            selected.update(id(line) for line in geometric_members)
    return selected


def _has_numbered_callout(line: dict[str, Any], lines: list[dict[str, Any]],
                          index: tuple[list[fitz.Rect], dict[tuple[int, int], list[int]], int,
                                       list[fitz.Rect]]) -> bool:
    """A nearby circled detail number marks a drawing caption, not a unit tag."""
    box = line["bbox"]
    size = max(float(line.get("font_size") or box.height), 1.0)
    curves = index[3]
    for number in lines:
        if number is line or not re.fullmatch(r"\d{1,2}", number["text"].strip()):
            continue
        nbox = number["bbox"]
        rotation = int(line.get("rotation", 0)) % 360
        if rotation == 90:
            gap = box.y0 - nbox.y1
            aligned = abs(_centre(nbox)[0] - _centre(box)[0]) <= max(12.0, size)
        elif rotation == 270:
            gap = nbox.y0 - box.y1
            aligned = abs(_centre(nbox)[0] - _centre(box)[0]) <= max(12.0, size)
        elif rotation == 180:
            gap = nbox.x0 - box.x1
            aligned = abs(_centre(nbox)[1] - _centre(box)[1]) <= max(12.0, size)
        else:
            gap = box.x0 - nbox.x1
            aligned = abs(_centre(nbox)[1] - _centre(box)[1]) <= max(12.0, size)
        if gap < -size * 0.25 or gap > max(24.0, size * 2.0) or not aligned:
            continue
        marker = nbox + (-4.0, -4.0, 4.0, 4.0)
        if any(curve.intersects(marker) and 5.0 <= curve.width <= size * 3.0
               and 5.0 <= curve.height <= size * 3.0
               and 0.4 <= curve.width / max(curve.height, 1.0) <= 2.5
               for curve in curves):
            return True
    return False


def _join_stacked_unit_labels(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join geometrically continuous text lines below an explicit UNIT label.

    Continuations must share orientation, source, font size/family, and alignment,
    with a tight interline gap. No words or suffixes are inferred from vocabulary.
    """
    def order_key(line: dict[str, Any]) -> tuple[float, float]:
        box, rotation = line["bbox"], line.get("rotation", 0)
        if rotation == 90:
            return -box.x0, box.y0
        if rotation == 180:
            return -box.y0, box.x0
        if rotation == 270:
            return box.x0, box.y0
        return box.y0, box.x0

    pending = sorted(lines, key=order_key)
    used: set[int] = set()
    result: list[dict[str, Any]] = []
    for i, first in enumerate(pending):
        if i in used:
            continue
        if not UNIT_LABEL_RE.match(first["text"]):
            result.append(first)
            continue
        merged = dict(first)
        merged["bbox"] = fitz.Rect(first["bbox"])
        merged["fragments"] = list(first.get("fragments", []))
        cursor = first
        for _ in range(len(pending)):
            a = cursor["bbox"]
            rotation = first.get("rotation", 0)
            size = max(float(cursor.get("font_size") or a.height), 1.0)
            aligned_candidates: list[tuple[float, int, dict[str, Any]]] = []
            for j in range(i + 1, len(pending)):
                candidate = pending[j]
                if (j in used or candidate.get("source") != first.get("source")
                        or candidate.get("rotation", 0) != rotation):
                    continue
                b = candidate["bbox"]
                if rotation == 90:
                    gap = a.x0 - b.x1
                    aligned = abs(b.y0 - a.y0) <= max(3.0, size * 0.35)
                elif rotation == 180:
                    gap = a.y0 - b.y1
                    aligned = abs(b.x0 - a.x0) <= max(3.0, size * 0.35)
                elif rotation == 270:
                    gap = b.x0 - a.x1
                    aligned = abs(b.y0 - a.y0) <= max(3.0, size * 0.35)
                else:
                    gap = b.y0 - a.y1
                    aligned = abs(b.x0 - a.x0) <= max(3.0, size * 0.35)
                if aligned and gap >= -size * 0.35:
                    aligned_candidates.append((gap, j, candidate))
            if not aligned_candidates:
                break
            gap, j, candidate = min(aligned_candidates, key=lambda item: item[0])
            b = candidate["bbox"]
            candidate_size = float(candidate.get("font_size") or b.height)
            if (UNIT_LABEL_RE.match(candidate["text"])
                    or candidate.get("font", ()) != first.get("font", ())
                    or candidate_size <= 0
                    or min(size, candidate_size) / max(size, candidate_size) < 0.85
                    or gap > size * 0.8):
                break
            merged["text"] = f"{merged['text']} {candidate['text']}".strip()
            merged["bbox"] |= b
            merged["fragments"].extend(candidate.get("fragments", []))
            merged["reading_order"] = min(merged.get("reading_order", 0),
                                          candidate.get("reading_order", 0))
            if merged.get("confidence") is not None and candidate.get("confidence") is not None:
                merged["confidence"] = min(merged["confidence"], candidate["confidence"])
            used.add(j)
            cursor = candidate
        result.append(merged)
    return result


def detect_unit_types(page: fitz.Page, page_number: int) -> list[dict[str, Any]]:
    """Find complete unit labels, including unprefixed labels sharing drawing tag style.

    A repeated set of prominent label lines establishes the page's tag typography. Other
    lines in that typography cohort and in the same drawing region are retained whole,
    without requiring a particular prefix or name shape.
    """
    lines = _join_stacked_unit_labels(_lines(page))
    typical_size = _typical_font_size(lines)
    unit_nos = [ln for ln in lines if UNIT_NO_RE.match(ln["text"])]
    prominent_anchors = _prominent_cohort_members(lines, typical_size)
    drawing_index = None
    text_only_page = None
    adaptive_cohort: set[int] = set()
    for cohort in _adaptive_cohort_candidates(lines, typical_size):
        if drawing_index is None:
            drawing_index = _drawing_spatial_index(page)
        geometric_members = [line for line in cohort
                             if _local_plan_geometry(line, drawing_index)]
        if len(geometric_members) >= max(6, math.ceil(len(cohort) * 0.8)):
            # Geometry is assessed per cohort; individual labels can sit in sparse
            # portions of the plan while remaining part of the same validated group.
            adaptive_cohort.update(id(line) for line in cohort)
    explicit_unit_geometry_cohort: set[int] = set()
    explicit_units = [line for line in lines if UNIT_LABEL_RE.match(line["text"])]
    if len(explicit_units) >= 6:
        drawing_index = _drawing_spatial_index(page)
        explicit_unit_geometry_cohort = _explicit_unit_geometry_cohort_members(
            lines, drawing_index)
    tags = []
    candidates: list[dict[str, Any]] = []
    for line in lines:
        match = UNIT_LABEL_RE.match(line["text"])
        if match and _is_unit_document_heading(line["text"]):
            continue
        structured_ids = re.findall(
            r"(?<![A-Za-z0-9])[A-Za-z]+\d+[A-Za-z0-9]*(?:\([A-Za-z0-9]+\))?",
            line["text"],
        )
        if not match and len(structured_ids) > 1:
            # A single text line can span adjacent plan labels. Do not turn the
            # concatenated line into one invented unit name.
            continue
        unit_type = display_unit_type(line["text"]) if match else None
        paired_identifier = _paired_prominent_identifier(line, lines) if match else None
        explicit_unit_type = UNIT_TYPE_LABEL_RE.match(line["text"]) if match else None
        has_paired_apartment_number = (paired_identifier is not None
                                       and explicit_unit_type is not None)
        if paired_identifier is not None and explicit_unit_type is None:
            # The adjacent larger identifier names this physical occurrence; the
            # smaller structural label describes its plan type.
            continue
        adjacent_unit_number = False
        if unit_type:
            # A UNIT prefix alone is not enough: equipment schedules can use it too.
            # Require a substantial label typography or a tightly aligned text stack
            # (for example, a unit identifier printed directly below its type label).
            prominent_label = (typical_size > 0 and line.get("font_size", 0)
                               >= typical_size * 1.5)
            fragment_rows = {round(_centre(fragment["bbox"])[1], 1)
                             for fragment in line.get("fragments", [])
                             if fragment.get("bbox") is not None}
            is_joined_stack = len(fragment_rows) >= 2
            adjacent_unit_number = _has_adjacent_unit_number(line, lines)
            repeated_style = _has_repeated_unit_style(line, lines)
            if repeated_style and text_only_page is None:
                text_only_page = not page.get_drawings()
            if not (has_paired_apartment_number or adjacent_unit_number
                    or prominent_label
                    or (is_joined_stack and (explicit_unit_type
                                             or _has_dwelling_stack_peer(line, lines)
                                             or bool(re.search(r"\d", unit_type))))
                    or (explicit_unit_type and _has_label_stack_peer(line, lines))
                    or _has_dwelling_stack_peer(line, lines)
                    or id(line) in explicit_unit_geometry_cohort
                    or (repeated_style and text_only_page)):
                unit_type = None
        if match and not unit_type:
            # A rejected explicit label must not be reconsidered as an unprefixed
            # standalone identifier (for example, a table heading beginning UNIT).
            continue
        if not match:
            if _is_sheet_grid_label(line, lines, page):
                continue
            if _mixed_inline_typography(line):
                continue
            code = line["text"].strip()
            paired_descriptor = _unit_descriptor_for_identifier(line, lines)
            # A large apartment number beside a printed UNIT TYPE label is an
            # apartment reference for that occurrence. The printed type label is
            # the Floor Plan Unit Name, so do not emit the number as a second tag.
            if paired_descriptor is not None \
                    and UNIT_TYPE_LABEL_RE.match(paired_descriptor["text"]):
                continue
            if paired_descriptor is not None \
                    and re.fullmatch(r"\s*UNIT\s+TY(?:P(?:E)?)?\s*",
                                     paired_descriptor["text"], re.I):
                continue
            if _has_incomplete_unit_type_descriptor(line, lines):
                continue
            # Coordinated drawings may use prominent standalone apartment IDs, without
            # UNIT TYPE or bedroom text. Relative size keeps small equipment references
            # (for example M01) out of the dwelling count.
            # Drawing-specific font scale is evidence for a freestanding label. This
            # intentionally does not parse the candidate's spelling or shape.
            ocr_peers = 0
            size = float(line.get("font_size") or line["bbox"].height)
            if line.get("source") == "OCR":
                cx, cy = _centre(line["bbox"])
                ocr_peers = sum(
                    other is not line and other.get("source") == "OCR"
                    and abs(size - float(other.get("font_size") or other["bbox"].height))
                        / max(size, float(other.get("font_size") or other["bbox"].height), 1.0)
                        <= LABEL_STYLE_TOLERANCE
                    and math.hypot(cx - _centre(other["bbox"])[0],
                                   cy - _centre(other["bbox"])[1]) <= size * 20
                    for other in lines
                )
            if paired_descriptor is not None:
                accepted = True
            elif line.get("source") == "OCR":
                accepted = ocr_peers >= 2
            else:
                accepted = (line in prominent_anchors
                            or _has_label_stack_peer(line, prominent_anchors)
                            or id(line) in adaptive_cohort)
            if not accepted:
                continue
            unit_type = code
            adjacent_unit_number = _has_adjacent_unit_number(line, lines)
        explicit_geometry_member = id(line) in explicit_unit_geometry_cohort
        if id(line) not in adaptive_cohort \
                and (_is_scale_caption(line, lines) or _is_metadata_value(line, lines)):
            continue
        numeric = re.fullmatch(r"\d{1,5}", line["text"].strip()) is not None
        if numeric and paired_descriptor is None and _is_unit_number_for_label(line, lines):
            continue
        if numeric and paired_descriptor is None \
                and _is_numbered_room_or_drawing_value(line, lines):
            continue
        if re.fullmatch(r"\d{1,5}(?:\s+\d{1,5})+", line["text"].strip()):
            continue
        layout_annotation = _is_annotation_layout(line, lines)
        if numeric and layout_annotation and paired_descriptor is None:
            continue
        if drawing_index is None:
            drawing_index = _drawing_spatial_index(page)
        has_plan_geometry = _local_plan_geometry(line, drawing_index)
        short_code_label = not match and len(line["text"].strip()) <= 3
        prominent_plan_label = (short_code_label and line in prominent_anchors
                                and has_plan_geometry)
        if not match and paired_descriptor is None:
            size = max(float(line.get("font_size") or line["bbox"].height), 1.0)
            if max(line["bbox"].width, line["bbox"].height) > size * 6.0:
                peer_code = any(
                    other is not line and other.get("source") == line.get("source")
                    and not UNIT_LABEL_RE.match(other["text"])
                    and not _is_sheet_grid_label(other, lines, page)
                    and re.search(r"\d", other["text"])
                    and (not line.get("font") or not other.get("font")
                         or line.get("font") == other.get("font"))
                    and min(size, float(other.get("font_size") or 0.0))
                        / max(size, float(other.get("font_size") or 0.0), 1.0) >= 0.85
                    and math.hypot(_centre(line["bbox"])[0] - _centre(other["bbox"])[0],
                                   _centre(line["bbox"])[1] - _centre(other["bbox"])[1])
                        <= size * 28
                    for other in lines)
                if not peer_code:
                    if not prominent_plan_label:
                        continue
        if layout_annotation and prominent_plan_label:
            # Some PDFs group every label in a plan row into one text block. The
            # block-level note heuristic must not override repeated label typography
            # supported by local plan geometry.
            layout_annotation = False
        if id(line) not in adaptive_cohort and _has_numbered_callout(line, lines, drawing_index):
            continue
        if numeric and _inside_detail_bubble(line, drawing_index):
            continue
        if short_code_label:
            if _overlaps_long_vector_line(line, drawing_index[4]):
                size = max(float(line.get("font_size") or line["bbox"].height), 1.0)
                cx, cy = _centre(line["bbox"])
                competing_identifiers = sum(
                    1 for other in lines if other is not line
                    and re.fullmatch(r"\d{3,5}[A-Z]?", other["text"].strip())
                    and float(other.get("font_size") or other["bbox"].height) >= size * 2
                    and math.hypot(cx - _centre(other["bbox"])[0],
                                   cy - _centre(other["bbox"])[1]) <= size * 28
                )
                # A dense cohort of larger apartment numbers near a crossed short
                # label is evidence that the latter is a plan annotation (for example
                # a stair direction). Do not confuse incidental vector intersections
                # with leaders when no such competing identifier cohort exists.
                if competing_identifiers >= 3:
                    continue
        fragment_rows = {round(_centre(fragment["bbox"])[1], 1)
                         for fragment in line.get("fragments", [])
                         if fragment.get("bbox") is not None}
        if drawing_index[2] and unit_type and not adjacent_unit_number \
                and len(fragment_rows) >= 3:
            # Three or more stacked lines without a unit-number/context match are
            # ambiguous prose-like annotations; do not invent a Unit Name from them.
            continue
        if unit_type and layout_annotation and not adjacent_unit_number \
                and not has_plan_geometry and id(line) not in adaptive_cohort:
            continue
        candidates.append({"line": line, "name": unit_type,
                           "number": adjacent_unit_number,
                           "paired_identifier": paired_descriptor if not match else None,
                           "geometry": has_plan_geometry,
                           "adaptive_cohort": id(line) in adaptive_cohort,
                           "explicit_geometry_cohort": explicit_geometry_member,
                           "numeric": numeric,
                           "annotation": layout_annotation})

    # First take candidates with direct evidence from their own label stack or the
    # architectural drawing around them. Nearby labels in the same spatial/style
    # cohort can corroborate a candidate whose local plan detail is sparse.
    anchors = [item for item in candidates if item["number"] or item["geometry"]]
    label_lines: list[tuple[dict[str, Any], str]] = []
    for item in candidates:
        line, name = item["line"], item["name"]
        supported_by_peers = False
        if not item["number"] and (not item["geometry"] or item["annotation"]):
            size = max(float(line.get("font_size") or line["bbox"].height), 1.0)
            cx, cy = _centre(line["bbox"])
            supported_by_peers = sum(
                1 for peer in anchors if peer is not item
                and peer["line"].get("source") == line.get("source")
                and abs(size - float(peer["line"].get("font_size")
                                     or peer["line"]["bbox"].height))
                    / max(size, float(peer["line"].get("font_size")
                                    or peer["line"]["bbox"].height), 1.0)
                    <= LABEL_STYLE_TOLERANCE
                and math.hypot(cx - _centre(peer["line"]["bbox"])[0],
                               cy - _centre(peer["line"]["bbox"])[1]) <= size * 28
            ) >= 2
        if item["paired_identifier"] is not None:
            label_lines.append((line, name))
        elif item["number"] or (item["geometry"] and not item["annotation"]) \
                or item["explicit_geometry_cohort"] \
                or (item["annotation"] and supported_by_peers) \
                or item["adaptive_cohort"]:
            label_lines.append((line, name))
        elif not drawing_index[2] and line.get("source") == "OCR":
            # Text-only OCR drawings have no vector geometry to query; the OCR cohort
            # test above remains their spatial evidence.
            label_lines.append((line, name))
        elif not drawing_index[2] and not layout_annotation:
            label_lines.append((line, name))

    for line, unit_type in label_lines:
        nos = [(d, u["text"]) for u in unit_nos if (d := _near(line["bbox"], u["bbox"])) is not None]
        tags.append(_tag(
            page_number, unit_type, line,
            unit_no=min(nos)[1] if nos else "",
        ))
    return _with_floor(page, _dedupe(tags))


def _token_key(value: str) -> str:
    """Normalise OCR/PDF tokens while tolerating common 0/O and 1/I errors."""
    value = re.sub(r"[^A-Za-z0-9]", "", str(value or "")).casefold()
    if any(ch.isdigit() for ch in value):
        value = value.replace("o", "0").replace("i", "1").replace("l", "1")
    return value


def _tokens(text: str) -> list[str]:
    return [k for t in re.findall(r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*", text) if (k := _token_key(t))]


def _similar(expected: str, actual: str) -> bool:
    """Tolerate an OCR misread of one character, but never a different label.

    OCR confuses characters (0/O, 1/I/l) and so preserves length; it does not invent or
    drop one. Allowing a length change made "MA1.1" match "MA1.1A", which silently merged
    a label with its own suffixed variant.
    """
    if expected == actual:
        return True
    return (len(expected) == len(actual) >= 4
            and SequenceMatcher(None, expected, actual).ratio() >= 0.82)


def _contains(line_tokens: list[str], name_tokens: list[str], exact: bool = False) -> bool:
    n = len(name_tokens)
    for i in range(len(line_tokens) - n + 1):
        sample = line_tokens[i:i + n]
        if sample == name_tokens:
            return True
        if not exact and all(_similar(e, a) for e, a in zip(name_tokens, sample)):
            return True
    return False


def detect_names(page: fitz.Page, page_number: int, names: list[str]) -> list[dict[str, Any]]:
    """Fallback for jobs without UNIT TYPE labels: tag every line whose whole text is a listed name.

    Matching the whole line (not a substring) keeps 'A2' from also tagging 'A2 END'.
    """
    wanted = [(n.strip(), _tokens(n)) for n in names if len(_token_key(n)) >= 2]
    # Longest name first, and every exact match before any OCR-tolerant one, so a label
    # never loses its line to a shorter name it merely resembles.
    wanted.sort(key=lambda w: (-sum(len(t) for t in w[1]), -len(w[1])))
    tags = []
    for line in _lines(page):
        tokens = _tokens(line["text"])
        hit = next((n for n, nt in wanted
                    if len(tokens) == len(nt) and _contains(tokens, nt, exact=True)), None)
        if hit is None:
            hit = next((n for n, nt in wanted
                        if len(tokens) == len(nt) and _contains(tokens, nt)), None)
        if hit is not None:
            tags.append(_tag(page_number, hit, line))
    return _with_floor(page, _dedupe(tags))


def _dedupe(tags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge same-name detections only when their printed boxes substantially overlap."""
    kept: list[dict[str, Any]] = []
    for tag in tags:
        box = fitz.Rect(tag["x"], tag["y"], tag["x"] + tag["w"], tag["y"] + tag["h"])
        duplicate = False
        for prior in kept:
            if prior["unit"] != tag["unit"]:
                continue
            prior_box = fitz.Rect(prior["x"], prior["y"],
                                  prior["x"] + prior["w"], prior["y"] + prior["h"])
            intersection = box & prior_box
            smaller_area = min(box.get_area(), prior_box.get_area())
            if smaller_area and intersection.get_area() / smaller_area >= 0.7:
                duplicate = True
                break
        if not duplicate:
            kept.append(tag)
    return kept


def detect_unit_tags(page: fitz.Page, page_number: int, names: list[str]) -> list[dict[str, Any]]:
    """Every dwelling-unit room tag on the sheet, named only where a type code is printed.

    A room tag belongs to a dwelling when its stack carries a bedroom count; corridors,
    stairs and plant rooms carry none, so they drop out. Some sheets print no type code at
    all (just "2 BR / MA-501"), and those units are returned unnamed rather than lost.
    """
    wanted = {_token_key(n): str(n).strip() for n in names if len(_token_key(n)) >= 2}
    lines = _lines(page)
    tags = []
    for line in lines:
        text = line["text"].strip()
        # A numeric bedroom count only: a bare "STUDIO" also appears in notes and legends,
        # where it does not mark a dwelling.
        if not BED_LINE_RE.match(text):
            continue
        stack = [l for l in lines
                 if abs(l["bbox"].x0 - line["bbox"].x0) <= STACK_DX
                 and abs(l["bbox"].y0 - line["bbox"].y0) <= STACK_DY]
        unit_no = next((l["text"].strip() for l in stack
                        if UNIT_NUMBER_RE.match(l["text"].strip())), "")
        named = next((l for l in stack if _token_key(l["text"].strip()) in wanted), None)
        if named is not None:
            anchor, unit = named, wanted[_token_key(named["text"].strip())]
        else:
            # No name was supplied, or none matched. The type code is still usually printed
            # in the stack, so take the one line shaped like a code and not the unit number.
            code = next((l for l in stack
                         if TYPE_CODE_RE.match(l["text"].strip())
                         and l["text"].strip() != unit_no), None)
            anchor, unit = (code, code["text"].strip()) if code else (line, "")
        tags.append(_tag(page_number, unit, anchor, unit_no=unit_no))
    return _with_floor(page, _dedupe_positions(tags))


def _dedupe_positions(tags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop tags sharing a position, whatever their name (one room tag = one unit)."""
    kept: list[dict[str, Any]] = []
    for tag in tags:
        cx, cy = tag["x"] + tag["w"] / 2, tag["y"] + tag["h"] / 2
        if not any(math.hypot(k["x"] + k["w"] / 2 - cx, k["y"] + k["h"] / 2 - cy) < 12 for k in kept):
            kept.append(tag)
    return kept


def _tag(page_number: int, name: str, line: dict[str, Any], unit_no: str = "") -> dict[str, Any]:
    r = line["bbox"]
    return {
        "page": page_number, "unit": name, "original_unit": name,
        "tag_id": f"{page_number}:{round(r.x0, 1)}:{round(r.y0, 1)}:{round(r.width, 1)}:{round(r.height, 1)}",
        "unit_no": unit_no, "matched_text": line["text"],
        "x": round(r.x0, 1), "y": round(r.y0, 1), "w": round(r.width, 1), "h": round(r.height, 1),
        "source": line["source"],
    }


def suggest_plan_pages(doc: fitz.Document) -> dict[int, int]:
    """Pages holding floor-plan unit labels -> label count.

    Unit-plan sheets title their drawings 'UNIT TYPE 2A - 1 BED'; a bedroom count written
    inline marks a drawing title, not a unit, so those labels do not count here.
    """
    pages = {}
    for i, page in enumerate(doc, start=1):
        n = sum(1 for t in detect_unit_types(page, i) if not INLINE_BED_RE.search(t["matched_text"]))
        if n:
            pages[i] = n
    return pages


# "GROUND FLOOR", "2ND LEVEL" / "LEVEL 4B" (sheet B of level 4), "FLOOR 3".
NAMED_FLOOR_RE = re.compile(
    r"\b(GROUND|BASEMENT|PODIUM|MEZZANINE|FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH"
    r"|\d{1,2}(?:ST|ND|RD|TH))\s+(FLOOR|LEVEL)\b", re.I)
NUMBERED_FLOOR_RE = re.compile(r"\b(LEVEL|FLOOR)\s*[-:#]?\s*(\d{1,2})[A-Z]?\b", re.I)


def detect_floor_level(page: fitz.Page) -> str:
    """Floor named by the sheet title: the largest text on the page that names a level.

    Going by size keeps notes and cross-references ("SEE LEVEL 16") from being read as the floor.
    """
    best = (0.0, False, "")
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = " ".join(s["text"] for s in spans).strip()
            if not spans or len(text) > 80:
                continue
            named = NAMED_FLOOR_RE.search(text)
            numbered = None if named else NUMBERED_FLOOR_RE.search(text)
            if not named and not numbered:
                continue
            floor = (f"{named.group(1)} {named.group(2)}" if named
                     else f"{numbered.group(1)} {numbered.group(2)}").upper()
            # On a size tie a line that says PLAN is the title ("LEVEL 4 WATER HEATER ROOM" is not).
            key = (max(s["size"] for s in spans), "PLAN" in text.upper(), floor)
            if key[:2] > best[:2]:
                best = key
    return best[2]


def _with_floor(page: fitz.Page, tags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if tags:
        floor = detect_floor_level(page)
        for tag in tags:
            tag["floor_level"] = floor
    return tags


TITLE_RE = re.compile(r"PLAN|LEVEL|FLOOR|SCHEDULE|MATRIX|MIX|ROOF", re.I)


def page_title(page: fitz.Page) -> str:
    """Largest-font plan/schedule heading on the page, for the page picker."""
    best = (0.0, "")
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = " ".join(s["text"] for s in spans).strip()
            if spans and TITLE_RE.search(text) and len(text) <= 80:
                size = max(s["size"] for s in spans)
                if size > best[0]:
                    best = (size, re.sub(r"\s+", " ", text))
    return best[1]
