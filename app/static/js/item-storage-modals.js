/**
 * Unified '+' Action Sheet, Add/Edit Item Modal & Add/Edit Storage Modal
 */
import { apiDelete, apiGet, apiPatch, apiPost } from './api.js';
import { findFirstOpenGridCoord, inferUnitChildSlotType } from './compartment-actions.js';
import {
  closeModal,
  confirmAction,
  escapeHtml,
  isDomEventOrNode,
  pluralize,
  registerModalForceCloseHook,
  sanitizePhotoUrl,
  showToast,
  withSubmitLock
} from './dom.js';
import { openInlineGridDesigner } from './grid-designer.js';
import { openItemBundleModal } from './item-bundle.js';
import { registerDesktopPhotoHandler } from './phone-capture.js';
import { uploadPhotoAndGetPath } from './photo-compress.js';
import { markModalDirty, openRapidEntryModal } from './rapid-entry-modal.js';
import { navToDrawer, navToHome, navToRoom, navToStorageUnit } from './router.js';
import {
  formatHumanPath,
  getLocType,
  getRoomEmoji,
  isUnknownPlaceholder,
  loadAllData,
  populateLocationDropdowns,
  populateStorageParentDropdown,
  refreshLocationsTree,
  refreshSummary,
  upsertItemInState,
  saveJsonStorage,
  state
} from './state.js';
import { markModalClean } from './unsaved-guard.js';
import { extractImageFromClipboard } from './utility-modals.js';
import { ensureRoomExists, invokeRegisteredAction } from './views-shared.js';

// ============================================================================
// 1. UNIFIED '+' ACTION SHEET
// ============================================================================
export function openAddSheet() {
  syncAddSheetContext();
  document.getElementById('add-action-sheet')?.classList.add('open');
}

function getAddSheetContextLocation() {
  const locId = state.currentView === 'item'
    ? (state.items.find(i => i.id === state.currentLocationId)?.location_id || null)
    : (state.currentLocationId || null);
  const loc = locId ? state.locationMap.get(locId) : null;
  return loc && !isUnknownPlaceholder(loc) ? loc : null;
}

// Context-aware labels so the sheet says exactly where a new thing will land.
function syncAddSheetContext() {
  const loc = getAddSheetContextLocation();
  const itemDesc = document.getElementById('add-sheet-item-desc');
  const placeTitle = document.getElementById('add-sheet-place-title');
  const placeDesc = document.getElementById('add-sheet-place-desc');
  const locType = loc ? getLocType(loc) : null;

  if (itemDesc) {
    itemDesc.textContent = loc
      ? `Log a tool, cable, or component in ${loc.name}.`
      : 'Quickly log an individual tool, cable, household item, or component.';
  }
  if (!placeTitle || !placeDesc) return;
  if (loc && (locType === 'room' || locType === 'site')) {
    placeTitle.textContent = `New Container in ${loc.name}`;
    placeDesc.textContent = 'Set up a bin, shelf, or multi-drawer organizer here.';
  } else if (loc) {
    placeTitle.textContent = `New Drawer or Box in ${loc.name}`;
    placeDesc.textContent = 'Organize items inside this container.';
  } else {
    placeTitle.textContent = 'New Space or Container';
    placeDesc.textContent = 'Create a room, storage area, bin, or multi-drawer organizer.';
  }
}

export function chooseAddAction(choice) {
  closeModal('add-action-sheet');
  const ctxLocId = state.currentView === 'item'
    ? (state.items.find(i => i.id === state.currentLocationId)?.location_id || null)
    : (state.currentLocationId || null);

  if (choice === 'bundle') {
    openItemBundleModal(ctxLocId);
  } else if (choice === 'snap') {
    openRapidEntryModal(ctxLocId);
  } else if (choice === 'item' || choice === 'manual') {
    openAddItemModal(ctxLocId, null);
  } else if (choice === 'container' || choice === 'location') {
    const parentId = state.currentView === 'room' && ctxLocId ? ctxLocId : null;
    invokeRegisteredAction('openUnitSetupWizard', [parentId]);
  } else if (choice === 'space') {
    openAddStorageModal(null, 'room', { lockType: true });
  } else if (choice === 'place') {
    const ctxLoc = getAddSheetContextLocation();
    const ctxType = ctxLoc ? getLocType(ctxLoc) : null;
    if (ctxLoc && (ctxType === 'room' || ctxType === 'site')) {
      invokeRegisteredAction('openUnitSetupWizard', [ctxLoc.id]);
    } else if (ctxLoc) {
      openAddStorageModal(ctxLoc.id, 'drawer');
    } else {
      openAddStorageModal(null, 'room');
    }
  }
}

