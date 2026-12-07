import unittest
from pathlib import Path

import pymupdf as fitz

from core.export import MARKUP_AUTHOR, UNIT_SUBJECT, build_pdf
from core.unitlabels import (_associated_sequence_number, _scale_belongs_to_title,
                             detect_unit_labels, suggest_unit_label_pages)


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

    def test_title_scale_pair_uses_horizontal_span_and_rejects_title_block_field(self):
        doc, page = self.page()
        page.insert_text((100, 100), "UNIT D2 TYPICAL PLAN", fontsize=12)
        # The scale is centered under the title, rather than sharing its left edge.
        page.insert_text((160, 118), '1/4" = 1\'-0"', fontsize=8)
        page.insert_text((450, 300), "Scale:", fontsize=12)
        page.insert_text((455, 318), '1/4" = 1\'-0"', fontsize=8)
        labels = detect_unit_labels(page, 1)
        self.assertEqual([item["unit"] for item in labels], ["D2 TYPICAL PLAN"])
        doc.close()

    def test_title_scale_association_transforms_both_boxes_for_page_rotation(self):
        doc, page = self.page()
        page.set_rotation(90)
        title = {"bbox": fitz.Rect(200, 100, 220, 260)}
        scale_below_title = {"bbox": fitz.Rect(225, 230, 237, 255)}
        unrelated_nearby_scale = {"bbox": fitz.Rect(290, 330, 302, 355)}

        self.assertTrue(_scale_belongs_to_title(title, scale_below_title, page))
        self.assertFalse(_scale_belongs_to_title(title, unrelated_nearby_scale, page))
        doc.close()

    def test_associates_adjacent_sequence_with_named_plan(self):
        title = {"text": "UNIT M2.1B", "bbox": fitz.Rect(67, 57, 126, 69), "font_size": 14}
        sequence = {"text": "1", "bbox": fitz.Rect(50, 63, 57, 75), "font_size": 14}
        self.assertEqual(_associated_sequence_number(title, [sequence, title]), "1")

    def test_keeps_independent_numeric_title_and_separate_same_name_plans(self):
        doc, page = self.page()
        self.add_scaled_title(page, "1", y=80)
        self.add_scaled_title(page, "UNIT A7", y=170)
        self.add_scaled_title(page, "UNIT A7", y=270)
        labels = detect_unit_labels(page, 1)
        self.assertEqual([item["unit"] for item in labels], ["1", "A7", "A7"])
        doc.close()

    def test_main_street_unit_plan_pages_have_one_record_per_named_plan(self):
        pdf = Path(r"C:\Users\91739\Downloads\Nitin_150 Main Street_tagged new.pdf")
        if not pdf.exists():
            self.skipTest("Main Street drawing shown in the Unit Plan screenshot is unavailable")
        with fitz.open(pdf) as document:
            expected = {
                24: {"MI0.1", "MI0.2", "MI1.2A", "MI1.1A", "MI1.3", "MI1.3A"},
                25: {"MI2.2A", "MI2.2", "MI2.1B", "MI2.3", "MI2.3A"},
                26: {"MA0.1", "MA1.1", "MA1.2", "MA2.1B", "MA2.2", "MA2.3", "MA2.4"},
                27: {"MA2.5", "MA2.6", "MA2.7", "MA2.8"},
                28: {"MA1.1A - GRP 2"},
            }
            for page_number, names in expected.items():
                labels = detect_unit_labels(document[page_number - 1], page_number)
                self.assertEqual({label["unit"] for label in labels}, names)
                self.assertEqual(len(labels), len(names))
            page_25 = {label["unit"]: label for label in detect_unit_labels(document[24], 25)}
            self.assertEqual(page_25["MI2.1B"]["sequence_number"], "1")
            self.assertEqual(page_25["MI2.2"]["sequence_number"], "2")

    def test_balfour_vector_scale_sheets_detect_all_titles_and_marker_positions(self):
        pdf = Path(r"C:\Users\91739\Downloads\Balfour Lofts Arlington_New.pdf")
        if not pdf.exists():
            self.skipTest("Balfour drawing is unavailable")
        expected = {
            12: {"S1", "A1", "A2", "A3a", "A3b", "A3c", "A1b"},
            13: {"A3d", "A3e", "A4a", "A5", "A4b"},
            14: {"A6a", "A6b"},
            15: {"B1", "B2", "B3", "B4"},
        }
        with fitz.open(pdf) as source:
            records = []
            for page_number, names in expected.items():
                labels = detect_unit_labels(source[page_number - 1], page_number)
                self.assertEqual({label["unit"] for label in labels}, names)
                self.assertEqual(len(labels), len(names))
                self.assertTrue(all(label["scale_confirmed"] for label in labels))
                self.assertTrue(all(label["source"] == "PDF text" for label in labels))
                records.extend(labels)

            self.assertEqual(len(records), 18)
            output = fitz.open(stream=build_pdf(pdf.read_bytes(), [], records), filetype="pdf")
            try:
                for page_number in expected:
                    page = output[page_number - 1]
                    markers = [annot for annot in (page.annots() or [])
                               if annot.info.get("title") == MARKUP_AUTHOR
                               and annot.info.get("subject") == UNIT_SUBJECT
                               and annot.type[0] == 4]
                    page_records = [item for item in records if item["page"] == page_number]
                    self.assertEqual(len(markers), len(page_records))
                    expected_centers = sorted(
                        (item["x"] + item["w"] / 2, item["y"] + item["h"] / 2)
                        for item in page_records
                    )
                    actual_centers = sorted(
                        ((annot.rect.x0 + annot.rect.x1) / 2,
                         (annot.rect.y0 + annot.rect.y1) / 2)
                        for annot in markers
                    )
                    for actual, expected_center in zip(actual_centers, expected_centers):
                        self.assertAlmostEqual(actual[0], expected_center[0], delta=1.0)
                        self.assertAlmostEqual(actual[1], expected_center[1], delta=1.0)
            finally:
                output.close()

    def test_whistler_page_20_unit_plan_titles_and_page_suggestion(self):
        pdf = Path(r"C:\Users\91739\Downloads\Nitin_7.15.26 Whistler Sports Legacies.pdf")
        if not pdf.exists():
            self.skipTest("Whistler drawing is unavailable")
        import pymupdf as fitz
        with fitz.open(pdf) as document:
            labels = detect_unit_labels(document[19], 20)
            self.assertEqual(
                {item["unit"] for item in labels},
                {"A TYPICAL PLAN", "B1/B2 TYPICAL PLAN", "C1/C2 TYPICAL PLAN",
                 "D1 TYPICAL PLAN", "D2 TYPICAL PLAN", "E TYPICAL PLAN"},
            )
            self.assertNotIn("Scale", {item["unit"] for item in labels})
            self.assertEqual(suggest_unit_label_pages(document), {20: 6})

    def test_wayfinder_unit_plan_sheets_keep_each_complete_title(self):
        pdf = Path(
            r"C:\Users\91739\Desktop\UNITS FILES 2\9.15.26 Wayfinder Canopy 1ST STreet"
            r"\Plans_Specs\Wayfinder Canopy 1ST Steet.pdf"
        )
        if not pdf.exists():
            self.skipTest("Wayfinder drawing is unavailable")
        with fitz.open(pdf) as document:
            expected = {page: 1 for page in range(53, 68)}
            self.assertEqual(suggest_unit_label_pages(document), expected)
            for page_number in expected:
                labels = detect_unit_labels(document[page_number - 1], page_number)
                self.assertEqual(len(labels), 1)
                self.assertEqual(labels[0]["unit"],
                                 labels[0]["matched_text"].removeprefix("Mechanical - Unit "))

    def test_town_lake_rotated_unit_plan_sheets_detect_each_printed_title_once(self):
        pdf = Path(r"C:\Users\91739\Downloads\Nitin_9.23.26 Town Lake Austin (2).pdf")
        if not pdf.exists():
            self.skipTest("Town Lake drawing is unavailable")
        expected = {
            68: "S1", 69: "S2", 70: "S3 ANSI A", 71: "S3", 72: "S5",
            73: "A1", 74: "A2", 75: "A3", 76: "A4", 77: "A5 ANSI A",
            78: "A5", 79: "A6", 80: "A7", 81: "A8", 82: "A9",
            83: "A10", 84: "A11", 85: "A12", 86: "A13", 87: "B1",
            88: "B2", 89: "B3", 90: "B4", 91: "BX ANSI A", 92: "BX",
            93: "B5", 94: "B6", 95: "B7", 96: "C1 ANSI A", 97: "C1",
        }
        with fitz.open(pdf) as document:
            self.assertEqual(suggest_unit_label_pages(document),
                             {page: 1 for page in expected})
            for page_number, expected_name in expected.items():
                with self.subTest(page=page_number, label=expected_name):
                    page = document[page_number - 1]
                    labels = detect_unit_labels(page, page_number)
                    self.assertEqual(len(labels), 1)
                    self.assertEqual(labels[0]["unit"], expected_name)
                    self.assertTrue(labels[0]["scale_confirmed"])
                    self.assertEqual(labels[0]["source"], "PDF text")
                    # Detection returns unrotated PDF coordinates for the viewer's
                    # existing rotation transform to consume; only association uses
                    # the displayed-page frame.
                    title_boxes = page.search_for(labels[0]["matched_text"])
                    self.assertTrue(any(
                        abs(labels[0]["x"] - box.x0) < 1.0
                        and abs(labels[0]["y"] - box.y0) < 1.0
                        for box in title_boxes
                    ))


if __name__ == "__main__":
    unittest.main()
