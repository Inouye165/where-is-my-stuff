/**
 * Guided Storage Unit Mobile & Tablet Setup Flow (/setup.html?token=...)
 * Features:
 *  - Step 1: Take exterior photo of the storage unit & name/type it
 *  - Step 2: Describe diagram (5x1, 4x3, 3,2,2,2, etc.), adjust individual rows & slots with live visual grid
 *  - Step 3: Fill drawers top-to-bottom, left-to-right with continuous multi-photo camera & background uploads
 *  - Step 4: Handoff to desktop for AI scan & item review
 */
import { escapeHtml, pluralize, sanitizePhotoUrl } from './dom.js';
import { compressImageFile } from './photo-compress.js';

const UNIT_PRESETS = [
  { kind: 'dresser', label: 'Dresser', defaultLabel: 'Drawer', defaultType: 'drawer', defaultRows: [1, 1, 1, 1, 1] },
  { kind: 'desk', label: 'Desk', defaultLabel: 'Drawer', defaultType: 'drawer', defaultRows: [3, 2, 2] },
  { kind: 'cabinet', label: 'Cabinet', defaultLabel: 'Drawer', defaultType: 'drawer', defaultRows: [1, 1, 1, 1, 1] },
  { kind: 'organizer', label: 'Organizer', defaultLabel: 'Bin', defaultType: 'bin', defaultRows: [4, 4, 4] },
  { kind: 'box', label: 'Box / Tote', defaultLabel: 'Box', defaultType: 'box', defaultRows: [] },
  { kind: 'closet', label: 'Closet', defaultLabel: 'Section', defaultType: 'shelf', defaultRows: [1, 1, 1, 1] },
  { kind: 'shelving', label: 'Shelving', defaultLabel: 'Shelf', defaultType: 'shelf', defaultRows: [1, 1, 1, 1] },
];

const DIAGRAM_QUICK_PRESETS = [
  { label: '5×1', rows: [1, 1, 1, 1, 1] },
  { label: '4×3', rows: [3, 3, 3, 3] },
  { label: '3×2', rows: [2, 2, 2] },
  { label: '4×4', rows: [4, 4, 4, 4] },
  { label: '3, 2, 2, 2', rows: [3, 2, 2, 2] },
  { label: '3 + 4×4', rows: [3, 4, 4, 4, 4] },
  { label: 'Box (0)', rows: [] },
];

const COMPARTMENT_LABELS = [
  { label: 'Drawer', type: 'drawer' },
  { label: 'Shelf', type: 'shelf' },
  { label: 'Section', type: 'compartment' },
  { label: 'Cubby', type: 'cubby' },
  { label: 'Bin', type: 'bin' },
];

const params = new URLSearchParams(window.location.search);
const token = params.get('token') || '';
const returnMode = params.get('return') || '';

const canUseLiveCamera = Boolean(
  typeof navigator !== 'undefined'
  && navigator.mediaDevices
  && typeof navigator.mediaDevices.getUserMedia === 'function'
);

let localUploadSeq = 1;
let diagramSlotSeq = 1;

function nextDiagramSlotKey() {
  return `slot_${diagramSlotSeq++}`;
}

function makeSlotSpec(locationType = 'drawer', name = '', empty = false) {
  return {
    key: nextDiagramSlotKey(),
    name,
    location_type: locationType,
    empty,
  };
}

function buildRowsFromCounts(rowCounts, locationType = 'drawer') {
  return rowCounts.map((count) => {
    const safeCount = Math.max(1, Math.min(8, Number(count) || 1));
    return {
      cols: safeCount,
      slots: Array.from({ length: safeCount }, () => makeSlotSpec(locationType, '', false)),
    };
  });
}

function gcd(a, b) {
  let x = Math.abs(a);
  let y = Math.abs(b);
  while (y) {
    const t = y;
    y = x % y;
    x = t;
  }
  return x || 1;
}

function lcm(a, b) {
  return Math.round((a * b) / gcd(a, b));
}

function computeDiagramLayout(rowSpecs, defaultLabel = 'Drawer', defaultType = 'drawer') {
  if (!Array.isArray(rowSpecs) || rowSpecs.length === 0) {
    return {
      gridRows: 0,
      gridCols: 0,
      lcmOverflow: false,
      visualSlots: [],
      apiSlots: [],
      activeCount: 0,
    };
  }
  let gridCols = 1;
  for (const row of rowSpecs) {
    gridCols = lcm(gridCols, Math.max(1, Number(row.cols) || 1));
  }
  const lcmOverflow = gridCols > 26;
  const visualSlots = [];
  const apiSlots = [];
  let activeOrder = 0;

  rowSpecs.forEach((row, rIdx) => {
    const r = rIdx + 1;
    const rowCols = Math.max(1, Number(row.cols) || 1);
    const colSpan = lcmOverflow ? 1 : Math.max(1, Math.round(gridCols / rowCols));
    row.slots.forEach((slot, cIdx) => {
      const gridCol = (lcmOverflow ? cIdx + 1 : cIdx * colSpan + 1);
      const isEmpty = Boolean(slot.empty);
      const orderNum = isEmpty ? null : ++activeOrder;
      const displayName = isEmpty
        ? 'Empty'
        : ((slot.name || '').trim() || `${defaultLabel} ${orderNum}`);
      const slotType = slot.location_type || defaultType || 'drawer';
      const entry = {
        key: slot.key,
        rowIdx: rIdx,
        colIdx: cIdx,
        grid_row: r,
        grid_col: gridCol,
        grid_row_span: 1,
        grid_col_span: colSpan,
        name: slot.name || '',
        displayName,
        location_type: slotType,
        empty: isEmpty,
        orderNum,
      };
      visualSlots.push(entry);
      if (!isEmpty) {
        apiSlots.push({
          name: displayName,
          location_type: slotType,
          grid_row: r,
          grid_col: gridCol,
          grid_row_span: 1,
          grid_col_span: colSpan,
        });
      }
    });
  });

  return {
    gridRows: rowSpecs.length,
    gridCols,
    lcmOverflow,
    visualSlots,
    apiSlots,
    activeCount: activeOrder,
  };
}

function parseDiagramDescription(raw) {
  const text = String(raw || '').trim();
  if (!text) return null;
  if (/^(0|box|none|empty)$/i.test(text)) return [];
  const gridMatch = text.match(/^(\d{1,2})\s*[x×*]\s*(\d{1,2})$/i);
  if (gridMatch) {
    const rows = Math.max(1, Math.min(12, Number(gridMatch[1])));
    const cols = Math.max(1, Math.min(8, Number(gridMatch[2])));
    return Array.from({ length: rows }, () => cols);
  }
  const parts = text.split(/[\s,;+/]+/).filter(Boolean);
  if (parts.length > 0 && parts.every((p) => /^\d{1,2}$/.test(p))) {
    return parts.slice(0, 12).map((p) => Math.max(1, Math.min(8, Number(p))));
  }
  return null;
}

const setupState = {
  step: 1, // 1 = Unit & Outside Photo, 2 = Diagram Builder, 3 = Drawer Photos, 4 = Done
  session: null,
  unitKind: 'dresser',
  unitName: '',
  unitLabel: '',
  unitDesc: '',
  compartmentLabel: 'Drawer',
  compartmentType: 'drawer',
  diagramRowSpecs: buildRowsFromCounts([1, 1, 1, 1, 1], 'drawer'),
  diagramDescribeText: '5x1',
  selectedSlotKey: null,
  userEditedLayout: false,
  pendingExteriorFile: null,
  pendingExteriorPreview: '',
  existingContainerMode: false,
  labeledOnly: false,
  jumpPickerOpen: false,
  currentDrawerIdx: 0,
  renamingDrawer: false,
  uploadingExterior: false,
  creatingUnit: false,
  errorMessage: '',

  // Non-blocking per-drawer transfer queue: Array<{ localId, drawerId, previewUrl, status: 'uploading'|'error', error? }>
  pendingUploads: [],
  // Per-drawer recent capture stack for instant Retake: Record<drawerId, Array<{ localId, serverPhotoId: number|null, previewUrl, deleted: boolean }>>
  shotStacks: {},
  // Live continuous camera overlay state
  liveCameraOpen: false,
  liveCameraStarting: false,
  liveStream: null,
  lastSnapPreview: '',
};

let toastTimer = null;

