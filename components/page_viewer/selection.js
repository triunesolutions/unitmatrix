"use strict";
(() => {
  const reviewTools = document.getElementById("review-tools");
  const view = document.getElementById("view");
  const svg = document.getElementById("svg");
  if (!reviewTools || !view || !svg) return;

  const style = document.createElement("style");
  style.textContent = `
    .selection-tools{display:none;align-items:center;gap:5px;flex-wrap:wrap}
    .selection-tools.active{display:flex}
    .selection-tools .selection-count{font-weight:600;color:#17466d;padding:0 4px}
    .selection-tools .active-tool{border-color:#245b87;background:#eaf2f8;color:#17466d}
    .selection-rect{position:absolute;z-index:3;border:1px solid #1673b1;
      background:#1686d322;pointer-events:none;display:none}
    .marker-group.multi-selected .marker{fill:#1686d3!important;stroke:#073e63;stroke-width:3}
    .marker-group.multi-selected .label-backing{stroke:#1673b1;stroke-width:1.5}
  `;
  document.head.appendChild(style);

  const tools = document.createElement("div");
  tools.className = "selection-tools";
  tools.innerHTML = `<button type="button" data-action="box">Box Select</button>
    <button type="button" data-action="all">Select All Visible</button>
    <button type="button" data-action="clear">Clear Selection</button>
    <span class="selection-count" aria-live="polite">0 selected</span>
    <button type="button" data-action="delete">Delete Selected</button>`;
  reviewTools.after(tools);
  const boxButton = tools.querySelector('[data-action="box"]');
  const allButton = tools.querySelector('[data-action="all"]');
  const deleteButton = tools.querySelector('[data-action="delete"]');
  const countLabel = tools.querySelector(".selection-count");
  const rectangle = document.createElement("div");
  rectangle.className = "selection-rect";
  view.appendChild(rectangle);

  let boxSelectMode = false;
  let selectionDrag = null;
  let previousPage = null;
  let selectionSequence = 0;
  const unique = values => [...new Set((values || []).map(String).filter(Boolean))];
  const recordId = marker => String(marker.record_id || marker.id || "");
  const emitSelection = ids => {
    const selected = unique(ids);
    args.selected_ids = selected;
    emit({type: "selection_change", ids: selected,
      event_id: `${Date.now()}-${++selectionSequence}`});
    refresh();
  };
  const currentIds = () => unique(args.selected_ids || []);
  const refresh = () => {
    const active = !!(args.review && args.selection_enabled);
    tools.classList.toggle("active", active);
    tools.hidden = !active;
    const label = args.selection_label || "Tags";
    allButton.textContent = `Select All Visible ${label}`;
    countLabel.textContent = `${currentIds().length} selected`;
    deleteButton.disabled = currentIds().length === 0;
    boxButton.classList.toggle("active-tool", boxSelectMode);
    rectangle.style.display = selectionDrag ? "block" : "none";
    for (const group of svg.querySelectorAll("g.marker-group")) {
      const marker = (args.markers || []).find(item => String(item.id) === group.dataset.id);
      const selected = !!marker && currentIds().includes(recordId(marker));
      group.classList.toggle("selected", selected);
      group.classList.toggle("multi-selected", selected);
    }
  };

  const originalRender = render;
  render = function (nextArgs) {
    const oldPage = previousPage;
    originalRender(nextArgs);
    previousPage = Number(nextArgs.page_number) || 1;
    if (oldPage !== null && oldPage !== previousPage) {
      boxSelectMode = false;
      selectionDrag = null;
      if ((nextArgs.selected_ids || []).length) {
        nextArgs.selected_ids = [];
        emitSelection([]);
      }
    }
    if (!nextArgs.review || !nextArgs.selection_enabled) {
      boxSelectMode = false;
      selectionDrag = null;
    }
    refresh();
  };

  tools.addEventListener("click", event => {
    const action = event.target.closest("button")?.dataset.action;
    if (!action) return;
    if (action === "box") {
      boxSelectMode = !boxSelectMode;
      view.focus();
      refresh();
    } else if (action === "all") {
      emitSelection((args.markers || []).map(recordId));
    } else if (action === "clear") {
      boxSelectMode = false;
      emitSelection([]);
    } else if (action === "delete") {
      const ids = currentIds();
      if (!ids.length) return;
      if (window.confirm(`Delete ${ids.length} selected ${args.selection_label || "tags"}?`)) {
        emit({type: "delete_selected", ids,
          event_id: `${Date.now()}-${++selectionSequence}`});
      }
    }
  });

  const localPoint = event => {
    const bounds = view.getBoundingClientRect();
    return [event.clientX - bounds.left, event.clientY - bounds.top];
  };
  const markerAt = target => {
    const group = target.closest?.("g.marker-group");
    return group && (args.markers || []).find(item => String(item.id) === group.dataset.id);
  };

  view.addEventListener("pointerdown", event => {
    if (!args.review || !args.selection_enabled || event.button !== 0) return;
    const marker = markerAt(event.target);
    if (marker && (event.ctrlKey || event.metaKey)) {
      const id = recordId(marker), selected = currentIds();
      emitSelection(selected.includes(id)
        ? selected.filter(value => value !== id) : [...selected, id]);
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    if (!boxSelectMode) return;
    const [x, y] = localPoint(event);
    selectionDrag = {x, y, currentX: x, currentY: y, additive: event.ctrlKey || event.metaKey};
    view.setPointerCapture(event.pointerId);
    rectangle.style.left = `${x}px`;
    rectangle.style.top = `${y}px`;
    rectangle.style.width = "0px";
    rectangle.style.height = "0px";
    refresh();
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);

  view.addEventListener("pointermove", event => {
    if (!selectionDrag) return;
    const [x, y] = localPoint(event);
    selectionDrag.currentX = x;
    selectionDrag.currentY = y;
    rectangle.style.left = `${Math.min(x, selectionDrag.x)}px`;
    rectangle.style.top = `${Math.min(y, selectionDrag.y)}px`;
    rectangle.style.width = `${Math.abs(x - selectionDrag.x)}px`;
    rectangle.style.height = `${Math.abs(y - selectionDrag.y)}px`;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);

  view.addEventListener("pointerup", event => {
    if (!selectionDrag) return;
    const selection = selectionDrag;
    selectionDrag = null;
    // Box selection is a one-shot gesture. Leaving this mode armed consumed every
    // later pointer event, which made the drawing appear unable to pan.
    boxSelectMode = false;
    rectangle.style.display = "none";
    const [x0, y0] = [(selection.x - ox) / scale, (selection.y - oy) / scale];
    const [x1, y1] = [(selection.currentX - ox) / scale,
      (selection.currentY - oy) / scale];
    const left = Math.min(x0, x1), right = Math.max(x0, x1);
    const top = Math.min(y0, y1), bottom = Math.max(y0, y1);
    const inside = (args.markers || []).filter(marker =>
      Number(marker.x) >= left && Number(marker.x) <= right
      && Number(marker.y) >= top && Number(marker.y) <= bottom).map(recordId);
    const ids = selection.additive ? [...currentIds(), ...inside] : inside;
    emitSelection(ids);
    refresh();
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);

  view.addEventListener("pointercancel", () => {
    if (!selectionDrag) return;
    selectionDrag = null;
    boxSelectMode = false;
    rectangle.style.display = "none";
    refresh();
  }, true);

  window.addEventListener("keydown", event => {
    if (event.key !== "Escape" || keyboardTargetIsInput(event.target)) return;
    if (!boxSelectMode && !currentIds().length) return;
    boxSelectMode = false;
    selectionDrag = null;
    emitSelection([]);
    refresh();
    event.preventDefault();
  });

  refresh();
})();
