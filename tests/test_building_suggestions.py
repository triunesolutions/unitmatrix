import unittest

import pymupdf as fitz

from core.building_suggestions import (selected_suggestion_names,
                                       suggest_building_names)
from core.shared_buildings import (apply_bulk_building_names,
                                   build_shared_summary)
from core.summary import group_id


def synthetic_document(page_lines):
    document = fitz.open()
    for lines in page_lines:
        page = document.new_page(width=612, height=792)
        for index, (text, size) in enumerate(lines):
            page.insert_text((72, 90 + index * 32), text, fontsize=size)
    return document


class BuildingSuggestionTests(unittest.TestCase):
    def test_extracts_explicit_floor_and_building_identifiers_from_pdf_text(self):
        with synthetic_document([[
                ("LEVEL 7 FLOOR PLAN", 20), ("TOWER NORTH", 14), ("A101", 18)
        ]]) as document:
            suggestions = suggest_building_names(document)
        by_name = {item["name"]: item for item in suggestions}
        self.assertIn("LEVEL 7", by_name)
        self.assertIn("TOWER NORTH", by_name)
        self.assertEqual(by_name["LEVEL 7"]["kind"], "direct")
        self.assertIn("Page 1 · Sheet A101", by_name["LEVEL 7"]["source_refs"])

    def test_aggregates_direct_names_across_pages_and_removes_duplicates(self):
        with synthetic_document([
                [("TOWER A", 18), ("A101", 16)],
                [("TOWER A", 18), ("A102", 16)],
                [("TOWER B", 18), ("A103", 16)],
        ]) as document:
            suggestions = suggest_building_names(document)
        towers = [item for item in suggestions if item["name"].startswith("TOWER")]
        by_name = {item["name"]: item for item in towers}
        self.assertEqual(set(by_name), {"TOWER A", "TOWER B"})
        self.assertEqual(by_name["TOWER A"]["source_pages"], [1, 2])
        self.assertIn("repeated on 2 pages", by_name["TOWER A"]["evidence"])

    def test_ignores_unrelated_numbers_and_unanchored_level_references(self):
        with synthetic_document([[
                ("APARTMENT 204", 18), ("GRID 5", 16),
                ("SEE LEVEL 16", 20), ("BUILDING SCHEDULE", 14)
        ]]) as document:
            suggestions = suggest_building_names(document)
        self.assertEqual(suggestions, [])

    def test_sequence_gap_is_distinguished_from_direct_text_detection(self):
        lines = [[(f"LEVEL {level} FLOOR PLAN", 20)]
                 for level in (7, 8, 10, 11)]
        with synthetic_document(lines) as document:
            suggestions = suggest_building_names(document)
        by_name = {item["name"]: item for item in suggestions}
        self.assertEqual(by_name["LEVEL 9"]["kind"], "inferred")
        self.assertIn("not directly found in text", by_name["LEVEL 9"]["evidence"])
        self.assertTrue(all(by_name[f"LEVEL {level}"]["kind"] == "direct"
                            for level in (7, 8, 10, 11)))

    def test_ambiguous_or_sparse_sequences_do_not_generate_gaps(self):
        lines = [[(f"LEVEL {level} FLOOR PLAN", 20)] for level in (2, 4, 6)]
        with synthetic_document(lines) as document:
            suggestions = suggest_building_names(document)
        self.assertFalse(any(item["kind"] == "inferred" for item in suggestions))

    def test_user_selection_and_unselection_only_returns_chosen_suggestions(self):
        suggestions = [{"name": "LEVEL 7", "kind": "direct"},
                       {"name": "LEVEL 8", "kind": "direct"},
                       {"name": "LEVEL 9", "kind": "inferred"}]
        self.assertEqual(selected_suggestion_names(suggestions, ["level 8", "LEVEL 9"]),
                         ["LEVEL 8", "LEVEL 9"])
        self.assertEqual(selected_suggestion_names(suggestions, []), [])

    def test_selected_suggestions_support_add_replace_and_existing_multiplier(self):
        suggestions = [{"name": "LEVEL 7", "kind": "direct"},
                       {"name": "LEVEL 8", "kind": "direct"}]
        chosen = selected_suggestion_names(suggestions, ["LEVEL 7", "LEVEL 8"])
        existing = {"1": ["Existing"], "2": ["Other page"]}
        added = apply_bulk_building_names(existing, 1, chosen, "add")
        replaced = apply_bulk_building_names(existing, 1, chosen, "replace")
        self.assertEqual(added["1"], ["Existing", "LEVEL 7", "LEVEL 8"])
        self.assertEqual(replaced, {"1": ["LEVEL 7", "LEVEL 8"],
                                    "2": ["Other page"]})
        self.assertEqual(existing["1"], ["Existing"])

        records = [
            {"tag_id": f"physical-{index}", "page": 1, "unit": "A1",
             "original_unit": "A1", "x": index * 10, "y": 0, "w": 8, "h": 8}
            for index in range(3)]
        rows = build_shared_summary(records, {}, added)
        self.assertEqual(rows[0]["Detected Qty"], 3)
        self.assertEqual(rows[0]["Calculated Qty"], 9)
        self.assertEqual(len(records), 3)

    def test_saving_direct_and_inferred_suggestions_does_not_duplicate_physical_tags(self):
        suggestions = [{"name": "LEVEL 9", "kind": "inferred"}]
        selected = selected_suggestion_names(suggestions, ["LEVEL 9"])
        records = [{"tag_id": "one-tag", "page": 1, "unit": "C1",
                    "original_unit": "C1", "x": 1, "y": 2, "w": 8, "h": 8}]
        configuration = apply_bulk_building_names({}, 1, selected, "replace")
        summary = build_shared_summary(records, {}, configuration)
        self.assertEqual(summary[0]["Calculated Qty"], 1)
        self.assertEqual(len(records), 1)
        self.assertEqual(group_id(records[0], "floor"), "floor:name:C1")


if __name__ == "__main__":
    unittest.main()
