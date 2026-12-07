"""Assisted, review-first correspondence between apartment regions on floor plans.

This module deliberately does not detect regions automatically. Users draw each
physical apartment occurrence and provide three or more matching drawing anchors
before geometric suggestions are calculated.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable
import uuid


def _point(value: Iterable[float]) -> tuple[float, float]:
    x, y = value
    return float(x), float(y)


def affine_from_anchors(anchors: list[dict[str, Any]]) -> tuple[float, ...]:
    """Return source-normalized to target-normalized 2D affine coefficients.

    At least three non-collinear anchor pairs are required. Coefficients are
    returned as (a, b, c, d, e, f), where X=a*x+b*y+c and Y=d*x+e*y+f.
    """
    pairs = [(_point(item["source"]), _point(item["target"])) for item in anchors]
    if len(pairs) < 3:
        raise ValueError("Add at least three matching alignment anchors.")
    # Require a non-collinear triple, then fit all anchors with least squares so
    # extra pairs improve registration and expose inconsistent placement.
    has_independent_anchors = False
    for i in range(len(pairs) - 2):
        for j in range(i + 1, len(pairs) - 1):
            for k in range(j + 1, len(pairs)):
                tri = (pairs[i], pairs[j], pairs[k])
                matrix = [[x, y, 1.0] for (x, y), _ in tri]
                determinant = (matrix[0][0] * (matrix[1][1] - matrix[2][1])
                               - matrix[0][1] * (matrix[1][0] - matrix[2][0])
                               + matrix[1][0] * matrix[2][1]
                               - matrix[2][0] * matrix[1][1])
                if abs(determinant) > 1e-8:
                    has_independent_anchors = True
                    break
            if has_independent_anchors:
                break
        if has_independent_anchors:
            break
    if not has_independent_anchors:
        raise ValueError("Alignment anchors must not lie on one straight line.")
    matrix = [[x, y, 1.0] for (x, y), _ in pairs]

    def solve(values: list[float]) -> tuple[float, float, float]:
        rows = []
        for row_index in range(3):
            rows.append([
                sum(row[row_index] * row[col] for row in matrix)
                for col in range(3)
            ] + [sum(row[row_index] * value for row, value in zip(matrix, values))])
        for col in range(3):
            pivot = max(range(col, 3), key=lambda row: abs(rows[row][col]))
            if abs(rows[pivot][col]) < 1e-10:
                raise ValueError("Alignment anchors must not lie on one straight line.")
            rows[col], rows[pivot] = rows[pivot], rows[col]
            scale = rows[col][col]
            rows[col] = [value / scale for value in rows[col]]
            for row in range(3):
                if row == col:
                    continue
                scale = rows[row][col]
                rows[row] = [rows[row][n] - scale * rows[col][n]
                             for n in range(4)]
        return rows[0][3], rows[1][3], rows[2][3]

    xcoef = solve([target[0] for _, target in pairs])
    ycoef = solve([target[1] for _, target in pairs])
    return (*xcoef, *ycoef)


def transform_point(point: Iterable[float], transform: tuple[float, ...]) -> tuple[float, float]:
    x, y = _point(point)
    a, b, c, d, e, f = transform
    return a * x + b * y + c, d * x + e * y + f


def registration_error(anchors: list[dict[str, Any]], transform: tuple[float, ...]) -> float:
    """Mean anchor residual, as a fraction of target page diagonal."""
    if not anchors:
        return 0.0
    errors = []
    for anchor in anchors:
        actual = transform_point(anchor["source"], transform)
        target = _point(anchor["target"])
        errors.append(((actual[0] - target[0]) ** 2 + (actual[1] - target[1]) ** 2) ** 0.5)
    return sum(errors) / len(errors) / (2 ** 0.5)


def polygon_area(poly: list[Iterable[float]]) -> float:
    points = [_point(p) for p in poly]
    return abs(sum(points[i][0] * points[(i + 1) % len(points)][1]
                   - points[(i + 1) % len(points)][0] * points[i][1]
                   for i in range(len(points))) / 2) if len(points) >= 3 else 0.0


def polygon_centroid(poly: list[Iterable[float]]) -> tuple[float, float]:
    points = [_point(p) for p in poly]
    area = polygon_area(points)
    if area < 1e-10:
        return (sum(p[0] for p in points) / max(1, len(points)),
                sum(p[1] for p in points) / max(1, len(points)))
    signed = sum(points[i][0] * points[(i + 1) % len(points)][1]
                 - points[(i + 1) % len(points)][0] * points[i][1]
                 for i in range(len(points)))
    cx = sum((points[i][0] + points[(i + 1) % len(points)][0])
             * (points[i][0] * points[(i + 1) % len(points)][1]
                - points[(i + 1) % len(points)][0] * points[i][1])
             for i in range(len(points))) / (3 * signed)
    cy = sum((points[i][1] + points[(i + 1) % len(points)][1])
             * (points[i][0] * points[(i + 1) % len(points)][1]
                - points[(i + 1) % len(points)][0] * points[i][1])
             for i in range(len(points))) / (3 * signed)
    return cx, cy


def _clip(subject: list[tuple[float, float]], clipper: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Sutherland-Hodgman clipping; the triangulator supplies convex polygons."""
    output = subject[:]
    if len(clipper) < 3:
        return []
    orientation = 1 if sum(clipper[i][0] * clipper[(i + 1) % len(clipper)][1]
                           - clipper[(i + 1) % len(clipper)][0] * clipper[i][1]
                           for i in range(len(clipper))) >= 0 else -1
    for i, start in enumerate(clipper):
        end = clipper[(i + 1) % len(clipper)]
        incoming = output
        output = []
        if not incoming:
            break

        def inside(p: tuple[float, float]) -> bool:
            cross = ((end[0] - start[0]) * (p[1] - start[1])
                     - (end[1] - start[1]) * (p[0] - start[0]))
            return cross * orientation >= -1e-9

        def intersection(p1: tuple[float, float], p2: tuple[float, float]):
            dx1, dy1 = p2[0] - p1[0], p2[1] - p1[1]
            dx2, dy2 = end[0] - start[0], end[1] - start[1]
            denom = dx1 * dy2 - dy1 * dx2
            if abs(denom) < 1e-12:
                return p2
            t = ((start[0] - p1[0]) * dy2 - (start[1] - p1[1]) * dx2) / denom
            return p1[0] + t * dx1, p1[1] + t * dy1

        previous = incoming[-1]
        for current in incoming:
            if inside(current):
                if not inside(previous):
                    output.append(intersection(previous, current))
                output.append(current)
            elif inside(previous):
                output.append(intersection(previous, current))
            previous = current
    return output


