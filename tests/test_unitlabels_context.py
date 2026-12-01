import unittest

import pymupdf as fitz

from core.unitlabels import detect_unit_labels


class ContextUnitLabelTests(unittest.TestCase):
    def page(self):
        doc = fitz.open()
        return doc, doc.new_page(width=600, height=400)

    def add_scaled_title(self, page, title, y=80, size=14):
        page.insert_text((50, y), title, fontsize=size)
        page.insert_text((50, y + 18), '1/4" = 1\'-0"', fontsize=10)

    def test_accepts_legacy_and_custom_unit_names(self):
        doc, page = self.page()
        cases = [
            ("UNIT A1", "A1"), ("UNIT M01.1", "M01.1"),
            ("Mechanical - Unit B4", "B4"), ("Electrical - Unit M03", "M03"),
            ("Custom Tower 7X", "Custom Tower 7X"),
        ]
        for i, (title, _) in enumerate(cases):
            self.add_scaled_title(page, title, 50 + i * 55)
        labels = detect_unit_labels(page, 1)
        self.assertEqual([item["unit"] for item in labels], [name for _, name in cases])
        self.assertTrue(all(item["scale_confirmed"] for item in labels))
        doc.close()

    def test_joins_split_title_blocks(self):
        doc, page = self.page()
        page.insert_text((50, 80), "Mechanical -", fontsize=14)
        page.insert_text((145, 80), "Unit M01.2", fontsize=14)
        page.insert_text((50, 98), '1/4" = 1\'-0"', fontsize=10)
        labels = detect_unit_labels(page, 1)
        self.assertEqual([item["unit"] for item in labels], ["M01.2"])
        self.assertIn("Mechanical - Unit M01.2", labels[0]["source_text"])
        doc.close()

    def test_rejects_equipment_tags_and_unscaled_annotations(self):
        doc, page = self.page()
        page.insert_text((50, 80), "UNIT PUMP-4", fontsize=10)
        page.insert_text((50, 120), "EQUIPMENT TAG A1", fontsize=10)
        page.insert_text((50, 138), "SEE DETAIL 4", fontsize=10)
        labels = detect_unit_labels(page, 1)
        self.assertEqual(labels, [])
        doc.close()

    def test_unprefixed_custom_name_uses_scale_and_prominence(self):
        doc, page = self.page()
        page.insert_text((50, 80), "Orchid-7X", fontsize=16)
        page.insert_text((50, 98), '1/4" = 1\'-0"', fontsize=10)
        page.insert_text((350, 180), "EQUIPMENT 7X", fontsize=8)
        labels = detect_unit_labels(page, 1)
        self.assertEqual([item["unit"] for item in labels], ["Orchid-7X"])
        doc.close()


if __name__ == "__main__":
    unittest.main()
