/**
 * Utility Modals: Quick Photo Upload, More Modal, QR Print Sheet & Group-into-Box Modal
 */
import { apiGet, apiPatch, apiPost } from './api.js';
import {
  closeModal,
  dataArgsAttr,
  escapeHtml,
  pluralize,
  registerModalForceCloseHook,
  sanitizePhotoUrl,
  showToast,
  withSubmitLock
} from './dom.js';
import { registerDesktopPhotoHandler, requestPhotoForInput } from './phone-capture.js';
import { uploadPhotoAndGetPath } from './photo-compress.js';
import {
  markModalDirty,
  openRapidEntryModal,
  startRapidPhoneCapture,
  triggerRapidPhotoAndScan
} from './rapid-entry-modal.js';
import {
  ensureSubtreeItemsLoaded,
  formatHumanPath,
  getLocType,
  isUnknownPlaceholder,
  loadAllData,
  state,
  updateNavStateAndCounts
} from './state.js';
import { markModalClean } from './unsaved-guard.js';
import { expandSubBox } from './views-shared.js';

// ============================================================================
// 5. QUICK PHOTO UPLOAD MODAL
// ============================================================================
let pendingQuickPhotoFile = null;
let pendingQuickPhotoPreviewUrl = null;
let quickPhotoEventsBound = false;

function setQuickPhotoFile(file) {
  if (pendingQuickPhotoPreviewUrl) {
    URL.revokeObjectURL(pendingQuickPhotoPreviewUrl);
    pendingQuickPhotoPreviewUrl = null;
  }
  pendingQuickPhotoFile = file || null;
  const label = document.getElementById('quick-photo-input-label');
  const preview = document.getElementById('quick-photo-preview');
  const icon = document.getElementById('quick-photo-icon');

  if (file) {
    if (label) label.textContent = file.name || 'Pasted photo';
    if (preview) {
      pendingQuickPhotoPreviewUrl = URL.createObjectURL(file);
      preview.src = pendingQuickPhotoPreviewUrl;
      preview.style.display = 'block';
    }
    if (icon) icon.style.display = 'none';
  } else {
    if (label) label.textContent = 'Tap to choose, or paste (Ctrl+V)';
    if (preview) {
      preview.removeAttribute('src');
      preview.style.display = 'none';
    }
    if (icon) icon.style.display = '';
  }
}

registerModalForceCloseHook('quick-photo-modal', () => {
  setQuickPhotoFile(null);
});

export function extractImageFromClipboard(clipboardData) {
  if (!clipboardData) return null;
  const items = clipboardData.items ? Array.from(clipboardData.items) : [];
  for (const item of items) {
    if (item.kind === 'file' && item.type && item.type.startsWith('image/')) {
      const blob = item.getAsFile();
      if (blob) {
        const ext = (blob.type.split('/')[1] || 'png').replace(/[^a-z0-9]/gi, '') || 'png';
        return blob.name ? blob : new File([blob], `pasted-image.${ext}`, { type: blob.type || 'image/png' });
      }
    }
  }
  const files = clipboardData.files ? Array.from(clipboardData.files) : [];
  for (const file of files) {
    if (file && (!file.type || file.type.startsWith('image/'))) {
      return file;
    }
  }
  return null;
}

function bindQuickPhotoPasteAndDrop() {
  if (quickPhotoEventsBound) return;
  quickPhotoEventsBound = true;

  document.addEventListener('paste', (e) => {
    const modal = document.getElementById('quick-photo-modal');
    if (!modal || !modal.classList.contains('open')) return;
    const imgFile = extractImageFromClipboard(e.clipboardData);
    if (!imgFile) return;
    e.preventDefault();
    setQuickPhotoFile(imgFile);
    showToast('Photo pasted! Click Save photo.');
  });

  const dropzone = document.getElementById('quick-photo-dropzone');
  if (dropzone) {
    dropzone.addEventListener('dragover', (e) => {
      e.preventDefault();
      dropzone.classList.add('dragover');
    });
    dropzone.addEventListener('dragleave', () => {
      dropzone.classList.remove('dragover');
    });
    dropzone.addEventListener('drop', (e) => {
      e.preventDefault();
      dropzone.classList.remove('dragover');
      const file = e.dataTransfer?.files?.[0];
      if (file && (!file.type || file.type.startsWith('image/'))) {
        setQuickPhotoFile(file);
      }
    });
  }
  const existingGrid = document.getElementById('quick-photo-existing-grid');
  if (existingGrid) {
    existingGrid.addEventListener('click', (e) => {
      const btn = e.target?.closest?.('.cover-picker-option[data-photo-url]');
      if (!btn) return;
      const url = btn.getAttribute('data-photo-url');
      if (url) {
        attachQuickPhotoPath(url).catch((err) => showToast(err.message || 'Could not attach photo.', 'error'));
      }
    });
  }
}

