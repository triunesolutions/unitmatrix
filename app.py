"""Unit Matrix — Review build.

Upload a drawing set, pick the floor-plan sheets, count the unit tags, then walk the
manager through every detection one key-press at a time: Enter keeps it, the cross
deletes it. Anything the program missed is added by clicking straight onto the sheet.

Speed notes: the page picker is rendered only until the count is run, and the review and
viewer are fragments, so a key-press reruns one block instead of the whole script.
"""
from __future__ import annotations

import hashlib
import base64
from html import escape as html_escape
from concurrent.futures import Future, ThreadPoolExecutor
import io
import math
import re
import sys
import threading
import zlib
import uuid
from contextlib import nullcontext
from pathlib import Path

import pandas as pd
import pymupdf as fitz
import streamlit as st
from PIL import Image, ImageDraw

import streamlit.components.v1 as components

from core.pdf_workflows import count_page, scan_pdf
from core.bluebeam import open_tagged_pdf_in_bluebeam, save_tagged_pdf
from core.building_suggestions import (selected_suggestion_names,
                                       suggest_building_names)
from core.export import build_pdf, build_xlsx, label_of, summarise
from core.floor_correspondence import (affine_from_anchors, make_copied_tag,
                                       propose_matches, registration_error)
from core.match import UNASSIGNED, matching_totals, merged_rows, normalise, parents
from core.markups import displayed_tag, move_markup, restore_markup_position
from core.review_crop import pixmap_origin, review_crop_rect, review_view_size
from core.summary import (build_summary, group_id, natural_key, summary_pairs,
                          summary_totals)
from core.shared_buildings import (ALL_BUILDINGS, all_building_names,
                                   apply_bulk_building_names, assigned_buildings,
                                   build_annotation_records,
                                   build_shared_summary, original_tag_id,
                                   parse_building_names,
                                   set_page_buildings,
                                   sync_shared_building_page_selection,
                                   visible_annotation_records)
from core.selection import existing_record_ids, toggle_selection
from core.tagdelete import (archive_record_batch, archive_record_delete,
                            restore_record_delete)
from core.tagrename import normalised_original, propagate_rename
from core.unitlabels import detect_unit_labels, suggest_unit_label_pages

# Drag-and-drop matcher. A plain HTML/JS component served from the project, so it needs
# no extra package: it speaks Streamlit's postMessage protocol directly.
matcher = components.declare_component(
    "unit_plan_matcher", path=str(Path(__file__).parent / "components" / "matcher"))
tag_viewer = components.declare_component(
    "unit_matrix_tag_viewer", path=str(Path(__file__).parent / "components" / "tag_viewer"))
page_viewer = components.declare_component(
    "unit_matrix_page_viewer", path=str(Path(__file__).parent / "components" / "page_viewer"))
tag_table = components.declare_component(
    "unit_matrix_tag_table", path=str(Path(__file__).parent / "components" / "tag_table"))
floor_correspondence_view = components.declare_component(
    "unit_matrix_floor_correspondence",
    path=str(Path(__file__).parent / "components" / "floor_correspondence"))

st.set_page_config(page_title="Unit Matrix — Review", page_icon="✅", layout="wide")

st.markdown("""
<style>
.stTabs [data-baseweb="tab-list"] {
  position: sticky;
  top: 0;
  z-index: 20;
  background: #fff;
  padding: .35rem .25rem;
  border-bottom: 1px solid #d8dee5;
}
.stTabs [data-baseweb="tab"] { min-height: 2.4rem; }
.stTabs [data-baseweb="tab"] p { font-weight: 600; }
.unitmatrix-document-tab {
  position: sticky; top: 3.1rem; z-index: 18; display: inline-flex; gap: 1.5rem;
  align-items: center; margin: .1rem 0 .5rem; padding: .45rem .8rem;
  border: 1px solid #b8c7d5; border-bottom: 2px solid #245b87;
  border-radius: .35rem .35rem 0 0; background: #f5f8fa; color: #203b50;
  font-weight: 600;
}
.unitmatrix-icon-rail button { min-height: 2.4rem; width: 2.7rem; padding: .2rem; }
[data-testid="stMainBlockContainer"] { padding-top: 1rem !important; padding-bottom: .5rem !important; }
.st-key-floor_page_dock, .st-key-markups_dock_tags, .st-key-markups_dock_units {
  overflow: auto; overscroll-behavior: contain;
}
.unitmatrix-dock { max-height: calc(100vh - 12rem); overflow-y: auto; overscroll-behavior: contain; }
.st-key-section3_sidebar_tags, .st-key-section3_sidebar_units,
.st-key-section4_sidebar {
  height: 100%; max-height: 100%; min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: .4rem;
}
.st-key-review_workspace_tags, .st-key-review_workspace_units {
  height: calc(100vh - 250px) !important; min-height: 360px !important;
  max-height: 620px !important; overflow: visible;
}
.st-key-review_workspace_tags > div[data-testid="stHorizontalBlock"],
.st-key-review_workspace_units > div[data-testid="stHorizontalBlock"] {
  height: 100% !important; min-height: 0 !important; align-items: stretch;
}
.st-key-review_workspace_tags > div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"],
.st-key-review_workspace_units > div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
  height: 100% !important; min-height: 0 !important; max-height: 100% !important;
}
.unitmatrix-icon-rail { height: 100% !important; max-height: 100% !important; overflow-y: auto !important; }
.st-key-review_workspace_tags > div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child > div[data-testid="stVerticalBlock"],
.st-key-review_workspace_units > div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:last-child > div[data-testid="stVerticalBlock"] {
  height: 100% !important; min-height: 0 !important; max-height: 100% !important;
  display: flex; flex-direction: column; gap: .15rem; overflow: hidden;
}
.st-key-dock_panel_tags, .st-key-dock_panel_units { height: 100% !important; max-height: 100% !important; }
.st-key-review_workspace_tags iframe[title*="page_viewer"],
.st-key-review_workspace_units iframe[title*="page_viewer"] { max-height: 100%; }
@media (max-width: 900px) {
  .st-key-section3_sidebar_tags, .st-key-section3_sidebar_units,
  .st-key-section4_sidebar { max-height: 52vh; }
}
</style>
""", unsafe_allow_html=True)


def render_workspace_splitter(splitter_id: str, collapsed: bool = False) -> None:
    """Resize the adjacent Streamlit columns in-browser without causing reruns."""
    storage_key = f"unitmatrix-splitter-{re.sub(r'[^a-zA-Z0-9_-]', '', splitter_id)}"
    rail_button_key = (f"dock_{splitter_id.removeprefix('review-')}_Pages"
                       if splitter_id.startswith("review-") else "")
    components.html(f"""
    <style>
      html,body{{margin:0;width:100%;height:100%;overflow:visible;background:transparent}}
      #track{{height:100%;min-height:520px;display:flex;align-items:center;justify-content:center;position:relative}}
      #bar{{position:absolute;left:50%;top:0;bottom:0;width:4px;transform:translateX(-50%);background:#c6cdd4;border-radius:4px;cursor:col-resize;touch-action:none}}
      #bar:hover,#bar.dragging{{background:#214f7d}}
      #toggle{{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);z-index:2;width:22px;height:36px;padding:0;border:1px solid #aeb8c2;border-radius:5px;background:#fff;color:#263238;font:600 16px Arial;cursor:pointer;box-shadow:0 1px 4px #0002}}
      #toggle:hover{{background:#edf3f8}}
    </style>
    <div id="track"><div id="bar" role="separator" aria-orientation="vertical" aria-label="Resize sidebar"></div><button id="toggle" type="button" title="Collapse sidebar" aria-label="Collapse sidebar">‹</button></div>
    <script>
    (()=>{{
      const key={storage_key!r},forceCollapsed={str(collapsed).lower()},railButtonKey={rail_button_key!r};let tries=0,drag=null,lastWidth=0;
      const bar=document.getElementById('bar'),toggle=document.getElementById('toggle');
      function init(){{
        const parentDoc=window.parent&&window.parent.document;
        const railButton=parentDoc&&railButtonKey&&parentDoc.querySelector(`.st-key-${{railButtonKey}}`);
        const rail=railButton&&railButton.closest('[data-testid="stColumn"]');
        const frame=window.frameElement,slot=frame&&frame.closest('[data-testid="stColumn"]');
        const row=(rail&&rail.parentElement)||(slot&&slot.parentElement);
        const cols=row?Array.from(row.children).filter(el=>el.getAttribute('data-testid')==='stColumn'):[];
        if(cols.length<3){{if(tries++<60)setTimeout(init,50);return}}
        const side=rail?cols[1]:cols[0],handle=rail?cols[2]:cols[1],main=rail?cols[3]:cols[2],total=()=>row.clientWidth;
        if(rail){{rail.classList.add('unitmatrix-icon-rail');rail.style.flex='0 0 48px';rail.style.width='48px';rail.style.minWidth='48px';rail.style.maxWidth='48px'}}
        const limits=()=>[Math.min(220,total()*.34),Math.max(Math.min(220,total()*.34),Math.min(520,total()*.42))];
        function setWidth(value,save=false){{
          const [min,max]=limits(),width=Math.max(min,Math.min(max,value));lastWidth=width;
          if(rail){{rail.style.flex='0 0 48px';rail.style.width='48px';rail.style.minWidth='48px';rail.style.maxWidth='48px'}}
          side.style.display='';side.style.flex=`0 0 ${{width}}px`;side.style.width=`${{width}}px`;side.style.minWidth=`${{width}}px`;side.style.maxWidth=`${{width}}px`;
          handle.style.flex='0 0 14px';handle.style.width='14px';main.style.flex='1 1 0%';main.style.width='0px';main.style.minWidth='0';main.style.maxWidth='none';
          if(save)localStorage.setItem(key,JSON.stringify({{width,collapsed:false}}));
        }}
        function collapse(value,save=true){{
          const saved=JSON.parse(localStorage.getItem(key)||'{{}}');
          if(value){{if(lastWidth) saved.width=lastWidth;side.style.display='none';main.style.flex='1 1 0%';main.style.width='0px';main.style.minWidth='0';main.style.maxWidth='none';toggle.textContent='›';toggle.title='Expand sidebar';toggle.setAttribute('aria-label','Expand sidebar');}}
          else{{side.style.display='';setWidth(saved.width||total()*.22,false);toggle.textContent='‹';toggle.title='Collapse sidebar';toggle.setAttribute('aria-label','Collapse sidebar');}}
          saved.collapsed=value;if(save)localStorage.setItem(key,JSON.stringify(saved));
        }}
        const saved=JSON.parse(localStorage.getItem(key)||'{{}}');
        if(forceCollapsed)collapse(true,false);else{{collapse(false,false);if(saved.width)setWidth(saved.width,false)}}
        toggle.onclick=()=>{{const isCollapsed=side.style.display==='none';collapse(!isCollapsed)}};
        bar.onpointerdown=e=>{{if(e.button!==0)return;drag={{x:e.clientX,width:side.getBoundingClientRect().width}};bar.setPointerCapture(e.pointerId);bar.classList.add('dragging');e.preventDefault()}};
        bar.onpointermove=e=>{{if(!drag)return;setWidth(drag.width+e.clientX-drag.x);e.preventDefault()}};
        const finish=e=>{{if(!drag)return;drag=null;bar.classList.remove('dragging');localStorage.setItem(key,JSON.stringify({{width:lastWidth,collapsed:false}}));}};
        bar.onpointerup=finish;bar.onpointercancel=finish;
        window.addEventListener('resize',()=>{{if(side.style.display!=='none')setWidth(lastWidth||total()*.22)}});
      }}
      init();
    }})();
    </script>
    """, height=560, scrolling=False)


def render_viewer_table_splitter(splitter_id: str, collapsed: bool = False) -> None:
    """Resize the drawing viewport and Tag Table independently in the browser."""
    storage_key = f"unitmatrix-viewer-table-{re.sub(r'[^a-zA-Z0-9_-]', '', splitter_id)}"
    if collapsed:
        components.html(f"""
        <script>
        (()=>{{const key={storage_key!r};let tries=0;function resize(){{
          const frame=window.frameElement,col=frame&&frame.closest('[data-testid="stColumn"]');
          const viewer=col&&col.querySelector('iframe[title*="page_viewer"]');
          if(!viewer){{if(tries++<80)setTimeout(resize,50);return}}
          let saved={{}};try{{saved=JSON.parse(localStorage.getItem(key)||'{{}}')}}catch(_){{}}
          const parentHeight=window.parent.innerHeight||768;
            const height=Math.max(300,Math.min(700,parentHeight-300));
          viewer.style.height=`${{height+80}}px`;
          viewer.contentWindow.postMessage({{type:'unitmatrix:viewerResize',height}},'*');
        }}resize()}})();
        </script>
        """, height=1, scrolling=False)
        return
    components.html(f"""
    <style>
      html,body{{margin:0;width:100%;height:100%;overflow:visible;background:transparent}}
      #track{{height:14px;display:flex;align-items:center;position:relative}}
      #bar{{position:absolute;left:0;right:0;top:5px;height:4px;background:#c6cdd4;border-radius:4px;cursor:row-resize;touch-action:none}}
      #bar:hover,#bar.dragging{{background:#214f7d}}
      #grip{{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:42px;height:8px;border:1px solid #aeb8c2;border-radius:5px;background:#fff;pointer-events:none}}
    </style>
    <div id="track"><div id="bar" role="separator" aria-orientation="horizontal" aria-label="Resize drawing and tag table"><div id="grip"></div></div></div>
    <script>
    (()=>{{
      const key={storage_key!r};let tries=0,drag=null,viewer=null,table=null,col=null,raf=0,pending=null;
      const bar=document.getElementById('bar');
      const clamp=(n,lo,hi)=>Math.max(lo,Math.min(hi,n));
      function init(){{
        const frame=window.frameElement;col=frame&&frame.closest('[data-testid="stColumn"]');
        viewer=col&&col.querySelector('iframe[title*="page_viewer"]');
        table=col&&col.querySelector('iframe[title*="tag_table"]');
        if(!viewer||!table){{if(tries++<80)setTimeout(init,50);return}}
        const saved=JSON.parse(localStorage.getItem(key)||'{{}}');
        const screenHeight=window.parent.innerHeight||900;
        const viewerHeight=Number(saved.viewer)||clamp(screenHeight*.34,240,480);
        const tableHeight=Number(saved.table)||clamp(screenHeight*.13,90,180);
        apply(viewerHeight,tableHeight,false);
        bar.onpointerdown=e=>{{if(e.button!==0)return;drag={{y:e.clientY,viewer:current.viewer,table:current.table,total:current.viewer+current.table}};bar.setPointerCapture(e.pointerId);bar.classList.add('dragging');e.preventDefault()}};
        bar.onpointermove=e=>{{if(!drag)return;pending={{viewer:drag.viewer+e.clientY-drag.y,total:drag.total}};if(!raf)raf=requestAnimationFrame(()=>{{raf=0;const p=pending;pending=null;const minViewer=220,minTable=80,maxViewer=680,maxTable=340;const lo=Math.max(minViewer,p.total-maxTable),hi=Math.min(maxViewer,p.total-minTable);const next=clamp(p.viewer,lo,hi);apply(next,p.total-next,false)}});e.preventDefault()}};
        const finish=()=>{{if(!drag)return;drag=null;bar.classList.remove('dragging');localStorage.setItem(key,JSON.stringify(current))}};
        bar.onpointerup=finish;bar.onpointercancel=finish;
      }}
      let current={{viewer:0,table:0}};
      function apply(viewerHeight,tableHeight,save){{
        current={{viewer:viewerHeight,table:tableHeight}};
        viewer.style.height=`${{viewerHeight+80}}px`;table.style.height=`${{tableHeight+54}}px`;
        viewer.contentWindow.postMessage({{type:'unitmatrix:viewerResize',height:viewerHeight}},'*');
        table.contentWindow.postMessage({{type:'unitmatrix:tableResize',height:tableHeight}},'*');
        if(save)localStorage.setItem(key,JSON.stringify(current));
      }}
      init();
    }})();
    </script>
    """, height=14, scrolling=False)

THUMB_ZOOM = 0.16
THUMB_COLUMNS = 5
# The navigator is sized to a fixed width, whatever the sheet: these are 42"x30" drawings,
# so a fixed zoom would give a 600px-wide "thumbnail".
NAV_WIDTH = 230.0
# The review crop: how much of the sheet to show around the tag, in PDF points.
WINDOW = 260.0
REVIEW_CROP_PADDING = 48.0
TAG_BOX = 26.0
# The viewer pane, in screen pixels. Zoom changes how much of the sheet fits in it.
VIEW_W, VIEW_H = 980, 660


def _remove_generated_unit_markups(page: fitz.Page) -> None:
    """Hide prior Unit Matrix review annotations from source-page rasters only.

    The live SVG layer draws the current records. Exported review annotations in an
    uploaded PDF must not be painted into the raster as a second marker layer.
    Unrelated PDF annotations remain visible.
    """
    for annot in list(page.annots() or []):
        info = annot.info
        author = str(info.get("title") or "").strip().casefold()
        subject = str(info.get("subject") or "").strip().casefold()
        if author in {"unit matrix", "triunetakeoff"} \
                and subject in {"floor unit", "unit plan", "unit name"}:
            page.delete_annot(annot)


# ----------------------------------------------------------------- rendering helpers
class PageRenderError(RuntimeError):
    """A PDF page has no usable drawing stream, with a user-facing explanation."""


def _validate_page_streams(doc: fitz.Document, page: fitz.Page, pn: int) -> None:
    """Fail clearly when a page's compressed drawing data is damaged."""
    for xref in page.get_contents() or []:
        filter_type, filter_value = doc.xref_get_key(xref, "Filter")
        if filter_type != "name" or filter_value not in {"/FlateDecode", "/Fl"}:
            continue
        raw = doc.xref_stream_raw(xref) or b""
        try:
            zlib.decompress(raw)
        except zlib.error as exc:
            raise PageRenderError(
                f"Page {pn} contains damaged compressed drawing data. "
                "Re-export this PDF from its source application and upload the re-exported file."
            ) from exc