function showSetupToast(msg, isError = false) {
  const el = document.getElementById('setup-toast');
  if (!el) return;
  el.textContent = msg;
  el.className = `setup-toast is-open${isError ? ' is-error' : ''}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.classList.remove('is-open');
  }, 2400);
}

async function fetchWithTimeout(url, options = {}, timeoutMs = 15000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function apiJson(url, options = {}, timeoutMs = 0) {
  const isUpload = options && options.body && typeof FormData !== 'undefined' && options.body instanceof FormData;
  const effectiveTimeout = timeoutMs > 0 ? timeoutMs : (isUpload ? 45000 : 15000);
  const res = await fetchWithTimeout(url, options, effectiveTimeout);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(body.detail || body.message || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return body;
}

function isCustomDrawerName(drawer) {
  const name = String(drawer?.name || '').trim();
  if (!name) return false;
  if (/^(drawer|bin|shelf|compartment|cubby|slot)\s+\d+$/i.test(name)) return false;
  if (/^[A-Z]{1,2}\d+(?:[\u2013\u2014-][A-Z]{1,2}\d+)?$/i.test(name)) return false;
  return true;
}

function getCaptureTargets() {
  const drawers = setupState.session?.drawers || [];
  if (drawers.length > 0) {
    if (setupState.labeledOnly) {
      const labeled = drawers.filter(isCustomDrawerName);
      if (labeled.length > 0) return labeled;
    }
    return drawers;
  }
  const unit = setupState.session?.unit;
  if (!unit) return [];
  const photos = Array.isArray(unit.photos) ? unit.photos : [];
  return [{
    id: unit.id,
    name: unit.name || setupState.session?.unit_name || 'Box',
    location_type: unit.location_type || 'box',
    photo_count: photos.length,
    photos,
    isSingleContainer: true,
  }];
}

function getPendingForDrawer(drawerId) {
  return setupState.pendingUploads.filter((u) => Number(u.drawerId) === Number(drawerId));
}

function getActiveUploadingCount(drawerId = null) {
  return setupState.pendingUploads.filter(
    (u) => u.status === 'uploading' && (drawerId === null || Number(u.drawerId) === Number(drawerId))
  ).length;
}

function getDrawerShotStack(drawerId) {
  const key = String(Number(drawerId));
  if (!setupState.shotStacks[key]) {
    setupState.shotStacks[key] = [];
  }
  return setupState.shotStacks[key];
}

function getDrawerTotalPhotoCount(drawer) {
  if (!drawer) return 0;
  const saved = Number(drawer.photo_count) || 0;
  const uploading = getActiveUploadingCount(drawer.id);
  return saved + uploading;
}

function getLatestPreviewForDrawer(drawer) {
  if (!drawer) return '';
  const stack = getDrawerShotStack(drawer.id);
  for (let i = stack.length - 1; i >= 0; i--) {
    if (!stack[i].deleted && stack[i].previewUrl) {
      return stack[i].previewUrl;
    }
  }
  const photos = Array.isArray(drawer.photos) ? drawer.photos : [];
  if (photos.length > 0) {
    const last = photos[photos.length - 1];
    return sanitizePhotoUrl(last.thumbnail_path || last.photo_path || '');
  }
  return '';
}

function getDrawerDisplayLabel(drawer) {
  if (!drawer) return 'Drawer';
  const name = String(drawer.name || 'Drawer').trim();
  const coord = String(drawer.coord || '').trim();
  if (coord && !name.toLowerCase().includes(coord.toLowerCase())) {
    return `${coord} — ${name}`;
  }
  return name || coord || 'Drawer';
}

function syncHeaderAndStepper() {
  const roomPill = document.getElementById('setup-room-pill');
  const finishEarlyBtn = document.getElementById('setup-finish-early-btn');
  const roomName = setupState.session?.room_name;
  if (roomPill) {
    if (roomName) {
      roomPill.textContent = roomName;
      roomPill.hidden = false;
    } else {
      roomPill.hidden = true;
    }
  }
  if (finishEarlyBtn) {
    finishEarlyBtn.hidden = setupState.step !== 3 || !setupState.session?.unit_id;
  }

  const stepper = document.getElementById('setup-stepper');
  if (!stepper) return;
  stepper.hidden = Boolean(setupState.existingContainerMode);
  if (stepper.hidden) return;
  const items = stepper.querySelectorAll('.setup-step-item');
  const lines = stepper.querySelectorAll('.setup-step-line');
  items.forEach((item) => {
    const s = Number(item.dataset.step);
    item.classList.toggle('is-active', s === setupState.step);
    item.classList.toggle('is-done', s < setupState.step);
  });
  lines.forEach((line, idx) => {
    line.classList.toggle('is-done', idx + 1 < setupState.step);
  });
}

function setFooterHtml(html) {
  const footer = document.getElementById('setup-footer');
  if (!footer) return;
  if (!html) {
    footer.hidden = true;
    footer.innerHTML = '';
  } else {
    footer.hidden = false;
    footer.innerHTML = `<div class="setup-footer-inner">${html}</div>`;
  }
}

function renderVisualDiagramGrid(layout, selectedKey = null) {
  if (!setupState.diagramRowSpecs.length || layout.gridRows === 0) {
    return `
      <div class="setup-diagram-frame">
        <div class="setup-preview-slot is-empty-unit">
          Single Box / Container — 0 compartments. Snap contents photos directly in the next step.
        </div>
      </div>
    `;
  }

  return `
    <div class="setup-diagram-frame">
      ${layout.lcmOverflow ? `
        <div class="setup-diagram-warning">
          This mix of row widths needs more than 26 grid columns to align evenly. Try combinations like 1, 2, 3, 4, or 6 per row.
        </div>
      ` : ''}
      <div
        class="setup-diagram-grid setup-diagram-grid-interactive"
        style="grid-template-columns: repeat(${Math.max(1, layout.lcmOverflow ? 6 : layout.gridCols)}, minmax(0, 1fr));"
      >
        ${layout.visualSlots.map((slot) => {
          const isSelected = slot.key === selectedKey;
          const styleAttr = layout.lcmOverflow
            ? ''
            : `grid-row: ${slot.grid_row}; grid-column: ${slot.grid_col} / span ${slot.grid_col_span};`;
          return `
            <button
              type="button"
              class="setup-preview-slot setup-preview-slot-btn ${isSelected ? 'is-selected' : ''} ${slot.empty ? 'is-empty-slot' : ''}"
              style="${styleAttr}"
              data-select-slot-key="${escapeHtml(slot.key)}"
              aria-pressed="${isSelected ? 'true' : 'false'}"
            >
              ${slot.empty
                ? `<span class="setup-slot-empty-tag">Empty</span>`
                : `<span class="setup-slot-order">#${slot.orderNum}</span><span class="setup-slot-name">${escapeHtml(slot.displayName)}</span>`
              }
            </button>
          `;
        }).join('')}
      </div>
      <div class="setup-diagram-caption">
        ${pluralize(layout.activeCount, setupState.compartmentLabel)} across ${pluralize(layout.gridRows, 'row')} · Tap any slot to customize
      </div>
    </div>
  `;
}

function renderStep1UnitAndPhoto() {
  const roomLabel = setupState.session?.room_name || 'Needs a home';
  const extPreview = setupState.pendingExteriorPreview || '';
  return `
    <section class="setup-card">
      <h1 class="setup-heading">Set up storage unit</h1>
      <p class="setup-sub">Adding to <strong>${escapeHtml(roomLabel)}</strong>. Snap a photo of the outside and give it a name.</p>

      <div class="setup-field">
        <span class="setup-section-label">1. Photo of Storage Unit (Optional)</span>
        ${extPreview ? `
          <div class="setup-exterior-preview">
            <img src="${escapeHtml(extPreview)}" alt="${escapeHtml(setupState.unitName || 'Storage unit')}">
            <button type="button" id="setup-clear-ext-photo-btn" class="setup-ext-remove-btn" aria-label="Remove exterior photo">×</button>
          </div>
        ` : ''}
        <div class="setup-camera-grid">
          <label class="setup-capture-btn">
            <input type="file" id="setup-exterior-camera" accept="image/*" capture="environment" class="sr-only">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"></path><circle cx="12" cy="13" r="3"></circle></svg>
            <span>${extPreview ? 'Retake Photo' : 'Take Photo'}</span>
          </label>

          <label class="setup-library-btn">
            <input type="file" id="setup-exterior-gallery" accept="image/*" class="sr-only">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="17 8 12 3 7 8"></polyline><line x1="12" x2="12" y1="3" y2="15"></line></svg>
            <span>Choose Photo</span>
          </label>
        </div>
      </div>

      <div class="setup-field">
        <span class="setup-section-label">2. Storage Type</span>
        <div class="setup-chips-grid">
          ${UNIT_PRESETS.map((p) => `
            <button
              type="button"
              class="setup-chip-btn ${setupState.unitKind === p.kind ? 'is-active' : ''}"
              data-preset-kind="${escapeHtml(p.kind)}"
            >${escapeHtml(p.label)}</button>
          `).join('')}
        </div>
      </div>

      <div class="setup-field">
        <label class="setup-section-label" for="setup-unit-name">3. Storage Unit / Box Name *</label>
        <input
          type="text"
          id="setup-unit-name"
          class="setup-input"
          placeholder="e.g. Oak Dresser, Desk, Hardware Organizer"
          value="${escapeHtml(setupState.unitName)}"
          maxlength="120"
          autocomplete="off"
        >
      </div>

      <div class="setup-field" style="margin-bottom: 0;">
        <label class="setup-section-label" for="setup-unit-label">Physical Label / Code (Optional)</label>
        <input
          type="text"
          id="setup-unit-label"
          class="setup-input"
          placeholder="e.g. M2, A1, Bin 4"
          value="${escapeHtml(setupState.unitLabel)}"
          maxlength="40"
          autocomplete="off"
        >
      </div>
    </section>
  `;
}

function findSlotByKey(key) {
  if (!key) return null;
  for (let rIdx = 0; rIdx < setupState.diagramRowSpecs.length; rIdx++) {
    const row = setupState.diagramRowSpecs[rIdx];
    for (let cIdx = 0; cIdx < row.slots.length; cIdx++) {
      if (row.slots[cIdx].key === key) {
        return { row, rowIdx: rIdx, slot: row.slots[cIdx], colIdx: cIdx };
      }
    }
  }
  return null;
}

function renderSlotInspectorCard(layout) {
  const found = findSlotByKey(setupState.selectedSlotKey);
  if (!found) {
    return `
      <div class="setup-slot-inspector is-idle">
        <span class="setup-slot-inspector-hint">Tap any compartment in the grid to rename it, change its type, or mark it as an empty space.</span>
      </div>
    `;
  }
  const visual = layout.visualSlots.find((s) => s.key === found.slot.key);
  const coordLabel = visual && !visual.empty ? `#${visual.orderNum} · Row ${found.rowIdx + 1}` : `Row ${found.rowIdx + 1}`;
  return `
    <div class="setup-slot-inspector">
      <div class="setup-slot-inspector-head">
        <span class="setup-slot-inspector-title">Selected: ${escapeHtml(coordLabel)}</span>
        <button type="button" id="setup-deselect-slot-btn" class="setup-mini-action-btn">Done</button>
      </div>
      <div class="setup-slot-inspector-body">
        <input
          type="text"
          id="setup-slot-name-input"
          class="setup-input"
          aria-label="Compartment name"
          placeholder="${escapeHtml(visual?.displayName || 'Custom drawer name')}"
          value="${escapeHtml(found.slot.name || '')}"
          maxlength="120"
          ${found.slot.empty ? 'disabled' : ''}
        >
        <div class="setup-pill-row">
          ${COMPARTMENT_LABELS.map((item) => `
            <button
              type="button"
              class="setup-pill-btn ${found.slot.location_type === item.type ? 'is-active' : ''}"
              data-slot-type="${escapeHtml(item.type)}"
              ${found.slot.empty ? 'disabled' : ''}
            >${escapeHtml(item.label)}</button>
          `).join('')}
        </div>
        <button
          type="button"
          id="setup-toggle-slot-empty-btn"
          class="setup-btn setup-btn-secondary setup-btn-xs"
        >
          ${found.slot.empty ? 'Restore Compartment' : 'Mark as Empty Space (No Drawer)'}
        </button>
      </div>
    </div>
  `;
}

function renderStep2DiagramBuilder() {
  const unitName = (setupState.unitName || '').trim() || 'Storage Unit';
  const layout = computeDiagramLayout(
    setupState.diagramRowSpecs,
    setupState.compartmentLabel,
    setupState.compartmentType
  );
  const extPreview = setupState.pendingExteriorPreview || '';

  return `
    <section class="setup-card setup-builder-card">
      <div class="setup-builder-header">
        <div>
          <h1 class="setup-heading">Diagram for ${escapeHtml(unitName)}</h1>
          <p class="setup-sub">Describe the layout (e.g. <code>5x1</code>, <code>4x3</code>, or <code>3,2,2,2</code>), then adjust any row or slot.</p>
        </div>
        ${extPreview ? `
          <div class="setup-builder-ref-photo" title="Reference exterior photo">
            <img src="${escapeHtml(extPreview)}" alt="${escapeHtml(unitName)}">
          </div>
        ` : ''}
      </div>

      <div class="setup-describe-bar">
        <form id="setup-describe-form" class="setup-describe-form">
          <input
            type="text"
            id="setup-describe-input"
            class="setup-input"
            aria-label="Layout description"
            placeholder="e.g. 5x1, 4x3, or 3, 2, 2, 2"
            value="${escapeHtml(setupState.diagramDescribeText)}"
            autocomplete="off"
          >
          <button type="submit" class="setup-btn setup-btn-primary setup-btn-sm" style="flex: 0 0 auto;">Apply</button>
        </form>
        <div class="setup-pill-row" style="margin-top: 0.5rem;">
          ${DIAGRAM_QUICK_PRESETS.map((p, idx) => `
            <button
              type="button"
              class="setup-pill-btn"
              data-quick-diagram-idx="${idx}"
            >${escapeHtml(p.label)}</button>
          `).join('')}
        </div>
      </div>

      <div class="setup-builder-workspace">
        <div class="setup-builder-visual">
          <div class="setup-section-label">Live Grid Preview (Fill order: top → bottom, left → right)</div>
          <div id="setup-diagram-visual-wrap">
            ${renderVisualDiagramGrid(layout, setupState.selectedSlotKey)}
          </div>
          <div id="setup-slot-inspector-wrap">
            ${renderSlotInspectorCard(layout)}
          </div>
        </div>

        <div class="setup-builder-controls">
          <div class="setup-field">
            <span class="setup-section-label">Default Label</span>
            <div class="setup-pill-row">
              ${COMPARTMENT_LABELS.map((item) => `
                <button
                  type="button"
                  class="setup-pill-btn ${setupState.compartmentLabel === item.label ? 'is-active' : ''}"
                  data-comp-label="${escapeHtml(item.label)}"
                  data-comp-type="${escapeHtml(item.type)}"
                >${escapeHtml(item.label)}</button>
              `).join('')}
            </div>
          </div>

          <div class="setup-rows-editor">
            <div class="setup-rows-editor-head">
              <span class="setup-section-label" style="margin: 0;">Rows (${setupState.diagramRowSpecs.length})</span>
              <button type="button" id="setup-add-row-btn" class="setup-mini-action-btn" ${setupState.diagramRowSpecs.length >= 12 ? 'disabled' : ''}>+ Add Row</button>
            </div>
            ${setupState.diagramRowSpecs.length === 0 ? `
              <p class="setup-sub" style="margin: 0.4rem 0 0;">0 rows (single box/container). Tap <strong>+ Add Row</strong> to add drawers.</p>
            ` : `
              <div class="setup-rows-list">
                ${setupState.diagramRowSpecs.map((row, rIdx) => `
                  <div class="setup-row-control">
                    <span class="setup-row-label">Row ${rIdx + 1}</span>
                    <div class="setup-row-count-pills">
                      ${[1, 2, 3, 4, 5, 6].map((cnt) => `
                        <button
                          type="button"
                          class="setup-row-cnt-btn ${row.cols === cnt ? 'is-active' : ''}"
                          data-row-idx="${rIdx}"
                          data-row-cols="${cnt}"
                        >${cnt}</button>
                      `).join('')}
                    </div>
                    <button
                      type="button"
                      class="setup-row-remove-btn"
                      data-remove-row-idx="${rIdx}"
                      aria-label="Remove Row ${rIdx + 1}"
                      title="Remove row"
                    >×</button>
                  </div>
                `).join('')}
              </div>
            `}
          </div>
        </div>
      </div>
    </section>
  `;
}

function renderJumpPickerPanel(unit, allDrawers, drawers, activeIdx) {
  const labeledCount = allDrawers.filter(isCustomDrawerName).length;
  const showFilterBar = labeledCount > 0 && labeledCount < allDrawers.length;
  const cols = Math.max(1, Number(unit?.grid_cols) || 1);
  const hasGridCoords = !setupState.labeledOnly && drawers.some((d) => Number(d.grid_row) >= 1 && Number(d.grid_col) >= 1);

  return `
    <div class="setup-jump-drawer-panel" role="region" aria-label="Jump to drawer">
      <div class="setup-jump-panel-head">
        <span class="setup-section-label" style="margin: 0;">Jump to Drawer (${allDrawers.length})</span>
        <button type="button" id="setup-jump-close-btn" class="setup-btn setup-btn-secondary setup-btn-xs">Close</button>
      </div>
      ${showFilterBar ? `
        <div class="setup-filter-bar" role="group" aria-label="Filter drawers">
          <button type="button" id="setup-filter-all-btn" class="setup-filter-pill ${!setupState.labeledOnly ? 'is-active' : ''}">
            All (${allDrawers.length})
          </button>
          <button type="button" id="setup-filter-labeled-btn" class="setup-filter-pill ${setupState.labeledOnly ? 'is-active' : ''}">
            Labeled only (${labeledCount})
          </button>
        </div>
      ` : ''}
      <div class="setup-jump-scroll">
        <div class="setup-diagram-grid" style="grid-template-columns: repeat(${hasGridCoords ? cols : Math.min(cols, 4)}, minmax(0, 1fr));">
          ${drawers.map((d, idx) => {
            const isActive = idx === activeIdx;
            const totalCount = getDrawerTotalPhotoCount(d);
            const hasPhotos = totalCount > 0;
            const gridStyle = hasGridCoords && Number(d.grid_row) >= 1 && Number(d.grid_col) >= 1
              ? `grid-row: ${Number(d.grid_row)}; grid-column: ${Number(d.grid_col)} / span ${Math.max(1, Number(d.grid_col_span) || 1)};`
              : '';
            return `
              <button
                type="button"
                class="setup-drawer-slot ${isActive ? 'is-active' : ''} ${hasPhotos ? 'has-photos' : ''}"
                style="${gridStyle}"
                data-drawer-idx="${idx}"
              >
                <span class="setup-drawer-slot-name">${d.coord ? `<span class="setup-slot-coord">${escapeHtml(d.coord)}</span> ` : ''}${escapeHtml(d.name)}</span>
                <span class="setup-drawer-badge">${hasPhotos ? `✓ ${totalCount}` : '0'}</span>
              </button>
            `;
          }).join('')}
        </div>
      </div>
    </div>
  `;
}

function renderStep3DrawerPhotos() {
  const unit = setupState.session?.unit;
  const allDrawers = setupState.session?.drawers || [];
  const drawers = getCaptureTargets();
  if (!drawers.length) {
    return `
      <section class="setup-card">
        <h1 class="setup-heading">No compartments to photograph</h1>
        <p class="setup-sub">Finish below to review and add items on your computer.</p>
      </section>
    `;
  }

  const idx = Math.max(0, Math.min(drawers.length - 1, setupState.currentDrawerIdx));
  setupState.currentDrawerIdx = idx;
  const drawer = drawers[idx];
  const isSingle = Boolean(drawer.isSingleContainer);
  const savedPhotos = Array.isArray(drawer.photos) ? drawer.photos : [];
  const pendingForThis = getPendingForDrawer(drawer.id);
  const uploadingCount = getActiveUploadingCount(drawer.id);
  const totalPhotos = savedPhotos.length + uploadingCount;

  return `
    <section class="setup-card setup-focus-card">
      <div class="setup-focus-meta-row">
        <div class="setup-step-pill">
          ${isSingle ? 'Container Contents' : `Drawer ${idx + 1} of ${drawers.length}`}
        </div>
        <div class="setup-focus-meta-actions">
          ${!isSingle ? `
            <button
              type="button"
              id="setup-jump-toggle-btn"
              class="setup-mini-action-btn ${setupState.jumpPickerOpen ? 'is-active' : ''}"
              aria-expanded="${setupState.jumpPickerOpen ? 'true' : 'false'}"
            >
              Jump ▾
            </button>
          ` : ''}
          <button type="button" id="setup-rename-toggle-btn" class="setup-mini-action-btn">
            ${setupState.renamingDrawer ? 'Cancel' : 'Rename'}
          </button>
        </div>
      </div>

      ${setupState.jumpPickerOpen && !isSingle ? renderJumpPickerPanel(unit, allDrawers, drawers, idx) : ''}

      <div class="setup-drawer-hero">
        <h2 class="setup-drawer-title">
          ${drawer.coord ? `<span class="setup-coord-badge">${escapeHtml(drawer.coord)}</span>` : ''}
          <span class="setup-drawer-name-text">${isSingle ? `Contents of ${escapeHtml(drawer.name)}` : escapeHtml(drawer.name)}</span>
        </h2>
        ${drawer.description ? `<p class="setup-drawer-desc">${escapeHtml(drawer.description)}</p>` : ''}
      </div>

      ${setupState.renamingDrawer ? `
        <form id="setup-rename-form" class="setup-rename-row">
          <input type="text" id="setup-rename-input" class="setup-input" aria-label="Rename compartment" value="${escapeHtml(drawer.name)}" maxlength="120" required>
          <button type="submit" class="setup-btn setup-btn-primary setup-btn-sm" style="flex: 0 0 auto;">Save</button>
        </form>
      ` : ''}

      ${!canUseLiveCamera && setupState.session?.https_url && /^https:\/\//i.test(setupState.session.https_url) && window.location.protocol === 'http:' ? `
        <div class="setup-transfer-banner" style="justify-content: space-between; margin-bottom: 0.75rem;">
          <span>Need multi-shot live camera?</span>
          <a href="${escapeHtml(setupState.session.https_url)}" class="setup-btn setup-btn-primary setup-btn-xs" style="flex: 0 0 auto; text-decoration: none;">
            Switch to Live Camera (HTTPS)
          </a>
        </div>
      ` : ''}

      ${canUseLiveCamera ? `
        <div class="setup-camera-primary-wrap">
          <button type="button" id="setup-start-live-cam-btn" class="setup-capture-btn setup-capture-btn-hero">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"></path><circle cx="12" cy="13" r="3"></circle></svg>
            <span>Open Camera</span>
            <span class="setup-btn-hint">Tap shutter for 1 or many photos, then Done</span>
          </button>

          <div class="setup-secondary-actions-row">
            <label class="setup-secondary-action">
              <input type="file" id="setup-drawer-gallery" accept="image/*" multiple class="sr-only">
              <span>Choose from photo library</span>
            </label>
            ${totalPhotos > 0 ? `
              <button type="button" id="setup-retake-last-btn" class="setup-secondary-action is-danger">
                Retake Last
              </button>
            ` : ''}
          </div>
        </div>
      ` : `
        <div class="setup-camera-primary-wrap">
          <label class="setup-capture-btn setup-capture-btn-hero">
            <input type="file" id="setup-drawer-camera" accept="image/*" capture="environment" class="sr-only">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"></path><circle cx="12" cy="13" r="3"></circle></svg>
            <span>Take Photo</span>
            <span class="setup-btn-hint">Tap again to add more angles</span>
          </label>

          <div class="setup-secondary-actions-row">
            <label class="setup-secondary-action">
              <input type="file" id="setup-drawer-gallery" accept="image/*" multiple class="sr-only">
              <span>Choose from photo library</span>
            </label>
            ${totalPhotos > 0 ? `
              <button type="button" id="setup-retake-last-btn" class="setup-secondary-action is-danger">
                Retake Last
              </button>
            ` : ''}
          </div>
        </div>
      `}

      ${uploadingCount > 0 ? `
        <div class="setup-transfer-banner" role="status" aria-live="polite">
          <span class="setup-mini-spinner" aria-hidden="true"></span>
          <span>Uploading ${pluralize(uploadingCount, 'photo')}…</span>
        </div>
      ` : ''}

      ${(pendingForThis.length > 0 || savedPhotos.length > 0) ? `
        <div class="setup-thumbs-header">
          <span class="setup-section-label" style="margin: 0;">
            ${pluralize(savedPhotos.length, 'photo')} saved${uploadingCount > 0 ? ` · ${uploadingCount} uploading` : ''}
          </span>
        </div>
        <div class="setup-thumbs-grid">
          ${pendingForThis.map((p) => `
            <div class="setup-thumb-card is-transferring">
              ${p.previewUrl ? `<img src="${escapeHtml(p.previewUrl)}" alt="Uploading photo">` : ''}
              <span class="setup-thumb-status ${p.status === 'error' ? 'is-error' : ''}">
                ${p.status === 'error' ? 'Failed' : 'Uploading…'}
              </span>
              ${p.status === 'error' ? `
                ${p.rawFile ? `<button type="button" class="setup-thumb-retry" data-retry-upload="${Number(p.localId)}" aria-label="Retry failed upload" title="Retry">Retry</button>` : ''}
                <button type="button" class="setup-thumb-remove" data-dismiss-upload="${Number(p.localId)}" aria-label="Dismiss failed upload" title="Dismiss">×</button>
              ` : ''}
            </div>
          `).join('')}
          ${savedPhotos.map((p) => {
            const thumbSrc = sanitizePhotoUrl(p.thumbnail_path || p.photo_path || '');
            return `
              <div class="setup-thumb-card is-sent">
                ${thumbSrc ? `<img src="${escapeHtml(thumbSrc)}" alt="${escapeHtml(drawer.name)} photo" loading="lazy">` : ''}
                <span class="setup-thumb-sent-pill">✓</span>
                <button
                  type="button"
                  class="setup-thumb-remove"
                  data-delete-photo-id="${Number(p.id)}"
                  aria-label="Delete photo"
                  title="Delete photo"
                >×</button>
              </div>
            `;
          }).join('')}
        </div>
      ` : ''}
    </section>
  `;
}

function renderStep4Done() {
  const drawers = setupState.session?.drawers || [];
  const unitName = setupState.session?.unit?.name || setupState.session?.unit_name || 'Storage Unit';
  const drawersWithPhotos = drawers.filter((d) => Number(d.photo_count) > 0).length;
  const totalPhotos = drawers.reduce((acc, d) => acc + (Number(d.photo_count) || 0), 0)
    + (setupState.session?.unit?.container_photo ? 1 : 0);

  return `
    <section class="setup-card setup-done-hero">
      <div class="setup-done-badge" aria-hidden="true">✓</div>
      <h1 class="setup-heading">${escapeHtml(unitName)} is ready!</h1>
      <p class="setup-sub">
        ${returnMode === 'app'
          ? 'All photos are saved. Return to the app to scan contents with AI and edit items.'
          : 'Continue on your computer to scan all drawer photos and save identified items.'}
      </p>

      <div class="setup-stats-row">
        <div class="setup-stat-box">
          <div class="setup-stat-val">${drawers.length}</div>
          <div class="setup-stat-lbl">Drawers</div>
        </div>
        <div class="setup-stat-box">
          <div class="setup-stat-val">${drawersWithPhotos}</div>
          <div class="setup-stat-lbl">With Photos</div>
        </div>
        <div class="setup-stat-box">
          <div class="setup-stat-val">${totalPhotos}</div>
          <div class="setup-stat-lbl">Total Photos</div>
        </div>
      </div>

      <div style="display: flex; gap: 0.65rem; flex-wrap: wrap; justify-content: center;">
        <button type="button" id="setup-back-to-drawers-btn" class="setup-btn setup-btn-secondary">
          Add More Photos
        </button>
        ${returnMode === 'app' && setupState.session?.unit_id ? `
          <a href="/#/unit/${Number(setupState.session.unit_id)}" class="setup-btn setup-btn-primary" style="text-decoration: none;">
            Open in App →
          </a>
        ` : ''}
      </div>
    </section>
  `;
}

function isSafeHttpUrl(url) {
  return typeof url === 'string' && /^https?:\/\/[^/\s]+/i.test(url);
}

async function fetchActiveSetupSession() {
  try {
    const res = await fetchWithTimeout('/api/v1/unit-setup/active', {}, 15000);
    if (!res.ok) return null;
    const data = await res.json().catch(() => null);
    if (!data || !data.token || !isSafeHttpUrl(data.mobile_url)) return null;
    return data;
  } catch {
    return null;
  }
}

function renderErrorCard(message) {
  return `
    <section class="setup-card" style="text-align: center; padding: 2rem 1.25rem;">
      <h1 class="setup-heading">Setup link unavailable</h1>
      <p class="setup-sub">${escapeHtml(message)}</p>
      <div style="display: flex; gap: 0.65rem; flex-wrap: wrap; justify-content: center;">
        <button type="button" id="setup-reconnect-active-btn" class="setup-btn setup-btn-primary" style="flex: 0 1 auto;">
          Check for Active Session
        </button>
        <a href="/" class="setup-btn setup-btn-secondary" style="text-decoration: none;">Open WhereIsMyStuff</a>
      </div>
    </section>
  `;
}

function renderFooterForStep() {
  if (setupState.errorMessage || setupState.liveCameraOpen) {
    setFooterHtml('');
    return;
  }
  if (setupState.step === 1) {
    setFooterHtml(`
      <button type="button" id="setup-step1-next-btn" class="setup-btn setup-btn-primary">
        Next: Design Diagram →
      </button>
    `);
  } else if (setupState.step === 2) {
    const layout = computeDiagramLayout(
      setupState.diagramRowSpecs,
      setupState.compartmentLabel,
      setupState.compartmentType
    );
    setFooterHtml(`
      <button type="button" id="setup-step2-back-btn" class="setup-btn setup-btn-secondary" ${setupState.creatingUnit ? 'disabled' : ''}>
        ← Back
      </button>
      <button type="button" id="setup-create-unit-btn" class="setup-btn setup-btn-primary" ${(setupState.creatingUnit || layout.lcmOverflow) ? 'disabled' : ''}>
        ${setupState.creatingUnit
          ? 'Creating…'
          : (layout.activeCount > 0
            ? `Fill ${pluralize(layout.activeCount, setupState.compartmentLabel)} →`
            : 'Create & Add Contents Photos →')}
      </button>
    `);
  } else if (setupState.step === 3) {
    const drawers = getCaptureTargets();
    const idx = setupState.currentDrawerIdx;
    const isSingle = Boolean(drawers[0]?.isSingleContainer);
    const isLast = drawers.length === 0 || idx >= drawers.length - 1;
    const uploadingAny = getActiveUploadingCount() > 0;
    setFooterHtml(`
      ${!isSingle ? `
        <button type="button" id="setup-prev-drawer-btn" class="setup-btn setup-btn-secondary" ${idx <= 0 ? 'disabled' : ''}>
          ← Prev
        </button>
      ` : ''}
      ${isLast ? `
        <button type="button" id="setup-finish-drawers-btn" class="setup-btn setup-btn-success" ${uploadingAny ? 'disabled' : ''}>
          ${uploadingAny ? 'Uploading…' : 'Finish ✓'}
        </button>
      ` : `
        <button type="button" id="setup-next-drawer-btn" class="setup-btn setup-btn-primary">
          Done — Next Drawer →
        </button>
      `}
    `);
  } else {
    setFooterHtml('');
  }
}

function syncLiveCameraHud() {
  const drawers = getCaptureTargets();
  const idx = Math.max(0, Math.min(drawers.length - 1, setupState.currentDrawerIdx));
  setupState.currentDrawerIdx = idx;
  const drawer = drawers[idx];
  if (!drawer) return;

  const isSingle = Boolean(drawer.isSingleContainer);
  const isLast = drawers.length === 0 || idx >= drawers.length - 1;
  const savedCnt = Number(drawer.photo_count) || 0;
  const pendingCnt = getActiveUploadingCount(drawer.id);
  const total = savedCnt + pendingCnt;

  const titleEl = document.getElementById('live-cam-drawer-title');
  if (titleEl) {
    titleEl.textContent = getDrawerDisplayLabel(drawer);
  }
  const descEl = document.getElementById('live-cam-drawer-desc');
  if (descEl) {
    if (drawer.description) {
      descEl.textContent = drawer.description;
      descEl.hidden = false;
    } else {
      descEl.textContent = '';
      descEl.hidden = true;
    }
  }
  const metaEl = document.getElementById('live-cam-transfer-pill');
  if (metaEl) {
    const posText = isSingle ? '' : `${idx + 1}/${drawers.length} · `;
    const photoWord = total === 1 ? '1 photo' : `${total} photos`;
    metaEl.textContent = pendingCnt > 0
      ? `${posText}${photoWord} (uploading…)`
      : `${posText}${photoWord}`;
  }

  const prevBtn = document.getElementById('live-cam-prev-btn');
  if (prevBtn) {
    prevBtn.hidden = isSingle;
    prevBtn.disabled = idx <= 0;
  }

  const retakeBtn = document.getElementById('live-cam-retake-btn');
  if (retakeBtn) {
    retakeBtn.disabled = total <= 0;
  }

  const doneBtn = document.getElementById('live-cam-done-btn');
  if (doneBtn) {
    if (isLast) {
      doneBtn.textContent = 'Finish ✓';
      doneBtn.classList.add('is-finish');
    } else {
      doneBtn.textContent = total > 0 ? 'Done →' : 'Skip →';
      doneBtn.classList.remove('is-finish');
    }
  }

  const thumbUrl = setupState.lastSnapPreview || getLatestPreviewForDrawer(drawer);
  const thumbImg = document.getElementById('live-cam-last-thumb');
  const thumbWrap = document.getElementById('live-cam-thumb-slot');
  if (thumbImg && thumbWrap) {
    if (thumbUrl) {
      thumbImg.src = thumbUrl;
      thumbImg.style.display = 'block';
      thumbWrap.classList.add('has-thumb');
    } else {
      thumbImg.removeAttribute('src');
      thumbImg.style.display = 'none';
      thumbWrap.classList.remove('has-thumb');
    }
  }
}

async function advanceDrawerInCamera(delta) {
  const drawers = getCaptureTargets();
  if (!drawers.length) return;
  const nextIdx = Math.max(0, Math.min(drawers.length - 1, setupState.currentDrawerIdx + delta));
  if (nextIdx === setupState.currentDrawerIdx) return;

  setupState.currentDrawerIdx = nextIdx;
  const target = drawers[nextIdx];
  setupState.lastSnapPreview = getLatestPreviewForDrawer(target);
  syncLiveCameraHud();

  const allDrawers = setupState.session?.drawers || [];
  const fullIdx = target ? allDrawers.findIndex((d) => Number(d.id) === Number(target.id)) : nextIdx;
  const progressIdx = fullIdx >= 0 ? fullIdx : nextIdx;
  try {
    await apiJson(`/api/v1/unit-setup/sessions/${encodeURIComponent(token)}/progress`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ current_drawer_index: progressIdx, status: 'capturing_drawers' }),
    });
  } catch {
    // Non-fatal progress sync error
  }
}