// ============================================================================
// 2. ADD / EDIT ITEM MODAL
// ============================================================================
let pendingItemModalPhotoFile = null;
let pendingItemModalPreviewUrl = null;
let itemModalPasteBound = false;

function setItemModalPhotoFile(file) {
  if (pendingItemModalPreviewUrl) {
    URL.revokeObjectURL(pendingItemModalPreviewUrl);
    pendingItemModalPreviewUrl = null;
  }
  pendingItemModalPhotoFile = file || null;
  const label = document.getElementById('item-photo-input-label');
  const preview = document.getElementById('item-photo-preview');
  const photoInput = document.getElementById('item-photo-input');
  if (photoInput && file) {
    photoInput.dataset.remotePhotoPath = '';
  }
  if (file) {
    if (label) label.textContent = file.name || 'Pasted screenshot';
    if (preview) {
      pendingItemModalPreviewUrl = URL.createObjectURL(file);
      preview.src = pendingItemModalPreviewUrl;
      preview.style.display = 'block';
    }
  } else {
    if (label) label.textContent = 'Add photo or paste (Ctrl+V)';
    if (preview) {
      preview.removeAttribute('src');
      preview.style.display = 'none';
    }
  }
}

registerModalForceCloseHook('add-item-modal', () => {
  setItemModalPhotoFile(null);
});

function bindItemModalPaste() {
  if (itemModalPasteBound) return;
  itemModalPasteBound = true;
  document.addEventListener('paste', (e) => {
    const modal = document.getElementById('add-item-modal');
    if (!modal || !modal.classList.contains('open')) return;
    const imgFile = extractImageFromClipboard(e.clipboardData);
    if (!imgFile) return;
    e.preventDefault();
    setItemModalPhotoFile(imgFile);
    showToast('Screenshot pasted as item photo!');
  });
}

export function applyPlacementChip(targetInputId, value, appendMode = false) {
  const input = document.getElementById(targetInputId);
  if (!input) return;
  input.value = String(value || '');
  input.focus();
  if (appendMode && typeof input.setSelectionRange === 'function') {
    const len = input.value.length;
    input.setSelectionRange(len, len);
  }
  const modal = input.closest?.('.modal-scrim');
  if (modal?.id) markModalDirty(modal.id);
}

export function openAddItemModal(defaultLocationId = null, existingItem = null, options = {}) {
  if (isDomEventOrNode(defaultLocationId)) defaultLocationId = null;
  if (isDomEventOrNode(existingItem) || (existingItem && typeof existingItem === 'object' && !('id' in existingItem))) {
    existingItem = null;
  }
  if (isDomEventOrNode(options) || !options || typeof options !== 'object') options = {};
  bindItemModalPaste();
  populateLocationDropdowns();
  const modal = document.getElementById('add-item-modal');
  const title = document.getElementById('item-modal-title');
  const submitBtn = document.getElementById('item-submit-btn');

  document.getElementById('edit-item-id').value = existingItem ? existingItem.id : '';
  document.getElementById('item-name').value = existingItem ? existingItem.name : '';
  document.getElementById('item-quantity').value =
    existingItem && existingItem.quantity !== null && existingItem.quantity !== undefined ? existingItem.quantity : '';
  document.getElementById('item-unit').value = existingItem ? (existingItem.unit || 'pcs') : 'pcs';
  document.getElementById('item-category').value = existingItem ? (existingItem.category || '') : '';
  document.getElementById('item-serial').value = existingItem ? (existingItem.serial_or_part_number || '') : '';
  document.getElementById('item-tags').value = existingItem ? (existingItem.tags || '') : '';
  document.getElementById('item-description').value = existingItem ? (existingItem.description || '') : '';
  const placementEl = document.getElementById('item-placement');
  if (placementEl) placementEl.value = existingItem ? (existingItem.placement || '') : '';

  const photoInput = document.getElementById('item-photo-input');
  if (photoInput) {
    photoInput.value = '';
    photoInput.dataset.remotePhotoPath = '';
  }
  setItemModalPhotoFile(null);

  const locSelect = document.getElementById('item-location-select');
  if (locSelect) {
    const locVal = existingItem ? existingItem.location_id : defaultLocationId;
    locSelect.value = locVal ? String(locVal) : '';
  }
  itemLocationPickerExpanded = false;
  syncItemLocationPill();

  const moreDetails = document.getElementById('item-more-details');
  if (moreDetails) moreDetails.open = Boolean((existingItem && itemHasOptionalDetails(existingItem)) || options.focusId);

  if (title) title.textContent = existingItem ? 'Edit Item' : 'Add Item Manually';
  if (submitBtn) submitBtn.textContent = existingItem ? 'Save changes' : 'Save item';
  const smartBanner = document.getElementById('item-smart-import-banner');
  if (smartBanner) smartBanner.style.display = existingItem ? 'none' : '';

  markModalClean('add-item-modal');
  modal?.classList.add('open');
  if (options.focusId) {
    setTimeout(() => document.getElementById(options.focusId)?.focus(), 50);
  }
}

