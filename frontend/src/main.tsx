import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowDownToLine, ArrowLeft, CircleHelp, Cloud, FileText, TextCursorInput, Trash2,
  FolderOpen, Hand, Layers3, ListChecks, MousePointer2, PanelLeftClose,
  PanelRightClose, Plus, Search, Settings2, SquareDashedMousePointer, Grid2X2,
  ZoomIn, ZoomOut, X, RotateCw, Columns2, Rows2, Maximize2, Undo2, Redo2, ChevronsLeft, Ruler,
} from "lucide-react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { calculateStep7, checkApi, exportStep7Xlsx, getPageSuggestions, runDetection, uploadAndScan, type DetectionRecord, type Step7Payload, type Step7Result, type UploadedDocument } from "./api";
import "./styles.css";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

type FitMode = "width" | "page";
type Tool = "select" | "pan" | "count" | "measure" | "textselect" | "add-tag";
type ViewState = { page: number; zoom: number; fit: FitMode; rotation: number };
type WorkspaceDocument = UploadedDocument & {
  file: File;
  scaleIdentity: string;
  previewUrl: string;
  pdf: pdfjs.PDFDocumentProxy;
  marks: LocalMarkup[];
};
type LocalMarkup = {
  id: string;
  subject: string;
  type: "Count" | "Length";
  page: number;
  x: number;
  y: number;
  w: number;
  h: number;
  quantity: number;
  lengthInches?: number;
  recordKind?: "floor-plan" | "unit-label";
  source?: "Manual";
};
type PageScale = { factor: number; label: string; yFactor?: number; precision: number; preset: string; custom?: { paperLength: string; paperUnit: string; realLength: string; realUnit: string; yRealLength: string; separateY: boolean } };
type SelectedObject = `markup:${string}` | `detection:${string}`;
type DetectionReview = { status: string; correctedUnit: string; building?: string; floor?: string };
type Step7DisplayRow = {
  sourceRow: Step7Result["rows"][number];
  plan: string;
  records: DetectionRecord[];
  planMergeQty: number | "";
};

const initialView = (): ViewState => ({ page: 1, zoom: 1, fit: "width", rotation: 0 });
const scaleStorageKey = (identity: string) => identity;
const pageScaleKey = (doc: WorkspaceDocument, page: number) => `${scaleStorageKey(doc.scaleIdentity)}:${page}`;

function PageThumbnail({ pdf, pageNumber, active, title, onClick, selectable = false, checked = false, suggestionCount, onToggle }: {
  pdf: pdfjs.PDFDocumentProxy; pageNumber: number; active: boolean; title: string; onClick: () => void;
  selectable?: boolean; checked?: boolean; suggestionCount?: number; onToggle?: () => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    let cancelled = false;
    let task: pdfjs.RenderTask | undefined;
    void pdf.getPage(pageNumber).then((page) => {
      if (cancelled || !canvasRef.current) return;
      const viewport = page.getViewport({ scale: 0.19 });
      const canvas = canvasRef.current;
      const context = canvas.getContext("2d");
      if (!context) return;
      canvas.width = Math.ceil(viewport.width);
      canvas.height = Math.ceil(viewport.height);
      task = page.render({ canvasContext: context, viewport });
      return task.promise.catch(() => undefined);
    });
    return () => { cancelled = true; task?.cancel(); };
  }, [pdf, pageNumber]);
  return <div className={`thumb-card ${active ? "active" : ""}`} aria-current={active ? "page" : undefined}>
    <button className="thumb-open" onClick={onClick} aria-label={`View page ${pageNumber}`}>
      <span className="thumb-canvas"><canvas ref={canvasRef} /></span>
      <span className="thumb-number">Page {pageNumber}{suggestionCount === undefined ? "" : ` Ã‚Â· ${suggestionCount} suggested`}</span>
      <span className="thumb-title">{title || `Page ${pageNumber}`}</span>
    </button>
    {selectable && <label className="thumb-select"><input type="checkbox" checked={checked} onChange={onToggle} aria-label={`Select page ${pageNumber} for detection`}/><span>Detect</span></label>}
  </div>;
}

type PdfPaneProps = {
  doc: WorkspaceDocument; view: ViewState; pane: "primary" | "secondary" | "tertiary" | "quaternary"; tool: Tool;
  selectedMarkId: string | null; selectedObjects: SelectedObject[]; scaleFactor?: number; scaleYFactor?: number; scalePrecision?: number; onView: (next: Partial<ViewState>) => void;
  detectionRecords?: DetectionRecord[]; selectedDetectionId?: string | null; manualVisible?: boolean; onDetectionSelect?: (record: DetectionRecord, additive?: boolean) => void;
  onSelectionChange: (objects: SelectedObject[], additive: boolean) => void;
  onAddMarkup: (markup: Omit<LocalMarkup, "id">) => void; onSelectMarkup: (id: string | null, additive?: boolean) => void; onMarkupContext?: (id: string, x: number, y: number) => void;
  onAddTagLocation?: (location: { page: number; x: number; y: number }) => void;
  onTool: (tool: Tool) => void;
  onActivate?: () => void;
  syncScrollTo?: { x: number; y: number } | null; onScrollRatio?: (position: { x: number; y: number }) => void;
  continuous?: boolean;
};

function PdfPane(props: PdfPaneProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!props.continuous || !containerRef.current) return;
    const page = containerRef.current.querySelector<HTMLElement>(`[data-page="${props.view.page}"]`);
    if (page) containerRef.current.scrollTop += page.getBoundingClientRect().top - containerRef.current.getBoundingClientRect().top;
  }, [props.continuous, props.view.page, props.view.zoom]);
  if (!props.continuous) return <PdfPagePane {...props}/>;
  function handleScroll(event: React.UIEvent<HTMLDivElement>) {
    const container = event.currentTarget;
    const pages = Array.from(container.querySelectorAll<HTMLElement>("[data-page]"));
    const top = container.getBoundingClientRect().top;
    const visible = pages.find(page => page.getBoundingClientRect().bottom > top + 1) ?? pages[pages.length - 1];
    const pageNumber = Number(visible?.dataset.page);
    if (pageNumber && pageNumber !== props.view.page) props.onView({ page: pageNumber });
    props.onScrollRatio?.({ x: 0, y: container.scrollHeight > container.clientHeight ? container.scrollTop / (container.scrollHeight - container.clientHeight) : 0 });
  }
  return <div className="pdf-continuous-stack" ref={containerRef} onScroll={handleScroll}>
    {Array.from({ length: props.doc.page_count }, (_, index) => index + 1).map(page => <div className="continuous-page" data-page={page} key={`${props.pane}-${props.doc.document_id}-${page}`}><PdfPagePane {...props} view={{ ...props.view, page }} onView={next => props.onView({ ...next, page })}/></div>)}
  </div>;
}

function PdfPagePane({ doc, view, pane, tool, selectedMarkId, selectedObjects, scaleFactor, scaleYFactor, scalePrecision = 2, detectionRecords = [], selectedDetectionId, manualVisible = true, onDetectionSelect, onSelectionChange, onView, onAddMarkup, onSelectMarkup, onAddTagLocation, onTool, onActivate, syncScrollTo, onScrollRatio, onMarkupContext }: PdfPaneProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textLayerRef = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ width: 800, height: 600 });
  const [viewport, setViewport] = useState<pdfjs.PageViewport | null>(null);
  const [renderError, setRenderError] = useState("");
  const [textUnavailable, setTextUnavailable] = useState(false);
  const [selectionBox, setSelectionBox] = useState<{ left: number; top: number; width: number; height: number } | null>(null);
  const gesture = useRef<{ kind: Tool; startX: number; startY: number; lastX: number; lastY: number } | null>(null);
  const wheelAnchor = useRef<{ pageX: number; pageY: number; clientX: number; clientY: number } | null>(null);
  const lastZoom = useRef(view.zoom);

  useEffect(() => {
    if (lastZoom.current !== view.zoom && !wheelAnchor.current && viewport && scrollRef.current && canvasRef.current) {
      const scroller = scrollRef.current;
      const rect = canvasRef.current.getBoundingClientRect();
      const clientX = rect.left + scroller.clientWidth / 2;
      const clientY = rect.top + scroller.clientHeight / 2;
      const [pageX, pageY] = viewport.convertToPdfPoint(clientX - rect.left, clientY - rect.top);
      wheelAnchor.current = { pageX, pageY, clientX, clientY };
    }
    lastZoom.current = view.zoom;
  }, [view.zoom]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const update = () => setBox({ width: Math.max(220, el.clientWidth - 28), height: Math.max(180, el.clientHeight - 28) });
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    let cancelled = false;
    let task: pdfjs.RenderTask | undefined;
    setRenderError("");
    void doc.pdf.getPage(view.page).then((page) => {
      if (cancelled || !canvasRef.current || !scrollRef.current) return;
      const natural = page.getViewport({ scale: 1, rotation: (page.rotate + view.rotation) % 360 });
      const base = view.fit === "width"
        ? box.width / natural.width
        : Math.min(box.width / natural.width, box.height / natural.height);
      const scale = Math.max(0.1, Math.min(5, base * view.zoom));
      const nextViewport = page.getViewport({ scale, rotation: (page.rotate + view.rotation) % 360 });
      const canvas = canvasRef.current;
      const context = canvas.getContext("2d");
      if (!context) return;
      const ratio = window.devicePixelRatio || 1;
      canvas.width = Math.ceil(nextViewport.width * ratio);
      canvas.height = Math.ceil(nextViewport.height * ratio);
      canvas.style.width = `${nextViewport.width}px`;
      canvas.style.height = `${nextViewport.height}px`;
      setViewport(nextViewport);
      task = page.render({ canvasContext: context, viewport: nextViewport, transform: ratio === 1 ? undefined : [ratio, 0, 0, ratio, 0, 0] });
      if (wheelAnchor.current) {
        const anchor = wheelAnchor.current;
        wheelAnchor.current = null;
        void task.promise.then(() => requestAnimationFrame(() => {
          const scroller = scrollRef.current;
          const renderedCanvas = canvasRef.current;
          if (!scroller || !renderedCanvas) return;
          const scrollRect = scroller.getBoundingClientRect();
          const canvasRect = renderedCanvas.getBoundingClientRect();
          const [pageX, pageY] = nextViewport.convertToViewportPoint(anchor.pageX, anchor.pageY);
          const pageOriginX = canvasRect.left - scrollRect.left + scroller.scrollLeft;
          const pageOriginY = canvasRect.top - scrollRect.top + scroller.scrollTop;
          scroller.scrollLeft = Math.max(0, pageOriginX + pageX - (anchor.clientX - scrollRect.left));
          scroller.scrollTop = Math.max(0, pageOriginY + pageY - (anchor.clientY - scrollRect.top));
        })).catch(() => undefined);
      }
      return task.promise.catch((error: unknown) => {
        if (!cancelled && !(error instanceof Error && error.name === "RenderingCancelledException")) setRenderError("Could not render this PDF page.");
      });
    }).catch(() => { if (!cancelled) setRenderError("Could not open this PDF page."); });
    return () => { cancelled = true; task?.cancel(); };
  }, [doc.pdf, view.page, view.zoom, view.fit, view.rotation, box.width, box.height]);

  useEffect(() => {
    const container = textLayerRef.current;
    if (!container || !viewport || tool !== "textselect") return;
    let cancelled = false;
    let layer: pdfjs.TextLayer | undefined;
    container.replaceChildren();
    setTextUnavailable(false);
    void doc.pdf.getPage(view.page).then(page => page.getTextContent()).then(content => {
      if (cancelled) return;
      if (!content.items.length) { setTextUnavailable(true); return; }
      layer = new pdfjs.TextLayer({ textContentSource: content, container, viewport });
      return layer.render();
    }).catch(() => { if (!cancelled) setTextUnavailable(true); });
    return () => { cancelled = true; layer?.cancel(); container.replaceChildren(); };
  }, [doc.pdf, view.page, viewport, tool]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el || !syncScrollTo) return;
    el.scrollLeft = syncScrollTo.x * Math.max(0, el.scrollWidth - el.clientWidth);
    el.scrollTop = syncScrollTo.y * Math.max(0, el.scrollHeight - el.clientHeight);
  }, [syncScrollTo, box.width, box.height, view.page, view.zoom, view.rotation]);

  function toPagePoint(clientX: number, clientY: number) {
    if (!viewport || !scrollRef.current) return { x: 0, y: 0 };
    const rect = canvasRef.current!.getBoundingClientRect();
    const viewX = clientX - rect.left;
    const viewY = clientY - rect.top;
    const [pdfX, pdfY] = viewport.convertToPdfPoint(viewX, viewY);
    const meta = doc.pages[view.page - 1];
    return { x: pdfX, y: meta.height - pdfY };
  }

  function pagePointToView(x: number, y: number) {
    if (!viewport) return [0, 0] as [number, number];
    const meta = doc.pages[view.page - 1];
    return viewport.convertToViewportPoint(x, meta.height - y);
  }

  function pointerDown(event: React.PointerEvent<HTMLDivElement>) {
    if (tool === "textselect") return;
    if (tool === "add-tag") { const point = toPagePoint(event.clientX, event.clientY); onAddTagLocation?.({ page: view.page, ...point }); return; }
    if (tool === "pan") {
      event.preventDefault();
      gesture.current = { kind: tool, startX: event.clientX, startY: event.clientY, lastX: event.clientX, lastY: event.clientY };
      event.currentTarget.setPointerCapture(event.pointerId);
      return;
    }
    if (tool === "count" || tool === "measure") {
      const p = toPagePoint(event.clientX, event.clientY);
      gesture.current = { kind: tool, startX: p.x, startY: p.y, lastX: event.clientX, lastY: event.clientY };
      event.currentTarget.setPointerCapture(event.pointerId);
      return;
    }
    const p = toPagePoint(event.clientX, event.clientY);
    gesture.current = { kind: "select", startX: p.x, startY: p.y, lastX: event.clientX, lastY: event.clientY };
    (gesture.current as typeof gesture.current & { additive?: boolean }).additive = event.shiftKey;
    setSelectionBox(null);
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function pointerMove(event: React.PointerEvent<HTMLDivElement>) {
    const current = gesture.current;
    if (!current) return;
    if (current.kind === "select") {
      const rect = canvasRef.current?.getBoundingClientRect();
      if (rect) setSelectionBox({ left: Math.min(current.lastX, event.clientX) - rect.left, top: Math.min(current.lastY, event.clientY) - rect.top, width: Math.abs(event.clientX - current.lastX), height: Math.abs(event.clientY - current.lastY) });
      return;
    }
    if (current.kind !== "pan" || !scrollRef.current) return;
    scrollRef.current.scrollLeft -= event.clientX - current.lastX;
    scrollRef.current.scrollTop -= event.clientY - current.lastY;
    current.lastX = event.clientX;
    current.lastY = event.clientY;
  }

  function pointerUp(event: React.PointerEvent<HTMLDivElement>) {
    const current = gesture.current;
    gesture.current = null;
    if (!current || current.kind === "pan") return;
    const end = toPagePoint(event.clientX, event.clientY);
    if (current.kind === "select") {
      setSelectionBox(null);
      const x0 = Math.min(current.startX, end.x); const x1 = Math.max(current.startX, end.x);
      const y0 = Math.min(current.startY, end.y); const y1 = Math.max(current.startY, end.y);
      const dragged = Math.hypot(event.clientX - current.lastX, event.clientY - current.lastY) > 4;
      const hits: SelectedObject[] = dragged ? [
        ...doc.marks.filter(mark => mark.page === view.page && Math.min(mark.x, mark.x + mark.w) <= x1 && Math.max(mark.x, mark.x + mark.w) >= x0 && Math.min(mark.y, mark.y + mark.h) <= y1 && Math.max(mark.y, mark.y + mark.h) >= y0).map(mark => `markup:${mark.id}` as const),
        ...detectionRecords.filter(record => record.page === view.page && record.x <= x1 && record.x + record.w >= x0 && record.y <= y1 && record.y + record.h >= y0).map(record => `detection:${record.tag_id}` as const),
      ] : [];
      onSelectionChange(hits, Boolean((current as typeof current & { additive?: boolean }).additive));
      return;
    }
    if (current.kind === "count") {
      const size = 18 / Math.max(0.1, viewport?.scale ?? 1);
      onAddMarkup({ subject: `Count ${doc.marks.filter(m => m.type === "Count" && m.page === view.page).length + 1}`, type: "Count", page: view.page, x: current.startX - size / 2, y: current.startY - size / 2, w: size, h: size, quantity: 1 });
      return;
    }
    const dx = end.x - current.startX;
    const dy = end.y - current.startY;
    const points = Math.hypot(dx, dy);
    if (points < 2) return;
    const measuredLength = scaleFactor ? Math.hypot(dx / 72 * scaleFactor, dy / 72 * (scaleYFactor ?? scaleFactor)) : undefined;
    onAddMarkup({ subject: `Length ${doc.marks.filter(m => m.type === "Length" && m.page === view.page).length + 1}`, type: "Length", page: view.page, x: current.startX, y: current.startY, w: dx, h: dy, quantity: 1, ...(measuredLength !== undefined ? { lengthInches: measuredLength } : {}) });
  }

  const visibleMarks = manualVisible ? doc.marks.filter(mark => mark.page === view.page) : [];
  const visibleDetections = detectionRecords.filter(record => record.page === view.page);
  const marksSvg = viewport && visibleMarks.map(mark => {
    const corners = [pagePointToView(mark.x, mark.y), pagePointToView(mark.x + mark.w, mark.y), pagePointToView(mark.x, mark.y + mark.h), pagePointToView(mark.x + mark.w, mark.y + mark.h)];
    const xs = corners.map(p => p[0]); const ys = corners.map(p => p[1]);
    const x = Math.min(...xs); const y = Math.min(...ys); const width = Math.max(12, Math.max(...xs) - x); const height = Math.max(12, Math.max(...ys) - y);
    const selected = mark.id === selectedMarkId || selectedObjects.includes(`markup:${mark.id}`);
    return <g key={mark.id} className="markup-hit" onContextMenu={event => { event.preventDefault(); event.stopPropagation(); onMarkupContext?.(mark.id, event.clientX, event.clientY); }} onPointerDown={event => { if (tool === "pan" || tool === "textselect") return; event.stopPropagation(); onSelectMarkup(mark.id, event.shiftKey); onTool("select"); }}>
      {mark.type === "Count" ? <><circle cx={x + width / 2} cy={y + height / 2} r={11} fill={selected ? "#fff2c8" : "#e4f2ff"} stroke={selected ? "#d18019" : "#1b75a5"} strokeWidth="2"/><text x={x + width / 2} y={y + height / 2 + 3.5} textAnchor="middle" fontSize="9" fill="#23465d">{mark.quantity}</text></> : <><line x1={corners[0][0]} y1={corners[0][1]} x2={corners[3][0]} y2={corners[3][1]} stroke="#d2791d" strokeWidth="3"/><text x={x + 4} y={y - 5} fontSize="10" fill="#8b4e0c">{mark.lengthInches === undefined ? "Scale not set" : `${mark.lengthInches.toFixed(scalePrecision)} in`}</text></>}
      {selected && <rect x={x - 5} y={y - 5} width={width + 10} height={height + 10} fill="none" stroke="#d18019" strokeDasharray="4 3"/>}
    </g>;
  });
  const detectionSvg = viewport && visibleDetections.map(record => {
    const [x, y] = pagePointToView(record.x + record.w / 2, record.y + record.h / 2);
    const selected = record.tag_id === selectedDetectionId || selectedObjects.includes(`detection:${record.tag_id}`);
    const originalName = String(record.original_unit ?? record.unit ?? "Tag").trim() || "Tag";
    const correctedName = String(record.unit ?? "").trim();
    const hasCorrection = correctedName.length > 0 && correctedName !== originalName;
    const originalLabel = hasCorrection ? `Original: ${originalName}` : originalName;
    const correctedLabel = hasCorrection ? `Corrected: ${correctedName}` : "";
    const labelPadding = 8;
    const originalLabelWidth = Math.max(30, originalLabel.length * 6.7 + labelPadding * 2);
    const correctedLabelWidth = hasCorrection ? Math.max(30, correctedLabel.length * 6.7 + labelPadding * 2) : 0;
    const labelHeight = 24;
    const correctedLabelX = 20 + originalLabelWidth + 4;
    return <g key={record.tag_id} className="markup-hit detection-marker" transform={`translate(${x} ${y}) scale(${viewport?.scale ?? 1})`} onPointerDown={event => { if (tool === "pan" || tool === "textselect") return; event.stopPropagation(); onDetectionSelect?.(record, event.shiftKey); onTool("select"); }}>
      <title>{hasCorrection ? `Original: ${originalName} | Corrected: ${correctedName}` : originalName}</title>
      {selected && <rect x="-12" y="-12" width="24" height="24" fill="none" stroke="#202833" strokeWidth="1" strokeDasharray="3 2" vectorEffect="non-scaling-stroke"/>}
      <line className="detection-leader" x1="9" y1="0" x2="20" y2="0"/>
      <rect className={`detection-square ${selected ? "selected" : ""}`} x="-9" y="-9" width="18" height="18"/>
      <rect className="detection-label-backing" x="20" y={-labelHeight / 2} width={originalLabelWidth} height={labelHeight} rx="3"/>
      <text className={`detection-label ${hasCorrection ? "detection-label-original" : ""}`} x={20 + labelPadding} y="4">{originalLabel}</text>
      {hasCorrection && <>
        <rect className="detection-label-backing detection-label-corrected" x={correctedLabelX} y={-labelHeight / 2} width={correctedLabelWidth} height={labelHeight} rx="3"/>
        <text className="detection-label detection-label-corrected-text" x={correctedLabelX + labelPadding} y="4">{correctedLabel}</text>
      </>}
    </g>;
  });

  return <div className={`pdf-pane ${pane}-pdf-pane`} onPointerDownCapture={onActivate}>
    <div ref={scrollRef} className={`pdf-scroll ${tool === "pan" ? "pan-active" : ""} ${tool === "add-tag" ? "add-tag-active" : ""}`} onWheel={event => {
      if (!canvasRef.current || !viewport) return;
      event.preventDefault();
      const rect = canvasRef.current.getBoundingClientRect();
      const [pageX, pageY] = viewport.convertToPdfPoint(event.clientX - rect.left, event.clientY - rect.top);
      const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
      const nextZoom = Math.max(.35, Math.min(4, view.zoom * factor));
      if (nextZoom !== view.zoom) {
        wheelAnchor.current = { pageX, pageY, clientX: event.clientX, clientY: event.clientY };
        onView({ zoom: nextZoom });
      }
    }} onScroll={event => {
      const el = event.currentTarget; const x = el.scrollWidth > el.clientWidth ? el.scrollLeft / (el.scrollWidth - el.clientWidth) : 0; const y = el.scrollHeight > el.clientHeight ? el.scrollTop / (el.scrollHeight - el.clientHeight) : 0;
      onScrollRatio?.({ x, y });
    }}>
      <div className="pdf-page-wrap" style={{ width: viewport?.width, height: viewport?.height }} onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp}>
        <canvas ref={canvasRef} className="pdf-page-canvas" />
        <div ref={textLayerRef} className={`textLayer pdf-text-layer ${tool === "textselect" ? "text-select-active" : ""}`} aria-hidden={tool !== "textselect"}/>
        {viewport && <svg className="pdf-markup-layer" width={viewport.width} height={viewport.height} style={{ width: viewport.width, height: viewport.height }}>{detectionSvg}{marksSvg}</svg>}
        {selectionBox && <div className="pdf-selection-rectangle" style={selectionBox} aria-hidden="true"/>}
      </div>
      {tool === "textselect" && textUnavailable && <div className="pdf-render-error">This page has no selectable PDF text. Scanned pages require OCR.</div>}
      {renderError && <div className="pdf-render-error">{renderError}</div>}
    </div>
  </div>;
}