async function retakeLastPhoto(drawer) {
  if (!drawer) return;
  const stack = getDrawerShotStack(drawer.id);
  let targetShot = null;
  for (let i = stack.length - 1; i >= 0; i--) {
    if (!stack[i].deleted) {
      targetShot = stack[i];
      break;
    }
  }

  if (targetShot) {
    targetShot.deleted = true;
    setupState.pendingUploads = setupState.pendingUploads.filter((u) => u.localId !== targetShot.localId);
    const remainingPreview = getLatestPreviewForDrawer(drawer);
    setupState.lastSnapPreview = remainingPreview;
    if (targetShot.previewUrl && targetShot.previewUrl.startsWith('blob:') && targetShot.previewUrl !== remainingPreview) {
      try { URL.revokeObjectURL(targetShot.previewUrl); } catch {}
    }

    if (setupState.liveCameraOpen) syncLiveCameraHud();
    else render();

    if (targetShot.serverPhotoId) {
      try {
        const res = await fetchWithTimeout(`/api/v1/locations/${drawer.id}/photos/${targetShot.serverPhotoId}`, { method: 'DELETE' }, 15000);
        if (!res.ok) throw new Error('Could not remove photo');
        await refreshSession();
      } catch (err) {
        showSetupToast(err?.message || 'Could not remove photo', true);
      }
    }
    showSetupToast('Last photo removed');
    if (setupState.liveCameraOpen) syncLiveCameraHud();
    else render();
    return;
  }

  const savedPhotos = Array.isArray(drawer.photos) ? drawer.photos : [];
  if (savedPhotos.length > 0) {
    const lastSaved = savedPhotos[savedPhotos.length - 1];
    try {
      const res = await fetchWithTimeout(`/api/v1/locations/${drawer.id}/photos/${lastSaved.id}`, { method: 'DELETE' }, 15000);
      if (!res.ok) throw new Error('Could not remove photo');
      await refreshSession();
      const updatedDrawers = getCaptureTargets();
      const updatedDrawer = updatedDrawers[setupState.currentDrawerIdx];
      setupState.lastSnapPreview = getLatestPreviewForDrawer(updatedDrawer);
      showSetupToast('Last photo removed');
      if (setupState.liveCameraOpen) syncLiveCameraHud();
      else render();
    } catch (err) {
      showSetupToast(err?.message || 'Could not remove photo', true);
    }
  }
}

