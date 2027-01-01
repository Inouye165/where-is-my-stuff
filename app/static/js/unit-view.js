/**
 * Room View, Storage Unit View, Unit Quick Search, Grid Zoom & Global View Options
 */
import { apiDelete, apiPatch } from './api.js';
import { markModalClean } from './unsaved-guard.js';
import {
  closeModal,
  confirmAction,
  dataArgsAttr,
  escapeHtml,
  pluralize,
  sanitizePhotoUrl,
  showToast,
  withSubmitLock
} from './dom.js';
import { renderDrawerCard, renderExpandableSubBoxCard, scheduleSyncAllSlotCarousels } from './drawer-view.js';
import { renderItemCard } from './catalog-view.js';
import { formatSlotCoord, isInlineGridEditing, mountInlineGridDesigner, renderContainerGridHtml, renderInlineGridDesignerHtml } from './grid-designer.js';
import { getRoomIconName, lucideIcon } from './icons.js';
import { renderMobileFindView, renderMobileStorageUnitView, shouldUseMobileCompanion } from './mobile-views.js';
import { openEditStorageModal } from './item-storage-modals.js';
import { openQuickPhotoModal } from './utility-modals.js';
import { requestPhotoForInput } from './phone-capture.js';
import { locateDrawerInUnit, navToDrawer, navToHome, navToRoom } from './router.js';
import {
  getLocType,
  getQuickMoveRoomChoices,
  getSubtreeItems,
  getUnassignedContainers,
  isUnknownPlaceholder,
  loadAllData,
  saveJsonStorage,
  state,
  UNASSIGNED_ROOM_LABEL
} from './state.js';
import {
  editExistingPhoto,
  invokeRegisteredAction,
  MENU_DIVIDER,
  menuItem,
  renderHeaderMoreMenu,
  renderStickyContextBar,
  toSentenceCase
} from './views-shared.js';

export function runUnitMoreAction(actionName, actionArgs, event, el) {
  closeUnitMoreMenu(false);
  return invokeRegisteredAction(actionName, actionArgs, event, el);
}


export function renderRoomView(roomId) {
  if (shouldUseMobileCompanion()) {
    renderMobileFindView();
    return;
  }
  const room = state.locationMap.get(roomId);
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  workspace.classList.remove('is-home-canvas', 'is-unit-view');
  workspace.scrollTop = 0;

  if (!room) {
    workspace.innerHTML = `<div class="empty-state"><p>Space not found.</p><button class="btn btn-secondary btn-sm" data-action="navToHome">Back to Spaces</button></div>`;
    return;
  }

  const safeRoomId = Number(room.id);
  const children = room.children || [];
  const subRooms = children.filter(c => getLocType(c) === 'room' || getLocType(c) === 'site');
  const isLooseBoxType = (c) => ['box', 'kit', 'bin', 'drawer', 'compartment', 'cubby'].includes(getLocType(c));
  const containers = children.filter(
    c => !subRooms.includes(c) && (getLocType(c) === 'container' || (!isLooseBoxType(c) && c.children && c.children.length > 0))
  );
  const looseBins = children.filter(c => !subRooms.includes(c) && !containers.includes(c));
  const directItems = state.items.filter(i => i.location_id === room.id);
  const roomPhoto = sanitizePhotoUrl(room.context_photo || room.container_photo || '');
  const unassignedCount = getUnassignedContainers().length;
  const roomIconName = getRoomIconName(room);

  const parentRoom = room.parent_id ? state.locationMap.get(room.parent_id) : null;
  const crumbs = [];
  if (parentRoom && !isUnknownPlaceholder(parentRoom)) {
    crumbs.push({ label: parentRoom.name, action: 'navToRoom', args: [Number(parentRoom.id), true] });
  }
  crumbs.push({ label: room.name });

  workspace.innerHTML = `
    <div class="workspace-inner">
      ${renderStickyContextBar(
    crumbs,
    `
          <button type="button" class="btn btn-secondary btn-sm" data-action="openAddItemModal" ${dataArgsAttr([safeRoomId])}>${lucideIcon('package', '', 15)} Add item</button>
          <button type="button" class="btn btn-primary btn-sm" data-action="openUnitSetupWizard" ${dataArgsAttr([safeRoomId])}>+ Add container</button>
          ${renderHeaderMoreMenu('More space actions', [
      menuItem('package', '+ Add box', 'openAddStorageModal', [safeRoomId, 'box', { lockType: true }]),
      menuItem('camera', 'Scan box', 'openRapidEntryModal', [safeRoomId, { saveMode: 'box' }]),
      MENU_DIVIDER,
      menuItem('smartphone', 'Add photos via Phone (QR)', 'scanPhoneForLocation', [safeRoomId]),
      menuItem('camera', roomPhoto ? 'Change space photo' : 'Add space photo', 'openQuickPhotoModal', [{ kind: 'spot', id: safeRoomId, title: 'Add space photo' }]),
      roomPhoto ? menuItem('scissors', 'Crop photo', 'editExistingPhoto', [{ kind: 'spot', id: safeRoomId, photoUrl: roomPhoto, title: 'Edit space photo' }]) : '',
      menuItem('pencil', 'Rename, edit, or move', 'openEditStorageModal', [safeRoomId]),
      menuItem('printer', 'Print QR label', 'openPrintQrModal', [safeRoomId]),
      MENU_DIVIDER,
      menuItem('x', 'Delete space', 'deleteSpaceFromMenu', [safeRoomId], true),
    ])}
        `
  )}

      <div class="place-hero-card room-hero-card">
        <div class="place-hero-left">
          ${roomPhoto
      ? `<button type="button" class="place-hero-thumb-btn" aria-label="View full-size photo of ${escapeHtml(room.name)}" data-action="openLightbox" ${dataArgsAttr([roomPhoto, room.name])}><img class="place-hero-thumb" src="${escapeHtml(roomPhoto)}" alt="${escapeHtml(room.name)}"></button>`
      : `<div class="room-hero-icon-badge">${lucideIcon(roomIconName, '', 26)}</div>`
    }
          <div style="min-width: 0;">
            <h1 class="place-hero-title">${escapeHtml(room.name)}</h1>
            ${room.description ? `<p class="place-hero-sub" style="margin-top: 0.15rem;">${escapeHtml(room.description)}</p>` : ''}
            <div class="home-stats-pills" style="margin-top: 0.45rem;">
              <span class="home-stat-pill">${escapeHtml(pluralize(containers.length, 'container'))}</span>
              <span class="home-stat-pill">${escapeHtml(pluralize(room.total_item_count || 0, 'item'))}</span>
              ${subRooms.length > 0 ? `<span class="home-stat-pill">${escapeHtml(pluralize(subRooms.length, 'sub-space'))}</span>` : ''}
            </div>
          </div>
        </div>

        ${unassignedCount > 0 ? `
          <div class="room-hero-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-action="navToNeedsHome" ${dataArgsAttr([true])}>
              Place unassigned (${unassignedCount})
            </button>
          </div>
        ` : ''}
      </div>

      ${subRooms.length > 0 ? `
        <div class="home-section-hdr">
          <div class="home-section-title-wrap">
            <h2 class="home-section-title">Sub-spaces</h2>
          </div>
        </div>
        <div class="containers-grid">
          ${subRooms.map(sr => {
      const safeSubId = Number(sr.id);
      const subItemCount = sr.total_item_count || 0;
      const subChildCount = (sr.children && sr.children.length) || sr.child_count || 0;
      return `
              <div class="container-card is-rich" role="button" tabindex="0" data-action="navToRoom" ${dataArgsAttr([safeSubId, true])}>
                <div class="container-card-body">
                  <div class="container-card-top">
                    <h3 class="container-card-title">${escapeHtml(sr.name)}</h3>
                    <span class="room-tile-count-badge">${escapeHtml(pluralize(subItemCount, 'item'))}</span>
                  </div>
                  <p class="container-card-meta">${escapeHtml(pluralize(subChildCount, 'container'))}</p>
                </div>
              </div>
            `;
    }).join('')}
        </div>
      ` : ''}

      ${containers.length > 0 ? `
        <div class="home-section-hdr">
          <div class="home-section-title-wrap">
            <h2 class="home-section-title">Storage containers</h2>
          </div>
        </div>
        <div class="containers-grid">
          ${containers.map(c => renderContainerCard(c)).join('')}
        </div>
      ` : ''}

      ${(subRooms.length > 0 || containers.length > 0 || looseBins.length > 0 || directItems.length > 0) ? `
        <div class="home-section-hdr">
          <div class="home-section-title-wrap">
            <h2 class="home-section-title">Loose boxes</h2>
            <span class="home-section-sub">${looseBins.length > 0 ? escapeHtml(`${pluralize(looseBins.length, 'box', 'boxes')} sitting out in ${room.name}`) : 'Boxes & bins not inside a dresser or cabinet'}</span>
          </div>
          <div class="home-section-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-action="openAddStorageModal" ${dataArgsAttr([safeRoomId, 'box', { lockType: true }])}>+ Add box</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="openRapidEntryModal" ${dataArgsAttr([safeRoomId, { saveMode: 'box' }])}>${lucideIcon('camera', '', 15)} Scan box</button>
          </div>
        </div>
        ${looseBins.length > 0 ? `
          <div class="drawers-grid">
            ${looseBins.map(b => renderDrawerCard(b)).join('')}
          </div>
        ` : `
          <div class="loose-boxes-empty-bar">
            <span>No loose boxes in ${escapeHtml(room.name)} yet — add or scan a box sitting on a desk, floor, or beside furniture.</span>
          </div>
        `}
      ` : ''}

      ${directItems.length > 0 ? `
        <div class="home-section-hdr">
          <div class="home-section-title-wrap">
            <h2 class="home-section-title">Loose items in ${escapeHtml(room.name)}</h2>
            <span class="home-section-sub">${escapeHtml(pluralize(directItems.length, 'item'))} not inside a container</span>
          </div>
        </div>
        <div class="items-grid">
          ${directItems.map(item => renderItemCard(item)).join('')}
        </div>
      ` : ''}

      ${subRooms.length === 0 && containers.length === 0 && looseBins.length === 0 && directItems.length === 0 ? `
        <div class="empty-state">
          <h3 class="empty-state-title">${escapeHtml(room.name)} is empty</h3>
          <p class="empty-state-desc">Add a container (like a shelf, dresser, or cabinet), drop a loose box in the room, or log an item.</p>
          <div style="display: flex; gap: 0.6rem; flex-wrap: wrap; justify-content: center;">
            <button type="button" class="btn btn-primary btn-sm" data-action="openUnitSetupWizard" ${dataArgsAttr([safeRoomId])}>+ Add container</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="openAddStorageModal" ${dataArgsAttr([safeRoomId, 'box', { lockType: true }])}>+ Add box</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="openRapidEntryModal" ${dataArgsAttr([safeRoomId, { saveMode: 'box' }])}>${lucideIcon('camera', '', 15)} Scan box</button>
            ${unassignedCount > 0 ? `
              <button type="button" class="btn btn-secondary btn-sm" data-action="navToNeedsHome" ${dataArgsAttr([true])}>
                Place from Needs a home (${unassignedCount})
              </button>
            ` : ''}
          </div>
        </div>
      ` : ''}
    </div>
  `;
  if (looseBins.length > 0) {
    scheduleSyncAllSlotCarousels();
  }
}