@st.cache_data(show_spinner=False, max_entries=32)
def thumbnail_batch(file_hash: str, _pdf: bytes, pages: tuple[int, ...],
                    zoom: float = THUMB_ZOOM) -> dict[int, tuple[bytes | None, str | None]]:
    """Render a visible page batch from one PDF open; isolate page-level failures."""
    rendered: dict[int, tuple[bytes | None, str | None]] = {}
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        for pn in pages:
            try:
                page = doc[pn - 1]
                _validate_page_streams(doc, page, pn)
                _remove_generated_unit_markups(page)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                rendered[pn] = (pix.tobytes("jpeg", jpg_quality=82), None)
            except Exception as exc:
                rendered[pn] = (None, str(exc) or f"Page {pn} could not be rendered.")
    return rendered


@st.cache_data(show_spinner=False, max_entries=512)
def thumbnail(file_hash: str, _pdf: bytes, pn: int, zoom: float = THUMB_ZOOM) -> bytes:
    """Return a compact cached JPEG so reruns do not re-encode a PIL image."""
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        page = doc[pn - 1]
        _validate_page_streams(doc, page, pn)
        _remove_generated_unit_markups(page)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes("jpeg", jpg_quality=82)


@st.cache_data(show_spinner=False, max_entries=128)
def full_page(file_hash: str, _pdf: bytes, pn: int) -> tuple[str, int, int]:
    """Full upright page raster; dimensions retain the page's rendered aspect ratio."""
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        page = doc[pn - 1]
        _remove_generated_unit_markups(page)
        pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        return image_data_url(image), pix.width, pix.height