function stopLiveCamera() {
  if (setupState.liveStream) {
    for (const track of setupState.liveStream.getTracks()) {
      try { track.stop(); } catch {}
    }
    setupState.liveStream = null;
  }
  setupState.liveCameraOpen = false;
  setupState.lastSnapPreview = '';
  const overlay = document.getElementById('live-camera-overlay');
  if (overlay) overlay.remove();
  renderFooterForStep();
  bindFooterHandlers();
}

async function startLiveCamera() {
  if (setupState.liveCameraOpen || setupState.liveCameraStarting) return;
  const drawers = getCaptureTargets();
  const drawer = drawers[setupState.currentDrawerIdx];
  if (!drawer) return;

  setupState.liveCameraStarting = true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: {
        facingMode: { ideal: 'environment' },
        width: { ideal: 1920 },
        height: { ideal: 1080 },
      },
      audio: false,
    });
    setupState.liveStream = stream;
    setupState.liveCameraOpen = true;
    setupState.lastSnapPreview = getLatestPreviewForDrawer(drawer);
    setFooterHtml('');

    const overlay = document.createElement('div');
    overlay.id = 'live-camera-overlay';
    overlay.className = 'live-cam-overlay';
    overlay.innerHTML = `
      <div class="live-cam-topbar">
        <div class="live-cam-label-block">
          <div id="live-cam-drawer-title" class="live-cam-drawer-title"></div>
          <div id="live-cam-drawer-desc" class="live-cam-drawer-desc" hidden></div>
          <div id="live-cam-transfer-pill" class="live-cam-pill"></div>
        </div>
        <div class="live-cam-top-actions">
          <button type="button" id="live-cam-prev-btn" class="live-cam-top-btn" aria-label="Previous drawer">‹ Prev</button>
          <button type="button" id="live-cam-close-btn" class="live-cam-top-btn live-cam-close-btn" aria-label="Close camera">✕</button>
        </div>
      </div>
      <div class="live-cam-stage">
        <video id="live-cam-video" autoplay playsinline muted></video>
        <div id="live-cam-flash" class="live-cam-flash"></div>
      </div>
      <div class="live-cam-controls">
        <button type="button" id="live-cam-retake-btn" class="live-cam-retake-btn" aria-label="Retake last photo" disabled>
          <span id="live-cam-thumb-slot" class="live-cam-thumb-slot">
            <img id="live-cam-last-thumb" src="" alt="" style="display: none;">
          </span>
          <span class="live-cam-retake-label">Retake</span>
        </button>
        <button type="button" id="live-cam-shutter-btn" class="live-cam-shutter" aria-label="Take photo">
          <span class="live-cam-shutter-inner"></span>
        </button>
        <button type="button" id="live-cam-done-btn" class="live-cam-done-btn">Done →</button>
      </div>
    `;
    document.body.appendChild(overlay);

    const videoEl = document.getElementById('live-cam-video');
    if (videoEl) {
      videoEl.srcObject = stream;
      await videoEl.play().catch(() => {});
    }

    syncLiveCameraHud();

    document.getElementById('live-cam-close-btn')?.addEventListener('click', () => {
      stopLiveCamera();
      render();
    });
    document.getElementById('live-cam-prev-btn')?.addEventListener('click', () => {
      advanceDrawerInCamera(-1);
    });
    document.getElementById('live-cam-retake-btn')?.addEventListener('click', () => {
      const curDrawers = getCaptureTargets();
      const cur = curDrawers[setupState.currentDrawerIdx];
      retakeLastPhoto(cur);
    });
    document.getElementById('live-cam-done-btn')?.addEventListener('click', () => {
      const curDrawers = getCaptureTargets();
      const isLast = curDrawers.length === 0 || setupState.currentDrawerIdx >= curDrawers.length - 1;
      if (isLast) {
        stopLiveCamera();
        finishToComputer();
      } else {
        advanceDrawerInCamera(1);
      }
    });
    document.getElementById('live-cam-shutter-btn')?.addEventListener('click', snapLiveFrame);
  } catch (err) {
    showSetupToast(err?.message || 'Camera access denied — use Take Photo or library instead.', true);
  } finally {
    setupState.liveCameraStarting = false;
  }
}

