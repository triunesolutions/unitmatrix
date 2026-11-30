import unittest

import pymupdf as fitz

from core.export import MARKUP_ORANGE, build_pdf
from core.markups import displayed_tag, move_markup


class MovableMarkupTests(unittest.TestCase):
    def tag(self, tag_id, unit, x):
        return {"tag_id": tag_id, "page": 1, "unit": unit, "x": x, "y": 30,
                "w": 12, "h": 8}

    def test_drag_changes_only_selected_markup_and_preserves_detection_coordinates(self):
        first = self.tag("one", "A1c", 20)
        second = self.tag("two", "A3b", 70)
        original_first = (first["x"], first["y"])
        original_second = (second["x"], second["y"])

        move_markup(first, 110, 90)

        self.assertEqual((first["x"], first["y"]), original_first)
        self.assertEqual((second["x"], second["y"]), original_second)
        self.assertEqual((first["adjusted_x"], first["adjusted_y"]), (104, 86))
        self.assertEqual((displayed_tag(first)["x"], displayed_tag(first)["y"]), (104, 86))
        self.assertEqual(displayed_tag(second)["x"], second["x"])

        move_markup(second, 160, 120)
        self.assertEqual((second["x"], second["y"]), original_second)
        self.assertEqual((second["adjusted_x"], second["adjusted_y"]), (154, 116))
        self.assertEqual(displayed_tag(first)["adjusted_x"], first["adjusted_x"])

    def test_adjusted_marker_positions_and_names_persist_after_pdf_reopen(self):
        first = self.tag("one", "A1c", 20)
        second = self.tag("two", "S1", 70)
        move_markup(first, 110, 90)
        move_markup(second, 160, 120)
        source = fitz.open()
        source.new_page(width=240, height=180)

        tagged = build_pdf(source.tobytes(), [first, second])
        reopened = fitz.open(stream=tagged, filetype="pdf")
        page = reopened[0]
        annotations = list(page.annots() or [])
        markers = [item for item in annotations if item.type[1] == "Square"]
        labels = [item for item in annotations if item.type[1] == "FreeText"]
        self.assertEqual(len(markers), 2)
        self.assertEqual(len(labels), 2)
        by_name = {item.info["content"]: item for item in markers}
        self.assertEqual(set(by_name), {"A1c", "S1"})
        for name, center in (("A1c", (110, 90)), ("S1", (160, 120))):
            rect = by_name[name].rect
            self.assertAlmostEqual((rect.x0 + rect.x1) / 2, center[0], places=1)
            self.assertAlmostEqual((rect.y0 + rect.y1) / 2, center[1], places=1)
            self.assertEqual(by_name[name].info["subject"], "FLOOR UNIT")
            self.assertEqual(tuple(round(v, 2) for v in by_name[name].colors["fill"]),
                             MARKUP_ORANGE)
        self.assertEqual({item.info["content"] for item in labels}, {"A1c", "S1"})

    def test_review_component_supports_individual_selection_and_drag(self):
        from pathlib import Path
        component = (Path(__file__).parents[1] / "components" / "tag_viewer" /
                     "index.html").read_text(encoding="utf-8")
        self.assertIn("pointerdown", component)
        self.assertIn("pointermove", component)
        self.assertIn("pointerup", component)
        self.assertIn("classList.add(\"selected\")", component)
        self.assertIn("marker.name", component)


if __name__ == "__main__":
    unittest.main()
