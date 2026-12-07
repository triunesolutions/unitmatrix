import unittest
from pathlib import Path

import pymupdf as fitz

from core.detect import detect_unit_types


WAYFINDER = next((path for path in (
    Path.home() / "Downloads" / "Nitin_Wayfinder Canopy 1ST Steet.pdf",
    Path(r"C:\Users\91739\Desktop\UNITS FILES 2\9.15.26 Wayfinder Canopy 1ST STreet")
    / "Plans_Specs" / "Wayfinder Canopy 1ST Steet.pdf",
) if path.is_file()), Path(r"C:\Users\91739\Desktop\UNITS FILES 2\9.15.26 Wayfinder Canopy 1ST STreet")
    / "Plans_Specs" / "Wayfinder Canopy 1ST Steet.pdf")


@unittest.skipUnless(WAYFINDER.is_file(), "Wayfinder sample PDF is not available")
class WayfinderPageFiveRegression(unittest.TestCase):
    def test_multiline_tag_is_complete_and_standalone_tag_stays_separate(self):
        with fitz.open(WAYFINDER) as document:
            page = document[4]
            tags = detect_unit_types(page, 5)

        complete = [tag for tag in tags if tag["unit"] == "A7 ANSI B"]
        self.assertEqual(len(complete), 1)
        self.assertEqual(complete[0]["matched_text"], "UNIT A7 ANSI B")
        self.assertAlmostEqual(complete[0]["x"], 1666.4, delta=1.0)
        self.assertAlmostEqual(complete[0]["y"], 1110.1, delta=1.0)

        standalone = [tag for tag in tags if tag["unit"] == "A7"
                      and tag["x"] < 1300 and tag["y"] < 500]
        self.assertEqual(len(standalone), 1)


@unittest.skipUnless(WAYFINDER.is_file(), "Wayfinder sample PDF is not available")
class WayfinderCompleteLabelRegression(unittest.TestCase):
    CASES = (
        (5, "A7 ANSI B", 1666.4, 1110.1, "A7", 1212.6, 460.5),
        (17, "A8 ANSI", 1573.6, 1464.0, "A8", 1695.4, 1716.7),
        (19, "A8 ANSI", 1588.7, 1167.3, "A8", 1712.9, 1489.3),
        (22, "A8 ANSI", 1332.7, 1693.4, "A7", 1006.9, 1765.3),
        (26, "B2 ANSI", 1073.4, 1558.4, "B2", 1449.7, 1620.3),
        (32, "C1 ANSI", 551.4, 1660.9, "B2", 1160.6, 1699.0),
        (36, "B2 ANSI", 1606.9, 1183.4, "A1", 1304.3, 1183.4),
    )

    def test_complete_labels_have_one_marker_and_keep_nearby_tags_independent(self):
        with fitz.open(WAYFINDER) as document:
            for page_number, name, x, y, nearby, nearby_x, nearby_y in self.CASES:
                with self.subTest(page=page_number, name=name):
                    tags = detect_unit_types(document[page_number - 1], page_number)
                    matches = [tag for tag in tags if tag["unit"] == name]
                    self.assertEqual(len(matches), 1)
                    self.assertAlmostEqual(matches[0]["x"], x, delta=1.0)
                    self.assertAlmostEqual(matches[0]["y"], y, delta=1.0)
                    self.assertEqual(matches[0]["matched_text"],
                                     "UNIT " + name if page_number == 5 or name.startswith("A8")
                                     else name)

                    independent = [tag for tag in tags if tag["unit"] == nearby
                                   and abs(tag["x"] - nearby_x) < 1.0
                                   and abs(tag["y"] - nearby_y) < 1.0]
                    self.assertEqual(len(independent), 1)

    def test_prominent_unprefixed_labels_survive_vector_and_text_block_filters(self):
        expected = (
            (8, "A7", 1203.6, 454.5),
            (8, "A7", 1372.0, 594.8),
            (11, "C1", 950.0, 329.1),
            (11, "A7", 1372.0, 621.8),
            (11, "B1", 1149.0, 808.0),
            (14, "A7", 1372.0, 626.7),
            (14, "B1", 1135.8, 846.5),
            (40, "A6", 1215.5, 1337.5),
            (40, "A6", 1432.2, 1341.5),
            (41, "A6", 1215.5, 1337.5),
            (41, "A6", 1432.2, 1341.5),
            (42, "A6", 1215.5, 1337.5),
            (42, "A6", 1432.2, 1341.5),
        )
        with fitz.open(WAYFINDER) as document:
            by_page = {page: detect_unit_types(document[page - 1], page)
                       for page in {case[0] for case in expected}}

        for page, name, x, y in expected:
            with self.subTest(page=page, name=name, x=x, y=y):
                matches = [tag for tag in by_page[page]
                           if tag["unit"] == name
                           and abs(tag["x"] - x) < 1.0
                           and abs(tag["y"] - y) < 1.0]
                self.assertEqual(len(matches), 1)

    def test_unrelated_drawing_notes_do_not_become_tags(self):
        with fitz.open(WAYFINDER) as document:
            tags = detect_unit_types(document[4], 5)
        names = {tag["unit"] for tag in tags}
        self.assertTrue({"A7 ANSI B", "A7"}.issubset(names))
        self.assertTrue({"Package", "Restroom", "Fire Riser", "Electrical", "HVAC NOTES"}.isdisjoint(names))

    def test_known_legend_schedule_and_detail_pages_do_not_become_unit_tags(self):
        with fitz.open(WAYFINDER) as document:
            for page_number in (1, 3, 4, 29, 46, 53, 69):
                with self.subTest(page=page_number):
                    self.assertEqual(detect_unit_types(document[page_number - 1], page_number), [])

    def test_plan_labels_survive_notes_and_schedule_context_on_same_page(self):
        with fitz.open(WAYFINDER) as document:
            tags = detect_unit_types(document[25], 26)

        self.assertIn("B2 ANSI", {tag["unit"] for tag in tags})
        self.assertIn("B2", {tag["unit"] for tag in tags})
        self.assertTrue({"HVAC NOTES", "Keynote Legend",
                         "MECHANICAL RA GRILLE SCHEDULE"}.isdisjoint(
                             tag["unit"] for tag in tags))


if __name__ == "__main__":
    unittest.main()