async function snapLiveFrame() {
  const videoEl = document.getElementById('live-cam-video');
  const drawers = getCaptureTargets();
  const drawer = drawers[setupState.currentDrawerIdx];
  if (!videoEl || !drawer || !videoEl.videoWidth || !videoEl.videoHeight) return;

  const flash = document.getElementById('live-cam-flash');
  if (flash) {
    flash.classList.add('is-flashing');
    setTimeout(() => flash.classList.remove('is-flashing'), 110);
  }

  const maxDim = 1600;
  let w = videoEl.videoWidth;
  let h = videoEl.videoHeight;
  if (w > maxDim || h > maxDim) {
    if (w > h) {
      h = Math.round((h * maxDim) / w);
      w = maxDim;
    } else {
      w = Math.round((w * maxDim) / h);
      h = maxDim;
    }
  }
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  canvas.getContext('2d').drawImage(videoEl, 0, 0, w, h);

  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.84));
  if (!blob) return;
  const file = new File([blob], `drawer_${drawer.id}_${Date.now()}.jpg`, { type: 'image/jpeg' });
  const previewUrl = URL.createObjectURL(blob);
  setupState.lastSnapPreview = previewUrl;
  syncLiveCameraHud();
  enqueueDrawerUpload(drawer.id, file, previewUrl, true);
}