function renderContainerCard(container) {
  const safeId = Number(container.id);
  const photo = sanitizePhotoUrl(container.container_photo || container.context_photo || '');
  const drawers = Array.isArray(container.children) ? container.children : [];
  const drawerCount = drawers.length || container.child_count || 0;
  const itemCount = container.total_item_count || 0;
  const quickDrawers = drawers.slice(0, 3);

  return `
    <div class="container-card is-rich" data-action="navToStorageUnit" ${dataArgsAttr([safeId, true])}>
      <div class="container-card-media">
        ${photo ? `
          <img class="container-card-thumb" src="${escapeHtml(photo)}" alt="${escapeHtml(container.name)}" loading="lazy">
        ` : `
          <button
            type="button"
            class="container-card-add-photo"
            data-action="openQuickPhotoModal"
            ${dataArgsAttr([{ kind: 'bin', id: safeId, title: 'Add photo' }])}
            data-stop-propagation
            title="Add photo"
          >
            ${lucideIcon('camera', '', 18)}
            <span>Add photo</span>
          </button>
        `}
      </div>
      <div class="container-card-body">
        <div class="container-card-top">
          <h3 class="container-card-title"><button type="button" class="card-title-btn" data-action="navToStorageUnit" ${dataArgsAttr([safeId, true])} data-stop-propagation>${escapeHtml(container.name)}</button></h3>
          <span class="room-tile-count-badge">${escapeHtml(pluralize(itemCount, 'item'))}</span>
        </div>

        <div class="container-card-counts">
          ${drawerCount > 0 ? `
            <span><strong>${drawerCount}</strong> ${drawerCount === 1 ? 'drawer' : 'drawers'}</span>
            <span>·</span>
          ` : ''}
          <span><strong>${itemCount}</strong> ${itemCount === 1 ? 'item' : 'items'}</span>
        </div>

        ${quickDrawers.length > 0 ? `
          <div class="room-tile-chips">
            ${quickDrawers.map(d => `
              <button
                type="button"
                class="room-container-chip"
                data-action="navToDrawer"
                ${dataArgsAttr([Number(d.id), true])}
                data-stop-propagation
                title="Open ${escapeHtml(d.name)}"
              >
                ${escapeHtml(d.name)}
              </button>
            `).join('')}
            ${drawerCount > 3 ? `<span class="room-container-more">+${drawerCount - 3}</span>` : ''}
          </div>
        ` : (drawerCount === 0 ? `
          <div class="room-tile-chips">
            <button
              type="button"
              class="room-container-chip"
              data-action="convertContainerToLooseBox"
              ${dataArgsAttr([safeId])}
              data-stop-propagation
              title="Move this container to Loose boxes"
            >
              Move to Loose boxes
            </button>
          </div>
        ` : '')}
      </div>
    </div>
  `;
}


let activeUnitViewerId = null;
let unitMoreDocBound = false;

