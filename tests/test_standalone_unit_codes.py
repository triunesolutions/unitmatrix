import unittest

import pymupdf as fitz

from core.detect import detect_unit_types


class StandaloneUnitCodeDetectionTests(unittest.TestCase):
    def test_prominent_standalone_dwelling_codes_are_counted_not_small_equipment_refs(self):
        doc = fitz.open()
        page = doc.new_page(width=1000, height=700)

        # Typical plan notes and equipment callouts establish the page's text scale.
        for index in range(8):
            page.insert_text((40, 40 + index * 18), f"PLAN NOTE {index}", fontsize=8)
        page.insert_text((300, 180), "M01", fontsize=8)
        page.insert_text((350, 180), "M49", fontsize=8)

        # Apartment type identifiers on this drawing are standalone and prominent.
        for text, point in (("A7", (220, 260)), ("B5", (520, 360)), ("A5", (780, 520))):
            page.insert_text(point, text, fontsize=24)

        tags = detect_unit_types(page, 1)

        self.assertEqual([tag["unit"] for tag in tags], ["A7", "B5", "A5"])
        self.assertTrue(all(tag["source"] == "PDF text" for tag in tags))


if __name__ == "__main__":
    unittest.main()
