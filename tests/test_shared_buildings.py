import io
import unittest
from pathlib import Path

import pymupdf as fitz
from openpyxl import load_workbook

from core.export import build_pdf, build_xlsx
from core.markups import move_markup
from core.match import merged_rows, matching_totals, parents
from core.shared_buildings import (
    ALL_BUILDINGS,
    apply_bulk_building_names,
    all_building_names,
    build_annotation_records,
    build_shared_summary,
    original_tag_id,
    parse_building_names,
    sync_shared_building_page_selection,
    set_page_buildings,
    visible_annotation_records,
)
from core.summary import group_id, summary_pairs
from core.tagrename import propagate_rename
from core.tagdelete import archive_record_delete, restore_record_delete


def tag(tag_id="tag-1", page=1, name="1BHK", x=40):
    return {"tag_id": tag_id, "page": page, "unit": name, "original_unit": name,
            "x": x, "y": 30, "w": 12, "h": 8, "source": "PDF text",
            "floor_level": f"LEVEL {page}"}


class SharedBuildingTests(unittest.TestCase):
    def test_bulk_building_names_trim_blank_lines_and_deduplicate_case_insensitively(self):
        self.assertEqual(parse_building_names(
            " LEVEL 7 \n\nLEVEL 8\nlevel 7\n  LEVEL   9  "),
            ["LEVEL 7", "LEVEL 8", "LEVEL 9"])

    def test_bulk_assignment_replaces_only_the_selected_page(self):
        configuration = {"1": ["Old A", "Old B"], "2": ["Keep"]}
        updated = apply_bulk_building_names(
            configuration, 1, ["New A", "New B"], "replace")
        self.assertEqual(updated, {"1": ["New A", "New B"], "2": ["Keep"]})
        self.assertEqual(configuration, {"1": ["Old A", "Old B"], "2": ["Keep"]})

    def test_bulk_assignment_adds_names_without_duplicates(self):
        configuration = {"1": ["LEVEL 7", "LEVEL 8"]}
        updated = apply_bulk_building_names(
            configuration, 1, ["level 8", "LEVEL 9", "LEVEL 10"], "add")
        self.assertEqual(updated["1"], ["LEVEL 7", "LEVEL 8", "LEVEL 9", "LEVEL 10"])

    def test_bulk_assignment_rejects_empty_names_and_invalid_modes(self):
        with self.assertRaises(ValueError):
            apply_bulk_building_names({"1": ["Existing"]}, 1, ["", "  "], "add")
        with self.assertRaises(ValueError):
            apply_bulk_building_names({}, 1, ["Building"], "merge")

    def test_bulk_assigned_building_count_drives_existing_quantity_multiplier(self):
        records = [tag("c1", name="C1"),
                   *[tag(f"a1-{index}", name="A1") for index in range(5)],
                   *[tag(f"a2-{index}", name="A2") for index in range(3)]]
        configuration = apply_bulk_building_names(
            {}, 1, [f"LEVEL {level}" for level in range(7, 15)], "replace")
        rows = {row["Name"]: row for row in build_shared_summary(records, {}, configuration)}
        self.assertEqual({name: rows[name]["Detected Qty"] for name in ("C1", "A1", "A2")},
                         {"C1": 1, "A1": 5, "A2": 3})
        self.assertEqual({name: rows[name]["Calculated Qty"] for name in ("C1", "A1", "A2")},
                         {"C1": 8, "A1": 40, "A2": 24})
        self.assertEqual(len(records), 9)

    def totals(self, building_count):
        records = [tag(f"t{i}") for i in range(4)]
        config = set_page_buildings({}, 1, [f"Building {i + 1}" for i in range(building_count)])
        rows = build_shared_summary(records, {}, config)
        self.assertEqual(rows[0]["Detected Qty"], 4)
        self.assertEqual(rows[0]["Calculated Qty"], 4 * building_count)
        self.assertEqual(len(records), 4)

    def test_single_two_three_and_five_building_quantities(self):
        for count in (1, 2, 3, 5):
            with self.subTest(buildings=count):
                self.totals(count)

    def test_shared_floor_plan_navigation_tracks_repeated_selection_changes(self):
        pages = [12, 28, 34]
        state = {"review_page_tags": 7,
                 "review_view_tags": {"mode": "context", "focus_request": 0}}
        for selected, expected in ((28, 28), (34, 34), (28, 28), (28, None)):
            target = sync_shared_building_page_selection(
                state, selected, pages, page_count=69)
            self.assertEqual(target, expected)
        self.assertEqual(state["review_page_tags"], 28)
        self.assertTrue(state["review_view_tags"]["page_navigation"])
        self.assertEqual(state["review_view_tags"]["focus_request"], 3)
        self.assertIsNone(sync_shared_building_page_selection(
            state, "not-a-page", pages, page_count=69))
        self.assertIsNone(sync_shared_building_page_selection(
            state, 70, pages, page_count=69))
        self.assertIsNone(sync_shared_building_page_selection(
            state, 27, pages, page_count=69))
        self.assertEqual(state["review_page_tags"], 28)

    def test_page_assignments_are_independent_and_deduplicated(self):
        config = set_page_buildings({}, 1, [" Building 3 ", "Building 4", "building 3"])
        config = set_page_buildings(config, 2, ["North", "South", "East"])
        self.assertEqual(config, {"1": ["Building 3", "Building 4"],
                                  "2": ["North", "South", "East"]})
        records = [tag("a", 1), tag("b", 1), tag("c", 2)]
        row = build_shared_summary(records, {}, config)[0]
        self.assertEqual(row["Calculated Qty"], 7)
        self.assertEqual(all_building_names(config),
                         ["Building 3", "Building 4", "East", "North", "South"])

    def test_page_building_and_floor_totals_keep_page_and_level_relationships(self):
        records = [tag("a1", 1, "A", x=10), tag("a2", 1, "A", x=30),
                   tag("b1", 2, "B", x=50)]
        records[0]["floor_level"] = records[1]["floor_level"] = "LEVEL 5"
        records[2]["floor_level"] = "LEVEL 7"
        config = {"1": ["Tower North", "Tower South"], "2": ["Tower East"]}

        annotations = build_annotation_records(records, config)
        by_building = {}
        for annotation in annotations:
            by_building[annotation["building"]] = by_building.get(annotation["building"], 0) + 1
        by_floor = {}
        for record in records:
            level = record["floor_level"]
            by_floor[level] = by_floor.get(level, 0) + 1

        self.assertEqual(by_building, {"Tower North": 2, "Tower South": 2,
                                       "Tower East": 1})
        self.assertEqual(by_floor, {"LEVEL 5": 2, "LEVEL 7": 1})
        self.assertEqual({row["Name"]: row["Calculated Qty"]
                          for row in build_shared_summary(records, {}, config)},
                         {"A": 4, "B": 1})

    def test_add_remove_and_clear_assignment_recalculate_without_touching_tags(self):
        records = [tag("a"), tag("b")]
        original = [dict(item) for item in records]
        config = set_page_buildings({}, 1, ["B1", "B2"])
        self.assertEqual(build_shared_summary(records, {}, config)[0]["Calculated Qty"], 4)
        config = set_page_buildings(config, 1, ["B1"])
        self.assertEqual(build_shared_summary(records, {}, config)[0]["Calculated Qty"], 2)
        config = set_page_buildings(config, 1, [])
        self.assertEqual(build_shared_summary(records, {}, config)[0]["Calculated Qty"], 2)
        self.assertEqual(records, original)

    def test_corrected_group_total_is_final_and_not_multiplied_again(self):
        records = [tag("a"), tag("b"), tag("c")]
        identifier = group_id(records[0], "floor")
        rows = build_shared_summary(records, {identifier: 7},
                                    set_page_buildings({}, 1, ["B1", "B2", "B3"]))
        self.assertEqual((rows[0]["Detected Qty"], rows[0]["Corrected Qty"],
                          rows[0]["Calculated Qty"]), (3, 7, 7))

    def test_single_building_keeps_one_physical_pdf_annotation_pair(self):
        record = tag("physical-1")
        annotations = build_annotation_records(
            [record], set_page_buildings({}, 1, ["One Building"]))
        self.assertEqual(len(annotations), 1)
        self.assertFalse(annotations[0]["generated"])
        source = fitz.open()
        source.new_page(width=200, height=160)
        output = fitz.open(stream=build_pdf(
            source.tobytes(), [record], floor_annotations=annotations), filetype="pdf")
        page = output[0]
        exported = list(page.annots() or [])
        self.assertEqual(len(exported), 2)
        self.assertEqual(output.xref_get_key(exported[0].xref, "UnitMatrixBuilding")[1],
                         "One Building")

    def test_annotation_records_keep_original_ids_and_create_stable_building_ids(self):
        records = [tag("physical-1", x=40)]
        before = [dict(item) for item in records]
        config = set_page_buildings({}, 1, ["Building 3", "Building 4", "Building 5"])
        annotations = build_annotation_records(records, config)
        self.assertEqual(len(annotations), 3)
        self.assertEqual([item["tag_id"] for item in annotations], ["physical-1"] * 3)
        self.assertEqual([item["building"] for item in annotations],
                         ["Building 3", "Building 4", "Building 5"])
        self.assertEqual([item["generated"] for item in annotations], [False, True, True])
        self.assertEqual(len({item["annotation_id"] for item in annotations}), 3)
        self.assertEqual(annotations, build_annotation_records(records, config))
        for item in annotations:
            self.assertEqual((item["page"], item["x"], item["y"], item["w"], item["h"]),
                             (1, 40, 30, 12, 8))
        self.assertEqual(records, before)

    def test_visibility_filters_by_building_and_all_mode_keeps_overlaps(self):
        records = [tag("p1", page=1), tag("p2", page=2)]
        config = set_page_buildings({}, 1, ["B3", "B4", "B5"])
        config = set_page_buildings(config, 2, ["B3", "B4"])
        annotations = build_annotation_records(records, config)
        all_records = visible_annotation_records(annotations, ALL_BUILDINGS)
        building_four = visible_annotation_records(annotations, "B4")
        self.assertEqual(len(all_records), 5)
        self.assertEqual([item["original_tag_id"] for item in building_four], ["p1", "p2"])
        self.assertEqual([item["building"] for item in building_four], ["B4", "B4"])
        self.assertEqual(len(visible_annotation_records(annotations, "B5", page=1)), 1)
        self.assertEqual(original_tag_id("p1", annotations), "p1")
        self.assertEqual(original_tag_id(all_records[1]["annotation_id"], annotations), "p1")

    def test_moved_position_is_shared_by_derived_annotations_without_changing_detection(self):
        record = tag("physical-1")
        move_markup(record, 120, 90)
        original_coordinates = (record["x"], record["y"])
        annotations = build_annotation_records(
            [record], set_page_buildings({}, 1, ["B1", "B2"]))
        self.assertEqual(len(annotations), 2)
        self.assertEqual({(item["x"], item["y"], item["w"], item["h"],
                           item["adjusted_x"], item["adjusted_y"])
                          for item in annotations},
                         {(40, 30, 12, 8, 114, 86)})
        self.assertEqual([item["display_offset_x"] for item in annotations], [0, 20])
        self.assertEqual(len({item["building_color"] for item in annotations}), 2)
        self.assertEqual((record["x"], record["y"]), original_coordinates)

    def test_delete_and_undo_rebuild_generated_annotations_from_active_records(self):
        records = [tag("a"), tag("b")]
        config = set_page_buildings({}, 1, ["B1", "B2", "B3"])
        active, deleted, corrections, _ = archive_record_delete(
            records, "a", [], {}, category="floor")
        self.assertEqual(len(build_annotation_records(active, config)), 3)
        restored, deleted, corrections, _ = restore_record_delete(active, deleted, corrections)
        self.assertEqual(len(build_annotation_records(restored, config)), 6)
        self.assertEqual({item["tag_id"] for item in restored}, {"a", "b"})

    def test_rename_updates_derived_building_annotations_without_changing_configuration(self):
        records = [tag("a"), tag("b")]
        config = set_page_buildings({}, 1, ["B1", "B2"])
        before = dict(config)
        propagate_rename(records, records[0], "1BHK-ALT")
        annotations = build_annotation_records(records, config)
        self.assertEqual({item["unit"] for item in annotations}, {"1BHK-ALT"})
        self.assertEqual(config, before)
        self.assertEqual({item["tag_id"] for item in annotations}, {"a", "b"})

    def test_shared_quantities_flow_into_matcher_merged_and_excel_once(self):
        records = [tag("a", 1), tag("b", 1), tag("c", 2)]
        config = set_page_buildings({}, 1, ["B1", "B2"])
        config = set_page_buildings(config, 2, ["B3", "B4", "B5"])
        rows = build_shared_summary(records, {}, config)
        pairs = summary_pairs(rows, quantity_key="Calculated Qty", preserve_names=True)
        cards, pool = parents(pairs, ["1BHK"])
        assignments = {card["unit"]: [kid["tag"] for kid in card["kids"]]
                       for card in cards}
        merged = merged_rows(pairs, assignments, [])
        self.assertEqual(pairs, [("1BHK", 7)])
        self.assertEqual(matching_totals(merged), {"qty": 7, "merged": 7})
        workbook = load_workbook(io.BytesIO(build_xlsx(
            records, merged=merged, floor_summary=pairs)), data_only=True)
        self.assertEqual(workbook.sheetnames,
                         ["Unit Tags", "Floor Tags", "Floor Tags by Level & Sheet", "Merged"])
        self.assertEqual(workbook["Floor Tags"]["B2"].value, 7)
        self.assertEqual(workbook["Floor Tags"]["B3"].value, 7)
        self.assertEqual(workbook["Floor Tags by Level & Sheet"]["E4"].value, 3)
        self.assertEqual(workbook["Merged"]["C2"].value, 7)
        self.assertEqual(workbook["Merged"]["D2"].value, 7)

    def test_pdf_exports_building_markers_side_by_side_with_identity(self):
        record = tag("physical-1", x=70)
        record["adjusted_x"], record["adjusted_y"] = 105, 86
        configuration = set_page_buildings({}, 1, ["Tower A", "Tower B", "Tower C"])
        annotations = build_annotation_records([record], configuration)
        source = fitz.open()
        source.new_page(width=240, height=180)
        original_pdf = source.tobytes()
        first_export = build_pdf(original_pdf, [record], floor_annotations=annotations)
        second_export = build_pdf(original_pdf, [record], floor_annotations=annotations)
        opened = fitz.open(stream=first_export, filetype="pdf")
        page = opened[0]
        page_annotations = list(page.annots() or [])
        squares = [item for item in page_annotations if item.type[1] == "Square"]
        captions = [item for item in page_annotations if item.type[1] == "FreeText"]
        self.assertEqual((len(squares), len(captions)), (3, 3))
        identities = []
        for item, expected_x in zip(squares, (111, 131, 151)):
            self.assertAlmostEqual((item.rect.x0 + item.rect.x1) / 2, expected_x, places=1)
            self.assertAlmostEqual((item.rect.y0 + item.rect.y1) / 2, 90, places=1)
            identities.append((opened.xref_get_key(item.xref, "NM")[1],
                               opened.xref_get_key(item.xref, "UnitMatrixBuilding")[1],
                               opened.xref_get_key(item.xref,
                                                   "UnitMatrixOriginalTagID")[1]))
        self.assertEqual(len({identity[0] for identity in identities}), 3)
        self.assertEqual({identity[1] for identity in identities},
                         {"Tower A", "Tower B", "Tower C"})
        self.assertEqual({identity[2] for identity in identities}, {"physical-1"})
        self.assertEqual(sorted(item.info["content"] for item in captions),
                         ["1BHK — Tower A", "1BHK — Tower B", "1BHK — Tower C"])
        second = fitz.open(stream=second_export, filetype="pdf")
        self.assertEqual(len(list(second[0].annots() or [])), 6)

    def test_each_same_name_detection_gets_its_own_building_marker_pair(self):
        records = [tag("physical-a", x=30), tag("physical-b", x=130),
                   tag("physical-c", x=230)]
        configuration = set_page_buildings({}, 1, ["Building 3", "Building 4"])
        annotations = build_annotation_records(records, configuration)

        self.assertEqual(len(annotations), 6)
        self.assertEqual(len({item["tag_id"] for item in annotations}), 3)
        self.assertEqual(
            [(item["original_tag_id"], item["building"], item["generated"])
             for item in annotations],
            [(tag_id, building, generated)
             for tag_id in ("physical-a", "physical-b", "physical-c")
             for building, generated in (("Building 3", False), ("Building 4", True))])
        self.assertEqual(
            [(item["x"] + item["w"] / 2 + item["display_offset_x"],
              item["y"] + item["h"] / 2) for item in annotations],
            [(36, 34), (56, 34), (136, 34), (156, 34), (236, 34), (256, 34)])
        self.assertEqual(build_shared_summary(
            records, {}, configuration)[0]["Calculated Qty"], 6)

        source = fitz.open()
        source.new_page(width=320, height=160)
        output = fitz.open(stream=build_pdf(
            source.tobytes(), records, floor_annotations=annotations), filetype="pdf")
        page = output[0]
        squares = [annot for annot in page.annots() or []
                   if annot.type[1] == "Square"]
        self.assertEqual(len(squares), 6)
        exported_pairs = [
            (output.xref_get_key(annot.xref, "UnitMatrixOriginalTagID")[1],
             output.xref_get_key(annot.xref, "UnitMatrixBuilding")[1],
             round((annot.rect.x0 + annot.rect.x1) / 2))
            for annot in squares]
        self.assertEqual(exported_pairs, [
            ("physical-a", "Building 3", 36), ("physical-a", "Building 4", 56),
            ("physical-b", "Building 3", 136), ("physical-b", "Building 4", 156),
            ("physical-c", "Building 3", 236), ("physical-c", "Building 4", 256)])

    def test_existing_viewer_receives_identity_preserving_marker_lists(self):
        app_source = (Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8")
        shared_source = (Path(__file__).parents[1] / "core" / "shared_buildings.py").read_text(
            encoding="utf-8")
        viewer_source = (Path(__file__).parents[1] / "components" / "page_viewer" /
                         "index.html").read_text(encoding="utf-8")
        self.assertIn('["Floor Tag List", "Floor Unit Summary", "Shared Buildings"]',
                      app_source)
        self.assertIn('"Building Visibility"', app_source)
        self.assertIn('visible_annotation_records(', app_source)
        self.assertIn('all_building_names(', app_source)
        self.assertIn('"building_visibility_viewer"', app_source)
        self.assertIn('building_visibility_control("building_visibility_dock")', app_source)
        self.assertIn('name_col.markdown(f"**{building}**")', app_source)
        self.assertIn('st.session_state.setdefault("shared_building_drafts", {})', app_source)
        self.assertIn('shared_building_draft_save_', app_source)
        self.assertNotIn('f"Building {position + 1}"', app_source)
        self.assertIn('"generated": bool(item.get("generated"))', app_source)
        self.assertIn('g.dataset.id=m.id', viewer_source)
        self.assertIn('for(const m of args.markers||[])', viewer_source)
        self.assertNotIn('new Set(args.markers', viewer_source)
        self.assertIn('m.display_name??m.name', viewer_source)
        self.assertIn('m.color', viewer_source)
        self.assertIn('sourceX:Number(original.source_x??original.x)', viewer_source)
        self.assertIn('sourceY:Number(original.source_y??original.y)', viewer_source)
        self.assertIn('x:d.sourceX+dx/scale', viewer_source)
        self.assertIn('y:d.sourceY+dy/scale', viewer_source)
        self.assertIn('"source_x":', app_source)
        self.assertIn('on_change=_navigate_review_to_shared_floor_plan', app_source)
        self.assertIn('args=(pages, page_count)', app_source)
        self.assertIn('sync_shared_building_page_selection(', app_source)
        self.assertIn('state["review_page_tags"] = target', shared_source)
        self.assertIn('view_state["page_navigation"] = True', shared_source)
        self.assertIn('page_number=review_page, page_count=page_count', app_source)


if __name__ == "__main__":
    unittest.main()