export function closeUnitMoreMenu(returnFocus = false) {
  const menu = document.getElementById('unit-more-menu');
  const btn = document.getElementById('unit-more-btn');
  if (menu) menu.hidden = true;
  if (btn) {
    btn.setAttribute('aria-expanded', 'false');
    if (returnFocus) btn.focus();
  }
}

export function toggleUnitMoreMenu(e) {
  if (e) e.stopPropagation();
  const menu = document.getElementById('unit-more-menu');
  const btn = document.getElementById('unit-more-btn');
  if (!menu || !btn) return;

  const willOpen = menu.hidden;
  menu.hidden = !willOpen;
  btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');

  if (willOpen) {
    const firstItem = menu.querySelector('[role="menuitem"]');
    if (firstItem) firstItem.focus();
  }

  if (!unitMoreDocBound) {
    unitMoreDocBound = true;
    document.addEventListener('click', (evt) => {
      const m = document.getElementById('unit-more-menu');
      const wrap = document.querySelector('.unit-more-wrap');
      if (m && !m.hidden && wrap && !wrap.contains(evt.target)) {
        closeUnitMoreMenu(false);
      }
    });
    document.addEventListener('keydown', (evt) => {
      const m = document.getElementById('unit-more-menu');
      if (evt.key === 'Escape' && m && !m.hidden) {
        evt.preventDefault();
        closeUnitMoreMenu(true);
      }
    });
  }
}

export function handleUnitMoreKeydown(e) {
  const menu = document.getElementById('unit-more-menu');
  if (!menu || menu.hidden) return;
  const items = Array.from(menu.querySelectorAll('[role="menuitem"]'));
  if (items.length === 0) return;

  const idx = items.indexOf(document.activeElement);
  if (e.key === 'ArrowDown') {
    e.preventDefault();
    items[(idx + 1) % items.length].focus();
  } else if (e.key === 'ArrowUp') {
    e.preventDefault();
    items[(idx - 1 + items.length) % items.length].focus();
  } else if (e.key === 'Home') {
    e.preventDefault();
    items[0].focus();
  } else if (e.key === 'End') {
    e.preventDefault();
    items[items.length - 1].focus();
  } else if (e.key === 'Tab') {
    closeUnitMoreMenu(false);
  }
}

export function openUnitPhotoViewer(unitId) {
  const unit = state.locationMap.get(unitId);
  if (!unit) return;
  const photo = sanitizePhotoUrl(unit.container_photo || unit.context_photo || '');
  if (!photo) return;

  activeUnitViewerId = unitId;
  const titleEl = document.getElementById('unit-viewer-title');
  const imgEl = document.getElementById('unit-viewer-img');
  const hotspotsEl = document.getElementById('unit-viewer-hotspots');

  if (titleEl) titleEl.textContent = toSentenceCase(unit.name);
  if (imgEl) imgEl.src = photo;
  if (hotspotsEl) {
    hotspotsEl.style.display = 'none';
    hotspotsEl.innerHTML = '';
  }

  document.getElementById('unit-photo-viewer-modal')?.classList.add('open');
}

export function unitViewerReplacePhoto() {
  if (!activeUnitViewerId) return;
  const id = activeUnitViewerId;
  closeModal('unit-photo-viewer-modal');
  openQuickPhotoModal({ kind: 'bin', id, title: 'Replace photo' });
}

export function unitViewerCropPhoto() {
  if (!activeUnitViewerId) return;
  const unit = state.locationMap.get(activeUnitViewerId);
  const photo = unit ? sanitizePhotoUrl(unit.container_photo || unit.context_photo || '') : '';
  if (!photo) return;
  const id = activeUnitViewerId;
  closeModal('unit-photo-viewer-modal');
  editExistingPhoto({ kind: 'bin', id, photoUrl: photo, title: 'Crop' });
}

export async function unitViewerRemovePhoto() {
  if (!activeUnitViewerId) return;
  const id = activeUnitViewerId;
  const unit = state.locationMap.get(id);
  if (!(await confirmAction(`Remove the cover photo from "${unit ? unit.name : 'this container'}"?`, { title: 'Remove photo?', confirmText: 'Remove' }))) {
    return;
  }
  return withSubmitLock('unit-viewer-remove-btn', 'Removing...', async () => {
    try {
      await apiPatch(`/api/v1/locations/${id}`, { container_photo: null, context_photo: null }, 'Could not remove photo.');
      closeModal('unit-photo-viewer-modal');
      showToast('Photo removed.');
      await loadAllData();
    } catch (err) {
      showToast(err.message || 'Could not remove photo.', 'error');
    }
  });
}

export function openMoveContainerModal(unitId) {
  closeUnitMoreMenu(false);
  const unit = state.locationMap.get(unitId);
  if (!unit) return;
  const idInput = document.getElementById('move-container-id');
  const select = document.getElementById('move-container-room-select');
  if (idInput) idInput.value = String(unitId);
  if (select) {
    const rooms = state.namedRooms.filter((r) => r.id !== unitId);
    select.innerHTML = [
      `<option value="">Needs a home (unassigned)</option>`,
      ...rooms.map(
        (r) => `<option value="${Number(r.id)}" ${unit.parent_id === r.id ? 'selected' : ''}>${escapeHtml(r.name)}</option>`
      ),
    ].join('');
  }
  markModalClean('move-container-modal');
  document.getElementById('move-container-modal')?.classList.add('open');
}

export async function submitMoveContainer() {
  const id = parseInt(document.getElementById('move-container-id')?.value || '0', 10);
  const rawParent = document.getElementById('move-container-room-select')?.value;
  const parentId = rawParent ? parseInt(rawParent, 10) : null;
  if (!id) return;

  return withSubmitLock('move-container-save-btn', 'Moving...', async () => {
    try {
      await apiPatch(`/api/v1/locations/${id}`, { parent_id: parentId }, 'Could not move container.');
      closeModal('move-container-modal', true);
      showToast(parentId ? 'Container attached to space.' : 'Container detached to Loose boxes.');
      await loadAllData();
    } catch (err) {
      showToast(err.message || 'Could not move container.', 'error');
    }
  });
}

export async function detachLocationFromSpace(locationId) {
  closeUnitMoreMenu(false);
  const safeId = Number(locationId);
  if (!safeId) return;
  const loc = state.locationMap.get(safeId);
  try {
    await apiPatch(`/api/v1/locations/${safeId}`, { parent_id: null }, 'Could not detach from space.');
    showToast(`Detached "${loc?.name || 'Container'}" — now in Loose boxes.`);
    await loadAllData();
  } catch (err) {
    showToast(err.message || 'Could not detach from space.', 'error');
  }
}

export async function convertContainerToLooseBox(unitId) {
  closeUnitMoreMenu(false);
  const safeId = Number(unitId);
  if (!safeId) return;
  const unit = state.locationMap.get(safeId);
  if (!unit) return;
  try {
    await apiPatch(`/api/v1/locations/${safeId}`, { location_type: 'box' }, 'Could not move to Loose boxes.');
    showToast(`Moved "${unit.name}" to Loose boxes.`);
    await loadAllData();
    if (unit.parent_id && state.locationMap.get(Number(unit.parent_id))) {
      navToRoom(Number(unit.parent_id), true);
    } else {
      navToDrawer(safeId, true);
    }
  } catch (err) {
    showToast(err.message || 'Could not move to Loose boxes.', 'error');
  }
}

