from __future__ import annotations

import io
import logging
import math
from collections import Counter
from typing import Any

import pymupdf as fitz
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from .sorting import natural_key

# Subject groups floor-unit review markups; the Label field keeps each detected name.
MARKUP_AUTHOR = "Unit Matrix"
UNIT_SUBJECT = "FLOOR UNIT"
MARKUP_ORANGE = (1.0, 0.48, 0.05)
MARKUP_ORANGE_HEX = "#ff7a0d"
MARKER_SIZE = 16.0
UNNAMED = "?"
logger = logging.getLogger(__name__)
# A floor tag the manager placed under a unit plan by hand, marked the same way on screen.
MANUAL_FONT = Font(color="C62828", bold=True)


def label_of(tag: dict[str, Any]) -> str:
    """The reported name of a tag: its type code, else its unit number, else '?'."""
    for key in ("unit", "unit_no"):
        value = str(tag.get(key) or "").strip()
        if value:
            return value
    return UNNAMED


def summarise(tags: list[dict[str, Any]]) -> list[tuple[str, int]]:
    return sorted(Counter(label_of(t) for t in tags).items(), key=lambda kv: natural_key(kv[0]))


def _floor(tag: dict[str, Any]) -> str:
    return str(tag.get("floor_level") or "").strip() or "Not identified"


def _tag_marker_rect(tag: dict[str, Any], page: fitz.Page) -> fitz.Rect | None:
    """Return a marker rectangle using display-only offsets on derived annotations."""
    # Detection and PDF annotations use the unrotated page coordinate system.
    # page.rect reflects /Rotate, so clipping against it truncates tags on rotated
    # sheets whose unrotated height exceeds the displayed width/height.
    bounds = fitz.Rect(page.cropbox)
    tag_id = tag.get("tag_id", "?")
    page_number = tag.get("page", "?")
    try:
        x = float(tag.get("adjusted_x", tag["x"]))
        y = float(tag.get("adjusted_y", tag["y"]))
        width, height = float(tag["w"]), float(tag["h"])
        if not all(math.isfinite(value) for value in (x, y, width, height)):
            raise ValueError("non-finite coordinate")
        center_x = x + width / 2 + float(tag.get("display_offset_x") or 0)
        center_y = y + height / 2 + float(tag.get("display_offset_y") or 0)
        if not math.isfinite(center_x) or not math.isfinite(center_y):
            raise ValueError("non-finite rectangle edge")
        if width <= 0 or height <= 0:
            raise ValueError("zero-size rectangle")
        half = MARKER_SIZE / 2
        box = fitz.Rect(center_x - half, center_y - half,
                        center_x + half, center_y + half)
        clipped = box & bounds
        if clipped.is_empty or clipped.width <= 0 or clipped.height <= 0:
            raise ValueError("rectangle is empty after clipping to page")
        # Square annotations extend one point beyond their stored rectangle for the
        # stroke. Keep that rendered stroke inside the page edge as well.
        stroke_inset = 1.1
        if clipped.x0 <= bounds.x0:
            clipped.x0 = min(bounds.x0 + stroke_inset, clipped.x1)
        if clipped.y0 <= bounds.y0:
            clipped.y0 = min(bounds.y0 + stroke_inset, clipped.y1)
        if clipped.x1 >= bounds.x1:
            clipped.x1 = max(bounds.x1 - stroke_inset, clipped.x0)
        if clipped.y1 >= bounds.y1:
            clipped.y1 = max(bounds.y1 - stroke_inset, clipped.y0)
        if clipped.is_empty or clipped.width <= 0 or clipped.height <= 0:
            raise ValueError("rectangle is empty after accounting for marker stroke")
        if not all(math.isfinite(value) for value in clipped):
            raise ValueError("non-finite clipped rectangle")
        return clipped
    except Exception as exc:
        logger.warning("Skipping PDF tag marker (page=%r, tag=%r): %s",
                       page_number, tag_id, exc)
        return None