async function enqueueDrawerUpload(drawerId, rawFile, existingPreviewUrl = null, alreadyCompressed = false) {
  const localId = ++localUploadSeq;
  const previewUrl = existingPreviewUrl || URL.createObjectURL(rawFile);
  const entry = { localId, drawerId, previewUrl, status: 'uploading', rawFile, alreadyCompressed };
  const shotEntry = { localId, serverPhotoId: null, previewUrl, deleted: false };
  getDrawerShotStack(drawerId).push(shotEntry);
  setupState.pendingUploads.unshift(entry);

  if (setupState.liveCameraOpen) {
    syncLiveCameraHud();
  } else {
    render();
  }

  try {
    const fileToSend = alreadyCompressed ? rawFile : await compressImageFile(rawFile);
    const fd = new FormData();
    fd.append('file', fileToSend);
    fd.append('photo_type', 'container');
    const saved = await apiJson(`/api/v1/locations/${drawerId}/photos`, { method: 'POST', body: fd });
    shotEntry.serverPhotoId = Number(saved?.id) || null;
    const serverUrl = sanitizePhotoUrl(saved?.thumbnail_path || saved?.photo_path || '');
    const oldBlobUrl = (shotEntry.previewUrl && String(shotEntry.previewUrl).startsWith('blob:')) ? shotEntry.previewUrl : '';
    if (serverUrl) {
      shotEntry.previewUrl = serverUrl;
      if (setupState.lastSnapPreview === oldBlobUrl) {
        setupState.lastSnapPreview = serverUrl;
      }
    } else if (shotEntry.deleted) {
      shotEntry.previewUrl = '';
      if (setupState.lastSnapPreview === oldBlobUrl) {
        setupState.lastSnapPreview = '';
      }
    }
    if (oldBlobUrl && (serverUrl || shotEntry.deleted)) {
      try { URL.revokeObjectURL(oldBlobUrl); } catch {}
    }

    setupState.pendingUploads = setupState.pendingUploads.filter((u) => u.localId !== localId);

    // If user clicked Retake while upload was still in flight, immediately remove on server
    if (shotEntry.deleted && shotEntry.serverPhotoId) {
      await fetchWithTimeout(`/api/v1/locations/${drawerId}/photos/${shotEntry.serverPhotoId}`, { method: 'DELETE' }, 15000).catch(() => {});
    }

    await refreshSession();
    if (setupState.liveCameraOpen) {
      syncLiveCameraHud();
    } else {
      render();
    }
  } catch (err) {
    entry.status = 'error';
    entry.error = err?.message || 'Upload failed';
    if (err?.status === 404 || err?.status === 410) {
      setupState.errorMessage = 'This setup session expired. Re-scan the QR code on your computer screen.';
      if (setupState.liveCameraOpen) {
        stopLiveCamera();
      }
      render();
      return;
    }
    if (!shotEntry.deleted) {
      showSetupToast(entry.error, true);
    }
    if (setupState.liveCameraOpen) {
      syncLiveCameraHud();
    } else {
      render();
    }
  }
}

function render() {
  syncHeaderAndStepper();
  const main = document.getElementById('setup-main');
  if (!main) return;
  const renameDraft = document.getElementById('setup-rename-input')?.value;
  try {
    renderMain(main);
  } finally {
    const renameInput = document.getElementById('setup-rename-input');
    if (renameInput && renameDraft !== undefined) renameInput.value = renameDraft;
  }
}

function renderMain(main) {
  if (setupState.errorMessage) {
    main.innerHTML = renderErrorCard(setupState.errorMessage);
    document.getElementById('setup-reconnect-active-btn')?.addEventListener('click', async () => {
      const active = await fetchActiveSetupSession();
      if (active && isSafeHttpUrl(active.mobile_url)) {
        window.location.replace(active.mobile_url);
      } else {
        showSetupToast('No active session open on your computer yet', true);
      }
    });
    renderFooterForStep();
    return;
  }

  if (setupState.step === 1) {
    main.innerHTML = renderStep1UnitAndPhoto();
    bindStep1Handlers();
  } else if (setupState.step === 2) {
    main.innerHTML = renderStep2DiagramBuilder();
    bindStep2Handlers();
  } else if (setupState.step === 3) {
    main.innerHTML = renderStep3DrawerPhotos();
    bindStep3Handlers();
  } else {
    main.innerHTML = renderStep4Done();
    bindStep4Handlers();
  }
  renderFooterForStep();
  bindFooterHandlers();
}

function updateDiagramVisualInPlace() {
  const layout = computeDiagramLayout(
    setupState.diagramRowSpecs,
    setupState.compartmentLabel,
    setupState.compartmentType
  );
  const visualWrap = document.getElementById('setup-diagram-visual-wrap');
  if (visualWrap) {
    visualWrap.innerHTML = renderVisualDiagramGrid(layout, setupState.selectedSlotKey);
    bindDiagramSlotSelection();
  }
  const createBtn = document.getElementById('setup-create-unit-btn');
  if (createBtn && !setupState.creatingUnit) {
    createBtn.disabled = Boolean(layout.lcmOverflow);
    createBtn.textContent = layout.activeCount > 0
      ? `Fill ${pluralize(layout.activeCount, setupState.compartmentLabel)} →`
      : 'Create & Add Contents Photos →';
  }
}

function bindDiagramSlotSelection() {
  document.querySelectorAll('[data-select-slot-key]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const key = btn.getAttribute('data-select-slot-key');
      setupState.selectedSlotKey = setupState.selectedSlotKey === key ? null : key;
      render();
    });
  });
}

function bindStep1Handlers() {
  const nameInput = document.getElementById('setup-unit-name');
  if (nameInput) {
    nameInput.addEventListener('input', (e) => {
      setupState.unitName = e.target.value;
    });
  }
  const labelInput = document.getElementById('setup-unit-label');
  if (labelInput) {
    labelInput.addEventListener('input', (e) => {
      setupState.unitLabel = e.target.value;
    });
  }

  const handleExtPick = (e) => {
    const file = e.target?.files?.[0];
    if (e.target) e.target.value = '';
    if (!file) return;
    if (setupState.pendingExteriorPreview && setupState.pendingExteriorPreview.startsWith('blob:')) {
      try { URL.revokeObjectURL(setupState.pendingExteriorPreview); } catch {}
    }
    setupState.pendingExteriorFile = file;
    try {
      setupState.pendingExteriorPreview = URL.createObjectURL(file);
    } catch {
      setupState.pendingExteriorPreview = '';
    }
    render();
  };
  document.getElementById('setup-exterior-camera')?.addEventListener('change', handleExtPick);
  document.getElementById('setup-exterior-gallery')?.addEventListener('change', handleExtPick);
  document.getElementById('setup-clear-ext-photo-btn')?.addEventListener('click', () => {
    if (setupState.pendingExteriorPreview && setupState.pendingExteriorPreview.startsWith('blob:')) {
      try { URL.revokeObjectURL(setupState.pendingExteriorPreview); } catch {}
    }
    setupState.pendingExteriorFile = null;
    setupState.pendingExteriorPreview = '';
    render();
  });

  document.querySelectorAll('[data-preset-kind]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const kind = btn.getAttribute('data-preset-kind');
      const preset = UNIT_PRESETS.find((p) => p.kind === kind);
      if (!preset) return;
      setupState.unitKind = preset.kind;
      if (!setupState.userEditedLayout) {
        setupState.compartmentLabel = preset.defaultLabel;
        setupState.compartmentType = preset.defaultType;
        setupState.diagramRowSpecs = buildRowsFromCounts(preset.defaultRows, preset.defaultType);
        setupState.diagramDescribeText = preset.defaultRows.length === 0
          ? '0'
          : (preset.defaultRows.every((c) => c === preset.defaultRows[0])
            ? `${preset.defaultRows.length}x${preset.defaultRows[0]}`
            : preset.defaultRows.join(','));
        setupState.selectedSlotKey = null;
      }
      render();
    });
  });
}