export async function deleteContainerFromMenu(unitId) {
  closeUnitMoreMenu(false);
  const unit = state.locationMap.get(unitId);
  if (!unit) return;
  const childQueue = [Number(unitId)];
  const visited = new Set(childQueue);
  let nestedDrawers = 0;
  let nestedBoxes = 0;
  let photoCount = (Array.isArray(unit.photos) ? unit.photos.length : 0) || (unit.container_photo || unit.context_photo ? 1 : 0);
  while (childQueue.length > 0) {
    const pid = childQueue.shift();
    for (const loc of state.locationMap.values()) {
      if (Number(loc.parent_id) !== pid || visited.has(Number(loc.id))) continue;
      visited.add(Number(loc.id));
      childQueue.push(Number(loc.id));
      if (loc.location_type === 'box' || loc.location_type === 'kit') nestedBoxes += 1;
      else nestedDrawers += 1;
      photoCount += (Array.isArray(loc.photos) ? loc.photos.length : 0) || (loc.container_photo || loc.context_photo ? 1 : 0);
    }
  }
  const affectedItems = typeof unit.total_item_count === 'number'
    ? unit.total_item_count
    : (state.items || []).filter((it) => visited.has(Number(it.location_id))).length;
  const details = [];
  if (nestedDrawers > 0) details.push(`${nestedDrawers} drawer${nestedDrawers === 1 ? '' : 's'}`);
  if (nestedBoxes > 0) details.push(`${nestedBoxes} nested box${nestedBoxes === 1 ? '' : 'es'}`);
  if (photoCount > 0) details.push(`${photoCount} photo${photoCount === 1 ? '' : 's'}`);
  const summaryParts = details.length ? ` This will permanently delete ${details.join(', ')}.` : '';
  const itemNote = affectedItems > 0 ? ` ${affectedItems} item${affectedItems === 1 ? '' : 's'} will be moved to "Needs a home".` : '';
  if (!(await confirmAction(`Delete "${unit.name}"?${summaryParts}${itemNote}`, { title: 'Delete container?', confirmText: 'Delete' }))) return;
  try {
    await apiDelete(`/api/v1/locations/${unitId}`, 'Could not delete container.');
    showToast('Container deleted.');
    const parent = unit.parent_id ? state.locationMap.get(unit.parent_id) : null;
    await loadAllData();
    if (parent && !isUnknownPlaceholder(parent)) {
      navToRoom(parent.id, true);
    } else {
      navToHome();
    }
  } catch (err) {
    showToast(err.message || 'Could not delete container.', 'error');
  }
}

export async function deleteSpaceFromMenu(roomId) {
  closeUnitMoreMenu(false);
  const room = state.locationMap.get(roomId);
  if (!room) return;
  if (!(await confirmAction(`Delete "${room.name}"? Any boxes or items inside will be moved to "Needs a home" so nothing is lost.`, { title: 'Delete space?', confirmText: 'Delete' }))) return;
  try {
    await apiDelete(`/api/v1/locations/${roomId}`, 'Could not delete space.');
    showToast('Space deleted.');
    const parent = room.parent_id ? state.locationMap.get(room.parent_id) : null;
    await loadAllData();
    if (parent && !isUnknownPlaceholder(parent)) {
      navToRoom(parent.id, true);
    } else {
      navToHome();
    }
  } catch (err) {
    showToast(err.message || 'Could not delete space.', 'error');
  }
}