def _set_annotation_identity(doc: fitz.Document, annotation: fitz.Annot,
                            tag: dict[str, Any], annotation_part: str) -> None:
    """Store stable original/building identities in each exported annotation."""
    if not tag.get("building") and not tag.get("generated"):
        return
    annotation_id = str(tag.get("annotation_id") or tag.get("tag_id") or "")
    original_id = str(tag.get("original_tag_id") or tag.get("tag_id") or "")
    if annotation_id:
        doc.xref_set_key(annotation.xref, "NM",
                         fitz.get_pdf_str(f"{annotation_id}:{annotation_part}"))
        doc.xref_set_key(annotation.xref, "UnitMatrixAnnotationID",
                         fitz.get_pdf_str(annotation_id))
    if original_id:
        doc.xref_set_key(annotation.xref, "UnitMatrixOriginalTagID",
                         fitz.get_pdf_str(original_id))
    if tag.get("generated_annotation_id"):
        doc.xref_set_key(annotation.xref, "UnitMatrixGeneratedAnnotationID",
                         fitz.get_pdf_str(str(tag["generated_annotation_id"])))
    if tag.get("building"):
        doc.xref_set_key(annotation.xref, "UnitMatrixBuilding",
                         fitz.get_pdf_str(str(tag["building"])))
    if tag.get("generated"):
        doc.xref_set_key(annotation.xref, "UnitMatrixGenerated", "true")


