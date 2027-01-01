/**
 * Shared View Helpers, Breadcrumbs, More-Menu Builders, Parts/Notes Formatters & Item Photo Helpers
 */
import { apiPatch, apiPost } from './api.js';
import { dataArgsAttr, escapeHtml, sanitizePhotoUrl, showToast } from './dom.js';
import { getRegisteredAction } from './events.js';
import { lucideIcon } from './icons.js';
import { openPhotoEditorModal } from './photo-editor.js';
import { formatBytes } from './shared-utils.js';

let _containerGridRenderer = null;
export function registerContainerGridRenderer(fn) {
  _containerGridRenderer = fn;
}
function renderContainerGridHtml(unit, options = {}) {
  return typeof _containerGridRenderer === 'function' ? _containerGridRenderer(unit, options) : '';
}
import { loadAllData, saveJsonStorage, state, UNASSIGNED_ROOM_LABEL } from './state.js';
import { getLocType } from './state.js';

export const itemQtySyncState = new Map();

export const MENU_DIVIDER = '<div class="unit-more-divider" role="separator"></div>';

export function invokeRegisteredAction(actionName, args, event, el) {
  const fn = getRegisteredAction(actionName);
  if (typeof fn !== 'function') return undefined;
  if (args === null || args === undefined) return fn(event, el);
  if (Array.isArray(args)) return fn(...args, event, el);
  return fn(args, event, el);
}

export function menuItem(icon, label, actionName, actionArgs = null, danger = false) {
  return `<button type="button" class="unit-more-item${danger ? ' danger' : ''}" role="menuitem" data-action="runUnitMoreAction" ${dataArgsAttr([actionName, actionArgs])}>${lucideIcon(icon, '', 15)}<span>${escapeHtml(label)}</span></button>`;
}

export function renderHeaderMoreMenu(ariaLabel, items) {
  return `
    <div class="unit-more-wrap">
      <button
        type="button"
        id="unit-more-btn"
        class="btn btn-secondary btn-sm unit-more-btn"
        aria-haspopup="menu"
        aria-expanded="false"
        aria-label="${escapeHtml(ariaLabel)}"
        title="${escapeHtml(ariaLabel)}"
        data-action="toggleUnitMoreMenu"
      >${lucideIcon('moreHorizontal', '', 16)}</button>
      <div
        id="unit-more-menu"
        class="unit-more-menu"
        role="menu"
        aria-labelledby="unit-more-btn"
        data-keydown-action="handleUnitMoreKeydown"
        hidden
      >
        ${items.filter(Boolean).join('')}
      </div>
    </div>
  `;
}

export function renderStickyContextBar(crumbs, rightActionsHtml = '') {
  return `
    <div class="sticky-context-bar no-print">
      <div class="context-crumbs">
        <button type="button" class="context-back-btn" data-action="handleGlobalBack">
          ${lucideIcon('arrowLeft', 'context-back-icon', 15)}
          <span>Back</span>
        </button>
        <button type="button" class="context-crumb-link" data-action="navToHome">Spaces</button>
        ${crumbs.map((crumb, idx) => {
    const isLast = idx === crumbs.length - 1;
    return `
            <span class="context-sep" aria-hidden="true">${lucideIcon('chevronRight', 'context-sep-icon', 14)}</span>
            ${isLast || !crumb.action
        ? `<span class="context-crumb-current">${escapeHtml(crumb.label)}</span>`
        : `<button type="button" class="context-crumb-link" data-action="${escapeHtml(crumb.action)}" ${crumb.args ? dataArgsAttr(crumb.args) : ''}>${escapeHtml(crumb.label)}</button>`
      }
          `;
  }).join('')}
      </div>
      ${rightActionsHtml ? `<div class="context-actions">${rightActionsHtml}</div>` : ''}
    </div>
  `;
}

export function editExistingPhoto({ kind, id, photoUrl, title = 'Crop & Rotate' }) {
  const safeUrl = sanitizePhotoUrl(photoUrl);
  if (!safeUrl || !id) return;
  openPhotoEditorModal({
    imageUrl: safeUrl,
    title,
    onApply: async (uploaded) => {
      if (kind === 'item') {
        await apiPatch(`/api/v1/items/${id}`, { item_photo: uploaded.original_path }, 'Could not update photo.');
      } else {
        const body = kind === 'spot' ? { context_photo: uploaded.original_path } : { container_photo: uploaded.original_path };
        await apiPatch(`/api/v1/locations/${id}`, body, 'Could not update photo.');
      }
      showToast('Photo updated!');
      await loadAllData();
    },
  });
}