export function renderStorageUnitView(unitId) {
  if (shouldUseMobileCompanion()) {
    renderMobileStorageUnitView(unitId);
    return;
  }
  const unit = state.locationMap.get(unitId);
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  workspace.classList.remove('is-home-canvas');
  workspace.classList.add('is-unit-view');

  if (!unit) {
    workspace.classList.remove('is-unit-view');
    workspace.innerHTML = `<div class="empty-state"><p>Container not found.</p><button class="btn btn-secondary btn-sm" data-action="navToHome">Back to Spaces</button></div>`;
    return;
  }

  const safeUnitId = Number(unit.id);
  const drawers = unit.children || [];
  const directItems = state.items.filter(i => i.location_id === unit.id);
  const photo = sanitizePhotoUrl(unit.container_photo || unit.context_photo || '');
  const parent = unit.parent_id ? state.locationMap.get(unit.parent_id) : null;
  const isUnassigned = !parent || isUnknownPlaceholder(parent);

  const crumbs = [];
  if (isUnassigned) {
    crumbs.push({ label: UNASSIGNED_ROOM_LABEL, action: 'navToNeedsHome', args: [true] });
  } else {
    crumbs.push({ label: toSentenceCase(parent.name), action: 'navToRoom', args: [Number(parent.id), true] });
  }
  crumbs.push({ label: toSentenceCase(unit.name) });

  const moveChoices = isUnassigned ? getQuickMoveRoomChoices() : [];
  const hasGrid = Number(unit.grid_rows) > 0 && Number(unit.grid_cols) > 0;
  const isEditingGrid = isInlineGridEditing(safeUnitId);
  const zoomMode = (state.unitGridZoom && state.unitGridZoom[safeUnitId]) || '1';
  if (Number(state.currentLocationId) !== safeUnitId) {
    state.unitQuickSearchQuery = '';
  }
  const unplacedDrawers = hasGrid
    ? drawers.filter(d => !(Number(d.grid_row) >= 1 && Number(d.grid_col) >= 1))
    : drawers;
  const totalItemsCount = Number(unit.total_item_count || 0);
  const populatedDrawerCount = drawers.filter(d => {
    const subItems = getSubtreeItems(d.id).length || Number(d.total_item_count || 0);
    const subBoxes = (d.children || []).filter(c => !isUnknownPlaceholder(c)).length;
    return subItems > 0 || subBoxes > 0;
  }).length;
  const emptyDrawerCount = Math.max(0, drawers.length - populatedDrawerCount);

  workspace.innerHTML = `
    <div class="unit-page-shell">
      <div class="unit-topbar-band">
        <div class="unit-band-inner">
          ${renderStickyContextBar(
    crumbs,
    `
              ${isEditingGrid
      ? `<button type="button" class="btn btn-secondary btn-sm" data-action="cancelInlineGridDesigner">${lucideIcon('x', '', 15)} Done editing</button>`
      : `<button type="button" class="btn btn-secondary btn-sm" data-action="openAddItemModal" ${dataArgsAttr([safeUnitId])}>${lucideIcon('plus', '', 15)} Add item</button>`
    }
              <button type="button" class="btn btn-primary btn-sm" data-action="openRapidEntryModal" ${dataArgsAttr([safeUnitId])}>${lucideIcon('camera', '', 15)} Scan Items</button>
              ${renderHeaderMoreMenu('More container actions', [
      menuItem('plus', 'Add drawer', 'openAddStorageModal', [safeUnitId, 'drawer']),
      menuItem('package', 'Add a Box / Kit', 'openGroupIntoBoxModal', [safeUnitId, { createOnly: true }]),
      isEditingGrid ? '' : menuItem('grid', hasGrid ? 'Edit drawer grid' : 'Design drawer / shelf grid', 'openInlineGridDesigner', [safeUnitId]),
      menuItem('qrCode', 'Auto-label compartments from photo', 'openLabelScanModal', [safeUnitId]),
      drawers.length > 0 ? menuItem('smartphone', 'Capture drawer contents (Phone QR)', 'openExistingUnitCaptureWizard', [safeUnitId]) : '',
      MENU_DIVIDER,
      menuItem('camera', photo ? 'Change photo' : 'Add photo', 'openQuickPhotoModal', [{ kind: 'bin', id: safeUnitId, title: photo ? 'Replace photo' : 'Add a photo' }]),
      photo ? menuItem('scissors', 'Crop photo', 'editExistingPhoto', [{ kind: 'bin', id: safeUnitId, photoUrl: photo, title: 'Crop' }]) : '',
      menuItem('smartphone', 'Add photos via Phone (QR)', 'scanPhoneForLocation', [safeUnitId]),
      menuItem('pencil', 'Rename or edit', 'openEditStorageModal', [safeUnitId]),
      menuItem('printer', 'Print QR label', 'openPrintQrModal', [safeUnitId]),
      menuItem('arrowRight', isUnassigned ? 'Attach to a space' : 'Move to another space', 'openMoveContainerModal', [safeUnitId]),
      (drawers.length === 0 && !hasGrid) ? menuItem('package', 'Move to Loose boxes', 'convertContainerToLooseBox', [safeUnitId]) : '',
      !isUnassigned ? menuItem('inbox', 'Detach from space (Loose boxes)', 'detachLocationFromSpace', [safeUnitId]) : '',
      MENU_DIVIDER,
      menuItem('x', 'Delete container', 'deleteContainerFromMenu', [safeUnitId], true),
    ])}
            `
  )}
        </div>
      </div>

      <div class="unit-header-band">
        <div class="unit-band-inner unit-header-inner">
          <div class="place-hero-card unit-hero-card">
            <div class="place-hero-left">
              ${photo
      ? `
                  <button type="button" class="unit-photo-trigger" data-action="openUnitPhotoViewer" ${dataArgsAttr([safeUnitId])} aria-label="View container photo" title="View container photo">
                    <img class="place-hero-thumb" src="${escapeHtml(photo)}" alt="${escapeHtml(toSentenceCase(unit.name))}">
                    <span class="unit-photo-badge" aria-hidden="true">${lucideIcon('camera', '', 13)}</span>
                  </button>
                `
      : `
                  <button type="button" class="unit-photo-empty-box" data-action="openQuickPhotoModal" ${dataArgsAttr([{ kind: 'bin', id: safeUnitId, title: 'Add a photo' }])}>
                    ${lucideIcon('camera', '', 18)}
                    <span>Add a photo</span>
                  </button>
                `
    }
              <div class="unit-hero-copy">
                <div class="unit-hero-title-row">
                  <h1 class="place-hero-title">${escapeHtml(toSentenceCase(unit.name))}</h1>
                  ${isUnassigned
      ? `<button type="button" class="unit-space-pill is-unassigned" data-action="navToNeedsHome" ${dataArgsAttr([true])}>${lucideIcon('inbox', '', 13)}<span>Needs a home</span></button>`
      : `<button type="button" class="unit-space-pill" data-action="navToRoom" ${dataArgsAttr([Number(parent.id), true])}>${lucideIcon(getRoomIconName(parent), '', 13)}<span>${escapeHtml(toSentenceCase(parent.name))}</span></button>`
    }
                </div>
                ${unit.description ? `<p class="place-hero-sub">${escapeHtml(unit.description)}</p>` : ''}
                ${isUnassigned && moveChoices.length > 0 ? `
                  <div class="quick-move-pills" style="margin-top: 0.5rem;">
                    ${moveChoices.map(r => `
                      <button
                        type="button"
                        class="move-room-pill"
                        data-action="quickMoveContainerToRoom"
                        ${dataArgsAttr([safeUnitId, r.id ? Number(r.id) : null, r.name, r.emoji])}
                      >
                        Move to ${escapeHtml(r.name)}
                      </button>
                    `).join('')}
                  </div>
                ` : ''}
              </div>
            </div>

            <div class="unit-hero-stats" aria-label="Container summary">
              <div class="unit-stat-chip">
                <span class="unit-stat-val">${totalItemsCount}</span>
                <span class="unit-stat-lbl">${totalItemsCount === 1 ? 'Item' : 'Items'}</span>
              </div>
              <div class="unit-stat-chip">
                <span class="unit-stat-val">${drawers.length}</span>
                <span class="unit-stat-lbl">${drawers.length === 1 ? 'Drawer' : 'Drawers'}${drawers.length > 0 ? ` (${populatedDrawerCount} filled)` : ''}</span>
              </div>
              ${hasGrid ? `
                <div class="unit-stat-chip is-subtle">
                  <span class="unit-stat-val">${Number(unit.grid_cols)} × ${Number(unit.grid_rows)}</span>
                  <span class="unit-stat-lbl">Grid</span>
                </div>
              ` : ''}
            </div>
          </div>

          ${!isEditingGrid && drawers.length > 0 ? `
            <div class="unit-quick-search-wrap" id="unit-quick-search-wrap">
              <div class="unit-quick-search-bar">
                ${lucideIcon('search', 'unit-quick-search-icon', 16)}
                <input
                  type="text"
                  id="unit-quick-search-input"
                  class="unit-quick-search-input"
                  aria-label="Quick find label, drawer, or coordinate"
                  placeholder="Quick find label, drawer, or coordinate (e.g., A1, M2, screws)..."
                  value="${escapeHtml(state.unitQuickSearchQuery || '')}"
                  autocomplete="off"
                  data-input-action="handleUnitQuickSearchInput"
                  ${dataArgsAttr([{ $ref: 'event' }, safeUnitId], 'data-input-args')}
                  data-keydown-action="handleUnitQuickSearchKeydown"
                  ${dataArgsAttr([{ $ref: 'event' }, safeUnitId], 'data-keydown-args')}
                >
                <button
                  type="button"
                  id="unit-quick-search-clear"
                  class="unit-quick-search-clear"
                  style="display: ${(state.unitQuickSearchQuery || '').trim() ? 'inline-flex' : 'none'};"
                  data-action="clearUnitQuickSearch"
                  ${dataArgsAttr([safeUnitId])}
                  aria-label="Clear quick search"
                >
                  ${lucideIcon('x', '', 14)}
                </button>
              </div>
              <div id="unit-quick-search-results" class="unit-quick-search-results" aria-live="polite"></div>
            </div>
          ` : ''}
        </div>
      </div>

      <div class="unit-scroll-region" id="unit-scroll-region">
        <div class="unit-scroll-inner">
          ${isEditingGrid ? `
            <div class="unit-grid-section" id="storage-drawers-container">
              ${renderInlineGridDesignerHtml()}
            </div>
          ` : hasGrid ? `
            <div class="unit-grid-section unit-grid-chassis" id="storage-drawers-container">
              <div class="unit-grid-chassis-hdr">
                <span class="unit-grid-chassis-title">${lucideIcon('grid', '', 14)} Drawer layout</span>
                <div class="unit-grid-chassis-right">
                  ${drawers.length > 0 ? `
                    <button type="button" class="btn btn-secondary btn-xs" data-action="openExistingUnitCaptureWizard" ${dataArgsAttr([safeUnitId])} title="Walk through drawers on your phone to snap 1+ photos of contents">
                      ${lucideIcon('smartphone', '', 13)} Capture contents
                    </button>
                  ` : ''}
                  ${(drawers.length >= 12 || (Number(unit.grid_rows) * Number(unit.grid_cols) >= 12)) ? `
                    <button type="button" class="btn btn-secondary btn-xs" data-action="openLabelScanModal" ${dataArgsAttr([safeUnitId])} title="Auto-label compartments from one photo via QR or upload">
                      ${lucideIcon('qrCode', '', 13)} Auto-label
                    </button>
                  ` : ''}
                  <div class="unit-grid-zoom-controls" role="group" aria-label="Grid zoom">
                    <button type="button" class="unit-zoom-btn ${zoomMode === 'fit' ? 'active' : ''}" data-zoom-mode="fit" data-action="setUnitGridZoom" ${dataArgsAttr([safeUnitId, 'fit'])} title="Zoom out to see full organizer">
                      ${lucideIcon('maximize', '', 12)} <span id="unit-zoom-fit-label-${safeUnitId}">View all</span>
                    </button>
                    <button type="button" class="unit-zoom-btn ${zoomMode === 'width' ? 'active' : ''}" data-zoom-mode="width" data-action="setUnitGridZoom" ${dataArgsAttr([safeUnitId, 'width'])} title="Fit grid to full width">Width</button>
                    <button type="button" class="unit-zoom-btn ${zoomMode === '0.5' ? 'active' : ''}" data-zoom-mode="0.5" data-action="setUnitGridZoom" ${dataArgsAttr([safeUnitId, '0.5'])} title="50% zoom">50%</button>
                    <button type="button" class="unit-zoom-btn ${zoomMode === '0.75' ? 'active' : ''}" data-zoom-mode="0.75" data-action="setUnitGridZoom" ${dataArgsAttr([safeUnitId, '0.75'])} title="75% zoom">75%</button>
                    <button type="button" class="unit-zoom-btn ${zoomMode === '1' ? 'active' : ''}" data-zoom-mode="1" data-action="setUnitGridZoom" ${dataArgsAttr([safeUnitId, '1'])} title="100% normal view">100%</button>
                  </div>
                  <div class="unit-grid-legend" aria-hidden="true">
                    <span class="unit-legend-item"><i class="unit-legend-dot is-filled"></i>Filled (${populatedDrawerCount})</span>
                    ${emptyDrawerCount > 0 ? `<span class="unit-legend-item"><i class="unit-legend-dot is-empty-drawer"></i>Empty (${emptyDrawerCount})</span>` : ''}
                  </div>
                </div>
              </div>
              ${renderContainerGridHtml(unit, { highlightDrawerId: state.spotlightDrawerId })}
            </div>
            ${unplacedDrawers.filter(d => !['box', 'kit'].includes(getLocType(d))).length > 0 ? `
              <div class="drawer-loose-header" style="margin-top: 0.75rem;">
                <span class="drawer-section-label">Unplaced drawers (${unplacedDrawers.filter(d => !['box', 'kit'].includes(getLocType(d))).length})</span>
              </div>
              <div class="drawers-grid">
                ${unplacedDrawers.filter(d => !['box', 'kit'].includes(getLocType(d))).map(d => renderDrawerCard(d)).join('')}
              </div>
            ` : ''}
            ${unplacedDrawers.filter(d => ['box', 'kit'].includes(getLocType(d))).length > 0 ? `
              <div class="drawer-subboxes-section" style="margin-top: 0.75rem;">
                <div class="drawer-loose-header">
                  <span class="drawer-section-label">Boxes &amp; Kits in ${escapeHtml(unit.name)}</span>
                </div>
                <div class="drawer-subboxes-stack">
                  ${unplacedDrawers.filter(d => ['box', 'kit'].includes(getLocType(d))).map(b => renderExpandableSubBoxCard(b)).join('')}
                </div>
              </div>
            ` : ''}
          ` : `
            <div class="drawers-grid" id="storage-drawers-container">
              ${drawers.filter(d => !['box', 'kit'].includes(getLocType(d))).map(d => renderDrawerCard(d)).join('')}
              <button type="button" class="drawer-card drawer-card-add" data-action="openAddStorageModal" ${dataArgsAttr([safeUnitId, 'drawer'])}>
                ${lucideIcon('plus', '', 20)}
                <span>Add drawer</span>
              </button>
            </div>
            ${drawers.filter(d => ['box', 'kit'].includes(getLocType(d))).length > 0 ? `
              <div class="drawer-subboxes-section" style="margin-top: 0.9rem;">
                <div class="drawer-loose-header">
                  <span class="drawer-section-label">Boxes &amp; Kits in ${escapeHtml(unit.name)}</span>
                  <button type="button" class="btn btn-secondary btn-xs" data-action="openGroupIntoBoxModal" ${dataArgsAttr([safeUnitId, { createOnly: true }])}>
                    ${lucideIcon('plus', '', 12)} Add Box / Kit
                  </button>
                </div>
                <div class="drawer-subboxes-stack">
                  ${drawers.filter(d => ['box', 'kit'].includes(getLocType(d))).map(b => renderExpandableSubBoxCard(b)).join('')}
                </div>
              </div>
            ` : ''}
          `}

          ${directItems.length > 0 ? `
            <div class="drawer-loose-header" style="margin-top: 1rem;">
              <span class="drawer-section-label">Loose items in ${escapeHtml(unit.name)} (${directItems.length})</span>
              <button type="button" class="btn btn-secondary btn-xs" data-action="openGroupIntoBoxModal" ${dataArgsAttr([safeUnitId])}>
                ${lucideIcon('package', '', 13)} Put items in a Box / Kit
              </button>
            </div>
            <div class="items-grid">
              ${directItems.map(item => renderItemCard(item)).join('')}
            </div>
          ` : ''}
        </div>
      </div>
    </div>
  `;

  if (isEditingGrid) {
    mountInlineGridDesigner();
  } else {
    if (hasGrid) {
      if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => applyUnitGridZoom(safeUnitId));
      } else {
        applyUnitGridZoom(safeUnitId);
      }
    }
    if (unplacedDrawers.length > 0 || (!hasGrid && drawers.length > 0)) {
      scheduleSyncAllSlotCarousels();
    }
  }

  if ((state.unitQuickSearchQuery || '').trim()) {
    renderUnitQuickSearchResults(safeUnitId);
  }

  if (state.spotlightDrawerId) {
    setTimeout(() => {
      const el = document.querySelector('.spotlight-highlight');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
    }, 100);
  }
}