def build_xlsx(tags: list[dict[str, Any]], units: list[dict[str, Any]] | None = None,
               merged: list[dict[str, Any]] | None = None,
               sheet_of: dict[int, str] | None = None,
               floor_summary: list[tuple[str, int]] | None = None,
               unit_summary: list[tuple[str, int]] | None = None) -> bytes:
    """Four tabs: Unit Tags, Floor Tags, Floor Tags by Level & Sheet, Merged.

    `units` are the labels read off the unit-plan sheets, `merged` the grouped table from
    the matcher, and `sheet_of` maps a page number to its sheet number for tab three.
    """
    bold = Font(bold=True)
    sheet_of = sheet_of or {}
    wb = Workbook()
    written = []

    # 1. the unit plans drawn on the unit-plan sheets
    unit_tab = wb.active
    unit_tab.title = "Unit Tags"
    unit_tab.append(["Unit", "Count"])
    unit_counts = (Counter(dict(unit_summary)) if unit_summary is not None
                   else Counter(label_of(u) for u in (units or [])))
    for name in sorted(unit_counts, key=natural_key):
        unit_tab.append([name, unit_counts[name]])
    unit_tab.append(["Grand Total", sum(unit_counts.values())])
    written.append(unit_tab)

    # 2. the floor tags counted on the floor plans
    floor_tab = wb.create_sheet("Floor Tags")
    floor_tab.append(["Floor Tag", "Qty"])
    summary = floor_summary if floor_summary is not None else summarise(tags)
    summary = sorted(summary, key=lambda item: natural_key(item[0]))
    for label, qty in summary:
        floor_tab.append([label, qty])
    floor_tab.append(["Grand Total", sum(q for _, q in summary)])
    written.append(floor_tab)

    # 3. the same floor tags, broken out by the level and the sheet they were found on
    detail = wb.create_sheet("Floor Tags by Level & Sheet")
    detail.append(["Floor Tag", "Level", "Sheet", "Page", "Qty"])
    rows = Counter((label_of(t), _floor(t), sheet_of.get(int(t["page"]), "") or "—",
                    int(t["page"])) for t in tags)
    for (label, floor, sheet, page), qty in sorted(
            rows.items(), key=lambda item: (natural_key(item[0][0]),
                                            natural_key(item[0][1]),
                                            natural_key(item[0][2]), item[0][3])):
        detail.append([label, floor, sheet, page, qty])
    detail.append(["Grand Total", "", "", "", sum(rows.values())])
    detail.column_dimensions["B"].width = 20
    written.append(detail)

    # 4. the floor tags grouped under their unit plan
    merge_tab = wb.create_sheet("Merged")
    merge_tab.append(["Floor Tag", "Unit Plan", "Qty", "Merge Qty"])
    for row in (merged or []):
        merge_tab.append([row.get("tag", ""), row.get("unit", ""),
                          row.get("qty", ""), row.get("merged", "")])
        if row.get("manual"):
            merge_tab.cell(row=merge_tab.max_row, column=1).font = MANUAL_FONT
    # Merge the unit plan and its merged quantity down each group, as the manual takeoffs
    # do: a group starts at a row that names a plan and runs to the row before the next one.
    rows_out = list(merged or [])
    starts = [i for i, row in enumerate(rows_out) if str(row.get("unit") or "")]
    for position, start in enumerate(starts):
        end = starts[position + 1] - 1 if position + 1 < len(starts) else len(rows_out) - 1
        if end > start:
            for column in ("B", "D"):
                merge_tab.merge_cells(f"{column}{start + 2}:{column}{end + 2}")
    centre = Alignment(vertical="center")
    for row in merge_tab.iter_rows(min_row=2, max_row=merge_tab.max_row):
        for cell in row:
            cell.alignment = centre

    merge_tab.append(["Grand Total", "",
                      sum(r["qty"] for r in rows_out if isinstance(r.get("qty"), int)),
                      sum(r["merged"] for r in rows_out if isinstance(r.get("merged"), int))])
    written.append(merge_tab)

    for sheet in written:
        for cell in (*sheet[1], *sheet[sheet.max_row]):
            cell.font = bold
        sheet.column_dimensions["A"].width = 22
        sheet.freeze_panes = "A2"
    for column in ("B", "C", "D"):
        merge_tab.column_dimensions[column].width = 14

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def build_pdf(pdf_bytes: bytes, tags: list[dict[str, Any]],
              units: list[dict[str, Any]] | None = None,
              floor_annotations: list[dict[str, Any]] | None = None) -> bytes:
    """Add an orange square marker and horizontal name caption per occurrence.

    These are ordinary review annotations. Revu's native Count measurement format is
    application-specific and is not synthesized here.
    """
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        floor_records = list(floor_annotations) if floor_annotations is not None else list(tags)
        for tag in floor_records + list(units or []):
            try:
                page_number = int(tag["page"])
            except Exception:
                logger.warning("Skipping PDF tag marker (page=%r, tag=%r): invalid page",
                               tag.get("page", "?"), tag.get("tag_id", "?"))
                continue
            if not 1 <= page_number <= len(doc):
                logger.warning("Skipping PDF tag marker (page=%r, tag=%r): page outside PDF",
                               tag.get("page", "?"), tag.get("tag_id", "?"))
                continue
            name = label_of(tag)
            display_name = (f"{name} — {tag['building']}" if tag.get("building") else name)
            marker_color = MARKUP_ORANGE
            color_hex = tag.get("building_color")
            if isinstance(color_hex, str) and len(color_hex) == 7 and color_hex.startswith("#"):
                try:
                    marker_color = tuple(int(color_hex[i:i + 2], 16) / 255
                                         for i in (1, 3, 5))
                except ValueError:
                    marker_color = MARKUP_ORANGE
            page = doc[page_number - 1]
            box = _tag_marker_rect(tag, page)
            if box is None:
                continue

            try:
                marker = page.add_rect_annot(box)
                marker.set_colors(stroke=marker_color, fill=marker_color)
                marker.set_border(width=0.4)
                marker.set_opacity(1.0)
                marker.set_info(title=MARKUP_AUTHOR, subject=UNIT_SUBJECT, content=name)
                doc.xref_set_key(marker.xref, "Label", fitz.get_pdf_str(name))
                _set_annotation_identity(doc, marker, tag, "marker")
                marker.update()

                font_size = 9.0
                label_height = font_size + 6.0
                bounds = fitz.Rect(page.cropbox)
                page_width = bounds.width
                label_width = min(max(box.width + 8, len(display_name) * font_size * 0.64 + 8),
                                  220.0, page_width)
                label_x0 = min(max(box.x1 + 3, bounds.x0),
                               bounds.x1 - label_width)
                label_y1 = box.y0 - 1.5
                label_y0 = label_y1 - label_height
                if label_y0 < bounds.y0:
                    label_y0 = box.y1 + 1.5
                    label_y1 = label_y0 + label_height
                label_y1 = min(label_y1, bounds.y1)
                label_y0 = max(bounds.y0, label_y1 - label_height)
                caption_box = fitz.Rect(label_x0, label_y0,
                                        label_x0 + label_width, label_y1)
                if (caption_box.is_empty or caption_box.width <= 0
                        or caption_box.height <= 0
                        or not all(math.isfinite(value) for value in caption_box)):
                    logger.warning("Skipping PDF tag caption (page=%r, tag=%r): invalid caption rectangle",
                                   tag.get("page", "?"), tag.get("tag_id", "?"))
                    continue
                caption = page.add_freetext_annot(
                    caption_box, display_name, fontsize=font_size, fontname="Helv",
                    text_color=(0.05, 0.05, 0.05), fill_color=(1.0, 1.0, 1.0),
                    border_color=None, border_width=0, align=fitz.TEXT_ALIGN_LEFT,
                    rotate=0, richtext=True,
                    style=f"font: bold {font_size:g}pt Helvetica; color: #0d0d0d")
                caption.set_info(title=MARKUP_AUTHOR, subject="UNIT NAME",
                                 content=display_name)
                doc.xref_set_key(caption.xref, "Label", fitz.get_pdf_str(name))
                _set_annotation_identity(doc, caption, tag, "caption")
                caption.update()
            except Exception as exc:
                logger.warning("Skipping PDF tag annotation (page=%r, tag=%r): %s",
                               tag.get("page", "?"), tag.get("tag_id", "?"), exc)
        return doc.tobytes(garbage=3, deflate=True)