@st.cache_data(show_spinner=False, max_entries=24)
def selection_preview_image(file_hash: str, _pdf: bytes, pn: int) -> tuple[bytes, int, int]:
    """Render and cache a detailed JPEG page for the selection preview panel."""
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        page = doc[pn - 1]
        _validate_page_streams(doc, page, pn)
        _remove_generated_unit_markups(page)
        scale = min(2.0, 4200 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        return pix.tobytes("jpeg", jpg_quality=88), pix.width, pix.height


@st.cache_data(show_spinner=False, max_entries=6)
def review_page_image(file_hash: str, _pdf: bytes, pn: int,
                      layer_on: tuple[int, ...] = (),
                      layer_off: tuple[int, ...] = ()) -> tuple[str, int, int]:
    """Screen-sized review raster with a small bounded cache, isolated from Section 4."""
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        if layer_on or layer_off:
            # set_layer() updates the catalog's default layer array but does not
            # reliably affect the renderer's active optional-content config.
            # Apply visibility to the active UI configuration so pixmaps honor it.
            ocgs = doc.get_ocgs()
            states = {int(xref): True for xref in layer_on}
            states.update({int(xref): False for xref in layer_off})
            names = {str(info.get("name") or f"Layer {xref}"): int(xref)
                     for xref, info in ocgs.items()}
            for config in doc.layer_ui_configs():
                xref = names.get(str(config.get("text", "")))
                if xref in states:
                    doc.set_layer_ui_config(
                        int(config["number"]), action=0 if states[xref] else 2)
        page = doc[pn - 1]
        _remove_generated_unit_markups(page)
        scale = min(1.0, 2600 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=84, optimize=True)
        data = base64.b64encode(buffer.getvalue()).decode("ascii")
        return "data:image/jpeg;base64," + data, pix.width, pix.height


@st.cache_data(show_spinner=False, max_entries=24)
def review_text_obstacles(file_hash: str, _pdf: bytes, pn: int,
                          raster_w: int, raster_h: int) -> list[list[float]]:
    """Return upright PDF text bounds to keep auto-placed labels out of the way."""
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        page = doc[pn - 1]
        sx, sy = raster_w / page.rect.width, raster_h / page.rect.height
        boxes = []
        for block in page.get_text("dict").get("blocks", []):
            for line in block.get("lines", []):
                bounds = (fitz.Rect(line["bbox"]) * page.rotation_matrix).normalize()
                boxes.append([bounds.x0 * sx, bounds.y0 * sy,
                              bounds.x1 * sx, bounds.y1 * sy])
        return boxes


@st.cache_data(show_spinner=False, max_entries=48)
def review_thumbnail(file_hash: str, _pdf: bytes, pn: int) -> Image.Image:
    """Small review-only thumbnail; Section 4 continues to use its existing cache."""
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        page = doc[pn - 1]
        _remove_generated_unit_markups(page)
        scale = min(0.10, 300 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


@st.cache_resource(show_spinner=False)
def _review_render_queue() -> dict:
    return {"executor": ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-review"),
            "lock": threading.Lock(), "pending": {}}


def _review_page(file_hash: str, pdf: bytes, pn: int) -> tuple[str, int, int]:
    queue = _review_render_queue()
    layer_state = st.session_state.get(f"pdf_layers_{file_hash}") or {}
    layer_on = tuple(sorted(int(xref) for xref, visible in layer_state.items() if visible))
    layer_off = tuple(sorted(int(xref) for xref, visible in layer_state.items() if not visible))
    key = (file_hash, pn, layer_on, layer_off)
    with queue["lock"]:
        future: Future | None = queue["pending"].get(key)
    return (future.result() if future is not None
            else review_page_image(file_hash, pdf, pn, layer_on, layer_off))


def _prefetch_review_neighbors(file_hash: str, pdf: bytes, pn: int,
                               page_count: int) -> None:
    queue = _review_render_queue()
    neighbors = {page for page in (pn - 1, pn + 1) if 1 <= page <= page_count}
    new_jobs = []
    with queue["lock"]:
        for key, future in list(queue["pending"].items()):
            if key[0] == file_hash and key[1] not in neighbors:
                future.cancel()
                queue["pending"].pop(key, None)
        for neighbor in neighbors:
            key = (file_hash, neighbor, (), ())
            if key in queue["pending"]:
                continue
            future = queue["executor"].submit(review_page_image, file_hash, pdf, neighbor)
            queue["pending"][key] = future
            new_jobs.append((key, future))
    for key, future in new_jobs:
        future.add_done_callback(
            lambda done, job_key=key: _clear_review_job(queue, job_key, done))


def _clear_review_job(queue: dict, key: tuple, future: Future) -> None:
    with queue["lock"]:
        if queue["pending"].get(key) is future:
            queue["pending"].pop(key, None)


@st.cache_data(show_spinner=False, max_entries=8)
def scan(file_hash: str, _pdf: bytes) -> tuple[int, dict[int, str], dict[int, dict],
                                               dict[int, tuple[float, float]]]:
    return scan_pdf(_pdf)


@st.cache_data(show_spinner=False, max_entries=512)
def tag_counts(file_hash: str, _pdf: bytes, pn: int) -> int:
    """Cache page counts independently so completed work survives later reruns."""
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        return len(count_page(doc[pn - 1], pn))


@st.cache_data(show_spinner=False, max_entries=8)
def rotations(file_hash: str, _pdf: bytes) -> dict[int, tuple[tuple, tuple]]:
    """Per page, the matrices between PDF space and what the viewer sees.

    These sheets are saved rotated (/Rotate 270). Text is extracted in the page's own
    unrotated space, while the rendered picture is upright, so a tag read at y=2366 on a
    portrait 2160x3024 page has to be mapped before it can be drawn on a landscape
    3024x2160 image — without it the boxes land in the wrong place, and a crop near the
    far edge falls off the page entirely and renders as an empty image.
    """
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        return {i: (tuple(p.rotation_matrix), tuple(p.derotation_matrix))
                for i, p in enumerate(doc, start=1)}


def to_view(rot: dict, tag: dict) -> dict:
    """The tag with its box mapped into the coordinates of the rendered page."""
    forward = fitz.Matrix(*rot[int(tag["page"])][0])
    box = (fitz.Rect(float(tag["x"]), float(tag["y"]),
                     float(tag["x"]) + float(tag["w"]),
                     float(tag["y"]) + float(tag["h"])) * forward).normalize()
    return dict(tag, x=box.x0, y=box.y0, w=box.width, h=box.height)


def from_view(rot: dict, pn: int, x: float, y: float) -> tuple[float, float]:
    """A point clicked on the rendered page, back in the coordinates tags are stored in."""
    point = fitz.Point(x, y) * fitz.Matrix(*rot[pn][1])
    return point.x, point.y


@st.cache_data(show_spinner=False, max_entries=256)
def crop(file_hash: str, _pdf: bytes, pn: int, cx: float, cy: float,
         width: float, height: float, zoom: float,
         tag_box: tuple[float, float, float, float] | None = None,
         padding: float = REVIEW_CROP_PADDING) -> tuple[Image.Image, tuple[float, float]]:
    """A window of the sheet centred on (cx, cy), and the PDF point of its top-left corner."""
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        page = doc[pn - 1]
        clip = review_crop_rect(page.rect, (cx, cy), (width, height), tag_box,
                                padding if tag_box is not None else 0.0)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
        # PyMuPDF rounds the clip to device pixels. Anchor overlays and click mapping to
        # that exact raster origin, rather than the unrounded PDF clip coordinates.
        origin = pixmap_origin(pix, zoom)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples), origin


def draw_tags(image: Image.Image, tags: list[dict], zoom: float,
              origin: tuple[float, float] = (0.0, 0.0), highlight: int | None = None) -> Image.Image:
    """Mark tags on a rendered image. `origin` is the PDF point of its top-left corner."""
    image = image.copy()
    pen = ImageDraw.Draw(image)
    ox, oy = origin
    for tag in tags:
        current = highlight is not None and tag.get("_i") == highlight
        colour = (220, 0, 0) if current else (40, 120, 215)
        cx = (float(tag["x"]) + float(tag["w"]) / 2 - ox) * zoom
        cy = (float(tag["y"]) + float(tag["h"]) / 2 - oy) * zoom
        if current:
            bounds = ((float(tag["x"]) - ox) * zoom,
                      (float(tag["y"]) - oy) * zoom,
                      (float(tag["x"]) + float(tag["w"]) - ox) * zoom,
                      (float(tag["y"]) + float(tag["h"]) - oy) * zoom)
        else:
            half = TAG_BOX / 2 * zoom
            bounds = (cx - half, cy - half, cx + half, cy + half)
        pen.rectangle(bounds, outline=colour, width=4 if current else 2)
        if not current:
            pen.text((bounds[0], bounds[1] - 12), label_of(tag), fill=colour)
    return image


def image_data_url(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def reindex(store: str = "tags") -> list[dict]:
    tags = st.session_state.get(store) or []
    seen_ids: set[str] = set()
    for i, tag in enumerate(tags):
        record_id = str(tag.get("tag_id") or "")
        if not record_id or record_id in seen_ids:
            record_id = uuid.uuid4().hex
            tag["tag_id"] = record_id
        seen_ids.add(record_id)
        # Backward compatibility for records already present in a live session.
        tag.setdefault("original_unit", str(tag.get("unit") or ""))
        # Stored detection names are authoritative; re-parsing matched_text here can
        # lose meaningful label text and overwrite a correct name.
        tag["_i"] = i
    return tags


def reconcile_match_rename(old_name: str, new_name: str, tags: list[dict]) -> None:
    """Rebuild automatic matches and carry label-level manual placements safely."""
    state = st.session_state.get("match")
    if not state or not old_name or old_name == new_name:
        return
    labels = {normalise(label_of(item)) for item in tags}
    old_key, new_key = normalise(old_name), normalise(new_name)
    if new_key in labels - {old_key}:
        st.session_state.match = None
        st.session_state.match_warning = (
            f"The rename to {new_name!r} joins an existing label. Matching was reset to "
            "automatic exact-name assignments; please review manual placements.")
        return
    # Matcher state is label based. Recompute automatic exact-name placements, then
    # carry only explicit manual placements across the label change.
    plans = [label_of(item) for item in (st.session_state.get("units") or [])]
    cards, pool = parents(summarise(tags), plans)
    assigned = {card["unit"]: [kid["tag"] for kid in card["kids"]] for card in cards}
    old_to_plan = {normalise(tag): plan for plan, values in state.get("assigned", {}).items()
                   for tag in values}
    manual_labels = [new_name if normalise(tag) == old_key else tag
                     for tag in state.get("manual", [])]
    valid = {normalise(label): label for label, _ in summarise(tags)}
    for manual_label in manual_labels:
        label = valid.get(normalise(manual_label))
        plan = old_to_plan.get(old_key if normalise(manual_label) == new_key else normalise(manual_label))
        if label and plan in assigned:
            assigned[plan] = [t for t in assigned[plan] if normalise(t) != normalise(label)] + [label]
    manually_placed = [valid[normalise(tag)] for tag in manual_labels
                       if normalise(tag) in valid and old_to_plan.get(
                           old_key if normalise(tag) == new_key else normalise(tag)) in assigned]
    unassigned = [p["tag"] for p in pool
                  if normalise(p["tag"]) not in {normalise(t) for vals in assigned.values() for t in vals}]
    st.session_state.match = {"assigned": assigned, "manual": manually_placed,
                              "unassigned": unassigned}
    st.session_state.match_warning = None


def reconcile_plan_rename(old_name: str, new_name: str, units: list[dict],
                          current: dict) -> None:
    """Refresh exact matches after a plan label changes; retain clear manual placements."""
    state = st.session_state.get("match")
    if not state or not old_name or old_name == new_name:
        return
    plans = [label_of(item) for item in units]
    old_key, new_key = normalise(old_name), normalise(new_name)
    group = normalised_original(current)
    collision = any(normalise(label_of(item)) == new_key
                    and normalised_original(item) != group for item in units)
    if collision:
        st.session_state.match = None
        st.session_state.match_warning = (
            f"The plan rename to {new_name!r} joins an existing plan label. Matching was "
            "reset to automatic exact-name assignments; please review manual placements.")
        return
    tags = st.session_state.get("tags") or []
    cards, pool = parents(summarise(tags), plans)
    assigned = {card["unit"]: [kid["tag"] for kid in card["kids"]] for card in cards}
    prior_plan = next((plan for plan in state.get("assigned", {})
                       if normalise(plan) == old_key), None)
    destination = next((plan for plan in assigned if normalise(plan) == new_key), None)
    manual_tags = [tag for tag in state.get("manual", [])
                   if prior_plan is not None and tag in state.get("assigned", {}).get(prior_plan, [])]
    if destination:
        for tag in manual_tags:
            assigned[destination] = [t for t in assigned[destination] if normalise(t) != normalise(tag)] + [tag]
    placed = {normalise(tag) for values in assigned.values() for tag in values}
    st.session_state.match = {
        "assigned": assigned,
        "manual": [tag for tag in manual_tags if normalise(tag) in placed],
        "unassigned": [item["tag"] for item in pool if normalise(item["tag"]) not in placed],
    }
    st.session_state.match_warning = None


@st.cache_data(show_spinner=False, max_entries=8)
def unit_label_pages(file_hash: str, _pdf: bytes) -> dict[int, int]:
    with fitz.open(stream=_pdf, filetype="pdf") as doc:
        return suggest_unit_label_pages(doc)


def new_tag(page: int, x: float, y: float, name: str, floor: str) -> dict:
    return {"page": page, "unit": name, "original_unit": name,
            "tag_id": uuid.uuid4().hex,
            "unit_no": "", "matched_text": "added by hand",
            "x": x - TAG_BOX / 2, "y": y - TAG_BOX / 2, "w": TAG_BOX, "h": TAG_BOX,
            "source": "manual", "floor_level": floor}


def regenerate_tagged_pdf() -> None:
    """Refresh the downloadable markup PDF from active records after delete/undo."""
    active_tags = st.session_state.get("tags") or []
    active_units = st.session_state.get("units") or []
    floor_annotations = build_annotation_records(
        active_tags, st.session_state.get("shared_buildings", {}))
    tagged = build_pdf(pdf, active_tags, active_units,
                       floor_annotations=floor_annotations)
    st.session_state.tagged_pdf = tagged
    st.session_state.tagged_pdf_path = str(save_tagged_pdf(tagged))


def delete_active_record(store: str, category: str, record_id: str) -> bool:
    records = st.session_state.get(store) or []
    target = next((item for item in records
                   if str(item.get("tag_id", "")) == str(record_id)), None)
    if target is None:
        return False
    correction_state = "floor_qty_corrections" if category == "floor" else "unit_qty_corrections"
    correction_key = group_id(target, category)
    decrement = 1
    active, archive, corrections, _ = archive_record_delete(
        records, record_id, st.session_state.get("deleted_records", []),
        st.session_state.get(correction_state, {}), category=category,
        correction_key=correction_key, decrement=decrement,
        matching_state=st.session_state.get("match"))
    st.session_state[store] = active
    st.session_state.deleted_records = archive
    st.session_state.setdefault("markup_undo", []).append({"type": "delete"})
    st.session_state[correction_state] = corrections
    st.session_state[f"selected_record_ids_{store}"] = []
    st.session_state.pending_delete = None
    st.session_state.record_revision = int(st.session_state.get("record_revision", 0)) + 1
    regenerate_tagged_pdf()
    return True


def delete_active_records(store: str, category: str, record_ids: list[str]) -> int:
    """Delete selected records from exactly one workflow as one undoable batch."""
    records = st.session_state.get(store) or []
    valid_ids = existing_record_ids(records, record_ids)
    if not valid_ids:
        return 0
    correction_state = "unit_qty_corrections" if category == "unit" else "floor_qty_corrections"
    targets = {str(item.get("tag_id")): item for item in records}
    correction_keys = {record_id: group_id(targets[record_id], category)
                       for record_id in valid_ids}
    batch_id = uuid.uuid4().hex
    active, archive, corrections = archive_record_batch(
        records, valid_ids, st.session_state.get("deleted_records", []),
        st.session_state.get(correction_state, {}), category=category,
        correction_keys=correction_keys, batch_id=batch_id,
        matching_state=st.session_state.get("match"))
    st.session_state[store] = active
    st.session_state.deleted_records = archive
    st.session_state.setdefault("markup_undo", []).append({"type": "delete"})
    st.session_state[correction_state] = corrections
    st.session_state.pending_delete = None
    st.session_state[f"selected_record_ids_{store}"] = []
    st.session_state.record_revision = int(st.session_state.get("record_revision", 0)) + 1
    regenerate_tagged_pdf()
    return len(valid_ids)


def rename_active_record(store: str, record_id: str, name: str) -> bool:
    records = reindex(store)
    target = next((item for item in records
                   if str(item.get("tag_id", "")) == str(record_id)), None)
    clean = str(name or "").strip()
    if target is None or not clean or clean == label_of(target):
        return False
    old_name = label_of(target)
    propagate_rename(records, target, clean, case_sensitive=store == "units")
    if store == "units":
        reconcile_plan_rename(old_name, label_of(target), records, target)
    else:
        reconcile_match_rename(old_name, label_of(target), records)
    regenerate_tagged_pdf()
    return True


def _undo_one_record_delete() -> bool:
    deleted = st.session_state.get("deleted_records") or []
    if not deleted:
        return False
    entry = deleted[-1]
    category = entry.get("category", "floor")
    store = "units" if category == "unit" else "tags"
    correction_state = "unit_qty_corrections" if category == "unit" else "floor_qty_corrections"
    active, archive, corrections, prior_match = restore_record_delete(
        st.session_state.get(store) or [], deleted,
        st.session_state.get(correction_state, {}))
    st.session_state[store] = active
    st.session_state.deleted_records = archive
    st.session_state[correction_state] = corrections
    st.session_state.record_revision = int(st.session_state.get("record_revision", 0)) + 1
    if prior_match:
        # Reattach only the restored record's former relationship, preserving edits
        # to every other tag or plan made after the deletion.
        current = dict(st.session_state.get("match") or {})
        assigned = {key: list(values) for key, values in current.get("assigned", {}).items()}
        prior_assigned = prior_match.get("assigned", {})
        prior_manual = set(prior_match.get("manual", []))
        restored_name = label_of(entry["tag"])
        if category == "unit":
            prior_key = next((key for key in prior_assigned
                              if normalise(key) == normalise(restored_name)), None)
            if prior_key is not None:
                current_key = next((key for key in assigned
                                    if normalise(key) == normalise(restored_name)), restored_name)
                placed_now = {normalise(tag) for values in assigned.values() for tag in values}
                unassigned_now = {normalise(tag) for tag in current.get("unassigned", [])}
                to_restore = [tag for tag in prior_assigned[prior_key]
                              if normalise(tag) not in placed_now
                              and normalise(tag) not in unassigned_now]
                assigned.setdefault(current_key, []).extend(to_restore)
                current["assigned"] = assigned
                restored_manual = [tag for tag in prior_assigned[prior_key]
                                   if tag in prior_manual
                                   and normalise(tag) not in placed_now
                                   and normalise(tag) not in unassigned_now]
                current["manual"] = list(dict.fromkeys(
                    list(current.get("manual", [])) + restored_manual))
                current["unassigned"] = [tag for tag in current.get("unassigned", [])
                                         if normalise(tag) not in
                                         {normalise(value) for value in to_restore}]
        else:
            prior_assignment = next((key for key, values in prior_assigned.items()
                                     if any(normalise(tag) == normalise(restored_name)
                                            for tag in values)), None)
            already_placed = any(normalise(restored_name) == normalise(tag)
                                  for values in assigned.values() for tag in values)
            already_unassigned = any(normalise(restored_name) == normalise(tag)
                                     for tag in current.get("unassigned", []))
            if prior_assignment is not None and not already_placed and not already_unassigned:
                current_key = next((key for key in assigned
                                    if normalise(key) == normalise(prior_assignment)), prior_assignment)
                values = assigned.setdefault(current_key, [])
                if not any(normalise(tag) == normalise(restored_name) for tag in values):
                    values.append(restored_name)
                current["assigned"] = assigned
                current["unassigned"] = [tag for tag in current.get("unassigned", [])
                                         if normalise(tag) != normalise(restored_name)]
                if any(normalise(tag) == normalise(restored_name)
                       for tag in prior_manual):
                    current["manual"] = list(dict.fromkeys(
                        list(current.get("manual", [])) + [restored_name]))
            elif (already_unassigned or any(normalise(tag) == normalise(restored_name)
                                            for tag in prior_match.get("unassigned", []))) \
                    and not already_placed:
                current["unassigned"] = list(dict.fromkeys(
                    list(current.get("unassigned", [])) + [restored_name]))
        st.session_state.match = current
    regenerate_tagged_pdf()
    return True


def undo_latest_record_delete() -> bool:
    """Restore one deletion, or the complete latest bulk-delete batch."""
    deleted = st.session_state.get("deleted_records") or []
    batch_id = str(deleted[-1].get("batch_id") or "") if deleted else ""
    if batch_id:
        count = 0
        for entry in reversed(deleted):
            if entry.get("batch_id") != batch_id:
                break
            count += 1
        restored = 0
        for _ in range(count):
            if not _undo_one_record_delete():
                break
            restored += 1
        return restored == count
    return _undo_one_record_delete()


def record_markup_move(store: str, tag: dict, center_x: float, center_y: float) -> None:
    """Move one visual marker and save its prior position as one Undo action."""
    previous = {
        "had_adjusted_x": "adjusted_x" in tag,
        "adjusted_x": tag.get("adjusted_x"),
        "had_adjusted_y": "adjusted_y" in tag,
        "adjusted_y": tag.get("adjusted_y"),
    }
    move_markup(tag, center_x, center_y)
    st.session_state.setdefault("markup_undo", []).append({
        "type": "move", "store": store,
        "tag_id": str(tag.get("tag_id", "")), "previous": previous,
    })
    st.session_state.tagged_pdf = None
    st.session_state.tagged_pdf_path = None
    st.session_state.record_revision = int(st.session_state.get("record_revision", 0)) + 1


def undo_latest_markup_action() -> bool:
    """Undo the newest move or deletion, retaining legacy deletion Undo."""
    actions = st.session_state.get("markup_undo") or []
    if not actions:
        return undo_latest_record_delete()
    action = actions[-1]
    if action.get("type") == "delete":
        if undo_latest_record_delete():
            actions.pop()
            return True
        return False
    if action.get("type") != "move":
        return False
    actions.pop()
    records = st.session_state.get(action.get("store")) or []
    target = next((item for item in records
                   if str(item.get("tag_id", "")) == action.get("tag_id")), None)
    if target is None:
        return False
    restore_markup_position(target, action.get("previous") or {})
    st.session_state.tagged_pdf = None
    st.session_state.tagged_pdf_path = None
    st.session_state.record_revision = int(st.session_state.get("record_revision", 0)) + 1
    regenerate_tagged_pdf()
    return True


def handle_tag_table_event(store: str, result: dict | None,
                          cursor_key: str | None = None) -> None:
    if not result or result.get("type") not in {
            "select", "rename", "delete", "cancel_rename"}:
        return
    event_id = str(result.get("event_id") or "")
    seen_key = f"seen_tag_table_event_{store}"
    if not event_id or event_id == st.session_state.get(seen_key):
        return
    st.session_state[seen_key] = event_id
    records = reindex(store)
    record_id = str(result.get("id") or "")
    target = next((item for item in records
                   if str(item.get("tag_id", "")) == record_id), None)
    if target is None:
        return
    st.session_state[f"selected_markup_{store}"] = record_id
    editing_key = f"tag_table_editing_{store}"
    if result["type"] == "cancel_rename":
        st.session_state[editing_key] = None
        st.rerun(scope="fragment")
    if result["type"] == "select":
        st.session_state[editing_key] = None
        if cursor_key:
            st.session_state[cursor_key] = next(
                index for index, item in enumerate(records)
                if str(item.get("tag_id", "")) == record_id)
            st.session_state[f"review_page_{store}"] = int(target["page"])
            st.session_state[f"selected_record_ids_{store}"] = []
            view_state = st.session_state.setdefault(
                f"review_view_{store}", {"mode": "context", "focus_request": 0})
            view_state["page_navigation"] = False
            view_state["focus_request"] = int(view_state.get("focus_request", 0)) + 1
            st.rerun(scope="fragment")
        st.rerun(scope="fragment")
    if result["type"] == "delete":
        delete_active_record(store, "units" if store == "units" else "floor", record_id)
        st.rerun()
    if result["type"] == "rename":
        rename_active_record(store, record_id, str(result.get("name") or ""))
        st.session_state[editing_key] = None
        st.rerun()


def editable_summary(records: list[dict], category: str,
                     name_column: str, correction_state: str, *,
                     rerun_app_on_edit: bool = False,
                     height: int | None = None,
                     shared_buildings: dict | None = None) -> list[dict]:
    """Edit group names and corrected quantities without changing detections."""
    corrections = st.session_state.setdefault(correction_state, {})
    def current_rows() -> list[dict]:
        if category == "floor" and shared_buildings is not None:
            return build_shared_summary(records, corrections, shared_buildings)
        return build_summary(records, corrections, category)

    source_rows = current_rows()
    active_ids = {row["Group ID"] for row in source_rows}
    st.session_state[correction_state] = {
        key: value for key, value in corrections.items() if key in active_ids}
    corrections = st.session_state[correction_state]
    columns = ["Group ID", "Name", "Detected Qty", "Corrected Qty"]
    if category == "floor" and shared_buildings is not None:
        columns.append("Calculated Qty")
    frame = pd.DataFrame(source_rows, columns=columns).rename(columns={"Name": name_column})
    revision = int(st.session_state.get("record_revision", 0))
    widget_key = (f"summary_editor_{category}_{revision}_"
                  f"{hashlib.md5('|'.join(sorted(active_ids)).encode()).hexdigest()[:10]}")
    editor_options = {"key": widget_key, "hide_index": True, "use_container_width": True,
        "column_order": [name_column, "Detected Qty", "Corrected Qty"] +
                        (["Calculated Qty"] if "Calculated Qty" in columns else []),
        "column_config": {
            "Group ID": None,
            name_column: st.column_config.TextColumn(name_column, required=True),
            "Detected Qty": st.column_config.NumberColumn("Detected Qty", disabled=True),
            "Corrected Qty": st.column_config.NumberColumn(
                "Corrected Qty", min_value=0, step=1, required=True),
        }}
    if "Calculated Qty" in columns:
        editor_options["column_config"]["Calculated Qty"] = st.column_config.NumberColumn(
            "Calculated Qty", disabled=True)
    if height is not None:
        editor_options["height"] = height
    edited = st.data_editor(frame, **editor_options)
    has_edits = edited.to_dict("records") != frame.to_dict("records")
    renamed_any = False
    source_by_id = {row["Group ID"]: row for row in source_rows}
    for row in edited.to_dict("records"):
        identifier = row.get("Group ID")
        old = source_by_id.get(identifier)
        if old is None:
            continue
        name = str(row.get(name_column) or "").strip()
        group = [record for record in records if group_id(record, category) == identifier]
        if name != old["Name"] and group:
            renamed_any = True
            prior_name = label_of(group[0])
            propagate_rename(records, group[0], name, case_sensitive=category == "unit")
            current_name = label_of(group[0])
            if category == "floor":
                reconcile_match_rename(prior_name, current_name, records)
            else:
                reconcile_plan_rename(prior_name, current_name, records, group[0])
        quantity = row.get("Corrected Qty")
        try:
            value = int(quantity)
            if float(quantity) != value or value < 0:
                continue
        except (TypeError, ValueError):
            continue
        detected = old["Detected Qty"]
        if value == detected:
            corrections.pop(identifier, None)
        else:
            corrections[identifier] = value
    if renamed_any:
        regenerate_tagged_pdf()
    # Keep delete actions out of the editable quantity grid while targeting one
    # underlying detection at a time.
    store = "units" if category == "unit" else "tags"
    with st.expander(f"Delete one detected {name_column}"):
        for item in sorted(records, key=lambda entry: (
                natural_key(label_of(entry)), int(entry.get("page", 0)),
                float(entry.get("y", 0)), float(entry.get("x", 0)))):
            label_col, page_col, delete_col = st.columns([5, 1, 0.7])
            label_col.write(
                f"{label_of(item)} · x={item.get('adjusted_x', item.get('x', 0)):.0f}, "
                f"y={item.get('adjusted_y', item.get('y', 0)):.0f} · "
                f"{item.get('source', 'PDF')}")
            page_col.write(f"Page {item.get('page', '—')}")
            identity = item.get("tag_id", item.get("_i", "unknown"))
            if delete_col.button("🗑", key=f"summary_delete_{category}_{identity}",
                                 help=f"Delete this {name_column}"):
                st.session_state.pending_delete = {
                    "store": store, "category": category,
                    "tag_id": str(item.get("tag_id", "")),
                    "name": label_of(item), "page": item.get("page"),
                }
                st.rerun()
    if rerun_app_on_edit and has_edits:
        st.rerun()
    return current_rows()


def show_summary_total(rows: list[dict], name_column: str,
                       include_calculated: bool = False) -> None:
    totals = summary_totals(rows)
    total_row = pd.DataFrame([{
        name_column: "Grand Total",
        "Detected Qty": totals["detected"],
        "Corrected Qty": totals["corrected"],
    }])
    if include_calculated:
        total_row["Calculated Qty"] = sum(int(row["Calculated Qty"]) for row in rows)
    styled = total_row.style.set_properties(**{"font-weight": "bold"}).set_table_styles([
        {"selector": "th, td", "props": [("border", "1px solid #000"),
                                           ("padding", "0.25rem")]},
        {"selector": "tbody td", "props": [("font-weight", "bold")]},
    ])
    st.dataframe(styled, hide_index=True, use_container_width=True, height=78)


def _save_building_visibility(widget_key: str) -> None:
    st.session_state["building_visibility"] = st.session_state.get(
        widget_key, ALL_BUILDINGS)


def building_visibility_control(widget_key: str) -> str:
    """Render a dynamic selector and keep it synchronized across viewer sections."""
    options = [ALL_BUILDINGS, *all_building_names(
        st.session_state.get("shared_buildings", {}))]
    selected = st.session_state.get("building_visibility", ALL_BUILDINGS)
    if selected not in options:
        selected = ALL_BUILDINGS
        st.session_state["building_visibility"] = selected
    st.session_state[widget_key] = selected
    return st.selectbox(
        "Building Visibility", options,
        format_func=lambda name: "All Buildings" if name == ALL_BUILDINGS else name,
        key=widget_key, on_change=_save_building_visibility, args=(widget_key,))


def _navigate_review_to_shared_floor_plan(pages: list[int], total_pages: int) -> None:
    """Sync a changed Shared Buildings selection with the review PDF viewer."""
    sync_shared_building_page_selection(
        st.session_state, st.session_state.get("shared_buildings_page"),
        pages, total_pages)


def shared_buildings_tab(records: list[dict]) -> None:
    """Edit explicit building assignments for one selected floor-plan page."""
    pages = sorted(set(int(page) for page in (st.session_state.get("pages") or [])))
    if not pages:
        st.info("Count floor-plan pages before configuring shared buildings.")
        return
    page = st.selectbox("Floor Plan", pages, format_func=page_label,
                        key="shared_buildings_page",
                        on_change=_navigate_review_to_shared_floor_plan,
                        args=(pages, page_count))
    configuration = st.session_state.setdefault("shared_buildings", {})
    buildings = assigned_buildings(configuration, page)

    def save_configuration(names: list[str]) -> None:
        st.session_state.shared_buildings = set_page_buildings(configuration, page, names)
        st.session_state.tagged_pdf = None
        st.session_state.tagged_pdf_path = None
    page_tags = [item for item in records if int(item.get("page", 0)) == int(page)]
    original_counts: dict[str, int] = {}
    for item in page_tags:
        label = label_of(item)
        original_counts[label] = original_counts.get(label, 0) + 1
    factor = max(1, len(buildings))
    st.caption(f"Assigned buildings: **{len(buildings)}** · sharing factor: **×{factor}**")
    st.caption("One assigned building keeps the normal quantity. Each physical detection "
               "remains a single original record.")
    quantity_rows = [{"Floor Tag": name, "Original Detected Qty": quantity,
                      "Calculated Qty": quantity * factor}
                     for name, quantity in sorted(original_counts.items(),
                                                  key=lambda row: natural_key(row[0]))]
    if quantity_rows:
        st.dataframe(pd.DataFrame(quantity_rows), hide_index=True,
                     use_container_width=True)
    else:
        st.info("No original floor tags were detected on this page yet.")
    if any(group_id(item, "floor") in st.session_state.get("floor_qty_corrections", {})
           for item in page_tags):
        st.caption("An existing corrected group quantity remains final and is not multiplied "
                   "in the Floor Unit Summary or exports.")

    notice = st.session_state.pop("shared_buildings_notice", None)
    if notice:
        st.success(notice)

    bulk_key = f"shared_building_bulk_names_{page}"
    suggestion_key = f"shared_building_suggestions_{file_hash}"
    st.markdown("**Auto-suggest building names**")
    st.caption("Suggestions are drawn from explicit floor/level labels and building "
               "identifiers found in the PDF. They are PDF-wide; review which names "
               "belong to this selected floor plan.")
    if st.button("Auto-Suggest Building Names",
                 key=f"shared_building_suggest_button_{file_hash}"):
        with st.spinner("Reviewing drawing text for building names…"):
            with fitz.open(stream=pdf, filetype="pdf") as document:
                st.session_state[suggestion_key] = suggest_building_names(document)

    suggestions = st.session_state.get(suggestion_key)
    if suggestions is not None:
        if not suggestions:
            st.info("No explicit building names or unambiguous sequence gaps were found.")
        else:
            select_col, clear_col = st.columns(2)
            select_all = select_col.button(
                "Select All", key=f"shared_building_suggest_select_all_{file_hash}")
            clear_selection = clear_col.button(
                "Clear Selection", key=f"shared_building_suggest_clear_{file_hash}")
            selected_labels = []
            selected_edits = {}
            for suggestion in suggestions:
                token = hashlib.sha256(
                    f"{file_hash}:{suggestion['kind']}:{suggestion['name']}".encode(
                        "utf-8")).hexdigest()[:12]
                selected_key = f"shared_building_suggestion_selected_{token}"
                edit_key = f"shared_building_suggestion_edit_{token}"
                if select_all:
                    st.session_state[selected_key] = True
                elif clear_selection:
                    st.session_state[selected_key] = False
                st.session_state.setdefault(selected_key, False)
                st.session_state.setdefault(edit_key, suggestion["name"])
                row_left, row_right = st.columns([1, 3])
                title = suggestion["name"]
                if suggestion["kind"] == "inferred":
                    title += " · inferred sequence"
                row_left.checkbox(title, key=selected_key)
                row_right.text_input("Edit suggested name", key=edit_key,
                                     label_visibility="collapsed")
                references = ", ".join(suggestion.get("source_refs") or [])
                if suggestion["kind"] == "inferred":
                    st.warning(suggestion["evidence"] +
                               (f" Supporting pages: {references}." if references else ""))
                else:
                    st.caption(f"Direct text evidence: {suggestion['evidence']}. "
                               f"Source: {references or 'PDF text'}.")
                if st.session_state.get(selected_key):
                    selected_labels.append(suggestion["name"])
                    selected_edits[suggestion["name"]] = st.session_state.get(
                        edit_key, suggestion["name"])
            selected_labels = selected_suggestion_names(suggestions, selected_labels)
            chosen_names = parse_building_names(
                "\n".join(selected_edits[name] for name in selected_labels))
            st.caption(f"Selected building names: **{len(chosen_names)}**")
            st.caption("Using suggestions copies them into the bulk editor. You must still "
                       "choose Add or Replace and click Save Assignments.")
            if st.button("Use Selected Suggestions",
                         key=f"shared_building_suggest_use_{file_hash}",
                         disabled=not chosen_names):
                current_text = st.session_state.get(bulk_key, "")
                st.session_state[bulk_key] = "\n".join(parse_building_names(
                    "\n".join([current_text, *chosen_names])))

    st.markdown("**Bulk assign building names**")
    st.caption("Enter one building name per line. Blank lines are ignored and duplicate "
               "names are collapsed without regard to case.")
    bulk_text = st.text_area(
        "Building names", key=bulk_key,
        placeholder="LEVEL 7\nLEVEL 8\nLEVEL 9")
    bulk_names = parse_building_names(bulk_text)
    raw_nonblank = [line for line in str(bulk_text or "").splitlines()
                    if " ".join(line.split())]
    duplicate_count = len(raw_nonblank) - len(bulk_names)
    if bulk_names:
        st.write(f"**Valid unique names ({len(bulk_names)}):** " +
                 ", ".join(bulk_names))
    else:
        st.caption("No valid building names entered yet.")
    if duplicate_count:
        st.caption(f"{duplicate_count} duplicate name(s) will be included only once.")
    bulk_mode_label = st.radio(
        "Apply these names by", ["Add to existing assignments",
                                 "Replace existing assignments"],
        horizontal=True, key=f"shared_building_bulk_mode_{page}")
    bulk_mode = ("add" if bulk_mode_label == "Add to existing assignments"
                 else "replace")
    resulting_names = (parse_building_names("\n".join([*buildings, *bulk_names]))
                       if bulk_mode == "add" else bulk_names)
    resulting_count = len(resulting_names)
    st.caption(f"After saving: **{resulting_count}** assigned building(s) · "
               f"multiplier: **×{max(1, resulting_count)}**")
    if st.button("Save Assignments", key=f"shared_building_bulk_save_{page}",
                  disabled=not bulk_names, type="primary"):
        updated = apply_bulk_building_names(
            configuration, page, bulk_names, bulk_mode)
        save_configuration(assigned_buildings(updated, page))
        st.session_state.shared_buildings_notice = (
            f"Saved {resulting_count} building assignment(s) for this floor plan.")
        st.rerun()

    st.markdown("**Buildings sharing this floor plan**")
    drafts_by_page = st.session_state.setdefault("shared_building_drafts", {})
    page_drafts = drafts_by_page.setdefault(str(page), [])
    if st.button("Add Building", key=f"shared_building_add_button_{page}"):
        next_draft_id = int(st.session_state.get("shared_building_next_draft_id", 0)) + 1
        st.session_state.shared_building_next_draft_id = next_draft_id
        page_drafts.append({"id": str(next_draft_id)})
        st.rerun()

    if buildings:
        for position, building in enumerate(buildings):
            token = hashlib.sha1(
                f"{file_hash}:{building.casefold()}".encode("utf-8")).hexdigest()[:10]
            name_col, save_col, remove_col = st.columns([3, 1, 1])
            name_col.markdown(f"**{building}**")
            edited_name = name_col.text_input(
                "Building name", value=building,
                key=f"shared_building_edit_{page}_{token}")
            if save_col.button("Save", key=f"shared_building_save_{page}_{token}",
                               use_container_width=True):
                candidate = " ".join(str(edited_name or "").split())
                updated = list(buildings)
                updated[position] = candidate
                normalized = [name.casefold() for name in updated if name]
                if not candidate:
                    st.warning("A building name cannot be blank. Remove it instead.")
                elif len(normalized) != len(set(normalized)):
                    st.warning("Building assignments must be unique for this floor plan.")
                else:
                    save_configuration(updated)
                    st.session_state.shared_buildings_notice = (
                        f"Building saved as {candidate}.")
                    st.rerun()
            if remove_col.button("Remove", key=f"shared_building_remove_{page}_{token}",
                                 use_container_width=True):
                updated = [name for index, name in enumerate(buildings)
                           if index != position]
                save_configuration(updated)
                st.session_state.shared_buildings_notice = f"{building} removed."
                st.rerun()
        if st.button("Clear all building assignments", key=f"shared_building_clear_{page}"):
            save_configuration([])
            st.rerun()
    else:
        st.caption("No buildings are saved for this floor plan. Its tags count once.")

    for draft in list(page_drafts):
        draft_id = str(draft["id"])
        token = hashlib.sha1(
            f"draft:{file_hash}:{page}:{draft_id}".encode("utf-8")).hexdigest()[:10]
        draft_key = f"shared_building_draft_{page}_{token}"
        draft_name = st.session_state.get(draft_key, "")
        draft_col, save_col, remove_col = st.columns([3, 1, 1])
        draft_col.markdown(f"**{draft_name.strip() or 'New building'}**")
        candidate = draft_col.text_input(
            "Building name", key=draft_key, placeholder="Enter a building name")
        if save_col.button("Save", key=f"shared_building_draft_save_{page}_{token}",
                           use_container_width=True):
            candidate = " ".join(str(candidate or "").split())
            if not candidate:
                st.warning("Enter a building name before saving.")
            elif any(name.casefold() == candidate.casefold() for name in buildings):
                st.warning(f"{candidate!r} is already assigned to this floor plan.")
            else:
                save_configuration([*buildings, candidate])
                page_drafts.remove(draft)
                st.session_state.shared_buildings_notice = (
                    f"{candidate} saved for this floor plan.")
                st.rerun()
        if remove_col.button("Remove", key=f"shared_building_draft_remove_{page}_{token}",
                             use_container_width=True):
            page_drafts.remove(draft)
            st.rerun()


def fresh_click(key: str, click) -> tuple[float, float] | None:
    """Return fresh component coordinates, ignoring a value replayed on rerun.

    The component replays its last value on every rerun, so without this a single click
    would keep re-firing.
    """
    if not click:
        return None
    seen = st.session_state.setdefault("clicks", {})
    point = (click["x"], click["y"])
    token = click.get("sequence", point)
    if seen.get(key) == token:
        return None
    seen[key] = token
    return point


# ----------------------------------------------------------------- 0. upload
brand_col, upload_col = st.columns([1.65, 2.35], vertical_alignment="center")
brand_col.markdown("### Unit Matrix · HVAC Takeoff")
uploaded = upload_col.file_uploader(
    "Upload PDF", type=["pdf"], label_visibility="collapsed")
if not uploaded:
    brand_col.info("Upload a PDF to begin.")
    st.stop()

pdf = uploaded.getvalue()
file_hash = hashlib.md5(pdf).hexdigest()
if st.session_state.get("file_hash") != file_hash:
    st.session_state.update(file_hash=file_hash, tags=None, pages=None, cursor=0,
                            tagged_pdf=None, tagged_pdf_path=None, clicks={}, centre={}, pending=None,
                            pick_pages=True, units=None, unit_pages=None, units_cursor=0,
                            unit_plan_summary_rows=None,
                            add_page=None, review_page_tags=None, review_page_units=None,
                            review_view_tags={"mode": "context", "focus_request": 0},
                            review_view_units={"mode": "context", "focus_request": 0},
                            selection_preview_page=None, selection_preview_zoom=1.0,
                            selection_preview_fit="screen",
                            selected_floor_pages=set(), show_page_images=True,
                            show_page_counts=False,
                            seen_page_nav_add=None, seen_page_nav_tags=None,
                            seen_page_nav_units=None,
                            match=None, match_summary=None, match_warning=None,
                            deleted_records=[], markup_undo=[], pending_delete=None, record_revision=0,
                            selected_record_ids_tags=[], selected_record_ids_units=[],
                            floor_qty_corrections={}, unit_qty_corrections={},
                            shared_buildings={}, shared_building_drafts={},
                            shared_building_next_draft_id=0,
                            shared_building_notice=None,
                            building_visibility=ALL_BUILDINGS,
                            floor_correspondence_pairs={},
                            floor_correspondence_undo=[])

with st.spinner("Reading the PDF…"):
    page_count, titles, sheets, page_sizes = scan(file_hash, pdf)
    ROT = rotations(file_hash, pdf)
brand_col.markdown(
    f"<div class='unitmatrix-document-tab'><span>▰ {html_escape(Path(uploaded.name).name)}</span>"
    f"<span>{page_count} pages</span></div>", unsafe_allow_html=True)
ALL = list(range(1, page_count + 1))
st.session_state.setdefault(
    "selected_floor_pages",
    {pn for pn in ALL if st.session_state.get(f"floor_{file_hash}_{pn}", False)})
st.session_state.setdefault("show_page_images", True)
st.session_state.setdefault("show_page_counts", False)


def page_label(pn: int) -> str:
    bits = [f"Page {pn}"]
    if sheets.get(pn, {}).get("sheet"):
        bits.append(sheets[pn]["sheet"])
    if titles.get(pn):
        bits.append(titles[pn])
    return " · ".join(bits)


def key_of(pn: int) -> str:
    return f"floor_{file_hash}_{pn}"


def save_page_selection(pn: int) -> None:
    selected = set(st.session_state.get("selected_floor_pages", set()))
    if st.session_state.get(key_of(pn), False):
        selected.add(pn)
    else:
        selected.discard(pn)
    st.session_state.selected_floor_pages = selected


def save_page_selection_toggle(state_key: str, widget_key: str) -> None:
    st.session_state[state_key] = bool(st.session_state.get(widget_key))


def save_pdf_layer_visibility(state_key: str, layer_xref: int, widget_key: str) -> None:
    layers = st.session_state.setdefault(state_key, {})
    layers[str(layer_xref)] = bool(st.session_state.get(widget_key))


def select_workspace_icon(panel_name: str, panel_state_key: str) -> None:
    """Toggle the single authoritative dock panel before Streamlit rerenders."""
    is_active = st.session_state.get(panel_state_key) == panel_name
    st.session_state[panel_state_key] = None if is_active else panel_name
    if panel_name in {"Floor Plan", "Unit Plan"}:
        st.session_state.active_workflow = panel_name
        st.session_state.workspace_tabs = panel_name


def render_selection_canvas(pn: int, page_count: int) -> None:
    """Show the selected source page in the main workspace while picking sheets."""
    st.markdown(f"**PDF Preview · Page {pn} of {page_count}**")
    try:
        image, width, height = selection_preview_image(file_hash, pdf, pn)
    except PageRenderError as exc:
        st.error(str(exc))
        return

    controls = st.columns([1, 1, 1, 1, 2])
    zoom = float(st.session_state.get("selection_preview_zoom", 1.0))
    if controls[0].button("−", key="selection_preview_zoom_out", help="Zoom out"):
        st.session_state.selection_preview_zoom = max(0.4, round(zoom / 1.2, 3))
        st.session_state.selection_preview_fit = "zoom"
        st.rerun()
    controls[1].markdown(f"**{round(zoom * 100)}%**")
    if controls[2].button("+", key="selection_preview_zoom_in", help="Zoom in"):
        st.session_state.selection_preview_zoom = min(3.0, round(zoom * 1.2, 3))
        st.session_state.selection_preview_fit = "zoom"
        st.rerun()
    if controls[3].button("Fit", key="selection_preview_fit_width", help="Fit to width"):
        st.session_state.selection_preview_zoom = 1.0
        st.session_state.selection_preview_fit = "width"
        st.rerun()
    controls[4].caption("Select pages in the left dock. Preview Page opens them here.")

    fit = st.session_state.get("selection_preview_fit", "width")
    max_width = min(1200, max(420, int(720 * width / max(1, height))))
    if fit == "zoom":
        st.image(image, width=min(width, max(320, int(max_width * zoom))))
    else:
        st.image(image, width=min(width, max_width))


chosen = list(st.session_state.get('pages') or [])
tags = reindex()
floor_summary_rows = build_shared_summary(
    tags, st.session_state.setdefault('floor_qty_corrections', {}),
    st.session_state.get('shared_buildings', {}))
floor_summary = summary_pairs(floor_summary_rows, quantity_key='Calculated Qty',
                              preserve_names=True)
floor_names = [row['Name'] for row in floor_summary_rows]

@st.fragment
def walkthrough(store: str = "tags", cursor_key: str = "cursor", word: str = "Tag") -> None:
    tags = reindex(store)
    workflow_pages = (chosen if store == "tags"
                      else list(st.session_state.get("unit_pages") or []))
    measurements_key = f"review_measurements_{file_hash}_{store}"
    measurements = st.session_state.setdefault(measurements_key, [])
    measure_pending_key = f"review_measurement_pending_{store}"
    measure_mode_key = f"review_measurement_mode_{store}"
    selection_key = f"selected_record_ids_{store}"
    st.session_state.setdefault(selection_key, [])
    if not tags:
        st.warning(f"No {word.lower()}s left.")
        return
    cursor = min(st.session_state.get(cursor_key, 0), len(tags) - 1)
    st.session_state[cursor_key] = cursor
    tag = tags[cursor]
    st.session_state[f"selected_markup_{store}"] = str(tag["tag_id"])

    view_state = st.session_state.setdefault(
        f"review_view_{store}", {"mode": "context", "focus_request": 0})
    view_state.setdefault("focus_request", 0)
    review_page_key = f"review_page_{store}"
    review_page = st.session_state.setdefault(review_page_key, int(tag["page"]))
    if review_page not in ALL:
        review_page = int(tag["page"])
        st.session_state[review_page_key] = review_page
    selection_page_key = f"selection_page_{store}"
    previous_selection_page = st.session_state.setdefault(selection_page_key, review_page)
    if int(previous_selection_page) != int(review_page):
        st.session_state[selection_key] = []
        st.session_state[selection_page_key] = review_page
    viewer_annotation_records = build_annotation_records(
        tags, st.session_state.get("shared_buildings", {}) if store == "tags" else {})
    # Marker overlays and drag events use the rendered page coordinate space.
    shown = to_view(ROT, displayed_tag(tag))
    cx = shown["x"] + shown["w"] / 2
    cy = shown["y"] + shown["h"] / 2
    tag_box = (shown["x"], shown["y"], shown["x"] + shown["w"],
               shown["y"] + shown["h"])
    page_width, page_height = page_sizes[review_page]
    focus_active_tag = (review_page == int(tag["page"])
                        and not view_state.get("page_navigation", False))
    if focus_active_tag:
        visible_width, visible_height = review_view_size(tag_box, view_state["mode"])
        focus_cx, focus_cy = cx, cy
    else:
        visible_width, visible_height = page_width, page_height
        focus_cx, focus_cy = page_width / 2, page_height / 2
    # Replaces the legacy `image_url, raster_w, raster_h = full_page(...)` review path;
    # the add viewer still uses full_page unchanged.
    with st.spinner("Rendering drawing page…"):
        image_url, raster_w, raster_h = _review_page(file_hash, pdf, review_page)
    text_obstacles = (review_text_obstacles(file_hash, pdf, review_page, raster_w, raster_h)
                      if store == "tags" else [])
    _prefetch_review_neighbors(file_hash, pdf, review_page, page_count)
    page_tags = [to_view(ROT, displayed_tag(item)) for item in tags
                 if item["page"] == review_page]
    active_page_tags = [item for item in tags if int(item["page"]) == int(tag["page"])]
    page_record_ids = {str(item.get("tag_id")) for item in page_tags}
    selected_review_id = str(st.session_state.get(f"selected_markup_{store}") or "")
    if selected_review_id not in page_record_ids:
        selected_review_id = str(tag["tag_id"]) if str(tag["tag_id"]) in page_record_ids else ""
    active_tag_position = next(i for i, item in enumerate(active_page_tags, 1)
                               if item["_i"] == tag["_i"])
    review_page_tags = [item for item in tags if int(item["page"]) == review_page]
    selected_table_id = selected_review_id
    if not any(str(item.get("tag_id")) == str(selected_table_id)
               for item in review_page_tags):
        selected_table_id = (str(tag["tag_id"]) if int(tag["page"]) == review_page else None)

    review_workspace = st.container(key=f"review_workspace_{store}")
    review_rail, review_sidebar, splitter_col, review_main = review_workspace.columns(
        [0.36, 1.85, 0.05, 6.0], gap="small")
    active_panel_key = "active_dock_panel"
    st.session_state.setdefault(active_panel_key, "Markups")
    dock_panels = [
        ("description", "Pages"), ("inventory_2", "Tool Chest"),
        ("tune", "Properties"), ("straighten", "Measurements"),
        ("search", "Search"), ("bookmark", "Bookmarks"),
        ("layers", "Layers"), ("edit_note", "Markups"),
        ("apartment", "Floor Plan"), ("grid_view", "Unit Plan"),
        ("visibility", "Building Visibility"),
    ]
    with review_rail:
        for panel_icon, panel_name in dock_panels:
            selected = st.session_state[active_panel_key] == panel_name
            workspace_icon = panel_name in {"Floor Plan", "Unit Plan"}
            clicked = st.button(
                    "", icon=f":material/{panel_icon}:",
                    key=f"dock_{store}_{panel_name}", help=panel_name,
                    type="primary" if selected else "secondary",
                    use_container_width=True,
                    on_click=select_workspace_icon,
                    args=(panel_name, active_panel_key))
            if clicked and workspace_icon:
                st.rerun(scope="app")
    active_panel = st.session_state.get(active_panel_key)
    add_mode_key = ("section3_add_tag_mode" if store == "tags"
                    else "section6_add_unit_mode")
    add_pending_key = ("section3_pending_add" if store == "tags"
                       else "section6_pending_add")
    add_name_open_key = ("section3_add_by_name_open" if store == "tags"
                         else "section6_add_by_name_open")
    if active_panel and active_panel != "Markups":
        with review_sidebar.container(key=f"dock_panel_{store}"):
            title_col, close_col = st.columns([5, 1])
            title_col.markdown(f"**{active_panel}**")
            if close_col.button("×", key=f"dock_close_{store}", help="Close panel"):
                st.session_state[active_panel_key] = None
                st.rerun(scope="fragment")
            if active_panel == "Pages":
                st.caption("Pages in this workflow")
                thumb_limit_key = f"review_thumb_limit_{store}"
                thumb_limit = max(8, int(st.session_state.get(thumb_limit_key, 8)))
                page_thumbnails = list(workflow_pages[:thumb_limit])
                if review_page in workflow_pages and review_page not in page_thumbnails:
                    page_thumbnails.append(review_page)
                for page_no in page_thumbnails:
                    thumb_col, page_col = st.columns([1.1, 1.3], vertical_alignment="center")
                    thumb_col.image(review_thumbnail(file_hash, pdf, page_no),
                                    use_container_width=True)
                    label = sheets.get(page_no, {}).get("sheet") or f"Page {page_no}"
                    if page_col.button(f"{label}{' ✓' if page_no == review_page else ''}",
                                       key=f"dock_page_{store}_{page_no}",
                                       use_container_width=True):
                        st.session_state[review_page_key] = page_no
                        st.session_state[selection_key] = []
                        view_state["page_navigation"] = True
                        view_state["focus_request"] += 1
                        st.rerun(scope="fragment")
                if len(page_thumbnails) < len(workflow_pages) and st.button(
                        "Load more pages", key=f"dock_load_pages_{store}",
                        use_container_width=True):
                    st.session_state[thumb_limit_key] = min(
                        len(workflow_pages), thumb_limit + 8)
                    st.rerun(scope="fragment")
            elif active_panel == "Bookmarks":
                bookmarks_key = f"page_bookmarks_{file_hash}_{store}"
                bookmarks = st.session_state.setdefault(bookmarks_key, [])
                if review_page not in bookmarks:
                    if st.button(f"Bookmark page {review_page}",
                                 key=f"bookmark_add_{store}_{review_page}",
                                 use_container_width=True):
                        bookmarks.append(review_page)
                        st.rerun(scope="fragment")
                else:
                    if st.button(f"Remove page {review_page} bookmark",
                                 key=f"bookmark_remove_{store}_{review_page}",
                                 use_container_width=True):
                        bookmarks.remove(review_page)
                        st.rerun(scope="fragment")
                if not bookmarks:
                    st.caption("No pages bookmarked yet.")
                for page_no in list(bookmarks):
                    label = sheets.get(page_no, {}).get("sheet") or f"Page {page_no}"
                    if st.button(f"{label} · Page {page_no}",
                                 key=f"dock_bookmark_{store}_{page_no}",
                                 use_container_width=True):
                        st.session_state[review_page_key] = page_no
                        st.session_state[selection_key] = []
                        view_state["page_navigation"] = True
                        view_state["focus_request"] += 1
                        st.rerun(scope="fragment")
            elif active_panel == "Properties":
                st.markdown("**Selected markup**")
                st.caption(f"Name: {label_of(tag)}")
                st.caption(f"Page: {tag.get('page', '—')}")
                property_fields = {
                    "unit_no": "Unit Number", "floor_level": "Floor level",
                    "matched_text": "Read From Sheet", "source": "Source",
                    "unit_plan": "Unit Plan", "building": "Building",
                    "quantity": "Quantity", "unit_type": "Unit Type",
                }
                for field, label in property_fields.items():
                    if field in tag:
                        st.caption(f"{label}: {tag.get(field) or '—'}")
            elif active_panel == "Search":
                query = st.text_input("Search markup names", key=f"dock_search_{store}")
                for result in (item for item in tags
                               if query and query.casefold() in label_of(item).casefold()):
                    if st.button(f"{label_of(result)} · Page {result['page']}",
                                 key=f"dock_search_result_{store}_{result['tag_id']}",
                                 use_container_width=True):
                        st.session_state[review_page_key] = int(result["page"])
                        st.session_state[cursor_key] = int(result["_i"])
                        view_state["page_navigation"] = False
                        view_state["focus_request"] += 1
                        st.rerun(scope="fragment")
            elif active_panel in {"Floor Plan", "Unit Plan"}:
                st.caption(f"{active_panel} is open in the document workspace.")
                st.caption(f"{len(tags)} records across {len(workflow_pages)} selected pages.")
            elif active_panel == "Building Visibility":
                if store == "tags":
                    building_visibility_control("building_visibility_dock")
                else:
                    st.caption("Building visibility applies to Floor Plan markups.")
            elif active_panel == "Tool Chest":
                st.caption("Quick access to the existing takeoff tools")
                if st.button("Add by Drawing", key=f"toolchest_draw_{store}",
                             use_container_width=True):
                    st.session_state[add_mode_key] = True
                    st.session_state[add_pending_key] = None
                    st.rerun(scope="fragment")
                if st.button("Add by Name", key=f"toolchest_name_{store}",
                             use_container_width=True):
                    st.session_state[add_name_open_key] = True
                    st.session_state[add_pending_key] = None
                    st.rerun(scope="fragment")
                if st.button("Fit to Selected Tag", key=f"toolchest_fit_{store}",
                             use_container_width=True):
                    view_state["mode"] = "tag"
                    view_state["focus_request"] += 1
                    view_state["page_navigation"] = False
                    st.session_state[review_page_key] = int(tag["page"])
                    st.rerun(scope="fragment")
                if st.button("Fit to Page Context", key=f"toolchest_context_{store}",
                             use_container_width=True):
                    view_state["mode"] = "context"
                    view_state["focus_request"] += 1
                    view_state["page_navigation"] = False
                    st.session_state[review_page_key] = int(tag["page"])
                    st.rerun(scope="fragment")
            elif active_panel == "Measurements":
                page_width, page_height = page_sizes[review_page]
                measure_mode = bool(st.session_state.get(measure_mode_key, False))
                measure_button = "Stop measuring" if measure_mode else "Measure on drawing"
                if st.button(measure_button, key=f"measure_mode_{store}",
                             type="primary" if measure_mode else "secondary",
                             use_container_width=True):
                    st.session_state[measure_mode_key] = not measure_mode
                    st.session_state[measure_pending_key] = None
                    st.rerun(scope="fragment")
                if st.session_state.get(measure_pending_key):
                    st.caption("Click a second point on the drawing to finish the measurement.")
                elif measure_mode:
                    st.caption("Click two points on the drawing. Dragging still pans the page.")
                measurement_units = st.selectbox(
                    "Display units", ["Points", "Inches", "Feet", "Millimeters"],
                    key=f"measurement_units_{store}")
                factor = {"Points": 1.0, "Inches": 1 / 72,
                          "Feet": 1 / 864, "Millimeters": 25.4 / 72}[measurement_units]
                st.metric("Page width", f"{page_width * factor:.2f} {measurement_units.lower()}")
                st.metric("Page height", f"{page_height * factor:.2f} {measurement_units.lower()}")
                page_measurements = [entry for entry in measurements
                                     if int(entry.get("page", -1)) == int(review_page)]
                for entry in page_measurements:
                    entry["label"] = (f"{entry['length_pt'] * factor:.2f} "
                                       f"{measurement_units.lower()}")
                    st.caption(f"Page {review_page}: {entry['length_pt'] * factor:.2f} "
                               f"{measurement_units.lower()}")
                if page_measurements and st.button(
                        "Clear measurements on this page", key=f"measure_clear_{store}",
                        use_container_width=True):
                    measurements[:] = [entry for entry in measurements
                                       if int(entry.get("page", -1)) != int(review_page)]
                    st.rerun(scope="fragment")
            elif active_panel == "Layers":
                with fitz.open(stream=pdf, filetype="pdf") as layer_doc:
                    pdf_layers = layer_doc.get_ocgs()
                if not pdf_layers:
                    st.info("This PDF has no optional content layers.")
                else:
                    layer_state_key = f"pdf_layers_{file_hash}"
                    visible_layers = st.session_state.setdefault(
                        layer_state_key,
                        {str(xref): bool(info.get("on", True))
                         for xref, info in pdf_layers.items()})
                    st.caption("PDF optional content layers")
                    for xref, info in pdf_layers.items():
                        name = str(info.get("name") or f"Layer {xref}")
                        widget_key = f"pdf_layer_{file_hash}_{store}_{xref}"
                        st.session_state.setdefault(
                            widget_key, bool(visible_layers.get(str(xref), info.get("on", True))))
                        st.checkbox(
                            name, key=widget_key,
                            on_change=save_pdf_layer_visibility,
                            args=(layer_state_key, int(xref), widget_key))
    with splitter_col:
        render_workspace_splitter(f"review-{store}", collapsed=active_panel is None)
    # Review actions are available in the Markups dock; leave them inert while
    # another panel is open so the viewer and table can still render normally.
    keep = drop = back = jump = False
    if active_panel == "Markups":
        with review_sidebar.container(key=f"section3_sidebar_{store}"):
            header_col, close_col = st.columns([5, 1])
            header_col.markdown("**Markups / Annotations**")
            if close_col.button("×", key=f"dock_close_markups_{store}", help="Close panel"):
                st.session_state[active_panel_key] = None
                st.rerun(scope="fragment")
            st.markdown("**Add Tag**")
            add_mode_key = ("section3_add_tag_mode" if store == "tags"
                            else "section6_add_unit_mode")
            add_pending_key = ("section3_pending_add" if store == "tags"
                               else "section6_pending_add")
            add_name_open_key = ("section3_add_by_name_open" if store == "tags"
                                 else "section6_add_by_name_open")
            add_title = "Floor Tag" if store == "tags" else "Unit Plan Tag"
            pending_add = st.session_state.get(add_pending_key)
            if st.session_state.get(add_mode_key):
                st.caption("Click on the drawing to place a tag.")
                if st.button("Cancel", key=f"{store}_sidebar_cancel_drawing",
                             use_container_width=True):
                    st.session_state[add_mode_key] = False
                    st.session_state[add_pending_key] = None
                    st.rerun(scope="fragment")
            elif pending_add or st.session_state.get(add_name_open_key):
                if pending_add:
                    st.caption(f"Name the tag on page {pending_add['page']}.")
                with st.form(f"{store}_sidebar_add_name", clear_on_submit=True):
                    add_name = st.text_input(f"{add_title} name")
                    add_col, cancel_col = st.columns(2)
                    add_submit = add_col.form_submit_button("Add Tag", type="primary",
                                                            use_container_width=True)
                    cancel_add = cancel_col.form_submit_button("Cancel", use_container_width=True)
                if add_submit:
                    if not add_name.strip():
                        st.error("Enter a tag name.")
                    else:
                        target_page = int(pending_add["page"]) if pending_add else review_page
                        target_x = float(pending_add["x"]) if pending_add else page_width / 2
                        target_y = float(pending_add["y"]) if pending_add else page_height / 2
                        new_item = new_tag(
                            target_page, target_x, target_y, add_name.strip(),
                            next((item.get("floor_level") for item in tags
                                  if int(item["page"]) == target_page), ""))
                        st.session_state[store] = list(st.session_state.get(store) or []) + [new_item]
                        st.session_state[cursor_key] = len(tags)
                        st.session_state[review_page_key] = target_page
                        st.session_state[selection_key] = []
                        st.session_state[f"selected_markup_{store}"] = str(new_item["tag_id"])
                        st.session_state[add_mode_key] = False
                        st.session_state[add_pending_key] = None
                        st.session_state[add_name_open_key] = False
                        st.rerun(scope="fragment")
                if cancel_add:
                    st.session_state[add_pending_key] = None
                    st.session_state[add_name_open_key] = False
                    st.rerun(scope="fragment")
            else:
                if st.button("By Drawing", key=f"{store}_sidebar_add_drawing",
                             use_container_width=True):
                    st.session_state[add_mode_key] = True
                    st.session_state[add_pending_key] = None
                    st.session_state[add_name_open_key] = False
                    st.rerun(scope="fragment")
                if st.button("By Name", key=f"{store}_sidebar_add_by_name",
                             use_container_width=True):
                    st.session_state[add_name_open_key] = True
                    st.session_state[add_pending_key] = None
                    st.session_state[add_mode_key] = False
                    st.rerun(scope="fragment")
            fit_col, context_col = st.columns(2)
            if fit_col.button("Fit to Tag", key=f"fit_tag_{store}", use_container_width=True):
                view_state["mode"] = "tag"
                view_state["focus_request"] += 1
                view_state["page_navigation"] = False
                st.session_state[review_page_key] = int(tag["page"])
                st.session_state[selection_key] = []
                st.rerun(scope="fragment")
            if context_col.button("Fit to Context", key=f"fit_context_{store}", use_container_width=True):
                view_state["mode"] = "context"
                view_state["focus_request"] += 1
                view_state["page_navigation"] = False
                st.session_state[review_page_key] = int(tag["page"])
                st.session_state[selection_key] = []
                st.rerun(scope="fragment")
            st.progress((cursor + 1) / len(tags))
            with st.form(f"review_{store}_{cursor}", clear_on_submit=False, border=False):
                name_label = ("Unit Plan name (correct only if needed)" if store == "units"
                              else f"{word} name")
                name = st.text_input(name_label, value=label_of(tag),
                                     key=f"name_{store}_{cursor}")
                action_col, delete_col = st.columns([1, 1])
                keep = action_col.form_submit_button("✔ Keep and Next", type="primary",
                                                     use_container_width=True)
                drop = delete_col.form_submit_button(f"✖ Wrong / Delete {word}",
                                                     use_container_width=True)
            back_col, end_col = st.columns(2)
            back = back_col.button("← Back", use_container_width=True, disabled=cursor == 0,
                                   key=f"back_{store}")
            jump = end_col.button(f"Last {word}", use_container_width=True,
                                  key=f"jump_{store}")
    
    with review_main:
        selected_building = st.session_state.get("building_visibility", ALL_BUILDINGS)
        with st.container(border=True):
            st.markdown(
                f"**Reviewing {word.lower()} {active_tag_position} of {len(active_page_tags)} "
                f"on page {tag['page']} | Viewer page {review_page} of {page_count} "
                f"({len(page_tags)} {word.lower()}{'' if len(page_tags) == 1 else 's'} on page) "
                f"| {tag.get('floor_level') or 'Floor level not identified'} "
                f"| **Detected tag: {label_of(tag)}**"
            )
            visible_records = visible_annotation_records(
                viewer_annotation_records, selected_building, review_page)
            marker_rows = []
            for item in visible_records:
                shown_item = to_view(ROT, displayed_tag(item))
                anchor_item = to_view(ROT, item)
                building = str(item.get("building") or "")
                image_sx, image_sy = raster_w / page_width, raster_h / page_height
                marker_rows.append({
                    "id": str(item.get("annotation_id") or item["tag_id"]),
                    "record_id": str(item.get("original_tag_id") or item["tag_id"]),
                    "original_tag_id": str(item.get("original_tag_id") or item["tag_id"]),
                    "building": building,
                    "generated": bool(item.get("generated")),
                    "x": (float(shown_item["x"]) + float(shown_item["w"]) / 2)
                         * raster_w / page_width
                         + float(item.get("display_offset_x") or 0) * raster_w / page_width,
                    "source_x": (float(anchor_item["x"]) + float(anchor_item["w"]) / 2)
                                * image_sx,
                    "source_y": (float(anchor_item["y"]) + float(anchor_item["h"]) / 2)
                                * image_sy,
                    "y": (float(shown_item["y"]) + float(shown_item["h"]) / 2)
                         * raster_h / page_height,
                    "anchor_x": (float(anchor_item["x"]) + float(anchor_item["w"]) / 2)
                                * image_sx,
                    "anchor_y": (float(anchor_item["y"]) + float(anchor_item["h"]) / 2)
                                * image_sy,
                    "anchor_bounds": [float(anchor_item["x"]) * image_sx,
                                      float(anchor_item["y"]) * image_sy,
                                      (float(anchor_item["x"]) + float(anchor_item["w"])) * image_sx,
                                      (float(anchor_item["y"]) + float(anchor_item["h"])) * image_sy],
                    "position_manual": (item.get("adjusted_x") is not None
                                        and item.get("adjusted_y") is not None),
                    "name": label_of(item),
                    "display_name": (f"{label_of(item)} — {building}" if building
                                     else label_of(item)),
                    "color": (item.get("building_color") or
                              ("#168a65" if item.get("source") == "correspondence_copy"
                               else None)),
                })
            selected_view_id = next((str(item.get("annotation_id")) for item in visible_records
                                     if str(item.get("original_tag_id")) == selected_review_id
                                     and (selected_building == ALL_BUILDINGS
                                          and not item.get("generated")
                                          or str(item.get("building") or "").casefold()
                                          == selected_building.casefold())),
                                    selected_review_id)
            drag_event = page_viewer(
                image=image_url, width=raster_w, height=raster_h,
                markers=marker_rows,
                selected=selected_view_id,
                selected_ids=st.session_state.get(selection_key, []),
                selection_enabled=store in {"tags", "units"},
                selection_label="Tags" if store == "tags" else "Labels",
                interactive_actions=True,
                review=True,
                auto_place_labels=(store == "tags"),
                text_obstacles=text_obstacles,
                allow_place=(store in {"tags", "units"} and bool(
                    st.session_state.get("section3_add_tag_mode" if store == "tags"
                                         else "section6_add_unit_mode"))),
                focus=[focus_cx * raster_w / page_width,
                       focus_cy * raster_h / page_height,
                       visible_width * raster_w / page_width,
                       visible_height * raster_h / page_height],
                focus_request=view_state["focus_request"],
                # Keep ordinary marker selection from changing the focus key. The
                # viewer can then retain its current zoom and pan while the active
                # review record advances; explicit Fit actions still bump the request.
                focus_key=(f"{review_page}:tag" if focus_active_tag
                           else f"{review_page}:page"),
                page_number=review_page, page_count=page_count,
                navigation_id=f"review_{store}",
                viewer_id=f"review-{store}",
                    measure_mode=bool(st.session_state.get(measure_mode_key, False)),
                    measurements=measurements,
                    key="unit_matrix_workspace_viewer", default=None)
        markup_list_key = f"markups_list_open_{store}"
        show_markup_list = st.toggle(
            "Markups List", value=st.session_state.get(markup_list_key, True),
            key=f"{markup_list_key}_widget")
        st.session_state[markup_list_key] = show_markup_list
        render_viewer_table_splitter(f"review-{store}", collapsed=not show_markup_list)
        if store == "tags":
            drawing_tab, summary_tab, shared_tab = st.tabs(
                ["Floor Tag List", "Floor Unit Summary", "Shared Buildings"])
        elif store == "units":
            drawing_tab, summary_tab = st.tabs(["Section 6: Unit Plan Tag List", "Unit Plan Summary"])
            shared_tab = None
        else:
            drawing_tab, summary_tab = nullcontext(), None
            shared_tab = None
        with drawing_tab:
            if not show_markup_list:
                st.caption("Markups List is collapsed. Turn it on to search, filter, edit, or delete records.")
            else:
                st.markdown("**Section 3: Floor Tag List**" if store == "tags"
                            else "**Section 6: Unit Plan Tag List**")
                selected_record = next((item for item in tags
                                        if str(item.get("tag_id")) == str(selected_table_id)), None)
                editing_key = f"tag_table_editing_{store}"
                action_cols = st.columns(4)
                if action_cols[0].button("Select", key=f"{store}_table_select",
                                         disabled=selected_record is None,
                                         use_container_width=True):
                    st.session_state[cursor_key] = next(
                        i for i, item in enumerate(tags)
                        if str(item.get("tag_id")) == str(selected_record["tag_id"]))
                    st.session_state[review_page_key] = int(selected_record["page"])
                    st.session_state[selection_key] = []
                    view_state["page_navigation"] = False
                    view_state["focus_request"] += 1
                    st.rerun(scope="fragment")
                if action_cols[1].button("Rename", key=f"{store}_table_rename",
                                         disabled=selected_record is None,
                                         use_container_width=True):
                    st.session_state[editing_key] = str(selected_record["tag_id"])
                    st.rerun(scope="fragment")
                if action_cols[2].button("Delete", key=f"{store}_table_delete",
                                         disabled=selected_record is None,
                                         use_container_width=True):
                    delete_active_record(
                        store, "units" if store == "units" else "floor",
                        str(selected_record["tag_id"]))
                    st.session_state[editing_key] = None
                    st.rerun()
                if action_cols[3].button("Undo", key=f"{store}_table_undo",
                                         disabled=not bool(st.session_state.get("deleted_records")
                                                            or st.session_state.get("markup_undo")),
                                         use_container_width=True):
                    undo_latest_markup_action()
                    st.session_state[editing_key] = None
                    st.rerun()
                table_result = tag_table(
                    rows=[{"id": str(item["tag_id"]), "name": label_of(item),
                           "page": int(item["page"]),
                           "unit_no": str(item.get("unit_no") or ""),
                           "floor_level": str(item.get("floor_level") or ""),
                           "source": str(item.get("source") or ""),
                           "origin": ("Copied" if item.get("source") == "correspondence_copy"
                                      else "")} for item in tags],
                    selected=selected_table_id, instance=f"review-{store}",
                    editing=st.session_state.get(editing_key),
                    key=f"review_tag_table_{store}", default=None)
        if summary_tab is not None and store == "tags":
            with summary_tab:
                floor_summary_rows = editable_summary(
                    tags, "floor", "Floor Tag", "floor_qty_corrections",
                    rerun_app_on_edit=True, height=360,
                    shared_buildings=st.session_state.get("shared_buildings", {}))
                floor_names = [row["Name"] for row in floor_summary_rows]
                if len({str(name).casefold() for name in floor_names}) != len(floor_names):
                    st.warning("Some displayed Floor Tag names have separate original-name "
                               "groups. Their quantities remain separate so edits cannot "
                               "overwrite another group.")
                show_summary_total(floor_summary_rows, "Floor Tag", include_calculated=True)
        if shared_tab is not None:
            with shared_tab:
                shared_buildings_tab(tags)
        elif summary_tab is not None and store == "units":
            with summary_tab:
                unit_summary_rows = editable_summary(
                    tags, "unit", "Unit Plan", "unit_qty_corrections",
                    rerun_app_on_edit=True, height=360)
                st.session_state.unit_plan_summary_rows = unit_summary_rows
                unit_names = [row["Name"] for row in unit_summary_rows]
                if len({str(name).casefold() for name in unit_names}) != len(unit_names):
                    st.warning("Some displayed Unit Plan names have separate original-name "
                               "groups. Their quantities remain separate so edits cannot "
                               "overwrite another group.")
                show_summary_total(unit_summary_rows, "Unit Plan")
        if drag_event and drag_event.get("type") == "measure_point":
            event_id = str(drag_event.get("event_id") or "")
            seen_key = f"seen_{store}_measurement_event"
            if event_id and event_id != st.session_state.get(seen_key):
                st.session_state[seen_key] = event_id
                point = {
                    "page": int(review_page),
                    "x": max(0.0, min(float(raster_w), float(drag_event.get("x", 0)))),
                    "y": max(0.0, min(float(raster_h), float(drag_event.get("y", 0)))),
                }
                pending_point = st.session_state.get(measure_pending_key)
                if not pending_point or int(pending_point.get("page", -1)) != int(review_page):
                    st.session_state[measure_pending_key] = point
                else:
                    dx = (point["x"] - float(pending_point["x"])) * page_width / raster_w
                    dy = (point["y"] - float(pending_point["y"])) * page_height / raster_h
                    length_pt = math.hypot(dx, dy)
                    units = st.session_state.get(f"measurement_units_{store}", "Feet")
                    factor = {"Points": 1.0, "Inches": 1 / 72,
                              "Feet": 1 / 864, "Millimeters": 25.4 / 72}.get(units, 1 / 864)
                    measurements.append({
                        "page": int(review_page), "x1": float(pending_point["x"]),
                        "y1": float(pending_point["y"]), "x2": point["x"], "y2": point["y"],
                        "length_pt": length_pt,
                        "label": f"{length_pt * factor:.2f} {units.lower()}",
                    })
                    st.session_state[measure_pending_key] = None
                st.rerun(scope="fragment")
        if drag_event and drag_event.get("type") == "page_nav":
            event_id = drag_event.get("event_id")
            seen_key = f"seen_page_nav_{store}"
            if event_id and event_id != st.session_state.get(seen_key):
                st.session_state[seen_key] = event_id
                review_page = max(1, min(page_count, int(drag_event.get("page", review_page))))
                st.session_state[review_page_key] = review_page
                st.session_state[f"selected_record_ids_{store}"] = []
                view_state["page_navigation"] = True
                view_state["focus_request"] += 1
                st.rerun(scope="fragment")
    if drag_event and drag_event.get("type") in {"selection_change", "delete_selected"}:
        event_id = str(drag_event.get("event_id") or "")
        seen_key = f"seen_{store}_selection_event"
        if event_id and event_id != st.session_state.get(seen_key):
            st.session_state[seen_key] = event_id
            selection_key = f"selected_record_ids_{store}"
            active_page_records = [item for item in tags
                                   if int(item.get("page", -1)) == int(review_page)]
            if drag_event["type"] == "selection_change":
                st.session_state[selection_key] = existing_record_ids(
                    active_page_records, drag_event.get("ids") or [])
                st.rerun(scope="fragment")
            else:
                deleted_count = delete_active_records(
                    store, "unit" if store == "units" else "floor",
                    st.session_state.get(selection_key, []))
                if deleted_count:
                    st.rerun()
    if drag_event and drag_event.get("type") in {"add_click_mode", "add_by_name"} \
            and store in {"tags", "units"}:
        event_id = str(drag_event.get("event_id") or "")
        seen_key = f"seen_{store}_toolbar_add_event"
        if event_id and event_id != st.session_state.get(seen_key):
            st.session_state[seen_key] = event_id
            mode_key = ("section3_add_tag_mode" if store == "tags"
                        else "section6_add_unit_mode")
            pending_key = ("section3_pending_add" if store == "tags"
                           else "section6_pending_add")
            if drag_event["type"] == "add_click_mode":
                st.session_state[mode_key] = True
                st.session_state[pending_key] = None
            else:
                st.session_state[mode_key] = False
                st.session_state[pending_key] = {
                    "page": review_page, "x": page_width / 2,
                    "y": page_height / 2,
                }
            st.rerun(scope="fragment")
    if drag_event and drag_event.get("type") == "place" and store in {"tags", "units"}:
        event_id = str(drag_event.get("event_id") or "")
        seen_place_key = f"seen_{store}_place_event"
        if event_id and event_id != st.session_state.get(seen_place_key):
            st.session_state[seen_place_key] = event_id
            center_x, center_y = from_view(
                ROT, review_page, float(drag_event["x"]) * page_width / raster_w,
                float(drag_event["y"]) * page_height / raster_h)
            pending_key = ("section3_pending_add" if store == "tags"
                           else "section6_pending_add")
            mode_key = ("section3_add_tag_mode" if store == "tags"
                        else "section6_add_unit_mode")
            st.session_state[pending_key] = {
                "page": review_page, "x": center_x, "y": center_y}
            st.session_state[mode_key] = False
            st.rerun(scope="fragment")
    if drag_event and drag_event.get("type") == "undo":
        if undo_latest_markup_action():
            st.rerun()
    if drag_event and drag_event.get("type") == "auto_detect" and store == "tags":
        found: list[dict] = []
        with fitz.open(stream=pdf, filetype="pdf") as doc:
            for page_no in chosen:
                found.extend(count_page(doc[page_no - 1], page_no))
        st.session_state.update(
            tags=found, cursor=0,
            review_page_tags=found[0]["page"] if found else next(iter(chosen), 1),
            tagged_pdf=None, tagged_pdf_path=None, match=None, match_warning=None)
        st.session_state[selection_key] = []
        st.rerun()
    if drag_event and drag_event.get("type") == "auto_detect" and store == "units":
        label_pages = st.session_state.get("unit_pages") or []
        found = []
        with fitz.open(stream=pdf, filetype="pdf") as doc:
            for page_no in label_pages:
                found.extend(detect_unit_labels(doc[page_no - 1], page_no))
        st.session_state.update(units=found, units_cursor=0, unit_plan_summary_rows=None,
                                tagged_pdf=None, tagged_pdf_path=None, match=None,
                                match_warning=None)
        st.session_state[selection_key] = []
        st.rerun()
    if drag_event and drag_event.get("type") not in {
                "page_nav", "place", "measure_point", "undo", "auto_detect", "add_click_mode", "add_by_name",
            "selection_change", "delete_selected"}:
        event_id = drag_event.get("event_id", drag_event.get("sequence"))
        seen_id = st.session_state.get(f"seen_markup_event_{store}")
        if event_id != seen_id:
            st.session_state[f"seen_markup_event_{store}"] = event_id
            try:
                marker_id = original_tag_id(str(drag_event["id"]),
                                            viewer_annotation_records)
                moving_tag = next(item for item in tags
                                  if str(item.get("tag_id")) == marker_id)
                st.session_state[f"selected_markup_{store}"] = marker_id
                if drag_event.get("type") == "select":
                    selection_key = f"selected_record_ids_{store}"
                    st.session_state[selection_key] = toggle_selection(
                        st.session_state.get(selection_key, []), marker_id,
                        additive=True)
                    st.session_state[cursor_key] = next(
                        index for index, item in enumerate(tags)
                        if str(item.get("tag_id")) == marker_id)
                    st.session_state[review_page_key] = int(moving_tag["page"])
                    view_state["page_navigation"] = False
                    st.rerun(scope="fragment")
                elif drag_event.get("type") == "delete":
                    delete_active_record(store, "units" if store == "units" else "floor",
                                         marker_id)
                    st.rerun()
                elif drag_event.get("type") == "rename":
                    rename_active_record(store, marker_id, str(drag_event.get("name") or ""))
                    st.rerun()
                elif drag_event.get("type") == "move":
                    center_x, center_y = from_view(
                        ROT, moving_tag["page"],
                        float(drag_event["x"]) * page_width / raster_w,
                        float(drag_event["y"]) * page_height / raster_h)
                    record_markup_move(store, moving_tag, center_x, center_y)
                st.rerun(scope="fragment")
            except (KeyError, TypeError, ValueError, StopIteration) as exc:
                st.warning(f"Could not update this marker position: {exc}")
    if show_markup_list:
        handle_tag_table_event(store, table_result, cursor_key=cursor_key)

    if keep:
        old_name = label_of(tag)
        clean = name.strip()
        clean = "" if clean in ("", "?") else clean
        propagate_rename(tags, tag, clean, case_sensitive=store == "units")
        current_name = label_of(tag)
        if store == "tags":
            reconcile_match_rename(old_name, current_name, tags)
        elif store == "units":
            reconcile_plan_rename(old_name, current_name, tags, tag)
        st.session_state[cursor_key] = min(cursor + 1, len(tags) - 1)
        next_tag = tags[st.session_state[cursor_key]]
        st.session_state[review_page_key] = int(next_tag["page"])
        st.session_state[selection_key] = []
        view_state["page_navigation"] = False
        if old_name != current_name:
            regenerate_tagged_pdf()
            st.rerun()
        st.rerun(scope="fragment")
    if drop:
        st.session_state.pending_delete = {
            "store": store, "category": "units" if store == "units" else "floor",
            "tag_id": str(tag["tag_id"]), "name": label_of(tag), "page": tag["page"],
        }
        st.rerun()
    if back:
        st.session_state[cursor_key] = cursor - 1
        st.session_state[review_page_key] = int(tags[cursor - 1]["page"])
        st.session_state[selection_key] = []
        view_state["page_navigation"] = False
        st.rerun(scope="fragment")
    if jump:
        st.session_state[cursor_key] = len(tags) - 1
        st.session_state[review_page_key] = int(tags[-1]["page"])
        st.session_state[selection_key] = []
        view_state["page_navigation"] = False
        st.rerun(scope="fragment")


st.session_state.setdefault("active_workflow", "Floor Plan")
workflow_options = ["Floor Plan", "Unit Plan", "Takeoff & Export"]
if st.session_state.get("workspace_tabs") not in workflow_options:
    current_workflow = st.session_state.get("active_workflow", "Floor Plan")
    st.session_state.workspace_tabs = (
        current_workflow if current_workflow in workflow_options else "Floor Plan")
st.radio("Workspace", workflow_options, horizontal=True, key="workspace_tabs",
         label_visibility="collapsed")
st.session_state.active_workflow = st.session_state.workspace_tabs

if st.session_state.workspace_tabs == "Floor Plan":
    if st.session_state.get("pick_pages", True):
        rail, dock, canvas = st.columns([0.36, 1.85, 6.0], gap="small")
        with rail:
            if st.button("", icon=":material/description:", key="picker_rail_pages",
                         help="Pages / Thumbnails", type="primary", use_container_width=True):
                st.session_state.selection_preview_page = (
                    st.session_state.get("selection_preview_page") or
                    next(iter(sorted(st.session_state.selected_floor_pages)), 1))
        with dock.container(height=590, border=True, key="floor_page_dock"):
            st.markdown("**Floor Plan Pages**")
            select_col, clear_col = st.columns(2)
            select_all = select_col.button("Select all", key="floor_select_all",
                                           use_container_width=True)
            clear_all = clear_col.button("Clear", key="floor_clear_all",
                                         use_container_width=True)
            show_thumbs = st.toggle(
                "Show page images", value=st.session_state.show_page_images,
                key="show_page_images_widget", on_change=save_page_selection_toggle,
                args=("show_page_images", "show_page_images_widget"))
            selected_floor_pages = set(st.session_state.selected_floor_pages)
            for pn in ALL:
                if select_all:
                    st.session_state[key_of(pn)] = True
                    selected_floor_pages.add(pn)
                elif clear_all:
                    st.session_state[key_of(pn)] = False
                    selected_floor_pages.discard(pn)
            if select_all or clear_all:
                st.session_state.selected_floor_pages = selected_floor_pages
            chosen = [pn for pn in ALL if pn in selected_floor_pages]
            st.caption(f"**{len(chosen)} of {page_count} pages selected**")
            show_counts = st.toggle(
                "Show tag counts", value=st.session_state.show_page_counts,
                key="show_page_counts_widget", on_change=save_page_selection_toggle,
                args=("show_page_counts", "show_page_counts_widget"))
            limit_key = f"thumbnail_limit_{file_hash}"
            st.session_state.setdefault(limit_key, 30)
            visible_pages = sorted(set(ALL[:st.session_state[limit_key]]) | set(chosen))
            rendered_pages: dict[int, tuple[bytes | None, str | None]] = {}
            if show_thumbs:
                page_batches = [tuple(visible_pages[i:i + 24])
                                for i in range(0, len(visible_pages), 24)]
                with st.spinner(f"Loading {len(visible_pages)} page previews?"):
                    for batch in page_batches:
                        rendered_pages.update(thumbnail_batch(file_hash, pdf, batch))
            for start_idx in range(0, len(visible_pages), 2):
                row = visible_pages[start_idx:start_idx + 2]
                for column, pn in zip(st.columns(2), row):
                    with column:
                        note = f" ? {tag_counts(file_hash, pdf, pn)} tags" if show_counts else ""
                        if key_of(pn) not in st.session_state:
                            st.session_state[key_of(pn)] = pn in st.session_state.selected_floor_pages
                        if show_thumbs:
                            image_bytes, page_error = rendered_pages[pn]
                            if image_bytes:
                                st.image(image_bytes, use_container_width=True)
                            else:
                                st.warning(f"Page {pn} preview unavailable")
                                st.caption(page_error or "The page could not be rendered.")
                        st.checkbox(f"**{pn}**{note}", key=key_of(pn),
                                    help=page_label(pn), on_change=save_page_selection,
                                    args=(pn,))
                        if st.button("Preview Page", key=f"open_page_preview_{pn}",
                                     help=page_label(pn), use_container_width=True):
                            st.session_state.selection_preview_page = pn
                            st.session_state.selection_preview_zoom = 1.0
                            st.session_state.selection_preview_fit = "width"
                            st.rerun()
            if len(visible_pages) < page_count and st.button(
                    f"Load next {min(30, page_count - len(visible_pages))} pages",
                    key=f"load_more_thumbnails_{file_hash}", use_container_width=True):
                st.session_state[limit_key] = min(page_count, st.session_state[limit_key] + 30)
                st.rerun()
            chosen = [pn for pn in ALL if pn in st.session_state.selected_floor_pages]
            if chosen and st.button(f"Count units on {len(chosen)} page(s)",
                                    type="primary", key="count_selected_floor_pages",
                                    use_container_width=True):
                found: list[dict] = []
                progress = st.progress(0.0, text="Scanning?")
                with fitz.open(stream=pdf, filetype="pdf") as doc:
                    for n, pn in enumerate(chosen, start=1):
                        found += count_page(doc[pn - 1], pn)
                        progress.progress(n / len(chosen), text=f"Page {pn} ({n} of {len(chosen)})")
                progress.empty()
                st.session_state.update(tags=found, pages=chosen, cursor=0,
                                        review_page_tags=found[0]["page"] if found else next(iter(chosen), 1),
                                        add_page=next(iter(chosen), 1),
                                        tagged_pdf=None, tagged_pdf_path=None, pick_pages=False,
                                        pending=None, match=None, match_warning=None)
                st.rerun()
        with canvas:
            preview_page = st.session_state.get("selection_preview_page")
            if preview_page not in ALL:
                preview_page = next(iter(sorted(st.session_state.selected_floor_pages)), 1)
                st.session_state.selection_preview_page = preview_page
            st.caption(f"Previewing page {preview_page} · select pages in the dock.")
            render_selection_canvas(int(preview_page), page_count)
        st.stop()

    chosen = st.session_state.pages
    chosen = st.session_state.pages
    tags = reindex()
    summary_col, change_col = st.columns([4, 1])
    page_counts = [sum(1 for item in tags if int(item["page"]) == int(pn))
                   for pn in sorted({int(item["page"]) for item in tags})]
    summary_col.caption(
        f"Counting {len(chosen)} pages · {len(tags)} units across "
        f"{len(page_counts)} page(s) with tags")
    if change_col.button("Change pages", use_container_width=True):
        st.session_state.pick_pages = True
        st.rerun()

    # Per-page detail remains available in the Markups List and summary tabs. Keep the
    # takeoff status in one compact line so the review workspace starts above the fold.

    deleted_records = st.session_state.get("deleted_records") or []
    markup_undo = st.session_state.get("markup_undo") or []
    if deleted_records or markup_undo:
        latest_action = markup_undo[-1] if markup_undo else None
        if latest_action and latest_action.get("type") == "move":
            undo_label = "Undo tag movement"
        elif deleted_records:
            latest_entry = deleted_records[-1]
            latest_deleted = latest_entry["tag"]
            batch_id = str(latest_entry.get("batch_id") or "")
            batch_count = (sum(1 for entry in reversed(deleted_records)
                               if entry.get("batch_id") == batch_id)
                           if batch_id else 0)
            undo_label = (f"Undo bulk delete ({batch_count} records)" if batch_count
                          else f"Undo latest delete: {label_of(latest_deleted)} · page "
                               f"{latest_deleted.get('page', '—')}")
        else:
            undo_label = "Undo latest action"
        if st.button(undo_label,
                     key="undo_latest_record_delete"):
            undo_latest_markup_action()
            st.rerun()
    pending_delete = st.session_state.get("pending_delete")
    if pending_delete:
        st.warning(f"Delete {pending_delete['name']} from page {pending_delete.get('page', '—')}? "
                   "Its original record will be kept for Undo.")
        confirm_col, cancel_col, _ = st.columns([1, 1, 4])
        if confirm_col.button("Confirm Delete", type="primary", key="confirm_record_delete"):
            if delete_active_record(pending_delete["store"], pending_delete["category"],
                                    pending_delete["tag_id"]):
                st.rerun()
        if cancel_col.button("Cancel", key="cancel_record_delete"):
            st.session_state.pending_delete = None
            st.rerun()

    floor_summary_rows = build_shared_summary(
        tags, st.session_state.setdefault("floor_qty_corrections", {}),
        st.session_state.get("shared_buildings", {}))
    floor_summary = summary_pairs(floor_summary_rows, quantity_key="Calculated Qty",
                                  preserve_names=True)
    floor_names = [row["Name"] for row in floor_summary_rows]

    # ----------------------------------------------------------------- 2. walkthrough
    walkthrough()

    # ----------------------------------------------------------------- 3. add a missed tag
    st.caption("Add missed tags from the Markups dock or place them directly on the drawing.")

    @st.fragment
    def viewer() -> None:
        # Unit-plan sheets are offered too, so a missed unit label can be clicked in the
        # same way. A click on one of those pages adds to the unit labels, not the units.
        label_pages = st.session_state.get("unit_pages") or []
        if st.session_state.get("add_page") not in ALL:
            st.session_state.add_page = next(iter(chosen or label_pages or ALL), 1)
        pn = int(st.session_state.add_page)
        available_pages = sorted(set(chosen) | set(label_pages))
        store = "units" if pn in label_pages and pn not in chosen else "tags"
        tags = reindex(store)
        if store == "units":
            st.caption("This is a unit-plan sheet — anything added here joins the unit labels.")

        width, height = page_sizes[pn]
        on_page = [t for t in tags if t["page"] == pn]
        annotation_records = build_annotation_records(
            tags, st.session_state.get("shared_buildings", {}) if store == "tags" else {})
        visibility = (st.session_state.get("building_visibility", ALL_BUILDINGS)
                      if store == "tags" else ALL_BUILDINGS)
        visible_records = visible_annotation_records(annotation_records, visibility, pn)
        image_url, raster_w, raster_h = full_page(file_hash, pdf, pn)
        text_obstacles = (review_text_obstacles(file_hash, pdf, pn, raster_w, raster_h)
                          if store == "tags" else [])
        selected_add_id = str(st.session_state.get(f"selected_markup_{store}") or "")
        if selected_add_id not in {str(item.get("tag_id")) for item in on_page}:
            selected_add_id = ""
        workspace_sidebar, splitter_col, workspace_main = st.columns([1.1, 0.05, 3.9], gap="small")
        with splitter_col:
            render_workspace_splitter("section4-add")
        with workspace_sidebar.container(key="section4_sidebar"):
            thumbnails_tab, details_tab = st.tabs(["Thumbnails", "Tag Details"])
            with thumbnails_tab:
                for page_no in available_pages:
                    thumb_col, page_col = st.columns([1.25, 1])
                    thumb_col.image(thumbnail(file_hash, pdf, page_no, zoom=0.10),
                                    use_container_width=True)
                    sheet_label = sheets.get(page_no, {}).get("sheet") or f"Page {page_no}"
                    if page_col.button(f"{sheet_label}" + (" ✓" if page_no == pn else ""),
                                       key=f"add_page_thumb_{page_no}",
                                       use_container_width=True):
                        st.session_state.add_page = page_no
                        st.rerun(scope="fragment")
            with details_tab:
                selected_add_tag = next((item for item in on_page
                                         if str(item.get("tag_id")) == selected_add_id), None)
                if selected_add_tag:
                    st.caption(f"Tag Name: {label_of(selected_add_tag)}")
                    st.caption(f"Read From Sheet: {selected_add_tag.get('matched_text') or '—'}")
                    st.caption(f"Unit Number: {selected_add_tag.get('unit_no') or '—'}")
                    st.caption(f"Floor level: {selected_add_tag.get('floor_level') or '—'}")
                    st.caption(f"Source: {selected_add_tag.get('source') or '—'} · Page {pn}")
                else:
                    st.caption(f"Page {pn} · no tag selected")
        with workspace_main:
            if store == "tags":
                visibility = building_visibility_control("building_visibility_viewer")
                visible_records = visible_annotation_records(annotation_records, visibility, pn)
            add_markers = []
            for item in visible_records:
                view_item = to_view(ROT, item)
                anchor_record = next((record for record in tags
                                      if str(record.get("tag_id")) == str(
                                          item.get("original_tag_id") or item.get("tag_id"))), item)
                anchor_item = to_view(ROT, anchor_record)
                building = str(item.get("building") or "")
                image_sx, image_sy = raster_w / width, raster_h / height
                add_markers.append({
                    "id": str(item.get("annotation_id") or item["tag_id"]),
                    "original_tag_id": str(item.get("original_tag_id") or item["tag_id"]),
                    "building": building,
                    "generated": bool(item.get("generated")),
                    "x": (float(view_item["x"]) + float(view_item["w"]) / 2)
                         * raster_w / width
                         + float(item.get("display_offset_x") or 0) * raster_w / width,
                    "source_x": (float(anchor_item["x"]) + float(anchor_item["w"]) / 2)
                                * image_sx,
                    "source_y": (float(anchor_item["y"]) + float(anchor_item["h"]) / 2)
                                * image_sy,
                    "y": (float(view_item["y"]) + float(view_item["h"]) / 2)
                         * raster_h / height,
                    "anchor_x": (float(anchor_item["x"]) + float(anchor_item["w"]) / 2)
                                * image_sx,
                    "anchor_y": (float(anchor_item["y"]) + float(anchor_item["h"]) / 2)
                                * image_sy,
                    "anchor_bounds": [float(anchor_item["x"]) * image_sx,
                                      float(anchor_item["y"]) * image_sy,
                                      (float(anchor_item["x"]) + float(anchor_item["w"])) * image_sx,
                                      (float(anchor_item["y"]) + float(anchor_item["h"])) * image_sy],
                    "position_manual": (item.get("adjusted_x") is not None
                                        and item.get("adjusted_y") is not None),
                    "name": label_of(item),
                    "display_name": (f"{label_of(item)} — {building}" if building
                                     else label_of(item)),
                    "color": (item.get("building_color") or
                              ("#168a65" if item.get("source") == "correspondence_copy"
                               else None)),
                })
            selected_view_id = next((str(item["id"]) for item in add_markers
                                     if str(item["original_tag_id"]) == selected_add_id
                                     and (visibility == ALL_BUILDINGS
                                          and not item["generated"]
                                          or item["building"].casefold()
                                          == visibility.casefold())), selected_add_id)
            result = page_viewer(
                image=image_url, width=raster_w, height=raster_h,
                markers=add_markers,
                selected=selected_view_id,
                interactive_actions=True,
                page_number=pn, page_count=page_count, navigation_id="add",
                viewer_id="section4-add",
                auto_place_labels=(store == "tags"),
                text_obstacles=text_obstacles,
                key="page_viewer_add", default=None)
            render_viewer_table_splitter("section4-add")
        if result and result.get("type") == "page_nav":
            event_id = result.get("event_id")
            if event_id and event_id != st.session_state.get("seen_page_nav_add"):
                st.session_state.seen_page_nav_add = event_id
                st.session_state.add_page = max(1, min(page_count, int(result.get("page", pn))))
                st.rerun(scope="fragment")
        if result and result.get("type") in {"select", "move", "delete", "rename"}:
            event_id = str(result.get("event_id") or "")
            if event_id and event_id != st.session_state.get("seen_add_marker_event"):
                st.session_state.seen_add_marker_event = event_id
                marker_id = original_tag_id(str(result.get("id") or ""), annotation_records)
                st.session_state[f"selected_markup_{store}"] = marker_id
                marker = next((item for item in tags
                               if str(item.get("tag_id")) == marker_id), None)
                if marker and result.get("type") == "select":
                    st.rerun(scope="fragment")
                if marker and result.get("type") == "move":
                    center_x, center_y = from_view(
                        ROT, marker["page"], float(result["x"]) * width / raster_w,
                        float(result["y"]) * height / raster_h)
                    record_markup_move(store, marker, center_x, center_y)
                    st.rerun(scope="fragment")
                if marker and result.get("type") == "delete":
                    delete_active_record(store, "units" if store == "units" else "floor", marker_id)
                    st.rerun()
                if marker and result.get("type") == "rename":
                    rename_active_record(store, marker_id, str(result.get("name") or ""))
                    st.rerun()
        placed = fresh_click(f"page_viewer_add_{pn}",
                             result if not result or not result.get("type") else None)

        if placed:
            # The click is on the rendered page; store it where the tags live.
            px, py = from_view(ROT, pn, placed[0] * width / raster_w,
                               placed[1] * height / raster_h)
            st.session_state.pending = {"page": pn, "x": px, "y": py}
            st.rerun(scope="fragment")

        pending = st.session_state.get("pending")
        if pending and pending["page"] == pn:
            with workspace_main:
                with st.form("place", clear_on_submit=True, border=False):
                    label_col, add_col, cancel_col = st.columns([2, 1, 1])
                    name = label_col.text_input(
                        f"Name the tag at x={pending['x']:.0f}, y={pending['y']:.0f}",
                        placeholder="MA1.2")
                    add_col.markdown("<br>", unsafe_allow_html=True)
                    cancel_col.markdown("<br>", unsafe_allow_html=True)
                    add = add_col.form_submit_button("Add  (Enter)", type="primary",
                                                     use_container_width=True)
                    cancel = cancel_col.form_submit_button("Cancel", use_container_width=True)
            if add and name.strip():
                floor = next((t.get("floor_level") for t in on_page), "")
                st.session_state[store] = tags + [
                    new_tag(pn, pending["x"], pending["y"], name.strip(), floor)]
                st.session_state.pending = None
                st.rerun()
            if cancel:
                st.session_state.pending = None
                st.rerun(scope="fragment")

        with workspace_main:
            st.markdown("**Tag Table**")
            table_result = tag_table(
                rows=[{"id": str(item["tag_id"]), "name": label_of(item),
                       "page": int(item["page"]),
                       "unit_no": str(item.get("unit_no") or ""),
                       "floor_level": str(item.get("floor_level") or ""),
                       "source": str(item.get("source") or ""),
                       "origin": ("Copied" if item.get("source") == "correspondence_copy"
                                  else "")} for item in on_page],
                selected=selected_add_id,
                instance=f"add-{store}", key=f"add_tag_table_{store}", default=None)
        handle_tag_table_event(store, table_result)

    # The review canvas is the shared viewer once tags exist. Keep the legacy full-page
    # placement canvas only for the empty-state workflow, where there is no review canvas.
    if not reindex("tags"):
        viewer()

    # ----------------------------------------------------------------- 4. optional floor correspondence
    with st.expander("Similar Floor Matching & Tag Copy", expanded=False):
        st.caption("Optional, assisted workflow. Apartment outlines are selected manually; the app "
                   "does not infer apartment boundaries. Drawing alignment requires three or more "
                   "matching source/target anchors. Geometry suggestions are review aids, never proof "
                   "of apartment identity.")
        correspondence_tags = reindex("tags")
        source_pages = sorted({int(item["page"]) for item in correspondence_tags
                               if int(item.get("page", 0)) in chosen})
        if len(chosen) < 2 or not source_pages:
            st.info("Select at least two Floor Plan pages and complete Floor Plan detection or "
                    "manual tagging on a source page to begin.")
        else:
            source_page = st.selectbox("Source floor page", source_pages,
                                       format_func=page_label, key="correspondence_source_page")
            target_candidates = [page for page in chosen if page != source_page]
            empty_targets = [page for page in target_candidates
                             if not any(int(item.get("page", 0)) == page
                                        for item in correspondence_tags)]
            default_target = empty_targets or target_candidates
            current_target = st.session_state.get("correspondence_target_page")
            if current_target not in target_candidates:
                st.session_state.correspondence_target_page = default_target[0]
            target_page = st.selectbox("Target floor page", target_candidates,
                                       format_func=page_label,
                                       key="correspondence_target_page")
            target_tag_count = sum(int(item.get("page", 0)) == target_page
                                   for item in correspondence_tags)
            if target_tag_count:
                st.warning(f"The selected target page already has {target_tag_count} Floor Plan "
                           "record(s). Review for duplicates before applying copied tags.")

            pair_key = f"{file_hash}:{source_page}:{target_page}"
            all_pairs = st.session_state.setdefault("floor_correspondence_pairs", {})
            pair = all_pairs.setdefault(pair_key, {
                "source_regions": [], "target_regions": [], "anchors": [],
                "pending_anchor": None, "mappings": [], "applied_tag_ids": [],
                "seen_event_id": None,
            })
            source_page_tags = [item for item in correspondence_tags
                                if int(item.get("page", 0)) == source_page]
            tag_by_id = {str(item.get("tag_id")): item for item in source_page_tags}
            tag_ids = list(tag_by_id)
            available_source_ids = tag_ids
            source_tag_id = st.selectbox(
                "Source tag for the next outlined apartment", available_source_ids,
                format_func=lambda item_id: (
                    f"{label_of(tag_by_id[item_id])} · record {item_id[:8]}"
                    if item_id in tag_by_id else item_id),
                key=f"correspondence_source_tag_{pair_key}") if available_source_ids else None

            mode_labels = {
                "Review": "review", "Outline source apartment": "source-region",
                "Outline target apartment": "target-region",
                "Add source alignment anchor": "anchor-source",
                "Add matching target anchor": "anchor-target",
            }
            chosen_mode = st.radio("Drawing tool", list(mode_labels), horizontal=True,
                                   key=f"correspondence_tool_{pair_key}")
            st.caption("For alignment, add a source anchor then click the same drawing feature on the "
                       "target. Use at least three well-spaced points. For regions, click around one "
                       "apartment outline and press Enter or Finish region.")
            source_title = f"Source · {page_label(source_page)}"
            target_title = f"Target · {page_label(target_page)}"
            source_image, source_w, source_h = full_page(file_hash, pdf, source_page)
            target_image, target_w, target_h = full_page(file_hash, pdf, target_page)
            event = floor_correspondence_view(
                source_image=source_image, target_image=target_image,
                source_title=source_title, target_title=target_title,
                source_regions=pair["source_regions"], target_regions=pair["target_regions"],
                anchors=pair["anchors"], mode=mode_labels[chosen_mode],
                source_tag_id=source_tag_id,
                transform=pair.get("transform"),
                key=f"floor_correspondence_view_{pair_key}", default=None)
            event_id = str((event or {}).get("event_id") or "")
            if event and event_id and event_id != pair.get("seen_event_id"):
                pair["seen_event_id"] = event_id
                event_type = event.get("type")
                if event_type == "region":
                    side = event.get("side")
                    region = {"region_id": uuid.uuid4().hex,
                              "polygon": [[float(x), float(y)] for x, y in event.get("polygon", [])]}
                    if len(region["polygon"]) >= 3:
                        if side == "source" and source_tag_id:
                            if any(str(item.get("source_tag_id")) == str(source_tag_id)
                                   for item in pair["source_regions"]):
                                st.warning("That source tag already has an outlined region.")
                            else:
                                region["source_tag_id"] = str(source_tag_id)
                                pair["source_regions"].append(region)
                        elif side == "target":
                            pair["target_regions"].append(region)
                        pair["mappings"] = []
                elif event_type == "anchor_source":
                    pair["pending_anchor"] = [float(v) for v in event.get("point", [])]
                elif event_type == "anchor_target":
                    if pair.get("pending_anchor") and len(event.get("point", [])) == 2:
                        pair["anchors"].append({"source": pair.pop("pending_anchor"),
                                                 "target": [float(v) for v in event["point"]]})
                        pair.pop("pending_anchor", None)
                        pair.pop("transform", None)
                        pair["mappings"] = []
                    else:
                        st.warning("Add a source anchor before its matching target anchor.")
                st.rerun()

            source_region_controls, target_region_controls, anchor_controls = st.columns(3)
            if source_region_controls.button(
                    "Remove last source region", key=f"correspondence_pop_source_{pair_key}",
                    disabled=not pair["source_regions"]):
                pair["source_regions"].pop()
                pair["mappings"] = []
                st.rerun()
            if target_region_controls.button(
                    "Remove last target region", key=f"correspondence_pop_target_{pair_key}",
                    disabled=not pair["target_regions"]):
                pair["target_regions"].pop()
                pair["mappings"] = []
                st.rerun()
            if anchor_controls.button(
                    "Remove last anchor pair", key=f"correspondence_pop_anchor_{pair_key}",
                    disabled=not pair["anchors"]):
                pair["anchors"].pop()
                pair.pop("transform", None)
                pair["mappings"] = []
                st.rerun()

            if len(pair["anchors"]) >= 3:
                try:
                    pair["transform"] = affine_from_anchors(pair["anchors"])
                    error = registration_error(pair["anchors"], pair["transform"])
                    st.caption(f"Manual affine alignment fitted from {len(pair['anchors'])} anchor "
                               f"pair(s); mean anchor residual {error:.4f} of the normalized page "
                               "diagonal. Review the overlay before using suggestions.")
                    if error > 0.025:
                        st.warning("Alignment anchors disagree. Add or correct anchors before "
                                   "relying on geometry suggestions.")
                except ValueError as exc:
                    pair.pop("transform", None)
                    st.warning(str(exc))
            else:
                st.info(f"Alignment needs at least three non-collinear anchor pairs; currently "
                        f"{len(pair['anchors'])}.")

            if st.button("Calculate geometry suggestions", key=f"correspondence_calculate_{pair_key}",
                         disabled=(len(pair["anchors"]) < 3 or not pair["source_regions"]
                                   or not pair["target_regions"])):
                pair["mappings"] = propose_matches(
                    pair["source_regions"], pair["target_regions"], pair["transform"])
                st.rerun()

            if pair["source_regions"]:
                st.markdown("**Source apartment regions**")
                for number, region in enumerate(pair["source_regions"], 1):
                    source_record = tag_by_id.get(str(region.get("source_tag_id")), {})
                    st.caption(f"S{number} · {label_of(source_record) if source_record else 'Source tag unavailable'} "
                               f"· region {region['region_id'][:8]}")
            if pair["target_regions"]:
                st.markdown("**Target apartment regions**")
                st.caption(" · ".join(f"T{i} {region['region_id'][:8]}"
                                     for i, region in enumerate(pair["target_regions"], 1)))

            if pair["mappings"]:
                st.markdown("**Review proposed correspondences**")
                source_region_by_id = {str(item["region_id"]): item
                                       for item in pair["source_regions"]}
                target_region_by_id = {str(item["region_id"]): item
                                       for item in pair["target_regions"]}
                for mapping in pair["mappings"]:
                    source_region = source_region_by_id.get(mapping["source_region_id"], {})
                    source_record = tag_by_id.get(str(source_region.get("source_tag_id")), {})
                    title_col, target_col, approve_col, correct_col, reject_col = st.columns([1.4, 1.8, 0.8, 0.8, 0.8])
                    title_col.markdown(f"**{label_of(source_record) or 'Source'}** · "
                                       f"{mapping['status'].replace('_', ' ').title()}")
                    title_col.caption(f"Geometry similarity {mapping['score']:.2f} (heuristic)")
                    options = [""] + list(target_region_by_id)
                    selected_target = target_col.selectbox(
                        "Target region", options,
                        index=(options.index(mapping.get("target_region_id"))
                               if mapping.get("target_region_id") in options else 0),
                        format_func=lambda item_id: ("Select target" if not item_id else
                            f"T{list(target_region_by_id).index(item_id) + 1} · {item_id[:8]}"),
                        key=f"correspondence_target_choice_{pair_key}_{mapping['source_region_id']}")
                    evidence = "; ".join(mapping.get("evidence") or [])
                    title_col.caption(evidence)
                    if approve_col.button("Approve", key=f"correspondence_approve_{pair_key}_{mapping['source_region_id']}",
                                          disabled=not selected_target):
                        mapping.update(target_region_id=selected_target, status="approved")
                        st.rerun()
                    if correct_col.button("Correct", key=f"correspondence_correct_{pair_key}_{mapping['source_region_id']}",
                                          disabled=not selected_target):
                        mapping.update(target_region_id=selected_target,
                                       status="manually_corrected")
                        st.rerun()
                    if reject_col.button("Reject", key=f"correspondence_reject_{pair_key}_{mapping['source_region_id']}"):
                        mapping["status"] = "rejected"
                        st.rerun()

                approved = [item for item in pair["mappings"]
                            if item.get("status") in {"approved", "manually_corrected"}
                            and item.get("target_region_id")]
                approved_targets = [item["target_region_id"] for item in approved]
                duplicate_target_approval = len(approved_targets) != len(set(approved_targets))
                if duplicate_target_approval:
                    st.error("Two source regions are approved for the same target region. Correct "
                             "the mappings so each physical target occurrence is used once.")
                if st.button(f"Apply {len(approved)} approved tag(s)", type="primary",
                             key=f"correspondence_apply_{pair_key}",
                             disabled=not approved or duplicate_target_approval):
                    additions = []
                    for mapping in approved:
                        source_region = source_region_by_id[mapping["source_region_id"]]
                        source_record = tag_by_id[str(source_region["source_tag_id"])]
                        target_region = target_region_by_id[mapping["target_region_id"]]
                        already_copied = any(
                            int(item.get("page", 0)) == target_page
                            and str(item.get("correspondence_region_id", ""))
                            == str(target_region["region_id"])
                            for item in correspondence_tags)
                        if already_copied:
                            continue
                        copied = make_copied_tag(
                            source_record, target_region, target_page=target_page,
                            page_size=page_sizes[target_page],
                            correspondence_id=uuid.uuid4().hex, box_size=TAG_BOX)
                        # Region polygons follow the upright rendered page. Stored Floor Plan
                        # records use PDF page coordinates, which differ on rotated sheets.
                        view_center_x = copied["x"] + copied["w"] / 2
                        view_center_y = copied["y"] + copied["h"] / 2
                        pdf_center_x, pdf_center_y = from_view(
                            ROT, target_page, view_center_x, view_center_y)
                        copied.update(x=pdf_center_x - TAG_BOX / 2,
                                      y=pdf_center_y - TAG_BOX / 2)
                        additions.append(copied)
                    if additions:
                        st.session_state.tags = [*correspondence_tags, *additions]
                        pair["applied_tag_ids"].extend(item["tag_id"] for item in additions)
                        st.session_state.setdefault("floor_correspondence_undo", []).append(
                            {"pair_key": pair_key, "tag_ids": [item["tag_id"] for item in additions]})
                        st.session_state.tagged_pdf = None
                        st.session_state.tagged_pdf_path = None
                        st.session_state.record_revision = int(st.session_state.get("record_revision", 0)) + 1
                        st.success(f"Added {len(additions)} separate target record(s) with source "
                                   "tag and correspondence provenance.")
                        st.rerun()
                    else:
                        st.warning("No new records were applied. Those target regions already have "
                                   "correspondence copies.")

            undo_stack = st.session_state.setdefault("floor_correspondence_undo", [])
            if undo_stack:
                if st.button("Undo latest tag copy", key="undo_floor_correspondence"):
                    batch = undo_stack.pop()
                    ids = {str(item) for item in batch.get("tag_ids", [])}
                    st.session_state.tags = [item for item in reindex("tags")
                                            if str(item.get("tag_id")) not in ids]
                    st.session_state.deleted_records = [
                        item for item in st.session_state.get("deleted_records", [])
                        if str((item.get("tag") or {}).get("tag_id")) not in ids]
                    st.session_state.tagged_pdf = None
                    st.session_state.tagged_pdf_path = None
                    st.session_state.record_revision = int(st.session_state.get("record_revision", 0)) + 1
                    st.rerun()

if st.session_state.workspace_tabs == "Unit Plan":
    # ----------------------------------------------------------------- 5. unit labels
    st.subheader("5. Unit labels on the unit-plan sheets")
    st.caption("The name under each enlarged unit plan — “UNIT MI0.1”, “UNIT MI0.2” — found by the "
               "scale line printed beneath it. These get the same markup and their own Units tab.")

    suggested = unit_label_pages(file_hash, pdf)
    default = st.session_state.get("unit_pages") or sorted(suggested)
    label_pages = st.multiselect(
        "Unit-plan sheets", ALL, default=[p for p in default if p in ALL], format_func=page_label,
        help="Suggested: " + (", ".join(f"page {p} ({n} plans)" for p, n in sorted(suggested.items()))
                              or "none recognised"))

    if label_pages and st.button(f"Read unit labels from {len(label_pages)} page(s)"):
        found = []
        with fitz.open(stream=pdf, filetype="pdf") as doc:
            for pn in label_pages:
                found += detect_unit_labels(doc[pn - 1], pn)
        st.session_state.update(units=found, unit_pages=label_pages, units_cursor=0,
                                unit_plan_summary_rows=None,
                                tagged_pdf=None, tagged_pdf_path=None, match=None, match_warning=None)
        st.rerun()

    units = reindex("units")
    if units:
        st.success(f"**{len(units)} unit labels** across {len({u['page'] for u in units})} sheet(s).")

    # The Section 6 st.subheader("6. Unit Plan Summary") is rendered inside its matching tab below.
    units = reindex("units")
    unit_summary_rows = st.session_state.get("unit_plan_summary_rows")
    if unit_summary_rows is None:
        unit_summary_rows = build_summary(
            units, st.session_state.setdefault("unit_qty_corrections", {}), "unit")
    unit_summary = summary_pairs(unit_summary_rows, preserve_names=True)

    if units:
        st.caption("Same walkthrough as the floor-plan tags: Enter keeps the label and moves on, "
                   "the cross deletes a wrong one.")
        walkthrough(store="units", cursor_key="units_cursor", word="Unit label")
        with st.expander(f"All {len(units)} unit labels"):
            st.dataframe(pd.DataFrame(sorted(((label_of(u), u["page"]) for u in units),
                                             key=lambda row: natural_key(row[0])),
                                      columns=["Unit", "Page"]),
                         hide_index=True, use_container_width=True, height=240)
    elif st.session_state.get("units") is not None:
        st.warning("No unit labels were found on those sheets.")

    # ----------------------------------------------------------------- 7. match
    st.subheader("7. Put each floor tag under its unit plan")

    tags = st.session_state.tags
    units = st.session_state.get("units") or []
    summary = floor_summary
    merge_table: list[dict] | None = None

    if not units:
        st.info("Read the unit labels in step 4 to group the counted floor tags under them.")
    else:
        st.caption("Exact name matches are assigned automatically. Use Edit in a merged Unit Plan "
                   "cell to assign or change individual floor tags; manually assigned tags show red.")
        if st.session_state.get("match_warning"):
            st.warning(st.session_state.match_warning)
        unit_cards, pool = parents(summary, [label_of(u) for u in units])
        state = st.session_state.get("match") or {
            "assigned": {u["unit"]: [k["tag"] for k in u["kids"]] for u in unit_cards},
            "manual": [], "unassigned": [p["tag"] for p in pool]}
        active_plans = {normalise(u["unit"]) for u in unit_cards}
        active_assignments = {plan: values for plan, values in state.get("assigned", {}).items()
                              if normalise(plan) in active_plans}
        merge_table = merged_rows(summary, active_assignments, state.get("manual", []))

        # Each visible label row gets a stable identity for deleting one underlying
        # occurrence. Duplicate labels remain assigned together while their count falls.
        for row in merge_table:
            if not row.get("tag"):
                continue
            matching_tag = next((tag for tag in tags
                                 if label_of(tag) == row["tag"] and tag.get("tag_id")), None)
            row["delete_id"] = str(matching_tag["tag_id"]) if matching_tag else ""

        total = matching_totals(merge_table)
        answer = matcher(rows=merge_table,
                         plans=sorted({u["unit"] for u in unit_cards}, key=str.upper),
                         unassigned_label=UNASSIGNED, grand_total=total,
                         key="matcher", default=None)
        if answer is not None:
            if answer.get("action") == "delete_floor_tag":
                event_id = str(answer.get("event_id") or "")
                tag_id = str(answer.get("tag_id") or "")
                target = next((tag for tag in tags
                               if str(tag.get("tag_id", "")) == tag_id), None)
                if target is not None and event_id and event_id != st.session_state.get(
                        "seen_match_delete_event"):
                    st.session_state.seen_match_delete_event = event_id
                    delete_active_record("tags", "floor", tag_id)
                    st.rerun()
                # Component values persist across Streamlit reruns; never interpret a
                # consumed delete event as a fresh assignment update.
                answer = None
            if answer is None:
                pass
            else:
                st.session_state.match = answer
                state = answer
                active_assignments = {
                    plan: values for plan, values in state.get("assigned", {}).items()
                    if normalise(plan) in active_plans}
                merge_table = merged_rows(summary, active_assignments,
                                          state.get("manual", []))
                total = matching_totals(merge_table)

        unplaced = sum(dict(summary).get(t, 0) for t in state.get("unassigned", []))
        st.caption(f"**{sum(q for _, q in summary) - unplaced} of {sum(q for _, q in summary)}** "
                   f"units placed under a plan · "
                   f"**{sum(1 for r in merge_table if r['manual'])}** floor tags placed by hand"
                   + (f" · **{unplaced} units still unplaced**" if unplaced else ""))

if st.session_state.workspace_tabs == "Takeoff & Export":
    # ----------------------------------------------------------------- 8. export
    st.subheader("8. Export")
    left, right = st.columns([2, 1])
    with left:
        st.dataframe(pd.DataFrame(summary, columns=["Label", "Qty"]),
                     hide_index=True, use_container_width=True, height=320)
        st.caption(f"**{len(tags)} units**, {len(summary)} distinct labels."
                   + (f" Plus **{len(units)} unit labels** on the unit-plan sheets." if units else ""))
    with right:
        stem = Path(uploaded.name).stem
        sheet_numbers = {pn: (info.get("sheet") or "") for pn, info in sheets.items()}
        st.download_button("Download Excel",
                            build_xlsx(tags, units, merge_table, sheet_numbers,
                                       floor_summary=floor_summary,
                                       unit_summary=unit_summary), type="primary",
                           file_name=f"{stem}_UNIT_MATRIX.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if st.button("Build tagged PDF"):
            with st.spinner("Adding PDF review markups…"):
                floor_annotations = build_annotation_records(
                    tags, st.session_state.get("shared_buildings", {}))
                st.session_state.tagged_pdf = build_pdf(
                    pdf, tags, units, floor_annotations=floor_annotations)
                st.session_state.tagged_pdf_path = str(save_tagged_pdf(st.session_state.tagged_pdf))
        if st.session_state.get("tagged_pdf"):
            open_col, download_col = st.columns([1, 1])
            if open_col.button("Open Tagged PDF in Bluebeam", use_container_width=True):
                try:
                    if not st.session_state.get("tagged_pdf_path"):
                        st.session_state.tagged_pdf_path = str(
                            save_tagged_pdf(st.session_state.tagged_pdf))
                    opened = open_tagged_pdf_in_bluebeam(st.session_state.tagged_pdf_path)
                    if opened:
                        st.success("Opened the generated Tagged PDF in Bluebeam Revu.")
                    else:
                        st.info("Bluebeam Revu was not found. Download the Tagged PDF to open it manually.")
                except (OSError, RuntimeError, ValueError) as exc:
                    st.error(f"Could not open the Tagged PDF in Bluebeam Revu: {exc}")
            download_col.download_button("Download tagged PDF", st.session_state.tagged_pdf,
                                         file_name=f"{stem}_tagged.pdf", mime="application/pdf",
                                         use_container_width=True)
            if sys.platform != "win32":
                st.caption("Direct opening is available only when Unit Matrix runs locally on Windows.")
        st.caption("Solid orange squares mark Floor Unit locations, with each preserved unit name "
                   "shown beside its marker in review and above it in the PDF. These are standard "
                   "editable PDF annotations; a native "
                   "Bluebeam Count measurement is not generated.")
