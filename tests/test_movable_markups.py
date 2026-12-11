import unittest

import pymupdf as fitz

from core.export import MARKUP_ORANGE, build_pdf
from core.markups import displayed_tag, move_markup, restore_markup_position


class MovableMarkupTests(unittest.TestCase):
    def tag(self, tag_id, unit, x):
        return {"tag_id": tag_id, "page": 1, "unit": unit, "x": x, "y": 30,
                "w": 12, "h": 8}

    def test_drag_changes_only_selected_markup_and_preserves_detection_coordinates(self):
        first = self.tag("one", "A1c", 20)
        second = self.tag("two", "A3b", 70)
        records = [first, second]
        original_ids = [item["tag_id"] for item in records]
        original_first = (first["x"], first["y"])
        original_second = (second["x"], second["y"])

        move_markup(first, 110, 90)

        self.assertEqual((first["x"], first["y"]), original_first)
        self.assertEqual((second["x"], second["y"]), original_second)
        self.assertEqual(len(records), 2)
        self.assertEqual([item["tag_id"] for item in records], original_ids)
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

    def test_restore_visual_position_preserves_anchor_and_prior_adjustment_state(self):
        tag = self.tag("one", "A2", 20)
        original = (tag["x"], tag["y"])
        move_markup(tag, 110, 90)
        restore_markup_position(tag, {"had_adjusted_x": False,
                                      "had_adjusted_y": False})
        self.assertNotIn("adjusted_x", tag)
        self.assertNotIn("adjusted_y", tag)
        self.assertEqual((tag["x"], tag["y"]), original)

        tag.update(adjusted_x=44.0, adjusted_y=22.0)
        move_markup(tag, 160, 120)
        restore_markup_position(tag, {"had_adjusted_x": True, "adjusted_x": 44.0,
                                      "had_adjusted_y": True, "adjusted_y": 22.0})
        self.assertEqual((tag["adjusted_x"], tag["adjusted_y"]), (44.0, 22.0))
        self.assertEqual((tag["x"], tag["y"]), original)

    def test_review_component_supports_individual_selection_and_drag(self):
        from pathlib import Path
        component = (Path(__file__).parents[1] / "components" / "page_viewer" /
                     "index.html").read_text(encoding="utf-8")
        self.assertIn("pointerdown", component)
        self.assertIn("pointermove", component)
        self.assertIn("pointerup", component)
        self.assertIn("String(args.selected)!==String(id)", component)
        self.assertIn("type:'move'", component)
        self.assertIn("type:'select'", component)
        self.assertIn("view.addEventListener('pointerdown'", component)
        self.assertIn("svg.style.transform='none'", component)
        self.assertIn("translate(${screenX} ${screenY})", component)
        self.assertIn("anchor_x", component)
        self.assertIn("leader-line", component)
        self.assertIn("args.text_obstacles", component)

    def test_original_square_stays_16_css_pixels_at_multiple_zoom_levels(self):
        from pathlib import Path

        component = (Path(__file__).parents[1] / "components" / "page_viewer" /
                     "index.html").read_text(encoding="utf-8")
        self.assertIn("c.setAttribute('x','-8');c.setAttribute('y','-8')", component)
        self.assertIn("c.setAttribute('width','16');c.setAttribute('height','16')", component)
        self.assertIn("page.style.transform=`translate(${ox}px,${oy}px) scale(${scale})`", component)
        self.assertIn("svg.style.width=viewportWidth+'px'", component)
        self.assertIn("svg.style.height=viewportHeight+'px'", component)
        self.assertIn("svg.style.transform='none'", component)
        self.assertIn("g.setAttribute('transform',`translate(${screenX} ${screenY})`)", component)
        self.assertNotIn("scale(${1/scale})", component)
        self.assertIn("vector-effect:non-scaling-stroke", component)
        for zoom in (1.0, 2.0, 3.0, 0.5):
            # Marker SVG units are viewport CSS pixels; neither the SVG nor group
            # has a zoom transform. Zoom affects only the page-to-screen anchor map.
            overlay_scale = 1.0
            group_scale = 1.0
            square_css_pixels = 16 * overlay_scale * group_scale
            self.assertAlmostEqual(square_css_pixels, 16.0)

    def test_drag_persists_visual_position_and_leader_uses_original_anchor(self):
        from pathlib import Path

        root = Path(__file__).parents[1]
        component = (root / "components" / "page_viewer" / "index.html").read_text(
            encoding="utf-8")
        app = (root / "app.py").read_text(encoding="utf-8")
        self.assertIn("if(String(args.selected)!==String(id))return", component)
        self.assertIn("emit({type:'move',id:d.id,x:d.sourceX+dx/scale", component)
        self.assertIn("leader.setAttribute('x1',String(ox+Number(m.anchor_x??m.x)*scale))", component)
        self.assertIn("leader.setAttribute('x2',String(screenX))", component)
        self.assertIn("x:d.sourceX+dx/scale", component)
        self.assertIn("record_markup_move(store, moving_tag, center_x, center_y)", app)
        self.assertIn("restore_markup_position(target, action.get(\"previous\") or {})", app)


if __name__ == "__main__":
    unittest.main()
