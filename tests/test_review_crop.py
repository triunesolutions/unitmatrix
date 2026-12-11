import unittest

import pymupdf as fitz

from core.review_crop import pixmap_origin, review_crop_rect, review_view_size


class ReviewCropTests(unittest.TestCase):
    def assert_contains(self, outer, inner):
        self.assertGreaterEqual(inner.x0, outer.x0)
        self.assertGreaterEqual(inner.y0, outer.y0)
        self.assertLessEqual(inner.x1, outer.x1)
        self.assertLessEqual(inner.y1, outer.y1)

    def test_small_tag_gets_context_and_is_centered(self):
        page = fitz.Rect(0, 0, 1200, 800)
        tag = fitz.Rect(590, 390, 610, 410)
        crop = review_crop_rect(page, (600, 400), (260, 260), tuple(tag), 48)
        self.assert_contains(crop, tag)
        self.assertEqual((crop.width, crop.height), (260, 260))
        self.assertEqual(crop.tl, fitz.Point(470, 270))

    def test_large_and_long_tag_expands_crop_without_changing_tag_box(self):
        page = fitz.Rect(0, 0, 2400, 1400)
        tag = fitz.Rect(900, 500, 1300, 550)
        original = fitz.Rect(tag)
        crop = review_crop_rect(page, (1100, 525), (260, 260), tuple(tag), 64)
        self.assert_contains(crop, tag)
        self.assertGreaterEqual(crop.width, tag.width + 128)
        self.assertEqual(tag, original)

    def test_tags_near_all_four_edges_stay_inside_page_and_visible(self):
        page = fitz.Rect(0, 0, 1000, 700)
        boxes = [fitz.Rect(4, 4, 34, 20), fitz.Rect(966, 4, 996, 20),
                 fitz.Rect(4, 680, 34, 696), fitz.Rect(966, 680, 996, 696)]
        for tag in boxes:
            with self.subTest(tag=tag):
                center = ((tag.x0 + tag.x1) / 2, (tag.y0 + tag.y1) / 2)
                crop = review_crop_rect(page, center, (260, 260), tuple(tag), 48)
                self.assert_contains(page, crop)
                self.assert_contains(crop, tag)

    def test_portrait_and_landscape_page_bounds(self):
        for page in (fitz.Rect(0, 0, 612, 792), fitz.Rect(0, 0, 1440, 900)):
            tag = fitz.Rect(page.width / 2 - 35, page.height / 2 - 10,
                            page.width / 2 + 35, page.height / 2 + 10)
            crop = review_crop_rect(page, ((tag.x0 + tag.x1) / 2,
                                           (tag.y0 + tag.y1) / 2),
                                    (260, 260), tuple(tag), 48)
            self.assert_contains(page, crop)
            self.assert_contains(crop, tag)

    def test_page_smaller_than_window_uses_full_page_without_distortion(self):
        page = fitz.Rect(0, 0, 180, 120)
        tag = fitz.Rect(70, 50, 110, 70)
        crop = review_crop_rect(page, (90, 60), (260, 260), tuple(tag), 48)
        self.assertEqual(crop, page)
        self.assertEqual(crop.width / crop.height, 1.5)

    def test_fit_modes_and_manual_zoom_change_visible_page_area(self):
        box = (490, 390, 510, 410)
        tag_width, tag_height = review_view_size(box, "tag")
        context_width, context_height = review_view_size(box, "context")
        zoom_width, zoom_height = review_view_size(box, "context", 2.0)
        out_width, out_height = review_view_size(box, "context", 0.5)
        self.assertGreater(tag_width, 20)
        self.assertLess(tag_width, context_width)
        self.assertLess(tag_height, context_height)
        self.assertAlmostEqual(zoom_width, context_width / 2)
        self.assertAlmostEqual(zoom_height, context_height / 2)
        self.assertAlmostEqual(out_width, context_width * 2)
        self.assertAlmostEqual(out_height, context_height * 2)

    def test_consecutive_tag_views_keep_same_scale_and_center_on_each_tag(self):
        page = fitz.Rect(0, 0, 1800, 1200)
        boxes = [(300, 400, 340, 420), (1500, 900, 1540, 920)]
        spans = [review_view_size(box, "context", 1.25) for box in boxes]
        self.assertEqual(spans[0], spans[1])
        crops = [review_crop_rect(page, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2),
                                  span, b, 64)
                 for b, span in zip(boxes, spans)]
        for box, crop in zip(boxes, crops):
            self.assert_contains(crop, fitz.Rect(*box))
        self.assertNotEqual(crops[0].tl, crops[1].tl)

    def test_overlay_origin_matches_fractional_clip_raster_origin(self):
        document = fitz.open()
        page = document.new_page(width=800, height=600)
        page.draw_rect(fitz.Rect(100, 100, 200, 200), color=(0, 0, 0))
        clip = fitz.Rect(100.3, 99.8, 400.7, 350.2)
        scale = 2.0
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip)
        self.assertEqual(pixmap_origin(pixmap, scale),
                         (pixmap.x / scale, pixmap.y / scale))
        self.assertNotEqual(pixmap_origin(pixmap, scale), (clip.x0, clip.y0))
        document.close()

    def test_rotated_page_coordinates_round_trip_after_pan_and_zoom(self):
        document = fitz.open()
        page = document.new_page(width=600, height=800)
        page.set_rotation(90)
        page_point = fitz.Point(123.4, 456.7)
        rendered = page_point * page.rotation_matrix
        page_rect = page.rect
        pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
        for scale, offset in ((0.42, (-180.0, 72.0)), (2.35, (-920.0, -430.0))):
            screen = (rendered.x * pix.width / page_rect.width * scale + offset[0],
                      rendered.y * pix.height / page_rect.height * scale + offset[1])
            raster_point = fitz.Point((screen[0] - offset[0]) / scale * page_rect.width / pix.width,
                                      (screen[1] - offset[1]) / scale * page_rect.height / pix.height)
            recovered = raster_point * page.derotation_matrix
            self.assertAlmostEqual(recovered.x, page_point.x, places=4)
            self.assertAlmostEqual(recovered.y, page_point.y, places=4)
        document.close()

    def test_preview_and_controls_remain_responsive_and_available(self):
        from pathlib import Path

        source = Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8")
        import ast

        module = ast.parse(source)
        node = next(item for item in module.body
                    if isinstance(item, ast.FunctionDef) and item.name == "walkthrough")
        walkthrough = "\n".join(source.splitlines()[node.lineno - 1:node.end_lineno])
        self.assertIn("visible_width, visible_height = review_view_size", walkthrough)
        self.assertIn("image_url, raster_w, raster_h = full_page", walkthrough)
        self.assertIn("markers=marker_rows", walkthrough)
        self.assertIn("page_viewer(", walkthrough)
        self.assertIn('"id": str(item["tag_id"])', walkthrough)
        self.assertIn("tag_table(", walkthrough)
        self.assertIn("handle_tag_table_event(store, table_result, cursor_key=cursor_key)", walkthrough)
        self.assertIn("interactive_actions=True", walkthrough)
        self.assertIn('focus_key=(f"{review_page}:tag"', walkthrough)
        self.assertIn("page_number=review_page, page_count=page_count", walkthrough)
        self.assertIn('drag_event.get("type") == "page_nav"', walkthrough)
        self.assertIn('st.session_state[cursor_key] = min(cursor + 1', walkthrough)
        self.assertIn("record_markup_move(store, moving_tag, center_x, center_y)", walkthrough)
        self.assertIn('float(drag_event["x"]) * page_width / raster_w', walkthrough)
        self.assertIn("displayed_tag(tag)", walkthrough)
        self.assertIn("shown_item = to_view(ROT, displayed_tag(item))", walkthrough)
        self.assertIn('float(shown_item["x"])', walkthrough)
        self.assertIn('float(shown_item["y"])', walkthrough)
        self.assertIn("with st.container(border=True):", walkthrough)
        component = Path(__file__).resolve().parents[1].joinpath(
            "components", "page_viewer", "index.html").read_text(encoding="utf-8")
        for behavior in ("Fit to Page", "zoomAt", "focusRegion", "pointerdown",
                         "pointermove", "navPoint", "navdrag", "getScreenCTM().inverse()",
                         "type:'move'", "type:'select'", "Page number",
                         "Prev</button>", "Next</button>", "navigateTo((Number(args.page_number)||1)+dir)",
                         "pageNumber.max=a.page_count", "ArrowLeft", "ArrowRight",
                         "keyboardTargetIsInput", "prev').disabled", "next').disabled"):
            self.assertIn(behavior, component)
        for label in ("Fit to Tag", "Fit to Context", "focus_request"):
            self.assertIn(label, source)
        for action in ("Keep and Next", "Wrong / Delete", "← Back", "Last {word}"):
            self.assertIn(action, source)


    def test_page_navigation_is_separate_from_tag_progress_and_placement(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        source = (root / "app.py").read_text(encoding="utf-8")
        import ast

        module = ast.parse(source)
        node = next(item for item in module.body
                    if isinstance(item, ast.FunctionDef) and item.name == "walkthrough")
        review = "\n".join(source.splitlines()[node.lineno - 1:node.end_lineno])
        viewer_node = next(item for item in ast.walk(module)
                           if isinstance(item, ast.FunctionDef) and item.name == "viewer")
        add_viewer = "\n".join(source.splitlines()[viewer_node.lineno - 1:
                                                       viewer_node.end_lineno])
        self.assertIn("review_page_key", review)
        self.assertIn("review_page = max(1, min(page_count", review)
        self.assertIn("st.session_state[cursor_key] = min(cursor + 1", review)
        self.assertIn('review_page_tags=found[0]["page"]', source)
        self.assertIn('page_number=pn, page_count=page_count, navigation_id="add"', add_viewer)
        self.assertIn('st.session_state.add_page = max(1, min(page_count', add_viewer)
        self.assertIn('result.get("type") in {"select", "move", "delete", "rename"}', add_viewer)
        self.assertIn('result if not result or not result.get("type") else None', add_viewer)

        component = (root / "components" / "page_viewer" / "index.html").read_text(
            encoding="utf-8")
        self.assertIn("Math.max(1,Math.min(Number(args.page_count)", component)
        self.assertIn("page_number||1)<=1", component)
        self.assertIn("page_number||1)>=(a.page_count", component)
        self.assertIn("keyboardTargetIsInput(e.target)", component)
        self.assertIn("e.key==='ArrowLeft'", component)
        self.assertIn("e.key==='ArrowRight'", component)

    def test_page_selection_keeps_existing_controls_and_uses_compact_cached_media(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        source = (root / "app.py").read_text(encoding="utf-8")
        start = source.index("# ----------------------------------------------------------------- 1. pick the pages")
        end = source.index("chosen = st.session_state.pages", start)
        selection = source[start:end]
        for control in (
                'button("Select all"', 'button("Clear selection"',
                '"Show page images", value=st.session_state.show_page_images',
                '"Show how many tags each page holds (slower)"',
                'key=key_of(pn)', 'button("Preview Page"',
                'st.session_state[key_of(pn)] = True',
                'st.session_state[key_of(pn)] = False'):
            self.assertIn(control, selection)
        self.assertIn('return pix.tobytes("jpeg", jpg_quality=88)', source)
        self.assertIn('selected_floor_pages=set()', source)
        self.assertIn('selection_preview_page=None', source)
        self.assertIn('on_change=save_page_selection, args=(pn,)', source)
        self.assertIn('show_page_images=True', source)
        self.assertIn('show_page_counts=False', source)
        self.assertIn('tag_counts(file_hash, pdf, pn)', selection)
        self.assertIn('def tag_counts(file_hash: str, _pdf: bytes, pn: int)', source)
        self.assertIn('st.image(thumbnail(file_hash, pdf, pn)', selection)
        self.assertIn('selection_preview_page = min(page_count, preview_page + 1)', selection)
        self.assertNotIn('Previous Page', selection)
        for label in ('"Next Page"', '"Fit to Screen"', '"Fit to Width"', '"Close"'):
            self.assertIn(label, selection)
        self.assertIn('st.image(preview_image, use_container_width=True)', selection)
        self.assertNotIn('page_selection_preview', source)
        self.assertNotIn('handle_page_preview_event', source)

        viewer = (root / 'components' / 'page_viewer' / 'index.html').read_text(
            encoding='utf-8')
        self.assertNotIn('preview_close', viewer)
        self.assertNotIn('close-preview', viewer)
        self.assertNotIn('a.preview', viewer)
        self.assertIn("document.getElementById('next').onclick=()=>navigateTo((Number(args.page_number)||1)+1)", viewer)


if __name__ == "__main__":
    unittest.main()