let itemLocationPickerExpanded = false;

function itemHasOptionalDetails(item) {
  const unit = (item.unit || '').trim().toLowerCase();
  return Boolean(
    (unit && unit !== 'pcs')
    || item.category
    || item.serial_or_part_number
    || item.tags
    || item.description
  );
}

function syncItemLocationPill() {
  const locSelect = document.getElementById('item-location-select');
  const pillBar = document.getElementById('item-location-pill-bar');
  const pillName = document.getElementById('item-location-pill-name');
  const locField = document.getElementById('item-location-field');
  const locId = parseInt(locSelect?.value, 10) || null;
  const loc = locId ? state.locationMap.get(locId) : null;
  const showPill = Boolean(loc && !itemLocationPickerExpanded);

  if (pillName && loc) pillName.textContent = formatHumanPath(loc.full_path || loc.name);
  if (pillBar) pillBar.style.display = showPill ? 'flex' : 'none';
  if (locField) locField.style.display = showPill ? 'none' : '';
}

export function switchManualItemToSmartImport() {
  const locRaw = document.getElementById('item-location-select')?.value;
  const locId = locRaw ? parseInt(locRaw, 10) : null;
  closeModal('add-item-modal', true);
  openItemBundleModal(locId);
}

export function toggleItemLocationPicker() {
  itemLocationPickerExpanded = true;
  syncItemLocationPill();
  document.getElementById('item-location-select')?.focus();
}

export function handleItemLocationChange() {
  itemLocationPickerExpanded = false;
  syncItemLocationPill();
}

export function handleItemPhotoPreview(e) {
  const file = e.target.files && e.target.files[0];
  if (e.target) e.target.dataset.remotePhotoPath = '';
  setItemModalPhotoFile(file || null);
}

export async function handleItemFormSubmit(e) {
  e.preventDefault();
  return withSubmitLock('item-submit-btn', 'Saving...', async () => {
    const editId = document.getElementById('edit-item-id').value;
    const name = document.getElementById('item-name').value.trim();
    const locRaw = document.getElementById('item-location-select').value;
    const locationId = locRaw ? parseInt(locRaw, 10) : null;
    const qtyVal = document.getElementById('item-quantity').value;
    const quantity = qtyVal === '' ? null : parseInt(qtyVal, 10);
    const unit = document.getElementById('item-unit').value.trim() || 'pcs';
    const category = document.getElementById('item-category').value.trim() || null;
    const serialOrPartNumber = document.getElementById('item-serial').value.trim() || null;
    const tags = document.getElementById('item-tags').value.trim() || null;
    const description = document.getElementById('item-description').value.trim() || null;
    const placementEl = document.getElementById('item-placement');
    const placement = placementEl ? (placementEl.value.trim().slice(0, 200) || null) : undefined;
    const photoInput = document.getElementById('item-photo-input');

    try {
      let uploadedPhotoPath = photoInput?.dataset?.remotePhotoPath || undefined;
      const localFile = pendingItemModalPhotoFile || (photoInput && photoInput.files && photoInput.files[0]) || null;
      if (!uploadedPhotoPath && localFile) {
        uploadedPhotoPath = await uploadPhotoAndGetPath(localFile);
      }

      const payload = {
        name,
        location_id: locationId,
        quantity,
        unit,
        category,
        serial_or_part_number: serialOrPartNumber,
        tags,
        description
      };
      if (placement !== undefined) payload.placement = placement;
      if (uploadedPhotoPath) payload.item_photo = uploadedPhotoPath;

      let savedItem = null;
      let oldLocId = null;
      let oldCat = null;
      if (editId) {
        const existingItem = (state.items || []).find((it) => Number(it.id) === Number(editId));
        if (existingItem?.updated_at) {
          payload.expected_updated_at = existingItem.updated_at;
        }
        oldLocId = existingItem?.location_id ?? null;
        oldCat = existingItem?.category ?? null;
        savedItem = await apiPatch(`/api/v1/items/${editId}`, payload, 'Could not update item.');
      } else {
        savedItem = await apiPost('/api/v1/items', payload, 'Could not save item.');
      }

      closeModal('add-item-modal', true);
      showToast(editId ? `Updated "${name}".` : `Saved "${name}".`);
      if (savedItem && savedItem.id != null) {
        upsertItemInState(savedItem, { oldLocationId: oldLocId, oldCategory: oldCat, isNew: !editId });
        if (typeof state.onWorkspaceRefresh === 'function') state.onWorkspaceRefresh();
      } else {
        await loadAllData();
      }
    } catch (err) {
      if (editId && err && err.status === 409) {
        const latest = await apiGet(`/api/v1/items/${editId}`, 'Could not refresh latest item.').catch(() => null);
        if (latest && Array.isArray(state.items)) {
          const idx = state.items.findIndex((it) => Number(it.id) === Number(editId));
          if (idx >= 0 && latest.updated_at) {
            state.items[idx] = { ...state.items[idx], updated_at: latest.updated_at };
          }
        }
        showToast(
          'This item was updated in another tab or device. Review your fields and click Save changes again to keep your changes.',
          'error'
        );
        return;
      }
      showToast(err.message, 'error');
    }
  });
}

