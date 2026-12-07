import unittest
from pathlib import Path

import pymupdf as fitz

from core.detect import (_has_adjacent_unit_number, _lines, detect_unit_tags,
                         detect_unit_types)


NITIN = Path(r"C:\Users\91739\Downloads\Nitin_9.23.26 Town Lake Austin (2).pdf")


def _auto_detect_page(page, page_number):
    """Mirror the production Auto Detect merge of typed and bedroom-stack tags."""
    found = detect_unit_types(page, page_number)
    for tag in detect_unit_tags(page, page_number, [item["unit"] for item in found]):
        cx, cy = tag["x"] + tag["w"] / 2, tag["y"] + tag["h"] / 2
        if not any(((other["x"] + other["w"] / 2 - cx) ** 2
                    + (other["y"] + other["h"] / 2 - cy) ** 2) ** 0.5 < 90
                   for other in found):
            found.append(tag)
    return found


@unittest.skipUnless(NITIN.is_file(), "Nitin Town Lake sample PDF is not available")
class ExplicitUnitGeometryCohortRegression(unittest.TestCase):
    def test_target_sheets_recover_all_printed_unit_occurrences(self):
        expected = {23: 12, 24: 12, 25: 14}
        with fitz.open(NITIN) as document:
            for page_number, count in expected.items():
                with self.subTest(page=page_number):
                    tags = _auto_detect_page(document[page_number - 1], page_number)
                    self.assertEqual(len(tags), count)
                    self.assertTrue(all(tag["matched_text"].startswith("UNIT ")
                                        for tag in tags))

    def test_working_comparison_sheet_counts_remain_stable(self):
        with fitz.open(NITIN) as document:
            self.assertEqual(len(_auto_detect_page(document[21], 22)), 13)
            self.assertEqual(len(_auto_detect_page(document[25], 26)), 12)

    def test_repeated_identical_labels_at_distinct_locations_remain_separate(self):
        with fitz.open(NITIN) as document:
            tags = _auto_detect_page(document[22], 23)

        repeated = [tag for tag in tags if tag["unit"] == "A2.2"]
        self.assertEqual(len(repeated), 4)
        self.assertEqual(len({tag["tag_id"] for tag in repeated}), 4)


class ExplicitUnitGeometryEvidenceTests(unittest.TestCase):
    def test_repeated_distributed_labels_with_local_plan_vectors_are_accepted(self):
        document = fitz.open()
        try:
            page = document.new_page(width=700, height=500)
            for index in range(6):
                x = 100 + (index % 3) * 170
                y = 120 + (index // 3) * 180
                page.insert_text((x, y), "UNIT A1", fontsize=8)
                for dx, dy in ((20, 15), (35, 15), (20, 30), (35, 30)):
                    page.draw_rect(fitz.Rect(x + dx, y + dy,
                                             x + dx + 8, y + dy + 8))

            tags = detect_unit_types(page, 1)
            self.assertEqual(len(tags), 6)
            self.assertEqual({tag["unit"] for tag in tags}, {"A1"})
        finally:
            document.close()

    def test_alphanumeric_mechanical_callout_is_not_an_apartment_number(self):
        document = fitz.open()
        try:
            page = document.new_page(width=600, height=400)
            page.insert_text((100, 100), "UNIT A1", fontsize=8)
            page.insert_text((100, 112), "X05", fontsize=8)
            lines = _lines(page)
            label = next(line for line in lines if line["text"] == "UNIT A1")
            self.assertFalse(_has_adjacent_unit_number(label, lines))
        finally:
            document.close()

    def test_schedule_notes_and_sparse_plan_geometry_do_not_create_tags(self):
        document = fitz.open()
        try:
            page = document.new_page(width=900, height=700)
            page.insert_text((40, 40), "UNIT TYPE SCHEDULE", fontsize=16)
            # Repeated note-like labels exercise the cohort gate without plan vectors.
            for index in range(6):
                x = 100 + (index % 3) * 180
                y = 140 + (index // 3) * 220
                page.insert_text((x, y), f"UNIT NOTE{index + 1}", fontsize=8)
            self.assertEqual(detect_unit_types(page, 1), [])
        finally:
            document.close()

    def test_distributed_labels_with_sparse_unrelated_vectors_do_not_create_tags(self):
        document = fitz.open()
        try:
            page = document.new_page(width=900, height=700)
            for index in range(6):
                x = 100 + (index % 3) * 180
                y = 140 + (index // 3) * 220
                page.insert_text((x, y), "UNIT A1", fontsize=8)
            # A stray vector makes this a geometry-bearing page, but provides no
            # local corroboration for the repeated text labels.
            page.draw_rect(fitz.Rect(820, 620, 824, 624))
            self.assertEqual(detect_unit_types(page, 1), [])
        finally:
            document.close()


if __name__ == "__main__":
    unittest.main()