export function searchUnitContainerLabels(unit, query) {
  if (!unit) return [];
  const q = (query || '').trim().toLowerCase();
  if (!q) return [];
  const words = q.split(/\s+/).filter(Boolean);
  const results = [];

  function walk(node, directDrawerId = null) {
    const children = (node?.children || []).filter(c => !isUnknownPlaceholder(c));
    for (const child of children) {
      const topDrawerId = directDrawerId || Number(child.id);
      const hasCoord = Number(child.grid_row) >= 1 && Number(child.grid_col) >= 1;
      const coord = hasCoord
        ? formatSlotCoord(child.grid_row, child.grid_col, child.grid_row_span || 1, child.grid_col_span || 1)
        : '';
      const coordLow = coord.toLowerCase();
      const nameLow = (child.name || '').toLowerCase();
      const labelLow = (child.label || '').toLowerCase();
      const subtreeItems = getSubtreeItems(child.id);
      const matchedItem = subtreeItems.find(it => {
        const itName = (it.name || '').toLowerCase();
        return words.every(w => itName.includes(w));
      });

      const locMatched = words.every(w =>
        nameLow.includes(w) || (labelLow && labelLow.includes(w)) || (coordLow && coordLow.includes(w))
      );

      if (locMatched || matchedItem) {
        let score = 0;
        if (labelLow && labelLow === q) score += 120;
        else if (labelLow && labelLow.startsWith(q)) score += 90;
        else if (labelLow && labelLow.includes(q)) score += 70;
        if (coordLow && coordLow === q) score += 110;
        else if (coordLow && coordLow.startsWith(q)) score += 80;
        if (nameLow === q) score += 100;
        else if (nameLow.startsWith(q)) score += 60;
        else if (locMatched) score += 30;
        if (matchedItem) score += 15;

        results.push({
          loc: child,
          coord,
          targetDrawerId: topDrawerId,
          matchedItemName: !locMatched && matchedItem ? matchedItem.name : '',
          itemCount: subtreeItems.length || Number(child.total_item_count || 0),
          score,
        });
      }
      walk(child, topDrawerId);
    }
  }

  walk(unit, null);
  results.sort((a, b) => b.score - a.score || (a.loc.name || '').localeCompare(b.loc.name || ''));
  return results;
}

