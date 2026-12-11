"""Local FastAPI adapter around the existing Unit Matrix PDF workflows.

This first-step service keeps uploaded bytes in process memory and is intended for a
local UI shell only. It does not import app.py or implement detection/business rules.
"""
from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

import pymupdf as fitz
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from core.pdf_workflows import (detect_floor_plan_pages, detect_unit_label_pages,
                                scan_pdf, suggest_floor_plan_pages,
                                suggest_unit_pages)
from core.export import build_xlsx, label_of
from core.match import UNASSIGNED, matching_totals, merged_rows, parents
from core.shared_buildings import build_shared_summary
from core.summary import summary_pairs, build_summary
from core.sorting import natural_key

MAX_PDF_BYTES = 300 * 1024 * 1024


@dataclass
class UploadedDocument:
    filename: str
    pdf_bytes: bytes
    page_count: int
    titles: dict[int, str]
    sheets: dict[int, dict[str, Any]]
    page_sizes: dict[int, tuple[float, float]]
    floor_suggestions: dict[int, int] | None = None
    unit_suggestions: dict[int, int] | None = None


class DocumentSessionStore:
    """Ephemeral local shell storage; it does not replace project persistence."""

    def __init__(self) -> None:
        self._documents: dict[str, UploadedDocument] = {}
        self._lock = RLock()

    def add(self, document_id: str, document: UploadedDocument) -> None:
        with self._lock:
            self._documents[document_id] = document

    def get(self, document_id: str) -> UploadedDocument:
        with self._lock:
            document = self._documents.get(document_id)
        if document is None:
            raise HTTPException(status_code=404, detail="PDF session was not found or has expired.")
        return document


documents = DocumentSessionStore()
app = FastAPI(title="Unit Matrix workflow adapter", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-File-Name"],
)


class PageSelection(BaseModel):
    page_numbers: list[int] = Field(min_length=1)


def _session(document_id: str) -> UploadedDocument:
    return documents.get(document_id)


def _validate_pages(document: UploadedDocument, page_numbers: list[int]) -> None:
    for number in page_numbers:
        if number < 1 or number > document.page_count:
            raise HTTPException(
                status_code=422,
                detail=f"Page number {number} is outside this PDF (1–{document.page_count}).",
            )


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/v1/documents")
async def upload_and_scan(request: Request,
                          x_file_name: str = Header(default="drawing.pdf")) -> dict[str, Any]:
    """Accept the actual PDF bytes and return existing scan metadata."""
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail="PDF exceeds the 300 MB upload limit.")

    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_PDF_BYTES:
            raise HTTPException(status_code=413, detail="PDF exceeds the 300 MB upload limit.")
        chunks.append(chunk)
    pdf_bytes = b"".join(chunks)
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="The uploaded PDF is empty.")

    filename = unquote(x_file_name).strip() or "drawing.pdf"
    try:
        page_count, titles, sheets, page_sizes = scan_pdf(pdf_bytes)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="The uploaded file could not be opened as a PDF.") from exc

    document_id = uuid4().hex
    documents.add(document_id, UploadedDocument(
        filename=filename,
        pdf_bytes=pdf_bytes,
        page_count=page_count,
        titles=titles,
        sheets=sheets,
        page_sizes=page_sizes,
    ))
    return {
        "document_id": document_id,
        "filename": filename,
        "page_count": page_count,
        "pages": [
            {
                "page_number": page_number,
                "title": titles[page_number],
                "sheet": sheets[page_number],
                "width": page_sizes[page_number][0],
                "height": page_sizes[page_number][1],
            }
            for page_number in range(1, page_count + 1)
        ],
    }


@app.get("/api/v1/documents/{document_id}/floor-plan/pages")
def floor_plan_page_suggestions(document_id: str) -> dict[str, Any]:
    document = _session(document_id)
    if document.floor_suggestions is None:
        with fitz.open(stream=document.pdf_bytes, filetype="pdf") as pdf:
            document.floor_suggestions = suggest_floor_plan_pages(pdf)
    return {"pages": document.floor_suggestions}


@app.post("/api/v1/documents/{document_id}/floor-plan/detect")
def detect_floor_plan(document_id: str, selection: PageSelection) -> dict[str, Any]:
    document = _session(document_id)
    _validate_pages(document, selection.page_numbers)
    with fitz.open(stream=document.pdf_bytes, filetype="pdf") as pdf:
        records = detect_floor_plan_pages(pdf, selection.page_numbers)
    return {"pages": selection.page_numbers, "records": records}