async function uploadPhotoToLocation(locationId, file, photoType = 'container') {
  const compressed = await compressImageFile(file);
  const fd = new FormData();
  fd.append('file', compressed);
  fd.append('photo_type', photoType);
  return apiJson(`/api/v1/locations/${locationId}/photos`, {
    method: 'POST',
    body: fd,
  });
}

async function refreshSession() {
  const data = await apiJson(`/api/v1/unit-setup/sessions/${encodeURIComponent(token)}`);
  setupState.session = data;
  if (data.status === 'expired') {
    setupState.errorMessage = 'This QR link has expired. Open a new one on your computer.';
  }
  return data;
}

function bindStep2Handlers() {
  const describeInput = document.getElementById('setup-describe-input');
  describeInput?.addEventListener('input', (e) => {
    setupState.diagramDescribeText = e.target.value;
  });

  document.getElementById('setup-describe-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const parsed = parseDiagramDescription(setupState.diagramDescribeText);
    if (parsed === null) {
      showSetupToast('Try formats like 5x1, 4x3, or 3, 2, 2, 2', true);
      return;
    }
    setupState.userEditedLayout = true;
    setupState.diagramRowSpecs = buildRowsFromCounts(parsed, setupState.compartmentType);
    setupState.selectedSlotKey = null;
    render();
  });

  document.querySelectorAll('[data-quick-diagram-idx]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const idx = Number(btn.getAttribute('data-quick-diagram-idx'));
      const preset = DIAGRAM_QUICK_PRESETS[idx];
      if (!preset) return;
      setupState.userEditedLayout = true;
      setupState.diagramRowSpecs = buildRowsFromCounts(preset.rows, setupState.compartmentType);
      setupState.diagramDescribeText = preset.label.replace('×', 'x');
      setupState.selectedSlotKey = null;
      render();
    });
  });

  document.querySelectorAll('[data-comp-label]').forEach((btn) => {
    btn.addEventListener('click', () => {
      setupState.userEditedLayout = true;
      const nextLabel = btn.getAttribute('data-comp-label') || 'Drawer';
      const nextType = btn.getAttribute('data-comp-type') || 'drawer';
      setupState.compartmentLabel = nextLabel;
      setupState.compartmentType = nextType;
      setupState.diagramRowSpecs.forEach((row) => {
        row.slots.forEach((s) => {
          s.location_type = nextType;
        });
      });
      render();
    });
  });

  document.getElementById('setup-add-row-btn')?.addEventListener('click', () => {
    if (setupState.diagramRowSpecs.length >= 12) return;
    setupState.userEditedLayout = true;
    const lastCols = setupState.diagramRowSpecs.length > 0
      ? setupState.diagramRowSpecs[setupState.diagramRowSpecs.length - 1].cols
      : 1;
    setupState.diagramRowSpecs.push({
      cols: lastCols,
      slots: Array.from({ length: lastCols }, () => makeSlotSpec(setupState.compartmentType, '', false)),
    });
    render();
  });

  document.querySelectorAll('[data-row-idx][data-row-cols]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const rIdx = Number(btn.getAttribute('data-row-idx'));
      const nextCols = Math.max(1, Math.min(8, Number(btn.getAttribute('data-row-cols')) || 1));
      const row = setupState.diagramRowSpecs[rIdx];
      if (!row || row.cols === nextCols) return;
      setupState.userEditedLayout = true;
      const kept = row.slots.slice(0, nextCols);
      while (kept.length < nextCols) {
        kept.push(makeSlotSpec(setupState.compartmentType, '', false));
      }
      row.cols = nextCols;
      row.slots = kept;
      if (setupState.selectedSlotKey && !findSlotByKey(setupState.selectedSlotKey)) {
        setupState.selectedSlotKey = null;
      }
      render();
    });
  });

  document.querySelectorAll('[data-remove-row-idx]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const rIdx = Number(btn.getAttribute('data-remove-row-idx'));
      if (rIdx < 0 || rIdx >= setupState.diagramRowSpecs.length) return;
      setupState.userEditedLayout = true;
      setupState.diagramRowSpecs.splice(rIdx, 1);
      if (setupState.selectedSlotKey && !findSlotByKey(setupState.selectedSlotKey)) {
        setupState.selectedSlotKey = null;
      }
      render();
    });
  });

  bindDiagramSlotSelection();

  document.getElementById('setup-deselect-slot-btn')?.addEventListener('click', () => {
    setupState.selectedSlotKey = null;
    render();
  });

  document.getElementById('setup-slot-name-input')?.addEventListener('input', (e) => {
    const found = findSlotByKey(setupState.selectedSlotKey);
    if (!found) return;
    found.slot.name = e.target.value;
    updateDiagramVisualInPlace();
  });

  document.querySelectorAll('[data-slot-type]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const found = findSlotByKey(setupState.selectedSlotKey);
      if (!found) return;
      found.slot.location_type = btn.getAttribute('data-slot-type') || 'drawer';
      render();
    });
  });

  document.getElementById('setup-toggle-slot-empty-btn')?.addEventListener('click', () => {
    const found = findSlotByKey(setupState.selectedSlotKey);
    if (!found) return;
    found.slot.empty = !found.slot.empty;
    render();
  });
}

async function selectDrawerIndex(nextIdx) {
  const drawers = getCaptureTargets();
  if (!drawers.length) return;
  const clamped = Math.max(0, Math.min(drawers.length - 1, nextIdx));
  setupState.currentDrawerIdx = clamped;
  setupState.renamingDrawer = false;
  setupState.jumpPickerOpen = false;
  render();
  const target = drawers[clamped];
  const allDrawers = setupState.session?.drawers || [];
  const fullIdx = target ? allDrawers.findIndex((d) => Number(d.id) === Number(target.id)) : clamped;
  const progressIdx = fullIdx >= 0 ? fullIdx : clamped;
  try {
    await apiJson(`/api/v1/unit-setup/sessions/${encodeURIComponent(token)}/progress`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ current_drawer_index: progressIdx, status: 'capturing_drawers' }),
    });
  } catch {
    // Non-fatal progress sync error
  }
}