export function toSentenceCase(str) {
  if (!str || typeof str !== 'string') return '';
  const trimmed = str.trim();
  if (!trimmed) return '';
  return trimmed.charAt(0).toUpperCase() + trimmed.slice(1).toLowerCase();
}


export function renderCabinetHighlightVisual(unit, drawer, options = {}) {
  const { compact = false, interactive = true } = options;
  const unitPhoto = sanitizePhotoUrl((unit && (unit.container_photo || unit.context_photo)) || '');
  const hasGrid = Boolean(unit && Number(unit.grid_rows) > 0 && Number(unit.grid_cols) > 0);
  const r0 = Number(drawer?.grid_row) || 0;
  const c0 = Number(drawer?.grid_col) || 0;
  const rs = Math.max(1, Number(drawer?.grid_row_span) || 1);
  const cs = Math.max(1, Number(drawer?.grid_col_span) || 1);
  const hasPlacement = hasGrid && r0 >= 1 && c0 >= 1;

  if (unitPhoto && hasPlacement) {
    const rows = Number(unit.grid_rows);
    const cols = Number(unit.grid_cols);
    const topPct = (((r0 - 1) / rows) * 100).toFixed(2);
    const heightPct = ((rs / rows) * 100).toFixed(2);
    const leftPct = (((c0 - 1) / cols) * 100).toFixed(2);
    const widthPct = ((cs / cols) * 100).toFixed(2);
    const safeUnitId = Number(unit.id);
    const safeDrawerId = Number(drawer.id);
    if (!interactive) {
      return `
        <div class="cabinet-highlight-frame is-static ${compact ? 'is-compact' : ''}">
          <div class="cabinet-highlight-media">
            <img src="${escapeHtml(unitPhoto)}" alt="${escapeHtml(unit.name)}">
            <div
              class="cabinet-highlight-box"
              style="top: ${topPct}%; height: ${heightPct}%; left: ${leftPct}%; width: ${widthPct}%;"
              aria-hidden="true"
            ></div>
          </div>
        </div>
      `;
    }
    return `
      <div
        class="cabinet-highlight-frame ${compact ? 'is-compact' : ''}"
        role="button"
        tabindex="0"
        aria-label="Locate ${escapeHtml(drawer.name)} in ${escapeHtml(unit.name)}"
        title="Where ${escapeHtml(drawer.name)} sits in ${escapeHtml(unit.name)}"
        data-action="locateDrawerInUnit"
        ${dataArgsAttr([safeUnitId, safeDrawerId])}
      >
        <div class="cabinet-highlight-media">
          <img src="${escapeHtml(unitPhoto)}" alt="${escapeHtml(unit.name)}">
          <div
            class="cabinet-highlight-box"
            style="top: ${topPct}%; height: ${heightPct}%; left: ${leftPct}%; width: ${widthPct}%;"
            aria-hidden="true"
          ></div>
        </div>
      </div>
    `;
  }

  if (unitPhoto) {
    return `
      <button
        type="button"
        class="place-hero-thumb-btn img-lightbox-btn"
        aria-label="View full-size photo of ${escapeHtml(unit ? unit.name : 'Cabinet')}"
        title="${escapeHtml(unit ? unit.name : 'Cabinet')}"
        data-action="openLightbox"
        ${dataArgsAttr([unitPhoto, unit ? unit.name : 'Cabinet'])}
      >
        <img
          class="place-hero-thumb ${compact ? 'drawer-hero-cabinet-thumb' : ''}"
          src="${escapeHtml(unitPhoto)}"
          alt="${escapeHtml(unit ? unit.name : 'Cabinet')}"
        >
      </button>
    `;
  }

  if (hasGrid && drawer) {
    return `
      <div
        class="drawer-hero-grid-thumb"
        role="button"
        tabindex="0"
        aria-label="Locate ${escapeHtml(drawer.name)} in ${escapeHtml(unit.name)}"
        title="Where ${escapeHtml(drawer.name)} sits in ${escapeHtml(unit.name)}"
        data-action="locateDrawerInUnit"
        ${dataArgsAttr([Number(unit.id), Number(drawer.id)])}
      >
        ${renderContainerGridHtml(unit, { highlightDrawerId: Number(drawer.id), diagram: true, staticDiagram: true })}
      </div>
    `;
  }

  return '';
}