export function renderUnitQuickSearchResults(unitId) {
  const panel = document.getElementById('unit-quick-search-results');
  if (!panel) return;
  const query = (state.unitQuickSearchQuery || '').trim();
  if (!query) {
    panel.classList.remove('open');
    panel.innerHTML = '';
    return;
  }

  const unit = state.locationMap.get(Number(unitId));
  const matches = searchUnitContainerLabels(unit, query);
  panel.classList.add('open');

  if (matches.length === 0) {
    panel.innerHTML = `<div class="unit-quick-search-empty">No container or label matching "${escapeHtml(query)}" in ${escapeHtml(unit?.name || 'this organizer')}.</div>`;
    return;
  }

  panel.innerHTML = matches.slice(0, 12).map((m, idx) => {
    const safeLocId = Number(m.loc.id);
    const safeTargetDrawerId = Number(m.targetDrawerId);
    const safeUnitId = Number(unitId);
    const isBox = ['box', 'kit'].includes(getLocType(m.loc));
    return `
      <div class="unit-quick-result-row ${idx === 0 ? 'is-top-match' : ''}" data-target-drawer-id="${safeTargetDrawerId}">
        <button
          type="button"
          class="unit-quick-result-main"
          data-action="selectUnitQuickSearchResult"
          ${dataArgsAttr([safeUnitId, safeTargetDrawerId])}
          title="Move into view and highlight in organizer"
        >
          ${m.coord ? `<span class="unit-quick-coord">${escapeHtml(m.coord)}</span>` : `<span class="unit-quick-coord is-icon">${lucideIcon(isBox ? 'package' : 'archive', '', 13)}</span>`}
          ${m.loc.label ? `<span class="box-label-badge">${escapeHtml(m.loc.label)}</span>` : ''}
          <span class="unit-quick-name">${escapeHtml(toSentenceCase(m.loc.name))}</span>
          ${m.matchedItemName ? `<span class="unit-quick-item-hint">· contains ${escapeHtml(m.matchedItemName)}</span>` : ''}
          <span class="unit-quick-count">${pluralize(m.itemCount, 'item')}</span>
        </button>
        <button
          type="button"
          class="btn btn-secondary btn-xs unit-quick-open-btn"
          data-action="navToDrawer"
          ${dataArgsAttr([safeLocId, true])}
          data-stop-propagation
          title="Open ${escapeHtml(m.loc.name)}"
        >
          Open ${lucideIcon('arrowRight', '', 12)}
        </button>
      </div>
    `;
  }).join('');
}

export function handleUnitQuickSearchInput(e, unitId) {
  const val = e?.target?.value || '';
  state.unitQuickSearchQuery = val;
  const clearBtn = document.getElementById('unit-quick-search-clear');
  if (clearBtn) clearBtn.style.display = val.trim() ? 'inline-flex' : 'none';
  renderUnitQuickSearchResults(unitId);
}

export function handleUnitQuickSearchKeydown(e, unitId) {
  if (e.key === 'Escape') {
    e.preventDefault();
    clearUnitQuickSearch(unitId);
    return;
  }
  if (e.key === 'Enter') {
    const unit = state.locationMap.get(Number(unitId));
    const matches = searchUnitContainerLabels(unit, state.unitQuickSearchQuery);
    if (matches.length > 0) {
      e.preventDefault();
      selectUnitQuickSearchResult(unitId, matches[0].targetDrawerId);
    }
  }
}

export function selectUnitQuickSearchResult(unitId, targetDrawerId) {
  locateDrawerInUnit(Number(unitId), Number(targetDrawerId));
  const panel = document.getElementById('unit-quick-search-results');
  if (panel) panel.classList.remove('open');
}

export function clearUnitQuickSearch(unitId) {
  state.unitQuickSearchQuery = '';
  const input = document.getElementById('unit-quick-search-input');
  if (input) {
    input.value = '';
    input.focus();
  }
  const clearBtn = document.getElementById('unit-quick-search-clear');
  if (clearBtn) clearBtn.style.display = 'none';
  renderUnitQuickSearchResults(unitId);
}

export function setUnitGridZoom(unitId, mode) {
  const safeId = Number(unitId);
  if (!state.unitGridZoom) state.unitGridZoom = {};
  state.unitGridZoom[safeId] = mode || '1';
  if (mode === 'fit') {
    state.globalView = { mode: 'fit-all', zoom: 1 };
  } else if (mode === 'width') {
    state.globalView = { mode: 'fit-width', zoom: 1 };
  } else {
    const z = parseFloat(mode);
    state.globalView = { mode: 'zoom', zoom: Number.isFinite(z) && z > 0 ? z : 1 };
  }
  saveJsonStorage('wims_global_view', state.globalView);
  applyUnitGridZoom(safeId);
  syncRailViewControls();
}