function bindStep3Handlers() {
  document.getElementById('setup-jump-toggle-btn')?.addEventListener('click', () => {
    setupState.jumpPickerOpen = !setupState.jumpPickerOpen;
    render();
  });
  document.getElementById('setup-jump-close-btn')?.addEventListener('click', () => {
    setupState.jumpPickerOpen = false;
    render();
  });

  document.getElementById('setup-filter-labeled-btn')?.addEventListener('click', () => {
    setupState.labeledOnly = true;
    setupState.currentDrawerIdx = 0;
    render();
  });
  document.getElementById('setup-filter-all-btn')?.addEventListener('click', () => {
    setupState.labeledOnly = false;
    setupState.currentDrawerIdx = 0;
    render();
  });

  document.querySelectorAll('[data-drawer-idx]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const idx = Number(btn.getAttribute('data-drawer-idx'));
      selectDrawerIndex(idx);
    });
  });

  document.getElementById('setup-start-live-cam-btn')?.addEventListener('click', startLiveCamera);

  document.getElementById('setup-retake-last-btn')?.addEventListener('click', () => {
    const drawers = getCaptureTargets();
    const drawer = drawers[setupState.currentDrawerIdx];
    retakeLastPhoto(drawer);
  });

  document.querySelectorAll('[data-retry-upload]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const localId = Number(btn.getAttribute('data-retry-upload'));
      const failed = setupState.pendingUploads.find((u) => u.localId === localId);
      if (!failed || !failed.rawFile) return;
      setupState.pendingUploads = setupState.pendingUploads.filter((u) => u.localId !== localId);
      void enqueueDrawerUpload(failed.drawerId, failed.rawFile, failed.previewUrl || null, Boolean(failed.alreadyCompressed));
    });
  });

  document.querySelectorAll('[data-dismiss-upload]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const localId = Number(btn.getAttribute('data-dismiss-upload'));
      const dismissed = setupState.pendingUploads.find((u) => u.localId === localId);
      const dismissedBlob = (dismissed?.previewUrl && String(dismissed.previewUrl).startsWith('blob:')) ? dismissed.previewUrl : '';
      setupState.pendingUploads = setupState.pendingUploads.filter((u) => u.localId !== localId);
      if (dismissedBlob) {
        for (const stack of Object.values(setupState.shotStacks)) {
          for (const shot of stack) {
            if (shot.localId === localId && shot.previewUrl === dismissedBlob) {
              shot.previewUrl = '';
            }
          }
        }
        if (setupState.lastSnapPreview === dismissedBlob) {
          setupState.lastSnapPreview = '';
        }
        try { URL.revokeObjectURL(dismissedBlob); } catch {}
      }
      render();
    });
  });

  document.getElementById('setup-rename-toggle-btn')?.addEventListener('click', () => {
    setupState.renamingDrawer = !setupState.renamingDrawer;
    render();
    if (setupState.renamingDrawer) {
      const input = document.getElementById('setup-rename-input');
      input?.focus();
      input?.select();
    }
  });

  document.getElementById('setup-rename-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const drawers = getCaptureTargets();
    const drawer = drawers[setupState.currentDrawerIdx];
    const nextName = (document.getElementById('setup-rename-input')?.value || '').trim();
    if (!drawer || !nextName) return;
    try {
      await apiJson(`/api/v1/locations/${drawer.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: nextName }),
      });
      setupState.renamingDrawer = false;
      await refreshSession();
      showSetupToast(drawer.isSingleContainer ? 'Renamed' : 'Drawer renamed');
      render();
    } catch (err) {
      showSetupToast(err.message || 'Could not rename', true);
    }
  });

  const handleDrawerFiles = (e) => {
    const files = Array.from(e.target?.files || []).filter(Boolean);
    if (e.target) e.target.value = '';
    const drawers = getCaptureTargets();
    const drawer = drawers[setupState.currentDrawerIdx];
    if (!files.length || !drawer) return;
    for (const file of files) {
      enqueueDrawerUpload(drawer.id, file);
    }
  };
  document.getElementById('setup-drawer-camera')?.addEventListener('change', handleDrawerFiles);
  document.getElementById('setup-drawer-gallery')?.addEventListener('change', handleDrawerFiles);

  document.querySelectorAll('[data-delete-photo-id]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const photoId = Number(btn.getAttribute('data-delete-photo-id'));
      const drawers = getCaptureTargets();
      const drawer = drawers[setupState.currentDrawerIdx];
      if (!drawer || !photoId) return;
      try {
        const res = await fetchWithTimeout(`/api/v1/locations/${drawer.id}/photos/${photoId}`, { method: 'DELETE' }, 15000);
        if (!res.ok) throw new Error('Could not delete photo');
        await refreshSession();
        showSetupToast('Photo removed');
        render();
      } catch (err) {
        showSetupToast(err.message || 'Could not delete photo', true);
      }
    });
  });
}

function bindStep4Handlers() {
  document.getElementById('setup-back-to-drawers-btn')?.addEventListener('click', async () => {
    setupState.step = 3;
    try {
      await apiJson(`/api/v1/unit-setup/sessions/${encodeURIComponent(token)}/progress`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: 'capturing_drawers' }),
      });
    } catch {}
    render();
  });
}

async function finishToComputer() {
  if (getActiveUploadingCount() > 0) {
    showSetupToast('Waiting for remaining photos to finish uploading…');
    return;
  }
  stopLiveCamera();
  try {
    const updated = await apiJson(`/api/v1/unit-setup/sessions/${encodeURIComponent(token)}/progress`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: 'ready_for_review' }),
    });
    setupState.session = updated;
    setupState.step = 4;
    render();
  } catch (err) {
    showSetupToast(err.message || 'Could not finish setup', true);
  }
}

function bindFooterHandlers() {
  document.getElementById('setup-step1-next-btn')?.addEventListener('click', () => {
    const cleanName = (setupState.unitName || '').trim();
    if (!cleanName) {
      showSetupToast('Please enter a name for this storage unit', true);
      document.getElementById('setup-unit-name')?.focus();
      return;
    }
    setupState.step = 2;
    render();
  });

  document.getElementById('setup-step2-back-btn')?.addEventListener('click', () => {
    if (setupState.creatingUnit) return;
    setupState.step = 1;
    render();
  });

  document.getElementById('setup-create-unit-btn')?.addEventListener('click', async () => {
    const cleanName = (setupState.unitName || '').trim();
    if (!cleanName) {
      showSetupToast('Please enter a name for this storage unit', true);
      setupState.step = 1;
      render();
      document.getElementById('setup-unit-name')?.focus();
      return;
    }
    const layout = computeDiagramLayout(
      setupState.diagramRowSpecs,
      setupState.compartmentLabel,
      setupState.compartmentType
    );
    if (layout.lcmOverflow) {
      showSetupToast('Adjust row widths so they align within 26 columns', true);
      return;
    }
    if (setupState.creatingUnit) return;
    setupState.creatingUnit = true;
    render();
    try {
      const created = await apiJson(`/api/v1/unit-setup/sessions/${encodeURIComponent(token)}/unit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: cleanName,
          label: (setupState.unitLabel || '').trim().slice(0, 40) || null,
          unit_kind: setupState.unitKind,
          compartment_count: layout.apiSlots.length,
          compartment_label: setupState.compartmentLabel,
          compartment_type: setupState.compartmentType,
          grid_rows: layout.gridRows > 0 ? layout.gridRows : null,
          grid_cols: layout.gridCols > 0 ? layout.gridCols : 1,
          slots: layout.apiSlots,
        }),
      });
      setupState.session = created;

      if (setupState.pendingExteriorFile && created?.unit_id) {
        try {
          await uploadPhotoToLocation(created.unit_id, setupState.pendingExteriorFile, 'container');
          if (setupState.pendingExteriorPreview && setupState.pendingExteriorPreview.startsWith('blob:')) {
            try { URL.revokeObjectURL(setupState.pendingExteriorPreview); } catch {}
          }
          setupState.pendingExteriorFile = null;
          setupState.pendingExteriorPreview = '';
          await refreshSession();
        } catch {
          showSetupToast('Unit created, but exterior photo upload failed', true);
        }
      }

      setupState.step = 3;
      setupState.currentDrawerIdx = 0;
      showSetupToast(`Created "${cleanName}"`);
    } catch (err) {
      showSetupToast(err.message || 'Could not create unit', true);
    } finally {
      setupState.creatingUnit = false;
      render();
    }
  });

  document.getElementById('setup-prev-drawer-btn')?.addEventListener('click', () => {
    selectDrawerIndex(setupState.currentDrawerIdx - 1);
  });

  document.getElementById('setup-next-drawer-btn')?.addEventListener('click', () => {
    selectDrawerIndex(setupState.currentDrawerIdx + 1);
  });

  document.getElementById('setup-finish-drawers-btn')?.addEventListener('click', finishToComputer);
}

function revokeAllSetupBlobUrls() {
  const urls = new Set();
  const collect = (val) => {
    if (val && String(val).startsWith('blob:')) {
      urls.add(val);
    }
  };
  collect(setupState.pendingExteriorPreview);
  if (setupState.pendingExteriorPreview && String(setupState.pendingExteriorPreview).startsWith('blob:')) {
    setupState.pendingExteriorPreview = '';
  }
  collect(setupState.lastSnapPreview);
  if (setupState.lastSnapPreview && String(setupState.lastSnapPreview).startsWith('blob:')) {
    setupState.lastSnapPreview = '';
  }
  for (const entry of setupState.pendingUploads) {
    collect(entry?.previewUrl);
    if (entry?.previewUrl && String(entry.previewUrl).startsWith('blob:')) {
      entry.previewUrl = '';
    }
  }
  for (const stack of Object.values(setupState.shotStacks)) {
    for (const shot of stack) {
      collect(shot?.previewUrl);
      if (shot?.previewUrl && String(shot.previewUrl).startsWith('blob:')) {
        shot.previewUrl = '';
      }
    }
  }
  for (const url of urls) {
    try { URL.revokeObjectURL(url); } catch {}
  }
}

function bindGlobalHeaderControls() {
  document.getElementById('setup-finish-early-btn')?.addEventListener('click', finishToComputer);
  document.getElementById('setup-theme-btn')?.addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try {
      localStorage.setItem('wims_theme_pref', next);
    } catch {}
  });
  window.addEventListener('pagehide', () => {
    stopLiveCamera();
    revokeAllSetupBlobUrls();
  });
}

async function init() {
  bindGlobalHeaderControls();
  if (!token) {
    const active = await fetchActiveSetupSession();
    if (active && isSafeHttpUrl(active.mobile_url)) {
      window.location.replace(active.mobile_url);
      return;
    }
    setupState.errorMessage = 'Missing setup token. Scan the QR code on your computer screen.';
    render();
    return;
  }

  try {
    const data = await apiJson(`/api/v1/unit-setup/sessions/${encodeURIComponent(token)}/connect`, {
      method: 'POST',
    });
    setupState.session = data;

    if (data.status === 'expired') {
      const active = await fetchActiveSetupSession();
      if (active && active.token !== token && isSafeHttpUrl(active.mobile_url)) {
        window.location.replace(active.mobile_url);
        return;
      }
      setupState.errorMessage = 'This setup QR code has expired. Generate a new one on your computer.';
      render();
      return;
    }

    if (data.status === 'ready_for_review' || data.status === 'completed') {
      setupState.step = 4;
    } else if (data.unit_id) {
      const drawers = data.drawers || [];
      const anyDrawerPhotos = drawers.some((d) => Number(d.photo_count) > 0);
      if (data.status === 'capturing_drawers') {
        setupState.existingContainerMode = true;
        setupState.labeledOnly = false;
        setupState.step = 3;
        setupState.currentDrawerIdx = Math.min(Math.max(0, data.current_drawer_index || 0), Math.max(0, getCaptureTargets().length - 1));
      } else if (anyDrawerPhotos || data.unit?.container_photo) {
        setupState.step = drawers.length > 0 ? 3 : 2;
        setupState.currentDrawerIdx = Math.min(Math.max(0, data.current_drawer_index || 0), Math.max(0, drawers.length - 1));
      } else {
        setupState.step = 2;
      }
    } else {
      setupState.step = 1;
    }
  } catch (err) {
    if (err?.status === 404 || err?.status === 410) {
      const active = await fetchActiveSetupSession();
      if (active && active.token !== token && isSafeHttpUrl(active.mobile_url)) {
        window.location.replace(active.mobile_url);
        return;
      }
    }
    setupState.errorMessage = err.message || 'This setup link is invalid or has expired.';
  }
  render();
}

function syncOfflineBanner() {
  const banner = document.getElementById('offline-banner');
  if (!banner) return;
  const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
  banner.hidden = !offline;
}

if (typeof window !== 'undefined') {
  syncOfflineBanner();
  window.addEventListener('offline', syncOfflineBanner);
  window.addEventListener('online', syncOfflineBanner);
}

init();