function collectLocationImportedPhotos(locId, { activeUrl = null, includeParent = true } = {}) {
  const loc = state.locationMap.get(locId);
  if (!loc) return [];
  const seen = new Set();
  const list = [];
  const pushUrl = (rawUrl, thumbUrl, label) => {
    const url = sanitizePhotoUrl(rawUrl || '');
    if (!url || seen.has(url)) return;
    seen.add(url);
    list.push({ url, thumb: sanitizePhotoUrl(thumbUrl || '') || url, label: label || loc.name });
  };
  const resolvedActive = sanitizePhotoUrl(activeUrl !== null ? activeUrl : (loc.container_photo || ''));
  pushUrl(loc.container_photo, null, loc.name);
  if (Array.isArray(loc.photos)) {
    for (const p of loc.photos) pushUrl(p.photo_path, p.thumbnail_path, p.caption || loc.name);
  }
  pushUrl(loc.context_photo, null, loc.name);
  if (includeParent && loc.parent_id) {
    const parent = state.locationMap.get(loc.parent_id);
    if (parent && Array.isArray(parent.photos)) {
      for (const p of parent.photos) pushUrl(p.photo_path, p.thumbnail_path, p.caption || parent.name);
    }
  }
  return list.map(p => ({ ...p, isActive: Boolean(resolvedActive && p.url === resolvedActive) }));
}

export function openQuickPhotoModal(target) {
  bindQuickPhotoPasteAndDrop();
  state.quickPhotoTarget = target;
  document.getElementById('quick-photo-title').textContent = target.title || 'Add photo';
  const input = document.getElementById('quick-photo-input');
  if (input) input.value = '';
  setQuickPhotoFile(null);

  const existingWrap = document.getElementById('quick-photo-existing-wrap');
  const existingGrid = document.getElementById('quick-photo-existing-grid');
  if (existingWrap && existingGrid) {
    let candidates = [];
    if (target.kind === 'item') {
      const item = (state.items || []).find(it => Number(it.id) === Number(target.id));
      if (item && item.location_id) {
        candidates = collectLocationImportedPhotos(Number(item.location_id), {
          activeUrl: item.item_photo || '',
          includeParent: false,
        });
      }
    } else {
      candidates = collectLocationImportedPhotos(Number(target.id));
    }
    if (candidates.length > 0) {
      existingGrid.innerHTML = candidates.map((p) => `
        <button
          type="button"
          class="cover-picker-option ${p.isActive ? 'is-active' : ''}"
          data-photo-url="${escapeHtml(p.url)}"
          title="Use this photo"
        >
          <img src="${escapeHtml(p.thumb)}" alt="${escapeHtml(p.label)}" loading="lazy">
          ${p.isActive ? '<span class="cover-picker-active-tag">Current</span>' : ''}
        </button>
      `).join('');
      existingWrap.style.display = 'block';
    } else {
      existingGrid.innerHTML = '';
      existingWrap.style.display = 'none';
    }
  }

  document.getElementById('quick-photo-modal')?.classList.add('open');
}

export function handleQuickPhotoSelected(e) {
  const file = e.target.files && e.target.files[0];
  setQuickPhotoFile(file || null);
}

export async function attachQuickPhotoPath(uploadedPath) {
  const target = state.quickPhotoTarget;
  if (!target || !uploadedPath) return;
  return withSubmitLock('quick-photo-attach', '', async () => {
    if (target.kind === 'item') {
      await apiPost(
        `/api/v1/items/${target.id}/attachments/from-photo`,
        { photo_path: uploadedPath, set_as_main: true },
        'Could not attach photo.'
      );
    } else if (target.kind === 'item-extra') {
      await apiPost(
        `/api/v1/items/${target.id}/attachments/from-photo`,
        { photo_path: uploadedPath, set_as_main: false },
        'Could not attach photo.'
      );
    } else if (target.kind === 'location-photo') {
      await apiPost(
        `/api/v1/locations/${target.id}/photos/attach`,
        { photo_path: uploadedPath, photo_type: 'container' },
        'Could not attach photo.'
      );
    } else {
      const body = target.kind === 'spot' ? { context_photo: uploadedPath } : { container_photo: uploadedPath };
      await apiPatch(`/api/v1/locations/${target.id}`, body, 'Could not attach photo.');
    }
    setQuickPhotoFile(null);
    closeModal('quick-photo-modal');
    showToast('Photo saved!');
    await loadAllData();
  });
}

