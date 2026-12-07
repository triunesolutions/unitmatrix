import unittest
from pathlib import Path

import pymupdf as fitz

from core.detect import detect_unit_types


BALFOUR = Path(r"C:\Users\91739\Downloads\Balfour Lofts Arlington_New.pdf")


@unittest.skipUnless(BALFOUR.is_file(), "Balfour Lofts sample PDF is not available")
class BalfourPageTwoRegression(unittest.TestCase):
    def test_floor_tags_use_printed_unit_type_and_keep_occurrences(self):
        with fitz.open(BALFOUR) as document:
            tags = [tag for page_no in range(2, 8)
                    for tag in detect_unit_types(document[page_no - 1], page_no)]

        by_page = {}
        for tag in tags:
            by_page.setdefault(tag["page"], []).append(tag)
        self.assertEqual({page: len(by_page.get(page, [])) for page in range(2, 8)},
                         {2: 5, 3: 12, 4: 14, 5: 27, 6: 13, 7: 27})
        page_six = [tag for tag in by_page[6] if tag["unit_no"] in {"314", "316", "318"}]
        self.assertEqual([(tag["unit_no"], tag["unit"]) for tag in page_six],
                         [("314", "S1"), ("316", "S1"), ("318", "S1")])
        self.assertEqual(sum(tag["unit"] == "S1" for tag in tags), 21)
        self.assertTrue(all(tag["matched_text"].startswith("UNIT TYPE ")
                            for tag in tags))

    def test_no_floor_tags_are_created_from_unit_plan_sheets(self):
        with fitz.open(BALFOUR) as document:
            for page_no in range(12, 16):
                self.assertEqual(detect_unit_types(document[page_no - 1], page_no), [])


if __name__ == "__main__":
    unittest.main()
