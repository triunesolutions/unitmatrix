from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from api.main import (UploadedDocument, _step7_data, calculate_step7,
                      documents, export_step7_xlsx)
from core.export import build_xlsx


def _record(tag_id, name, page=1):
    return {
        "tag_id": tag_id, "unit": name, "original_unit": name,
        "page": page, "x": 10, "y": 20, "w": 12, "h": 8,
        "record_kind": "floor-plan",
    }


def _document():
    return UploadedDocument(
        filename="sample.pdf", pdf_bytes=b"", page_count=2, titles={1: "", 2: ""},
        sheets={1: {"sheet": "FP1"}, 2: {"sheet": "FP2"}},
        page_sizes={1: (612, 792), 2: (612, 792)},
    )


def test_step7_reuses_exact_matching_and_includes_unassigned_in_totals():
    floors = [_record("a1", "A"), _record("a2", "A", 2), _record("b1", "B")]
    units = [_record("u1", "A"), _record("u2", "C")]

    result = _step7_data(_document(), {
        "floor_records": floors, "unit_records": units,
        "manual_assignments": {}, "quantity_corrections": {},
    })

    by_tag = {row["tag"]: row for row in result["rows"] if row["tag"]}
    assert by_tag["A"]["unit"] == "A"
    assert by_tag["A"]["qty"] == 2
    assert by_tag["B"]["unit"] == "(not placed)"
    assert by_tag["B"]["qty"] == 1
    assert result["totals"] == {"qty": 3, "merged": 3}


def test_step7_manual_assignment_and_quantity_correction_flow_into_xlsx():
    floors = [_record("a1", "A"), _record("b1", "B")]
    units = [_record("u1", "A"), _record("u2", "C")]
    result = _step7_data(_document(), {
        "floor_records": floors, "unit_records": units,
        "manual_assignments": {"B": "C"},
        "quantity_corrections": {"floor:name:A": 4},
    })
    by_tag = {row["tag"]: row for row in result["rows"] if row["tag"]}
    assert by_tag["A"]["qty"] == 4
    assert by_tag["B"]["unit"] == "C"
    assert by_tag["B"]["manual"] is True
    assert result["totals"] == {"qty": 5, "merged": 5}

    xlsx = build_xlsx(floors, units, result["rows"], {1: "FP1", 2: "FP2"},
                      result["floor_summary"], result["unit_summary"])
    workbook = load_workbook(BytesIO(xlsx), data_only=True)
    merged = workbook["Merged"]
    assert merged.cell(1, 1).value == "Floor Tag"
    assert merged.cell(1, 4).value == "Merge Qty"
    assert merged.cell(merged.max_row, 1).value == "Grand Total"
    assert merged.cell(merged.max_row, 3).value == 5
    assert merged.cell(merged.max_row, 4).value == 5


def test_step7_uses_explicit_per_page_buildings_for_shared_quantity_and_merge():
    floors = [_record("a1", "A", 1), _record("a2", "A", 1),
              _record("a3", "A", 2), _record("b1", "B", 2)]
    units = [_record("u1", "A"), _record("u2", "B")]
    result = _step7_data(_document(), {
        "floor_records": floors, "unit_records": units,
        "manual_assignments": {}, "quantity_corrections": {},
        "shared_buildings": {"1": ["North", "South"], "2": ["East"]},
    })

    by_tag = {row["Name"]: row for row in result["summary_rows"]}
    assert by_tag["A"]["Detected Qty"] == 3
    assert by_tag["A"]["Calculated Qty"] == 5
    assert by_tag["B"]["Detected Qty"] == 1
    assert by_tag["B"]["Calculated Qty"] == 1
    rows = {row["tag"]: row for row in result["rows"] if row["tag"]}
    assert rows["A"]["qty"] == 5
    assert rows["B"]["qty"] == 1
    assert result["totals"] == {"qty": 6, "merged": 6}


def test_step7_corrected_group_quantity_remains_authoritative_with_page_buildings():
    floors = [_record("a1", "A", 1), _record("a2", "A", 1)]
    result = _step7_data(_document(), {
        "floor_records": floors, "unit_records": [_record("u1", "A")],
        "manual_assignments": {}, "quantity_corrections": {"floor:name:A": 7},
        "shared_buildings": {"1": ["North", "South", "East"]},
    })
    assert result["floor_summary"] == [("A", 7)]
    assert result["totals"] == {"qty": 7, "merged": 7}


def test_react_page_building_configuration_is_document_scoped_and_persisted():
    source = (Path(__file__).parents[1] / "frontend" / "src" / "main.tsx").read_text(
        encoding="utf-8")
    assert "shared_buildings: step7Buildings" in source
    assert "sharedBuildings: pageBuildings[doc.scaleIdentity] ?? {}" in source
    assert "savedWorkspace.sharedBuildings" in source
    assert "setPageBuildings(current => ({ ...current, [scaleIdentity]: savedWorkspace.sharedBuildings" in source
    assert "map(record => String(reviewFor(record).building" not in source


def test_document_matching_api_returns_shared_logic_and_excel_export():
    document = _document()
    document_id = "step7-test-document"
    documents.add(document_id, document)
    payload = {
        "floor_records": [_record("a1", "A"), _record("b1", "B")],
        "unit_records": [_record("u1", "A"), _record("u2", "C")],
        "manual_assignments": {"B": "C"}, "quantity_corrections": {},
    }
    calculated = calculate_step7(document_id, payload)
    assert calculated["totals"] == {"qty": 2, "merged": 2}
    exported = export_step7_xlsx(document_id, payload)
    assert exported.status_code == 200
    assert "spreadsheetml.sheet" in exported.media_type
    assert load_workbook(BytesIO(exported.body), data_only=True)["Merged"].cell(4, 1).value == "Grand Total"
