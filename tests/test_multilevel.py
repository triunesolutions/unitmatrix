import io
import unittest
from unittest.mock import patch

import pymupdf as fitz
from openpyxl import load_workbook

from core.export import build_pdf, build_xlsx
from core.multilevel import (apply_quantities, detect_page_range, parse_level_range,
                             range_review_reason, validate_multiplier_approval)


def tag(tag_id, page, label="A1"):
    return {"tag_id": tag_id, "page": page, "unit": label, "original_unit": label,
            "x": 10, "y": 10, "w": 10, "h": 8, "source": "PDF text"}


class MultilevelTests(unittest.TestCase):
    def test_inclusive_range_and_invalid_or_ambiguous(self):
        parsed = parse_level_range("LEVEL 7-14 - PARTIAL MECHANICAL PLAN - AREA A")
        self.assertEqual((parsed["start_level"], parsed["end_level"], parsed["multiplier"]), (7, 14, 8))
        self.assertEqual(parse_level_range("LEVEL 0-14")["status"], "invalid")
        self.assertEqual(parse_level_range("LEVEL 2-4 / LEVEL 6-8")["status"], "ambiguous")
        self.assertEqual(parse_level_range("SHEET M7-14")["status"], "unavailable")

    def test_pdf_text_and_ocr_candidates(self):
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((30, 30), "LEVEL 7-14 - PARTIAL MECHANICAL PLAN")
        result = detect_page_range(page)
        self.assertEqual(result["multiplier"], 8)
        with patch("core.multilevel._lines", return_value=[
                {"text": "LEVEL 7-14 PLAN", "source": "OCR"}]) as lines:
            ocr = detect_page_range(page)
        self.assertEqual(ocr["source"], "OCR")
        lines.assert_called_once()

    def test_page_and_selected_tag_factors_and_repeated_labels(self):
        records = [tag("a", 1), tag("b", 1), tag("c", 2)]
        ranges = {
            1: {"approved": True, "multiplier": 8, "matched_text": "LEVEL 7-14"},
            2: {"approved": False, "multiplier": 1,
                "tag_multipliers": {"c": {"approved": True, "multiplier": 3,
                                          "manual": True, "reason": "Mixed scope"}}},
        }
        audit, summary = apply_quantities(records, ranges)
        self.assertEqual(summary, [("A1", 19)])
        self.assertEqual([row["Calculated Qty"] for row in audit], [8, 8, 3])
        self.assertEqual(records[0].get("quantity"), None)
        self.assertEqual(audit[2]["Override Reason"], "Mixed scope")

    def test_requires_confirmation_and_preserves_corrected_quantity(self):
        records = [tag("a", 1)]
        pending = {1: {"approved": False, "multiplier": 8, "status": "review"}}
        audit, summary = apply_quantities(records, pending)
        self.assertEqual(summary, [("A1", 1)])
        corrected = {"floor:name:a1": 5}
        _, corrected_summary = apply_quantities(records, {1: {
            "approved": True, "multiplier": 8}}, corrected)
        self.assertEqual(corrected_summary, [("A1", 5)])

    def test_confirmed_manual_page_multiplier_is_audited(self):
        audit, summary = apply_quantities([tag("manual", 3)], {3: {
            "approved": True, "multiplier": 5, "manual": True,
            "reason": "Field instruction", "double_count_confirmed": True,
            "matched_text": ""}})
        self.assertEqual(summary, [("A1", 5)])
        self.assertEqual(audit[0]["Multiplier"], 5)
        self.assertTrue(audit[0]["Override"])
        self.assertEqual(audit[0]["Override Reason"], "Field instruction")

    def test_double_count_cue_requires_confirmation_in_ui_model(self):
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((30, 30), "LEVEL 7-14 COMBINED QUANTITY")
        result = detect_page_range(page)
        self.assertTrue(result["double_count_warning"])
        self.assertEqual(result["status"], "review")
        self.assertFalse(result["approved"])

    def test_review_card_approval_requires_valid_factor_answer_and_confirmation(self):
        self.assertEqual(validate_multiplier_approval(8, None, True)["status"], "Pending Review")
        self.assertEqual(validate_multiplier_approval(8, True, True)["status"], "Not Applied")
        self.assertEqual(validate_multiplier_approval(8, False, False)["status"], "Pending Review")
        self.assertEqual(validate_multiplier_approval(0, False, True)["status"], "Pending Review")
        self.assertTrue(validate_multiplier_approval(8, False, True)["approved"])

    def test_ambiguous_range_has_user_facing_reason_and_full_title(self):
        reason = range_review_reason({"status": "ambiguous"})
        self.assertIn("More than one level range", reason)
        doc = fitz.open()
        page = doc.new_page()
        full_title = "LEVEL 7-14 - PARTIAL MECHANICAL PLAN - AREA A - NORTH WING EXTENSION"
        page.insert_text((30, 30), full_title)
        self.assertEqual(detect_page_range(page)["title_text"], full_title)

    def test_ui_uses_review_cards_and_approval_controls(self):
        from pathlib import Path
        source = (Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn('st.container(border=True)', source)
        self.assertIn('"Approve Multiplier"', source)
        self.assertIn('Is this drawing quantity already combined across all levels?', source)
        self.assertIn('Pending Review', source)

    def test_excel_audit_adds_sheet_and_pdf_report_keeps_actual_markups(self):
        record = tag("a", 1)
        audit, _ = apply_quantities([record], {1: {"approved": True, "multiplier": 8}})
        data = build_xlsx([record], multilevel_audit=audit)
        workbook = load_workbook(io.BytesIO(data), data_only=True)
        self.assertEqual(workbook.sheetnames[:4], ["Unit Tags", "Floor Tags",
                                                    "Floor Tags by Level & Sheet", "Merged"])
        self.assertIn("Multilevel Audit", workbook.sheetnames)
        self.assertEqual(workbook["Multilevel Audit"]["F2"].value, 8)
        doc = fitz.open()
        doc.new_page(width=200, height=200)
        output = fitz.open(stream=build_pdf(doc.tobytes(), [record],
                                             expanded_summary=[("A1", 8)]), filetype="pdf")
        annotations = list(output[0].annots() or [])
        self.assertEqual(len(annotations), 2)  # one visual marker and one name caption
        subjects = [annotation.info.get("subject") for annotation in annotations]
        self.assertEqual(subjects.count("FLOOR UNIT"), 1)
        self.assertEqual(subjects.count("UNIT NAME"), 1)
        self.assertIn("Expanded Quantity Report", output[-1].get_text())


if __name__ == "__main__":
    unittest.main()