// ============================================================================
// 3. ADD / EDIT ROOM, CONTAINER, OR DRAWER MODAL
// ============================================================================
export function openAddStorageModal(parentLocationId = null, kind = 'unit', options = {}) {
  if (isDomEventOrNode(parentLocationId)) parentLocationId = null;
  if (typeof kind !== 'string' || !kind) kind = 'unit';
  if (isDomEventOrNode(options) || !options || typeof options !== 'object') options = {};
  const modal = document.getElementById('add-storage-modal');
  document.getElementById('edit-storage-id').value = '';
  document.getElementById('storage-name').value = '';
  const labelInput = document.getElementById('storage-label');
  if (labelInput) labelInput.value = '';
  const placementInput = document.getElementById('storage-placement');
  if (placementInput) placementInput.value = '';
  document.getElementById('storage-desc').value = '';
  document.getElementById('auto-drawers-toggle').checked = false;
  toggleAutoDrawersUi();
  const useGridEl = document.getElementById('use-grid-toggle');
  if (useGridEl) {
    useGridEl.checked = false;
    toggleUseGridUi();
  }

  const binPhoto = document.getElementById('storage-bin-photo');
  const spotPhoto = document.getElementById('storage-spot-photo');
  if (binPhoto) {
    binPhoto.value = '';
    binPhoto.dataset.remotePhotoPath = '';
  }
  if (spotPhoto) {
    spotPhoto.value = '';
    spotPhoto.dataset.remotePhotoPath = '';
  }
  document.getElementById('storage-bin-photo-label').textContent = 'Add photo';
  document.getElementById('storage-spot-photo-label').textContent = 'Add photo';
  document.getElementById('storage-delete-btn').style.display = 'none';
  document.getElementById('storage-inline-room-field').style.display = 'none';
  const moreDetails = document.getElementById('storage-more-details');
  if (moreDetails) moreDetails.open = false;

  storageContextLocked = Boolean(parentLocationId || options.lockType);
  storageParentPickerExpanded = false;
  for (const id of ['seg-room', 'seg-unit', 'seg-box', 'seg-drawer']) {
    const segBtn = document.getElementById(id);
    if (segBtn) segBtn.style.display = '';
  }
  document.getElementById('storage-type-segmented').style.display = storageContextLocked ? 'none' : 'flex';

  setStorageTypeChoice(kind, parentLocationId);
  selectRoomEmoji('🔧');

  markModalClean('add-storage-modal');
  modal?.classList.add('open');
}

export function openEditStorageModal(locationId) {
  const loc = state.locationMap.get(locationId);
  if (!loc) return;

  const ltype = getLocType(loc);
  const parentLoc = loc.parent_id ? state.locationMap.get(loc.parent_id) : null;
  const parentType = parentLoc ? getLocType(parentLoc) : null;
  let kind = 'drawer';
  if (ltype === 'room' || ltype === 'site') {
    kind = 'room';
  } else if (ltype === 'container') {
    kind = 'unit';
  } else if ((ltype === 'box' || ltype === 'kit') && (!parentLoc || parentType === 'room' || parentType === 'site' || isUnknownPlaceholder(parentLoc))) {
    kind = 'box';
  }

  document.getElementById('edit-storage-id').value = String(loc.id);
  for (const [inputId, labelId] of [['storage-bin-photo', 'storage-bin-photo-label'], ['storage-spot-photo', 'storage-spot-photo-label']]) {
    const photoEl = document.getElementById(inputId);
    if (photoEl) {
      photoEl.value = '';
      photoEl.dataset.remotePhotoPath = '';
    }
    const photoLabelEl = document.getElementById(labelId);
    if (photoLabelEl) photoLabelEl.textContent = 'Add photo';
  }
  const canSwitchBoxVsUnit = (
    ltype === 'box'
    || ltype === 'kit'
    || (ltype === 'container' && !(loc.children && loc.children.length > 0))
  );
  const segWrap = document.getElementById('storage-type-segmented');
  if (segWrap) segWrap.style.display = canSwitchBoxVsUnit ? 'flex' : 'none';
  for (const [id, vis] of [['seg-room', !canSwitchBoxVsUnit], ['seg-unit', true], ['seg-box', true], ['seg-drawer', !canSwitchBoxVsUnit]]) {
    const segBtn = document.getElementById(id);
    if (segBtn) segBtn.style.display = vis ? '' : 'none';
  }
  storageContextLocked = !canSwitchBoxVsUnit;
  storageParentPickerExpanded = false;
  setStorageTypeChoice(kind, loc.parent_id, loc.id);

  document.getElementById('storage-modal-title').textContent = `Edit ${loc.name}`;
  document.getElementById('storage-name').value = loc.name;
  const labelInput = document.getElementById('storage-label');
  if (labelInput) labelInput.value = loc.label || '';
  const placementInput = document.getElementById('storage-placement');
  if (placementInput) placementInput.value = loc.placement || '';
  document.getElementById('storage-desc').value = loc.description || '';
  document.getElementById('multi-drawer-box').style.display = 'none';
  document.getElementById('storage-delete-btn').style.display = 'inline-flex';
  const moreDetails = document.getElementById('storage-more-details');
  if (moreDetails) moreDetails.open = Boolean(loc.description || (kind !== 'room' && loc.label));

  if (kind === 'room') {
    selectRoomEmoji(getRoomEmoji(loc));
  }

  markModalClean('add-storage-modal');
  document.getElementById('add-storage-modal')?.classList.add('open');
}