def _triangulate(poly: list[tuple[float, float]]) -> list[list[tuple[float, float]]]:
    """Ear-clip a simple polygon so overlap also works for concave outlines."""
    points: list[tuple[float, float]] = []
    for point in poly:
        if not points or abs(point[0] - points[-1][0]) > 1e-10 \
                or abs(point[1] - points[-1][1]) > 1e-10:
            points.append(point)
    if len(points) > 2 and abs(points[0][0] - points[-1][0]) < 1e-10 \
            and abs(points[0][1] - points[-1][1]) < 1e-10:
        points.pop()
    if len(points) < 3:
        return []
    signed_area = sum(points[i][0] * points[(i + 1) % len(points)][1]
                      - points[(i + 1) % len(points)][0] * points[i][1]
                      for i in range(len(points)))
    if abs(signed_area) < 1e-10:
        return []
    orientation = 1 if signed_area > 0 else -1
    remaining = list(range(len(points)))
    triangles: list[list[tuple[float, float]]] = []

    def cross(a: tuple[float, float], b: tuple[float, float],
              c: tuple[float, float]) -> float:
        return ((b[0] - a[0]) * (c[1] - a[1])
                - (b[1] - a[1]) * (c[0] - a[0]))

    def in_triangle(point: tuple[float, float], a: tuple[float, float],
                    b: tuple[float, float], c: tuple[float, float]) -> bool:
        return all(cross(first, second, point) * orientation >= -1e-10
                   for first, second in ((a, b), (b, c), (c, a)))

    attempts = 0
    while len(remaining) > 3 and attempts < len(points) * len(points):
        clipped = False
        for position, current in enumerate(remaining):
            previous = remaining[position - 1]
            following = remaining[(position + 1) % len(remaining)]
            a, b, c = points[previous], points[current], points[following]
            if cross(a, b, c) * orientation <= 1e-10:
                continue
            if any(in_triangle(points[index], a, b, c)
                   for index in remaining
                   if index not in {previous, current, following}):
                continue
            triangles.append([a, b, c])
            remaining.pop(position)
            clipped = True
            break
        if not clipped:
            return []
        attempts += 1
    if len(remaining) == 3:
        triangles.append([points[index] for index in remaining])
    return triangles


def polygon_iou(first: list[Iterable[float]], second: list[Iterable[float]]) -> float:
    a, b = [_point(p) for p in first], [_point(p) for p in second]
    first_triangles, second_triangles = _triangulate(a), _triangulate(b)
    intersection = sum(polygon_area(_clip(first_triangle, second_triangle))
                       for first_triangle in first_triangles
                       for second_triangle in second_triangles)
    union = polygon_area(a) + polygon_area(b) - intersection
    return intersection / union if union > 1e-10 else 0.0


def _ratio_similarity(a: float, b: float) -> float:
    if min(a, b) <= 1e-9:
        return 0.0
    return min(a, b) / max(a, b)


