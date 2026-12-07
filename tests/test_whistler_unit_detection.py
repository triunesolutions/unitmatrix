import unittest
from collections import Counter
from pathlib import Path

import pymupdf as fitz

from core.detect import _dedupe, detect_unit_types


WHISTLER = Path(r"C:\Users\91739\Downloads\Nitin_7.15.26 Whistler Sports Legacies.pdf")


@unittest.skipUnless(WHISTLER.is_file(), "Whistler sample PDF is not available")
class WhistlerUnitDetectionRegression(unittest.TestCase):
    def test_page_16_returns_the_22_printed_unit_labels(self):
        with fitz.open(WHISTLER) as document:
            tags = detect_unit_types(document[15], 16)

        self.assertEqual(len(tags), 22)
        self.assertEqual(Counter(tag["unit_no"] for tag in tags),
                         Counter(str(number) for number in range(401, 423)))
        self.assertEqual(Counter(tag["unit"] for tag in tags),
                         Counter({"C1": 7, "B": 6, "A": 5, "D1": 2, "D2": 1, "E": 1}))
        self.assertTrue(all(tag["matched_text"].startswith("UNIT ") for tag in tags))

        false_positive_text = {
            "300W EBB", "BY ELEC", "PTHP-1", '24"x12"', '12"x10"',
            "L-1", "S-2", "MUA-1", "406", "407", "408", "409",
        }
        self.assertTrue(false_positive_text.isdisjoint(tag["unit"] for tag in tags))

    def test_known_non_unit_pages_and_parking_numbers_do_not_become_tags(self):
        with fitz.open(WHISTLER) as document:
            for page_number in (4, 12, 20, 28, 29):
                with self.subTest(page=page_number):
                    self.assertEqual(detect_unit_types(document[page_number - 1], page_number), [])

            page_five = detect_unit_types(document[4], 5)

        self.assertEqual(len(page_five), 10)
        self.assertEqual(Counter(tag["unit"] for tag in page_five),
                         Counter({"C1": 4, "B": 6}))
        self.assertTrue(all(tag["unit_no"] for tag in page_five))

    def test_same_name_nearby_tags_are_not_distance_suppressed(self):
        def tag(x, y, source):
            return {"unit": "B", "x": x, "y": y, "w": 26.0, "h": 9.0,
                    "source": source}

        adjacent = _dedupe([tag(100.0, 100.0, "PDF text"),
                            tag(150.0, 100.0, "PDF text")])
        overlaid = _dedupe([tag(100.0, 100.0, "PDF text"),
                            tag(100.0, 100.0, "OCR")])

        self.assertEqual(len(adjacent), 2)
        self.assertEqual(len(overlaid), 1)


if __name__ == "__main__":
    unittest.main()