export function setStorageTypeChoice(kind, selectedParentId = null, excludeId = null) {
  state.storageTypeChoice = kind;
  document.getElementById('seg-room')?.classList.toggle('active', kind === 'room');
  document.getElementById('seg-unit')?.classList.toggle('active', kind === 'unit');
  document.getElementById('seg-box')?.classList.toggle('active', kind === 'box');
  document.getElementById('seg-drawer')?.classList.toggle('active', kind === 'drawer');

  const isEditing = Boolean(document.getElementById('edit-storage-id').value);
  const title = document.getElementById('storage-modal-title');
  const emojiField = document.getElementById('room-emoji-field');
  const parentField = document.getElementById('storage-parent-field');
  const parentLabel = document.getElementById('storage-parent-label');
  const nameLabel = document.getElementById('storage-name-label');
  const nameInput = document.getElementById('storage-name');
  const placementField = document.getElementById('storage-placement-field');
  const placementLabel = document.getElementById('storage-placement-label');
  const multiBox = document.getElementById('multi-drawer-box');
  const binPhotoField = document.getElementById('storage-bin-photo-field');
  const binPhotoTitle = document.getElementById('storage-bin-photo-title');
  const spotPhotoTitle = document.getElementById('storage-spot-photo-title');

  const labelField = document.getElementById('storage-label-field');
  if (kind === 'room') {
    if (!isEditing) title.textContent = 'Add a space';
    emojiField.style.display = 'flex';
    parentField.style.display = 'flex';
    parentLabel.textContent = 'Inside another space? (Optional)';
    document.getElementById('storage-inline-room-field').style.display = 'none';
    nameLabel.textContent = 'Space name *';
    nameInput.placeholder = 'e.g. Garage, Office, Bedroom, Closet';
    if (placementField) placementField.style.display = 'none';
    if (labelField) labelField.style.display = 'none';
    multiBox.style.display = 'none';
    binPhotoField.style.display = 'none';
    if (binPhotoTitle) binPhotoTitle.textContent = 'Photo (Optional)';
    spotPhotoTitle.textContent = 'Space photo (Optional)';
    populateStorageParentDropdown('room', selectedParentId, excludeId);
  } else if (kind === 'unit') {
    if (!isEditing) title.textContent = 'Add a container';
    emojiField.style.display = 'none';
    parentField.style.display = 'flex';
    parentLabel.textContent = 'Which space is it in?';
    nameLabel.textContent = 'Container name *';
    nameInput.placeholder = 'e.g. Yellow Organizer, Clear Tote, Tool Chest';
    if (placementField) placementField.style.display = 'flex';
    if (placementLabel) placementLabel.textContent = 'Where in the room? (Optional)';
    if (labelField) labelField.style.display = 'flex';
    multiBox.style.display = isEditing ? 'none' : 'block';
    binPhotoField.style.display = 'flex';
    if (binPhotoTitle) binPhotoTitle.textContent = 'Photo (Optional)';
    spotPhotoTitle.textContent = 'Where it sits';
    populateStorageParentDropdown('unit', selectedParentId, excludeId);
  } else if (kind === 'box') {
    if (!isEditing) title.textContent = 'Add a loose box';
    emojiField.style.display = 'none';
    parentField.style.display = 'flex';
    parentLabel.textContent = 'Which space or spot is it in?';
    nameLabel.textContent = 'Box name *';
    nameInput.placeholder = 'e.g. Shipping Box, Winter Clothes Box, Cable Box';
    if (placementField) placementField.style.display = 'flex';
    if (placementLabel) placementLabel.textContent = 'Where in the room? (Optional)';
    if (labelField) labelField.style.display = 'flex';
    multiBox.style.display = 'none';
    binPhotoField.style.display = 'flex';
    if (binPhotoTitle) binPhotoTitle.textContent = 'Box photo (Optional)';
    spotPhotoTitle.textContent = 'Photo of where it sits (Optional)';
    populateStorageParentDropdown('box', selectedParentId, excludeId);
  } else {
    if (!isEditing) title.textContent = 'Add a drawer or bin';
    emojiField.style.display = 'none';
    parentField.style.display = 'flex';
    parentLabel.textContent = 'Inside which container?';
    nameLabel.textContent = 'Drawer or bin label *';
    nameInput.placeholder = 'e.g. Drawer 1, Top Bin, Batteries';
    if (placementField) placementField.style.display = 'flex';
    if (placementLabel) placementLabel.textContent = 'Spot / placement (Optional)';
    if (labelField) labelField.style.display = 'flex';
    multiBox.style.display = 'none';
    binPhotoField.style.display = 'flex';
    if (binPhotoTitle) binPhotoTitle.textContent = 'Photo (Optional)';
    spotPhotoTitle.textContent = 'Where it sits';
    populateStorageParentDropdown('drawer', selectedParentId, excludeId);
  }

  placeStorageSpotPhotoField(kind === 'room' || kind === 'box');
  syncStorageParentPill();
}