export function getDrawerPhotosList(drawer) {
  const list = [];
  const seen = new Set();
  const rawPhotos = Array.isArray(drawer?.photos) ? drawer.photos : [];
  const primarySafe = sanitizePhotoUrl(drawer?.container_photo || '');

  if (primarySafe) {
    const matched = rawPhotos.find(p => sanitizePhotoUrl(p.photo_path || '') === primarySafe);
    seen.add(primarySafe);
    list.push({
      id: matched ? matched.id : null,
      url: primarySafe,
      thumb: matched ? (sanitizePhotoUrl(matched.thumbnail_path || '') || primarySafe) : primarySafe,
      caption: (matched && matched.caption) || drawer?.name || 'Photo',
    });
  }

  for (const p of rawPhotos) {
    const safe = sanitizePhotoUrl(p.photo_path || '');
    if (safe && !seen.has(safe)) {
      seen.add(safe);
      list.push({
        id: p.id,
        url: safe,
        thumb: sanitizePhotoUrl(p.thumbnail_path || '') || safe,
        caption: p.caption || drawer?.name,
      });
    }
  }

  const contextSafe = sanitizePhotoUrl(drawer?.context_photo || '');
  if (contextSafe && !seen.has(contextSafe)) {
    seen.add(contextSafe);
    list.push({ id: null, url: contextSafe, thumb: contextSafe, caption: drawer?.name || 'Photo' });
  }
  return list;
}


export async function findAndImportItemPhoto(itemId) {
  showToast('Searching for part photo...');
  try {
    await apiPost(`/api/v1/items/${itemId}/find-image`, {}, 'No matching photo found online.', { timeoutMs: 120000 });
    showToast('Imported part photo!');
    await loadAllData();
  } catch (err) {
    showToast(err.message || 'No matching photo found online.', 'error');
  }
}

export function buildLocationBreadcrumbs(hier, currentLocId = null) {
  const crumbs = [];
  if (hier.isNeedsHome) {
    crumbs.push({ label: UNASSIGNED_ROOM_LABEL, action: 'navToNeedsHome', args: [true] });
  }
  const trail = Array.isArray(hier.trail) ? hier.trail : [];
  for (const node of trail) {
    const nid = Number(node.id);
    if (currentLocId !== null && nid === Number(currentLocId)) {
      crumbs.push({ label: node.name });
      continue;
    }
    const nt = getLocType(node);
    if (nt === 'room' || nt === 'site') {
      crumbs.push({ label: node.name, action: 'navToRoom', args: [nid, true] });
    } else if (nt === 'container' || (hier.unit && nid === Number(hier.unit.id))) {
      crumbs.push({ label: node.name, action: 'navToStorageUnit', args: [nid, true] });
    } else {
      crumbs.push({ label: node.name, action: 'navToDrawer', args: [nid, true] });
    }
  }
  return crumbs;
}


export { formatBytes };


export function parsePartBulletLine(rawLine) {
  let line = String(rawLine || '').trim().replace(/^(?:[•\-*]|\d+[\.\)])\s*/, '').trim();
  if (!line) return null;

  let qty = 1;
  const qtyMatch = line.match(/^(\d+)\s*[xX]\s+(.*)$/);
  if (qtyMatch) {
    qty = Math.max(1, parseInt(qtyMatch[1], 10) || 1);
    line = qtyMatch[2].trim();
  }

  let specs = '';
  if (line.includes(' — ')) {
    const [head, tail] = line.split(' — ', 2);
    if (head.trim()) {
      line = head.trim();
      specs = (tail || '').trim();
    }
  }

  let partNumber = '';
  const pnMatch = line.match(/\[([^\]]+)\]\s*$/);
  if (pnMatch) {
    partNumber = pnMatch[1].trim();
    line = line.slice(0, pnMatch.index).trim();
  }

  if (!line) return null;
  return { qty, name: line, partNumber, specs };
}

export function parseItemDescriptionAndParts(description) {
  const raw = String(description || '');
  if (!raw.trim()) {
    return { parts: [], otherNotes: '', hasPartsHeader: false };
  }

  const lines = raw.split(/\r?\n/);
  const headerIdx = lines.findIndex(l => /^parts\s+list\s*:/i.test(l.trim()));
  if (headerIdx === -1) {
    return { parts: [], otherNotes: raw.trim(), hasPartsHeader: false };
  }

  const beforeLines = lines.slice(0, headerIdx);
  const parts = [];
  const afterLines = [];
  let inParts = true;

  for (let i = headerIdx + 1; i < lines.length; i++) {
    const trimmed = lines[i].trim();
    if (inParts) {
      if (!trimmed) {
        continue;
      }
      if (/^notes\s*:/i.test(trimmed)) {
        inParts = false;
        const remainder = trimmed.replace(/^notes\s*:\s*/i, '').trim();
        if (remainder) afterLines.push(remainder);
        continue;
      }
      const parsed = parsePartBulletLine(trimmed);
      if (parsed) {
        parts.push(parsed);
      } else {
        inParts = false;
        afterLines.push(lines[i]);
      }
    } else {
      afterLines.push(lines[i]);
    }
  }

  const otherNotes = [...beforeLines, ...afterLines].join('\n').trim();
  return { parts, otherNotes, hasPartsHeader: true };
}