export function startQuickPhotoPhoneCapture() {
  const target = state.quickPhotoTarget;
  if (!target) return;
  closeModal('quick-photo-modal');
  requestPhotoForInput('quick-photo-input', {
    label: target.title || 'Take a photo',
    onPhotoReceived: async (photo) => {
      if (photo && photo.original_path) {
        state.quickPhotoTarget = target;
        await attachQuickPhotoPath(photo.original_path);
      }
    },
  });
}

export async function submitQuickPhoto() {
  const file = pendingQuickPhotoFile || document.getElementById('quick-photo-input')?.files?.[0];
  if (!file || !state.quickPhotoTarget) {
    showToast('Please select a photo first.', 'error');
    return;
  }

  return withSubmitLock('quick-photo-save-btn', 'Saving...', async () => {
    try {
      const uploadedPath = await uploadPhotoAndGetPath(file);
      await attachQuickPhotoPath(uploadedPath);
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
}


registerDesktopPhotoHandler('quick-photo-input', {
  getLabel: () => state.quickPhotoTarget?.title || 'Add photo',
  onPhotoReceived: async (photo) => {
    try {
      await attachQuickPhotoPath(photo.original_path);
    } catch (err) {
      showToast(err.message || 'Could not attach photo.', 'error');
    }
  },
});

// ============================================================================
// 6. MORE MODAL, SINGLE QR & BULK QR PRINT
// ============================================================================
let qrPrintTargetIds = [];
let detectedNetworkBaseUrl = '';

export async function fetchNetworkInfo() {
  if (detectedNetworkBaseUrl) return detectedNetworkBaseUrl;
  try {
    const data = await apiGet('/api/v1/locations/network-info');
    detectedNetworkBaseUrl = data.base_url || `http://${data.lan_ip}:${data.port}`;
    return detectedNetworkBaseUrl;
  } catch {
    return window.location.origin;
  }
}

export async function openMoreModal(onThemeSync) {
  updateNavStateAndCounts();
  if (typeof onThemeSync === 'function') {
    onThemeSync();
  } else if (typeof window.syncThemeButtons === 'function') {
    window.syncThemeButtons();
  }
  document.getElementById('more-modal')?.classList.add('open');
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent('wims:more-opened'));
  }
  const lanUrl = await fetchNetworkInfo();
  const lanEl = document.getElementById('more-lan-url');
  if (lanEl) lanEl.textContent = lanUrl;
}

export async function openPrintQrModal(locationId) {
  const loc = state.locationMap.get(locationId);
  if (!loc) return;

  qrPrintTargetIds = [locationId];
  document.getElementById('print-qr-modal-title').textContent = 'Print QR Label';

  const baseInput = document.getElementById('print-qr-base-input');
  if (baseInput && !baseInput.value) {
    baseInput.value = await fetchNetworkInfo();
  }

  renderQrPrintSheet();
  document.getElementById('print-qr-modal')?.classList.add('open');
}

export async function openBulkQrPrintModal() {
  closeModal('more-modal');
  qrPrintTargetIds = state.containers.map(c => c.id);
  document.getElementById('print-qr-modal-title').textContent = `Bulk QR Print (${qrPrintTargetIds.length} Containers)`;

  const baseInput = document.getElementById('print-qr-base-input');
  if (baseInput && !baseInput.value) {
    baseInput.value = await fetchNetworkInfo();
  }

  renderQrPrintSheet();
  document.getElementById('print-qr-modal')?.classList.add('open');
}

export function renderQrPrintSheet() {
  const container = document.getElementById('print-qr-sheet-body');
  if (!container) return;

  const baseInput = document.getElementById('print-qr-base-input');
  const baseUrl = (baseInput?.value?.trim() || window.location.origin).replace(/\/+$/, '');

  if (qrPrintTargetIds.length === 0) {
    container.innerHTML = `<p style="color: var(--text-secondary); text-align: center;">No containers to print yet.</p>`;
    return;
  }

  container.innerHTML = `
    <div class="qr-badges-grid">
      ${qrPrintTargetIds.map(id => {
    const loc = state.locationMap.get(id);
    if (!loc) return '';
    const safeLocId = Number(loc.id);
    const ltype = getLocType(loc);
    const route =
      ltype === 'room' || ltype === 'site'
        ? `/#/room/${safeLocId}`
        : ltype === 'container'
          ? `/#/unit/${safeLocId}`
          : `/#/drawer/${safeLocId}`;
    const deepLink = `${baseUrl}${route}`;
    return `
          <div class="printable-label-badge">
            <div class="label-header">
              <span>WHEREISMYSTUFF</span>
              <span>#${safeLocId}</span>
            </div>
            <div class="label-body">
              <div class="label-qr-wrap">
                <img class="label-qr-code" src="/api/v1/locations/${safeLocId}/qr?base_url=${encodeURIComponent(baseUrl)}" alt="QR Code">
              </div>
              <div style="min-width: 0; flex: 1;">
                <div class="label-title">${escapeHtml(loc.name)}</div>
                <div class="label-path">${escapeHtml(formatHumanPath(loc.full_path))}</div>
              </div>
            </div>
            <div class="label-footer">${escapeHtml(deepLink)}</div>
          </div>
        `;
  }).join('')}
    </div>
  `;
}

let printQrBaseDebounceTimer = null;

registerModalForceCloseHook('print-qr-modal', () => {
  clearTimeout(printQrBaseDebounceTimer);
  printQrBaseDebounceTimer = null;
});

export function handlePrintQrBaseChange() {
  clearTimeout(printQrBaseDebounceTimer);
  printQrBaseDebounceTimer = setTimeout(() => {
    printQrBaseDebounceTimer = null;
    renderQrPrintSheet();
  }, 300);
}

export async function resetPrintQrBaseUrl() {
  clearTimeout(printQrBaseDebounceTimer);
  printQrBaseDebounceTimer = null;
  detectedNetworkBaseUrl = '';
  const baseInput = document.getElementById('print-qr-base-input');
  if (baseInput) baseInput.value = await fetchNetworkInfo();
  renderQrPrintSheet();
}

export function triggerBrowserPrint() {
  window.print();
}

// ============================================================================
// 7. SUB-CONTAINER BOX / KIT GROUPING & CREATION MODAL
// ============================================================================
let groupBoxModalState = {
  parentId: null,
  selectedItemIds: new Set(),
  parentPhotoUrl: null,
  createOnly: false,
};

function syncGroupBoxModalUI() {
  const targetSelect = document.getElementById('group-box-target-select');
  const isNewBox = !targetSelect || !targetSelect.value || targetSelect.value === '__new__';
  const nameField = document.getElementById('group-box-name-field');
  const photoRow = document.getElementById('group-box-photo-row');
  const submitBtn = document.getElementById('group-box-submit-btn');

  if (nameField) nameField.style.display = isNewBox ? 'flex' : 'none';
  if (photoRow) photoRow.style.display = (isNewBox && groupBoxModalState.parentPhotoUrl) ? 'flex' : 'none';

  const count = groupBoxModalState.selectedItemIds.size;
  if (submitBtn) {
    if (!isNewBox) {
      submitBtn.textContent = count > 0 ? `Move ${pluralize(count, 'item')} into Box` : 'Select items to move';
    } else if (count > 0) {
      submitBtn.textContent = `Create Box & Move ${pluralize(count, 'item')}`;
    } else {
      submitBtn.textContent = 'Create Box';
    }
  }
}

function renderGroupBoxItemsChecklist(looseItems) {
  const listEl = document.getElementById('group-box-items-list');
  if (!listEl) return;
  listEl.innerHTML = looseItems.map(item => {
    const safeId = Number(item.id);
    const checked = groupBoxModalState.selectedItemIds.has(safeId);
    const qty = item.quantity !== null && item.quantity !== undefined ? Number(item.quantity) : 1;
    const thumb = sanitizePhotoUrl(item.item_thumbnail || item.item_photo || '');
    return `
      <label class="group-box-item-row">
        <input
          type="checkbox"
          class="group-box-item-chk"
          data-item-id="${safeId}"
          ${checked ? 'checked' : ''}
          data-change-action="toggleGroupBoxItem"
          ${dataArgsAttr([safeId, { $ref: 'checked' }], 'data-change-args')}
        >
        ${thumb ? `<img src="${escapeHtml(thumb)}" alt="${escapeHtml(item.name)}" class="group-box-item-thumb" loading="lazy">` : ''}
        <span class="group-box-item-name">${escapeHtml(item.name)}</span>
        <span class="group-box-item-qty">×${qty}</span>
      </label>
    `;
  }).join('');
}

export function openGroupIntoBoxModal(parentLocationId, options = {}) {
  const parentId = Number(parentLocationId);
  const parentLoc = state.locationMap.get(parentId);
  if (!parentLoc) {
    showToast('Location not found.', 'error');
    return;
  }

  const createOnly = Boolean(options.createOnly);
  const looseItems = state.items.filter(i => Number(i.location_id) === parentId);
  if (!createOnly) {
    void ensureSubtreeItemsLoaded(parentId).then(() => {
      if (groupBoxModalState.parentId !== parentId || groupBoxModalState.createOnly) return;
      const modalEl = document.getElementById('group-into-box-modal');
      if (modalEl && !modalEl.classList.contains('open')) return;
      const refreshed = state.items.filter(i => Number(i.location_id) === parentId);
      if (refreshed.length !== looseItems.length) {
        groupBoxModalState.selectedItemIds = new Set(refreshed.map(i => Number(i.id)));
        const tEl = document.getElementById('group-box-modal-title');
        if (tEl && refreshed.length > 0) tEl.textContent = 'Put items in a Box / Kit';
        const sSec = document.getElementById('group-box-scan-section');
        if (sSec) sSec.style.display = refreshed.length === 0 ? 'flex' : 'none';
        const iSec = document.getElementById('group-box-items-section');
        if (iSec) {
          iSec.style.display = refreshed.length > 0 ? 'flex' : 'none';
          if (refreshed.length > 0) renderGroupBoxItemsChecklist(refreshed);
        }
        syncGroupBoxModalUI();
      }
    }).catch(() => {});
  }
  const childBoxes = (parentLoc.children || []).filter(c => !isUnknownPlaceholder(c));
  const parentPhotoUrl = sanitizePhotoUrl(
    parentLoc.photos?.[0]?.photo_path || parentLoc.container_photo || ''
  ) || null;

  groupBoxModalState = {
    parentId,
    selectedItemIds: new Set(createOnly ? [] : looseItems.map(i => Number(i.id))),
    parentPhotoUrl,
    createOnly,
  };

  const titleEl = document.getElementById('group-box-modal-title');
  if (titleEl) {
    titleEl.textContent = (createOnly || looseItems.length === 0)
      ? 'Add a Box / Kit'
      : 'Put items in a Box / Kit';
  }
  const parentNameEl = document.getElementById('group-box-parent-name');
  if (parentNameEl) {
    parentNameEl.textContent = formatHumanPath(parentLoc.full_path || parentLoc.name);
  }

  const targetField = document.getElementById('group-box-target-field');
  const targetSelect = document.getElementById('group-box-target-select');
  if (targetSelect) {
    targetSelect.innerHTML = '';
    const newOpt = document.createElement('option');
    newOpt.value = '__new__';
    newOpt.textContent = '+ Create a new Box / Kit';
    targetSelect.appendChild(newOpt);
    if (!createOnly && childBoxes.length > 0) {
      for (const box of childBoxes) {
        const opt = document.createElement('option');
        opt.value = String(box.id);
        opt.textContent = box.name;
        targetSelect.appendChild(opt);
      }
      if (targetField) targetField.style.display = 'flex';
    } else if (targetField) {
      targetField.style.display = 'none';
    }
    targetSelect.value = '__new__';
  }

  const nameInput = document.getElementById('group-box-name-input');
  if (nameInput) {
    nameInput.value = '';
    const cats = Array.from(new Set(looseItems.map(i => (i.category || '').trim()).filter(Boolean)));
    nameInput.placeholder = cats.length === 1
      ? `e.g. Assorted ${cats[0]}s, ${cats[0]} Box`
      : 'e.g. Assorted Voltage Regulators, M3 Fasteners Box';
  }

  const usePhotoChk = document.getElementById('group-box-use-photo');
  if (usePhotoChk) {
    usePhotoChk.checked = Boolean(parentPhotoUrl && !createOnly);
  }

  const scanSection = document.getElementById('group-box-scan-section');
  if (scanSection) {
    scanSection.style.display = (createOnly || looseItems.length === 0) ? 'flex' : 'none';
  }

  const itemsSection = document.getElementById('group-box-items-section');
  if (itemsSection) {
    if (looseItems.length > 0) {
      itemsSection.style.display = 'flex';
      renderGroupBoxItemsChecklist(looseItems);
    } else {
      itemsSection.style.display = 'none';
    }
  }

  syncGroupBoxModalUI();
  markModalClean('group-into-box-modal');
  document.getElementById('group-into-box-modal')?.classList.add('open');
  setTimeout(() => nameInput?.focus(), 40);
}

export function handleGroupBoxTargetChange() {
  syncGroupBoxModalUI();
}

export function handleGroupBoxNameKeydown(e) {
  if (e && e.key === 'Enter') {
    e.preventDefault();
    submitGroupIntoBox();
  }
}

export function toggleGroupBoxItem(itemId, checked) {
  const id = Number(itemId);
  if (checked) {
    groupBoxModalState.selectedItemIds.add(id);
  } else {
    groupBoxModalState.selectedItemIds.delete(id);
  }
  syncGroupBoxModalUI();
}

export function toggleAllGroupBoxItems(checked) {
  const parentId = groupBoxModalState.parentId;
  const looseItems = state.items.filter(i => i.location_id === parentId);
  groupBoxModalState.selectedItemIds = new Set(checked ? looseItems.map(i => Number(i.id)) : []);
  renderGroupBoxItemsChecklist(looseItems);
  syncGroupBoxModalUI();
}

export async function submitGroupIntoBox() {
  const parentId = groupBoxModalState.parentId;
  if (!parentId) return;

  const targetSelect = document.getElementById('group-box-target-select');
  const targetVal = targetSelect?.value || '__new__';
  const isNewBox = targetVal === '__new__';
  const boxName = (document.getElementById('group-box-name-input')?.value || '').trim();
  const selectedIds = Array.from(groupBoxModalState.selectedItemIds);
  const usePhoto = Boolean(document.getElementById('group-box-use-photo')?.checked);
  const boxPhoto = (isNewBox && usePhoto && groupBoxModalState.parentPhotoUrl)
    ? groupBoxModalState.parentPhotoUrl
    : null;

  if (isNewBox && !boxName) {
    showToast('Enter a name for the box or kit.', 'error');
    document.getElementById('group-box-name-input')?.focus();
    return;
  }
  if (!isNewBox && selectedIds.length === 0) {
    showToast('Select at least one loose item to move into that box.', 'error');
    return;
  }

  return withSubmitLock('group-box-submit-btn', 'Saving...', async () => {
    try {
      if (selectedIds.length > 0) {
        const payload = {
          parent_location_id: parentId,
          item_ids: selectedIds,
        };
        if (isNewBox) {
          payload.box_name = boxName;
          if (boxPhoto) payload.box_photo = boxPhoto;
        } else {
          payload.target_box_id = parseInt(targetVal, 10);
        }
        const res = await apiPost('/api/v1/items/group-into-box', payload, 'Could not move items into box.');
        if (res.box?.id) expandSubBox(res.box.id);
        closeModal('group-into-box-modal', true);
        showToast(`Moved ${pluralize(res.moved_count, 'item')} into "${res.box.name}"!`);
        await loadAllData();
      } else {
        const payload = {
          name: boxName,
          location_type: 'box',
          parent_id: parentId,
        };
        if (boxPhoto) payload.container_photo = boxPhoto;
        const createdBox = await apiPost('/api/v1/locations', payload, 'Could not create box.');
        if (createdBox?.id) expandSubBox(createdBox.id);
        closeModal('group-into-box-modal', true);
        showToast(`Added "${createdBox.name}"!`);
        await loadAllData();
      }
    } catch (err) {
      showToast(err.message || 'Could not save box.', 'error');
    }
  });
}

export async function startBoxPhoneScanFromModal() {
  const parentId = groupBoxModalState.parentId;
  if (!parentId) return;
  const typedName = (document.getElementById('group-box-name-input')?.value || '').trim();
  closeModal('group-into-box-modal', true);
  await openRapidEntryModal(parentId, { saveMode: 'box', initialBoxName: typedName });
  startRapidPhoneCapture();
}

export async function startBoxUploadScanFromModal() {
  const parentId = groupBoxModalState.parentId;
  if (!parentId) return;
  const typedName = (document.getElementById('group-box-name-input')?.value || '').trim();
  closeModal('group-into-box-modal', true);
  const opened = openRapidEntryModal(parentId, { saveMode: 'box', initialBoxName: typedName });
  // Open the file picker synchronously so the browser still honors the user gesture.
  triggerRapidPhotoAndScan();
  await opened;
}