let storageContextLocked = false;
let storageParentPickerExpanded = false;

function placeStorageSpotPhotoField(upfront) {
  const spotField = document.getElementById('storage-spot-photo-field');
  const slot = document.getElementById(upfront ? 'storage-primary-photo-slot' : 'storage-spot-photo-slot');
  if (spotField && slot && spotField.parentElement !== slot) {
    slot.appendChild(spotField);
  }
}

export function syncStorageParentPill() {
  const sel = document.getElementById('storage-parent-select');
  const pillBar = document.getElementById('storage-parent-pill-bar');
  const pillName = document.getElementById('storage-parent-pill-name');
  const parentField = document.getElementById('storage-parent-field');
  const rawVal = sel?.value || '';
  const parentId = parseInt(rawVal, 10) || null;
  const parentLoc = parentId ? state.locationMap.get(parentId) : null;
  const topLevelLocked = storageContextLocked && rawVal === '';
  const showPill = Boolean((parentLoc || topLevelLocked) && !storageParentPickerExpanded);

  if (pillName) {
    if (parentLoc) {
      pillName.textContent = formatHumanPath(parentLoc.full_path || parentLoc.name);
    } else {
      pillName.textContent = state.storageTypeChoice === 'room' ? 'Places (top level)' : 'Needs a home';
    }
  }
  if (pillBar) pillBar.style.display = showPill ? 'flex' : 'none';
  if (parentField) parentField.style.display = showPill ? 'none' : 'flex';
}

export function toggleStorageParentPicker() {
  storageParentPickerExpanded = true;
  syncStorageParentPill();
  document.getElementById('storage-parent-select')?.focus();
}

export function selectRoomEmoji(emoji) {
  const input = document.getElementById('room-emoji-input');
  if (input) input.value = emoji;
  const buttons = document.querySelectorAll('#room-emoji-picker .emoji-choice');
  for (const b of buttons) {
    b.classList.toggle('active', b.dataset.emoji === emoji);
  }
}

export function handleStorageParentChange() {
  const sel = document.getElementById('storage-parent-select');
  const inlineField = document.getElementById('storage-inline-room-field');
  if (sel && inlineField) {
    inlineField.style.display = sel.value === '__new__' ? 'flex' : 'none';
  }
  storageParentPickerExpanded = false;
  syncStorageParentPill();
}

export function toggleAutoDrawersUi() {
  const checked = document.getElementById('auto-drawers-toggle').checked;
  const inputs = document.getElementById('auto-drawers-inputs');
  if (inputs) inputs.style.display = checked ? 'block' : 'none';
  if (checked) {
    const gridToggle = document.getElementById('use-grid-toggle');
    const gridInputs = document.getElementById('use-grid-inputs');
    if (gridToggle) gridToggle.checked = false;
    if (gridInputs) gridInputs.style.display = 'none';
  }
  updateDrawerBatchPreview();
}