export function applyUnitGridZoom(unitId) {
  const safeId = Number(unitId);
  const gv = state.globalView || { mode: 'zoom', zoom: 1 };
  let mode = state.unitGridZoom?.[safeId];
  if (!mode) {
    mode = gv.mode === 'fit-all' ? 'fit' : gv.mode === 'fit-width' ? 'width' : String(gv.zoom || 1);
  }
  const wrap = document.getElementById(`cgrid-wrap-${safeId}`);
  const board = document.getElementById(`cgrid-board-${safeId}`);
  const fitLabel = document.getElementById(`unit-zoom-fit-label-${safeId}`);
  const workspace = document.getElementById('app-workspace');

  document.querySelectorAll('.unit-zoom-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.zoomMode === mode);
  });

  if (workspace) {
    workspace.classList.toggle('is-view-fit-width', mode === 'width' || gv.mode === 'fit-width');
  }

  if (!wrap || !board) return;

  let scale = 1;
  if (mode === 'fit') {
    board.style.zoom = '1';
    const naturalW = board.scrollWidth || 1;
    const naturalH = board.scrollHeight || 1;
    const availW = wrap.clientWidth || naturalW;
    const rectTop = wrap.getBoundingClientRect ? wrap.getBoundingClientRect().top : 260;
    const winH = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 800;
    const availH = Math.max(240, winH - rectTop - 52);
    scale = Math.max(0.2, Math.min(1, availW / naturalW, availH / naturalH));
    scale = Math.round(scale * 100) / 100;
    board.style.zoom = String(scale);
    if (fitLabel) fitLabel.textContent = `View all (${Math.round(scale * 100)}%)`;
  } else if (mode === 'width') {
    board.style.zoom = '1';
    const naturalW = board.scrollWidth || 1;
    const availW = wrap.clientWidth || naturalW;
    scale = Math.max(0.3, Math.min(1, availW / naturalW));
    scale = Math.round(scale * 100) / 100;
    board.style.zoom = scale === 1 ? '' : String(scale);
    if (fitLabel) fitLabel.textContent = 'View all';
  } else {
    const parsed = parseFloat(mode);
    scale = Number.isFinite(parsed) && parsed > 0 ? parsed : 1;
    board.style.zoom = scale === 1 ? '' : String(scale);
    if (fitLabel) fitLabel.textContent = 'View all';
  }

  wrap.classList.toggle('is-zoomed-out', scale < 0.85);
}

const GLOBAL_ZOOM_STEPS = [0.5, 0.65, 0.75, 0.85, 1, 1.15, 1.25];

function syncRailViewControls(effectiveScale = null) {
  if (typeof document === 'undefined') return;
  const gv = state.globalView || { mode: 'zoom', zoom: 1 };
  const readout = document.getElementById('rail-zoom-readout');
  const fitWBtn = document.getElementById('rail-view-fit-width');
  const fitABtn = document.getElementById('rail-view-fit-all');
  const resetBtn = document.getElementById('rail-view-reset-btn');
  const pct = Math.round((effectiveScale ?? gv.zoom ?? 1) * 100);
  if (readout) {
    readout.textContent = `${pct}%`;
  }
  if (fitWBtn) fitWBtn.classList.toggle('active', gv.mode === 'fit-width');
  if (fitABtn) fitABtn.classList.toggle('active', gv.mode === 'fit-all');
  if (resetBtn) {
    const isDefault = gv.mode === 'zoom' && Math.abs((gv.zoom || 1) - 1) < 0.01;
    resetBtn.style.display = isDefault ? 'none' : 'inline-flex';
  }
}

export function applyGlobalViewOptions() {
  if (typeof document === 'undefined') return;
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  const gv = state.globalView || { mode: 'zoom', zoom: 1 };
  const isUnitGrid = state.currentView === 'unit' && state.currentLocationId && document.getElementById(`cgrid-board-${state.currentLocationId}`);

  workspace.classList.toggle('is-view-fit-width', gv.mode === 'fit-width');

  if (isUnitGrid) {
    workspace.style.zoom = '';
    const unitId = Number(state.currentLocationId);
    if (!state.unitGridZoom) state.unitGridZoom = {};
    state.unitGridZoom[unitId] = gv.mode === 'fit-all' ? 'fit' : gv.mode === 'fit-width' ? 'width' : String(gv.zoom || 1);
    applyUnitGridZoom(unitId);
    const board = document.getElementById(`cgrid-board-${unitId}`);
    const eff = board?.style?.zoom ? parseFloat(board.style.zoom) : 1;
    syncRailViewControls(eff);
    return;
  }

  if (gv.mode === 'fit-all') {
    workspace.style.zoom = '1';
    const naturalW = workspace.scrollWidth || workspace.clientWidth || 1;
    const naturalH = workspace.scrollHeight || workspace.clientHeight || 1;
    const availW = workspace.clientWidth || naturalW;
    const availH = workspace.clientHeight || naturalH;
    const scale = Math.round(Math.max(0.45, Math.min(1, availW / naturalW, availH / naturalH)) * 100) / 100;
    workspace.style.zoom = scale === 1 ? '' : String(scale);
    syncRailViewControls(scale);
  } else if (gv.mode === 'fit-width') {
    workspace.style.zoom = '';
    syncRailViewControls(1);
  } else {
    const z = Number(gv.zoom) || 1;
    workspace.style.zoom = z === 1 ? '' : String(z);
    syncRailViewControls(z);
  }
}

export function stepGlobalZoom(delta) {
  const gv = state.globalView || { mode: 'zoom', zoom: 1 };
  const current = Number(gv.zoom) || 1;
  let idx = GLOBAL_ZOOM_STEPS.findIndex(s => Math.abs(s - current) < 0.02);
  if (idx === -1) {
    idx = GLOBAL_ZOOM_STEPS.reduce((best, val, i) =>
      Math.abs(val - current) < Math.abs(GLOBAL_ZOOM_STEPS[best] - current) ? i : best, 0);
  }
  const nextIdx = Math.max(0, Math.min(GLOBAL_ZOOM_STEPS.length - 1, idx + (delta > 0 ? 1 : -1)));
  state.globalView = { mode: 'zoom', zoom: GLOBAL_ZOOM_STEPS[nextIdx] };
  saveJsonStorage('wims_global_view', state.globalView);
  applyGlobalViewOptions();
}

export function setGlobalViewMode(val) {
  const z = parseFloat(val);
  state.globalView = { mode: 'zoom', zoom: Number.isFinite(z) && z > 0 ? z : 1 };
  saveJsonStorage('wims_global_view', state.globalView);
  applyGlobalViewOptions();
}

export function toggleGlobalViewMode(mode) {
  const gv = state.globalView || { mode: 'zoom', zoom: 1 };
  if (gv.mode === mode) {
    state.globalView = { mode: 'zoom', zoom: 1 };
  } else {
    state.globalView = { mode, zoom: gv.zoom || 1 };
  }
  saveJsonStorage('wims_global_view', state.globalView);
  applyGlobalViewOptions();
}

export function resetGlobalViewOptions() {
  state.globalView = { mode: 'zoom', zoom: 1 };
  if (state.currentView === 'unit' && state.currentLocationId && state.unitGridZoom) {
    state.unitGridZoom[Number(state.currentLocationId)] = '1';
  }
  saveJsonStorage('wims_global_view', state.globalView);
  applyGlobalViewOptions();
}

