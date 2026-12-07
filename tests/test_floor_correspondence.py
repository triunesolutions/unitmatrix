import unittest

from core.floor_correspondence import (
    affine_from_anchors,
    compare_regions,
    make_copied_tag,
    polygon_iou,
    propose_matches,
    registration_error,
    transform_point,
)


def region(region_id, polygon, **extra):
    return {"region_id": region_id, "polygon": polygon, **extra}


class FloorCorrespondenceTests(unittest.TestCase):
    def test_affine_registration_handles_rotation_scale_and_translation(self):
        anchors = [
            {"source": [0.0, 0.0], "target": [0.2, 0.8]},
            {"source": [1.0, 0.0], "target": [0.2, -0.1]},
            {"source": [0.0, 1.0], "target": [1.1, 0.8]},
            {"source": [0.6, 0.4], "target": [0.56, 0.26]},
        ]
        transform = affine_from_anchors(anchors)
        self.assertAlmostEqual(transform_point([0.6, 0.4], transform)[0], 0.56)
        self.assertAlmostEqual(transform_point([0.6, 0.4], transform)[1], 0.26)
        self.assertLess(registration_error(anchors, transform), 1e-10)

    def test_registration_requires_three_non_collinear_anchors(self):
        with self.assertRaisesRegex(ValueError, "at least three"):
            affine_from_anchors([])
        with self.assertRaisesRegex(ValueError, "straight line"):
            affine_from_anchors([
                {"source": [0, 0], "target": [0, 0]},
                {"source": [0.5, 0.5], "target": [0.5, 0.5]},
                {"source": [1, 1], "target": [1, 1]},
            ])

    def test_identical_region_overlap_is_one(self):
        square = [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]]
        self.assertAlmostEqual(polygon_iou(square, square), 1.0)
        result = compare_regions(region("s", square), region("t", square),
                                 (1, 0, 0, 0, 1, 0))
        self.assertAlmostEqual(result["score"], 1.0)
        self.assertTrue(any("centroid distance" in text for text in result["reasons"]))

    def test_concave_apartment_outline_overlap_is_supported(self):
        outline = [[0.1, 0.1], [0.5, 0.1], [0.5, 0.25],
                   [0.25, 0.25], [0.25, 0.5], [0.1, 0.5]]
        self.assertAlmostEqual(polygon_iou(outline, outline), 1.0)

    def test_duplicate_physical_names_remain_separate_and_ties_are_ambiguous(self):
        square = [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]]
        source_regions = [region("source-one", square, source_tag_id="id-one"),
                          region("source-two", square, source_tag_id="id-two")]
        target_regions = [region("target-one", square), region("target-two", square)]
        matches = propose_matches(source_regions, target_regions,
                                  (1, 0, 0, 0, 1, 0))
        self.assertEqual({item["source_region_id"] for item in matches},
                         {"source-one", "source-two"})
        self.assertTrue(all(item["status"] == "ambiguous" for item in matches))

    def test_copy_creates_distinct_physical_record_with_provenance(self):
        source = {"tag_id": "source-id", "page": 29, "unit": "A1(b)",
                  "original_unit": "A1(b)", "x": 20.0, "y": 30.0, "w": 26.0,
                  "h": 26.0, "source": "PDF text"}
        target = region("region-id", [[0.2, 0.2], [0.4, 0.2],
                                      [0.4, 0.4], [0.2, 0.4]])
        first = make_copied_tag(source, target, target_page=28,
                                page_size=(1000, 2000), correspondence_id="corr-id")
        second = make_copied_tag(source, target, target_page=28,
                                 page_size=(1000, 2000), correspondence_id="corr-id")
        self.assertNotEqual(first["tag_id"], source["tag_id"])
        self.assertNotEqual(first["tag_id"], second["tag_id"])
        self.assertEqual(first["unit"], "A1(b)")
        self.assertEqual(first["page"], 28)
        self.assertEqual(first["copied_from_tag_id"], "source-id")
        self.assertEqual(first["correspondence_id"], "corr-id")
        self.assertEqual(first["correspondence_region_id"], "region-id")
        self.assertAlmostEqual(first["x"] + first["w"] / 2, 300.0)
        self.assertAlmostEqual(first["y"] + first["h"] / 2, 600.0)


if __name__ == "__main__":
    unittest.main()