export function toggleUseGridUi() {
  const checked = Boolean(document.getElementById('use-grid-toggle')?.checked);
  const inputs = document.getElementById('use-grid-inputs');
  if (inputs) inputs.style.display = checked ? 'block' : 'none';
  if (checked) {
    const autoToggle = document.getElementById('auto-drawers-toggle');
    const autoInputs = document.getElementById('auto-drawers-inputs');
    if (autoToggle) autoToggle.checked = false;
    if (autoInputs) autoInputs.style.display = 'none';
  }
}

export function updateDrawerBatchPreview() {
  const prefix = document.getElementById('auto-prefix').value;
  const start = parseInt(document.getElementById('auto-start').value, 10) || 1;
  const end = parseInt(document.getElementById('auto-end').value, 10) || start;
  const count = Math.max(0, end - start + 1);
  const preview = document.getElementById('auto-drawers-preview-text');
  if (preview) {
    preview.textContent = `Creates ${pluralize(count, 'drawer')} (${prefix} ${start} through ${prefix} ${end})`;
  }
}

export function handleStoragePhotoChange(e, kind) {
  const file = e.target.files && e.target.files[0];
  if (e.target) e.target.dataset.remotePhotoPath = '';
  const labelId = kind === 'bin' ? 'storage-bin-photo-label' : 'storage-spot-photo-label';
  const el = document.getElementById(labelId);
  if (el) el.textContent = file ? file.name : 'Add photo';
}

