import unittest

import pymupdf as fitz

from core.export import build_pdf


def tag(tag_id, **coordinates):
    return {"tag_id": tag_id, "page": 1, "unit": tag_id, **coordinates}


class InvalidPdfAnnotationTests(unittest.TestCase):
    def setUp(self):
        document = fitz.open()
        document.new_page(width=200, height=140)
        self.pdf = document.tobytes()

    def export(self, tags):
        return fitz.open(stream=build_pdf(self.pdf, tags), filetype="pdf")

    def test_valid_position_keeps_solid_orange_square_and_caption(self):
        output = self.export([tag("A1c", x=40, y=50, w=15, h=8)])
        page = output[0]
        annotations = list(page.annots() or [])
        self.assertEqual([annotation.type[1] for annotation in annotations],
                         ["Square", "FreeText"])
        self.assertEqual(annotations[0].info["subject"], "FLOOR UNIT")
        self.assertEqual(annotations[1].info["content"], "A1c")
        self.assertAlmostEqual(annotations[0].rect.width, 18.0)
        self.assertAlmostEqual(annotations[0].rect.height, 18.0)
        self.assertEqual(tuple(round(value, 2) for value in annotations[0].colors["fill"]),
                         (1.0, 0.48, 0.05))

    def test_invalid_and_unclippable_rectangles_are_skipped_without_losing_valid_tags(self):
        invalid = [
            tag("missing", x=10, y=10, w=10),
            tag("malformed", x="bad", y=10, w=10, h=8),
            tag("nan", x=float("nan"), y=10, w=10, h=8),
            tag("infinity", x=10, y=float("inf"), w=10, h=8),
            tag("zero-width", x=10, y=10, w=0, h=8),
            tag("zero-height", x=10, y=10, w=8, h=0),
            tag("outside", x=240, y=10, w=8, h=8),
            tag("below", x=10, y=180, w=8, h=8),
        ]
        valid = tag("valid", x=20, y=20, w=10, h=8)
        original = [dict(item) for item in invalid + [valid]]
        output = self.export(invalid + [valid])
        page = output[0]
        annotations = list(page.annots() or [])
        self.assertEqual(sum(annotation.type[1] == "Square" for annotation in annotations), 1)
        self.assertEqual(sum(annotation.type[1] == "FreeText" for annotation in annotations), 1)
        self.assertEqual(invalid + [valid], original)

    def test_partial_page_edge_rectangles_and_captions_are_clipped(self):
        output = self.export([
            tag("left-edge", x=-4, y=60, w=9, h=8),
            tag("top-edge", x=80, y=-5, w=9, h=8),
            tag("right-edge", x=195, y=80, w=9, h=8),
            tag("bottom-edge", x=120, y=135, w=9, h=8),
        ])
        page = output[0]
        bounds = page.rect
        annotations = list(page.annots() or [])
        self.assertEqual(len(annotations), 8)
        for annotation in annotations:
            self.assertGreater(annotation.rect.width, 0)
            self.assertGreater(annotation.rect.height, 0)
            self.assertGreaterEqual(annotation.rect.x0, bounds.x0)
            self.assertGreaterEqual(annotation.rect.y0, bounds.y0)
            self.assertLessEqual(annotation.rect.x1, bounds.x1)
            self.assertLessEqual(annotation.rect.y1, bounds.y1)


if __name__ == "__main__":
    unittest.main()