def compare_regions(source: dict[str, Any], target: dict[str, Any],
                    transform: tuple[float, ...]) -> dict[str, Any]:
    """Explainable geometry score; it is a ranking aid, not match probability."""
    mapped = [transform_point(point, transform) for point in source["polygon"]]
    target_poly = [_point(point) for point in target["polygon"]]
    mapped_area, target_area = polygon_area(mapped), polygon_area(target_poly)
    mapped_center, target_center = polygon_centroid(mapped), polygon_centroid(target_poly)
    center_distance = ((mapped_center[0] - target_center[0]) ** 2
                       + (mapped_center[1] - target_center[1]) ** 2) ** 0.5
    area_similarity = _ratio_similarity(mapped_area, target_area)
    aspect_similarity = _ratio_similarity(
        max(1e-9, max(x for x, _ in mapped) - min(x for x, _ in mapped))
        / max(1e-9, max(y for _, y in mapped) - min(y for _, y in mapped)),
        max(1e-9, max(x for x, _ in target_poly) - min(x for x, _ in target_poly))
        / max(1e-9, max(y for _, y in target_poly) - min(y for _, y in target_poly)))
    overlap = polygon_iou(mapped, target_poly)
    proximity = max(0.0, 1.0 - center_distance / 0.15)
    score = 0.45 * overlap + 0.25 * proximity + 0.20 * area_similarity + 0.10 * aspect_similarity
    reasons = [f"mapped centroid distance {center_distance:.3f} page widths/heights",
               f"polygon overlap {overlap:.2f}",
               f"area similarity {area_similarity:.2f}",
               f"shape ratio similarity {aspect_similarity:.2f}"]
    return {"score": score, "overlap": overlap, "center_distance": center_distance,
            "area_similarity": area_similarity, "aspect_similarity": aspect_similarity,
            "reasons": reasons}


def propose_matches(source_regions: list[dict[str, Any]], target_regions: list[dict[str, Any]],
                    transform: tuple[float, ...], *, minimum: float = 0.38,
                    ambiguity_gap: float = 0.10) -> list[dict[str, Any]]:
    """Rank targets per distinct source occurrence, preventing silent many-to-one use."""
    ranked = []
    for source in source_regions:
        candidates = sorted(((compare_regions(source, target, transform), target)
                             for target in target_regions),
                            key=lambda item: item[0]["score"], reverse=True)
        best = candidates[0] if candidates else None
        second_score = candidates[1][0]["score"] if len(candidates) > 1 else 0.0
        if not best or best[0]["score"] < minimum:
            status = "unmatched"
        elif best[0]["score"] - second_score < ambiguity_gap:
            status = "ambiguous"
        else:
            status = "proposed"
        ranked.append({"source_region_id": source["region_id"],
                       "target_region_id": best[1]["region_id"] if best else None,
                       "status": status,
                       "score": best[0]["score"] if best else 0.0,
                       "second_score": second_score,
                       "evidence": best[0]["reasons"] if best else ["No target regions drawn."],
                       "candidates": [{"target_region_id": target["region_id"], **metrics}
                                      for metrics, target in candidates]})
    # A target occurrence cannot be proposed for two distinct source occurrences.
    claims: dict[str, list[dict[str, Any]]] = {}
    for item in ranked:
        if item["status"] == "proposed" and item["target_region_id"]:
            claims.setdefault(item["target_region_id"], []).append(item)
    for target_id, claimants in claims.items():
        if len(claimants) > 1:
            for item in claimants:
                item["status"] = "ambiguous"
                item["evidence"] = [*item["evidence"],
                                    f"Target {target_id} is also the leading candidate for another source region."]
    return ranked


def make_copied_tag(source_tag: dict[str, Any], target_region: dict[str, Any], *,
                    target_page: int, page_size: tuple[float, float],
                    correspondence_id: str, box_size: float = 16.0) -> dict[str, Any]:
    """Create an independent physical target record while retaining provenance."""
    center_x, center_y = polygon_centroid(target_region["polygon"])
    page_width, page_height = page_size
    x, y = center_x * page_width, center_y * page_height
    copied = deepcopy(source_tag)
    source_id = str(source_tag.get("tag_id") or "")
    copied.update({
        "tag_id": uuid.uuid4().hex,
        "page": int(target_page),
        "x": x - box_size / 2,
        "y": y - box_size / 2,
        "w": box_size,
        "h": box_size,
        "source": "correspondence_copy",
        "copied_from_tag_id": source_id,
        "correspondence_id": correspondence_id,
        "correspondence_region_id": str(target_region["region_id"]),
        "correspondence_source_page": int(source_tag.get("page", 0)),
        "original_unit": str(source_tag.get("original_unit") or source_tag.get("unit") or ""),
    })
    return copied