export async function handleStorageFormSubmit(e) {
  e.preventDefault();
  return withSubmitLock('storage-submit-btn', 'Saving...', async () => {
    const editId = document.getElementById('edit-storage-id').value;
    const name = document.getElementById('storage-name').value.trim();
    const description = document.getElementById('storage-desc').value.trim() || null;
    const kind = state.storageTypeChoice;

    try {
      let parentId = null;
      const rawParent = document.getElementById('storage-parent-select').value;
      if (rawParent === '__new__') {
        const inlineName = document.getElementById('inline-room-name').value.trim();
        if (!inlineName) {
          showToast('Please enter a name for the new space.', 'error');
          return;
        }
        const createdRoom = await ensureRoomExists(inlineName, '🏠');
        parentId = createdRoom.id;
      } else if (rawParent) {
        parentId = parseInt(rawParent, 10);
      }

      const binInput = document.getElementById('storage-bin-photo');
      const spotInput = document.getElementById('storage-spot-photo');
      const binFile = binInput?.files?.[0];
      const spotFile = spotInput?.files?.[0];
      const containerPhotoPath = binInput?.dataset?.remotePhotoPath || (binFile ? await uploadPhotoAndGetPath(binFile) : undefined);
      const contextPhotoPath = spotInput?.dataset?.remotePhotoPath || (spotFile ? await uploadPhotoAndGetPath(spotFile) : undefined);

      const existingLoc = editId ? state.locationMap.get(parseInt(editId, 10)) : null;
      const parentLoc = parentId ? state.locationMap.get(parentId) : null;
      const parentType = parentLoc ? getLocType(parentLoc) : null;
      let locationType = 'bin';
      if (kind === 'room') {
        locationType = 'room';
      } else if (kind === 'unit') {
        locationType = 'container';
      } else if (kind === 'box') {
        locationType = (existingLoc && ['box', 'kit'].includes(getLocType(existingLoc))) ? getLocType(existingLoc) : 'box';
      } else if (existingLoc && !['room', 'site', 'container'].includes(getLocType(existingLoc))) {
        locationType = getLocType(existingLoc);
      } else if (parentLoc && !['room', 'site', 'container'].includes(parentType)) {
        locationType = 'box';
      }
      const parentHasGrid = Boolean(parentLoc && Number(parentLoc.grid_rows) > 0 && Number(parentLoc.grid_cols) > 0);
      if (!editId && kind === 'drawer' && parentHasGrid) {
        locationType = inferUnitChildSlotType(parentLoc);
      }
      const storageLabel = (document.getElementById('storage-label')?.value || '').trim() || null;
      const storagePlacementEl = document.getElementById('storage-placement');
      const storagePlacement = storagePlacementEl ? (storagePlacementEl.value.trim().slice(0, 200) || null) : null;
      const payload = {
        name,
        label: kind === 'room' ? null : storageLabel,
        placement: kind === 'room' ? null : storagePlacement,
        description,
        location_type: locationType,
        parent_id: parentId
      };
      if (!editId && kind === 'drawer' && parentHasGrid) {
        const openCell = findFirstOpenGridCoord(parentLoc);
        if (openCell) {
          payload.grid_row = openCell.grid_row;
          payload.grid_col = openCell.grid_col;
          payload.grid_row_span = 1;
          payload.grid_col_span = 1;
        }
      }
      if (containerPhotoPath) payload.container_photo = containerPhotoPath;
      if (contextPhotoPath) payload.context_photo = contextPhotoPath;

      if (!editId && kind === 'unit' && document.getElementById('auto-drawers-toggle').checked) {
        payload.auto_generate_children = {
          prefix: document.getElementById('auto-prefix').value,
          start: parseInt(document.getElementById('auto-start').value, 10) || 1,
          end: parseInt(document.getElementById('auto-end').value, 10) || 10,
          child_type: 'bin'
        };
      }

      const saved = editId
        ? await apiPatch(`/api/v1/locations/${editId}`, payload, 'Could not save space.')
        : await apiPost('/api/v1/locations', payload, 'Could not save space.');

      if (kind === 'room') {
        const emoji = document.getElementById('room-emoji-input').value || '🏠';
        state.roomEmojis[saved.id] = emoji;
        state.roomEmojis[saved.name.toLowerCase()] = emoji;
        saveJsonStorage('wims_room_emojis', state.roomEmojis);
      }

      const openGridAfterSave = !editId && kind === 'unit' && Boolean(document.getElementById('use-grid-toggle')?.checked);
      const initialGridRows = openGridAfterSave ? (parseInt(document.getElementById('new-grid-rows')?.value, 10) || 3) : null;
      const initialGridCols = openGridAfterSave ? (parseInt(document.getElementById('new-grid-cols')?.value, 10) || 6) : null;

      closeModal('add-storage-modal', true);
      showToast(editId ? `Updated "${name}".` : `Added "${name}".`);
      await refreshLocationsTree();
      if (typeof state.onWorkspaceRefresh === 'function') state.onWorkspaceRefresh();

      if (openGridAfterSave && saved?.id) {
        navToStorageUnit(saved.id, true);
        openInlineGridDesigner(saved.id, initialGridRows, initialGridCols);
      } else if (!editId && kind === 'box' && saved?.id) {
        navToDrawer(saved.id, true);
      }
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
}

export async function handleStorageDelete() {
  const editId = document.getElementById('edit-storage-id').value;
  if (!editId) return;
  const loc = state.locationMap.get(parseInt(editId, 10));
  if (!(await confirmAction(`Delete "${loc ? loc.name : 'this space'}"? Any boxes or items inside will be moved to "Needs a home" so nothing is lost.`, { title: 'Delete space?', confirmText: 'Delete' }))) return;

  return withSubmitLock('storage-delete-btn', 'Deleting...', async () => {
    try {
      const parentId = loc?.parent_id || null;
      await apiDelete(`/api/v1/locations/${editId}`, 'Could not delete space.');
      closeModal('add-storage-modal', true);
      showToast('Deleted.');
      await Promise.all([refreshLocationsTree(), refreshSummary()]);
      if (typeof state.onWorkspaceRefresh === 'function') state.onWorkspaceRefresh();
      const parentNode = parentId ? state.locationMap.get(parentId) : null;
      if (parentNode && !isUnknownPlaceholder(parentNode)) {
        const pType = getLocType(parentNode);
        if (pType === 'room' || pType === 'site') {
          navToRoom(parentNode.id, true);
        } else if (pType === 'container' || state.containers.some(c => c.id === parentNode.id)) {
          navToStorageUnit(parentNode.id, true);
        } else {
          navToDrawer(parentNode.id, true);
        }
      } else {
        navToHome();
      }
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
}

// Register desktop QR camera handoff for modal photo inputs
registerDesktopPhotoHandler('item-photo-input', {
  label: 'Item photo',
  onPhotoReceived: (photo) => {
    const input = document.getElementById('item-photo-input');
    if (input) {
      input.value = '';
      input.dataset.remotePhotoPath = photo.original_path;
    }
    const label = document.getElementById('item-photo-input-label');
    if (label) label.textContent = 'Photo from phone ready';
    markModalDirty('add-item-modal');
    showToast('Photo received from phone!');
  },
});

registerDesktopPhotoHandler('storage-bin-photo', {
  label: 'Inside photo',
  onPhotoReceived: (photo) => {
    const input = document.getElementById('storage-bin-photo');
    if (input) {
      input.value = '';
      input.dataset.remotePhotoPath = photo.original_path;
    }
    const label = document.getElementById('storage-bin-photo-label');
    if (label) label.textContent = 'Photo from phone ready';
    markModalDirty('add-storage-modal');
    showToast('Photo received from phone!');
  },
});

registerDesktopPhotoHandler('storage-spot-photo', {
  label: 'Where it sits',
  onPhotoReceived: (photo) => {
    const input = document.getElementById('storage-spot-photo');
    if (input) {
      input.value = '';
      input.dataset.remotePhotoPath = photo.original_path;
    }
    const label = document.getElementById('storage-spot-photo-label');
    if (label) label.textContent = 'Photo from phone ready';
    markModalDirty('add-storage-modal');
    showToast('Photo received from phone!');
  },
});