function App() {
  const fileInput = useRef<HTMLInputElement>(null);
  const markupUndo = useRef<Array<{ documentId: string; marks: LocalMarkup[] }>>([]);
  const markupRedo = useRef<Array<{ documentId: string; marks: LocalMarkup[] }>>([]);
  const detectionDeleteUndo = useRef<Array<{ documentId: string; tagIds: string[] }>>([]);
  const undoHistoryOrder = useRef<Array<{ documentId: string; kind: "markup" | "detection" }>>([]);
  const [apiOnline, setApiOnline] = useState(false);
  const [documents, setDocuments] = useState<WorkspaceDocument[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [secondaryId, setSecondaryId] = useState<string | null>(null);
  const [primaryView, setPrimaryView] = useState<ViewState>(initialView);
  const [pageScales, setPageScales] = useState<Record<string, PageScale>>({});
  const [scaleDialogOpen, setScaleDialogOpen] = useState(false);
  const [scaleScope, setScaleScope] = useState("Current Page");
  const [customPageRange, setCustomPageRange] = useState("");
  const [scalePreset, setScalePreset] = useState("1/8\" = 1'-0\"");
  const [paperLength, setPaperLength] = useState("1");
  const [realLength, setRealLength] = useState("1");
  const [paperUnit, setPaperUnit] = useState("in");
  const [realUnit, setRealUnit] = useState("ft");
  const [separateY, setSeparateY] = useState(false);


  const [yRealLength, setYRealLength] = useState("1");

  const [scalePrecision, setScalePrecision] = useState(2);
  const [pageSizeUnit, setPageSizeUnit] = useState<"in" | "mm">("in");
  const [pageInput, setPageInput] = useState("1");
  const [secondaryView, setSecondaryView] = useState<ViewState>(initialView);
  const [splitMode, setSplitMode] = useState<"single" | "vertical" | "horizontal" | "quad">("single");
  const [continuousView, setContinuousView] = useState(false);
  const [tertiaryView, setTertiaryView] = useState<ViewState>(initialView);
  const [quaternaryView, setQuaternaryView] = useState<ViewState>(initialView);
  const [activePane, setActivePane] = useState(0);
  const [activeTool, setActiveTool] = useState<Tool>("select");
  const [error, setError] = useState("");
  const [activeNav, setActiveNav] = useState(() => {
    const savedPanel = sessionStorage.getItem("um-active-panel") || "Documents";
    return savedPanel === "Matching & Merging" || savedPanel === "Markups" ? "Documents" : savedPanel;
  });
  const [selectedMarkId, setSelectedMarkId] = useState<string | null>(null);
  const [selectedObjects, setSelectedObjects] = useState<SelectedObject[]>([]);
  const selectedObjectsRef = useRef<SelectedObject[]>([]);
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);
  const [pageSearch, setPageSearch] = useState("");
  const [floorSuggestions, setFloorSuggestions] = useState<Record<string, Record<string, number>>>({});
  const [unitSuggestions, setUnitSuggestions] = useState<Record<string, Record<string, number>>>({});
  const [floorSelection, setFloorSelection] = useState<Record<string, number[]>>({});
  const [unitSelection, setUnitSelection] = useState<Record<string, number[]>>({});
  const [floorRecords, setFloorRecords] = useState<Record<string, DetectionRecord[]>>({});
  const [unitRecords, setUnitRecords] = useState<Record<string, DetectionRecord[]>>({});
  const [activeWorkflow, setActiveWorkflow] = useState<"floor-plan" | "unit-label" | null>(null);
  const [selectedDetectionId, setSelectedDetectionId] = useState<string | null>(null);
  const [selectedDetectionDocId, setSelectedDetectionDocId] = useState<string | null>(null);
  const [workflowBusy, setWorkflowBusy] = useState(false);
  const [workflowError, setWorkflowError] = useState("");
  const [detectionReview, setDetectionReview] = useState<Record<string, DetectionReview>>({});
  const [detectionCorrections, setDetectionCorrections] = useState<Record<string, Partial<DetectionRecord>>>({});
  const [automaticMatchingRun, setAutomaticMatchingRun] = useState(false);
  const [selectedFloorMatchId, setSelectedFloorMatchId] = useState("");
  const [selectedUnitMatchId, setSelectedUnitMatchId] = useState("");
  const [confirmedByDocument, setConfirmedByDocument] = useState<Record<string, boolean>>({});
  const [step7Assignments, setStep7Assignments] = useState<Record<string, Record<string, string>>>({});
  const [step7QtyCorrections, setStep7QtyCorrections] = useState<Record<string, Record<string, number>>>({});
  const [pageBuildings, setPageBuildings] = useState<Record<string, Record<string, string[]>>>({});
  const [buildingConfigPage, setBuildingConfigPage] = useState(1);
  const [buildingConfigDrafts, setBuildingConfigDrafts] = useState<Record<string, string[]>>({});
  const [buildingNameInput, setBuildingNameInput] = useState("");
  const [step7Results, setStep7Results] = useState<Record<string, Step7Result>>({});
  const [step7Busy, setStep7Busy] = useState(false);
  const [step7Error, setStep7Error] = useState("");
  const [removedDetectionIds, setRemovedDetectionIds] = useState<Record<string, string[]>>({});
  const [addTagLocation, setAddTagLocation] = useState<{ documentId: string; page: number; x: number; y: number } | null>(null);
  const [addTagName, setAddTagName] = useState("");
  const [addTagKind, setAddTagKind] = useState<"floor-plan" | "unit-label">("floor-plan");
  const [pdfSearch, setPdfSearch] = useState("");
  const [pdfSearchResults, setPdfSearchResults] = useState<{ page: number; text: string }[]>([]);
  const [pdfSearchBusy, setPdfSearchBusy] = useState(false);
  const [showManualLayer, setShowManualLayer] = useState(true);
  const [showDetectionLayer, setShowDetectionLayer] = useState(true);
  const [leftPanelWidth, setLeftPanelWidth] = useState(() => Number(sessionStorage.getItem("um-left-width")) || (window.innerWidth < 1280 ? 210 : 255));
  const [leftPanelOpen, setLeftPanelOpen] = useState(true);
  const [markupsHeight, setMarkupsHeight] = useState(() => Math.max(180, Number(sessionStorage.getItem("um-markups-height")) || 200));
  const [markupsOpen, setMarkupsOpen] = useState(true);
  const [matchingHeight, setMatchingHeight] = useState(() => Math.max(260, Number(sessionStorage.getItem("um-matching-height")) || Math.round(window.innerHeight * .66)));
  const [matchingFullScreen, setMatchingFullScreen] = useState(false);
  const [bottomWorkspaceTab, setBottomWorkspaceTab] = useState<"markups" | "matching" | "shared-building">("markups");
  const [splitRatio, setSplitRatio] = useState(.5);
  const [syncPage, setSyncPage] = useState(false);
  const [syncZoom, setSyncZoom] = useState(false);
  const [markupSearch, setMarkupSearch] = useState("");
  const [markupTypeFilter, setMarkupTypeFilter] = useState("All");
  const [matchingSearch, setMatchingSearch] = useState("");
  const [matchingCategory, setMatchingCategory] = useState("All");
  const [expandedMatchingTags, setExpandedMatchingTags] = useState<Record<string, boolean>>({});
  const [visibleColumns, setVisibleColumns] = useState<string[]>(["Subject", "Type", "Page", "Model", "Quantity", "Measurement", "Source", "Status"]);
  const [menuOpen, setMenuOpen] = useState<string | null>(null);
  const [contextMarkup, setContextMarkup] = useState<{ id: string; x: number; y: number } | null>(null);
  const [syncScroll, setSyncScroll] = useState(false);
  const [syncScrollPosition, setSyncScrollPosition] = useState<{ x: number; y: number } | null>(null);
  const [copiedMarkup, setCopiedMarkup] = useState<LocalMarkup | null>(null);

  const activeDoc = documents.find(doc => doc.document_id === activeId) ?? null;
  const secondDoc = documents.find(doc => doc.document_id === secondaryId) ?? activeDoc;
  const toolbarView = activePane === 1 ? secondaryView : activePane === 2 ? tertiaryView : activePane === 3 ? quaternaryView : primaryView;
  const toolbarDoc = activePane === 1 ? secondDoc : activeDoc;
  const toolbarScale = toolbarDoc ? pageScales[pageScaleKey(toolbarDoc, toolbarView.page)] : undefined;
  const recordStorageKey = (identity: string | undefined, tagId: string) => `${identity ?? "session"}:${tagId}`;
  useEffect(() => setPageInput(String(toolbarView.page)), [toolbarView.page, activePane]);
  useEffect(() => {
    const custom = toolbarScale?.custom;
    if (!toolbarScale) return;
    setScalePreset(toolbarScale.preset);
    if (custom) {
      setPaperLength(custom.paperLength); setPaperUnit(custom.paperUnit); setRealLength(custom.realLength); setRealUnit(custom.realUnit);
      setYRealLength(custom.yRealLength); setSeparateY(custom.separateY);
    }
    setScalePrecision(toolbarScale.precision);
  }, [toolbarScale]);
  const primaryScale = activeDoc ? pageScales[pageScaleKey(activeDoc, primaryView.page)] : undefined;
  const secondaryScale = secondDoc ? pageScales[pageScaleKey(secondDoc, secondaryView.page)] : undefined;
  const recordsForDocument = (documentId: string): DetectionRecord[] => {
    const identity = documents.find(doc => doc.document_id === documentId)?.scaleIdentity;
    return [
    ...(floorRecords[documentId] ?? []).map(record => ({ ...record, ...detectionCorrections[recordStorageKey(identity, record.tag_id)], original_unit: record.original_unit ?? record.unit, unit: detectionReview[recordStorageKey(identity, record.tag_id)]?.correctedUnit?.trim() || record.unit, record_kind: detectionCorrections[recordStorageKey(identity, record.tag_id)]?.record_kind ?? "floor-plan" })),
    ...(unitRecords[documentId] ?? []).map(record => ({ ...record, ...detectionCorrections[recordStorageKey(identity, record.tag_id)], original_unit: record.original_unit ?? record.unit, unit: detectionReview[recordStorageKey(identity, record.tag_id)]?.correctedUnit?.trim() || record.unit, record_kind: detectionCorrections[recordStorageKey(identity, record.tag_id)]?.record_kind ?? "unit-label" })),
  ].filter(record => !(removedDetectionIds[documentId] ?? []).includes(record.tag_id));
  };
  const detectionRecords = activeDoc ? recordsForDocument(activeDoc.document_id) : [];
  const secondDetectionRecords = secondDoc ? recordsForDocument(secondDoc.document_id) : [];
  const selectedMark = activeDoc?.marks.find(mark => mark.id === selectedMarkId) ?? null;
  const detectionDoc = documents.find(doc => doc.document_id === selectedDetectionDocId) ?? activeDoc;
  const selectedDetection = detectionDoc ? recordsForDocument(detectionDoc.document_id).find(record => record.tag_id === selectedDetectionId) ?? null : null;
  const selectedDetectionReview: Partial<DetectionReview> = selectedDetection ? detectionReview[recordStorageKey(detectionDoc?.scaleIdentity, selectedDetection.tag_id)] ?? {} : {};
  const selectedDetectionReviewKey = selectedDetection ? recordStorageKey(detectionDoc?.scaleIdentity, selectedDetection.tag_id) : "";
  const allMarks = activeDoc?.marks ?? [];
  const manualFloorTags = allMarks.filter(mark => mark.recordKind === "floor-plan");
  const manualUnitLabels = allMarks.filter(mark => mark.recordKind === "unit-label");
  const floorTagRecords = [...detectionRecords.filter(record => record.record_kind === "floor-plan"), ...manualFloorTags.map(mark => ({ ...mark, tag_id: mark.id, unit: mark.subject, record_kind: "floor-plan" }))] as DetectionRecord[];
  const unitLabelRecords = [...detectionRecords.filter(record => record.record_kind === "unit-label"), ...manualUnitLabels.map(mark => ({ ...mark, tag_id: mark.id, unit: mark.subject, record_kind: "unit-label" }))] as DetectionRecord[];
  const totalFloorPlanTags = floorTagRecords.length;
  const totalUnitLabels = unitLabelRecords.length;
  const totalRecords = totalFloorPlanTags + totalUnitLabels + allMarks.filter(mark => !mark.recordKind).length;
  const reviewFor = (record: DetectionRecord, identity = activeDoc?.scaleIdentity): Partial<DetectionReview> => detectionReview[recordStorageKey(identity, record.tag_id)] ?? {};
  const effectiveName = (record: DetectionRecord, identity = activeDoc?.scaleIdentity) => reviewFor(record, identity).correctedUnit?.trim() || String(record.unit ?? "").trim();
  const matchingAvailable = floorTagRecords.length > 0 && unitLabelRecords.length > 0;
  const step7Identity = activeDoc?.scaleIdentity ?? "";
  const matchesConfirmed = confirmedByDocument[step7Identity] ?? false;
  const setMatchesConfirmed = (confirmed: boolean) => setConfirmedByDocument(current => ({ ...current, [step7Identity]: confirmed }));
  const step7Manual = step7Assignments[step7Identity] ?? {};
  const step7Quantities = step7QtyCorrections[step7Identity] ?? {};
  const step7Buildings = pageBuildings[step7Identity] ?? {};
  const buildingConfigDraftKey = `${step7Identity}:${buildingConfigPage}`;
  const currentBuildingDraft = buildingConfigDrafts[buildingConfigDraftKey] ?? step7Buildings[String(buildingConfigPage)] ?? [];
  const configuredBuildingQuantities = Object.entries(step7Buildings).flatMap(([page, names]) => {
    const physicalQty = floorTagRecords.filter(record => Number(record.page) === Number(page)).length;
    return names.map(building => ({ page: Number(page), building, physicalQty }));
  });
  const floorPages = [...new Set(floorTagRecords.map(record => Number(record.page)).filter(Number.isFinite))].sort((a, b) => a - b);
  const step7PayloadJson = JSON.stringify({
    floor_records: floorTagRecords.map(record => ({ ...record, unit: effectiveName(record), original_unit: record.original_unit ?? record.unit })),
    unit_records: unitLabelRecords.map(record => ({ ...record, unit: effectiveName(record), original_unit: record.original_unit ?? record.unit })),
    manual_assignments: step7Manual,
    quantity_corrections: step7Quantities,
    shared_buildings: step7Buildings,
    manual_plan_names: unitLabelRecords.map(record => effectiveName(record)).filter(Boolean),
  } satisfies Step7Payload);
  const step7Result = step7Results[step7Identity];
  const backendFloorQuantityRows = (step7Result?.summary_rows ?? []).map(row => ({
    name: String(row.Name ?? ""),
    detectedQty: Number(row["Detected Qty"] ?? 0),
    calculatedQty: Number(row["Calculated Qty"] ?? 0),
  }));
  useEffect(() => {
    if (!floorPages.length) { setBuildingConfigPage(1); return; }
    const page = floorPages.includes(buildingConfigPage) ? buildingConfigPage : floorPages[0];
    if (page !== buildingConfigPage) setBuildingConfigPage(page);
    const key = `${step7Identity}:${page}`;
    setBuildingConfigDrafts(current => ({ ...current, [key]: [...(step7Buildings[String(page)] ?? [])] }));
  }, [step7Identity, buildingConfigPage, JSON.stringify(step7Buildings), JSON.stringify(floorPages)]);
  const step7QtyByTag = Object.fromEntries(step7Result?.floor_summary ?? []);
  const step7PlanByTag: Record<string, string> = {};
  if (step7Result) {
    let currentPlan = "(not placed)";
    for (const row of step7Result.rows) {
      if (row.unit) currentPlan = row.unit;
      if (row.tag) step7PlanByTag[row.tag] = currentPlan;
    }
  }
  const step7DisplayRows: Step7DisplayRow[] = (() => {
    if (!step7Result) return [];
    const rows: Step7DisplayRow[] = [];
    let currentPlan = "(not placed)";
    let currentMergeQty: number | "" = "";
    for (const sourceRow of step7Result.rows) {
      if (sourceRow.unit) {
        currentPlan = sourceRow.unit;
        currentMergeQty = sourceRow.merged;
      }
      if (!sourceRow.tag) continue;
      const plan = sourceRow.unit || currentPlan;
      const records = floorTagRecords.filter(record => effectiveName(record) === sourceRow.tag);
      const haystack = [sourceRow.tag, plan, ...records.flatMap(record => [
        record.page, record.tag_id, record.original_unit ?? record.unit,
      ])].join(" ").toLowerCase();
      const categoryMatches = matchingCategory === "All"
        || matchingCategory === "Assigned" && plan !== "(not placed)"
        || matchingCategory === "Not placed" && plan === "(not placed)"
        || matchingCategory === "Manual" && sourceRow.manual;
      if (!categoryMatches || !haystack.includes(matchingSearch.trim().toLowerCase())) continue;
      rows.push({ sourceRow, plan, records, planMergeQty: sourceRow.unit ? sourceRow.merged : currentMergeQty });
    }
    return rows;
  })();
  const workflowSuggestions = activeDoc ? (activeWorkflow === "floor-plan" ? floorSuggestions[activeDoc.document_id] : activeWorkflow === "unit-label" ? unitSuggestions[activeDoc.document_id] : undefined) : undefined;
  const workflowSelection = activeDoc ? (activeWorkflow === "floor-plan" ? floorSelection[activeDoc.document_id] ?? [] : activeWorkflow === "unit-label" ? unitSelection[activeDoc.document_id] ?? [] : []) : [];
  const workflowRecords = activeDoc ? (activeWorkflow === "floor-plan" ? floorRecords[activeDoc.document_id] ?? [] : activeWorkflow === "unit-label" ? unitRecords[activeDoc.document_id] ?? [] : []) : [];

  function changeSelection(objects: SelectedObject[], additive: boolean) {
    const next = additive ? [...selectedObjectsRef.current] : [];
    for (const object of objects) {
      const index = next.indexOf(object);
      if (additive && index >= 0) next.splice(index, 1);
      else if (index < 0) next.push(object);
    }
    selectedObjectsRef.current = next;
    setSelectedObjects(next);
    const selectedMarkup = next.find(item => item.startsWith("markup:"));
    setSelectedMarkId(selectedMarkup?.slice("markup:".length) ?? null);
    const selectedDetection = next.find(item => item.startsWith("detection:"))?.slice("detection:".length);
    setSelectedDetectionId(selectedDetection ?? null);
    if (selectedDetection) {
      const owner = documents.find(doc => recordsForDocument(doc.document_id).some(record => record.tag_id === selectedDetection));
      setSelectedDetectionDocId(owner?.document_id ?? null);
    } else setSelectedDetectionDocId(null);
  }
  function selectMarkup(id: string | null, additive = false) { changeSelection(id ? [`markup:${id}`] : [], additive); }

  useEffect(() => { sessionStorage.setItem("um-active-panel", activeNav); }, [activeNav]);

  useEffect(() => {
    if (bottomWorkspaceTab === "matching" || bottomWorkspaceTab === "shared-building") {
      const expandedHeight = Math.max(260, Math.min(window.innerHeight * .7, window.innerHeight - 190));
      setMatchingHeight(expandedHeight);
      sessionStorage.setItem("um-matching-height", String(expandedHeight));
    } else setMatchingFullScreen(false);
  }, [bottomWorkspaceTab]);

  function switchBottomWorkspace(tab: "markups" | "matching" | "shared-building") {
    setMarkupsOpen(true);
    setBottomWorkspaceTab(tab);
  }

  useEffect(() => {
    if (!activeDoc || !matchingAvailable || !apiOnline) return;
    let cancelled = false;
    setStep7Busy(true); setStep7Error("");
    void calculateStep7(activeDoc.document_id, JSON.parse(step7PayloadJson) as Step7Payload)
      .then(result => { if (!cancelled) setStep7Results(current => ({ ...current, [step7Identity]: result })); })
      .catch(cause => { if (!cancelled) setStep7Error(cause instanceof Error ? cause.message : "Could not calculate the Unit Matrix."); })
      .finally(() => { if (!cancelled) setStep7Busy(false); });
    return () => { cancelled = true; };
  }, [activeDoc?.document_id, matchingAvailable, apiOnline, step7Identity, step7PayloadJson]);

  useEffect(() => {
    for (const doc of documents) {
      try {
        localStorage.setItem(`um-workspace:v1:${doc.scaleIdentity}`, JSON.stringify({
          floorRecords: floorRecords[doc.document_id] ?? [], unitRecords: unitRecords[doc.document_id] ?? [],
          marks: doc.marks,
          detectionReview: Object.fromEntries(Object.entries(detectionReview).filter(([key]) => key.startsWith(`${doc.scaleIdentity}:`))),
          detectionCorrections: Object.fromEntries(Object.entries(detectionCorrections).filter(([key]) => key.startsWith(`${doc.scaleIdentity}:`))),
          removedDetectionIds: removedDetectionIds[doc.document_id] ?? [],
          assignments: step7Assignments[doc.scaleIdentity] ?? {},
          quantityCorrections: step7QtyCorrections[doc.scaleIdentity] ?? {},
          sharedBuildings: pageBuildings[doc.scaleIdentity] ?? {},
          automaticMatchingRun, matchesConfirmed: confirmedByDocument[doc.scaleIdentity] ?? false,
        }));
      } catch { setError("Workspace edits could not be saved in this browser's local storage."); }
    }
  }, [documents, floorRecords, unitRecords, detectionReview, detectionCorrections, removedDetectionIds, step7Assignments, step7QtyCorrections, pageBuildings, automaticMatchingRun, confirmedByDocument]);

  useEffect(() => {
    for (const doc of documents) {
      const prefix = `${scaleStorageKey(doc.scaleIdentity)}:`;
      const saved = Object.fromEntries(Object.entries(pageScales).filter(([key]) => key.startsWith(prefix)));
      if (Object.keys(saved).length) localStorage.setItem(`um-page-scales:${scaleStorageKey(doc.scaleIdentity)}`, JSON.stringify(saved));
    }
  }, [documents, pageScales]);

  useEffect(() => {
    if (!documents.length) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = "Workspace PDFs, detections, and manual edits are held in this browser session."; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [documents]);

  useEffect(() => {
    void checkApi().then(setApiOnline);
    const timer = window.setInterval(() => void checkApi().then(setApiOnline), 10000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => () => { documents.forEach(doc => { URL.revokeObjectURL(doc.previewUrl); void doc.pdf.destroy(); }); }, []);

  async function addFiles(files: FileList | File[]) {
    if (!files.length) return;
    setError("");
    try {
      for (const file of Array.from(files)) {
        if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) throw new Error(`${file.name} is not a PDF.`);
        const fileData = await file.arrayBuffer();
        const data = new Uint8Array(fileData);
        const scaleIdentity = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", fileData)), byte => byte.toString(16).padStart(2, "0")).join("");
        const [scan, pdf] = await Promise.all([uploadAndScan(file), pdfjs.getDocument({ data }).promise]);
        if (scan.page_count !== pdf.numPages) { await pdf.destroy(); throw new Error(`Page count mismatch for ${file.name}: API ${scan.page_count}, PDF viewer ${pdf.numPages}.`); }
        let savedWorkspace: Record<string, any> = {};
        try {
          const saved = localStorage.getItem(`um-workspace:v1:${scaleIdentity}`);
          if (saved) savedWorkspace = JSON.parse(saved) as Record<string, any>;
        } catch { setError("Saved workspace edits could not be restored."); }
        const restoredMarks = Array.isArray(savedWorkspace.marks) ? savedWorkspace.marks as LocalMarkup[] : [];
        const doc: WorkspaceDocument = { ...scan, file, scaleIdentity, pdf, previewUrl: URL.createObjectURL(file), marks: restoredMarks };
        try {
          const saved = localStorage.getItem(`um-page-scales:${scaleStorageKey(scaleIdentity)}`);
          if (saved) {
            const parsed = JSON.parse(saved) as Record<string, PageScale>;
            const restored = Object.fromEntries(Object.entries(parsed).filter(([key, scale]) => key.startsWith(`${scaleStorageKey(scaleIdentity)}:`) && Number.isFinite(scale.factor) && scale.factor > 0 && Number.isFinite(scale.precision)));
            setPageScales(current => ({ ...current, ...restored }));
          }
        } catch { setError("Saved page scale settings could not be restored."); }
        if (Array.isArray(savedWorkspace.floorRecords)) setFloorRecords(current => ({ ...current, [scan.document_id]: savedWorkspace.floorRecords as DetectionRecord[] }));
        if (Array.isArray(savedWorkspace.unitRecords)) setUnitRecords(current => ({ ...current, [scan.document_id]: savedWorkspace.unitRecords as DetectionRecord[] }));
        if (Array.isArray(savedWorkspace.removedDetectionIds)) setRemovedDetectionIds(current => ({ ...current, [scan.document_id]: savedWorkspace.removedDetectionIds as string[] }));
        if (savedWorkspace.detectionReview && typeof savedWorkspace.detectionReview === "object") setDetectionReview(current => ({ ...current, ...savedWorkspace.detectionReview }));
        if (savedWorkspace.detectionCorrections && typeof savedWorkspace.detectionCorrections === "object") setDetectionCorrections(current => ({ ...current, ...savedWorkspace.detectionCorrections }));
        if (savedWorkspace.assignments && typeof savedWorkspace.assignments === "object") setStep7Assignments(current => ({ ...current, [scaleIdentity]: savedWorkspace.assignments as Record<string, string> }));
        if (savedWorkspace.quantityCorrections && typeof savedWorkspace.quantityCorrections === "object") setStep7QtyCorrections(current => ({ ...current, [scaleIdentity]: savedWorkspace.quantityCorrections as Record<string, number> }));
        if (savedWorkspace.sharedBuildings && typeof savedWorkspace.sharedBuildings === "object") setPageBuildings(current => ({ ...current, [scaleIdentity]: savedWorkspace.sharedBuildings as Record<string, string[]> }));
        if (savedWorkspace.automaticMatchingRun) setAutomaticMatchingRun(true);
        if (savedWorkspace.matchesConfirmed) setConfirmedByDocument(current => ({ ...current, [scaleIdentity]: true }));
        setDocuments(current => [...current, doc]);
        setActiveId(doc.document_id);
        setPrimaryView(initialView());
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "PDF upload failed.");
    } finally { if (fileInput.current) fileInput.current.value = ""; }
  }

  function removeDocument(documentId: string) {
    const doc = documents.find(item => item.document_id === documentId);
    if (!doc) return;
    URL.revokeObjectURL(doc.previewUrl); void doc.pdf.destroy();
    const remaining = documents.filter(item => item.document_id !== documentId);
    setDocuments(remaining);
    if (activeId === documentId) { const next = remaining[0] ?? null; setActiveId(next?.document_id ?? null); setPrimaryView(initialView()); }
    if (secondaryId === documentId) setSecondaryId(null);
    setSelectedMarkId(null); setSelectedDetectionId(null);
  }

  function updateManualMarks(next: LocalMarkup[]) {
    if (!activeDoc) return;
    markupUndo.current.push({ documentId: activeDoc.document_id, marks: [...activeDoc.marks] }); markupRedo.current = [];
    undoHistoryOrder.current.push({ documentId: activeDoc.document_id, kind: "markup" });
    setDocuments(items => items.map(doc => doc.document_id === activeDoc.document_id ? { ...doc, marks: next } : doc));
    setMatchesConfirmed(false);
  }
  function undoMarkup() {
    if (!activeDoc) return;
    let historyIndex = undoHistoryOrder.current.length - 1;
    while (historyIndex >= 0 && undoHistoryOrder.current[historyIndex].documentId !== activeDoc.document_id) historyIndex--;
    const latest = historyIndex >= 0 ? undoHistoryOrder.current.splice(historyIndex, 1)[0] : null;
    if (latest?.kind === "detection") {
      let deletedIndex = detectionDeleteUndo.current.length - 1;
      while (deletedIndex >= 0 && detectionDeleteUndo.current[deletedIndex].documentId !== activeDoc.document_id) deletedIndex--;
      if (deletedIndex >= 0) { const [deleted] = detectionDeleteUndo.current.splice(deletedIndex, 1); setRemovedDetectionIds(current => ({ ...current, [deleted.documentId]: (current[deleted.documentId] ?? []).filter(id => !deleted.tagIds.includes(id)) })); }
      return;
    }
    let index = markupUndo.current.length - 1; while (index >= 0 && markupUndo.current[index].documentId !== activeDoc.document_id) index--; if (index < 0) return; const [prior] = markupUndo.current.splice(index, 1);
    markupRedo.current.push({ documentId: activeDoc.document_id, marks: [...activeDoc.marks] });
    setDocuments(items => items.map(doc => doc.document_id === prior.documentId ? { ...doc, marks: prior.marks } : doc)); setSelectedMarkId(null);
  }
  function redoMarkup() {
    if (!activeDoc) return; let index = markupRedo.current.length - 1; while (index >= 0 && markupRedo.current[index].documentId !== activeDoc.document_id) index--; if (index < 0) return; const [next] = markupRedo.current.splice(index, 1);
    markupUndo.current.push({ documentId: activeDoc.document_id, marks: [...activeDoc.marks] });
    undoHistoryOrder.current.push({ documentId: activeDoc.document_id, kind: "markup" });
    setDocuments(items => items.map(doc => doc.document_id === next.documentId ? { ...doc, marks: next.marks } : doc));
  }
  function addMarkup(markup: Omit<LocalMarkup, "id">) {
    if (!activeDoc) return;
    const created = { ...markup, id: crypto.randomUUID() };
    updateManualMarks([...activeDoc.marks, created]); setSelectedMarkId(created.id);
  }

  function saveManualTag() {
    if (!addTagLocation || !addTagName.trim()) return;
    const targetDoc = documents.find(doc => doc.document_id === addTagLocation.documentId);
    if (!targetDoc) return;
    const { page, x, y } = addTagLocation;
    const duplicate = targetDoc.marks.some(mark => mark.recordKind === addTagKind && mark.page === page && mark.subject.trim().toLowerCase() === addTagName.trim().toLowerCase() && Math.hypot(mark.x - x, mark.y - y) < 24);
    if (duplicate) { setError("A same-name tag already exists at this location."); return; }
    const created: LocalMarkup = { id: crypto.randomUUID(), subject: addTagName.trim(), type: "Count", page, x: x - 7, y: y - 7, w: 14, h: 14, quantity: 1, recordKind: addTagKind, source: "Manual" };
    markupUndo.current.push({ documentId: targetDoc.document_id, marks: [...targetDoc.marks] }); undoHistoryOrder.current.push({ documentId: targetDoc.document_id, kind: "markup" }); markupRedo.current = [];
    setDocuments(items => items.map(doc => doc.document_id === targetDoc.document_id ? { ...doc, marks: [...doc.marks, created] } : doc)); setSelectedMarkId(created.id);
    setAddTagLocation(null); setAddTagName(""); setActiveTool("select"); setError("");
  }

  function deleteSelectedRecords() {
    if (!activeDoc || selectedObjects.length === 0) return;
    const detectionIds = selectedObjects.filter(item => item.startsWith("detection:")).map(item => item.slice("detection:".length)).filter(id => detectionRecords.some(record => record.tag_id === id));
    const markupIds = selectedObjects.filter(item => item.startsWith("markup:")).map(item => item.slice("markup:".length)).filter(id => activeDoc.marks.some(mark => mark.id === id));
    if (detectionIds.length + markupIds.length > 1 && !window.confirm(`Delete ${detectionIds.length + markupIds.length} selected records? The original PDF and detection results will remain unchanged.`)) return;
    if (detectionIds.length) {
      detectionDeleteUndo.current.push({ documentId: activeDoc.document_id, tagIds: detectionIds });
      undoHistoryOrder.current.push({ documentId: activeDoc.document_id, kind: "detection" });
      setRemovedDetectionIds(current => ({ ...current, [activeDoc.document_id]: [...new Set([...(current[activeDoc.document_id] ?? []), ...detectionIds])] }));
      setMatchesConfirmed(false);
    }
    if (markupIds.length) updateManualMarks(activeDoc.marks.filter(mark => !markupIds.includes(mark.id)));
    changeSelection([], false);
  }

  function changeView(pane: "primary" | "secondary" | "tertiary" | "quaternary", next: Partial<ViewState>) {
    if (pane === "primary") {
      setPrimaryView(current => ({ ...current, ...next }));
      if (splitMode !== "single") setSecondaryView(current => ({ ...current, ...(syncPage && next.page !== undefined ? { page: Math.min(secondDoc?.page_count ?? next.page, next.page) } : {}), ...(syncZoom && next.zoom !== undefined ? { zoom: next.zoom, fit: next.fit ?? current.fit } : {}) }));
    } else if (pane === "secondary") {
      setSecondaryView(current => ({ ...current, ...next }));
      if (syncPage && next.page !== undefined) setPrimaryView(current => ({ ...current, page: Math.min(activeDoc?.page_count ?? next.page!, next.page!) }));
      if (syncZoom && next.zoom !== undefined) setPrimaryView(current => ({ ...current, zoom: next.zoom!, fit: next.fit ?? current.fit }));
    } else if (pane === "tertiary") setTertiaryView(current => ({ ...current, ...next }));
    else setQuaternaryView(current => ({ ...current, ...next }));
  }
  function changeToolbarView(next: Partial<ViewState>) { changeView(activePane === 1 ? "secondary" : activePane === 2 ? "tertiary" : activePane === 3 ? "quaternary" : "primary", next); }

  function resizeFromPointer(event: React.PointerEvent, kind: "left" | "bottom" | "split") {
    event.preventDefault();
    const move = (next: PointerEvent) => {
      if (kind === "left") {
        const width = Math.max(190, Math.min(420, next.clientX - 54));
        setLeftPanelWidth(width); sessionStorage.setItem("um-left-width", String(width));
      } else if (kind === "bottom") {
        const maxRatio = bottomWorkspaceTab === "markups" ? .55 : .82;
        const height = Math.max(180, Math.min(window.innerHeight * maxRatio, window.innerHeight - next.clientY));
        if (bottomWorkspaceTab !== "markups") { setMatchingHeight(height); sessionStorage.setItem("um-matching-height", String(height)); }
        else { setMarkupsHeight(height); sessionStorage.setItem("um-markups-height", String(height)); }
      } else {
        const rect = document.querySelector(".viewer-stage")?.getBoundingClientRect();
        if (rect) { const raw = splitMode === "horizontal" ? (next.clientY - rect.top) / rect.height : (next.clientX - rect.left) / rect.width; setSplitRatio(Math.max(.2, Math.min(.8, raw))); }
      }
    };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up, { once: true });
  }

  function exportSnapshot() {
    const canvas = document.querySelector<HTMLCanvasElement>(".primary-pdf-pane .pdf-page-canvas");
    if (!canvas || !activeDoc) return;
    canvas.toBlob(blob => { if (!blob) return; const url = URL.createObjectURL(blob); const link = document.createElement("a"); link.href = url; link.download = `${activeDoc.filename.replace(/\.pdf$/i, "")}-page-${primaryView.page}.png`; link.click(); URL.revokeObjectURL(url); }, "image/png");
  }

  function toggleFullscreen() {
    const target = document.querySelector(".viewer-column");
    if (!document.fullscreenElement) {
      setMarkupsOpen(true);
      void target?.requestFullscreen();
    } else void document.exitFullscreen();
  }

  function exportMarkupCsv() {
    const rows = [["Subject", "Type", "Page", "Quantity", "Measurement", "Source", "Status"],
      ...allMarks.map(mark => [mark.subject, mark.type, String(mark.page), String(mark.quantity), mark.lengthInches ? `${mark.lengthInches.toFixed(2)} in` : "", "Manual workspace", "Local"]),
      ...detectionRecords.map(record => [record.unit ?? "", "Detection", String(record.page), "", "", String(record.source ?? "PDF"), reviewFor(record).status ?? "Unreviewed"])];
    const csv = rows.map(row => row.map(value => `"${value.replaceAll('"', '""')}"`).join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a"); link.href = url; link.download = `${activeDoc?.filename.replace(/\.pdf$/i, "") ?? "unit-matrix"}-markups.csv`; link.click(); URL.revokeObjectURL(url);
  }

  async function exportFinalMatrixXlsx() {
    if (!activeDoc || !matchesConfirmed) return;
    try {
      const blob = await exportStep7Xlsx(activeDoc.document_id, JSON.parse(step7PayloadJson) as Step7Payload);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a"); link.href = url;
      link.download = `${activeDoc.filename.replace(/\.pdf$/i, "")}-unit-matrix.xlsx`;
      link.click(); URL.revokeObjectURL(url);
      setStep7Error("");
    } catch (cause) {
      setStep7Error(cause instanceof Error ? cause.message : "Could not export the Unit Matrix workbook.");
    }
  }

  const scalePresets: Record<string, number> = {
    '1/32" = 1\'-0"': 384, '1/16" = 1\'-0"': 192, '3/32" = 1\'-0"': 128,
    '1/8" = 1\'-0"': 96, '3/16" = 1\'-0"': 64, '1/4" = 1\'-0"': 48,
    '3/8" = 1\'-0"': 32, '1/2" = 1\'-0"': 24, '3/4" = 1\'-0"': 16,
    '1" = 1\'-0"': 12, '1" = 10\'': 120, '1" = 20\'': 240,
    '1" = 30\'': 360, '1" = 40\'': 480, '1" = 50\'': 600, '1" = 60\'': 720,
  };
  function applyPageScale() {
    if (!toolbarDoc) return;
    const unitInches: Record<string, number> = { in: 1, ft: 12, mm: 1 / 25.4, cm: 1 / 2.54, m: 39.3700787402 };
    const factor = scalePreset === "Custom"
      ? (Number(realLength) * (unitInches[realUnit] ?? 1)) / (Number(paperLength) * (unitInches[paperUnit] ?? 1))
      : scalePresets[scalePreset];
    const yFactor = separateY ? (Number(yRealLength) * 12) : factor;
    if (!Number.isFinite(factor) || factor <= 0 || !Number.isFinite(yFactor) || yFactor <= 0) { setError("Enter valid positive scale measurements."); return; }
    let pages = [toolbarView.page];
    if (scaleScope === "All Pages") pages = Array.from({ length: toolbarDoc.page_count }, (_, index) => index + 1);
    else if (scaleScope === "Selected Pages") pages = workflowSelection;
    else if (scaleScope === "Custom Range") {
      const range = customPageRange.match(/^\s*(\d+)\s*-\s*(\d+)\s*$/);
      if (!range) { setError("Enter a page range such as 2-6."); return; }
      pages = Array.from({ length: Math.max(0, Number(range[2]) - Number(range[1]) + 1) }, (_, index) => Number(range[1]) + index).filter(page => page >= 1 && page <= toolbarDoc.page_count);
    }
    if (!pages.length) { setError("Select at least one page to apply the scale."); return; }
    const label = scalePreset === "Custom" ? `${paperLength} ${paperUnit} = ${realLength} ${realUnit}` : scalePreset;
    setPageScales(current => {
      const next = { ...current };
      for (const page of pages) next[pageScaleKey(toolbarDoc, page)] = { factor, label, ...(separateY ? { yFactor } : {}), precision: scalePrecision, preset: scalePreset, custom: { paperLength, paperUnit, realLength, realUnit, yRealLength, separateY } };
      return next;
    });
    setError(""); setScaleDialogOpen(false);
  }

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      const editing = ["INPUT", "TEXTAREA", "SELECT"].includes(target?.tagName) || target?.isContentEditable;
      const modified = event.ctrlKey || event.metaKey;
      if (modified && event.key.toLowerCase() === "z") { event.preventDefault(); undoMarkup(); return; }
      if (modified && event.key.toLowerCase() === "y") { event.preventDefault(); redoMarkup(); return; }
      if (modified && event.key === "2") { event.preventDefault(); setSplitMode(event.shiftKey ? "single" : "vertical"); return; }
      if (editing) return;
      if (!modified) {
        const tools: Record<string, Tool> = { s: "select", h: "pan", c: "count", m: "measure" };
        if (tools[event.key.toLowerCase()]) setActiveTool(tools[event.key.toLowerCase()]);
        if (event.key === "ArrowLeft") changeToolbarView({ page: Math.max(1, toolbarView.page - 1) });
        if (event.key === "ArrowRight") changeToolbarView({ page: Math.min(toolbarDoc?.page_count ?? toolbarView.page, toolbarView.page + 1) });
        if (event.key === "+" || event.key === "=") changeToolbarView({ zoom: Math.min(5, toolbarView.zoom * 1.2) });
        if (event.key === "-") changeToolbarView({ zoom: Math.max(.1, toolbarView.zoom / 1.2) });
      }
      if (event.key === "Escape") { setSplitMode("single"); setContextMarkup(null); }
    };
    window.addEventListener("keydown", onKey); return () => window.removeEventListener("keydown", onKey);
  }, [activeDoc, activePane, splitMode, secondDoc, syncPage, syncZoom, toolbarView.page, toolbarView.zoom, toolbarDoc]);

  function selectDocument(doc: WorkspaceDocument) {
    setActiveId(doc.document_id); setPrimaryView(initialView()); setSelectedMarkId(null); setSelectedDetectionId(null); setAutomaticMatchingRun(false);
  }

  async function loadPageSuggestions() {
    if (!activeDoc || !activeWorkflow) return;
    setWorkflowBusy(true); setWorkflowError("");
    try {
      const result = await getPageSuggestions(activeDoc.document_id, activeWorkflow);
      if (activeWorkflow === "floor-plan") setFloorSuggestions(items => ({ ...items, [activeDoc.document_id]: result.pages }));
      else setUnitSuggestions(items => ({ ...items, [activeDoc.document_id]: result.pages }));
    } catch (cause) { setWorkflowError(cause instanceof Error ? cause.message : "Page suggestion request failed."); }
    finally { setWorkflowBusy(false); }
  }

  function toggleWorkflowPage(page: number) {
    if (!activeDoc || !activeWorkflow) return;
    const setter = activeWorkflow === "floor-plan" ? setFloorSelection : setUnitSelection;
    setter(items => {
      const next = new Set(items[activeDoc.document_id] ?? []);
      next.has(page) ? next.delete(page) : next.add(page);
      return { ...items, [activeDoc.document_id]: [...next].sort((a, b) => a - b) };
    });
  }

  function selectSuggestedPages(all: boolean) {
    if (!activeDoc || !activeWorkflow) return;
    const suggestionPages = Object.keys(workflowSuggestions ?? {}).map(Number).sort((a, b) => a - b);
    const setter = activeWorkflow === "floor-plan" ? setFloorSelection : setUnitSelection;
    setter(items => ({ ...items, [activeDoc.document_id]: all ? suggestionPages : [] }));
  }

  function selectAllWorkflowPages() {
    if (!activeDoc || !activeWorkflow) return;
    const setter = activeWorkflow === "floor-plan" ? setFloorSelection : setUnitSelection;
    setter(items => ({ ...items, [activeDoc.document_id]: Array.from({ length: activeDoc.page_count }, (_, index) => index + 1) }));
  }

  async function detectSelectedPages() {
    if (!activeDoc || !activeWorkflow || workflowSelection.length === 0) return;
    const docId = activeDoc.document_id; const kind = activeWorkflow;
    setWorkflowBusy(true); setWorkflowError("");
    try {
      const result = await runDetection(docId, kind, workflowSelection);
      const updateRecords = (items: Record<string, DetectionRecord[]>) => ({
        ...items,
        [docId]: [...(items[docId] ?? []).filter(record => !result.pages.includes(record.page)), ...result.records],
      });
      if (kind === "floor-plan") setFloorRecords(updateRecords);
      else setUnitRecords(updateRecords);
      setAutomaticMatchingRun(false); setMatchesConfirmed(false);
      setSelectedDetectionId(null);
      setPrimaryView(view => ({ ...view, page: result.pages[0] ?? view.page }));
    } catch (cause) { setWorkflowError(cause instanceof Error ? cause.message : "Detection request failed."); }
    finally { setWorkflowBusy(false); }
  }

  function selectDetection(record: DetectionRecord, documentId = activeDoc?.document_id ?? null, additive = false, showProperties = true) {
    if (showProperties) setActiveNav("Properties");
    changeSelection([`detection:${record.tag_id}`], additive);
    setSelectedDetectionDocId(documentId);
    if (documentId === activeDoc?.document_id) setPrimaryView(view => ({ ...view, page: record.page }));
  }

  function selectMatchingRecord(record: DetectionRecord | undefined, tagName: string) {
    if (record) {
      setBottomWorkspaceTab("matching");
      if (record.source === "Manual") {
        const manual = manualFloorTags.find(mark => mark.id === record.tag_id);
        if (manual) {
          selectMarkup(manual.id);
          if (manual.page !== primaryView.page) setPrimaryView(view => ({ ...view, page: manual.page }));
          return;
        }
      }
      selectDetection(record, activeDoc?.document_id ?? null, false, false);
      return;
    }
    const manual = manualFloorTags.find(mark => mark.subject === tagName);
    if (manual) {
      setBottomWorkspaceTab("matching");
      selectMarkup(manual.id);
      if (manual.page !== primaryView.page) setPrimaryView(view => ({ ...view, page: manual.page }));
    }
  }

  function correctDetection(record: DetectionRecord, correction: Partial<DetectionRecord>) {
    const key = recordStorageKey(detectionDoc?.scaleIdentity ?? activeDoc?.scaleIdentity, record.tag_id);
    setDetectionCorrections(current => ({ ...current, [key]: { ...current[key], ...correction } }));
    setMatchesConfirmed(false);
  }

  async function searchPdf() {
    if (!activeDoc || !pdfSearch.trim()) { setPdfSearchResults([]); return; }
    setPdfSearchBusy(true);
    try {
      const needle = pdfSearch.trim().toLowerCase();
      const matches: { page: number; text: string }[] = [];
      for (let pageNo = 1; pageNo <= activeDoc.page_count; pageNo++) {
        const page = await activeDoc.pdf.getPage(pageNo);
        const content = await page.getTextContent();
        const text = (content.items as Array<{ str?: string }>).map(item => item.str ?? "").join(" ").replace(/\s+/g, " ").trim();
        const index = text.toLowerCase().indexOf(needle);
        if (index >= 0) matches.push({ page: pageNo, text: text.slice(Math.max(0, index - 48), Math.min(text.length, index + needle.length + 72)) });
      }
      setPdfSearchResults(matches);
    } finally { setPdfSearchBusy(false); }
  }

  const filteredPages = useMemo(() => activeDoc?.pages.filter(page => `${page.page_number} ${page.title} ${page.sheet.sheet}`.toLowerCase().includes(pageSearch.toLowerCase())) ?? [], [activeDoc, pageSearch]);

  return <main className="app-frame">
    <header className="app-header">
      <div className="brand"><span className="brand-mark">UM</span><span>UNIT MATRIX</span></div>
      <div className="project-title"><span className="eyebrow">PROJECT</span><strong>Local workspace</strong></div>
      <div className="document-title"><FileText size={15}/><span>{activeDoc?.filename ?? "No document open"}</span>{activeDoc && <span className="revision-chip">PDF Ã‚Â· {activeDoc.page_count} pages</span>}</div>
      <div className="header-actions"><span className={`connection ${apiOnline ? "online" : "offline"}`}><span className="connection-dot"/>{apiOnline ? "API connected" : "API offline"}</span><span className="sync-status"><Cloud size={14}/> Local session</span><span className="avatar" aria-label="Local workspace">UM</span></div>
    </header>

    <nav className="menu-bar" aria-label="Application menu">
      {["File", "Edit", "View", "Document", "Takeoff", "Tools", "Measurements", "Markups", "Window", "Help"].map(item => <span className="menu-wrap" key={item}><button className={`menu-item ${menuOpen === item ? "menu-active" : ""}`} onClick={() => setMenuOpen(menuOpen === item ? null : item)}>{item}</button>{menuOpen === item && <div className="menu-popover">{(item === "File" ? [["Open PDFÃ¢â‚¬Â¦", () => fileInput.current?.click()], ["Export Markups CSV", exportMarkupCsv]] : item === "Edit" ? [["Undo manual markup", undoMarkup], ["Redo manual markup", redoMarkup], ["Clear selection", () => { setSelectedDetectionId(null); setSelectedMarkId(null); }]] : item === "View" ? [["Single view", () => setSplitMode("single")], ["Vertical split", () => setSplitMode("vertical")], ["Horizontal split", () => setSplitMode("horizontal")], ["Toggle PDF full screen", toggleFullscreen], ["Toggle Markups List", () => setMarkupsOpen(v => !v)]] : item === "Document" ? [["Document properties", () => setActiveNav("Properties")], ["Show thumbnails", () => setActiveNav("Thumbnails")]] : item === "Takeoff" ? [["Floor Plan workflow", () => { setActiveNav("Floor Plan"); setActiveWorkflow("floor-plan"); }], ["Unit Label workflow", () => { setActiveNav("Unit Labels"); setActiveWorkflow("unit-label"); }]] : item === "Tools" ? [["Select tool (S)", () => setActiveTool("select")], ["Pan tool (H)", () => setActiveTool("pan")]] : item === "Measurements" ? [["Count tool (C)", () => setActiveTool("count")], ["Measure tool (M)", () => setActiveTool("measure")]] : item === "Markups" ? [["Show Markups List", () => { setMarkupsOpen(true); setBottomWorkspaceTab("markups"); }], ["Export Markups CSV", exportMarkupCsv]] : item === "Window" ? [["Close split pane", () => setSplitMode("single")], ["Toggle left panel", () => { setLeftPanelOpen(v => !v); if (activeNav === "Properties") setActiveNav("Documents"); }]] : [["Keyboard shortcuts", () => window.alert("Shortcuts: Ctrl+O Open PDF Ã‚Â· S Select Ã‚Â· H Pan Ã‚Â· C Count Ã‚Â· M Measure Ã‚Â· Ã¢â€ Â/Ã¢â€ â€™ Page Ã‚Â· Esc Close split")]]).map(([label, action]) => <button key={String(label)} onClick={() => { (action as () => void)(); setMenuOpen(null); }}>{String(label)}</button>)}</div>}</span>)}
      <div className="menu-spacer"/><button className="menu-icon" title="Help menu" onClick={() => setMenuOpen(menuOpen === "Help" ? null : "Help")}><CircleHelp size={15}/></button><button className="menu-icon" title="Open Properties" onClick={() => setActiveNav("Properties")}><Settings2 size={15}/></button>
    </nav>

    <input ref={fileInput} className="hidden-input" type="file" accept="application/pdf,.pdf" multiple onChange={event => void addFiles(event.target.files ?? [])}/>

    <section className="workspace">
      <aside className="left-rail" aria-label="Workspace panels">
        <button className="rail-collapse" title={leftPanelOpen ? "Collapse panel" : "Expand panel"} onClick={() => setLeftPanelOpen(v => !v)}><PanelLeftClose size={16}/></button>
        {[["Documents", FolderOpen], ["Thumbnails", FileText], ["Floor Plan", FileText], ["Unit Labels", FileText], ["Search", Search], ["Layers", Layers3], ["Properties", Settings2]].map(([name, Icon]) => {
          const IconComponent = Icon as typeof FolderOpen;
          return <button key={name as string} disabled={name === "Matching & Merging" && !matchingAvailable} className={`rail-item ${activeNav === name ? "active" : ""}`} onClick={() => { setLeftPanelOpen(true); setActiveNav(name as string); setActiveWorkflow(name === "Floor Plan" ? "floor-plan" : name === "Unit Labels" ? "unit-label" : null); if (name === "Floor Plan" || name === "Unit Labels") setSelectedDetectionId(null); }} title={name === "Matching & Merging" && !matchingAvailable ? "Run both detection workflows before matching" : name as string}><IconComponent size={17}/><span>{name as string}</span></button>;
        })}
      </aside>

      <aside className={`document-panel ${leftPanelOpen && activeNav !== "Properties" ? "" : "panel-collapsed"}`} style={{ width: leftPanelOpen && activeNav !== "Properties" ? leftPanelWidth : 0, flexBasis: leftPanelOpen && activeNav !== "Properties" ? leftPanelWidth : 0 }}>
        <div className="panel-heading"><span>{activeNav}</span><button title="Collapse panel" onClick={() => setLeftPanelOpen(false)}><X size={14}/></button></div>
        <div className="document-panel-body">
          {activeNav === "Documents" && <>
            {documents.map(doc => <div key={doc.document_id} className={`document-card ${activeId === doc.document_id ? "active-document" : ""}`}>
              <button className="document-card-open" onClick={() => selectDocument(doc)}><FileText size={17}/><span className="document-card-copy"><strong>{doc.filename}</strong><span>{doc.page_count} PDF pages</span></span></button>
              <button className="remove-document" title={`Remove ${doc.filename}`} onClick={() => setConfirmRemove(doc.document_id)}><X size={13}/></button>
            </div>)}
            {activeDoc && <div className="page-summary"><span>Scanned pages</span><strong>{activeDoc.pages.length}</strong></div>}
            {!documents.length && <div className="empty-sidebar"><FolderOpen size={20}/><span>No document loaded</span></div>}
          </>}
          {(activeNav === "Thumbnails" || activeWorkflow !== null) && activeDoc && <>
            <input className="page-search" value={pageSearch} onChange={e => setPageSearch(e.target.value)} placeholder="Search page or sheet" aria-label="Search PDF pages"/>
            {activeWorkflow && <div className="workflow-sidebar-controls"><strong>{activeWorkflow === "floor-plan" ? "Floor Plan Tags" : "Unit Labels"}</strong><button className="panel-note-button" onClick={() => void loadPageSuggestions()} disabled={workflowBusy}>{workflowBusy ? "Checking pagesÃ¢â‚¬Â¦" : "Find Suggested Pages"}</button><div className="workflow-selection-actions"><button onClick={selectAllWorkflowPages}>Select All Pages</button><button onClick={() => selectSuggestedPages(true)} disabled={!workflowSuggestions}>Select Suggested</button><button onClick={() => selectSuggestedPages(false)}>Clear</button></div><span>{workflowSelection.length} pages selected for this workflow</span><button className="primary-button" onClick={() => void detectSelectedPages()} disabled={!workflowSelection.length || workflowBusy}>{workflowBusy ? "DetectingÃ¢â‚¬Â¦" : `Run ${activeWorkflow === "floor-plan" ? "Floor Plan" : "Unit Label"} Detection`}</button>{workflowError && <div className="error-banner" role="alert">{workflowError}</div>}</div>}
            <div className="thumbnail-list">{filteredPages.map(page => <PageThumbnail key={page.page_number} pdf={activeDoc.pdf} pageNumber={page.page_number} title={page.sheet.sheet || page.title} active={primaryView.page === page.page_number} onClick={() => setPrimaryView(v => ({ ...v, page: page.page_number }))} selectable={activeWorkflow !== null} checked={workflowSelection.includes(page.page_number)} suggestionCount={workflowSuggestions?.[String(page.page_number)]} onToggle={() => toggleWorkflowPage(page.page_number)}/>)}</div>
          </>}
          {activeNav === "Thumbnails" && !activeDoc && <div className="empty-sidebar">No PDF loaded</div>}
          {activeNav === "Search" && <div className="pdf-search-panel"><label>Find text in this PDF<input value={pdfSearch} onChange={e => setPdfSearch(e.target.value)} onKeyDown={e => { if (e.key === "Enter") void searchPdf(); }} placeholder="Text or unit tag"/></label><button className="panel-note-button" onClick={() => void searchPdf()} disabled={!activeDoc || pdfSearchBusy}>{pdfSearchBusy ? "SearchingÃ¢â‚¬Â¦" : "Search PDF"}</button>{pdfSearchResults.map((result, index) => <button key={`${result.page}-${index}`} className="search-result" onClick={() => setPrimaryView(view => ({ ...view, page: result.page }))}><strong>Page {result.page}</strong><span>{result.text}</span></button>)}{!pdfSearchResults.length && <span className="panel-hint">Searches the PDF's embedded text. Scanned image text is not OCR searched here.</span>}</div>}
          {activeNav === "Layers" && <div className="layers-panel"><label><input type="checkbox" checked={showDetectionLayer} onChange={e => setShowDetectionLayer(e.target.checked)}/> Detected records <span>{detectionRecords.length}</span></label><label><input type="checkbox" checked={showManualLayer} onChange={e => setShowManualLayer(e.target.checked)}/> Manual workspace markups <span>{allMarks.length}</span></label></div>}
          {activeNav === "Markups" && <div className="panel-placeholder">{allMarks.length ? `${allMarks.length} manual workspace markups and ${detectionRecords.length} original detection records are listed below.` : detectionRecords.length ? `${detectionRecords.length} original detection records are listed below.` : "No markups in this document."}</div>}

        </div>
      </aside>
      {leftPanelOpen && <div className="dock-resizer vertical-resizer" title="Drag to resize left panel" onPointerDown={event => resizeFromPointer(event, "left")}/> }

      <section className="viewer-column">
        <div className="document-tabs">
          <button className="back-button" title="Project dashboard navigation is not implemented in this UI shell" disabled><ArrowLeft size={15}/></button>
          {documents.map(doc => <button key={doc.document_id} className={`document-tab ${activeId === doc.document_id ? "active-tab" : ""}`} onClick={() => selectDocument(doc)} title={doc.filename}><FileText size={14}/><span>{doc.filename}</span><span className="tab-dot"/><span className="tab-close" onClick={e => { e.stopPropagation(); setConfirmRemove(doc.document_id); }}>Ãƒâ€”</span></button>)}
          {!documents.length && <div className="tab-placeholder">Workspace</div>}
          <div className="tab-spacer"/>
          <a className={`viewer-control download-link ${activeDoc ? "" : "disabled"}`} title="Download original" href={activeDoc?.previewUrl} download={activeDoc?.filename}><ArrowDownToLine size={15}/></a>
        </div>

        {activeWorkflow && activeDoc && <div className="workflow-strip"><div><strong>{activeWorkflow === "floor-plan" ? "Floor Plan Tag Detection" : "Unit Label Detection"}</strong><span>{activeWorkflow === "floor-plan" ? "Independent physical occurrence page selection" : "Independent Unit Plan page selection"}</span></div><span>{Object.keys(workflowSuggestions ?? {}).length} suggested pages</span><span>{workflowSelection.length} selected</span><span>{workflowRecords.length} results</span><button onClick={() => void loadPageSuggestions()} disabled={workflowBusy}>{workflowBusy ? "WorkingÃ¢â‚¬Â¦" : "Refresh Suggestions"}</button></div>}

        {activeDoc ? <>
          {splitMode !== "single" && documents.length > 0 && <div className="secondary-pane-tools"><label>Second pane document<select value={secondaryId ?? activeDoc.document_id} onChange={e => { setSecondaryId(e.target.value); setSecondaryView(initialView()); }}>{documents.map(doc => <option key={doc.document_id} value={doc.document_id}>{doc.filename}</option>)}</select></label><label className="sync-option"><input type="checkbox" checked={syncPage} onChange={e => setSyncPage(e.target.checked)}/> Sync page</label><label className="sync-option"><input type="checkbox" checked={syncZoom} onChange={e => setSyncZoom(e.target.checked)}/> Sync zoom</label><label className="sync-option"><input type="checkbox" checked={syncScroll} onChange={e => setSyncScroll(e.target.checked)}/> Sync scroll</label><button onClick={() => setSplitMode("single")} title="Close second pane">Close pane</button></div>}
          <div className={`viewer-stage split-${splitMode}`}>
          <div className={`split-pane primary-split-pane ${activePane === 0 ? "active-pane" : ""}`} style={{ flexBasis: splitMode === "single" ? "100%" : `${splitRatio * 100}%` }}><PdfPane doc={activeDoc} view={primaryView} pane="primary" tool={activeTool} selectedMarkId={selectedMarkId} selectedObjects={selectedObjects} onSelectionChange={changeSelection} continuous={continuousView} scaleFactor={primaryScale?.factor} scaleYFactor={primaryScale?.yFactor} scalePrecision={primaryScale?.precision ?? scalePrecision} detectionRecords={showDetectionLayer ? detectionRecords : []} selectedDetectionId={selectedDetectionDocId === activeDoc.document_id ? selectedDetectionId : null} manualVisible={showManualLayer} onDetectionSelect={(record, additive) => { if (record.record_kind === "floor-plan") { setBottomWorkspaceTab("matching"); setMarkupsOpen(true); } selectDetection(record, activeDoc.document_id, additive, false); }} onAddTagLocation={location => setAddTagLocation({ ...location, documentId: activeDoc.document_id })} onView={next => changeView("primary", next)} onAddMarkup={addMarkup} onSelectMarkup={(id, additive) => { selectMarkup(id, additive); if (id) setActiveNav("Properties"); }} onMarkupContext={(id, x, y) => setContextMarkup({ id, x, y })} onTool={setActiveTool} onActivate={() => setActivePane(0)} syncScrollTo={syncScroll ? syncScrollPosition : null} onScrollRatio={position => { if (syncScroll) setSyncScrollPosition(previous => previous && Math.abs(previous.x-position.x)<.005 && Math.abs(previous.y-position.y)<.005 ? previous : position); }}/></div>
            {splitMode !== "single" && secondDoc && <>
              {splitMode !== "quad" && <div className={`pane-divider ${splitMode}`} aria-label="Resizable split divider" onPointerDown={event => resizeFromPointer(event, "split")}/>}
              <div className={`split-pane secondary-split-pane ${activePane === 1 ? "active-pane" : ""}`} style={{ flexBasis: `${100 - splitRatio * 100}%` }}><PdfPane doc={secondDoc} view={secondaryView} pane="secondary" tool={activeTool} selectedMarkId={selectedMarkId} selectedObjects={selectedObjects} onSelectionChange={changeSelection} continuous={continuousView} scaleFactor={secondaryScale?.factor} scaleYFactor={secondaryScale?.yFactor} scalePrecision={secondaryScale?.precision ?? scalePrecision} detectionRecords={showDetectionLayer ? secondDetectionRecords : []} selectedDetectionId={selectedDetectionDocId === secondDoc.document_id ? selectedDetectionId : null} manualVisible={showManualLayer} onDetectionSelect={(record, additive) => { if (record.record_kind === "floor-plan") { setBottomWorkspaceTab("matching"); setMarkupsOpen(true); } selectDetection(record, secondDoc.document_id, additive, false); }} onAddTagLocation={location => setAddTagLocation({ ...location, documentId: secondDoc.document_id })} onView={next => changeView("secondary", next)} onActivate={() => setActivePane(1)} onAddMarkup={markup => {
                if (!secondDoc) return;
                const id = crypto.randomUUID();
                setDocuments(items => items.map(doc => doc.document_id === secondDoc.document_id ? { ...doc, marks: [...doc.marks, { ...markup, id }] } : doc));
                setSelectedMarkId(id);
              }} onSelectMarkup={(id, additive) => { selectMarkup(id, additive); if (id) setActiveNav("Properties"); }} onMarkupContext={(id, x, y) => setContextMarkup({ id, x, y })} onTool={setActiveTool} syncScrollTo={syncScroll ? syncScrollPosition : null} onScrollRatio={position => { if (syncScroll) setSyncScrollPosition(previous => previous && Math.abs(previous.x-position.x)<.005 && Math.abs(previous.y-position.y)<.005 ? previous : position); }}/></div>
            </>}
            {splitMode === "quad" && <>
              <div className={`split-pane tertiary-split-pane ${activePane === 2 ? "active-pane" : ""}`}><PdfPane doc={activeDoc} view={tertiaryView} pane="tertiary" tool={activeTool} selectedMarkId={selectedMarkId} selectedObjects={selectedObjects} onSelectionChange={changeSelection} continuous={continuousView} scaleFactor={pageScales[pageScaleKey(activeDoc, tertiaryView.page)]?.factor} scaleYFactor={pageScales[pageScaleKey(activeDoc, tertiaryView.page)]?.yFactor} scalePrecision={pageScales[pageScaleKey(activeDoc, tertiaryView.page)]?.precision ?? scalePrecision} detectionRecords={showDetectionLayer ? detectionRecords : []} selectedDetectionId={selectedDetectionDocId === activeDoc.document_id ? selectedDetectionId : null} manualVisible={showManualLayer} onDetectionSelect={(record, additive) => { if (record.record_kind === "floor-plan") { setBottomWorkspaceTab("matching"); setMarkupsOpen(true); } selectDetection(record, activeDoc.document_id, additive, false); }} onAddTagLocation={location => setAddTagLocation({ ...location, documentId: activeDoc.document_id })} onView={next => changeView("tertiary", next)} onActivate={() => setActivePane(2)} onAddMarkup={addMarkup} onSelectMarkup={(id, additive) => selectMarkup(id, additive)} onTool={setActiveTool}/></div>
              <div className={`split-pane quaternary-split-pane ${activePane === 3 ? "active-pane" : ""}`}><PdfPane doc={activeDoc} view={quaternaryView} pane="quaternary" tool={activeTool} selectedMarkId={selectedMarkId} selectedObjects={selectedObjects} onSelectionChange={changeSelection} continuous={continuousView} scaleFactor={pageScales[pageScaleKey(activeDoc, quaternaryView.page)]?.factor} scaleYFactor={pageScales[pageScaleKey(activeDoc, quaternaryView.page)]?.yFactor} scalePrecision={pageScales[pageScaleKey(activeDoc, quaternaryView.page)]?.precision ?? scalePrecision} detectionRecords={showDetectionLayer ? detectionRecords : []} selectedDetectionId={selectedDetectionDocId === activeDoc.document_id ? selectedDetectionId : null} manualVisible={showManualLayer} onDetectionSelect={(record, additive) => { if (record.record_kind === "floor-plan") { setBottomWorkspaceTab("matching"); setMarkupsOpen(true); } selectDetection(record, activeDoc.document_id, additive, false); }} onAddTagLocation={location => setAddTagLocation({ ...location, documentId: activeDoc.document_id })} onView={next => changeView("quaternary", next)} onActivate={() => setActivePane(3)} onAddMarkup={addMarkup} onSelectMarkup={(id, additive) => selectMarkup(id, additive)} onTool={setActiveTool}/></div>
            </>}
          </div>
          <div className="pdf-bottom-toolbar" aria-label="PDF tools and navigation">
            <div className="split-actions" aria-label="PDF view layout"><button className={splitMode === "single" ? "active" : ""} onClick={() => setSplitMode("single")} title="Unsplit (Ctrl+Shift+2)" aria-label="Unsplit"><Maximize2 size={14}/></button><button className={continuousView ? "active" : ""} onClick={() => setContinuousView(value => !value)} title="Continuous Page View" aria-label="Continuous Page View"><Rows2 size={14}/></button><button className={splitMode === "vertical" ? "active" : ""} onClick={() => setSplitMode("vertical")} title="Split Vertical (Ctrl+2)" aria-label="Split Vertical"><Columns2 size={14}/></button><button className={splitMode === "horizontal" ? "active" : ""} onClick={() => setSplitMode("horizontal")} title="Split Horizontal" aria-label="Split Horizontal"><Layers3 size={14}/></button><button className={splitMode === "quad" ? "active" : ""} onClick={() => setSplitMode("quad")} title="Quad View" aria-label="Quad View"><Grid2X2 size={14}/></button></div>
            <span className="pdf-toolbar-separator"/>
            <button className="pdf-tool" title="Snapshot" aria-label="Snapshot" onClick={exportSnapshot}><SquareDashedMousePointer/></button>
            <span className="pdf-toolbar-separator"/>
            <button className={`pdf-tool ${activeTool === "count" ? "active" : ""}`} title="Count (C)" aria-label="Count" onClick={() => setActiveTool("count")}><Plus/></button><button className={`pdf-tool ${activeTool === "measure" ? "active" : ""}`} title="Measure (M)" aria-label="Measure" onClick={() => setActiveTool("measure")}><Layers3/></button>
            <span className="pdf-toolbar-separator"/>
            <button className={`pdf-tool ${activeTool === "pan" ? "active" : ""}`} title="Pan (H)" aria-label="Pan" onClick={() => setActiveTool("pan")}><Hand/></button>
            <button className={`pdf-tool ${activeTool === "select" ? "active" : ""}`} title="Select (S)" aria-label="Select" onClick={() => setActiveTool("select")}><MousePointer2/></button>
            <button className={`pdf-tool ${activeTool === "textselect" ? "active" : ""}`} title="Text Select (PDF text only)" aria-label="Text Select" onClick={() => setActiveTool("textselect")}><TextCursorInput/></button>
            <span className="pdf-toolbar-separator"/>
            <div className="viewer-control-group"><button title="Zoom In (+)" aria-label="Zoom In" onClick={() => changeToolbarView({ zoom: Math.min(5, toolbarView.zoom * 1.2) })}><ZoomIn size={14}/></button><input className="zoom-entry" title="Zoom Percentage" aria-label="Zoom percentage" type="number" min={10} max={500} step={1} value={Math.round(toolbarView.zoom * 100)} onChange={e => { const percent = Number(e.target.value); if (percent >= 10 && percent <= 500) changeToolbarView({ zoom: percent / 100 }); }}/></div>
            <span className="pdf-toolbar-separator"/>
            <div className="viewer-control-group"><button title="Zoom Out (-)" aria-label="Zoom Out" onClick={() => changeToolbarView({ zoom: Math.max(.1, toolbarView.zoom / 1.2) })}><ZoomOut size={14}/></button><button className="fit-mode" title="Fit Width" aria-label="Fit Width" onClick={() => changeToolbarView({ fit: "width", zoom: 1 })}><Maximize2 size={14}/></button><button className="fit-mode" title="Fit Page" aria-label="Fit Page" onClick={() => changeToolbarView({ fit: "page", zoom: 1 })}><FileText size={14}/></button></div>
            <span className="pdf-toolbar-separator"/>
            <div className="page-nav"><button title="First Page" onClick={() => changeToolbarView({ page: 1 })} disabled={toolbarView.page <= 1} aria-label="First page"><ChevronsLeft size={14}/></button><button title="Previous Page" onClick={() => changeToolbarView({ page: Math.max(1, toolbarView.page - 1) })} disabled={toolbarView.page <= 1} aria-label="Previous page"><ArrowLeft size={13}/></button><input title="Go to Page" aria-label="Current PDF page" type="number" min={1} max={toolbarDoc!.page_count} value={pageInput} onChange={e => setPageInput(e.target.value)} onBlur={() => changeToolbarView({ page: Math.max(1, Math.min(toolbarDoc!.page_count, Number(pageInput) || toolbarView.page)) })} onKeyDown={e => { if (e.key === "Enter") { changeToolbarView({ page: Math.max(1, Math.min(toolbarDoc!.page_count, Number(pageInput) || toolbarView.page)) }); e.currentTarget.blur(); } }}/><span title="Total Pages">of <b>{toolbarDoc!.page_count}</b></span><button title="Next Page" onClick={() => changeToolbarView({ page: Math.min(toolbarDoc!.page_count, toolbarView.page + 1) })} disabled={toolbarView.page >= toolbarDoc!.page_count} aria-label="Next page"><ArrowLeft size={13} style={{ transform: "rotate(180deg)" }}/></button></div>
            <span className="pdf-toolbar-separator"/>
            <button className="pdf-tool icon-only" title="Rotate Page" aria-label="Rotate Page" onClick={() => setPrimaryView(v => ({ ...v, rotation: (v.rotation + 90) % 360 }))}><RotateCw size={14}/></button>
            <button className="pdf-toolbar-info unit-toggle" title="Toggle page size units" onClick={() => setPageSizeUnit(value => value === "in" ? "mm" : "in")}>{(() => { const page = toolbarDoc!.pages[toolbarView.page - 1]; const unitFactor = pageSizeUnit === "in" ? 1 / 72 : 25.4 / 72; return `${(page?.width * unitFactor).toFixed(2)} × ${(page?.height * unitFactor).toFixed(2)} ${pageSizeUnit}`; })()}</button>
            <button className="pdf-toolbar-scale" title="Apply Scale" aria-label="Apply Scale" onClick={() => setScaleDialogOpen(true)}><Ruler size={13}/><span>{toolbarScale?.label ?? "Scale Not Set"}</span></button>
            <button className="pdf-tool icon-only" title="Undo (Ctrl+Z)" aria-label="Undo" onClick={undoMarkup} disabled={!markupUndo.current.length && !detectionDeleteUndo.current.length}><Undo2/></button><button className="pdf-tool icon-only" title="Redo (Ctrl+Y)" aria-label="Redo" onClick={redoMarkup} disabled={!markupRedo.current.length}><Redo2/></button><button className="pdf-tool icon-only" title="Markups List" aria-label="Markups List" onClick={() => { setMarkupsOpen(true); setBottomWorkspaceTab("markups"); }}><ListChecks/></button>
          </div>
        </> : <div className="pdf-canvas"><div className="viewer-empty"><div className="empty-drawing"><FileText size={32}/></div><strong>Open a drawing set to begin</strong><span>Use File &gt; Open PDF to load a drawing set.</span>{error && <div className="error-banner" role="alert">{error}</div>}</div></div>}

        <div className="split-handle dock-resizer horizontal-resizer" title="Drag to resize bottom workspace" onPointerDown={event => resizeFromPointer(event, "bottom")}><span/></div>
        <section className={`markups-panel bottom-workspace-panel ${bottomWorkspaceTab === "matching" && matchingFullScreen ? "matching-fullscreen" : ""} ${bottomWorkspaceTab === "markups" && !markupsOpen ? "markups-collapsed" : ""}`} style={{ flexBasis: bottomWorkspaceTab !== "markups" ? matchingHeight : markupsOpen ? markupsHeight : 34, height: bottomWorkspaceTab !== "markups" ? matchingHeight : markupsOpen ? markupsHeight : 34 }}>
          <div className="bottom-workspace-tabs" role="tablist" aria-label="Bottom workspace">
            <button role="tab" aria-selected={bottomWorkspaceTab === "markups"} className={bottomWorkspaceTab === "markups" ? "active" : ""} onClick={() => switchBottomWorkspace("markups")}><ListChecks size={14}/>Markups List</button>
            <button role="tab" aria-selected={bottomWorkspaceTab === "matching"} className={bottomWorkspaceTab === "matching" ? "active" : ""} onClick={() => switchBottomWorkspace("matching")} disabled={!matchingAvailable} title={!matchingAvailable ? "Run both detection workflows before matching" : "Show Floor Tag to Unit Plan matching"}><Grid2X2 size={14}/>Matching &amp; Merging</button>
            <button role="tab" aria-selected={bottomWorkspaceTab === "shared-building"} className={bottomWorkspaceTab === "shared-building" ? "active" : ""} onClick={() => switchBottomWorkspace("shared-building")}><Layers3 size={14}/>Shared Building</button>
            <span className="bottom-workspace-spacer"/>
            {bottomWorkspaceTab === "matching" && !matchingFullScreen && <button className="bottom-expand-button" title="Expand Matching & Merging table" onClick={() => setMatchingFullScreen(true)}><Maximize2 size={13}/> Full Screen Table</button>}
            {bottomWorkspaceTab === "matching" && matchingFullScreen && <button className="bottom-expand-button" title="Restore PDF workspace" onClick={() => setMatchingFullScreen(false)}>Restore PDF Workspace</button>}
            {bottomWorkspaceTab !== "matching" && <button className="bottom-expand-button" title={markupsOpen ? "Collapse bottom workspace" : "Expand bottom workspace"} onClick={() => setMarkupsOpen(value => !value)}>{markupsOpen ? "Collapse" : "Expand"}</button>}
          </div>
          {bottomWorkspaceTab === "markups" && <>
          <div className="markups-toolbar">
            <div className="markups-title">
              <ListChecks size={16}/><strong>Markups List</strong>
              <span className="markup-counts"><b>Floor Plan {totalFloorPlanTags}</b><b>Unit Label {totalUnitLabels}</b><b>Manual {allMarks.length}</b><b>Total {totalRecords}</b></span>
            </div>
            <div className="markups-actions">
              <input aria-label="Search markups" value={markupSearch} onChange={e => setMarkupSearch(e.target.value)} placeholder="Search markups"/>
              <select aria-label="Filter markups by type" value={markupTypeFilter} onChange={e => setMarkupTypeFilter(e.target.value)}><option>All</option><option>Manual</option><option>Detection</option><option>Floor Plan Tag</option><option>Unit Label</option></select>
              <details className="columns-menu"><summary>Columns</summary><div>{["Subject", "Type", "Page", "Model", "Quantity", "Measurement", "Source", "Status"].map(label => <label key={label}><input type="checkbox" checked={visibleColumns.includes(label)} onChange={e => setVisibleColumns(cols => e.target.checked ? [...cols, label] : cols.filter(col => col !== label))}/>{label}</label>)}</div></details>
              <button className={activeTool === "add-tag" ? "active" : ""} title="Choose Add Tag, then click a location in the drawing" onClick={() => setActiveTool("add-tag")} disabled={!activeDoc}><Plus size={14}/>Add Tag</button>
              <button title="Delete selected records" onClick={deleteSelectedRecords} disabled={!selectedObjects.length}><Trash2 size={14}/>Delete Selected</button>
              <button onClick={exportMarkupCsv}><ArrowDownToLine size={14}/>Export CSV</button>
            </div>
          </div>
          {markupsOpen && <div className="table-wrap"><table><thead><tr>{["Subject", "Type", "Page", "Model", "Quantity", "Measurement", "Source", "Status"].filter(label => visibleColumns.includes(label)).map(label => <th key={label}>{label}</th>)}</tr></thead><tbody>
            {detectionRecords.filter(record => { const isFloor = record.record_kind === "floor-plan"; const kind = isFloor ? "Floor Plan Tag" : "Unit Label"; const text = `${effectiveName(record)} ${record.tag_id} ${record.page} ${kind} ${reviewFor(record).status ?? "Unreviewed"}`.toLowerCase(); return (markupTypeFilter === "All" || markupTypeFilter === "Detection" || markupTypeFilter === kind) && text.includes(markupSearch.toLowerCase()); }).map(record => {
              const isFloor = record.record_kind === "floor-plan";
              const review = reviewFor(record).status || (reviewFor(record).correctedUnit ? "Manually Corrected" : "Unreviewed");
              const values: Record<string, React.ReactNode> = { Subject: effectiveName(record) || "Unnamed tag", Type: isFloor ? "Floor Plan Tag" : "Unit Label", Page: record.page, Model: isFloor ? step7PlanByTag[effectiveName(record)] ?? "(not placed)" : effectiveName(record), Quantity: isFloor ? step7QtyByTag[effectiveName(record)] ?? 1 : 1, Measurement: "?", Source: String(record.source ?? "Detection"), Status: isFloor ? `${review} · ${step7PlanByTag[effectiveName(record)] ?? "(not placed)"}` : review };
              return <tr key={record.tag_id} className={selectedObjects.includes(`detection:${record.tag_id}`) || selectedDetectionDocId === activeDoc?.document_id && selectedDetectionId === record.tag_id ? "selected-mark-row" : ""} onClick={() => { selectDetection(record, activeDoc?.document_id ?? undefined); if (record.page !== primaryView.page) setPrimaryView(view => ({ ...view, page: record.page })); }}>{visibleColumns.map(column => <td key={column}>{values[column]}</td>)}</tr>;
            })}
            {allMarks.filter(mark => { const kind = mark.recordKind === "floor-plan" ? "Floor Plan Tag" : mark.recordKind === "unit-label" ? "Unit Label" : "Manual"; return (markupTypeFilter === "All" || markupTypeFilter === "Manual" || markupTypeFilter === kind) && `${mark.subject} ${mark.type} ${mark.page} ${kind}`.toLowerCase().includes(markupSearch.toLowerCase()); }).map(mark => { const values: Record<string, React.ReactNode> = { Subject: mark.subject, Type: mark.recordKind === "floor-plan" ? "Floor Plan Tag" : mark.recordKind === "unit-label" ? "Unit Label" : mark.type, Page: mark.page, Model: mark.recordKind === "floor-plan" ? step7PlanByTag[mark.subject] ?? "(not placed)" : mark.recordKind === "unit-label" ? mark.subject : "?", Quantity: mark.recordKind === "floor-plan" ? step7QtyByTag[mark.subject] ?? mark.quantity : mark.quantity, Measurement: mark.lengthInches ? `${mark.lengthInches.toFixed(1)} in` : "?", Source: mark.source ?? "Manual", Status: mark.recordKind === "floor-plan" ? `Manual · ${step7PlanByTag[mark.subject] ?? "(not placed)"}` : "Manual" }; return <tr key={mark.id} className={selectedMarkId === mark.id || selectedObjects.includes(`markup:${mark.id}`) ? "selected-mark-row" : ""} onContextMenu={event => { event.preventDefault(); setContextMarkup({ id: mark.id, x: event.clientX, y: event.clientY }); }} onClick={() => { selectMarkup(mark.id); setActiveNav("Properties"); if (mark.page !== primaryView.page) setPrimaryView(v => ({ ...v, page: mark.page })); }}>{visibleColumns.map(column => <td key={column}>{values[column]}</td>)}</tr>; })}
          </tbody></table>{!allMarks.length && !detectionRecords.length && <div className="table-empty">Detected records from the Python workflows and manual workspace markups appear here.</div>}</div>}
          </>}
          {bottomWorkspaceTab === "matching" && <div className="matching-workspace">
            {!matchingAvailable ? <div className="matching-empty">Run both Floor Plan and Unit Label detection before matching.</div> : <>
              <div className="matching-heading"><strong>Matching &amp; Merging</strong><span>Exact, case-sensitive matching after trimming whitespace. Assignments and quantity corrections remain saved with this PDF.</span></div>
              {step7Error && <div className="error-banner" role="alert">{step7Error}</div>}
              {step7Result && <div className="matching-summary matching-summary-wide">
                <span>Floor Tag Types <b>{step7Result.floor_summary.length}</b></span>
                <span>Unit Plans <b>{step7Result.plans.length}</b></span>
                <span>Unassigned Types <b>{step7Result.rows.filter(row => row.unit === "(not placed)").length}</b></span>
                <span>Grand Total Qty <b>{step7Result.totals.qty}</b></span>
              </div>}
              <div className="matching-controls">
                <input aria-label="Search Floor Tags and Unit Plans" value={matchingSearch} onChange={event => setMatchingSearch(event.target.value)} placeholder="Search tag, plan, page or record ID"/>
                <select aria-label="Filter matching rows" value={matchingCategory} onChange={event => setMatchingCategory(event.target.value)}><option>All</option><option>Assigned</option><option>Not placed</option><option>Manual</option></select>
                <span>{step7Busy ? "Recalculating quantities…" : `${step7DisplayRows.length} unique Floor Tags shown`}</span>
              </div>
              <div className="manual-match-form matching-assign-form">
                <label>Floor Tag<select value={selectedFloorMatchId} onChange={event => setSelectedFloorMatchId(event.target.value)}><option value="">Select Floor Tag</option>{step7Result?.floor_summary.map(([tag]) => <option key={tag} value={tag}>{tag}</option>)}</select></label>
                <label>Unit Plan<select value={selectedUnitMatchId} onChange={event => setSelectedUnitMatchId(event.target.value)}><option value="">Select Unit Plan</option>{step7Result?.plans.map(plan => <option key={plan} value={plan}>{plan}</option>)}</select></label>
                <button disabled={!selectedFloorMatchId || !selectedUnitMatchId} onClick={() => { setStep7Assignments(current => ({ ...current, [step7Identity]: { ...(current[step7Identity] ?? {}), [selectedFloorMatchId]: selectedUnitMatchId } })); setMatchesConfirmed(false); }}>Assign Floor Tag</button>
              </div>
              {step7Result && <div className="matching-table-wrap step7-table-wrap matching-table-wide"><table className="matching-table step7-table"><thead><tr><th>Floor Tag</th><th>Unit Plan</th><th>Qty</th><th>Merge Qty</th></tr></thead><tbody>
                {step7DisplayRows.map(item => {
                  const row = item.sourceRow;
                  const tag = row.tag;
                  const groupIds = step7Result.summary_rows.filter(summary => String(summary.Name ?? "") === tag).map(summary => String(summary["Group ID"] ?? "")).filter(Boolean);
                  const selected = item.records.some(record => selectedObjects.includes(`detection:${record.tag_id}`) || selectedObjects.includes(`markup:${record.tag_id}`));
                  const expanded = expandedMatchingTags[tag] ?? false;
                  return <Fragment key={tag}>
                    <tr className={`step7-compact-row ${selected ? "step7-selected-row" : ""}`} onClick={() => selectMatchingRecord(item.records[0], tag)}>
                      <td className="step7-floor-tag-cell"><span>{tag}</span>{item.records.length > 1 && <button className="step7-occurrence-toggle" aria-label={`${expanded ? "Hide" : "Show"} ${item.records.length} occurrences of ${tag}`} aria-expanded={expanded} title={`${item.records.length} occurrences`} onClick={event => { event.stopPropagation(); setExpandedMatchingTags(current => ({ ...current, [tag]: !expanded })); }}>{expanded ? "?" : "+"}</button>}{row.manual && <span className="manual-assignment-badge">Manual</span>}</td>
                      <td className="step7-plan-cell"><select aria-label={`Assign ${tag} to a Unit Plan`} value={item.plan} onClick={event => event.stopPropagation()} onChange={event => { setStep7Assignments(current => ({ ...current, [step7Identity]: { ...(current[step7Identity] ?? {}), [tag]: event.target.value } })); setMatchesConfirmed(false); }}><option value="(not placed)">Not placed</option>{step7Result.plans.map(plan => <option key={plan} value={plan}>{plan}</option>)}</select></td>
                      <td className="step7-qty-cell"><input className="step7-qty-input" aria-label={`Calculated quantity for ${tag}`} type="number" min="0" step="1" value={row.qty} onClick={event => event.stopPropagation()} onChange={event => { const value = Number(event.target.value); if (!Number.isInteger(value) || value < 0) return; setStep7QtyCorrections(current => ({ ...current, [step7Identity]: { ...(current[step7Identity] ?? {}), ...Object.fromEntries(groupIds.map(id => [id, value])) } })); setMatchesConfirmed(false); }}/></td>
                      <td className="step7-merge-cell">{item.planMergeQty}</td>
                    </tr>
                    {expanded && <tr className="step7-occurrence-details-row"><td colSpan={4}><div className="step7-occurrence-details"><strong>{tag} occurrences</strong><table><thead><tr><th>Page</th><th>Original detected name</th><th>Record ID</th><th>Location (PDF)</th></tr></thead><tbody>{item.records.map(record => <tr key={record.tag_id} onClick={() => selectMatchingRecord(record, tag)}><td>Page {record.page}</td><td>{String(record.original_unit ?? record.unit ?? tag)}</td><td>{record.tag_id}</td><td>{Number(record.x ?? 0).toFixed(1)}, {Number(record.y ?? 0).toFixed(1)}</td></tr>)}</tbody></table></div></td></tr>}
                  </Fragment>;
                })}
                <tr className="step7-total-row"><th>Grand Total</th><td></td><th>{step7Result.totals.qty}</th><th>{step7Result.totals.merged}</th></tr>
              </tbody></table></div>}
              <div className="matching-finalize"><button onClick={() => setMatchesConfirmed(true)}>{matchesConfirmed ? "Assignments Saved" : "Confirm Assignments"}</button><button disabled={!matchesConfirmed || step7Busy} onClick={() => void exportFinalMatrixXlsx()}><ArrowDownToLine size={14}/>Export Final Unit Matrix Excel</button></div>
              {matchesConfirmed && <span className="panel-hint">Assignments confirmed and saved for this PDF.</span>}
            </>}
          </div>}
          {bottomWorkspaceTab === "shared-building" && <div className="shared-building-workspace">
            {!activeDoc ? <div className="matching-empty">Open a PDF to configure shared buildings.</div> : <>
              <header className="shared-building-heading"><div><strong>Shared Building</strong><span>Assign explicit building names to drawing pages. A page with multiple buildings shares its physical tags using the existing Python calculation.</span></div></header>
              <section className="page-building-config shared-building-editor" aria-label="Page-level shared-building configuration">
                <label>Drawing Page<select aria-label="Shared Building drawing page" value={buildingConfigPage} onChange={event => setBuildingConfigPage(Number(event.target.value))}>{floorPages.map(page => <option key={page} value={page}>Page {page}</option>)}</select></label>
                <div className="building-name-add"><label>Building Names<input aria-label="Add building name" value={buildingNameInput} onChange={event => setBuildingNameInput(event.target.value)} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); const name = buildingNameInput.trim().replace(/\s+/g, " "); if (name && !currentBuildingDraft.some(item => item.toLocaleLowerCase() === name.toLocaleLowerCase())) setBuildingConfigDrafts(current => ({ ...current, [buildingConfigDraftKey]: [...currentBuildingDraft, name] })); setBuildingNameInput(""); } }} placeholder="Enter a building name"/></label><button onClick={() => { const name = buildingNameInput.trim().replace(/\s+/g, " "); if (name && !currentBuildingDraft.some(item => item.toLocaleLowerCase() === name.toLocaleLowerCase())) setBuildingConfigDrafts(current => ({ ...current, [buildingConfigDraftKey]: [...currentBuildingDraft, name] })); setBuildingNameInput(""); }}>Add Building</button></div>
                <p>This is page-level configuration, separate from individual record Building corrections. Building names and page relationships are saved per PDF.</p>
                <div className="building-draft-list">{currentBuildingDraft.length ? currentBuildingDraft.map((name, index) => <div className="building-draft-row" key={`${buildingConfigPage}:${index}`}><input aria-label={`Building name ${index + 1}`} value={name} onChange={event => setBuildingConfigDrafts(current => ({ ...current, [buildingConfigDraftKey]: currentBuildingDraft.map((item, position) => position === index ? event.target.value : item) }))}/><button title={`Remove ${name}`} aria-label={`Remove ${name}`} onClick={() => setBuildingConfigDrafts(current => ({ ...current, [buildingConfigDraftKey]: currentBuildingDraft.filter((_, position) => position !== index) }))}><Trash2 size={13}/> Remove</button></div>) : <span className="muted">No building names added. Tags on this page will count once.</span>}</div>
                <button className="primary-button" onClick={() => { const names = [...new Set(currentBuildingDraft.map(name => name.trim().replace(/\s+/g, " ")).filter(Boolean).filter((name, index, all) => all.findIndex(item => item.toLocaleLowerCase() === name.toLocaleLowerCase()) === index))]; setPageBuildings(current => { const next = { ...(current[step7Identity] ?? {}) }; if (names.length) next[String(buildingConfigPage)] = names; else delete next[String(buildingConfigPage)]; return { ...current, [step7Identity]: next }; }); setBuildingConfigDrafts(current => ({ ...current, [buildingConfigDraftKey]: names })); setMatchesConfirmed(false); }}>Save Page Buildings</button>
              </section>
              <section className="shared-building-summary">
                <div className="shared-summary-panel"><h3>Saved Page Configurations</h3>{Object.entries(step7Buildings).sort(([a], [b]) => Number(a) - Number(b)).length ? <table><thead><tr><th>Drawing Page</th><th>Building Names</th><th>Sharing Factor</th></tr></thead><tbody>{Object.entries(step7Buildings).sort(([a], [b]) => Number(a) - Number(b)).map(([page, names]) => <tr key={page}><td>Page {page}</td><td>{names.join(", ")}</td><td>?{Math.max(1, names.length)}</td></tr>)}</tbody></table> : <p>No page configurations saved for this PDF.</p>}</div>
                <div className="shared-summary-panel"><h3>Building-wise Physical Qty</h3>{configuredBuildingQuantities.length ? <table><thead><tr><th>Building</th><th>Drawing Page</th><th>Physical Tag Occurrences</th></tr></thead><tbody>{configuredBuildingQuantities.map((item, index) => <tr key={`${item.page}:${item.building}:${index}`}><td>{item.building}</td><td>Page {item.page}</td><td>{item.physicalQty}</td></tr>)}</tbody></table> : <p>Assign building names to a page to see its physical tag occurrences per building.</p>}</div>
                <div className="shared-summary-panel"><h3>Floor Tag Qty (Python Calculation)</h3>{backendFloorQuantityRows.length ? <table><thead><tr><th>Floor Tag</th><th>Physical Detected Qty</th><th>Calculated Qty</th></tr></thead><tbody>{backendFloorQuantityRows.map(row => <tr key={row.name}><td>{row.name}</td><td>{row.detectedQty}</td><td>{row.calculatedQty}</td></tr>)}</tbody></table> : <p>Run both detection workflows to view calculated tag quantities.</p>}</div>
                <p className="shared-summary-note">The existing React/Python calculation returns page-shared Floor Tag quantities and the Unit Matrix totals above. It does not expose a floor-by-floor aggregate; no floor quantities are inferred here. Physical counts by building are based on actual detection records.</p>
              </section>
            </>}
          </div>}
        </section>
      </section>

      <aside className="properties-panel" style={{ display: activeNav === "Properties" && leftPanelOpen ? "flex" : "none", width: leftPanelWidth, flexBasis: leftPanelWidth }}>
        <div className="panel-heading"><span>Properties</span><button title="Close Properties panel" onClick={() => setActiveNav("Documents")}><PanelRightClose size={15}/></button></div>
        {selectedDetection ? <div className="properties-content"><span className="properties-icon"><FileText size={20}/></span><strong>{effectiveName(selectedDetection) || "Unnamed detected record"}</strong><span className="muted">{selectedDetection.record_kind === "floor-plan" ? "Floor Plan physical tag occurrence" : "Unit Label record"}</span><div className="property-divider"/><div className="property-row"><span>Original value</span><strong>{selectedDetection.original_unit || selectedDetection.unit || "—"}</strong></div><label className="property-edit">Corrected value<input value={selectedDetectionReview.correctedUnit ?? ""} placeholder="No correction" onChange={e => { setDetectionReview(items => ({ ...items, [selectedDetectionReviewKey]: { ...items[selectedDetectionReviewKey], status: items[selectedDetectionReviewKey]?.status || "Manually Corrected", correctedUnit: e.target.value } })); setMatchesConfirmed(false); }}/></label><label className="property-edit">Record type<select value={String(selectedDetection.record_kind)} onChange={event => correctDetection(selectedDetection, { record_kind: event.target.value })}><option value="floor-plan">Floor Plan Tag</option><option value="unit-label">Unit Label</option></select></label><label className="property-edit">Building<input value={selectedDetectionReview.building ?? ""} onChange={event => setDetectionReview(items => ({ ...items, [selectedDetectionReviewKey]: { ...items[selectedDetectionReviewKey], status: items[selectedDetectionReviewKey]?.status ?? "Needs Review", correctedUnit: items[selectedDetectionReviewKey]?.correctedUnit ?? "", building: event.target.value } }))}/></label><label className="property-edit">Floor<input value={selectedDetectionReview.floor ?? ""} onChange={event => setDetectionReview(items => ({ ...items, [selectedDetectionReviewKey]: { ...items[selectedDetectionReviewKey], status: items[selectedDetectionReviewKey]?.status ?? "Needs Review", correctedUnit: items[selectedDetectionReviewKey]?.correctedUnit ?? "", floor: event.target.value } }))}/></label><label className="property-edit">PDF X coordinate<input type="number" value={Number(selectedDetection.x.toFixed(2))} onChange={event => correctDetection(selectedDetection, { x: Number(event.target.value) })}/></label><label className="property-edit">PDF Y coordinate<input type="number" value={Number(selectedDetection.y.toFixed(2))} onChange={event => correctDetection(selectedDetection, { y: Number(event.target.value) })}/></label><div className="property-row"><span>Tag ID</span><strong>{selectedDetection.tag_id}</strong></div><div className="property-row"><span>Page</span><strong>{selectedDetection.page}</strong></div><div className="property-row"><span>Source text</span><strong>{String(selectedDetection.matched_text ?? selectedDetection.source_text ?? "—")}</strong></div><div className="property-row"><span>Source</span><strong>{String(selectedDetection.source ?? "Detection")}</strong></div><div className="review-actions"><button onClick={() => setDetectionReview(items => ({ ...items, [selectedDetectionReviewKey]: { ...items[selectedDetectionReviewKey], status: "Accepted", correctedUnit: items[selectedDetectionReviewKey]?.correctedUnit ?? "" } }))}>Accept</button><button onClick={() => setDetectionReview(items => ({ ...items, [selectedDetectionReviewKey]: { ...items[selectedDetectionReviewKey], status: "Needs Review", correctedUnit: items[selectedDetectionReviewKey]?.correctedUnit ?? "" } }))}>Needs Review</button></div><p className="panel-note">Corrections, assignments, and coordinates are local review overlays. Original detection records and the uploaded PDF remain unchanged.</p></div>
          : selectedMark ? <div className="properties-content"><span className="properties-icon"><Plus size={20}/></span><strong>{selectedMark.subject}</strong><span className="muted">Manual {selectedMark.type} markup</span><div className="property-divider"/><label className="property-edit">Subject<input value={selectedMark.subject} onChange={e => updateManualMarks((activeDoc?.marks ?? []).map(m => m.id === selectedMark.id ? { ...m, subject: e.target.value } : m))}/></label>{selectedMark.recordKind && <label className="property-edit">Record type<select value={selectedMark.recordKind} onChange={event => { const value = event.target.value as "floor-plan" | "unit-label"; updateManualMarks((activeDoc?.marks ?? []).map(m => m.id === selectedMark.id ? { ...m, recordKind: value } : m)); setMatchesConfirmed(false); }}><option value="floor-plan">Floor Plan Tag</option><option value="unit-label">Unit Label</option></select></label>}<label className="property-edit">PDF X coordinate<input type="number" value={Number(selectedMark.x.toFixed(2))} onChange={event => updateManualMarks((activeDoc?.marks ?? []).map(m => m.id === selectedMark.id ? { ...m, x: Number(event.target.value) } : m))}/></label><label className="property-edit">PDF Y coordinate<input type="number" value={Number(selectedMark.y.toFixed(2))} onChange={event => updateManualMarks((activeDoc?.marks ?? []).map(m => m.id === selectedMark.id ? { ...m, y: Number(event.target.value) } : m))}/></label><div className="property-row"><span>Page</span><strong>{selectedMark.page}</strong></div><div className="property-row"><span>Quantity</span><strong>{selectedMark.quantity}</strong></div>{selectedMark.lengthInches !== undefined && <div className="property-row"><span>Length</span><strong>{selectedMark.lengthInches.toFixed(2)} in</strong></div>}<button className="delete-markup" onClick={() => { updateManualMarks((activeDoc?.marks ?? []).filter(mark => mark.id !== selectedMark.id)); setSelectedMarkId(null); }}>Delete local markup</button></div>
          : activeDoc ? <div className="properties-content"><span className="properties-icon"><FileText size={20}/></span><strong>{activeDoc.filename}</strong><span className="muted">PDF document</span><div className="property-divider"/><div className="property-row"><span>Pages</span><strong>{activeDoc.page_count}</strong></div><div className="property-row"><span>Current page</span><strong>{primaryView.page}</strong></div><div className="property-row"><span>Sheet</span><strong>{activeDoc.pages[primaryView.page - 1]?.sheet.sheet || "Ã¢â‚¬â€"}</strong></div><div className="property-row"><span>Page size</span><strong>{activeDoc.pages[primaryView.page - 1]?.width.toFixed(0)} Ãƒâ€” {activeDoc.pages[primaryView.page - 1]?.height.toFixed(0)} pt</strong></div><div className="property-row"><span>API session</span><strong>Connected</strong></div><p className="panel-note">Manual count and measurement annotations remain in this browser session.</p></div> : <div className="empty-properties"><Settings2 size={20}/><strong>No selection</strong><span>Select a document or markup to view its properties.</span></div>}
        <div className="property-bottom"><span>Manual markup edits are local to this browser session.</span></div>
      </aside>
    </section>

    <footer className="status-bar"><span>Unit Matrix Ã‚Â· PDF workspace</span><span>{activeDoc ? `${activeDoc.filename} Ã‚Â· Page ${primaryView.page} of ${activeDoc.page_count}` : "Ready"}</span><span>{apiOnline ? "Connected to local Python workflows" : "API unavailable"}{error ? ` Ã‚Â· ${error}` : ""}</span></footer>
    {scaleDialogOpen && activeDoc && <div className="confirm-scrim" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) setScaleDialogOpen(false); }}><section className="scale-dialog" role="dialog" aria-modal="true" aria-labelledby="scale-title"><header><strong id="scale-title">Apply Scale</strong><button aria-label="Close" onClick={() => setScaleDialogOpen(false)}><X size={15}/></button></header><label>Pages<select value={scaleScope} onChange={e => setScaleScope(e.target.value)}><option>Current Page</option><option>All Pages</option><option>Selected Pages</option><option>Custom Range</option></select></label>{scaleScope === "Custom Range" && <label>Page range<input value={customPageRange} onChange={e => setCustomPageRange(e.target.value)} placeholder="1-5"/></label>}{scaleScope === "Selected Pages" && <small>Selected workflow pages: {workflowSelection.join(", ") || "none selected"}</small>}<label>Scale<select value={scalePreset} onChange={e => setScalePreset(e.target.value)}><option value="Custom">Custom</option>{Object.keys(scalePresets).map(preset => <option key={preset}>{preset}</option>)}</select></label>{scalePreset === "Custom" && <div className="scale-custom-row"><label>Drawing length<input type="number" min="0.0001" step="any" value={paperLength} onChange={e => setPaperLength(e.target.value)}/></label><select aria-label="Drawing unit" value={paperUnit} onChange={e => setPaperUnit(e.target.value)}><option value="in">in</option><option value="mm">mm</option><option value="cm">cm</option><option value="m">m</option><option value="ft">ft</option></select><span>equals</span><label>Real length<input type="number" min="0.0001" step="any" value={realLength} onChange={e => setRealLength(e.target.value)}/></label><select aria-label="Real unit" value={realUnit} onChange={e => setRealUnit(e.target.value)}><option value="ft">ft</option><option value="in">in</option><option value="mm">mm</option><option value="cm">cm</option><option value="m">m</option></select></div>}<label className="scale-check"><input type="checkbox" checked={separateY} onChange={e => setSeparateY(e.target.checked)}/> Separate Y Scale</label>{separateY && <label>Y real length<input type="number" min="0.0001" step="any" value={yRealLength} onChange={e => setYRealLength(e.target.value)}/></label>}<label>Precision<select value={scalePrecision} onChange={e => setScalePrecision(Number(e.target.value))}><option value={0}>0 decimals</option><option value={1}>1 decimal</option><option value={2}>2 decimals</option><option value={3}>3 decimals</option></select></label>{error && <div className="error-banner" role="alert">{error}</div>}<footer><button onClick={() => setScaleDialogOpen(false)}>Cancel</button><button className="primary-button" onClick={applyPageScale}>Apply Scale</button></footer></section></div>}
    {addTagLocation && <div className="confirm-scrim" role="presentation"><section className="scale-dialog add-tag-dialog" role="dialog" aria-modal="true" aria-labelledby="add-tag-title"><header><strong id="add-tag-title">Add Tag · Page {addTagLocation.page}</strong><button aria-label="Close" onClick={() => { setAddTagLocation(null); setActiveTool("select"); }}><X size={15}/></button></header><label>Tag name<input autoFocus value={addTagName} onChange={event => setAddTagName(event.target.value)} onKeyDown={event => { if (event.key === "Enter") saveManualTag(); }}/></label><label>Record type<select value={addTagKind} onChange={event => setAddTagKind(event.target.value as "floor-plan" | "unit-label")}><option value="floor-plan">Floor Plan Tag</option><option value="unit-label">Unit Label</option></select></label><small>Location is stored in PDF page coordinates ({addTagLocation.x.toFixed(1)}, {addTagLocation.y.toFixed(1)}).</small>{error && <div className="error-banner" role="alert">{error}</div>}<footer><button onClick={() => { setAddTagLocation(null); setActiveTool("select"); }}>Cancel</button><button className="primary-button" disabled={!addTagName.trim()} onClick={saveManualTag}>Save Tag</button></footer></section></div>}
    {contextMarkup && <div className="context-menu" style={{ left: Math.min(contextMarkup.x, window.innerWidth - 190), top: Math.min(contextMarkup.y, window.innerHeight - 170) }} onMouseLeave={() => setContextMarkup(null)}><button onClick={() => { setSelectedMarkId(contextMarkup.id); setSelectedDetectionId(null); setContextMarkup(null); }}>Select</button><button onClick={() => { const mark = allMarks.find(item => item.id === contextMarkup.id); if (mark && activeDoc) { const duplicate = { ...mark, id: crypto.randomUUID(), subject: `${mark.subject} copy` }; updateManualMarks([...activeDoc.marks, duplicate]); setSelectedMarkId(duplicate.id); } setContextMarkup(null); }}>Duplicate</button><button onClick={() => { setCopiedMarkup(allMarks.find(item => item.id === contextMarkup.id) ?? null); setContextMarkup(null); }}>Copy</button><button disabled={!copiedMarkup || !activeDoc} onClick={() => { if (copiedMarkup && activeDoc) { const paste = { ...copiedMarkup, id: crypto.randomUUID(), page: primaryView.page, subject: `${copiedMarkup.subject} copy` }; updateManualMarks([...activeDoc.marks, paste]); setSelectedMarkId(paste.id); } setContextMarkup(null); }}>Paste</button><button className="context-danger" onClick={() => { const mark = allMarks.find(item => item.id === contextMarkup.id); if (mark && window.confirm(`Delete local markup ${mark.subject}?`)) { if (activeDoc) updateManualMarks(activeDoc.marks.filter(item => item.id !== mark.id)); if (selectedMarkId === mark.id) setSelectedMarkId(null); } setContextMarkup(null); }}>Delete?</button></div>}
    {confirmRemove && <div className="confirm-scrim" role="presentation"><div className="confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="remove-title"><strong id="remove-title">Remove {documents.find(doc => doc.document_id === confirmRemove)?.filename ?? "document"}?</strong><p>This closes the PDF in this browser workspace and discards its browser-only manual markups and review edits. Original detection records are not modified; API sessions remain temporary until the backend restarts.</p><div><button onClick={() => setConfirmRemove(null)}>Cancel</button><button className="danger-button" onClick={() => { removeDocument(confirmRemove); setConfirmRemove(null); }}>Remove</button></div></div></div>}
  </main>;
}

createRoot(document.getElementById("root")!).render(<App/>);

