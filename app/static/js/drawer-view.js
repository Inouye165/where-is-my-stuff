/**
 * Drawer / Compartment / Box View, Overall Photo Viewer, Quick-Add & Inline Item Management
 */
import { apiDelete, apiPatch, apiPost } from './api.js';
import { renderSlotCarouselHtml, syncAllSlotCarousels } from './carousel.js';
import {
  getCompartmentNoun,
  quickAddItemsToCompartment,
  scanCompartmentPhotosWithAi,
  updateCompartmentLabel,
  uploadPhotosToCompartment
} from './compartment-actions.js';
import {
  closeModal,
  confirmAction,
  dataArgsAttr,
  escapeHtml,
  forceCloseModal,
  pluralize,
  registerModalForceCloseHook,
  sanitizePhotoUrl,
  showToast,
  withSubmitLock
} from './dom.js';
import { formatSlotCoord, getSlotPhotos, isSameAsCoord } from './grid-designer.js';
import { lucideIcon } from './icons.js';
import { renderMobileDrawerView, shouldUseMobileCompanion } from './mobile-views.js';
import { openRapidEntryModal, parseJsonInventoryInput } from './rapid-entry-modal.js';
import { openQuickPhotoModal } from './utility-modals.js';
import { openLocationPhoneCaptureModal } from './phone-capture.js';
import { navToDrawer, navToHome, navToStorageUnit, renderCurrentWorkspace } from './router.js';
import { getLocationHierarchy, getLocType, getSubtreeItems, isUnknownPlaceholder, loadAllData, removeItemFromState, state, upsertItemInState } from './state.js';
import {
  buildLocationBreadcrumbs,
  editExistingPhoto,
  expandedSubBoxIds,
  expandSubBox,
  getDrawerPhotosList,
  invokeRegisteredAction,
  itemQtySyncState,
  parseItemDescriptionAndParts,
  renderCabinetHighlightVisual,
  renderStickyContextBar,
  toSentenceCase
} from './views-shared.js';

let drawerLabelEditId = null;
let slotCarouselSyncRafId = null;

export function scheduleSyncAllSlotCarousels() {
  if (typeof requestAnimationFrame !== 'function' || slotCarouselSyncRafId !== null) return;
  slotCarouselSyncRafId = requestAnimationFrame(() => {
    slotCarouselSyncRafId = null;
    syncAllSlotCarousels();
  });
}

export function runDrawerMoreAction(actionName, actionArgs, event, el) {
  toggleDrawerMoreMenu(event);
  return invokeRegisteredAction(actionName, actionArgs, event, el);
}

export function runQuickAddMoreAction(actionName, actionArgs, event, el) {
  toggleQuickAddMoreMenu(event);
  return invokeRegisteredAction(actionName, actionArgs, event, el);
}

export function runBoxRowMenuAction(boxId, actionName, actionArgs, event, el) {
  toggleBoxRowMenu(boxId, event);
  return invokeRegisteredAction(actionName, actionArgs, event, el);
}


export function renderDrawerCard(drawer) {
  const safeDrawerId = Number(drawer.id);
  const childBoxes = (drawer.children || []).filter(c => !isUnknownPlaceholder(c));
  const subtreeItems = getSubtreeItems(drawer.id);
  const count = subtreeItems.length || Number(drawer.total_item_count || 0);
  const snippetEntries = [
    ...childBoxes.map(b => `📦 ${toSentenceCase(b.name)}`),
    ...subtreeItems.map(i => toSentenceCase(i.name)),
  ];
  const previews = snippetEntries.slice(0, 2);
  const remaining = Math.max(0, (childBoxes.length + subtreeItems.length) - previews.length);
  const isSpotlight = drawer.id === state.spotlightDrawerId;
  const isBoxType = ['box', 'kit'].includes(getLocType(drawer));
  const photos = isBoxType ? getDrawerPhotosList(drawer) : getSlotPhotos(drawer);
  const spotPhoto = sanitizePhotoUrl(drawer.context_photo || '');
  const containerPhoto = sanitizePhotoUrl(drawer.container_photo || '');
  const showDistinctSpotThumb = Boolean(spotPhoto && spotPhoto !== containerPhoto);

  let badgeLabel = '';
  if (childBoxes.length > 0 && count > 0) {
    badgeLabel = `${pluralize(childBoxes.length, 'box')} · ${pluralize(count, 'item')}`;
  } else if (childBoxes.length > 0) {
    badgeLabel = pluralize(childBoxes.length, 'box');
  } else if (count >= (isBoxType ? 1 : 2)) {
    badgeLabel = pluralize(count, 'item');
  }

  return `
    <div id="drawer-card-${safeDrawerId}" class="drawer-card ${isBoxType ? 'is-subbox-card' : ''} ${isSpotlight ? 'spotlight-highlight' : ''}" data-action="navToDrawer" ${dataArgsAttr([safeDrawerId, true])}>
      <div class="drawer-card-top">
        <div style="display: flex; flex-direction: column; gap: 0.25rem; min-width: 0; flex: 1;">
          <h4 class="drawer-card-title"><button type="button" class="card-title-btn" data-action="navToDrawer" ${dataArgsAttr([safeDrawerId, true])} data-stop-propagation>${isBoxType ? '📦 ' : ''}${escapeHtml(toSentenceCase(drawer.name))}</button></h4>
          ${drawer.placement ? `<span class="placement-pill">📍 ${escapeHtml(drawer.placement)}</span>` : ''}
          ${isSpotlight ? `<span class="spotlight-badge">Inside here</span>` : ''}
        </div>
        ${badgeLabel ? `<span class="drawer-badge-count">${escapeHtml(badgeLabel)}</span>` : ''}
      </div>

      ${renderSlotCarouselHtml(photos)}

      ${showDistinctSpotThumb ? `
        <div class="drawer-card-spot-row">
          <img class="drawer-card-spot-thumb" src="${escapeHtml(spotPhoto)}" alt="Where ${escapeHtml(drawer.name)} sits" loading="lazy">
          <span class="drawer-card-spot-label">Where it sits</span>
        </div>
      ` : ''}

      ${previews.length > 0 ? `
        <ul class="drawer-item-snippets">
          ${previews.map(label => `<li class="drawer-item-snippet">${escapeHtml(label)}</li>`).join('')}
          ${remaining > 0 ? `<li class="drawer-more-count">+ ${remaining} more</li>` : ''}
        </ul>
      ` : `
        <p class="drawer-empty-hint">Nothing here yet — tap to add items</p>
      `}
    </div>
  `;
}


export function toggleDrawerLabelEdit(drawerId, editing) {
  const safeId = Number(drawerId);
  drawerLabelEditId = editing ? safeId : null;
  renderDrawerView(safeId);
  if (editing && typeof requestAnimationFrame === 'function') {
    requestAnimationFrame(() => {
      const input = document.getElementById(`drawer-label-input-${safeId}`);
      if (input) {
        input.focus();
        input.select();
      }
    });
  }
}

export async function saveDrawerLabel(drawerId) {
  const safeId = Number(drawerId);
  const nameEl = document.getElementById(`drawer-label-input-${safeId}`);
  const labelCodeEl = document.getElementById(`drawer-label-code-input-${safeId}`);
  const placementEl = document.getElementById(`drawer-placement-input-${safeId}`);
  const descEl = document.getElementById(`drawer-desc-input-${safeId}`);
  const name = (nameEl?.value || '').trim();
  const label = labelCodeEl ? ((labelCodeEl.value || '').trim() || null) : undefined;
  const placement = placementEl ? ((placementEl.value || '').trim().slice(0, 200) || null) : undefined;
  const description = (descEl?.value || '').trim() || null;
  if (!name) {
    showToast('Label cannot be empty.', 'error');
    nameEl?.focus();
    return;
  }
  const ok = await updateCompartmentLabel(safeId, { name, label, description, placement });
  if (ok) {
    drawerLabelEditId = null;
    if (state.currentView === 'drawer' && Number(state.currentLocationId) === safeId) {
      renderDrawerView(safeId);
    }
  }
}

export function scanPhoneForLocation(locationId) {
  const loc = state.locationMap.get(locationId);
  const isBoxAlready = Boolean(loc && ['box', 'kit'].includes(getLocType(loc)));
  openLocationPhoneCaptureModal({
    locationId,
    locationName: loc ? loc.name : 'Drawer',
    defaultMode: 'separate',
    onDone: async ({ photos, shouldScan, saveMode, userPickedMode }) => {
      await loadAllData();
      if (shouldScan && photos && photos.length > 0) {
        const updatedLoc = state.locationMap.get(locationId);
        const savedList = Array.isArray(updatedLoc?.photos) ? updatedLoc.photos : [];
        const capturedPaths = new Set(photos.map(p => p.original_path).filter(Boolean));
        const matchedIds = savedList
          .filter(p => capturedPaths.has(p.photo_path))
          .map(p => Number(p.id))
          .filter(Boolean);
        const finalPhotoIds = matchedIds.length > 0
          ? matchedIds
          : savedList.slice(0, photos.length).map(p => Number(p.id)).filter(Boolean);
        const coverPath = photos[0]?.original_path || savedList[0]?.photo_path;
        openRapidEntryModal(locationId, {
          photoId: finalPhotoIds[0] || null,
          photoIds: finalPhotoIds,
          sessionPhotoIds: finalPhotoIds,
          photoUrl: coverPath,
          saveMode: isBoxAlready ? 'separate' : (saveMode || 'separate'),
          userPickedMode: Boolean(userPickedMode),
          autoScan: true,
        });
      }
    },
  });
}

export function triggerDrawerDirectPhotoUpload(drawerId) {
  const input = document.getElementById(`drawer-direct-upload-${drawerId}`);
  if (input) input.click();
}

export async function handleDrawerDirectPhotoUpload(drawerId, e) {
  const files = Array.from(e?.target?.files || []).filter(Boolean);
  if (e?.target) e.target.value = '';
  if (!files.length) return;
  await uploadPhotosToCompartment(drawerId, files, { autoScan: false });
}

export async function deleteDrawerPhoto(drawerId, photoId, options = {}) {
  if (!photoId) return false;
  if (!options?.skipConfirm) {
    if (!(await confirmAction('Remove this photo?', { title: 'Remove photo?', confirmText: 'Remove' }))) {
      return false;
    }
  }
  try {
    await apiDelete(`/api/v1/locations/${drawerId}/photos/${photoId}`, 'Could not delete photo.');
    showToast('Photo removed.');
    await loadAllData();
    return true;
  } catch (err) {
    showToast(err.message, 'error');
    return false;
  }
}

