import unittest
from pathlib import Path

from core.selection import (existing_record_ids, rectangle_selection,
                            toggle_selection, visible_record_ids)
from core.tagdelete import (archive_record_batch, archive_record_delete,
                            restore_record_delete)


class ViewerSelectionTests(unittest.TestCase):
    def test_single_and_ctrl_toggle_selection_use_record_ids(self):
        self.assertEqual(toggle_selection([], "tag-a", additive=False), ["tag-a"])
        self.assertEqual(toggle_selection(["tag-a"], "tag-b", additive=True),
                         ["tag-a", "tag-b"])
        self.assertEqual(toggle_selection(["tag-a", "tag-b"], "tag-a", additive=True),
                         ["tag-b"])
        self.assertEqual(toggle_selection(["tag-b"], "tag-c", additive=True),
                         ["tag-b", "tag-c"])

    def test_viewer_single_click_uses_additive_identity_toggle(self):
        app = Path(__file__).parents[1] / "app.py"
        source = app.read_text(encoding="utf-8")
        self.assertIn("st.session_state[selection_key] = toggle_selection(", source)
        self.assertIn("additive=True)", source)
        self.assertIn('focus_key=(f"{review_page}:tag" if focus_active_tag', source)

    def test_duplicate_display_names_remain_distinct_records(self):
        markers = [
            {"id": "annotation-a", "record_id": "tag-a", "name": "A1", "x": 10, "y": 10},
            {"id": "annotation-b", "record_id": "tag-b", "name": "A1", "x": 40, "y": 40},
            {"id": "copy-a", "record_id": "tag-a", "name": "A1", "x": 12, "y": 12},
        ]
        self.assertEqual(visible_record_ids(markers), ["tag-a", "tag-b"])
        self.assertEqual(rectangle_selection(markers, (0, 0, 20, 20)), ["tag-a"])
        self.assertEqual(rectangle_selection(markers, (0, 0, 50, 50)),
                         ["tag-a", "tag-b"])
        self.assertEqual(rectangle_selection(markers, (0, 0, 20, 20),
                                             ["tag-b"], additive=True),
                         ["tag-b", "tag-a"])

    def test_selection_ids_are_filtered_against_the_active_workflow(self):
        floor_tags = [{"tag_id": "floor-a"}]
        unit_labels = [{"tag_id": "unit-a"}]
        self.assertEqual(existing_record_ids(floor_tags, ["floor-a", "unit-a"]),
                         ["floor-a"])
        self.assertEqual(existing_record_ids(unit_labels, ["floor-a", "unit-a"]),
                         ["unit-a"])


class BulkDeleteIsolationTests(unittest.TestCase):
    def _records(self, prefix):
        return [{"tag_id": f"{prefix}-{index}", "unit": "A1", "page": 1,
                 "x": index * 30} for index in range(3)]

    def test_bulk_delete_and_undo_are_isolated_for_both_workflows(self):
        for store, category in (("tags", "floor"), ("units", "unit")):
            with self.subTest(store=store):
                floor_tags = self._records("floor")
                unit_labels = self._records("unit")
                target = floor_tags if store == "tags" else unit_labels
                selected = [target[0]["tag_id"], target[2]["tag_id"]]
                batch_id = f"batch-{store}"
                active, archive, corrections = archive_record_batch(
                    target, selected, [], {}, category=category,
                    correction_keys={}, batch_id=batch_id)

                self.assertEqual([item["tag_id"] for item in active],
                                 [target[1]["tag_id"]])
                self.assertEqual(len(archive), 2)
                self.assertTrue(all(item["batch_id"] == batch_id for item in archive))
                self.assertEqual(len(unit_labels if store == "tags" else floor_tags), 3)

                for _ in range(2):
                    active, archive, corrections, _ = restore_record_delete(
                        active, archive, corrections)
                self.assertEqual({item["tag_id"] for item in active},
                                 {item["tag_id"] for item in target})

    def test_single_delete_remains_individually_undoable(self):
        for prefix, category in (("floor", "floor"), ("unit", "unit")):
            with self.subTest(category=category):
                records = self._records(prefix)
                active, archive, corrections, _ = archive_record_delete(
                    records, f"{prefix}-1", [], {}, category=category)
                self.assertEqual([item["tag_id"] for item in active],
                                 [f"{prefix}-0", f"{prefix}-2"])
                restored, archive, corrections, _ = restore_record_delete(
                    active, archive, corrections)
                self.assertEqual({item["tag_id"] for item in restored},
                                 {item["tag_id"] for item in records})
                self.assertEqual(archive, [])


class ViewerInteractionRegressionTests(unittest.TestCase):
    def test_zoom_pan_and_box_select_release_are_all_wired(self):
        viewer = Path(__file__).parents[1] / "components" / "page_viewer"
        main = (viewer / "index.html").read_text(encoding="utf-8")
        selection = (viewer / "selection.js").read_text(encoding="utf-8")
        self.assertIn("view.addEventListener('wheel'", main)
        self.assertIn("zoomAt(e.deltaY<0?1.12:1/1.12", main)
        self.assertIn("view.addEventListener('pointermove'", main)
        self.assertIn("ox=drag.ox+dx;oy=drag.oy+dy", main)
        self.assertIn('if (!args.review || !args.selection_enabled || event.button !== 0) return;',
                      selection)
        self.assertIn("if (!boxSelectMode) return;", selection)
        self.assertIn("event.stopImmediatePropagation();", selection)
        self.assertIn("markerId:marker?.dataset.id||null", main)
        self.assertIn("type:'select',id:d.markerId", main)
        self.assertIn("document.getElementById('plus').onclick", main)
        self.assertIn("document.getElementById('fit-width').onclick", main)
        self.assertIn("boxSelectMode = false;", selection)
        self.assertIn('view.addEventListener("pointercancel"', selection)
        self.assertIn('emitSelection((args.markers || []).map(recordId))', selection)
        self.assertIn('else if (action === "clear")', selection)


if __name__ == "__main__":
    unittest.main()