@app.get("/api/v1/documents/{document_id}/unit-label/pages")
def unit_label_page_suggestions(document_id: str) -> dict[str, Any]:
    document = _session(document_id)
    if document.unit_suggestions is None:
        with fitz.open(stream=document.pdf_bytes, filetype="pdf") as pdf:
            document.unit_suggestions = suggest_unit_pages(pdf)
    return {"pages": document.unit_suggestions}


@app.post("/api/v1/documents/{document_id}/unit-label/detect")
def detect_unit_label(document_id: str, selection: PageSelection) -> dict[str, Any]:
    document = _session(document_id)
    _validate_pages(document, selection.page_numbers)
    with fitz.open(stream=document.pdf_bytes, filetype="pdf") as pdf:
        records = detect_unit_label_pages(pdf, selection.page_numbers)
    return {"pages": selection.page_numbers, "records": records}


def _step7_data(document: UploadedDocument, payload: dict[str, Any]) -> dict[str, Any]:
    """Use the Streamlit Step 7 Python logic to build React's matching table."""
    floor_records = payload.get("floor_records") or []
    unit_records = payload.get("unit_records") or []
    corrections = payload.get("quantity_corrections") or {}
    buildings = payload.get("shared_buildings") or {}
    manual_by_tag = payload.get("manual_assignments") or {}
    removed = set(payload.get("removed_tag_ids") or [])
    floor_records = [row for row in floor_records if str(row.get("tag_id")) not in removed]
    units = [row for row in unit_records if str(row.get("tag_id")) not in removed]

    summary_rows = build_shared_summary(floor_records, corrections, buildings)
    floor_summary = summary_pairs(summary_rows, quantity_key="Calculated Qty", preserve_names=True)
    plans = sorted({label_of(unit) for unit in units}, key=natural_key)
    unit_summary = summary_pairs(build_summary(units, {}, "unit"), preserve_names=False)
    unit_names = {label_of(unit) for unit in units}
    unit_names.update(str(plan) for plan in payload.get("manual_plan_names", []) if str(plan).strip())
    plans = sorted(unit_names, key=natural_key)

    unit_cards, _pool = parents(floor_summary, plans)
    assigned = {card["unit"]: [kid["tag"] for kid in card["kids"]] for card in unit_cards}
    manual: list[str] = []
    normalized_to_tag = {str(tag).strip(): str(tag) for tag, _qty in floor_summary}
    renamed_tags = {str(row.get("original_unit") or "").strip(): label_of(row)
                    for row in floor_records if str(row.get("original_unit") or "").strip()}
    for tag, plan in manual_by_tag.items():
        requested_tag = str(tag).strip()
        tag_name = normalized_to_tag.get(requested_tag) or normalized_to_tag.get(renamed_tags.get(requested_tag, ""))
        plan_name = str(plan or "").strip()
        if not tag_name:
            continue
        for current_plan in assigned:
            assigned[current_plan] = [name for name in assigned[current_plan] if str(name).strip() != tag_name.strip()]
        if plan_name and plan_name != UNASSIGNED and plan_name in assigned:
            assigned[plan_name].append(tag_name)
            manual.append(tag_name)

    rows = merged_rows(floor_summary, assigned, manual)
    totals = matching_totals(rows)
    return {"rows": rows, "totals": totals, "floor_summary": floor_summary,
            "unit_summary": unit_summary, "plans": plans,
            "summary_rows": summary_rows}


@app.post("/api/v1/documents/{document_id}/matching/step-7")
def calculate_step7(document_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    document = _session(document_id)
    return _step7_data(document, payload)


@app.post("/api/v1/documents/{document_id}/matching/export.xlsx")
def export_step7_xlsx(document_id: str, payload: dict[str, Any]) -> Response:
    document = _session(document_id)
    result = _step7_data(document, payload)
    floor_records = payload.get("floor_records") or []
    unit_records = payload.get("unit_records") or []
    sheet_of = {number: str(document.sheets.get(number, {}).get("sheet") or "")
                for number in range(1, document.page_count + 1)}
    workbook = build_xlsx(floor_records, unit_records, result["rows"], sheet_of,
                          result["floor_summary"], result["unit_summary"])
    filename = (document.filename.rsplit(".", 1)[0] or "unit-matrix") + "-unit-matrix.xlsx"
    return Response(workbook,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
