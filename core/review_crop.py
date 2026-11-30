"""Geometry for tag review crops, kept separate from detection records."""

from __future__ import annotations

import pymupdf as fitz


def pixmap_origin(pixmap, render_scale: float) -> tuple[float, float]:
    """PDF point origin corresponding to the rasterized pixmap's first pixel."""
    return pixmap.x / render_scale, pixmap.y / render_scale


def review_view_size(tag_box: tuple[float, float, float, float], mode: str,
                     scale: float = 1.0) -> tuple[float, float]:
    """Crop span in PDF points for tag-focused or context-focused review."""
    tag = fitz.Rect(*tag_box).normalize()
    if mode == "tag":
        width, height = max(150.0, tag.width + 72.0), max(120.0, tag.height + 72.0)
    else:
        width, height = max(900.0, tag.width + 600.0), max(650.0, tag.height + 440.0)
    factor = max(0.25, min(float(scale), 4.0))
    return width / factor, height / factor


def review_crop_rect(page_rect: fitz.Rect, center: tuple[float, float],
                    minimum_size: tuple[float, float],
                    tag_box: tuple[float, float, float, float] | None = None,
                    padding: float = 48.0) -> fitz.Rect:
    """Return a page-bounded crop that contains the tag plus surrounding context.

    ``tag_box`` is x0, y0, x1, y1 in rendered page coordinates. The input box is only
    used to size the view; it is never changed. Near page edges the crop shifts inward
    only as much as needed, and crops for pages smaller than the requested window use
    the page's full extent without stretching it.
    """
    page = fitz.Rect(page_rect)
    minimum_width, minimum_height = minimum_size
    cx, cy = center
    if tag_box is None:
        tag = fitz.Rect(cx, cy, cx, cy)
    else:
        tag = fitz.Rect(*tag_box).normalize()

    width = max(float(minimum_width), tag.width + 2 * padding)
    height = max(float(minimum_height), tag.height + 2 * padding)
    width = min(width, page.width)
    height = min(height, page.height)

    x0 = min(max(cx - width / 2, page.x0), page.x1 - width)
    y0 = min(max(cy - height / 2, page.y0), page.y1 - height)
    return fitz.Rect(x0, y0, x0 + width, y0 + height)