export async function setLocationCoverPhoto(locId, photoUrl) {
  if (!locId || !photoUrl) return;
  try {
    await apiPatch(`/api/v1/locations/${locId}`, { container_photo: photoUrl }, 'Could not update cover photo.');
    closeModal('cover-photo-picker-modal');
    showToast('Cover photo updated!');
    await loadAllData();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

const overallViewerState = {
  locationId: null,
  index: 0,
  editMode: false,
};

function renderOverallPhotoViewerContent() {
  const loc = state.locationMap.get(Number(overallViewerState.locationId));
  const photos = loc ? getDrawerPhotosList(loc) : [];
  if (!loc || photos.length === 0) {
    closeModal('overall-photo-viewer-modal');
    return;
  }

  if (overallViewerState.index < 0) overallViewerState.index = photos.length - 1;
  if (overallViewerState.index >= photos.length) overallViewerState.index = 0;

  const current = photos[overallViewerState.index];
  const titleEl = document.getElementById('overall-viewer-title');
  const counterEl = document.getElementById('overall-viewer-counter');
  const imgEl = document.getElementById('overall-viewer-img');
  const prevBtn = document.getElementById('overall-viewer-prev-btn');
  const nextBtn = document.getElementById('overall-viewer-next-btn');
  const thumbsEl = document.getElementById('overall-viewer-thumbs');
  const editBtn = document.getElementById('overall-viewer-edit-btn');
  const editBar = document.getElementById('overall-viewer-edit-bar');
  const coverBtn = document.getElementById('overall-viewer-cover-btn');
  const removeBtn = document.getElementById('overall-viewer-remove-btn');

  if (titleEl) titleEl.textContent = current.caption || loc.name || 'Overall photo';
  if (counterEl) counterEl.textContent = `${overallViewerState.index + 1} / ${photos.length}`;
  if (imgEl) imgEl.src = current.url;
  if (prevBtn) prevBtn.style.display = photos.length > 1 ? 'inline-flex' : 'none';
  if (nextBtn) nextBtn.style.display = photos.length > 1 ? 'inline-flex' : 'none';

  if (thumbsEl) {
    if (photos.length > 1) {
      thumbsEl.style.display = 'flex';
      thumbsEl.innerHTML = photos.map((p, idx) => `
        <button
          type="button"
          class="overall-viewer-thumb-btn ${idx === overallViewerState.index ? 'active' : ''}"
          aria-label="Show photo ${idx + 1} of ${photos.length}"
          data-action="openOverallPhotoViewer"
          ${dataArgsAttr([Number(loc.id), idx, Boolean(overallViewerState.editMode)])}
          title="${escapeHtml(p.caption || `Photo ${idx + 1}`)}"
        >
          <img src="${escapeHtml(p.thumb || p.url)}" alt="${escapeHtml(p.caption || `Photo ${idx + 1}`)}" loading="lazy">
        </button>
      `).join('');
    } else {
      thumbsEl.style.display = 'none';
      thumbsEl.innerHTML = '';
    }
  }

  const editing = Boolean(overallViewerState.editMode);
  if (editBtn) {
    editBtn.textContent = editing ? 'Editing' : 'Edit';
    editBtn.classList.toggle('btn-primary', editing);
    editBtn.classList.toggle('btn-secondary', !editing);
  }
  if (editBar) editBar.hidden = !editing;
  if (coverBtn) {
    const isCover = sanitizePhotoUrl(loc.container_photo || '') === current.url;
    coverBtn.style.display = photos.length > 1 && !isCover ? 'inline-flex' : 'none';
  }
  if (removeBtn) {
    removeBtn.disabled = false;
  }
}

export function openOverallPhotoViewer(locationId, index = 0, keepEditMode = false) {
  const loc = state.locationMap.get(Number(locationId));
  const photos = loc ? getDrawerPhotosList(loc) : [];
  if (!loc || photos.length === 0) return;

  overallViewerState.locationId = Number(locationId);
  overallViewerState.index = Number(index) || 0;
  overallViewerState.editMode = Boolean(keepEditMode);

  renderOverallPhotoViewerContent();
  document.getElementById('overall-photo-viewer-modal')?.classList.add('open');
}

export function stepOverallPhotoViewer(delta) {
  overallViewerState.index += Number(delta) || 0;
  renderOverallPhotoViewerContent();
}

export function toggleOverallPhotoEditMode(forceState) {
  overallViewerState.editMode = typeof forceState === 'boolean'
    ? forceState
    : !overallViewerState.editMode;
  renderOverallPhotoViewerContent();
}

export function overallViewerAddPhoto() {
  const locId = Number(overallViewerState.locationId);
  if (!locId) return;
  closeModal('overall-photo-viewer-modal');
  openQuickPhotoModal({ kind: 'location-photo', id: locId, title: 'Add overall photo' });
}

export async function overallViewerScanPhoto() {
  const loc = state.locationMap.get(Number(overallViewerState.locationId));
  const photos = loc ? getDrawerPhotosList(loc) : [];
  const current = photos[overallViewerState.index];
  if (!loc || !current) return;
  closeModal('overall-photo-viewer-modal');
  await scanCompartmentPhotosWithAi(Number(loc.id), {
    photoId: current.id || null,
    photoUrl: current.url || null,
  });
}

export async function overallViewerScanAsBox() {
  const loc = state.locationMap.get(Number(overallViewerState.locationId));
  const photos = loc ? getDrawerPhotosList(loc) : [];
  const current = photos[overallViewerState.index];
  if (!loc || !current) return;
  closeModal('overall-photo-viewer-modal');
  const photoIds = current.id ? [Number(current.id)] : [];
  await scanCompartmentPhotosWithAi(Number(loc.id), {
    photoId: current.id || null,
    photoIds,
    sessionPhotoIds: photoIds,
    photoUrl: current.url || null,
    saveMode: 'box',
  });
}

export function overallViewerCropPhoto() {
  const loc = state.locationMap.get(Number(overallViewerState.locationId));
  const photos = loc ? getDrawerPhotosList(loc) : [];
  const current = photos[overallViewerState.index];
  if (!loc || !current) return;
  closeModal('overall-photo-viewer-modal');
  editExistingPhoto({ kind: 'bin', id: Number(loc.id), photoUrl: current.url, title: 'Edit overall photo' });
}

export async function overallViewerSetCover() {
  const loc = state.locationMap.get(Number(overallViewerState.locationId));
  const photos = loc ? getDrawerPhotosList(loc) : [];
  const current = photos[overallViewerState.index];
  if (!loc || !current) return;
  await setLocationCoverPhoto(Number(loc.id), current.url);
  overallViewerState.index = 0;
  renderOverallPhotoViewerContent();
}

export async function overallViewerRemovePhoto() {
  const loc = state.locationMap.get(Number(overallViewerState.locationId));
  const photos = loc ? getDrawerPhotosList(loc) : [];
  const current = photos[overallViewerState.index];
  if (!loc || !current) return;
  if (!(await confirmAction('Remove this photo?', { title: 'Remove photo?', confirmText: 'Remove' }))) {
    return;
  }

  return withSubmitLock('overall-viewer-remove-btn', 'Removing...', async () => {
    try {
      if (current.id) {
        await deleteDrawerPhoto(Number(loc.id), Number(current.id), { skipConfirm: true });
      } else {
        const patch = {};
        if (sanitizePhotoUrl(loc.container_photo || '') === current.url) patch.container_photo = null;
        if (sanitizePhotoUrl(loc.context_photo || '') === current.url) patch.context_photo = null;
        await apiPatch(`/api/v1/locations/${Number(loc.id)}`, patch, 'Could not remove photo.');
        showToast('Photo removed.');
        await loadAllData();
      }
      const updatedLoc = state.locationMap.get(Number(loc.id));
      const remaining = updatedLoc ? getDrawerPhotosList(updatedLoc) : [];
      if (remaining.length === 0) {
        closeModal('overall-photo-viewer-modal');
      } else {
        overallViewerState.index = Math.min(overallViewerState.index, remaining.length - 1);
        renderOverallPhotoViewerContent();
      }
    } catch (err) {
      showToast(err.message || 'Could not remove photo.', 'error');
    }
  });
}

export function openBoxCoverPhotoPicker(boxId) {
  const box = state.locationMap.get(boxId);
  if (!box) return;
  const photos = getDrawerPhotosList(box);
  const titleEl = document.getElementById('cover-photo-picker-title');
  const gridEl = document.getElementById('cover-photo-picker-grid');
  if (titleEl) titleEl.textContent = `Choose cover photo — ${box.name}`;
  if (gridEl) {
    const activeUrl = sanitizePhotoUrl(box.container_photo || '') || (photos[0]?.url || '');
    gridEl.innerHTML = photos.map((p) => {
      const isActive = p.url === activeUrl;
      return `
        <button
          type="button"
          class="cover-picker-option ${isActive ? 'is-active' : ''}"
          data-action="setLocationCoverPhoto"
          ${dataArgsAttr([Number(box.id), p.url])}
        >
          <img src="${escapeHtml(p.thumb || p.url)}" alt="${escapeHtml(p.caption || box.name)}" loading="lazy">
          ${isActive ? '<span class="cover-picker-active-tag">Current</span>' : ''}
        </button>
      `;
    }).join('');
  }
  document.getElementById('cover-photo-picker-modal')?.classList.add('open');
}

let drawerItemsViewMode = (typeof localStorage !== 'undefined' && localStorage.getItem('wims_drawer_view_mode')) === 'list' ? 'list' : 'grid';
let drawerPhotosExpanded = false;
let lastQuickAddFeedback = null;
let drawerInlineRenameId = null;
let drawerGenericReviewMode = false;
const drawerActivePhotoIdxByLoc = new Map();
const DRAWER_PHOTO_ZOOM_DEFAULT = 2.5;
const DRAWER_PHOTO_ZOOM_MIN = 1.5;
const DRAWER_PHOTO_ZOOM_MAX = 10;
const drawerPhotoZoomState = {
  drawerId: null,
  active: false,
  scale: DRAWER_PHOTO_ZOOM_DEFAULT,
  panX: 50,
  panY: 50,
};

function stepDrawerPhotoZoomScale(currentScale, direction) {
  const cur = Number(currentScale) || DRAWER_PHOTO_ZOOM_DEFAULT;
  if (direction > 0) {
    const step = cur >= 4 ? 1 : 0.5;
    return Math.min(DRAWER_PHOTO_ZOOM_MAX, Number((cur + step).toFixed(2)));
  }
  const step = cur > 4 ? 1 : 0.5;
  return Math.max(DRAWER_PHOTO_ZOOM_MIN, Number((cur - step).toFixed(2)));
}

function syncDrawerPhotoZoomButtons(drawerId) {
  if (typeof document === 'undefined' || !drawerId) return;
  const zoomOutBtn = document.getElementById(`drawer-photo-zoom-out-btn-${drawerId}`);
  const zoomInBtn = document.getElementById(`drawer-photo-zoom-in-btn-${drawerId}`);
  if (zoomOutBtn) zoomOutBtn.disabled = drawerPhotoZoomState.scale <= DRAWER_PHOTO_ZOOM_MIN;
  if (zoomInBtn) zoomInBtn.disabled = drawerPhotoZoomState.scale >= DRAWER_PHOTO_ZOOM_MAX;
}

function getSafeActivePhotoIndex(drawerId, totalPhotos) {
  if (!totalPhotos || totalPhotos <= 0) return 0;
  const raw = Number(drawerActivePhotoIdxByLoc.get(Number(drawerId))) || 0;
  return Math.max(0, Math.min(totalPhotos - 1, raw));
}

export function selectDrawerShowcasePhoto(drawerId, photoIndex) {
  const safeId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  if (!safeId) return;
  const drawer = state.locationMap.get(safeId);
  const photos = drawer ? getDrawerPhotosList(drawer) : [];
  const nextIdx = Math.max(0, Math.min(Math.max(0, photos.length - 1), Number(photoIndex) || 0));
  drawerActivePhotoIdxByLoc.set(safeId, nextIdx);
  drawerPhotoZoomState.panX = 50;
  drawerPhotoZoomState.panY = 50;
  renderDrawerView(safeId, { skipEntranceZoom: true });
}

export function toggleDrawerPhotoMagnify(drawerId, forceState = null) {
  const safeId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  if (!safeId) return;
  const nextActive = typeof forceState === 'boolean'
    ? forceState
    : !(drawerPhotoZoomState.active && drawerPhotoZoomState.drawerId === safeId);
  drawerPhotoZoomState.drawerId = safeId;
  drawerPhotoZoomState.active = nextActive;
  if (!nextActive) {
    drawerPhotoZoomState.scale = DRAWER_PHOTO_ZOOM_DEFAULT;
    drawerPhotoZoomState.panX = 50;
    drawerPhotoZoomState.panY = 50;
  }
  renderDrawerView(safeId, { skipEntranceZoom: true });
  if (typeof document !== 'undefined') {
    if (nextActive) {
      document.getElementById(`drawer-photo-stage-${safeId}`)?.focus?.();
    } else {
      document.getElementById(`drawer-photo-magnify-btn-${safeId}`)?.focus?.();
    }
  }
}

export function exitDrawerPhotoZoom() {
  if (!drawerPhotoZoomState.active || !drawerPhotoZoomState.drawerId) {
    return false;
  }
  toggleDrawerPhotoMagnify(drawerPhotoZoomState.drawerId, false);
  return true;
}

export function stepDrawerPhotoZoom(drawerId, direction) {
  const safeId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  const dir = Number(direction) || 0;
  if (!safeId || !dir) return;
  if (!(drawerPhotoZoomState.active && drawerPhotoZoomState.drawerId === safeId)) {
    drawerPhotoZoomState.drawerId = safeId;
    drawerPhotoZoomState.active = true;
    drawerPhotoZoomState.scale = stepDrawerPhotoZoomScale(DRAWER_PHOTO_ZOOM_DEFAULT, dir);
    renderDrawerView(safeId, { skipEntranceZoom: true });
    return;
  }
  drawerPhotoZoomState.scale = stepDrawerPhotoZoomScale(drawerPhotoZoomState.scale, dir);
  if (typeof document !== 'undefined') {
    const stage = document.getElementById(`drawer-photo-stage-${safeId}`);
    const img = stage?.querySelector?.('.drawer-photo-stage-img');
    const hintEl = stage?.querySelector?.('.drawer-photo-stage-hint');
    const statusEl = document.getElementById(`drawer-photo-zoom-status-${safeId}`);
    if (img) {
      applyKeyboardZoomTransform(img, statusEl, hintEl, false, safeId);
      return;
    }
  }
  renderDrawerView(safeId, { skipEntranceZoom: true });
}

export function openDrawerActivePhotoViewer(drawerId) {
  const safeId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  if (!safeId) return;
  const drawer = state.locationMap.get(safeId);
  const photos = drawer ? getDrawerPhotosList(drawer) : [];
  const activeIdx = getSafeActivePhotoIndex(safeId, photos.length);
  openOverallPhotoViewer(safeId, activeIdx);
}

function getRenderedImageBounds(imgEl, containerRect) {
  const nw = Number(imgEl?.naturalWidth) || 0;
  const nh = Number(imgEl?.naturalHeight) || 0;
  const cw = containerRect.width;
  const ch = containerRect.height;
  if (!nw || !nh || !cw || !ch) {
    return { left: 0, top: 0, width: cw, height: ch };
  }
  const imgRatio = nw / nh;
  const boxRatio = cw / ch;
  let width = cw;
  let height = ch;
  if (imgRatio > boxRatio) {
    height = cw / imgRatio;
  } else {
    width = ch * imgRatio;
  }
  return {
    left: (cw - width) / 2,
    top: (ch - height) / 2,
    width,
    height,
  };
}

let drawerPhotoZoomStatusTimer = null;

function escapeCssUrl(url) {
  return String(url || '').replace(/\\/g, '\\\\').replace(/"/g, '\\"');
}

function formatStageHintText(isZoomed) {
  if (isZoomed) {
    return `${drawerPhotoZoomState.scale.toFixed(1)}× · Scroll or ± zoom · Drag pan · Click or Esc exit`;
  }
  return 'Hover to magnify · Click to zoom';
}

function applyKeyboardZoomTransform(
  imgEl,
  statusEl,
  hintEl = null,
  deferStatus = false,
  drawerId = drawerPhotoZoomState.drawerId
) {
  if (!imgEl) return;
  if (drawerPhotoZoomStatusTimer) {
    clearTimeout(drawerPhotoZoomStatusTimer);
    drawerPhotoZoomStatusTimer = null;
  }
  if (drawerPhotoZoomState.active) {
    imgEl.style.transformOrigin = `${drawerPhotoZoomState.panX}% ${drawerPhotoZoomState.panY}%`;
    imgEl.style.transform = `scale(${drawerPhotoZoomState.scale})`;
    if (hintEl) hintEl.textContent = formatStageHintText(true);
    syncDrawerPhotoZoomButtons(drawerId);
    if (statusEl) {
      const msg = `Zoomed ${drawerPhotoZoomState.scale.toFixed(1)}x. Use arrow keys to pan, scroll or plus/minus to zoom up to 10x, Escape to exit.`;
      if (deferStatus && typeof setTimeout === 'function') {
        drawerPhotoZoomStatusTimer = setTimeout(() => {
          drawerPhotoZoomStatusTimer = null;
          if (drawerPhotoZoomState.active && statusEl.isConnected !== false) {
            statusEl.textContent = msg;
          }
        }, 40);
      } else {
        statusEl.textContent = msg;
      }
    }
  } else {
    imgEl.style.transformOrigin = '50% 50%';
    imgEl.style.transform = '';
    if (hintEl) hintEl.textContent = formatStageHintText(false);
    if (statusEl) {
      statusEl.textContent = '';
    }
  }
}

function setupDrawerPhotoMagnifier(drawerId) {
  if (typeof document === 'undefined') return;
  const stage = document.getElementById(`drawer-photo-stage-${drawerId}`);
  if (!stage || typeof stage.addEventListener !== 'function') return;
  const img = stage.querySelector?.('.drawer-photo-stage-img');
  const lens = stage.querySelector?.('.drawer-photo-magnifier-lens');
  const hintEl = stage.querySelector?.('.drawer-photo-stage-hint');
  const statusEl = document.getElementById(`drawer-photo-zoom-status-${drawerId}`);
  if (!img) return;

  const isZoomedForThisDrawer = Boolean(
    drawerPhotoZoomState.active && drawerPhotoZoomState.drawerId === drawerId
  );
  if (isZoomedForThisDrawer) {
    applyKeyboardZoomTransform(img, statusEl, hintEl, true, drawerId);
  } else {
    img.style.transformOrigin = '50% 50%';
    img.style.transform = '';
  }

  let lastBgUrl = '';
  const dragState = {
    active: false,
    pointerId: null,
    startX: 0,
    startY: 0,
    startPanX: 50,
    startPanY: 50,
    moved: false,
  };

  const hideLens = () => {
    if (!lens) return;
    lens.classList.remove('is-visible');
    stage.classList.remove('is-magnifying');
  };

  const updateLens = (clientX, clientY) => {
    if (!lens) return;
    if (drawerPhotoZoomState.active && drawerPhotoZoomState.drawerId === drawerId) {
      hideLens();
      return;
    }
    const lensZoom = 2.5;
    const stageRect = stage.getBoundingClientRect();
    const bounds = getRenderedImageBounds(img, stageRect);
    const relX = clientX - stageRect.left - bounds.left;
    const relY = clientY - stageRect.top - bounds.top;
    if (relX < 0 || relY < 0 || relX > bounds.width || relY > bounds.height) {
      hideLens();
      return;
    }
    const lensHalfW = (lens.offsetWidth || 168) / 2;
    const lensHalfH = (lens.offsetHeight || 168) / 2;
    const clampedLeft = Math.max(lensHalfW + 8, Math.min(stageRect.width - lensHalfW - 8, clientX - stageRect.left));
    const clampedTop = Math.max(lensHalfH + 8, Math.min(stageRect.height - lensHalfH - 8, clientY - stageRect.top));

    const srcUrl = img.currentSrc || img.src || '';
    if (srcUrl && srcUrl !== lastBgUrl) {
      lastBgUrl = srcUrl;
      lens.style.backgroundImage = `url("${escapeCssUrl(srcUrl)}")`;
    }

    const bgX = lensHalfW - (relX * lensZoom);
    const bgY = lensHalfH - (relY * lensZoom);
    lens.style.left = `${clampedLeft}px`;
    lens.style.top = `${clampedTop}px`;
    lens.style.backgroundSize = `${bounds.width * lensZoom}px ${bounds.height * lensZoom}px`;
    lens.style.backgroundPosition = `${bgX}px ${bgY}px`;
    lens.classList.add('is-visible');
    stage.classList.add('is-magnifying');
  };

  stage.addEventListener('pointerdown', (ev) => {
    if (ev.button !== 0) return;
    if (ev.target?.closest?.('button, .drawer-photo-stage-hint')) return;
    if (!(drawerPhotoZoomState.active && drawerPhotoZoomState.drawerId === drawerId)) return;
    dragState.active = true;
    dragState.pointerId = ev.pointerId ?? null;
    dragState.startX = ev.clientX;
    dragState.startY = ev.clientY;
    dragState.startPanX = drawerPhotoZoomState.panX;
    dragState.startPanY = drawerPhotoZoomState.panY;
    dragState.moved = false;
    stage.classList.add('is-dragging');
    try {
      if (dragState.pointerId !== null && typeof stage.setPointerCapture === 'function') {
        stage.setPointerCapture(dragState.pointerId);
      }
    } catch { /* ignore unsupported pointer capture */ }
  });

  stage.addEventListener('pointerenter', (ev) => {
    if (ev.pointerType && ev.pointerType !== 'mouse') return;
    updateLens(ev.clientX, ev.clientY);
  });

  stage.addEventListener('pointermove', (ev) => {
    if (dragState.active) {
      const dx = ev.clientX - dragState.startX;
      const dy = ev.clientY - dragState.startY;
      if (Math.hypot(dx, dy) > 4) {
        dragState.moved = true;
      }
      if (dragState.moved) {
        const stageRect = stage.getBoundingClientRect();
        const w = Math.max(1, stageRect.width || 1);
        const h = Math.max(1, stageRect.height || 1);
        const zoomFactor = Math.max(1, drawerPhotoZoomState.scale - 1);
        drawerPhotoZoomState.panX = Math.max(0, Math.min(100, dragState.startPanX - ((dx / w) * 100) / zoomFactor));
        drawerPhotoZoomState.panY = Math.max(0, Math.min(100, dragState.startPanY - ((dy / h) * 100) / zoomFactor));
        applyKeyboardZoomTransform(img, null, hintEl, false, drawerId);
      }
      return;
    }
    if (ev.pointerType && ev.pointerType !== 'mouse') return;
    updateLens(ev.clientX, ev.clientY);
  });

  const endDrag = () => {
    if (!dragState.active) return;
    dragState.active = false;
    dragState.pointerId = null;
    stage.classList.remove('is-dragging');
  };

  stage.addEventListener('pointerup', endDrag);
  stage.addEventListener('pointercancel', endDrag);
  stage.addEventListener('pointerleave', () => {
    endDrag();
    hideLens();
  });

  stage.addEventListener('click', (ev) => {
    if (ev.target?.closest?.('button, .drawer-photo-stage-hint')) return;
    if (dragState.moved) {
      dragState.moved = false;
      return;
    }
    const zoomed = drawerPhotoZoomState.active && drawerPhotoZoomState.drawerId === drawerId;
    if (zoomed) {
      toggleDrawerPhotoMagnify(drawerId, false);
      return;
    }
    const stageRect = stage.getBoundingClientRect();
    const bounds = getRenderedImageBounds(img, stageRect);
    const relX = ev.clientX - stageRect.left - bounds.left;
    const relY = ev.clientY - stageRect.top - bounds.top;
    if (relX >= 0 && relY >= 0 && relX <= bounds.width && relY <= bounds.height) {
      drawerPhotoZoomState.panX = Math.max(0, Math.min(100, (relX / Math.max(1, bounds.width)) * 100));
      drawerPhotoZoomState.panY = Math.max(0, Math.min(100, (relY / Math.max(1, bounds.height)) * 100));
    } else {
      drawerPhotoZoomState.panX = 50;
      drawerPhotoZoomState.panY = 50;
    }
    toggleDrawerPhotoMagnify(drawerId, true);
  });

  stage.addEventListener('wheel', (ev) => {
    if (!(drawerPhotoZoomState.active && drawerPhotoZoomState.drawerId === drawerId)) return;
    const deltaY = Number(ev.deltaY) || 0;
    if (!deltaY) return;
    ev.preventDefault();
    drawerPhotoZoomState.scale = stepDrawerPhotoZoomScale(
      drawerPhotoZoomState.scale,
      deltaY < 0 ? 1 : -1
    );
    applyKeyboardZoomTransform(img, statusEl, hintEl, false, drawerId);
  }, { passive: false });

  stage.addEventListener('keydown', (ev) => {
    if (!drawerPhotoZoomState.active || drawerPhotoZoomState.drawerId !== drawerId) return;
    const step = drawerPhotoZoomState.scale > 4 ? Math.max(3, Math.round(25 / drawerPhotoZoomState.scale)) : 10;
    let handled = true;
    if (ev.key === 'ArrowLeft') {
      drawerPhotoZoomState.panX = Math.max(0, drawerPhotoZoomState.panX - step);
    } else if (ev.key === 'ArrowRight') {
      drawerPhotoZoomState.panX = Math.min(100, drawerPhotoZoomState.panX + step);
    } else if (ev.key === 'ArrowUp') {
      drawerPhotoZoomState.panY = Math.max(0, drawerPhotoZoomState.panY - step);
    } else if (ev.key === 'ArrowDown') {
      drawerPhotoZoomState.panY = Math.min(100, drawerPhotoZoomState.panY + step);
    } else if (ev.key === '+' || ev.key === '=') {
      drawerPhotoZoomState.scale = stepDrawerPhotoZoomScale(drawerPhotoZoomState.scale, 1);
    } else if (ev.key === '-' || ev.key === '_') {
      drawerPhotoZoomState.scale = stepDrawerPhotoZoomScale(drawerPhotoZoomState.scale, -1);
    } else if (ev.key === 'Escape') {
      ev.preventDefault();
      ev.stopPropagation?.();
      toggleDrawerPhotoMagnify(drawerId, false);
      return;
    } else {
      handled = false;
    }
    if (handled) {
      ev.preventDefault();
      applyKeyboardZoomTransform(img, statusEl, hintEl, false, drawerId);
    }
  });
}

export function setDrawerItemsViewMode(mode, drawerId) {
  drawerItemsViewMode = mode === 'grid' ? 'grid' : 'list';
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem('wims_drawer_view_mode', drawerItemsViewMode);
  } catch { /* ignore storage errors */ }
  const targetId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  if (targetId) renderDrawerView(targetId);
}

const drawerPhotoBoxModeByLoc = new Map();
const drawerPhotoBoxSelectionByLoc = new Map();
const drawerPhotoBoxNameDraftByLoc = new Map();
const drawerPhotoBoxLabelDraftByLoc = new Map();

export function toggleDrawerPhotosStrip(drawerId) {
  drawerPhotosExpanded = !drawerPhotosExpanded;
  const targetId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  if (!drawerPhotosExpanded && targetId) {
    drawerPhotoBoxModeByLoc.set(targetId, false);
  }
  if (targetId) renderDrawerView(targetId);
}

export function toggleDrawerPhotoBoxMode(drawerId, forceActive = null) {
  const safeId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  if (!safeId) return;
  const next = forceActive === null ? !drawerPhotoBoxModeByLoc.get(safeId) : Boolean(forceActive);
  drawerPhotoBoxModeByLoc.set(safeId, next);
  if (next) {
    drawerPhotosExpanded = true;
  } else {
    drawerPhotoBoxSelectionByLoc.set(safeId, []);
  }
  renderDrawerView(safeId);
}

export function toggleDrawerPhotoBoxSelection(drawerId, photoId) {
  const safeId = Number(drawerId);
  const pid = Number(photoId);
  if (!safeId || !pid) return;
  const current = [...(drawerPhotoBoxSelectionByLoc.get(safeId) || [])];
  const idx = current.indexOf(pid);
  if (idx === -1) {
    current.push(pid);
  } else {
    current.splice(idx, 1);
  }
  drawerPhotoBoxSelectionByLoc.set(safeId, current);
  renderDrawerView(safeId);
}

export function selectAllDrawerBoxPhotos(drawerId, selectAll = true) {
  const safeId = Number(drawerId);
  const loc = state.locationMap.get(safeId);
  if (!safeId || !loc) return;
  if (!selectAll) {
    drawerPhotoBoxSelectionByLoc.set(safeId, []);
  } else {
    const ids = getDrawerPhotosList(loc).map(p => Number(p.id)).filter(Boolean);
    drawerPhotoBoxSelectionByLoc.set(safeId, ids);
  }
  renderDrawerView(safeId);
}

export function updateDrawerPhotoBoxDraft(drawerId, field, value) {
  const safeId = Number(drawerId);
  if (!safeId) return;
  if (field === 'name') {
    drawerPhotoBoxNameDraftByLoc.set(safeId, String(value || ''));
  } else if (field === 'label') {
    drawerPhotoBoxLabelDraftByLoc.set(safeId, String(value || ''));
  }
}

export async function scanSelectedPhotosAsBox(drawerId) {
  const safeId = Number(drawerId);
  if (!safeId) return;
  const selectedIds = [...(drawerPhotoBoxSelectionByLoc.get(safeId) || [])].map(Number).filter(Boolean);
  if (!selectedIds.length) {
    showToast('Select 1 or more photos that belong to this container first.', 'error');
    return;
  }
  const nameInput = document.getElementById(`drawer-box-group-name-${safeId}`);
  const labelInput = document.getElementById(`drawer-box-group-label-${safeId}`);
  const boxName = (nameInput ? nameInput.value : (drawerPhotoBoxNameDraftByLoc.get(safeId) || '')).trim();
  const boxLabel = (labelInput ? labelInput.value : (drawerPhotoBoxLabelDraftByLoc.get(safeId) || '')).trim().slice(0, 40);

  const loc = state.locationMap.get(safeId);
  const photos = loc ? getDrawerPhotosList(loc) : [];
  const firstMatch = photos.find(p => Number(p.id) === selectedIds[0]);

  drawerPhotoBoxModeByLoc.set(safeId, false);
  drawerPhotoBoxSelectionByLoc.set(safeId, []);
  drawerPhotoBoxNameDraftByLoc.delete(safeId);
  drawerPhotoBoxLabelDraftByLoc.delete(safeId);
  renderDrawerView(safeId);

  await scanCompartmentPhotosWithAi(safeId, {
    photoId: selectedIds[0],
    photoIds: selectedIds,
    sessionPhotoIds: selectedIds,
    photoUrl: firstMatch?.url || null,
    saveMode: 'box',
    initialBoxName: boxName,
    initialBoxLabel: boxLabel,
  });
}

export async function createEmptyBoxFromSelectedPhotos(drawerId) {
  const safeId = Number(drawerId);
  if (!safeId) return;
  const selectedIds = [...(drawerPhotoBoxSelectionByLoc.get(safeId) || [])].map(Number).filter(Boolean);
  if (!selectedIds.length) {
    showToast('Select 1 or more photos first.', 'error');
    return;
  }
  const loc = state.locationMap.get(safeId);
  const photos = loc ? getDrawerPhotosList(loc) : [];
  const selectedPhotos = selectedIds
    .map(id => photos.find(p => Number(p.id) === id))
    .filter(Boolean);
  if (!selectedPhotos.length) return;

  const nameInput = document.getElementById(`drawer-box-group-name-${safeId}`);
  const labelInput = document.getElementById(`drawer-box-group-label-${safeId}`);
  const rawName = (nameInput ? nameInput.value : (drawerPhotoBoxNameDraftByLoc.get(safeId) || '')).trim();
  const boxLabel = (labelInput ? labelInput.value : (drawerPhotoBoxLabelDraftByLoc.get(safeId) || '')).trim().slice(0, 40) || null;
  const boxName = rawName || (boxLabel ? `Box ${boxLabel}` : `Box in ${loc?.name || 'Drawer'}`);

  return withSubmitLock(`drawer-box-group-empty-btn-${safeId}`, 'Creating...', async () => {
    try {
      const createdBox = await apiPost(
        '/api/v1/locations',
        {
          name: boxName.slice(0, 120),
          label: boxLabel,
          location_type: 'box',
          parent_id: safeId,
          container_photo: selectedPhotos[0].url,
        },
        'Could not create container.'
      );
      if (createdBox && createdBox.id) {
        for (const sp of selectedPhotos.slice(1)) {
          await apiPost(
            `/api/v1/locations/${createdBox.id}/photos/attach`,
            { photo_path: sp.url, photo_type: 'container' },
            'Could not attach photo to container.'
          );
        }
        for (const sp of selectedPhotos) {
          if (sp.id) {
            await apiDelete(`/api/v1/locations/${safeId}/photos/${sp.id}`, 'Could not move photo from drawer.');
          }
        }
        expandSubBox(createdBox.id);
      }
      drawerPhotoBoxModeByLoc.set(safeId, false);
      drawerPhotoBoxSelectionByLoc.set(safeId, []);
      drawerPhotoBoxNameDraftByLoc.delete(safeId);
      drawerPhotoBoxLabelDraftByLoc.delete(safeId);
      showToast(`Created container "${boxName}" with ${pluralize(selectedPhotos.length, 'photo')}!`);
      await loadAllData();
    } catch (err) {
      showToast(err.message || 'Could not create container.', 'error');
    }
  });
}

export function dismissQuickAddFeedback(drawerId) {
  lastQuickAddFeedback = null;
  const targetId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  if (targetId) renderDrawerView(targetId);
}

export function toggleQuickAddMoreMenu(e) {
  if (e) e.stopPropagation();
  const menu = document.getElementById('drawer-quick-add-more-menu');
  const btn = document.getElementById('drawer-quick-add-more-btn');
  if (!menu) return;
  const willOpen = Boolean(menu.hidden);
  menu.hidden = !willOpen;
  if (btn) btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
}

export function startInlineItemRename(itemId) {
  const safeId = Number(itemId);
  if (!safeId) return;
  drawerInlineRenameId = safeId;
  const targetId = state.currentLocationId || lastRenderedDrawerId;
  if (targetId) renderDrawerView(targetId);
  requestAnimationFrame(() => {
    const input = document.getElementById(`inline-item-rename-${safeId}`);
    if (input) {
      input.focus();
      input.select();
    }
  });
}

export function cancelInlineItemRename() {
  drawerInlineRenameId = null;
  const targetId = state.currentLocationId || lastRenderedDrawerId;
  if (targetId) renderDrawerView(targetId);
}

export async function saveInlineItemRename(itemId) {
  const safeId = Number(itemId);
  const input = document.getElementById(`inline-item-rename-${safeId}`);
  const nextName = (input?.value || '').trim();
  if (!nextName) {
    showToast('Item name cannot be empty.', 'error');
    return;
  }
  try {
    await apiPatch(`/api/v1/items/${safeId}`, { name: nextName }, 'Could not rename item.');
    drawerInlineRenameId = null;
    await loadAllData();
    if (drawerGenericReviewMode) {
      const targetId = Number(state.currentLocationId || lastRenderedDrawerId);
      const remaining = state.items.filter(
        it => Number(it.location_id) === targetId && isGenericAiItemName(it.name)
      );
      if (remaining.length > 0) {
        startInlineItemRename(remaining[0].id);
      } else {
        drawerGenericReviewMode = false;
        if (targetId) renderDrawerView(targetId);
      }
    }
    showToast('Item renamed.');
  } catch (err) {
    showToast(err.message || 'Could not rename item.', 'error');
  }
}

export function toggleGenericReviewMode(drawerId) {
  const targetId = Number(drawerId) || state.currentLocationId || lastRenderedDrawerId;
  drawerGenericReviewMode = !drawerGenericReviewMode;
  if (drawerGenericReviewMode && targetId) {
    const firstGeneric = state.items.find(
      it => Number(it.location_id) === Number(targetId) && isGenericAiItemName(it.name)
    );
    drawerInlineRenameId = firstGeneric ? Number(firstGeneric.id) : null;
  } else {
    drawerInlineRenameId = null;
  }
  if (targetId) renderDrawerView(targetId);
  if (drawerGenericReviewMode && drawerInlineRenameId) {
    const focusId = drawerInlineRenameId;
    requestAnimationFrame(() => {
      const input = document.getElementById(`inline-item-rename-${focusId}`);
      if (input) {
        input.focus();
        input.select();
      }
    });
  }
}

export async function deleteDrawerFromMenu(drawerId) {
  const loc = state.locationMap.get(Number(drawerId));
  if (!loc) return;
  if (!(await confirmAction(`Delete "${loc.name}"?`, { title: 'Delete drawer?', confirmText: 'Delete' }))) return;
  try {
    await apiDelete(`/api/v1/locations/${loc.id}`, 'Could not delete drawer.');
    showToast(`${loc.name} deleted.`);
    const parent = loc.parent_id ? state.locationMap.get(loc.parent_id) : null;
    await loadAllData();
    if (parent && getLocType(parent) === 'container') {
      navToStorageUnit(parent.id, true);
    } else if (parent && !isUnknownPlaceholder(parent)) {
      navToDrawer(parent.id, true);
    } else {
      navToHome();
    }
  } catch (err) {
    showToast(err.message || 'Could not delete drawer.', 'error');
  }
}

export async function quickAddDrawerItems(drawerId) {
  const safeId = Number(drawerId);
  const input = document.getElementById(`drawer-quick-add-${safeId}`);
  const raw = (input?.value || '').trim();
  if (!raw) {
    showToast('Type an item name, comma/line list, or paste JSON first.', 'error');
    input?.focus();
    return;
  }
  const result = await quickAddItemsToCompartment(safeId, raw);
  if (result) {
    if (input) input.value = '';
    lastQuickAddFeedback = Array.isArray(result.created) && result.created.length > 0
      ? {
        drawerId: safeId,
        items: result.created.map(i => ({ name: i.name, quantity: Number(i.quantity) || 1 })),
      }
      : null;
    if (state.currentView === 'drawer' && Number(state.currentLocationId) === safeId) {
      renderDrawerView(safeId);
    }
  }
}


export async function adjustDrawerItemQty(itemId, delta) {
  const item = state.items.find(i => i.id === itemId);
  if (!item) return;

  let entry = itemQtySyncState.get(itemId);
  if (entry && entry.deleting) return;

  const baseQty = entry
    ? entry.targetQty
    : (item.quantity === null || item.quantity === undefined ? 1 : Number(item.quantity));
  const nextQty = baseQty + delta;

  if (nextQty <= 0 && !(await confirmAction(`Remove "${item.name}" from this bin?`, { title: 'Remove item?', confirmText: 'Remove' }))) return;

  if (!entry) {
    entry = { targetQty: nextQty, running: false, deleting: false };
    itemQtySyncState.set(itemId, entry);
  } else {
    entry.targetQty = nextQty;
  }

  if (nextQty > 0) {
    item.quantity = nextQty;
    renderCurrentWorkspace();
  }

  if (entry.running) return;
  entry.running = true;

  try {
    let deleted = false;
    let lastUpdated = null;
    while (true) {
      const desiredQty = entry.targetQty;
      if (desiredQty <= 0) {
        entry.deleting = true;
        await apiDelete(`/api/v1/items/${itemId}`, 'Could not remove item.');
        deleted = true;
        showToast(`Moved "${item.name}" to Trash.`);
        break;
      }
      lastUpdated = await apiPatch(`/api/v1/items/${itemId}`, { quantity: desiredQty }, 'Could not update quantity.');
      if (entry.targetQty === desiredQty) break;
    }
    itemQtySyncState.delete(itemId);
    if (deleted) {
      removeItemFromState(itemId, { locationId: item.location_id, category: item.category });
    } else if (lastUpdated && lastUpdated.id != null) {
      upsertItemInState(lastUpdated, { isNew: false });
    }
    renderCurrentWorkspace();
  } catch (err) {
    itemQtySyncState.delete(itemId);
    showToast(err.message, 'error');
    await loadAllData();
  }
}

export async function removeDrawerItem(itemId) {
  const item = state.items.find(i => i.id === itemId);
  if (!item) return;
  if (!(await confirmAction(`Remove "${item.name}"?`, { title: 'Remove item?', confirmText: 'Remove' }))) return;
  try {
    await apiDelete(`/api/v1/items/${itemId}`, 'Could not remove item.');
    removeItemFromState(itemId, { locationId: item.location_id, category: item.category });
    showToast(`Moved "${item.name}" to Trash.`);
    renderCurrentWorkspace();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function summarizeDrawerItemDescription(description) {
  if (!description) return '';
  const parsed = parseItemDescriptionAndParts(description);
  if (parsed.parts.length > 0) {
    const preview = parsed.parts.slice(0, 3).map(p => (p.qty > 1 ? `${p.qty}x ${p.name}` : p.name)).join(', ');
    const more = parsed.parts.length > 3 ? ` +${parsed.parts.length - 3} more` : '';
    return `${pluralize(parsed.parts.length, 'part')}: ${preview}${more}`;
  }
  return String(description).trim();
}

export function toggleItemRowMenu(itemId, e) {
  if (e) e.stopPropagation();
  const targetMenu = document.getElementById(`item-row-menu-${itemId}`);
  const wasOpen = Boolean(targetMenu && !targetMenu.hidden);
  document.querySelectorAll('.drawer-row-menu').forEach(m => {
    m.hidden = true;
    const btn = m.closest?.('.drawer-row-more-wrap')?.querySelector?.('.drawer-row-more-btn');
    if (btn) btn.setAttribute?.('aria-expanded', 'false');
  });
  if (targetMenu) {
    targetMenu.hidden = wasOpen;
    const btn = targetMenu.closest?.('.drawer-row-more-wrap')?.querySelector?.('.drawer-row-more-btn');
    if (btn) btn.setAttribute?.('aria-expanded', wasOpen ? 'false' : 'true');
  }
}

export function toggleBoxRowMenu(boxId, e) {
  if (e) e.stopPropagation();
  const targetMenu = document.getElementById(`box-row-menu-${boxId}`);
  const wasOpen = Boolean(targetMenu && !targetMenu.hidden);
  document.querySelectorAll('.drawer-row-menu').forEach(m => {
    m.hidden = true;
    const btn = m.closest?.('.drawer-row-more-wrap')?.querySelector?.('.drawer-row-more-btn');
    if (btn) btn.setAttribute?.('aria-expanded', 'false');
  });
  if (targetMenu) {
    targetMenu.hidden = wasOpen;
    const btn = targetMenu.closest?.('.drawer-row-more-wrap')?.querySelector?.('.drawer-row-more-btn');
    if (btn) btn.setAttribute?.('aria-expanded', wasOpen ? 'false' : 'true');
  }
}

if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
  document.addEventListener('click', (e) => {
    if (!e.target?.closest?.('.drawer-row-more-wrap')) {
      document.querySelectorAll('.drawer-row-menu').forEach(m => {
        m.hidden = true;
        const btn = m.closest?.('.drawer-row-more-wrap')?.querySelector?.('.drawer-row-more-btn');
        if (btn) btn.setAttribute?.('aria-expanded', 'false');
      });
    }
    if (!e.target?.closest?.('.unit-more-wrap')) {
      const dm = document.getElementById('drawer-more-menu');
      if (dm) dm.hidden = true;
      const dBtn = document.getElementById('drawer-more-btn');
      if (dBtn) dBtn.setAttribute?.('aria-expanded', 'false');
      const qm = document.getElementById('drawer-quick-add-more-menu');
      if (qm) qm.hidden = true;
      const qBtn = document.getElementById('drawer-quick-add-more-btn');
      if (qBtn) qBtn.setAttribute?.('aria-expanded', 'false');
    }
  });
}

function isGenericAiItemName(name) {
  const n = String(name || '').trim().toLowerCase();
  if (!n) return false;
  if (n.startsWith('unknown ')) return true;
  return /^(silver|black|yellow|white|gray|grey|red|blue|green|orange|brown|clear|plastic|metal)\s+(electronic\s+)?(module|component|part|item|device|board|box|bag|tool|adapter|cable)$/.test(n);
}

function getCleanDrawerItemMeta(item) {
  const rawSnippet = summarizeDrawerItemDescription(item.description);
  if (!rawSnippet) return [];
  const norm = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const isUnknownDesc = /^unknown\b/i.test(rawSnippet.trim());
  const isDuplicateName = norm(rawSnippet) === norm(item.name);
  if (isUnknownDesc || isDuplicateName) return [];
  return [rawSnippet];
}

function renderDrawerItemCard(item, mode = 'list') {
  const safeId = Number(item.id);
  const qty = item.quantity === null || item.quantity === undefined ? 1 : Number(item.quantity);
  const thumb = sanitizePhotoUrl(item.item_thumbnail || item.item_photo || '');
  const metaParts = getCleanDrawerItemMeta(item, qty);
  const isInlineRenaming = drawerInlineRenameId === safeId;
  const qtyChipHtml = qty > 1 ? `<span class="drawer-item-qty-chip">Qty ${qty}</span>` : '';

  const inlineRenameHtml = `
    <div class="drawer-item-inline-rename" data-action="noop" data-stop-propagation>
      <input
        type="text"
        id="inline-item-rename-${safeId}"
        class="drawer-item-inline-rename-input"
        value="${escapeHtml(item.name)}"
        aria-label="Item name"
        data-keydown-action="handleInlineItemRenameKeydown"
        ${dataArgsAttr([safeId, { $ref: 'event' }], 'data-keydown-args')}
      >
      <button type="button" class="btn btn-primary btn-xs" data-action="saveInlineItemRename" ${dataArgsAttr([safeId])}>Save</button>
      <button type="button" class="btn btn-secondary btn-xs" data-action="cancelInlineItemRename">Cancel</button>
    </div>
  `;

  const menuHtml = `
    <div class="drawer-item-actions drawer-row-more-wrap" data-action="noop" data-stop-propagation>
      <button
        type="button"
        class="btn btn-secondary btn-xs drawer-row-more-btn"
        aria-haspopup="menu"
        aria-expanded="false"
        aria-label="Item actions"
        title="More actions"
        data-action="toggleItemRowMenu"
        ${dataArgsAttr([safeId, { $ref: 'event' }])}
      >${lucideIcon('moreHorizontal', '', 15)}</button>
      <div id="item-row-menu-${safeId}" class="unit-more-menu drawer-row-menu" role="menu" hidden>
        <button type="button" class="unit-more-item" role="menuitem" data-action="startInlineItemRename" ${dataArgsAttr([safeId])}>
          ${lucideIcon('pencil', '', 14)} Rename
        </button>
        <div class="drawer-row-menu-qty">
          <span class="drawer-row-menu-qty-label">Qty</span>
          <div class="drawer-row-menu-qty-controls">
            <button type="button" class="btn btn-secondary btn-xs" title="Decrease quantity" aria-label="Decrease quantity" data-action="adjustDrawerItemQty" ${dataArgsAttr([safeId, -1])}>−</button>
            <span class="drawer-item-qty">${qty}</span>
            <button type="button" class="btn btn-secondary btn-xs" title="Increase quantity" aria-label="Increase quantity" data-action="adjustDrawerItemQty" ${dataArgsAttr([safeId, 1])}>+</button>
          </div>
        </div>
        <button type="button" class="unit-more-item" role="menuitem" data-action="editItemFromView" ${dataArgsAttr([safeId])}>
          ${lucideIcon('pencil', '', 14)} Edit item
        </button>
        <button type="button" class="unit-more-item" role="menuitem" data-action="openConvertItemToBoxModal" ${dataArgsAttr([safeId])}>
          ${lucideIcon('package', '', 14)} Convert to Box / Container
        </button>
        <button type="button" class="unit-more-item" role="menuitem" data-action="openQuickPhotoModal" ${dataArgsAttr([{ kind: 'item', id: safeId, title: 'Replace item photo' }])}>
          ${lucideIcon('camera', '', 14)} Replace photo
        </button>
        <button type="button" class="unit-more-item" role="menuitem" data-action="findAndImportItemPhoto" ${dataArgsAttr([safeId])}>
          ${lucideIcon('search', '', 14)} Auto-find photo
        </button>
        <button type="button" class="unit-more-item unit-more-item-danger" role="menuitem" data-action="removeDrawerItem" ${dataArgsAttr([safeId])}>
          ${lucideIcon('x', '', 14)} Remove
        </button>
      </div>
    </div>
  `;

  if (mode === 'grid') {
    return `
      <div class="drawer-item-grid-card" ${isInlineRenaming ? '' : `data-action="navToItem" ${dataArgsAttr([safeId, true])}`}>
        <div class="drawer-item-grid-media">
          ${thumb
        ? `<img class="drawer-item-grid-img" src="${escapeHtml(thumb)}" alt="${escapeHtml(item.name)}" loading="lazy">`
        : `<div class="drawer-item-grid-empty">${lucideIcon('package', '', 28)}</div>`}
          ${qty > 1 ? `<span class="drawer-item-grid-qty">×${qty}</span>` : ''}
          ${menuHtml}
        </div>
        <div class="drawer-item-grid-body">
          ${isInlineRenaming ? inlineRenameHtml : `<h4 class="drawer-item-title"><button type="button" class="card-title-btn" data-action="navToItem" ${dataArgsAttr([safeId, true])} data-stop-propagation>${escapeHtml(toSentenceCase(item.name))}</button></h4>`}
          ${metaParts.length > 0 ? `<span class="drawer-item-inline-meta">${escapeHtml(metaParts.join(' · '))}</span>` : ''}
        </div>
      </div>
    `;
  }

  return `
    <div class="drawer-item-row">
      <div class="drawer-item-row-main" ${isInlineRenaming ? '' : `role="button" tabindex="0" data-action="navToItem" ${dataArgsAttr([safeId, true])}`}>
        ${thumb
      ? `<img class="drawer-item-thumb" src="${escapeHtml(thumb)}" alt="${escapeHtml(item.name)}" loading="lazy">`
      : `<div class="drawer-item-thumb drawer-item-thumb-empty">${lucideIcon('package', '', 22)}</div>`
    }
        <div class="drawer-item-info">
          ${isInlineRenaming ? inlineRenameHtml : `
            <div class="drawer-item-title-line">
              <h4 class="drawer-item-title">${escapeHtml(toSentenceCase(item.name))}</h4>
              ${qtyChipHtml}
            </div>
          `}
          ${metaParts.length > 0 ? `<span class="drawer-item-inline-meta">${escapeHtml(metaParts.join(' · '))}</span>` : ''}
        </div>
      </div>
      <div class="drawer-item-row-right" data-action="noop" data-stop-propagation>
        <div class="drawer-inline-qty-stepper" aria-label="Quantity controls">
          <button type="button" class="drawer-qty-step-btn" title="Decrease quantity" aria-label="Decrease quantity" data-action="adjustDrawerItemQty" ${dataArgsAttr([safeId, -1])}>−</button>
          <span class="drawer-inline-qty-val">${qty}</span>
          <button type="button" class="drawer-qty-step-btn" title="Increase quantity" aria-label="Increase quantity" data-action="adjustDrawerItemQty" ${dataArgsAttr([safeId, 1])}>+</button>
        </div>
        <button
          type="button"
          class="btn btn-secondary btn-xs drawer-item-quick-del"
          title="Remove item"
          aria-label="Remove ${escapeHtml(item.name)}"
          data-action="removeDrawerItem"
          ${dataArgsAttr([safeId])}
        >${lucideIcon('x', '', 13)}</button>
        ${menuHtml}
      </div>
    </div>
  `;
}


let lastRenderedDrawerId = null;

export function toggleExpandSubBox(boxId) {
  const id = Number(boxId);
  if (!id) return;
  if (expandedSubBoxIds.has(id)) {
    expandedSubBoxIds.delete(id);
  } else {
    expandedSubBoxIds.add(id);
  }
  if (state.currentView === 'unit' && state.currentLocationId) {
    renderCurrentWorkspace();
  } else if (state.currentLocationId || lastRenderedDrawerId) {
    renderDrawerView(state.currentLocationId || lastRenderedDrawerId);
  } else {
    renderCurrentWorkspace();
  }
}

export function renderExpandableSubBoxCard(box) {
  const safeBoxId = Number(box.id);
  const isExpanded = expandedSubBoxIds.has(safeBoxId);
  const boxPhotos = getDrawerPhotosList(box);
  const mainBoxPhoto = boxPhotos[0] || null;
  const directBoxItems = state.items.filter(item => item.location_id === box.id);
  const nestedBoxes = (box.children || []).filter(c => !isUnknownPlaceholder(c));
  const subtreeItems = getSubtreeItems(box.id);
  const partCount = subtreeItems.length || Number(box.total_item_count || 0);

  return `
    <div id="drawer-card-${safeBoxId}" class="subbox-expand-card ${isExpanded ? 'is-expanded' : ''}">
      <div class="subbox-expand-header" data-action="toggleExpandSubBox" ${dataArgsAttr([safeBoxId])}>
        <button type="button" class="subbox-expand-chevron ${isExpanded ? 'is-open' : ''}" aria-expanded="${isExpanded ? 'true' : 'false'}" aria-label="${isExpanded ? 'Collapse' : 'Expand'} ${escapeHtml(box.name)}" data-action="toggleExpandSubBox" ${dataArgsAttr([safeBoxId])} data-stop-propagation>
          ${lucideIcon('chevronRight', '', 16)}
        </button>
        ${mainBoxPhoto ? `
          <div class="subbox-thumb-wrap">
            <button
              type="button"
              class="place-hero-thumb-btn"
              aria-label="View full-size photo of ${escapeHtml(box.name)}"
              title="View full box photo"
              data-action="openLightbox"
              ${dataArgsAttr([mainBoxPhoto.url, box.name])}
              data-stop-propagation
            >
              <img
                class="subbox-expand-thumb"
                src="${escapeHtml(mainBoxPhoto.thumb || mainBoxPhoto.url)}"
                alt="${escapeHtml(box.name)}"
                loading="lazy"
              >
            </button>
          </div>
        ` : `
          <div class="subbox-expand-thumb subbox-expand-thumb-empty">${lucideIcon('package', '', 18)}</div>
        `}
        <div class="subbox-expand-info">
          <div class="subbox-expand-title-row">
            ${box.label ? `<span class="box-label-badge">${escapeHtml(box.label)}</span>` : ''}
            <h4 class="subbox-expand-title"><button type="button" class="card-title-btn" data-action="toggleExpandSubBox" ${dataArgsAttr([safeBoxId])} data-stop-propagation>${escapeHtml(box.name)}</button></h4>
            ${box.placement ? `<span class="placement-pill">📍 ${escapeHtml(box.placement)}</span>` : ''}
            <span class="drawer-badge-count">${escapeHtml(pluralize(partCount, 'item'))}</span>
          </div>
        </div>
        <div class="subbox-expand-actions" data-action="noop" data-stop-propagation>
          <button type="button" class="btn btn-secondary btn-xs" data-action="navToDrawer" ${dataArgsAttr([safeBoxId, true])} title="Open full box view">
            Open →
          </button>
          <div class="drawer-row-more-wrap">
            <button
              type="button"
              class="btn btn-secondary btn-xs drawer-row-more-btn"
              aria-haspopup="menu"
              aria-expanded="false"
              aria-label="Box actions"
              data-action="toggleBoxRowMenu"
              ${dataArgsAttr([safeBoxId, { $ref: 'event' }])}
            >${lucideIcon('moreHorizontal', '', 15)}</button>
            <div id="box-row-menu-${safeBoxId}" class="unit-more-menu drawer-row-menu" role="menu" hidden>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runBoxRowMenuAction" ${dataArgsAttr([safeBoxId, 'openRapidEntryModal', [safeBoxId]])}>
                ${lucideIcon('camera', '', 14)} Scan / paste items
              </button>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runBoxRowMenuAction" ${dataArgsAttr([safeBoxId, 'openAddItemModal', [safeBoxId]])}>
                ${lucideIcon('plus', '', 14)} Add item
              </button>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runBoxRowMenuAction" ${dataArgsAttr([safeBoxId, 'openQuickPhotoModal', [{ kind: 'box', id: safeBoxId, title: 'Replace container photo' }]])}>
                ${lucideIcon('upload', '', 14)} Replace photo
              </button>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runBoxRowMenuAction" ${dataArgsAttr([safeBoxId, 'openMoveBoxModal', [safeBoxId]])}>
                ${lucideIcon('arrowRight', '', 14)} Move to another drawer…
              </button>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runBoxRowMenuAction" ${dataArgsAttr([safeBoxId, 'openEditStorageModal', [safeBoxId]])}>
                ${lucideIcon('pencil', '', 14)} Edit box
              </button>
            </div>
          </div>
        </div>
      </div>

      ${isExpanded ? `
        <div class="subbox-expand-body">
          ${nestedBoxes.length > 0 ? `
            <div class="drawer-subboxes-stack" style="margin-bottom: 0.5rem;">
              ${nestedBoxes.map(nb => renderExpandableSubBoxCard(nb)).join('')}
            </div>
          ` : ''}
          ${directBoxItems.length > 0 ? `
            <div class="drawer-items-list subbox-items-list">
              ${directBoxItems.map(item => renderDrawerItemCard(item)).join('')}
            </div>
          ` : `
            <div class="subbox-empty-row">
              <span>No items in this box yet.</span>
              <div style="display: flex; gap: 0.4rem;">
                <button type="button" class="btn btn-primary btn-xs" data-action="openRapidEntryModal" ${dataArgsAttr([safeBoxId])}>${lucideIcon('camera', '', 12)} Scan Items</button>
                <button type="button" class="btn btn-secondary btn-xs" data-action="openAddItemModal" ${dataArgsAttr([safeBoxId])}>+ Add Item</button>
              </div>
            </div>
          `}
        </div>
      ` : ''}
    </div>
  `;
}

export function toggleDrawerMoreMenu(e) {
  if (e) e.stopPropagation();
  const menu = document.getElementById('drawer-more-menu');
  const btn = document.getElementById('drawer-more-btn');
  if (!menu) return;
  const willOpen = Boolean(menu.hidden);
  menu.hidden = !willOpen;
  if (btn) btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
}

export function renderDrawerView(drawerId, options = {}) {
  if (shouldUseMobileCompanion()) {
    renderMobileDrawerView(drawerId);
    return;
  }
  const drawer = state.locationMap.get(drawerId);
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  workspace.classList.remove('is-home-canvas', 'is-unit-view');
  if (!options?.skipEntranceZoom) {
    workspace.scrollTop = 0;
  }

  if (!drawer) {
    workspace.innerHTML = `<div class="empty-state"><p>Drawer not found.</p><button class="btn btn-secondary btn-sm" data-action="navToHome">Back to Spaces</button></div>`;
    return;
  }

  const safeDrawerId = Number(drawer.id);
  const isNewDrawerNavigation = lastRenderedDrawerId !== safeDrawerId;
  if (lastQuickAddFeedback && Number(lastQuickAddFeedback.drawerId) !== safeDrawerId) {
    lastQuickAddFeedback = null;
  }
  if (isNewDrawerNavigation) {
    drawerInlineRenameId = null;
    drawerGenericReviewMode = false;
    drawerPhotoZoomState.drawerId = safeDrawerId;
    drawerPhotoZoomState.active = false;
    drawerPhotoZoomState.scale = DRAWER_PHOTO_ZOOM_DEFAULT;
    drawerPhotoZoomState.panX = 50;
    drawerPhotoZoomState.panY = 50;
  }
  lastRenderedDrawerId = safeDrawerId;
  const hier = getLocationHierarchy(drawer.id);
  const crumbs = buildLocationBreadcrumbs(hier, safeDrawerId);
  if (!crumbs.length) crumbs.push({ label: drawer.name });

  const childBoxes = (drawer.children || []).filter(c => !isUnknownPlaceholder(c));
  const items = state.items.filter(item => item.location_id === drawer.id);
  const genericItems = items.filter(it => isGenericAiItemName(it.name));
  if (drawerGenericReviewMode && genericItems.length === 0) {
    drawerGenericReviewMode = false;
  }
  const visibleItems = drawerGenericReviewMode ? genericItems : items;
  const visibleBoxes = drawerGenericReviewMode ? [] : childBoxes;
  const totalSubtreeCount = getSubtreeItems(drawer.id).length || items.length;
  const isBoxLoc = ['box', 'kit'].includes(getLocType(drawer)) || Boolean(hier.box && Number(hier.box.id) === safeDrawerId);
  const photos = getDrawerPhotosList(drawer);
  const activePhoto = photos[0] || null;
  const isEditingLabel = drawerLabelEditId === safeDrawerId;
  const spotPhoto = sanitizePhotoUrl(drawer.context_photo || '');
  const cabinetDrawerRef = hier.drawer || drawer;
  const cabinetVisualHtml = isBoxLoc
    ? (activePhoto
      ? `<button type="button" class="place-hero-thumb-btn" aria-label="View full-size photo of ${escapeHtml(drawer.name)}" data-action="openLightbox" ${dataArgsAttr([activePhoto.url, drawer.name])}><img class="place-hero-thumb drawer-hero-cabinet-thumb" src="${escapeHtml(activePhoto.thumb || activePhoto.url)}" alt="${escapeHtml(drawer.name)}"></button>`
      : '')
    : (renderCabinetHighlightVisual(hier.unit, cabinetDrawerRef, { compact: true })
      || (spotPhoto
        ? `<button type="button" class="place-hero-thumb-btn" aria-label="View full-size photo of ${escapeHtml(drawer.name)}" data-action="openLightbox" ${dataArgsAttr([spotPhoto, drawer.name])}><img class="place-hero-thumb drawer-hero-cabinet-thumb" src="${escapeHtml(spotPhoto)}" alt="${escapeHtml(drawer.name)}"></button>`
        : ''));

  const overallCarouselEntries = photos.map((p, idx) => ({
    url: p.url,
    thumb: p.thumb,
    label: p.caption || drawer.name,
    photoId: p.id,
    navType: 'overall',
    locationId: safeDrawerId,
    overallIndex: idx,
  }));

  const countSummaryParts = [];
  if (childBoxes.length > 0) countSummaryParts.push(pluralize(childBoxes.length, 'container'));
  countSummaryParts.push(pluralize(totalSubtreeCount, 'item'));

  const feedbackItems = (lastQuickAddFeedback && Number(lastQuickAddFeedback.drawerId) === safeDrawerId)
    ? lastQuickAddFeedback.items
    : [];
  const parentLoc = drawer.parent_id ? state.locationMap.get(Number(drawer.parent_id)) : null;
  const parentContainerName = (parentLoc && !isUnknownPlaceholder(parentLoc))
    ? parentLoc.name
    : (hier.unit && Number(hier.unit.id) !== safeDrawerId ? hier.unit.name : '');
  const collapsedPreviewPhotos = overallCarouselEntries.slice(0, 3);
  const collapsedOverflowCount = Math.max(0, overallCarouselEntries.length - collapsedPreviewPhotos.length);
  const activeStageIdx = getSafeActivePhotoIndex(safeDrawerId, overallCarouselEntries.length);
  const activeStagePhoto = overallCarouselEntries[activeStageIdx] || null;
  const isKeyboardZoomed = Boolean(drawerPhotoZoomState.active && drawerPhotoZoomState.drawerId === safeDrawerId);
  const shouldPlayEntranceZoom = Boolean(isNewDrawerNavigation && !options?.skipEntranceZoom);
  const compNoun = getCompartmentNoun(drawer);
  const compNounCap = getCompartmentNoun(drawer, true);
  const hasGridPlacement = Number(drawer.grid_row) >= 1 && Number(drawer.grid_col) >= 1;
  const slotCoord = hasGridPlacement
    ? formatSlotCoord(drawer.grid_row, drawer.grid_col, drawer.grid_row_span, drawer.grid_col_span)
    : '';
  const isCoordNamedOnly = Boolean(slotCoord && isSameAsCoord(drawer.name, slotCoord));

  workspace.innerHTML = `
    <div class="workspace-inner is-drawer-view">
      ${renderStickyContextBar(
    crumbs,
    `
          ${overallCarouselEntries.length > 0 ? `
            <button type="button" class="btn btn-primary btn-sm" data-action="scanCompartmentPhotosWithAi" ${dataArgsAttr([safeDrawerId])}>${lucideIcon('camera', '', 15)} AI Scan Photos</button>
          ` : ''}
          <button type="button" class="btn btn-secondary btn-sm" data-action="openPrintQrModal" ${dataArgsAttr([safeDrawerId])}>${lucideIcon('qrCode', '', 15)} Print label</button>
          <div class="unit-more-wrap">
            <button
              type="button"
              id="drawer-more-btn"
              class="btn btn-secondary btn-sm unit-more-btn"
              aria-haspopup="menu"
              aria-expanded="false"
              aria-label="${escapeHtml(compNounCap)} actions"
              title="${escapeHtml(compNounCap)} actions"
              data-action="toggleDrawerMoreMenu"
            >${lucideIcon('moreHorizontal', '', 16)}</button>
            <div id="drawer-more-menu" class="unit-more-menu" role="menu" hidden>
              <button
                type="button"
                class="unit-more-item"
                role="menuitem"
                data-action="runDrawerMoreAction"
                ${dataArgsAttr(['triggerDrawerDirectPhotoUpload', [safeDrawerId]])}
              >${lucideIcon('upload', '', 14)} Upload ${escapeHtml(compNoun)} photo(s)</button>
              <button
                type="button"
                class="unit-more-item"
                role="menuitem"
                data-action="runDrawerMoreAction"
                ${dataArgsAttr(['openQuickPhotoModal', [{ kind: 'spot', id: safeDrawerId, title: 'Photo of where it sits' }]])}
              >${lucideIcon('camera', '', 14)} ${spotPhoto ? 'Change photo of where it sits' : 'Add photo of where it sits'}</button>
              <button
                type="button"
                class="unit-more-item"
                role="menuitem"
                data-action="runDrawerMoreAction"
                ${dataArgsAttr(['scanCompartmentPhotosWithAi', [safeDrawerId]])}
              >${lucideIcon('camera', '', 14)} AI scan ${escapeHtml(compNoun)} photos</button>
              <button
                type="button"
                class="unit-more-item"
                role="menuitem"
                data-action="runDrawerMoreAction"
                ${dataArgsAttr(['toggleDrawerLabelEdit', [safeDrawerId, true]])}
              >${lucideIcon('pencil', '', 14)} Rename ${escapeHtml(compNoun)}</button>
              <button
                type="button"
                class="unit-more-item"
                role="menuitem"
                data-action="runDrawerMoreAction"
                ${dataArgsAttr(['openPrintQrModal', [safeDrawerId]])}
              >${lucideIcon('qrCode', '', 14)} Print label</button>
              <button
                type="button"
                class="unit-more-item"
                role="menuitem"
                data-action="runDrawerMoreAction"
                ${dataArgsAttr(['openGroupIntoBoxModal', [safeDrawerId, { createOnly: true }]])}
              >${lucideIcon('package', '', 14)} + New container</button>
              ${items.length > 0 ? `
                <button
                  type="button"
                  class="unit-more-item"
                  role="menuitem"
                  data-action="runDrawerMoreAction"
                  ${dataArgsAttr(['openGroupIntoBoxModal', [safeDrawerId]])}
                >${lucideIcon('package', '', 14)} Combine items into a container</button>
              ` : ''}
              <button
                type="button"
                class="unit-more-item"
                role="menuitem"
                data-action="runDrawerMoreAction"
                ${dataArgsAttr([isBoxLoc ? 'openMoveBoxModal' : 'openEditStorageModal', [safeDrawerId]])}
              >${lucideIcon('arrowRight', '', 14)} ${isBoxLoc ? (!drawer.parent_id ? 'Attach to space / drawer…' : 'Move to another drawer / spot') : 'Move'}</button>
              ${isBoxLoc && drawer.parent_id ? `
                <button
                  type="button"
                  class="unit-more-item"
                  role="menuitem"
                  data-action="runDrawerMoreAction"
                  ${dataArgsAttr(['detachLocationFromSpace', [safeDrawerId]])}
                >${lucideIcon('inbox', '', 14)} Detach to Loose boxes</button>
              ` : ''}
              <div class="unit-more-divider" role="separator"></div>
              <button
                type="button"
                class="unit-more-item danger unit-more-item-danger"
                role="menuitem"
                data-action="runDrawerMoreAction"
                ${dataArgsAttr(['deleteDrawerFromMenu', [safeDrawerId]])}
              >${lucideIcon('x', '', 14)} Delete ${escapeHtml(compNoun)}</button>
            </div>
          </div>
        `
  )}

      <div class="drawer-title-row drawer-header-card">
        <div class="drawer-title-thumb-wrap">
          ${cabinetVisualHtml || `<div class="drawer-title-emoji">${lucideIcon(isBoxLoc ? 'package' : 'archive', '', 22)}</div>`}
        </div>
        <div class="drawer-hero-title-wrap">
          ${isEditingLabel ? `
            <div class="drawer-label-editor">
              <input
                type="text"
                id="drawer-label-input-${safeDrawerId}"
                aria-label="${escapeHtml(compNounCap)} name"
                value="${escapeHtml(isCoordNamedOnly ? '' : drawer.name)}"
                placeholder="${escapeHtml(slotCoord ? `Name ${slotCoord} (e.g., AA Batteries, M3 Screws)` : `${compNounCap} label`)}"
                style="margin-bottom: 0.4rem;"
                data-keydown-action="handleDrawerLabelKeydown"
                ${dataArgsAttr([safeDrawerId, { $ref: 'event' }], 'data-keydown-args')}
              >
              <input
                type="text"
                id="drawer-label-code-input-${safeDrawerId}"
                aria-label="Physical label or code"
                value="${escapeHtml(drawer.label || '')}"
                placeholder="Physical label / code (e.g. M2)"
                maxlength="40"
                data-keydown-action="handleDrawerLabelKeydown"
                ${dataArgsAttr([safeDrawerId, { $ref: 'event' }], 'data-keydown-args')}
              >
              <input
                type="text"
                id="drawer-placement-input-${safeDrawerId}"
                aria-label="Spot or placement"
                value="${escapeHtml(drawer.placement || '')}"
                placeholder="Spot / placement (e.g. On the desk, Under the desk)"
                maxlength="200"
                data-keydown-action="handleDrawerLabelKeydown"
                ${dataArgsAttr([safeDrawerId, { $ref: 'event' }], 'data-keydown-args')}
              >
              <input
                type="text"
                id="drawer-desc-input-${safeDrawerId}"
                aria-label="Notes"
                value="${escapeHtml(drawer.description || '')}"
                placeholder="Optional notes"
                data-keydown-action="handleDrawerLabelKeydown"
                ${dataArgsAttr([safeDrawerId, { $ref: 'event' }], 'data-keydown-args')}
              >
              <div style="display: flex; gap: 0.45rem; margin-top: 0.5rem;">
                <button type="button" class="btn btn-primary btn-sm" data-action="saveDrawerLabel" ${dataArgsAttr([safeDrawerId])}>Save label</button>
                <button type="button" class="btn btn-secondary btn-sm" data-action="toggleDrawerLabelEdit" ${dataArgsAttr([safeDrawerId, false])}>Cancel</button>
              </div>
            </div>
          ` : `
            <div class="drawer-title-heading-line">
              ${slotCoord ? `<span class="drawer-coord-badge">${escapeHtml(slotCoord)}</span>` : ''}
              ${drawer.label ? `<span class="box-label-badge is-hero">${escapeHtml(drawer.label)}</span>` : ''}
              <h1 class="drawer-title-heading">${escapeHtml(isCoordNamedOnly ? `${compNounCap} ${slotCoord}` : drawer.name)}</h1>
              ${isBoxLoc ? `<span class="subbox-type-pill">Container</span>` : ''}
              <button
                type="button"
                class="btn btn-secondary btn-xs drawer-rename-inline-btn"
                data-action="toggleDrawerLabelEdit"
                ${dataArgsAttr([safeDrawerId, true])}
                title="${isCoordNamedOnly ? `Give ${escapeHtml(slotCoord)} a custom name` : `Rename ${escapeHtml(compNoun)}`}"
              >${lucideIcon('pencil', '', 12)} ${isCoordNamedOnly ? `Name ${escapeHtml(compNoun)}` : 'Rename'}</button>
            </div>
            <p class="drawer-title-subtitle">
              ${parentContainerName ? escapeHtml(parentContainerName) : escapeHtml(compNounCap)}
              ${drawer.placement ? ` · <span class="placement-pill">📍 ${escapeHtml(drawer.placement)}</span>` : ''}
              · ${escapeHtml(pluralize(totalSubtreeCount, 'item'))}${drawer.description ? ` · ${escapeHtml(drawer.description)}` : ''}
            </p>
          `}
        </div>
        ${isBoxLoc ? `
          <div class="drawer-spot-photo-card">
            ${spotPhoto ? `
              <button
                type="button"
                class="drawer-spot-photo-thumb-btn"
                aria-label="View photo of where ${escapeHtml(drawer.name)} sits"
                data-action="openLightbox"
                ${dataArgsAttr([spotPhoto, `${drawer.name} — Where it sits`])}
              >
                <img src="${escapeHtml(spotPhoto)}" alt="Where ${escapeHtml(drawer.name)} sits" loading="lazy">
                <span class="drawer-spot-photo-caption">Where it sits</span>
              </button>
              <button
                type="button"
                class="btn btn-secondary btn-xs"
                data-action="openQuickPhotoModal"
                ${dataArgsAttr([{ kind: 'spot', id: safeDrawerId, title: 'Change photo of where it sits' }])}
              >Change</button>
            ` : `
              <button
                type="button"
                class="btn btn-secondary btn-xs"
                data-action="openQuickPhotoModal"
                ${dataArgsAttr([{ kind: 'spot', id: safeDrawerId, title: 'Photo of where it sits' }])}
                title="Add an optional photo showing where this box sits in the room"
              >${lucideIcon('camera', '', 13)} + Spot photo</button>
            `}
          </div>
        ` : ''}
        <input type="file" id="drawer-direct-upload-${safeDrawerId}" accept="image/*" multiple class="sr-only" tabindex="-1" aria-label="Upload ${escapeHtml(compNoun)} photos" data-change-action="handleDrawerDirectPhotoUpload" ${dataArgsAttr([safeDrawerId, { $ref: 'event' }], 'data-change-args')}>
        <input type="file" id="compartment-upload-scan-${safeDrawerId}" accept="image/*,application/pdf,.pdf" multiple class="sr-only" tabindex="-1" aria-label="Upload and scan photos or PDFs" data-change-action="handleCompartmentUploadAndScan" ${dataArgsAttr([safeDrawerId, { $ref: 'event' }], 'data-change-args')}>
        <input type="file" id="compartment-upload-pdf-${safeDrawerId}" accept="application/pdf,.pdf" class="sr-only" tabindex="-1" aria-label="Upload PDF to import" data-change-action="handleCompartmentUploadPdf" ${dataArgsAttr([safeDrawerId, { $ref: 'event' }], 'data-change-args')}>
      </div>

      <div class="drawer-quick-add-wrap">
        <div class="drawer-quick-add-bar">
          <span class="drawer-quick-add-icon" aria-hidden="true">${lucideIcon('plus', '', 18)}</span>
          <input
            type="text"
            id="drawer-quick-add-${safeDrawerId}"
            aria-label="Quick add items to ${escapeHtml(slotCoord || drawer.name)}"
            placeholder="Add items to ${escapeHtml(slotCoord || drawer.name)}, e.g., 'AA batteries x4' or 'tape measure, scissors'"
            data-keydown-action="handleDrawerQuickAddKeydown"
            ${dataArgsAttr([safeDrawerId, { $ref: 'event' }], 'data-keydown-args')}
          >
          <button type="button" class="btn btn-primary btn-sm drawer-quick-add-submit" data-action="quickAddDrawerItems" ${dataArgsAttr([safeDrawerId])}>Add</button>
          <button type="button" class="btn btn-secondary btn-sm" data-action="scanPhoneForLocation" ${dataArgsAttr([safeDrawerId])} title="Snap photos with your phone">
            ${lucideIcon('smartphone', '', 15)} Phone
          </button>
          <div class="unit-more-wrap">
            <button
              type="button"
              id="drawer-quick-add-more-btn"
              class="btn btn-secondary btn-sm unit-more-btn"
              aria-haspopup="menu"
              aria-expanded="false"
              aria-label="Import and more add options"
              title="Import and more add options"
              data-action="toggleQuickAddMoreMenu"
            >${lucideIcon('moreHorizontal', '', 15)}</button>
            <div id="drawer-quick-add-more-menu" class="unit-more-menu" role="menu" hidden>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runQuickAddMoreAction" ${dataArgsAttr(['openItemBundleModal', [safeDrawerId]])}>
                ${lucideIcon('fileText', '', 14)} Smart Item Import (PDF, Links, Photos, Text)
              </button>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runQuickAddMoreAction" ${dataArgsAttr(['openAddItemModal', [safeDrawerId]])}>
                ${lucideIcon('plus', '', 14)} Detailed add form
              </button>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runQuickAddMoreAction" ${dataArgsAttr(['triggerCompartmentUploadPdf', [safeDrawerId]])}>
                ${lucideIcon('fileText', '', 14)} Import PDF &amp; AI populate
              </button>
              <button type="button" class="unit-more-item" role="menuitem" data-action="runQuickAddMoreAction" ${dataArgsAttr(['openRapidEntryModal', [safeDrawerId, { openLlmPanel: true }]])}>
                ${lucideIcon('list', '', 14)} Paste list from Gemini / ChatGPT
              </button>
            </div>
          </div>
        </div>

        ${feedbackItems.length > 0 ? `
          <div class="drawer-quick-add-feedback" role="status">
            <span class="drawer-quick-add-feedback-label">Added</span>
            <div class="drawer-quick-add-feedback-chips">
              ${feedbackItems.map(it => `
                <span class="drawer-parsed-chip">
                  <span class="drawer-parsed-name">${escapeHtml(it.name)}</span>
                  <span class="drawer-parsed-qty">Qty ${it.quantity}</span>
                </span>
              `).join('')}
            </div>
            <button type="button" class="drawer-quick-add-feedback-close" aria-label="Dismiss" data-action="dismissQuickAddFeedback" ${dataArgsAttr([safeDrawerId])}>×</button>
          </div>
        ` : ''}
      </div>

      <div class="drawer-photos-strip ${drawerPhotosExpanded ? 'is-expanded' : ''}">
        ${overallCarouselEntries.length > 0 ? `
          <div class="drawer-photos-strip-bar">
            <button
              type="button"
              class="drawer-photos-strip-toggle drawer-photos-strip-row"
              aria-expanded="${drawerPhotosExpanded ? 'true' : 'false'}"
              data-action="toggleDrawerPhotosStrip"
              ${dataArgsAttr([safeDrawerId])}
            >
              <span class="drawer-photos-strip-left">
                ${lucideIcon('camera', '', 15)}
                <span>${escapeHtml(compNounCap)} photos</span>
                <span class="drawer-carousel-count">${overallCarouselEntries.length}</span>
                <span class="drawer-photos-chevron">${drawerPhotosExpanded ? '▾' : '▸'}</span>
              </span>
              ${(!drawerPhotosExpanded && overallCarouselEntries.length > 1) ? `
                <span class="drawer-photos-preview-thumbs" aria-hidden="true">
                  ${collapsedPreviewPhotos.map(p => `
                    <img class="drawer-photos-preview-thumb" src="${escapeHtml(p.thumb)}" alt="" loading="lazy">
                  `).join('')}
                  ${collapsedOverflowCount > 0 ? `<span class="drawer-photos-preview-more">+${collapsedOverflowCount}</span>` : ''}
                </span>
              ` : ''}
            </button>
            <div class="drawer-photos-strip-actions">
              <button
                type="button"
                class="btn ${drawerPhotoBoxModeByLoc.get(safeDrawerId) ? 'btn-primary' : 'btn-secondary'} btn-xs"
                data-action="toggleDrawerPhotoBoxMode"
                ${dataArgsAttr([safeDrawerId])}
                title="Select 1 or more photos (e.g. box + inventory list + contents) to group into a Container and scan its items"
              >${lucideIcon('package', '', 13)} ${drawerPhotoBoxModeByLoc.get(safeDrawerId) ? 'Grouping Box' : 'Group as Box'}</button>
              <button
                type="button"
                class="btn btn-primary btn-xs"
                data-action="scanCompartmentPhotosWithAi"
                ${dataArgsAttr([safeDrawerId])}
                title="Detect and add items from these photos using AI"
              >${lucideIcon('camera', '', 13)} AI Scan</button>
              <button
                type="button"
                class="btn btn-secondary btn-xs"
                data-action="triggerCompartmentUploadPdf"
                ${dataArgsAttr([safeDrawerId])}
                title="Upload a PDF datasheet, manual, or invoice to populate items with AI"
              >${lucideIcon('fileText', '', 13)} Import PDF</button>
              <button
                type="button"
                class="btn btn-secondary btn-xs"
                data-action="triggerDrawerDirectPhotoUpload"
                ${dataArgsAttr([safeDrawerId])}
                title="Upload additional photos"
              >${lucideIcon('plus', '', 13)} Add photo</button>
            </div>
          </div>
          ${drawerPhotosExpanded ? `
            <div class="drawer-photos-strip-body">
              ${drawerPhotoBoxModeByLoc.get(safeDrawerId) ? (() => {
          const selectedBoxIds = drawerPhotoBoxSelectionByLoc.get(safeDrawerId) || [];
          const nameDraft = drawerPhotoBoxNameDraftByLoc.get(safeDrawerId) || '';
          const labelDraft = drawerPhotoBoxLabelDraftByLoc.get(safeDrawerId) || '';
          return `
                  <div class="drawer-photo-group-bar">
                    <div class="drawer-photo-group-top">
                      <span class="drawer-photo-group-hint">
                        Select one or more photos for a container (e.g., box lid, list, inside shots).
                      </span>
                      <div class="drawer-photo-group-quick-links">
                        <button type="button" class="btn-link-subtle" data-action="selectAllDrawerBoxPhotos" ${dataArgsAttr([safeDrawerId, true])}>Select all</button>
                        <button type="button" class="btn-link-subtle" data-action="selectAllDrawerBoxPhotos" ${dataArgsAttr([safeDrawerId, false])}>Deselect all</button>
                      </div>
                    </div>
                    <div class="drawer-photo-group-inputs">
                      <input
                        type="text"
                        id="drawer-box-group-name-${safeDrawerId}"
                        aria-label="Container name (optional)"
                        value="${escapeHtml(nameDraft)}"
                        placeholder="Container name (optional)"
                        data-input-action="updateDrawerPhotoBoxDraft"
                        ${dataArgsAttr([safeDrawerId, 'name', { $ref: 'value' }], 'data-input-args')}
                      >
                      <input
                        type="text"
                        id="drawer-box-group-label-${safeDrawerId}"
                        aria-label="Container label (optional)"
                        value="${escapeHtml(labelDraft)}"
                        maxlength="40"
                        placeholder="Label (e.g. M2)"
                        class="drawer-photo-group-label-input"
                        data-input-action="updateDrawerPhotoBoxDraft"
                        ${dataArgsAttr([safeDrawerId, 'label', { $ref: 'value' }], 'data-input-args')}
                      >
                      <button
                        type="button"
                        class="btn btn-primary btn-xs"
                        data-action="scanSelectedPhotosAsBox"
                        ${dataArgsAttr([safeDrawerId])}
                        ${selectedBoxIds.length === 0 ? 'disabled' : ''}
                      >${lucideIcon('camera', '', 13)} Scan as Box (${selectedBoxIds.length})</button>
                      <button
                        type="button"
                        id="drawer-box-group-empty-btn-${safeDrawerId}"
                        class="btn btn-secondary btn-xs"
                        data-action="createEmptyBoxFromSelectedPhotos"
                        ${dataArgsAttr([safeDrawerId])}
                        ${selectedBoxIds.length === 0 ? 'disabled' : ''}
                      >Create Empty Box</button>
                      <button
                        type="button"
                        class="btn btn-secondary btn-xs"
                        data-action="toggleDrawerPhotoBoxMode"
                        ${dataArgsAttr([safeDrawerId, false])}
                      >Cancel</button>
                    </div>
                  </div>
                  <div class="drawer-photo-select-grid">
                    ${overallCarouselEntries.map((p, idx) => {
            const pid = Number(p.photoId) || 0;
            const selIdx = pid ? selectedBoxIds.indexOf(pid) : -1;
            const isSel = selIdx !== -1;
            return `
                        <button
                          type="button"
                          class="drawer-photo-select-card ${isSel ? 'is-selected' : ''}"
                          data-action="toggleDrawerPhotoBoxSelection"
                          ${dataArgsAttr([safeDrawerId, pid])}
                          aria-pressed="${isSel ? 'true' : 'false'}"
                          title="${escapeHtml(p.label || `Photo ${idx + 1}`)}"
                        >
                          <img src="${escapeHtml(p.thumb || p.url)}" alt="${escapeHtml(p.label || `Photo ${idx + 1}`)}" loading="lazy">
                          <span class="drawer-photo-select-badge">${isSel ? `✓ ${selIdx + 1}` : '+'}</span>
                        </button>
                      `;
          }).join('')}
                  </div>
                `;
        })() : renderSlotCarouselHtml(overallCarouselEntries, {
          className: 'is-drawer-gallery',
          trailingAddAction: {
            action: 'triggerDrawerDirectPhotoUpload',
            args: [safeDrawerId],
            label: `Add ${compNoun} photo`,
          },
        })}
            </div>
          ` : ''}
        ` : `
          <div class="drawer-photos-strip-bar is-empty">
            <button
              type="button"
              class="drawer-photos-strip-toggle drawer-photos-strip-row is-empty"
              data-action="triggerDrawerDirectPhotoUpload"
              ${dataArgsAttr([safeDrawerId])}
            >
              <span class="drawer-photos-strip-left">
                ${lucideIcon('camera', '', 15)}
                <span>Photos &amp; AI Scan</span>
                <span class="drawer-photos-empty-sub">Upload a photo to auto-detect items</span>
              </span>
            </button>
            <div class="drawer-photos-strip-actions">
              <button type="button" class="btn btn-secondary btn-xs" data-action="triggerDrawerDirectPhotoUpload" ${dataArgsAttr([safeDrawerId])}>
                ${lucideIcon('upload', '', 13)} Upload photo
              </button>
              <button type="button" class="btn btn-secondary btn-xs" data-action="triggerCompartmentUploadPdf" ${dataArgsAttr([safeDrawerId])}>
                ${lucideIcon('fileText', '', 13)} Import PDF
              </button>
              <button type="button" class="btn btn-secondary btn-xs" data-action="openItemBundleModal" ${dataArgsAttr([safeDrawerId])} title="Add multiple items (1 photo each) or 1 detailed item with PDFs, links &amp; AI">
                ${lucideIcon('plus', '', 13)} Smart Import
              </button>
              <button type="button" class="btn btn-primary btn-xs" data-action="triggerCompartmentUploadAndScan" ${dataArgsAttr([safeDrawerId])}>
                ${lucideIcon('camera', '', 13)} Upload &amp; AI Scan
              </button>
            </div>
          </div>
        `}
      </div>

      ${overallCarouselEntries.length > 0 ? `
        <div class="drawer-main-grid">
          <section class="drawer-photo-showcase-col" aria-label="${escapeHtml(compNounCap)} photo viewer">
            <div class="drawer-photo-showcase">
              ${activeStagePhoto ? `
                <div class="drawer-photo-stage-card">
                  <div
                    id="drawer-photo-stage-${safeDrawerId}"
                    class="drawer-photo-stage ${shouldPlayEntranceZoom ? 'is-zooming-in' : ''} ${isKeyboardZoomed ? 'is-keyboard-zoomed' : ''}"
                    role="region"
                    aria-label="${escapeHtml(`${drawer.name} contents photo ${activeStageIdx + 1} of ${overallCarouselEntries.length}`)}"
                    ${isKeyboardZoomed ? 'tabindex="0"' : ''}
                  >
                    <img
                      class="drawer-photo-stage-img"
                      src="${escapeHtml(activeStagePhoto.url || activeStagePhoto.thumb)}"
                      alt="${escapeHtml(`${drawer.name} contents (${activeStageIdx + 1} of ${overallCarouselEntries.length})`)}"
                    >
                    <div class="drawer-photo-magnifier-lens" aria-hidden="true"></div>
                    ${isKeyboardZoomed ? `
                      <button
                        type="button"
                        class="drawer-photo-stage-hint is-clickable"
                        data-action="toggleDrawerPhotoMagnify"
                        ${dataArgsAttr([safeDrawerId, false])}
                        data-stop-propagation
                        title="Click or press Esc to exit zoom"
                        aria-label="Exit zoomed view"
                      >${formatStageHintText(true)}</button>
                    ` : `
                      <span class="drawer-photo-stage-hint" aria-hidden="true">${formatStageHintText(false)}</span>
                    `}
                  </div>
                  <div id="drawer-photo-zoom-status-${safeDrawerId}" class="sr-only" aria-live="polite"></div>
                  <div class="drawer-photo-stage-toolbar">
                    <span class="drawer-photo-stage-meta">
                      ${overallCarouselEntries.length > 1
          ? `Photo ${activeStageIdx + 1} of ${overallCarouselEntries.length}`
          : escapeHtml(activeStagePhoto.label || `${compNounCap} contents`)}
                    </span>
                    <div class="drawer-photo-stage-controls">
                      ${isKeyboardZoomed ? `
                        <div class="drawer-photo-zoom-stepper" role="group" aria-label="Zoom level">
                          <button
                            type="button"
                            id="drawer-photo-zoom-out-btn-${safeDrawerId}"
                            class="btn btn-secondary btn-xs drawer-photo-zoom-step-btn"
                            data-action="stepDrawerPhotoZoom"
                            ${dataArgsAttr([safeDrawerId, -1])}
                            title="Zoom out (-)"
                            aria-label="Zoom out"
                            ${drawerPhotoZoomState.scale <= DRAWER_PHOTO_ZOOM_MIN ? 'disabled' : ''}
                          >−</button>
                          <button
                            type="button"
                            id="drawer-photo-zoom-in-btn-${safeDrawerId}"
                            class="btn btn-secondary btn-xs drawer-photo-zoom-step-btn"
                            data-action="stepDrawerPhotoZoom"
                            ${dataArgsAttr([safeDrawerId, 1])}
                            title="Zoom in (+)"
                            aria-label="Zoom in"
                            ${drawerPhotoZoomState.scale >= DRAWER_PHOTO_ZOOM_MAX ? 'disabled' : ''}
                          >+</button>
                        </div>
                      ` : ''}
                      <button
                        type="button"
                        id="drawer-photo-magnify-btn-${safeDrawerId}"
                        class="btn ${isKeyboardZoomed ? 'btn-primary' : 'btn-secondary'} btn-xs"
                        aria-pressed="${isKeyboardZoomed ? 'true' : 'false'}"
                        data-action="toggleDrawerPhotoMagnify"
                        ${dataArgsAttr([safeDrawerId])}
                        title="${isKeyboardZoomed ? 'Exit zoomed view' : 'Zoom in and pan with keyboard, mouse, or click'}"
                      >${lucideIcon('search', '', 13)} ${isKeyboardZoomed ? 'Exit zoom' : 'Zoom'}</button>
                      <button
                        type="button"
                        class="btn btn-secondary btn-xs"
                        data-action="openDrawerActivePhotoViewer"
                        ${dataArgsAttr([safeDrawerId])}
                        aria-label="Open full photo viewer and edit tools"
                        title="Open full viewer (crop, rotate, set cover, delete)"
                      >${lucideIcon('maximize', '', 13)} Full view</button>
                    </div>
                  </div>
                  ${overallCarouselEntries.length > 1 ? `
                    <div class="drawer-photo-thumb-strip" role="group" aria-label="Select ${escapeHtml(compNoun)} photo">
                      ${overallCarouselEntries.map((p, idx) => `
                        <button
                          type="button"
                          class="drawer-photo-thumb-btn ${idx === activeStageIdx ? 'is-active' : ''}"
                          aria-pressed="${idx === activeStageIdx ? 'true' : 'false'}"
                          aria-label="Show photo ${idx + 1} of ${overallCarouselEntries.length}: ${escapeHtml(p.label || drawer.name)}"
                          data-action="selectDrawerShowcasePhoto"
                          ${dataArgsAttr([safeDrawerId, idx])}
                        >
                          <img src="${escapeHtml(p.thumb || p.url)}" alt="" loading="lazy">
                        </button>
                      `).join('')}
                    </div>
                  ` : ''}
                </div>
              ` : ''}
            </div>
          </section>
          <div class="drawer-items-col">
      ` : ''}

      ${(childBoxes.length > 0 || items.length > 0) ? `
        <div class="drawer-items-toolbar">
          <div class="drawer-items-toolbar-left">
            <span class="drawer-items-toolbar-label">${escapeHtml(countSummaryParts.join(' · '))}</span>
            ${genericItems.length > 0 ? `
              <span class="drawer-generic-nudge">
                · ${drawerGenericReviewMode
          ? `Showing ${genericItems.length} needing clearer names · <button type="button" class="drawer-generic-review-link" data-action="toggleGenericReviewMode" ${dataArgsAttr([safeDrawerId])}>Show all</button>`
          : `${pluralize(genericItems.length, 'item')} ${genericItems.length === 1 ? 'needs a clearer name' : 'need clearer names'} · <button type="button" class="drawer-generic-review-link" data-action="toggleGenericReviewMode" ${dataArgsAttr([safeDrawerId])}>Review</button>`}
              </span>
            ` : ''}
          </div>
          <div class="drawer-view-toggle" role="group" aria-label="View mode">
            <button
              type="button"
              class="drawer-view-toggle-btn ${drawerItemsViewMode === 'list' ? 'is-active' : ''}"
              aria-pressed="${drawerItemsViewMode === 'list' ? 'true' : 'false'}"
              data-action="setDrawerItemsViewMode"
              ${dataArgsAttr(['list', safeDrawerId])}
              title="List view"
            >${lucideIcon('list', '', 14)} List</button>
            <button
              type="button"
              class="drawer-view-toggle-btn ${drawerItemsViewMode === 'grid' ? 'is-active' : ''}"
              aria-pressed="${drawerItemsViewMode === 'grid' ? 'true' : 'false'}"
              data-action="setDrawerItemsViewMode"
              ${dataArgsAttr(['grid', safeDrawerId])}
              title="Grid view"
            >${lucideIcon('grid', '', 14)} Grid</button>
          </div>
        </div>
        <div class="drawer-items-list ${drawerItemsViewMode === 'grid' ? 'is-grid' : ''}">
          ${visibleBoxes.map(b => renderExpandableSubBoxCard(b)).join('')}
          ${visibleItems.map(item => renderDrawerItemCard(item, drawerItemsViewMode)).join('')}
        </div>
      ` : `
        <div class="drawer-items-list">
          <div class="empty-state compartment-empty-card">
            <div class="compartment-empty-icon" aria-hidden="true">${lucideIcon('package', '', 24)}</div>
            <h3 class="empty-state-title">${escapeHtml(slotCoord ? `${slotCoord} is empty` : `This ${compNoun} is empty`)}</h3>
            <p class="empty-state-desc">Add items above, or upload a photo to scan them.</p>
            <div class="compartment-empty-actions">
              ${overallCarouselEntries.length > 0 ? `
                <button type="button" class="btn btn-primary btn-sm" data-action="scanCompartmentPhotosWithAi" ${dataArgsAttr([safeDrawerId])}>
                  ${lucideIcon('camera', '', 15)} AI Scan ${pluralize(overallCarouselEntries.length, 'saved photo')}
                </button>
              ` : `
                <button type="button" class="btn btn-primary btn-sm" data-action="openItemBundleModal" ${dataArgsAttr([safeDrawerId])}>
                  ${lucideIcon('fileText', '', 15)} Smart Import (AI)
                </button>
                <button type="button" class="btn btn-secondary btn-sm" data-action="openAddItemModal" ${dataArgsAttr([safeDrawerId])}>
                  ${lucideIcon('plus', '', 15)} Add item with details
                </button>
              `}
              <button type="button" class="btn btn-secondary btn-sm" data-action="toggleDrawerLabelEdit" ${dataArgsAttr([safeDrawerId, true])}>
                ${lucideIcon('pencil', '', 15)} ${isCoordNamedOnly ? `Name ${escapeHtml(compNoun)}` : `Rename ${escapeHtml(compNoun)}`}
              </button>
            </div>
          </div>
        </div>
      `}
      ${overallCarouselEntries.length > 0 ? `
          </div>
        </div>
      ` : ''}
    </div>
  `;
  setupDrawerPhotoMagnifier(safeDrawerId);
  scheduleSyncAllSlotCarousels();
}


export function handleInlineItemRenameKeydown(itemId, event) {
  if (!event) return;
  if (event.key === 'Enter') {
    event.preventDefault();
    void saveInlineItemRename(itemId);
  } else if (event.key === 'Escape') {
    event.preventDefault();
    cancelInlineItemRename();
  }
}

export function handleDrawerLabelKeydown(drawerId, event) {
  if (!event) return;
  if (event.key === 'Enter') {
    event.preventDefault();
    void saveDrawerLabel(drawerId);
  } else if (event.key === 'Escape') {
    event.preventDefault();
    toggleDrawerLabelEdit(drawerId, false);
  }
}

export function handleDrawerQuickAddKeydown(drawerId, event) {
  if (!event) return;
  if (event.key === 'Enter') {
    event.preventDefault();
    void quickAddDrawerItems(drawerId);
  }
}

