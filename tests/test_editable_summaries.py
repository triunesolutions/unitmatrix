import io
import unittest
from pathlib import Path

import pymupdf as fitz
from openpyxl import load_workbook

from core.export import build_pdf, build_xlsx, summarise
from core.detect import (_join_stacked_unit_labels, _lines, detect_unit_types,
                         display_unit_type)
from core.match import matching_totals, merged_rows, parents
from core.summary import (build_summary, group_id, natural_key, summary_pairs,
                          summary_totals)
from core.tagrename import propagate_rename
from core.tagdelete import (archive_record_delete, delete_floor_tag,
                            restore_record_delete, undo_floor_tag_delete)
from core.unitlabels import detect_unit_labels


def record(name, page, x, *, original=None, unit_no="", category="floor"):
    return {
        "page": page, "unit": name,
        "original_unit": name if original is None else original,
        "unit_no": unit_no, "matched_text": name, "source": "pdf",
        "x": x, "y": 10, "w": 20, "h": 8, "floor_level": f"LEVEL {page}",
    }


class EditableSummaryTests(unittest.TestCase):
    def test_global_rename_keeps_group_and_category_isolated(self):
        floor = [record("A2", 1, 10), record("A2", 1, 50), record("A2", 2, 20)]
        units = [record("A2", 3, 10, category="unit")]
        propagate_rename(floor, floor[0], "A2.1")
        self.assertEqual([r["unit"] for r in floor], ["A2.1"] * 3)
        self.assertEqual(units[0]["unit"], "A2")
        propagate_rename(floor, floor[1], "A2.2")
        self.assertEqual([r["unit"] for r in floor], ["A2.2"] * 3)
        self.assertEqual([r["original_unit"] for r in floor], ["A2"] * 3)
        self.assertEqual(build_summary(floor, {}, "floor")[0]["Name"], "A2.2")
        self.assertEqual(build_summary(units, {}, "unit")[0]["Name"], "A2")

    def test_summary_corrections_are_separate_and_group_ids_stable(self):
        records = [record("A2", 1, 10), record("A2", 2, 10), record("A10", 2, 50)]
        before = [dict(r) for r in records]
        rows = build_summary(records, {}, "floor")
        row = next(r for r in rows if r["Name"] == "A2")
        corrected = build_summary(records, {row["Group ID"]: 1}, "floor")
        changed = next(r for r in corrected if r["Name"] == "A2")
        self.assertEqual((changed["Detected Qty"], changed["Corrected Qty"]), (2, 1))
        self.assertEqual(group_id(records[0], "floor"), row["Group ID"])
        self.assertNotEqual(group_id(records[0], "floor"), group_id(records[0], "unit"))
        self.assertEqual(records, before)
        self.assertEqual([r["Name"] for r in rows], ["A2", "A10"])

    def test_floor_and_unit_summary_rows_use_the_canonical_name_key(self):
        floor_rows = build_summary([record("MA2", 1, 10)], {}, "floor")
        unit_rows = build_summary([record("UNIT10", 2, 20)], {}, "unit")

        # These are the exact row structures consumed after editable_summary returns.
        floor_names = [row["Name"] for row in floor_rows]
        unit_names = [row["Name"] for row in unit_rows]
        self.assertEqual(floor_names, ["MA2"])
        self.assertEqual(unit_names, ["UNIT10"])
        for row in floor_rows + unit_rows:
            self.assertIn("Detected Qty", row)
            self.assertIn("Corrected Qty", row)

    def test_three_independent_grand_totals(self):
        floor_rows = [
            {"Detected Qty": 5, "Corrected Qty": 3},
            {"Detected Qty": 2, "Corrected Qty": 4},
        ]
        unit_rows = [
            {"Detected Qty": 4, "Corrected Qty": 1},
        ]
        self.assertEqual(summary_totals(floor_rows), {"detected": 7, "corrected": 7})
        self.assertEqual(summary_totals(unit_rows), {"detected": 4, "corrected": 1})
        matching = matching_totals(merged_rows(
            [("A2", 3), ("A10", 4)], {"UNIT A": ["A2", "A10"]}, []))
        self.assertEqual(matching, {"qty": 7, "merged": 7})

    def test_summary_sections_follow_their_scan_sections_once(self):
        source = (Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8")
        floor_scan = source.index('st.success(f"**{len(tags)} units** found')
        floor_review = source.index('st.subheader("3. Check every tag")')
        floor_review_call = source.index("    walkthrough()", floor_review)
        unit_scan = source.index('st.success(f"**{len(units)} unit labels**')
        unit_review = source.index('walkthrough(store="units"')
        matching = source.index('st.subheader("7. Put each floor tag under its unit plan")')
        walkthrough_start = source.index("def walkthrough(")
        workflow = source[walkthrough_start:source.index("\nst.session_state.setdefault(\"active_workflow\"", walkthrough_start)]
        summary_tabs = workflow.index(
            '["Floor Tag List", "Floor Unit Summary", "Shared Buildings"]')
        floor_summary = workflow.index('editable_summary(\n                    tags, "floor"')
        unit_summary = workflow.index('editable_summary(\n                    tags, "unit"')
        self.assertLess(floor_scan, floor_review)
        self.assertLess(floor_review, floor_review_call)
        self.assertLess(workflow.index("page_viewer("), summary_tabs)
        self.assertLess(summary_tabs, floor_summary)
        self.assertLess(unit_scan, unit_review)
        self.assertLess(unit_review, matching)
        self.assertLess(floor_summary, unit_summary)
        self.assertLess(unit_summary, matching)
        self.assertNotIn('st.subheader("2. Floor Tag Summary")', source)
        self.assertNotIn("Open the Floor Unit Summary tab in Section 3", source)
        self.assertEqual(source.count('st.subheader("6. Unit Plan Summary")'), 1)
        self.assertEqual(source.count("show_summary_total(floor_summary_rows"), 1)
        self.assertEqual(source.count("show_summary_total(unit_summary_rows"), 1)

    def test_display_summary_keeps_case_distinct_source_names_separate(self):
        records = [record("A2", 1, 10), record("a2", 2, 20)]
        rows = build_summary(records, {}, "floor")
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["Name"] for row in rows}, {"A2", "a2"})

    def test_corrected_floor_quantity_flows_through_matching_and_merge(self):
        records = [record("MA1", 1, 10) for _ in range(5)]
        rows = build_summary(records, {}, "floor")
        pairs = summary_pairs([{**rows[0], "Corrected Qty": 3}])
        cards, pool = parents(pairs, ["MA1"])
        assigned = {c["unit"]: [kid["tag"] for kid in c["kids"]] for c in cards}
        table = merged_rows(pairs, assigned, [])
        self.assertEqual(table[0]["qty"], 3)
        self.assertEqual(table[0]["merged"], 3)
        self.assertEqual(len(records), 5)

    def test_manual_assignment_survives_quantity_change(self):
        old = [("A2", 4), ("A10", 2)]
        new = [("A2", 3), ("A10", 2)]
        assigned = {"UNIT A": ["A2"], "UNIT B": ["A10"]}
        manual = ["A10"]
        table = merged_rows(new, assigned, manual)
        a10 = next(row for row in table if row["tag"] == "A10")
        self.assertEqual(a10["unit"], "UNIT B")
        self.assertTrue(a10["manual"])
        self.assertEqual(sum(row["qty"] for row in table), 5)
        self.assertEqual(sum(row["merged"] for row in table), 5)
        self.assertEqual(sum(qty for _, qty in old), 6)

    def test_matching_delete_undo_recalculates_quantities_and_exports(self):
        tags = [record("A1", 1, 10), record("A1", 1, 40), record("B2", 2, 70)]
        for index, tag in enumerate(tags):
            tag["tag_id"] = f"tag-{index}"
        tags[1]["source"] = "manual"
        tags[1]["adjusted_x"] = tags[1]["x"] + 4
        deleted_source = dict(tags[1])
        assigned = {"UNIT A": ["A1"], "UNIT B": ["B2"]}
        manual = ["A1"]
        correction_key = group_id(tags[0], "floor")
        corrections = {correction_key: 3}

        active, archive, corrections = delete_floor_tag(
            tags, "tag-1", [], corrections, correction_key=correction_key, decrement=1)
        self.assertEqual([tag["tag_id"] for tag in active], ["tag-0", "tag-2"])
        self.assertEqual(archive[-1]["tag"], deleted_source)
        self.assertEqual(corrections[correction_key], 2)
        summary_rows = build_summary(active, corrections, "floor")
        summary = summary_pairs(summary_rows, preserve_names=True)
        table = merged_rows(summary, assigned, manual)
        self.assertEqual(matching_totals(table), {"qty": 3, "merged": 3})
        a1 = next(row for row in table if row["tag"] == "A1")
        self.assertEqual(a1["qty"], 2)
        self.assertTrue(a1["manual"])
        self.assertEqual(next(row for row in table if row["tag"] == "B2")["unit"], "UNIT B")

        workbook = load_workbook(io.BytesIO(build_xlsx(
            active, merged=table, floor_summary=summary)), data_only=True)
        self.assertEqual(workbook["Floor Tags"]["B2"].value, 2)
        source = fitz.open()
        source_page = source.new_page(width=200, height=200)
        source_page.insert_text((20, 30), "Original floor plan text")
        source.new_page(width=200, height=200)
        tagged = fitz.open(stream=build_pdf(source.tobytes(), active), filetype="pdf")
        self.assertEqual(sum(sum(annot.type[1] == "Square" for annot in page.annots())
                             for page in tagged), 2)
        self.assertIn("Original floor plan text", tagged[0].get_text())

        restored, archive, corrections = undo_floor_tag_delete(active, archive, corrections)
        self.assertEqual({tag["tag_id"] for tag in restored}, {"tag-0", "tag-1", "tag-2"})
        self.assertEqual(archive, [])
        self.assertEqual(corrections[correction_key], 3)
        self.assertEqual(next(tag for tag in restored if tag["tag_id"] == "tag-1")["adjusted_x"],
                         deleted_source["adjusted_x"])
        restored_pdf = fitz.open(stream=build_pdf(source.tobytes(), restored),
                                 filetype="pdf")
        self.assertEqual(sum(sum(annot.type[1] == "Square" for annot in page.annots())
                             for page in restored_pdf), 3)
        self.assertIn("Original floor plan text", restored_pdf[0].get_text())

    def test_matching_delete_undo_removes_new_override_if_none_existed(self):
        tag = record("A1", 1, 10)
        tag["tag_id"] = "only"
        correction_key = group_id(tag, "floor")
        active, archive, corrections = delete_floor_tag(
            [tag], "only", [], {}, correction_key=correction_key, decrement=1)
        self.assertEqual(active, [])
        self.assertEqual(corrections, {})
        restored, archive, corrections = undo_floor_tag_delete(active, archive, corrections)
        self.assertEqual(restored, [tag])
        self.assertEqual(corrections, {})

    def test_unit_plan_delete_undo_restores_plan_assignment_and_all_exports(self):
        units = [record("a3b", 1, 20, category="unit"),
                 record("S1", 2, 80, category="unit")]
        for index, unit in enumerate(units):
            unit["tag_id"] = f"unit-{index}"
            unit["adjusted_x"] = unit["x"] + 3
        assignment = {"a3b": ["A3b", "MA2"], "S1": ["S1"]}
        match_state = {"assigned": assignment, "manual": ["MA2"],
                       "unassigned": []}
        correction_key = group_id(units[0], "unit")
        active, archive, corrections, _ = archive_record_delete(
            units, "unit-0", [], {correction_key: 2}, category="unit",
            correction_key=correction_key, decrement=1, matching_state=match_state)
        self.assertEqual([unit["tag_id"] for unit in active], ["unit-1"])
        self.assertEqual(corrections[correction_key], 1)
        self.assertEqual(active[0]["adjusted_x"], units[1]["adjusted_x"])

        # The deleted plan and its markup are absent from active outputs.
        unit_summary = summary_pairs(build_summary(active, corrections, "unit"),
                                     preserve_names=True)
        self.assertEqual(unit_summary, [("S1", 1)])
        workbook = load_workbook(io.BytesIO(build_xlsx([], active,
                                                        unit_summary=unit_summary)),
                                 data_only=True)
        self.assertEqual(workbook["Unit Tags"]["A2"].value, "S1")
        pdf = fitz.open()
        pdf.new_page(width=200, height=200)
        pdf.new_page(width=200, height=200)
        marked = fitz.open(stream=build_pdf(pdf.tobytes(), [], active), filetype="pdf")
        self.assertEqual(sum(sum(annot.type[1] == "Square" for annot in page.annots())
                             for page in marked), 1)

        restored, archive, corrections, previous_match = restore_record_delete(
            active, archive, corrections)
        self.assertEqual([unit["tag_id"] for unit in restored], ["unit-1", "unit-0"])
        self.assertEqual(restored[-1]["adjusted_x"], units[0]["adjusted_x"])
        self.assertEqual(corrections[correction_key], 2)
        self.assertEqual(previous_match["assigned"]["a3b"], ["A3b", "MA2"])
        self.assertEqual(archive, [])
        summary_after_undo = summary_pairs(build_summary(restored, corrections, "unit"),
                                           preserve_names=True)
        self.assertEqual({name for name, _ in summary_after_undo}, {"a3b", "S1"})
        restored_pdf = fitz.open(stream=build_pdf(pdf.tobytes(), [], restored),
                                 filetype="pdf")
        self.assertEqual(sum(sum(annot.type[1] == "Square" for annot in page.annots())
                             for page in restored_pdf), 2)

    def test_summary_delete_controls_and_pdf_regeneration_are_wired(self):
        source = (Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn('with st.expander(f"Delete one detected {name_column}")', source)
        self.assertIn("def regenerate_tagged_pdf()", source)
        self.assertIn("regenerate_tagged_pdf()", source)
        self.assertIn("st.session_state.deleted_records = archive", source)
        self.assertIn("undo_latest_record_delete()", source)
        self.assertIn("st.session_state.get(\"record_revision\", 0)", source)
        self.assertIn('store = "units" if category == "unit" else "tags"', source)
        self.assertIn('"category": category', source)

    def test_tag_table_uses_unique_ids_for_selection_rename_and_delete(self):
        root = Path(__file__).parents[1]
        source = (root / "app.py").read_text(encoding="utf-8")
        table = (root / "components" / "tag_table" / "index.html").read_text(
            encoding="utf-8")
        viewer = (root / "components" / "page_viewer" / "index.html").read_text(
            encoding="utf-8")
        self.assertIn('String(row.id)', table)
        self.assertIn('send("select",row)', table)
        self.assertIn('send("rename",row', table)
        self.assertIn('send("cancel_rename",row)', table)
        self.assertNotIn('send("delete",row)', table)
        self.assertIn('a.editing', table)
        self.assertIn('textContent="Save"', table)
        self.assertIn('textContent="Cancel"', table)
        self.assertIn('scrollIntoView({block:"nearest"})', table)
        self.assertIn('action_cols[2].button("Delete"', source)
        self.assertIn('action_cols[3].button("Undo"', source)
        self.assertIn("interactive_actions", viewer)
        self.assertIn("emit({type:'delete',id:String(marker.id)", viewer)
        self.assertIn("type:'rename',id:String(marker.id)", viewer)

    def test_grand_totals_update_for_corrected_qty_and_manual_assignment(self):
        summary = [("A2", 3), ("A10", 2)]
        before = merged_rows(summary, {"UNIT A": ["A2", "A10"]}, [])
        after = merged_rows(summary, {"UNIT A": ["A2"], "UNIT B": ["A10"]}, ["A10"])
        self.assertEqual(matching_totals(before), {"qty": 5, "merged": 5})
        self.assertEqual(matching_totals(after), {"qty": 5, "merged": 5})

        corrected = merged_rows([("A2", 1), ("A10", 2)],
                                {"UNIT A": ["A2"], "UNIT B": ["A10"]}, ["A10"])
        self.assertEqual(matching_totals(corrected), {"qty": 3, "merged": 3})

    def test_matcher_html_renders_one_visible_total_outside_scroll_region(self):
        html = (Path(__file__).parents[1] / "components" / "matcher" / "index.html").read_text(
            encoding="utf-8")
        self.assertEqual(html.count('id="grand-total"'), 1)
        self.assertIn('class="total-table" aria-label="Matching totals"', html)
        self.assertLess(html.index("</div>\n<table class=\"total-table\""),
                        html.index('<script>'))
        self.assertIn("max-height: 520px", html)
        self.assertIn('totalBody.textContent = "";', html)
        self.assertIn("totalBody.appendChild(total);", html)
        self.assertIn("groups.reduce((sum, group) => sum + (Number(group.mergeQty) || 0), 0)", html)
        self.assertIn("tr.grand-total td { font-weight: 700;", html)
        self.assertIn("Delete one detected occurrence", html)
        self.assertIn("window.confirm", html)

    def test_excel_corrected_summaries_and_actual_details(self):
        floor = [record("MA1", 1, 10) for _ in range(5)]
        units = [record("UNIT2", 1, 100), record("UNIT2", 2, 100)]
        plans, pool = parents([("MA1", 3)], ["UNIT2"])
        merged = merged_rows([("MA1", 3)], {}, [])
        output = build_xlsx(
            floor, units, merged, {1: "S1", 2: "S2"},
            floor_summary=[("MA1", 3)], unit_summary=[("UNIT2", 1)],
        )
        workbook = load_workbook(__import__("io").BytesIO(output), data_only=True)
        self.assertEqual(workbook["Floor Tags"]["B2"].value, 3)
        self.assertEqual(workbook["Unit Tags"]["B2"].value, 1)
        self.assertEqual(workbook["Merged"]["C2"].value, 3)
        self.assertEqual(workbook["Merged"]["D2"].value, 3)
        detail = workbook["Floor Tags by Level & Sheet"]
        self.assertEqual(sum(detail.cell(r, 5).value or 0 for r in range(2, detail.max_row)), 5)

    def test_pdf_still_marks_every_actual_occurrence(self):
        records = [record("A2", 1, 10) for _ in range(5)]
        document = fitz.open()
        document.new_page(width=200, height=200)
        output = fitz.open(stream=build_pdf(document.tobytes(), records), filetype="pdf")
        output_page = output[0]
        annotations = list(output_page.annots() or [])
        self.assertEqual(sum(annot.type[1] == "Square" for annot in annotations), 5)

    def test_unit_plan_extraction_preserves_printed_case_and_suffix_spacing(self):
        document = fitz.open()
        page = document.new_page(width=300, height=200)
        page.insert_text((40, 50), "UNIT a3b - GrP 2")
        page.insert_text((40, 68), "1/4\" = 1'-0\"")
        labels = detect_unit_labels(page, 1)
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0]["unit"], "a3b - GrP 2")
        self.assertEqual(labels[0]["original_unit"], "a3b - GrP 2")

    def test_unit_plan_names_drop_trailing_plan_descriptors_but_keep_identifier_suffixes(self):
        document = fitz.open()
        page = document.new_page(width=500, height=500)
        examples = [
            ("UNIT A1b - MECHANICAL", "A1b"),
            ("UNIT S1 - PLUMBING", "S1"),
            ("UNIT A3a - ELECTRICAL", "A3a"),
            ("UNIT s2.1A - HVAC", "s2.1A"),
            ("UNIT A3b - GrP 2", "A3b - GrP 2"),
            ("UNIT A4b - TOWER 2", "A4b - TOWER 2"),
        ]
        for index, (title, _expected) in enumerate(examples):
            y = 35 + index * 70
            page.insert_text((40, y), title)
            page.insert_text((40, y + 18), '1/4" = 1\'-0"')

        labels = detect_unit_labels(page, 1)
        self.assertEqual([item["unit"] for item in labels],
                         [expected for _, expected in examples])
        for item, (source, expected) in zip(labels, examples):
            self.assertEqual(item["original_unit"], expected)
            self.assertEqual(item["source_text"], source)

        # Clean identifiers are what summary, matching, Excel and PDF consume.
        summaries = build_summary(labels, {}, "unit")
        pairs = summary_pairs(summaries, preserve_names=True)
        expected_names = {expected for _, expected in examples}
        self.assertEqual({name for name, _ in pairs}, expected_names)
        self.assertEqual(matching_totals(merged_rows(
            [("A1b", 2)], {"A1b": ["A1b"]}, [])), {"qty": 2, "merged": 2})
        workbook = load_workbook(io.BytesIO(build_xlsx([], labels, unit_summary=pairs)),
                                 data_only=True)
        self.assertEqual([workbook["Unit Tags"].cell(row, 1).value
                          for row in range(2, 2 + len(examples))],
                         [name for name, _ in pairs])
        pdf = fitz.open()
        pdf.new_page(width=500, height=500)
        marked = fitz.open(stream=build_pdf(pdf.tobytes(), [], labels), filetype="pdf")
        markup_names = {annot.info["content"] for annot in marked[0].annots()
                        if annot.type[1] == "Square"}
        self.assertEqual(markup_names, expected_names)

    def test_floor_tag_extraction_keeps_original_case_from_unit_type_line(self):
        document = fitz.open()
        page = document.new_page(width=600, height=400)
        for index, line in enumerate(("UNIT TYPE A1c", "UNIT TYPE A3b", "UNIT TYPE A4b",
                                      "UNIT TYPE A2b", "REFERENCE NOTES", "GENERAL NOTES")):
            page.insert_text((40, 40 + index * 24), line)
        tags = detect_unit_types(page, 1)
        names = {tag["unit"] for tag in tags}
        self.assertTrue({"A1c", "A3b", "A4b", "A2b"}.issubset(names))
        by_name = {tag["unit"]: tag for tag in tags}
        self.assertEqual(by_name["A1c"]["original_unit"], "A1c")
        self.assertEqual(by_name["A1c"]["matched_text"], "UNIT TYPE A1c")
        for text, expected in (("UNIT TYPE A1c", "A1c"),
                               ("UNIT TYPE A3b", "A3b"),
                               ("UNIT TYPE A4b", "A4b"),
                               ("UNIT TYPE A2b", "A2b")):
            self.assertEqual(display_unit_type(text), expected)

    def test_display_name_keeps_arbitrary_suffix_and_only_removes_unit_prefix(self):
        self.assertEqual(display_unit_type("UNIT A7 ANSI B"), "A7 ANSI B")
        self.assertEqual(display_unit_type("UNIT A8 ANSI"), "A8 ANSI")
        self.assertEqual(display_unit_type("UNIT Studio East 2"), "Studio East 2")

    def test_detection_keeps_complete_unit_line_without_attaching_nearby_line(self):
        document = fitz.open()
        page = document.new_page(width=600, height=400)
        page.insert_text((40, 80), "UNIT A7 ANSI B", fontsize=18)
        page.insert_text((230, 80), "FIRE DAMPER", fontsize=10)
        tags = detect_unit_types(page, 1)
        tag = next(tag for tag in tags if tag["unit"] == "A7 ANSI B")
        self.assertEqual(tag["matched_text"], "UNIT A7 ANSI B")
        self.assertEqual(tag["source"], "PDF text")
        self.assertTrue(_lines(page)[0].get("fragments"))

    def test_detection_joins_stacked_blocks_and_keeps_adjacent_unit_independent(self):
        document = fitz.open()
        page = document.new_page(width=600, height=400)
        page.insert_text((40, 80), "UNIT A7", fontsize=18, fontname="hebo")
        page.insert_text((43, 100), "ANSI B", fontsize=18, fontname="hebo")
        page.insert_text((43, 120), "AALG", fontsize=18, fontname="hebo")
        page.insert_text((300, 80), "UNIT C1", fontsize=18, fontname="hebo")
        tags = detect_unit_types(page, 1)
        self.assertEqual({tag["unit"] for tag in tags}, {"A7 ANSI B AALG", "C1"})

    def test_nearby_bedroom_line_does_not_change_original_tag_name(self):
        document = fitz.open()
        page = document.new_page(width=600, height=400)
        page.insert_text((40, 80), "UNIT TYPE X", fontsize=20, fontname="hebo")
        page.insert_text((40, 100), "1 BED", fontsize=12)
        page.insert_text((400, 100), "GENERAL NOTE", fontsize=8)
        tags = detect_unit_types(page, 1)
        tag = next(tag for tag in tags if tag["matched_text"].startswith("UNIT TYPE"))
        self.assertEqual(tag["unit"], "X")

    def test_ocr_fragments_use_the_same_stacked_label_grouping(self):
        lines = [
            {"text": "UNIT A8", "bbox": fitz.Rect(40, 60, 100, 74),
             "rotation": 0, "source": "OCR", "font": (), "font_size": 14,
             "confidence": 91.0, "reading_order": 1,
             "fragments": [{"text": "UNIT A8", "reading_order": 1, "confidence": 91.0}]},
            {"text": "ANSI AALG", "bbox": fitz.Rect(42, 75, 105, 89),
             "rotation": 0, "source": "OCR", "font": (), "font_size": 14,
             "confidence": 88.0, "reading_order": 2,
             "fragments": [{"text": "ANSI AALG", "reading_order": 2, "confidence": 88.0}]},
        ]
        grouped = _join_stacked_unit_labels(lines)
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["text"], "UNIT A8 ANSI AALG")
        self.assertEqual(grouped[0]["confidence"], 88.0)

    def test_full_tag_name_is_distinct_from_exactly_named_unit_plan(self):
        summary = [("A7", 1), ("A7 ANSI B", 1)]
        cards, pool = parents(summary, ["A7"])
        self.assertEqual(cards[0]["kids"], [{"tag": "A7", "qty": 1}])
        self.assertEqual(pool, [{"tag": "A7 ANSI B", "qty": 1}])

    def test_non_numeric_unit_name_uses_prominence_to_reject_unit_note(self):
        document = fitz.open()
        page = document.new_page(width=600, height=400)
        page.insert_text((40, 70), "GENERAL NOTE", fontsize=8)
        page.insert_text((40, 100), "UNIT HEATER", fontsize=8)
        page.insert_text((40, 220), "UNIT ORCHID EAST", fontsize=20)
        tags = detect_unit_types(page, 1)
        self.assertEqual([tag["unit"] for tag in tags], ["ORCHID EAST"])

    def test_review_session_does_not_reparse_stored_names(self):
        source = (Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8")
        reindex = source[source.index("def reindex("):source.index("\n\ndef reconcile_match_rename")]
        self.assertNotIn("display_unit_type", reindex)
        self.assertNotIn("tag[\"unit\"] =", reindex)

    def test_case_distinct_tag_names_remain_distinct_in_floor_summary(self):
        tags = [record("A7", 1, 10), record("a7", 1, 40)]
        rows = build_summary(tags, {}, "floor")
        self.assertEqual({row["Name"] for row in rows}, {"A7", "a7"})
        self.assertEqual(sorted(summary_pairs(rows)), [("A7", 1), ("a7", 1)])

    def test_mixed_case_floor_name_is_preserved_through_excel(self):
        floor = [record("A1c", 1, 20)]
        summary = build_summary(floor, {}, "floor")
        pairs = summary_pairs(summary, preserve_names=True)
        output = build_xlsx(floor, floor_summary=pairs)
        workbook = load_workbook(io.BytesIO(output), data_only=True)
        self.assertEqual(workbook["Floor Tags"]["A2"].value, "A1c")

    def test_unit_summary_and_excel_keep_case_distinct_original_names(self):
        units = [record("a3b", 1, 20, category="unit"),
                 record("A3B", 1, 60, category="unit")]
        rows = build_summary(units, {}, "unit")
        names = [row["Name"] for row in rows]
        self.assertEqual(names, ["a3b", "A3B"])
        pairs = summary_pairs(rows, preserve_names=True)
        self.assertEqual({name for name, _ in pairs}, {"a3b", "A3B"})
        output = build_xlsx([], units, unit_summary=pairs)
        workbook = load_workbook(io.BytesIO(output), data_only=True)
        self.assertEqual({workbook["Unit Tags"].cell(row, 1).value
                          for row in (2, 3)}, {"a3b", "A3B"})

    def test_pdf_has_solid_orange_square_and_name_caption_per_occurrence(self):
        document = fitz.open()
        document.new_page(width=300, height=200)
        records = [record("a3b", 1, 110), record("MA2 - GrP 4", 1, 180)]
        for item in records:
            item["y"] = 90
        output = fitz.open(stream=build_pdf(document.tobytes(), records), filetype="pdf")
        output_page = output[0]
        annotations = list(output_page.annots() or [])
        self.assertEqual(len(annotations), len(records) * 2)
        markers = [annot for annot in annotations if annot.type[1] == "Square"]
        captions = [annot for annot in annotations if annot.type[1] == "FreeText"]
        self.assertEqual(len(markers), len(records))
        self.assertEqual(len(captions), len(records))
        for marker, expected in zip(markers, ("a3b", "MA2 - GrP 4")):
            self.assertEqual(marker.info["subject"], "FLOOR UNIT")
            self.assertEqual(marker.info["content"], expected)
            label_type, label_value = output.xref_get_key(marker.xref, "Label")
            self.assertEqual((label_type, label_value.strip("()")), ("string", expected))
            self.assertEqual(output.xref_get_key(marker.xref, "Count"), ("null", "null"))
            self.assertGreater(marker.rect.width, 15)
            self.assertLess(marker.rect.width, 19)
            for actual, expected_color in zip(marker.colors["stroke"], (1.0, 0.48, 0.05)):
                self.assertAlmostEqual(actual, expected_color, places=5)
        self.assertEqual({caption.info["content"] for caption in captions},
                         {"a3b", "MA2 - GrP 4"})
        for marker, caption in zip(markers, captions):
            self.assertLessEqual(caption.rect.y1, marker.rect.y0)
            self.assertEqual(output.xref_get_key(caption.xref, "C"),
                             ("array", "[1 1 1]"))
            self.assertIn("bold", output.xref_get_key(caption.xref, "DS")[1])
            self.assertEqual(caption.info["content"], marker.info["content"])

    def test_natural_sort_supports_numeric_and_text_labels(self):
        names = ["MA12", "2101", "MA2", "MA10", "ma1"]
        self.assertEqual(sorted(names, key=natural_key), ["2101", "ma1", "MA2", "MA10", "MA12"])
        self.assertEqual([name for name, _ in summarise([record(n, 1, i) for i, n in enumerate(names)])],
                         ["2101", "ma1", "MA2", "MA10", "MA12"])

    def test_matching_rows_use_natural_order_inside_plan_groups(self):
        rows = merged_rows([("MA10", 1), ("MA2", 1), ("MA1", 1)],
                           {"UNIT A": ["MA10", "MA2", "MA1"]}, [])
        self.assertEqual([row["tag"] for row in rows], ["MA1", "MA2", "MA10"])


if __name__ == "__main__":
    unittest.main()
