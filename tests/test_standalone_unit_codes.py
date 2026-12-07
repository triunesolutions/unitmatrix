import unittest
from unittest.mock import patch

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

    def test_unprefixed_full_label_uses_local_drawing_style_and_keeps_all_words(self):
        doc = fitz.open()
        page = doc.new_page(width=1000, height=700)
        for index in range(8):
            page.insert_text((40, 40 + index * 18), f"PLAN NOTE {index}", fontsize=8)
        page.insert_text((220, 260), "A7", fontsize=24, fontname="hebo")
        page.insert_text((500, 260), "B5", fontsize=24, fontname="hebo")
        page.insert_text((220, 300), "ORCHID WING", fontsize=24, fontname="hebo")
        page.insert_text((700, 650), "FIRE RATED PARTITION", fontsize=8)

        tags = detect_unit_types(page, 1)
        labels = [tag for tag in tags if tag["unit"] == "ORCHID WING"]

        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0]["matched_text"], "ORCHID WING")
        self.assertAlmostEqual(labels[0]["x"], 220, delta=1)
        self.assertNotIn("FIRE RATED PARTITION", {tag["unit"] for tag in tags})
        doc.close()

    def test_ocr_labels_use_repeated_visual_context_without_a_name_pattern(self):
        def ocr_line(text, x, y, height):
            box = fitz.Rect(x, y, x + max(len(text) * height * 0.55, height), y + height)
            return {"text": text, "bbox": box, "source": "OCR", "font": (),
                    "font_size": height, "rotation": 0, "confidence": 90}

        lines = [ocr_line(f"NOTE {i}", 20, 20 + i * 12, 8) for i in range(5)]
        lines.extend((ocr_line("A7", 220, 250, 25),
                      ocr_line("B5", 500, 250, 25),
                      ocr_line("ORCHID WING", 220, 290, 25),
                      ocr_line("DETAIL", 800, 600, 25)))

        doc = fitz.open()
        page = doc.new_page()
        with patch("core.detect._lines", return_value=lines):
            tags = detect_unit_types(page, 1)
        doc.close()

        labels = [tag for tag in tags if tag["unit"] == "ORCHID WING"]
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0]["source"], "OCR")
        self.assertNotIn("DETAIL", {tag["unit"] for tag in tags})


if __name__ == "__main__":
    unittest.main()
