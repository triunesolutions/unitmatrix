export type PageMetadata = {
  page_number: number;
  title: string;
  sheet: { sheet: string; discipline: string; series: string; mechanical: boolean };
  width: number;
  height: number;
};

export type UploadedDocument = {
  document_id: string;
  filename: string;
  page_count: number;
  pages: PageMetadata[];
};

export type DetectionRecord = {
  page: number;
  unit: string;
  original_unit?: string;
  tag_id: string;
  x: number;
  y: number;
  w: number;
  h: number;
  [key: string]: unknown;
};

export type PageSuggestions = { pages: Record<string, number> };
export type DetectionResponse = { pages: number[]; records: DetectionRecord[] };
export type Step7Row = { tag: string; unit: string; qty: number | ""; merged: number | ""; manual: boolean };
export type Step7Result = { rows: Step7Row[]; totals: { qty: number; merged: number }; floor_summary: [string, number][]; unit_summary: [string, number][]; plans: string[]; summary_rows: Record<string, unknown>[] };
export type Step7Payload = { floor_records: DetectionRecord[]; unit_records: DetectionRecord[]; manual_assignments: Record<string, string>; quantity_corrections: Record<string, number>; shared_buildings?: Record<string, string[]>; manual_plan_names?: string[]; removed_tag_ids?: string[]; automatic_matching?: boolean };

const API_BASE = import.meta.env.VITE_UNIT_MATRIX_API ?? "http://127.0.0.1:8000";

export async function checkApi(): Promise<boolean> {
  try {
    const response = await fetch(`${API_BASE}/api/v1/health`);
    return response.ok;
  } catch {
    return false;
  }
}

export async function uploadAndScan(file: File): Promise<UploadedDocument> {
  const response = await fetch(`${API_BASE}/api/v1/documents`, {
    method: "POST",
    headers: {
      "Content-Type": "application/pdf",
      "X-File-Name": encodeURIComponent(file.name),
    },
    body: file,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? `PDF upload failed (${response.status}).`);
  }
  return response.json() as Promise<UploadedDocument>;
}

async function apiJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? `Request failed (${response.status}).`);
  }
  return response.json() as Promise<T>;
}

export function getPageSuggestions(documentId: string, workflow: "floor-plan" | "unit-label"): Promise<PageSuggestions> {
  return apiJson(`/api/v1/documents/${encodeURIComponent(documentId)}/${workflow}/pages`);
}

export function runDetection(documentId: string, workflow: "floor-plan" | "unit-label", pageNumbers: number[]): Promise<DetectionResponse> {
  return apiJson(`/api/v1/documents/${encodeURIComponent(documentId)}/${workflow}/detect`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ page_numbers: pageNumbers }),
  });
}

export function calculateStep7(documentId: string, payload: Step7Payload): Promise<Step7Result> {
  return apiJson(`/api/v1/documents/${encodeURIComponent(documentId)}/matching/step-7`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  });
}

export async function exportStep7Xlsx(documentId: string, payload: Step7Payload): Promise<Blob> {
  const response = await fetch(`${API_BASE}/api/v1/documents/${encodeURIComponent(documentId)}/matching/export.xlsx`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? `Excel export failed (${response.status}).`);
  }
  return response.blob();
}