function linkifyNoteText(raw) {
  const str = String(raw || '');
  const urlRe = /https?:\/\/[^\s<>"']+/gi;
  let out = '';
  let lastIdx = 0;
  let match;
  while ((match = urlRe.exec(str)) !== null) {
    out += escapeHtml(str.slice(lastIdx, match.index));
    let url = match[0];
    let trailing = '';
    while (/[.,);!?]$/.test(url)) {
      trailing = url.slice(-1) + trailing;
      url = url.slice(0, -1);
    }
    const safeHref = escapeHtml(url);
    out += `<a class="item-note-link" href="${safeHref}" target="_blank" rel="noopener noreferrer">${safeHref}</a>${escapeHtml(trailing)}`;
    lastIdx = match.index + match[0].length;
  }
  out += escapeHtml(str.slice(lastIdx));
  return out;
}

const NOTE_SECTION_HEADINGS = new Set([
  'specs',
  'use case',
  'setup & usage',
  'links',
  'reference links',
]);

export function renderItemNotesSection(item) {
  if (!item.description || !item.description.trim()) return '';
  const parsed = parseItemDescriptionAndParts(item.description);
  const text = parsed.hasPartsHeader ? parsed.otherNotes : item.description.trim();
  if (!text) return '';

  if (text.includes('•') || text.includes('\n')) {
    const lines = text.split(/[•\n]/).map(l => l.trim()).filter(Boolean);
    const kvRows = [];
    const plainLines = [];

    for (const line of lines) {
      const isUrlLine = /^https?:\/\//i.test(line);
      const idx = isUrlLine ? -1 : line.indexOf(':');
      if (idx > 0 && idx < 36) {
        const k = line.slice(0, idx).trim();
        const v = line.slice(idx + 1).trim();
        if (v) {
          kvRows.push({ k, v });
        } else {
          plainLines.push({ text: k, isHeading: NOTE_SECTION_HEADINGS.has(k.toLowerCase()) });
        }
      } else {
        plainLines.push({ text: line, isHeading: NOTE_SECTION_HEADINGS.has(line.toLowerCase()) });
      }
    }

    return `
      <div class="detail-section">
        <h2 class="detail-section-title">Notes</h2>
        ${kvRows.length > 0 ? `
          <dl class="specs-parsed-grid">
            ${kvRows.map(r => `
              <div class="spec-parsed-row">
                <dt class="spec-parsed-k">${escapeHtml(r.k)}</dt>
                <dd class="spec-parsed-v">${linkifyNoteText(r.v)}</dd>
              </div>
            `).join('')}
          </dl>
        ` : ''}
        ${plainLines.length > 0 ? `
          <div class="item-notes-box">
            ${plainLines.map(entry => (
              entry.isHeading
                ? `<p class="item-note-heading">${escapeHtml(entry.text)}</p>`
                : `<p>${linkifyNoteText(entry.text)}</p>`
            )).join('')}
          </div>
        ` : ''}
      </div>
    `;
  }

  return `
    <div class="detail-section">
      <span class="detail-section-title">Notes</span>
      <div class="item-notes-box">${linkifyNoteText(text)}</div>
    </div>
  `;
}

export const expandedSubBoxIds = new Set();

export function expandSubBox(boxId) {
  if (boxId) expandedSubBoxIds.add(Number(boxId));
}

export async function ensureRoomExists(roomName, emoji = '🏠') {
  const existing = state.namedRooms.find(r => r.name.trim().toLowerCase() === roomName.trim().toLowerCase());
  if (existing) return existing;

  const created = await apiPost(
    '/api/v1/locations',
    { name: roomName.trim(), location_type: 'room' },
    'Could not create room.'
  );
  state.roomEmojis[created.id] = emoji;
  state.roomEmojis[created.name.toLowerCase()] = emoji;
  saveJsonStorage('wims_room_emojis', state.roomEmojis);
  return created;
}

