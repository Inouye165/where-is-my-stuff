/**
 * Item Detail View, Attachments, Saved Photos PDF Builder & Parts List Editor
 */
import { apiDelete, apiGet, apiPatch, apiPost, apiUpload } from './api.js';
import {
  closeModal,
  confirmAction,
  dataArgsAttr,
  escapeHtml,
  forceCloseModal,
  formatDate,
  pluralize,
  registerModalForceCloseHook,
  sanitizePhotoUrl,
  showToast,
  withSubmitLock
} from './dom.js';
import { openDocumentStudioModal } from './document-studio.js';
import { renderContainerGridHtml } from './grid-designer.js';
import { lucideIcon } from './icons.js';
import { renderLimitedItemView, shouldUseLimitedItemView } from './mobile-views.js';
import { openAddItemModal } from './item-storage-modals.js';
import { openQuickPhotoModal } from './utility-modals.js';
import { openItemPhoneCaptureModal } from './phone-capture.js';
import { compressImageFile, uploadPhotoAndGetPath } from './photo-compress.js';
import { handleGlobalBack, navToStorageUnit, renderCurrentWorkspace } from './router.js';
import { getLocationHierarchy, getRoomEmoji, loadAllData, removeItemFromState, state, upsertItemInState } from './state.js';
import {
  buildLocationBreadcrumbs,
  formatBytes,
  invokeRegisteredAction,
  itemQtySyncState,
  MENU_DIVIDER,
  menuItem,
  parseItemDescriptionAndParts,
  parsePartBulletLine,
  renderCabinetHighlightVisual,
  renderHeaderMoreMenu,
  renderItemNotesSection,
  renderStickyContextBar
} from './views-shared.js';

let itemRenameEditId = null;
let itemPartsEditorState = null;

export function runItemPhotosMoreAction(itemId, actionName, actionArgs, event, el) {
  toggleItemPhotosMoreMenu(itemId, event);
  return invokeRegisteredAction(actionName, actionArgs, event, el);
}


function formatItemStatusLabel(status) {
  if (!status) return 'Stored';
  return String(status)
    .replace(/_/g, ' ')
    .replace(/\b\w/g, c => c.toUpperCase());
}


export function openItemSavedPhotosInDocumentStudio(itemId) {
  const safeId = Number(itemId);
  const item = state.items.find(i => Number(i.id) === safeId);
  const loc = item && item.location_id ? state.locationMap.get(item.location_id) : null;
  const saved = collectItemSavedPhotos(item, loc).map(p => p.url);
  void openDocumentStudioModal(safeId, { initialPhotoUrls: saved });
}

export function triggerItemAttachmentUpload(itemId) {
  const input = document.getElementById(`item-attachment-input-${itemId}`);
  if (input) input.click();
}

export async function handleItemAttachmentUpload(itemId, e) {
  const files = Array.from(e.target?.files || []).filter(Boolean);
  if (!files.length) return;
  try {
    for (const file of files) {
      const fd = new FormData();
      fd.append('file', file);
      await apiUpload(`/api/v1/items/${itemId}/attachments`, fd, 'Attachment upload failed.');
    }
    showToast(`Added ${pluralize(files.length, 'file')}!`);
    await loadAllData();
  } catch (err) {
    showToast(err.message || 'Could not upload file.', 'error');
  } finally {
    if (e.target) e.target.value = '';
  }
}

export async function deleteItemAttachment(itemId, attachmentId) {
  if (!(await confirmAction('Delete this file or photo permanently?', { title: 'Delete file?', confirmText: 'Delete' }))) {
    return;
  }
  try {
    await apiDelete(`/api/v1/items/${itemId}/attachments/${attachmentId}`, 'Could not delete file.');
    showToast('File removed.');
    await loadAllData();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

let itemAttachmentsLoadSeq = 0;
const itemImageAttachmentsByItem = new Map();
let itemViewPasteBound = false;

function extractImageFileFromClipboardData(clipboardData) {
  if (!clipboardData) return null;
  const items = clipboardData.items ? Array.from(clipboardData.items) : [];
  for (const item of items) {
    if (item.kind === 'file' && item.type && item.type.startsWith('image/')) {
      const blob = item.getAsFile();
      if (blob) {
        const ext = (blob.type.split('/')[1] || 'png').replace(/[^a-z0-9]/gi, '') || 'png';
        return blob.name ? blob : new File([blob], `pasted-screenshot.${ext}`, { type: blob.type || 'image/png' });
      }
    }
  }
  const files = clipboardData.files ? Array.from(clipboardData.files) : [];
  for (const file of files) {
    if (file && (!file.type || file.type.startsWith('image/'))) return file;
  }
  return null;
}

async function readClipboardImageFile() {
  if (!navigator.clipboard || typeof navigator.clipboard.read !== 'function') {
    return null;
  }
  try {
    const clipboardItems = await navigator.clipboard.read();
    for (const clipItem of clipboardItems) {
      const imgType = (clipItem.types || []).find(t => t.startsWith('image/'));
      if (imgType) {
        const blob = await clipItem.getType(imgType);
        if (blob) {
          const ext = (imgType.split('/')[1] || 'png').replace(/[^a-z0-9]/gi, '') || 'png';
          return new File([blob], `pasted-screenshot.${ext}`, { type: imgType });
        }
      }
    }
  } catch {
    return null;
  }
  return null;
}

async function uploadAndAttachItemImage(itemId, file, { setAsMain = false, title = null } = {}) {
  const safeId = Number(itemId);
  if (!safeId || !file) return false;
  const uploadedPath = await uploadPhotoAndGetPath(file);
  await apiPost(
    `/api/v1/items/${safeId}/attachments/from-photo`,
    {
      photo_path: uploadedPath,
      title: title || null,
      set_as_main: Boolean(setAsMain),
    },
    'Could not save item photo.'
  );
  showToast(setAsMain ? 'Pasted screenshot as main item photo!' : 'Photo added to item!');
  await loadAllData();
  return true;
}

function bindItemViewGlobalPaste() {
  if (itemViewPasteBound || typeof document === 'undefined') return;
  itemViewPasteBound = true;
  document.addEventListener('paste', async (e) => {
    if (state.currentView !== 'item' || !state.currentLocationId) return;
    if (document.querySelector('.modal-scrim.open')) return;
    const active = document.activeElement;
    if (active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.isContentEditable)) {
      return;
    }
    const imgFile = extractImageFileFromClipboardData(e.clipboardData);
    if (!imgFile) return;
    e.preventDefault();
    const safeId = Number(state.currentLocationId);
    const item = state.items.find(i => Number(i.id) === safeId);
    if (!item) return;
    const setAsMain = !item.item_photo;
    try {
      await uploadAndAttachItemImage(safeId, imgFile, { setAsMain, title: 'Pasted screenshot' });
    } catch (err) {
      showToast(err.message || 'Could not paste image.', 'error');
    }
  });
}

export async function pasteItemMainPhoto(itemId) {
  const safeId = Number(itemId);
  if (!safeId) return;
  const imgFile = await readClipboardImageFile();
  if (imgFile) {
    try {
      await uploadAndAttachItemImage(safeId, imgFile, { setAsMain: true, title: 'Pasted screenshot' });
      return;
    } catch (err) {
      showToast(err.message || 'Could not paste screenshot.', 'error');
      return;
    }
  }
  openQuickPhotoModal({ kind: 'item', id: safeId, title: 'Paste or choose main photo' });
  showToast('Press Ctrl+V to paste your screenshot.');
}

export async function pasteItemExtraPhoto(itemId) {
  const safeId = Number(itemId);
  if (!safeId) return;
  const imgFile = await readClipboardImageFile();
  if (imgFile) {
    try {
      await uploadAndAttachItemImage(safeId, imgFile, { setAsMain: false, title: 'Pasted photo' });
      return;
    } catch (err) {
      showToast(err.message || 'Could not paste photo.', 'error');
      return;
    }
  }
  openQuickPhotoModal({ kind: 'item-extra', id: safeId, title: 'Paste or choose additional photo' });
  showToast('Press Ctrl+V to paste your image.');
}

export function triggerItemExtraPhotoUpload(itemId) {
  const input = document.getElementById(`item-extra-photo-input-${Number(itemId)}`);
  if (input) input.click();
}

export async function handleItemExtraPhotoUpload(itemId, e) {
  const safeId = Number(itemId);
  const files = Array.from(e?.target?.files || []).filter(Boolean);
  if (e?.target) e.target.value = '';
  if (!safeId || !files.length) return;
  try {
    for (const file of files) {
      const compressed = await compressImageFile(file);
      const fd = new FormData();
      fd.append('file', compressed);
      await apiUpload(`/api/v1/items/${safeId}/attachments`, fd, 'Photo upload failed.');
    }
    showToast(`Added ${pluralize(files.length, 'photo')}!`);
    await loadAllData();
  } catch (err) {
    showToast(err.message || 'Could not upload photo.', 'error');
  }
}

export function openItemPhoneCapture(itemId) {
  const safeId = Number(itemId);
  const item = state.items.find(i => Number(i.id) === safeId);
  if (!safeId || !item) return;
  openItemPhoneCaptureModal({
    itemId: safeId,
    itemName: item.name || 'Item',
    onDone: async ({ photos }) => {
      if (!photos || !photos.length) return;
      try {
        for (const p of photos) {
          if (!p || !p.original_path) continue;
          await apiPost(
            `/api/v1/items/${safeId}/attachments/from-photo`,
            {
              photo_path: p.original_path,
              thumbnail_path: p.thumbnail_path || null,
              set_as_main: false,
            },
            'Could not save phone photo.'
          );
        }
        showToast(`Added ${pluralize(photos.length, 'phone photo')}!`);
        await loadAllData();
      } catch (err) {
        showToast(err.message || 'Could not attach phone photos.', 'error');
      }
    },
  });
}

function syncItemAttachmentsVisibility(itemId, count) {
  const card = document.getElementById(`item-attachments-card-${itemId}`);
  const chip = document.getElementById(`item-attach-chip-${itemId}`);
  if (card) card.hidden = count === 0;
  if (chip) chip.hidden = count > 0;
}
const itemPdfSelectModeByItem = new Map();
const itemPdfSelectionByItem = new Map();
const itemPdfTitleDraftByItem = new Map();
const itemPdfRemoveSourceByItem = new Map();

function collectItemSavedPhotos(item, loc) {
  const seen = new Set();
  const list = [];
  const pushPhoto = (rawUrl, rawThumb, label, attachmentId = null) => {
    const url = sanitizePhotoUrl(rawUrl || '');
    if (!url || seen.has(url)) return;
    seen.add(url);
    list.push({
      url,
      thumb: sanitizePhotoUrl(rawThumb || '') || url,
      label: label || (item ? item.name : 'Saved photo'),
      attachmentId: attachmentId || null,
    });
  };
  const itemId = item ? Number(item.id) : 0;
  const imgAtts = itemId ? (itemImageAttachmentsByItem.get(itemId) || []) : [];
  for (const att of imgAtts) {
    pushPhoto(att.file_path, att.thumbnail_path, att.title || att.filename, Number(att.id) || null);
  }
  if (item && item.item_photo) {
    pushPhoto(item.item_photo, null, item.name);
  }
  if (loc && Array.isArray(loc.photos)) {
    for (const p of loc.photos) {
      pushPhoto(p.photo_path, p.thumbnail_path, p.caption || loc.name);
    }
  }
  if (loc && loc.container_photo) {
    pushPhoto(loc.container_photo, null, loc.name);
  }
  return list;
}

export function toggleItemPhotosMoreMenu(itemId, e = null) {
  if (e) e.stopPropagation();
  const safeId = Number(itemId);
  const menu = document.getElementById(`item-photos-more-menu-${safeId}`);
  const btn = document.getElementById(`item-photos-more-btn-${safeId}`);
  if (!menu) return;
  const willOpen = Boolean(menu.hidden);
  document.querySelectorAll('.drawer-row-menu').forEach(m => { m.hidden = true; });
  menu.hidden = !willOpen;
  if (btn) btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
}

export function toggleItemPdfSelectMode(itemId, active = true) {
  const safeId = Number(itemId);
  if (!safeId) return;
  const isActivating = Boolean(active);
  itemPdfSelectModeByItem.set(safeId, isActivating);
  if (!isActivating) {
    itemPdfSelectionByItem.set(safeId, []);
  }
  if (!refreshItemSavedPhotosSection(safeId)) {
    renderItemView(safeId, { skipFetch: true });
  }
}

export function updateItemPdfDraftTitle(itemId, value) {
  itemPdfTitleDraftByItem.set(Number(itemId), String(value || ''));
}

export function toggleItemPdfRemoveSource(itemId, checked) {
  itemPdfRemoveSourceByItem.set(Number(itemId), Boolean(checked));
}

export function toggleItemPdfPhotoSelection(itemId, photoUrl, checked = null) {
  const safeId = Number(itemId);
  const safeUrl = sanitizePhotoUrl(photoUrl || '');
  if (!safeId || !safeUrl) return;
  itemPdfSelectModeByItem.set(safeId, true);
  const current = [...(itemPdfSelectionByItem.get(safeId) || [])];
  const idx = current.indexOf(safeUrl);
  const shouldInclude = checked === null ? idx === -1 : Boolean(checked);
  if (shouldInclude && idx === -1) {
    current.push(safeUrl);
  } else if (!shouldInclude && idx !== -1) {
    current.splice(idx, 1);
  }
  itemPdfSelectionByItem.set(safeId, current);
  if (!refreshItemSavedPhotosSection(safeId)) {
    renderItemView(safeId, { skipFetch: true });
  }
}

export function selectAllItemPdfPhotos(itemId, selectAll = true) {
  const safeId = Number(itemId);
  const item = state.items.find(i => Number(i.id) === safeId);
  const loc = item && item.location_id ? state.locationMap.get(item.location_id) : null;
  itemPdfSelectModeByItem.set(safeId, true);
  if (!selectAll) {
    itemPdfSelectionByItem.set(safeId, []);
  } else {
    const all = collectItemSavedPhotos(item, loc).map(p => p.url);
    itemPdfSelectionByItem.set(safeId, all);
  }
  if (!refreshItemSavedPhotosSection(safeId)) {
    renderItemView(safeId, { skipFetch: true });
  }
}

export async function setItemMainPhotoFromSaved(itemId, photoUrl, e = null) {
  if (e) e.stopPropagation();
  const safeId = Number(itemId);
  const safeUrl = sanitizePhotoUrl(photoUrl || '');
  if (!safeId || !safeUrl) return;
  try {
    const updated = await apiPatch(`/api/v1/items/${safeId}`, { item_photo: safeUrl }, 'Could not update item photo.');
    showToast('Updated item photo!');
    if (updated && updated.id != null) {
      upsertItemInState(updated, { isNew: false });
      renderItemView(safeId, { skipFetch: true });
    } else {
      await loadAllData();
    }
  } catch (err) {
    showToast(err.message || 'Could not update item photo.', 'error');
  }
}

export async function convertSelectedItemPhotosToPdf(itemId) {
  const safeId = Number(itemId);
  const selected = [...(itemPdfSelectionByItem.get(safeId) || [])].filter(Boolean);
  if (!selected.length) {
    showToast('Select one or more photos first to create a PDF.', 'error');
    return;
  }
  const titleEl = document.getElementById(`item-pdf-title-${safeId}`);
  const removeEl = document.getElementById(`item-pdf-remove-src-${safeId}`);
  const rawTitle = (titleEl ? titleEl.value : (itemPdfTitleDraftByItem.get(safeId) || '')).trim();
  const removeSource = removeEl ? Boolean(removeEl.checked) : Boolean(itemPdfRemoveSourceByItem.get(safeId));

  return withSubmitLock(`item-convert-pdf-btn-${safeId}`, 'Creating PDF...', async () => {
    try {
      const created = await apiPost(
        `/api/v1/items/${safeId}/attachments/from-photos-pdf`,
        {
          photo_paths: selected,
          title: rawTitle || null,
          max_dimension: 1400,
          remove_source_photos: removeSource,
        },
        'Could not create PDF from selected photos.'
      );
      itemPdfSelectionByItem.set(safeId, []);
      itemPdfSelectModeByItem.set(safeId, false);
      itemPdfTitleDraftByItem.delete(safeId);
      showToast(`Created "${created.title || created.filename}" (${pluralize(selected.length, 'page')})!`);
      await loadAllData();
      if (typeof state.onWorkspaceRefresh !== 'function') {
        if (!refreshItemSavedPhotosSection(safeId)) {
          renderItemView(safeId, { skipFetch: true });
        }
      }
    } catch (err) {
      showToast(err.message || 'Could not create PDF.', 'error');
    }
  });
}

let attachmentViewerState = {
  itemId: null,
  attachmentId: null,
  url: '',
  attachmentType: 'pdf',
  pendingRotationDeg: 0,
};

function syncAttachmentViewerRotationUI() {
  const modal = document.getElementById('attachment-viewer-modal');
  const saveBtn = document.getElementById('attachment-viewer-save-btn');
  const frame = document.getElementById('attachment-viewer-frame');
  const img = document.getElementById('attachment-viewer-img');
  const { itemId, attachmentId, url, attachmentType, pendingRotationDeg } = attachmentViewerState;
  const deg = pendingRotationDeg % 360;
  const isDirty = deg !== 0;

  if (modal) modal.dataset.dirty = isDirty ? 'true' : 'false';
  if (saveBtn) {
    saveBtn.disabled = !isDirty;
    saveBtn.textContent = isDirty ? `Save (${deg}°)` : 'Save';
  }

  const lowerUrl = (url || '').toLowerCase();
  const isPdf = attachmentType === 'pdf' || lowerUrl.endsWith('.pdf');
  if (isPdf) {
    if (frame) {
      frame.style.transform = '';
      if (itemId && attachmentId) {
        const previewSrc = deg === 0
          ? `${url}?t=${Date.now()}#toolbar=0&navpanes=0&view=Fit`
          : `/api/v1/items/${itemId}/attachments/${attachmentId}/preview?rotation_deg=${deg}&t=${Date.now()}#toolbar=0&navpanes=0&view=Fit`;
        frame.src = previewSrc;
      }
    }
  } else if (img) {
    img.style.transform = deg ? `rotate(${deg}deg)` : '';
    img.style.transformOrigin = 'center center';
  }
}

function resetAttachmentViewerDOM() {
  attachmentViewerState = {
    itemId: null,
    attachmentId: null,
    url: '',
    attachmentType: 'pdf',
    pendingRotationDeg: 0,
  };
  const modal = document.getElementById('attachment-viewer-modal');
  if (modal) {
    modal.dataset.dirty = 'false';
    delete modal.dataset.closeAfterSave;
  }
  const frame = document.getElementById('attachment-viewer-frame');
  if (frame) {
    frame.src = 'about:blank';
    frame.style.transform = '';
  }
  const img = document.getElementById('attachment-viewer-img');
  if (img) {
    img.src = '';
    img.style.transform = '';
    if (typeof img.removeAttribute === 'function') img.removeAttribute('src');
  }
  const saveBtn = document.getElementById('attachment-viewer-save-btn');
  if (saveBtn) {
    saveBtn.disabled = true;
    saveBtn.textContent = 'Save';
  }
  const card = document.getElementById('attachment-viewer-card');
  if (card) card.classList.remove('is-fullscreen');
  if (modal) modal.classList.remove('is-fullscreen');
  const expandBtn = document.getElementById('attachment-viewer-expand-btn');
  if (expandBtn) expandBtn.textContent = 'Full screen';
}

registerModalForceCloseHook('attachment-viewer-modal', resetAttachmentViewerDOM);

export function openAttachmentViewer(
  url,
  title = 'Document',
  attachmentType = 'pdf',
  filename = '',
  sizeStr = '',
  itemId = null,
  attachmentId = null
) {
  const safeUrl = sanitizePhotoUrl(url || '');
  if (!safeUrl) return;

  attachmentViewerState = {
    itemId: itemId ? Number(itemId) : null,
    attachmentId: attachmentId ? Number(attachmentId) : null,
    url: safeUrl,
    attachmentType: attachmentType || 'pdf',
    pendingRotationDeg: 0,
  };

  const modal = document.getElementById('attachment-viewer-modal');
  const card = document.getElementById('attachment-viewer-card');
  const badgeEl = document.getElementById('attachment-viewer-badge');
  const titleEl = document.getElementById('attachment-viewer-title');
  const metaEl = document.getElementById('attachment-viewer-meta');
  const frameEl = document.getElementById('attachment-viewer-frame');
  const imgWrapEl = document.getElementById('attachment-viewer-img-wrap');
  const imgEl = document.getElementById('attachment-viewer-img');
  const expandBtn = document.getElementById('attachment-viewer-expand-btn');
  const rotCcwBtn = document.getElementById('attachment-viewer-rot-ccw-btn');
  const rotCwBtn = document.getElementById('attachment-viewer-rot-cw-btn');
  const newTabEl = document.getElementById('attachment-viewer-newtab');
  const downloadEl = document.getElementById('attachment-viewer-download');

  if (card) card.classList.remove('is-fullscreen');
  if (modal) modal.classList.remove('is-fullscreen');
  if (expandBtn) expandBtn.textContent = 'Full screen';
  if (badgeEl) badgeEl.textContent = String(attachmentType || 'doc').toUpperCase();
  if (titleEl) titleEl.textContent = title || filename || 'Document';
  if (metaEl) {
    const parts = [filename, sizeStr].filter(Boolean);
    metaEl.textContent = parts.join(' · ');
  }
  if (newTabEl) newTabEl.href = safeUrl;
  if (downloadEl) {
    downloadEl.href = safeUrl;
    downloadEl.download = filename || '';
  }

  const lowerUrl = safeUrl.toLowerCase();
  const isImagePreview = attachmentType === 'image' || /\.(jpg|jpeg|png|webp|gif|bmp|svg)$/.test(lowerUrl);
  const canRotate = Boolean(
    attachmentViewerState.itemId
    && attachmentViewerState.attachmentId
    && (attachmentType === 'pdf' || lowerUrl.endsWith('.pdf') || (attachmentType === 'image' && !lowerUrl.endsWith('.svg')))
  );
  if (rotCcwBtn) rotCcwBtn.style.display = canRotate ? 'inline-flex' : 'none';
  if (rotCwBtn) rotCwBtn.style.display = canRotate ? 'inline-flex' : 'none';

  if (isImagePreview) {
    if (frameEl) {
      frameEl.src = 'about:blank';
      frameEl.style.display = 'none';
    }
    if (imgWrapEl) imgWrapEl.style.display = 'flex';
    if (imgEl) imgEl.src = safeUrl;
  } else {
    if (imgWrapEl) imgWrapEl.style.display = 'none';
    if (imgEl) {
      imgEl.src = '';
      if (typeof imgEl.removeAttribute === 'function') imgEl.removeAttribute('src');
    }
    if (frameEl) {
      frameEl.style.display = 'block';
      frameEl.style.transform = '';
      const isPdf = attachmentType === 'pdf' || lowerUrl.endsWith('.pdf');
      frameEl.src = isPdf ? `${safeUrl}#toolbar=0&navpanes=0&view=Fit` : safeUrl;
    }
  }

  const saveBtn = document.getElementById('attachment-viewer-save-btn');
  if (saveBtn) {
    saveBtn.disabled = true;
    saveBtn.textContent = 'Save';
  }
  if (modal) {
    modal.dataset.dirty = 'false';
    delete modal.dataset.closeAfterSave;
    modal.classList.add('open');
  }
}

export function rotateAttachmentViewer(deltaDeg) {
  attachmentViewerState.pendingRotationDeg = (attachmentViewerState.pendingRotationDeg + Number(deltaDeg || 0) + 360) % 360;
  syncAttachmentViewerRotationUI();
}

export function discardAttachmentViewerRotation() {
  attachmentViewerState.pendingRotationDeg = 0;
  syncAttachmentViewerRotationUI();
  showToast('Rotation discarded.');
}

export async function saveAttachmentViewerRotation() {
  const { itemId, attachmentId, url, attachmentType, pendingRotationDeg } = attachmentViewerState;
  const deg = pendingRotationDeg % 360;
  if (!itemId || !attachmentId || deg === 0) return;

  return withSubmitLock('attachment-viewer-save-btn', 'Saving...', async () => {
    try {
      const updated = await apiPost(
        `/api/v1/items/${itemId}/attachments/${attachmentId}/rotate`,
        { rotation_deg: deg },
        'Could not save rotated file.'
      );
      const nextUrl = sanitizePhotoUrl(updated?.file_path || url) || url;
      attachmentViewerState.url = nextUrl;
      attachmentViewerState.pendingRotationDeg = 0;
      syncAttachmentViewerRotationUI();

      const newTabEl = document.getElementById('attachment-viewer-newtab');
      const downloadEl = document.getElementById('attachment-viewer-download');
      if (newTabEl) newTabEl.href = nextUrl;
      if (downloadEl) downloadEl.href = nextUrl;

      const modal = document.getElementById('attachment-viewer-modal');
      const shouldClose = modal && modal.dataset?.closeAfterSave === 'true';
      if (modal) delete modal.dataset.closeAfterSave;

      showToast('Saved rotation permanently!');
      await loadAllData();

      if (shouldClose) {
        forceCloseModal('attachment-viewer-modal');
        return;
      }

      const bustUrl = `${nextUrl}?t=${Date.now()}`;
      const frameEl = document.getElementById('attachment-viewer-frame');
      const imgEl = document.getElementById('attachment-viewer-img');
      if (attachmentType === 'image' && imgEl) {
        imgEl.src = bustUrl;
      } else if (frameEl) {
        const isPdf = attachmentType === 'pdf' || nextUrl.toLowerCase().endsWith('.pdf');
        frameEl.src = isPdf ? `${bustUrl}#toolbar=0&navpanes=0&view=Fit` : bustUrl;
      }
    } catch (err) {
      showToast(err.message || 'Could not save rotation.', 'error');
    }
  });
}

export function toggleAttachmentViewerFullscreen() {
  const modal = document.getElementById('attachment-viewer-modal');
  const card = document.getElementById('attachment-viewer-card');
  const expandBtn = document.getElementById('attachment-viewer-expand-btn');
  if (!card) return;
  const isFull = card.classList.toggle('is-fullscreen');
  if (modal) modal.classList.toggle('is-fullscreen', isFull);
  if (expandBtn) {
    expandBtn.textContent = isFull ? 'Windowed' : 'Full screen';
  }
}

export function closeAttachmentViewerModal() {
  closeModal('attachment-viewer-modal');
}

async function loadItemAttachmentsIntoView(itemId) {
  const container = document.getElementById(`item-attachments-list-${itemId}`);
  if (!container) return;
  const reqSeq = ++itemAttachmentsLoadSeq;
  try {
    const attachments = await apiGet(`/api/v1/items/${itemId}/attachments`);
    if (reqSeq !== itemAttachmentsLoadSeq) return;
    const target = document.getElementById(`item-attachments-list-${itemId}`);
    if (!target) return;
    const allAtts = Array.isArray(attachments) ? attachments : [];
    const imageAtts = allAtts.filter(a => a && a.attachment_type === 'image');
    const docAtts = allAtts.filter(a => a && a.attachment_type !== 'image');

    itemImageAttachmentsByItem.set(Number(itemId), imageAtts);
    refreshItemSavedPhotosGallery(Number(itemId));

    const count = docAtts.length;
    syncItemAttachmentsVisibility(itemId, count);
    if (count === 0) {
      target.innerHTML = `<p class="drawer-empty-hint" style="margin: 0.25rem 0 0;">No manuals, receipts, or files attached yet.</p>`;
      return;
    }
    target.innerHTML = docAtts.map(att => {
      const safeUrl = sanitizePhotoUrl(att.file_path || '');
      const safeThumb = sanitizePhotoUrl(att.thumbnail_path || '');
      const isImg = att.attachment_type === 'image' && safeUrl;
      const badge = String(att.attachment_type || 'doc').toUpperCase();
      const sizeStr = formatBytes(att.size_bytes);
      const displayTitle = att.title || att.filename || 'Document';
      const lowerPath = safeUrl.toLowerCase();
      const canPreviewInApp = Boolean(
        safeUrl && (
          isImg
          || att.attachment_type === 'pdf'
          || /\.(pdf|svg|txt|md|csv|json)$/.test(lowerPath)
        )
      );
      const openViewerArgs = canPreviewInApp
        ? [safeUrl, displayTitle, att.attachment_type || 'pdf', att.filename || '', sizeStr || '', Number(itemId), Number(att.id)]
        : null;
      return `
        <div class="item-attachment-row">
          <div class="item-attachment-left" ${openViewerArgs ? `role="button" tabindex="0" style="cursor: pointer;" data-action="openAttachmentViewer" ${dataArgsAttr(openViewerArgs)} title="View inside app"` : ''}>
            ${isImg
          ? `<img class="item-attachment-thumb" src="${escapeHtml(safeThumb || safeUrl)}" alt="${escapeHtml(att.filename)}" loading="lazy">`
          : `<span class="item-attachment-badge">${escapeHtml(badge)}</span>`
        }
            <div style="min-width: 0;">
              <div class="item-attachment-name">${escapeHtml(displayTitle)}</div>
              <div class="item-attachment-meta">${escapeHtml(att.filename)}${sizeStr ? ` · ${escapeHtml(sizeStr)}` : ''}</div>
            </div>
          </div>
          <div style="display: flex; gap: 0.35rem; flex-shrink: 0;">
            ${openViewerArgs
          ? `<button type="button" class="btn btn-secondary btn-xs" data-action="openAttachmentViewer" ${dataArgsAttr(openViewerArgs)}>View</button>`
          : (safeUrl ? `<a class="btn btn-secondary btn-xs" href="${escapeHtml(safeUrl)}" download="${escapeHtml(att.filename || 'file')}">Download</a>` : '')
        }
            ${(isImg || att.attachment_type === 'pdf')
          ? `<button type="button" class="btn btn-secondary btn-xs" data-action="createTypesetPdfFromAttachment" ${dataArgsAttr([Number(itemId), Number(att.id)])} title="Create a second crisp font-reconstructed PDF">Typeset PDF</button>`
          : ''
        }
            <button type="button" class="btn btn-secondary btn-xs danger-text" data-action="deleteItemAttachment" ${dataArgsAttr([Number(itemId), Number(att.id)])}>Delete</button>
          </div>
        </div>
      `;
    }).join('');
  } catch {
    if (reqSeq !== itemAttachmentsLoadSeq) return;
    const target = document.getElementById(`item-attachments-list-${itemId}`);
    if (target) target.innerHTML = `<p class="drawer-empty-hint" style="margin: 0.25rem 0 0;">Could not load attachments.</p>`;
  }
}

function renderItemSavedPhotoTilesHtml(item, savedPhotos, selectedPdfPaths, isPdfSelectMode) {
  const safeItemId = Number(item.id);
  const itemPhoto = sanitizePhotoUrl(item.item_photo || '');
  if (!savedPhotos.length) {
    return `<p class="drawer-empty-hint" style="margin: 0.2rem 0 0; grid-column: 1 / -1;">No extra photos yet. Add photos from your phone, pick files, or paste (Ctrl+V).</p>`;
  }
  return savedPhotos.map((p, idx) => {
    const pageOrder = selectedPdfPaths.indexOf(p.url);
    const isSelected = pageOrder !== -1;
    const isMain = Boolean(itemPhoto && p.url === itemPhoto);
    if (isPdfSelectMode) {
      return `
        <button
          type="button"
          class="item-saved-photo-tile is-selectable ${isSelected ? 'is-selected' : ''}"
          data-action="toggleItemPdfPhotoSelection"
          ${dataArgsAttr([safeItemId, p.url, !isSelected])}
          aria-pressed="${isSelected ? 'true' : 'false'}"
          title="${isSelected ? `Page ${pageOrder + 1} (click to deselect)` : 'Click to add page to PDF'}"
        >
          <img src="${escapeHtml(p.thumb || p.url)}" alt="Photo ${idx + 1}" loading="lazy">
          <span class="item-pdf-page-badge ${isSelected ? 'is-checked' : ''}" aria-hidden="true">
            ${isSelected ? (pageOrder + 1) : ''}
          </span>
          ${isMain ? `<span class="item-saved-photo-corner-pill">Main</span>` : ''}
        </button>
      `;
    }
    return `
      <div class="item-saved-photo-tile ${isMain ? 'is-main' : ''}">
        <button
          type="button"
          class="img-lightbox-btn"
          aria-label="View full-size photo ${idx + 1} of ${savedPhotos.length} for ${escapeHtml(item.name)}"
          data-action="openLightbox"
          ${dataArgsAttr([p.url, `${item.name} (${idx + 1}/${savedPhotos.length})`])}
        >
          <img
            src="${escapeHtml(p.thumb || p.url)}"
            alt="Photo ${idx + 1}"
            loading="lazy"
          >
        </button>
        ${isMain ? `<span class="item-saved-photo-corner-pill">Main</span>` : ''}
        <div class="item-saved-photo-hover-bar">
          ${!isMain ? `
            <button
              type="button"
              class="item-saved-photo-hover-btn"
              data-action="setItemMainPhotoFromSaved"
              ${dataArgsAttr([safeItemId, p.url, { $ref: 'event' }])}
              title="Set as main item photo"
            >Set main</button>
          ` : `<span class="item-saved-photo-hover-label">Main photo</span>`}
          <button
            type="button"
            class="item-saved-photo-hover-btn"
            data-action="editExistingPhoto"
            ${dataArgsAttr([{ kind: 'item', id: safeItemId, photoUrl: p.url, title: 'Crop as item photo' }])}
            data-stop-propagation
            title="Crop photo"
          >${lucideIcon('scissors', '', 11)} Crop</button>
          ${p.attachmentId ? `
            <button
              type="button"
              class="item-saved-photo-hover-btn danger-text"
              data-action="deleteItemAttachment"
              ${dataArgsAttr([safeItemId, Number(p.attachmentId)])}
              data-stop-propagation
              title="Remove photo"
              aria-label="Remove photo"
            >✕</button>
          ` : ''}
        </div>
      </div>
    `;
  }).join('');
}

function refreshItemSavedPhotosGallery(itemId) {
  const safeId = Number(itemId);
  const grid = document.getElementById(`item-saved-photos-grid-${safeId}`);
  const countEl = document.getElementById(`item-photos-count-${safeId}`);
  if (!grid) return;
  const item = state.items.find(i => Number(i.id) === safeId);
  if (!item) return;
  const loc = item.location_id ? state.locationMap.get(item.location_id) : null;
  const savedPhotos = collectItemSavedPhotos(item, loc);
  const savedUrlSet = new Set(savedPhotos.map(p => p.url));
  const selectedPdfPaths = (itemPdfSelectionByItem.get(safeId) || []).filter(u => savedUrlSet.has(u));
  const isPdfSelectMode = Boolean(itemPdfSelectModeByItem.get(safeId));
  if (countEl) countEl.textContent = String(savedPhotos.length);
  grid.innerHTML = renderItemSavedPhotoTilesHtml(item, savedPhotos, selectedPdfPaths, isPdfSelectMode);
}

function renderItemSavedPhotosSectionInnerHtml(item, savedPhotos, selectedPdfPaths, isPdfSelectMode, pdfDraftTitle = '', pdfRemoveSource = false) {
  const safeItemId = Number(item.id);
  return `
          <input type="file" id="item-extra-photo-input-${safeItemId}" accept="image/*" multiple class="sr-only" tabindex="-1" aria-label="Upload additional item photos" data-change-action="handleItemExtraPhotoUpload" ${dataArgsAttr([safeItemId, { $ref: 'event' }], 'data-change-args')}>
          ${isPdfSelectMode ? `
            <div class="item-saved-photos-select-bar" role="toolbar" aria-label="Create PDF from photos">
              <div class="item-saved-photos-select-left">
                <span class="item-pdf-select-status">
                  ${selectedPdfPaths.length > 0
        ? `${selectedPdfPaths.length} ${selectedPdfPaths.length === 1 ? 'page' : 'pages'} selected`
        : 'Tap photos in page order'}
                </span>
              </div>
              <div class="item-saved-photos-toolbar">
                <input
                  type="text"
                  id="item-pdf-title-${safeItemId}"
                  class="item-pdf-title-input"
                  aria-label="PDF title (optional)"
                  value="${escapeHtml(pdfDraftTitle)}"
                  placeholder="PDF title (optional)"
                  data-input-action="updateItemPdfDraftTitle"
                  ${dataArgsAttr([safeItemId, { $ref: 'value' }], 'data-input-args')}
                >
                <label class="item-pdf-remove-label" title="Remove the original photos from this container after creating the PDF">
                  <input
                    type="checkbox"
                    id="item-pdf-remove-src-${safeItemId}"
                    ${pdfRemoveSource ? 'checked' : ''}
                    data-change-action="toggleItemPdfRemoveSource"
                    ${dataArgsAttr([safeItemId, { $ref: 'checked' }], 'data-change-args')}
                  >
                  <span>Remove original photos</span>
                </label>
                <button
                  type="button"
                  class="btn btn-secondary btn-xs"
                  data-action="selectAllItemPdfPhotos"
                  ${dataArgsAttr([safeItemId, selectedPdfPaths.length < savedPhotos.length])}
                >${selectedPdfPaths.length < savedPhotos.length ? 'Select all' : 'Deselect all'}</button>
                <button
                  type="button"
                  class="btn btn-primary btn-xs"
                  id="item-convert-pdf-btn-${safeItemId}"
                  data-action="convertSelectedItemPhotosToPdf"
                  ${dataArgsAttr([safeItemId])}
                  ${selectedPdfPaths.length === 0 ? 'disabled' : ''}
                >${lucideIcon('fileText', '', 13)} Create PDF${selectedPdfPaths.length > 0 ? ` (${selectedPdfPaths.length})` : ''}</button>
                <button
                  type="button"
                  class="btn btn-secondary btn-xs"
                  data-action="toggleItemPdfSelectMode"
                  ${dataArgsAttr([safeItemId, false])}
                >Cancel</button>
              </div>
            </div>
          ` : `
            <div class="item-saved-photos-header">
              <div class="item-saved-photos-heading">
                <span class="detail-section-title" style="margin-bottom: 0;">Photos</span>
                <span class="drawer-carousel-count" id="item-photos-count-${safeItemId}">${savedPhotos.length}</span>
              </div>
              <div style="display: flex; align-items: center; gap: 0.35rem; flex-wrap: wrap;">
                <button
                  type="button"
                  class="btn btn-secondary btn-xs"
                  data-action="openItemPhoneCapture"
                  ${dataArgsAttr([safeItemId])}
                  title="Add photos from your phone camera"
                >${lucideIcon('smartphone', '', 13)} Phone</button>
                <button
                  type="button"
                  class="btn btn-secondary btn-xs"
                  data-action="triggerItemExtraPhotoUpload"
                  ${dataArgsAttr([safeItemId])}
                  title="Add photo file(s) from computer"
                >${lucideIcon('upload', '', 13)} File</button>
                <button
                  type="button"
                  class="btn btn-secondary btn-xs"
                  data-action="pasteItemExtraPhoto"
                  ${dataArgsAttr([safeItemId])}
                  title="Paste image from clipboard (Ctrl+V)"
                >${lucideIcon('clipboard', '', 13)} Paste</button>
                <div class="drawer-row-more-wrap">
                  <button
                    type="button"
                    id="item-photos-more-btn-${safeItemId}"
                    class="btn btn-secondary btn-xs unit-more-btn"
                    aria-haspopup="menu"
                    aria-expanded="false"
                    aria-label="Photo actions"
                    title="More photo actions"
                    data-action="toggleItemPhotosMoreMenu"
                    ${dataArgsAttr([safeItemId, { $ref: 'event' }])}
                  >${lucideIcon('moreHorizontal', '', 15)}</button>
                  <div id="item-photos-more-menu-${safeItemId}" class="unit-more-menu drawer-row-menu" role="menu" hidden>
                    <button
                      type="button"
                      class="unit-more-item"
                      role="menuitem"
                      data-action="runItemPhotosMoreAction"
                      ${dataArgsAttr([safeItemId, 'toggleItemPdfSelectMode', [safeItemId, true]])}
                    >${lucideIcon('fileText', '', 14)} Convert photos to PDF…</button>
                    <button
                      type="button"
                      class="unit-more-item"
                      role="menuitem"
                      data-action="runItemPhotosMoreAction"
                      ${dataArgsAttr([safeItemId, 'openItemSavedPhotosInDocumentStudio', [safeItemId]])}
                    >${lucideIcon('maximize', '', 14)} Enhance &amp; Scan as Document…</button>
                  </div>
                </div>
              </div>
            </div>
          `}
          <div class="item-saved-photos-grid" id="item-saved-photos-grid-${safeItemId}">
            ${renderItemSavedPhotoTilesHtml(item, savedPhotos, selectedPdfPaths, isPdfSelectMode)}
          </div>
  `;
}

function refreshItemSavedPhotosSection(itemId) {
  const safeId = Number(itemId);
  const section = document.getElementById(`item-saved-photos-section-${safeId}`);
  if (!section) return false;
  const item = state.items.find(i => Number(i.id) === safeId);
  if (!item) return false;
  const loc = item.location_id ? state.locationMap.get(item.location_id) : null;
  const savedPhotos = collectItemSavedPhotos(item, loc);
  const savedUrlSet = new Set(savedPhotos.map(p => p.url));
  const selectedPdfPaths = (itemPdfSelectionByItem.get(safeId) || []).filter(u => savedUrlSet.has(u));
  if (selectedPdfPaths.length !== (itemPdfSelectionByItem.get(safeId) || []).length) {
    itemPdfSelectionByItem.set(safeId, selectedPdfPaths);
  }
  const pdfDraftTitle = itemPdfTitleDraftByItem.get(safeId) || '';
  const pdfRemoveSource = Boolean(itemPdfRemoveSourceByItem.get(safeId));
  const isPdfSelectMode = Boolean(itemPdfSelectModeByItem.get(safeId));
  section.classList?.toggle?.('is-select-mode', isPdfSelectMode);
  section.innerHTML = renderItemSavedPhotosSectionInnerHtml(
    item,
    savedPhotos,
    selectedPdfPaths,
    isPdfSelectMode,
    pdfDraftTitle,
    pdfRemoveSource
  );
  return true;
}

function refreshItemPartsContainer(itemId) {
  const safeId = Number(itemId);
  const container = document.getElementById(`item-parts-container-${safeId}`);
  if (!container) return false;
  const item = state.items.find(i => Number(i.id) === safeId);
  if (!item) return false;
  const hasParts = parseItemDescriptionAndParts(item.description).parts.length > 0;
  const isEditingParts = Boolean(itemPartsEditorState && itemPartsEditorState.itemId === safeId);
  const partsSectionHtml = (hasParts || isEditingParts) ? renderItemPartsSection(item) : '';
  container.innerHTML = partsSectionHtml;
  const chipSlot = document.getElementById(`item-parts-chip-slot-${safeId}`);
  if (chipSlot) {
    chipSlot.innerHTML = partsSectionHtml
      ? ''
      : `<button type="button" class="item-add-chip" data-action="toggleItemPartsEditor" ${dataArgsAttr([safeId, true])}>${lucideIcon('plus', '', 13)} Add parts list</button>`;
  }
  return true;
}

export function renderItemView(itemId, options = {}) {
  bindItemViewGlobalPaste();
  if (shouldUseLimitedItemView(itemId)) {
    renderLimitedItemView(itemId);
    return;
  }
  const item = state.items.find(i => i.id === itemId);
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  workspace.classList.remove('is-home-canvas', 'is-unit-view');
  workspace.scrollTop = 0;

  if (!item) {
    workspace.innerHTML = `
      <div class="workspace-inner">
        <div class="empty-state">
          <h3 class="empty-state-title">Item not found</h3>
          <p class="empty-state-desc">This item may have been deleted or moved.</p>
          <div style="display: flex; gap: 0.6rem; justify-content: center;">
            <button type="button" class="btn btn-primary btn-sm" data-action="navToHome">Back to Spaces</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="switchAppTab" ${dataArgsAttr(['items'])}>All Items</button>
          </div>
        </div>
      </div>
    `;
    return;
  }

  const safeItemId = Number(item.id);
  const hier = getLocationHierarchy(item.location_id);
  const loc = item.location_id ? state.locationMap.get(item.location_id) : null;
  const safeLocId = loc ? Number(loc.id) : 0;

  const crumbs = buildLocationBreadcrumbs(hier, null);
  crumbs.push({ label: item.name });

  const itemPhoto = sanitizePhotoUrl(item.item_photo || '');
  const insidePhoto = sanitizePhotoUrl(
    (hier.unit && (hier.unit.container_photo || hier.unit.context_photo)) || ''
  );
  const spotPhoto = sanitizePhotoUrl(
    (loc && loc.context_photo) || (item.location_photos && item.location_photos.context_photo) || ''
  );
  const safeUnitId = hier.unit ? Number(hier.unit.id) : 0;
  const unitHref = hier.unit ? `#/unit/${safeUnitId}` : '';

  const hasQty = item.quantity !== null && item.quantity !== undefined;
  const tagList = item.tags
    ? String(item.tags).split(',').map(t => t.trim()).filter(Boolean)
    : [];
  const statusLabel = formatItemStatusLabel(item.status);
  const hasParts = parseItemDescriptionAndParts(item.description).parts.length > 0;
  const isEditingParts = Boolean(itemPartsEditorState && itemPartsEditorState.itemId === safeItemId);
  const partsSectionHtml = (hasParts || isEditingParts) ? renderItemPartsSection(item) : '';
  const notesHtml = renderItemNotesSection(item);
  const isRenamingItem = itemRenameEditId === safeItemId;
  const savedPhotos = collectItemSavedPhotos(item, loc);
  const savedUrlSet = new Set(savedPhotos.map(p => p.url));
  const selectedPdfPaths = (itemPdfSelectionByItem.get(safeItemId) || []).filter(u => savedUrlSet.has(u));
  if (selectedPdfPaths.length !== (itemPdfSelectionByItem.get(safeItemId) || []).length) {
    itemPdfSelectionByItem.set(safeItemId, selectedPdfPaths);
  }
  const pdfDraftTitle = itemPdfTitleDraftByItem.get(safeItemId) || '';
  const pdfRemoveSource = Boolean(itemPdfRemoveSourceByItem.get(safeItemId));
  const isPdfSelectMode = Boolean(itemPdfSelectModeByItem.get(safeItemId));

  workspace.innerHTML = `
    <div class="workspace-inner is-item-detail-page">
      ${renderStickyContextBar(
    crumbs,
    `
          ${(hier.unit || item.location_id) ? `
            <button
              type="button"
              class="btn btn-primary btn-sm"
              data-action="locateDrawerInUnit"
              ${dataArgsAttr([Number(hier.unit?.id || item.location_id || 0), Number(hier.drawer?.id || item.location_id || 0)])}
            >
              Show in container →
            </button>
          ` : ''}
          <button type="button" class="btn btn-secondary btn-sm" data-action="editItemFromView" ${dataArgsAttr([safeItemId])}>Edit</button>
          <button type="button" class="btn btn-verify btn-sm" id="item-view-verify-btn" data-action="verifyItemFromView" ${dataArgsAttr([safeItemId])}>✓ Seen today</button>
          ${renderHeaderMoreMenu('More item actions', [
      menuItem('package', 'Convert to Box', 'openConvertItemToBoxModal', [safeItemId]),
      loc ? menuItem('printer', 'Print QR label', 'openPrintQrModal', [safeLocId]) : '',
      MENU_DIVIDER,
      menuItem('x', 'Delete item', 'deleteItemFromView', [safeItemId], true),
    ])}
        `
  )}

      <div class="place-hero-card item-hero-card">
        <div class="place-hero-left">
          ${itemPhoto
      ? `<button type="button" class="place-hero-thumb-btn" aria-label="View full-size photo of ${escapeHtml(item.name)}" data-action="openLightbox" ${dataArgsAttr([itemPhoto, item.name])}><img class="place-hero-thumb" src="${escapeHtml(itemPhoto)}" alt="${escapeHtml(item.name)}"></button>`
      : `<button type="button" class="place-hero-emoji" aria-label="Add item photo" title="Add photo" data-action="openQuickPhotoModal" ${dataArgsAttr([{ kind: 'item', id: safeItemId, title: 'Add photo' }])}>${lucideIcon('package', '', 28)}</button>`
    }
          <div style="min-width: 0;">
            <div class="item-hero-eyebrow-row">
              <span class="item-card-category">${escapeHtml(item.category || 'Saved Item')}</span>
              <span class="item-status-badge status-${escapeHtml(item.status || 'stored')}">${escapeHtml(statusLabel)}</span>
            </div>
            ${isRenamingItem ? `
              <form class="mobile-limited-rename-form" style="margin-top: 0.35rem;" data-submit-action="saveItemRename" ${dataArgsAttr([safeItemId], 'data-submit-args')}>
                <input
                  type="text"
                  id="item-rename-input-${safeItemId}"
                  class="mobile-limited-rename-input"
                  aria-label="Item name"
                  value="${escapeHtml(item.name)}"
                  placeholder="Item name"
                  data-keydown-action="handleItemRenameKeydown"
                  ${dataArgsAttr([safeItemId, { $ref: 'event' }], 'data-keydown-args')}
                >
                <div class="mobile-limited-rename-actions">
                  <button type="submit" class="btn btn-primary btn-sm">Save</button>
                  <button type="button" class="btn btn-secondary btn-sm" data-action="toggleItemRenameEdit" ${dataArgsAttr([safeItemId, false])}>Cancel</button>
                </div>
              </form>
            ` : `
              <div style="display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap;">
                <h1 class="place-hero-title">${escapeHtml(item.name)}</h1>
                <button type="button" class="btn btn-secondary btn-xs" data-action="toggleItemRenameEdit" ${dataArgsAttr([safeItemId, true])}>${lucideIcon('pencil', '', 12)} Rename</button>
              </div>
            `}
            <p class="place-hero-sub">
              ${item.serial_or_part_number ? `Model: <span style="font-family: var(--font-mono);">${escapeHtml(item.serial_or_part_number)}</span> · ` : ''}
              Seen ${escapeHtml(formatDate(item.last_seen_at))}
            </p>
          </div>
        </div>
        <div class="detail-qty-stepper item-hero-stepper" role="group" aria-label="Item quantity">
          <button type="button" class="qty-stepper-btn" aria-label="Decrease quantity" ${(!hasQty || Number(item.quantity) <= 0) ? 'disabled' : ''} data-action="adjustItemQty" ${dataArgsAttr([safeItemId, -1])}>−</button>
          <span class="qty-stepper-val" id="item-view-qty-val">
            ${hasQty ? Number(item.quantity) : 'Not counted'}
          </span>
          <button type="button" class="qty-stepper-btn" aria-label="${hasQty ? 'Increase quantity' : 'Start counting at 1'}" data-action="adjustItemQty" ${dataArgsAttr([safeItemId, 1])}>+</button>
          <span class="qty-stepper-unit">${escapeHtml(item.unit || 'pcs')}</span>
        </div>
      </div>

      <section class="item-detail-card">
        <h2 class="detail-section-title">Photos &amp; Location</h2>
        <div class="item-view-photos-grid" style="margin-bottom: 0.85rem;">
          <div class="detail-photo-card">
            ${itemPhoto ? `
              <button
                type="button"
                class="detail-photo-thumb item-view-photo-thumb"
                aria-label="View full-size item photo"
                data-action="openLightbox"
                ${dataArgsAttr([itemPhoto, item.name])}
              >
                <img src="${escapeHtml(itemPhoto)}" alt="${escapeHtml(item.name)}">
              </button>
            ` : `
              <button
                type="button"
                class="detail-photo-thumb item-view-photo-thumb is-empty-photo"
                data-action="openQuickPhotoModal"
                ${dataArgsAttr([{ kind: 'item', id: safeItemId, title: 'Add photo' }])}
              >
                ${lucideIcon('camera', 'empty-photo-icon', 24)}
                <span class="empty-photo-cta">Add photo</span>
              </button>
            `}
            <span class="detail-photo-caption">Item photo</span>
            <div class="detail-photo-actions">
              <button type="button" class="detail-photo-edit-btn" data-action="pasteItemMainPhoto" ${dataArgsAttr([safeItemId])} title="Paste screenshot from clipboard (Ctrl+V)">${lucideIcon('clipboard', '', 13)} Paste</button>
              ${itemPhoto ? `<button type="button" class="detail-photo-edit-btn" data-action="editExistingPhoto" ${dataArgsAttr([{ kind: 'item', id: safeItemId, photoUrl: itemPhoto, title: 'Edit item photo' }])}>${lucideIcon('scissors', '', 13)} Crop</button>` : ''}
              ${itemPhoto ? `<button type="button" class="detail-photo-edit-btn" data-action="openQuickPhotoModal" ${dataArgsAttr([{ kind: 'item', id: safeItemId, title: 'Replace item photo' }])}>${lucideIcon('camera', '', 13)} Replace</button>` : ''}
              <button type="button" class="detail-photo-edit-btn" data-action="findAndImportItemPhoto" ${dataArgsAttr([safeItemId])}>${lucideIcon('search', '', 13)} Auto-find</button>
            </div>
          </div>

          <div class="detail-photo-card">
            ${(hier.unit && insidePhoto) ? `
              <a
                class="detail-photo-thumb item-view-photo-thumb is-nav-thumb"
                href="${unitHref}"
                aria-label="Open Storage Container: ${escapeHtml(hier.unit.name)}"
                data-action="handleItemUnitLinkClick"
                ${dataArgsAttr([safeUnitId, { $ref: 'event' }])}
                data-keydown-action="handleItemUnitLinkKeydown"
                ${dataArgsAttr([safeUnitId, { $ref: 'event' }], 'data-keydown-args')}
              >
                <img src="${escapeHtml(insidePhoto)}" alt="${escapeHtml(hier.unit.name)}">
              </a>
            ` : `
              <div class="detail-photo-thumb item-view-photo-thumb" style="cursor: default;">
                <span class="empty-photo-muted">No container photo</span>
              </div>
            `}
            <span class="detail-photo-caption">${escapeHtml(hier.unit ? hier.unit.name : 'Container')}</span>
          </div>

          <div class="detail-photo-card is-static-card">
            ${(hier.unit && insidePhoto && Number(hier.unit.grid_rows) > 0 && Number(hier.unit.grid_cols) > 0 && Number((hier.drawer || loc)?.grid_row) >= 1) ? `
              <div class="detail-photo-thumb item-view-photo-thumb is-cabinet-highlight is-static">
                ${renderCabinetHighlightVisual(hier.unit, hier.drawer || loc, { interactive: false })}
              </div>
            ` : (hier.unit && Number(hier.unit.grid_rows) > 0 && Number(hier.unit.grid_cols) > 0) ? `
              <div class="detail-photo-thumb item-view-photo-thumb is-grid-diagram is-static" inert>
                ${renderContainerGridHtml(hier.unit, { highlightDrawerId: hier.drawer?.id || item.location_id, diagram: true })}
              </div>
            ` : (spotPhoto || loc) ? `
              <div class="detail-photo-thumb item-view-photo-thumb is-static">
                ${spotPhoto ? `<img src="${escapeHtml(spotPhoto)}" alt="Where it sits">` : `<span class="empty-photo-muted">No spot photo</span>`}
              </div>
            ` : `
              <div class="detail-photo-thumb item-view-photo-thumb" style="cursor: default;">
                <span class="empty-photo-muted">No location</span>
              </div>
            `}
            <span class="detail-photo-caption">${escapeHtml(hier.unit ? `Where in ${hier.unit.name}` : (spotPhoto ? 'Where it sits' : 'Where in container'))}</span>
          </div>
        </div>

        <div class="item-saved-photos-section ${isPdfSelectMode ? 'is-select-mode' : ''}" id="item-saved-photos-section-${safeItemId}">
          ${renderItemSavedPhotosSectionInnerHtml(item, savedPhotos, selectedPdfPaths, isPdfSelectMode, pdfDraftTitle, pdfRemoveSource)}
        </div>

        <div class="item-where-grid">
          <button
            type="button"
            class="location-step-item ${hier.isNeedsHome ? 'is-needs-home' : ''}"
            aria-label="Open Space: ${escapeHtml(hier.roomName)}"
            data-action="${hier.room ? 'navToRoom' : 'navToNeedsHome'}"
            ${dataArgsAttr(hier.room ? [Number(hier.room.id), true] : [true])}
          >
            <span class="step-emoji" aria-hidden="true">${hier.room ? escapeHtml(getRoomEmoji(hier.room)) : '📌'}</span>
            <div class="step-content">
              <span class="step-level-tag">Space</span>
              <span class="step-level-val">${escapeHtml(hier.roomName)}</span>
            </div>
            <span class="step-arrow" aria-hidden="true">→</span>
          </button>

          ${hier.unit ? `
            <button
              type="button"
              class="location-step-item"
              aria-label="Open Storage Container: ${escapeHtml(hier.unitName)}"
              data-action="navToStorageUnit"
              ${dataArgsAttr([Number(hier.unit.id), true])}
            >
              <span class="step-emoji" aria-hidden="true">${lucideIcon('package', '', 18)}</span>
              <div class="step-content">
                <span class="step-level-tag">Storage Container</span>
                <span class="step-level-val">${escapeHtml(hier.unitName)}</span>
              </div>
              <span class="step-arrow" aria-hidden="true">→</span>
            </button>
          ` : `
            <div class="location-step-item is-muted-step">
              <span class="step-emoji" aria-hidden="true">${lucideIcon('package', '', 18)}</span>
              <div class="step-content">
                <span class="step-level-tag">Storage Container</span>
                <span class="step-level-val">None / Loose in space</span>
              </div>
            </div>
          `}

          ${(hier.drawer || loc) ? `
            <button
              type="button"
              class="location-step-item"
              aria-label="Open Location: ${escapeHtml(hier.drawer ? hier.drawerName : hier.unitName)}"
              data-action="navToDrawer"
              ${dataArgsAttr([hier.drawer ? Number(hier.drawer.id) : safeLocId, true])}
            >
              <span class="step-emoji" aria-hidden="true">${lucideIcon('archive', '', 18)}</span>
              <div class="step-content">
                <span class="step-level-tag">Location / Drawer / Bin</span>
                <span class="step-level-val" ${(hier.drawer && !hier.box) ? 'style="color: var(--accent-text);"' : ''}>${escapeHtml(hier.drawer ? hier.drawerName : hier.unitName)}</span>
              </div>
              <span class="step-arrow" aria-hidden="true">→</span>
            </button>
          ` : `
            <div class="location-step-item is-muted-step">
              <span class="step-emoji" aria-hidden="true">${lucideIcon('archive', '', 18)}</span>
              <div class="step-content">
                <span class="step-level-tag">Location / Drawer / Bin</span>
                <span class="step-level-val">Unassigned</span>
              </div>
            </div>
          `}

          ${(hier.subLocations || []).map((sub, idx, arr) => `
            <button
              type="button"
              class="location-step-item"
              aria-label="Open Box or Kit: ${escapeHtml(sub.name)}"
              data-action="navToDrawer"
              ${dataArgsAttr([Number(sub.id), true])}
            >
              <span class="step-emoji" aria-hidden="true">${lucideIcon('package', '', 18)}</span>
              <div class="step-content">
                <span class="step-level-tag">Box / Kit</span>
                <span class="step-level-val" ${idx === arr.length - 1 ? 'style="color: var(--accent-text);"' : ''}>${escapeHtml(sub.name)}</span>
              </div>
              <span class="step-arrow" aria-hidden="true">→</span>
            </button>
          `).join('')}

          ${(item.placement || hier.placement) ? `
            <div class="location-step-item">
              <span class="step-emoji" aria-hidden="true">📍</span>
              <div class="step-content">
                <span class="step-level-tag">Spot in space</span>
                <span class="step-level-val" style="color: var(--accent-text);">${escapeHtml(item.placement || hier.placement)}</span>
              </div>
            </div>
          ` : ''}
        </div>
      </section>

      <div class="item-detail-grid" id="item-detail-grid-${safeItemId}">
        <div class="item-detail-col">
          <section class="item-detail-card">
            <h2 class="detail-section-title">Item Details</h2>
            <dl class="specs-parsed-grid">
              <div class="spec-parsed-row">
                <dt class="spec-parsed-k">Category</dt>
                <dd class="spec-parsed-v">${escapeHtml(item.category || 'Uncategorized')}</dd>
              </div>
              ${item.serial_or_part_number ? `
                <div class="spec-parsed-row">
                  <dt class="spec-parsed-k">Brand / Model / Part #</dt>
                  <dd class="spec-parsed-v" style="font-family: var(--font-mono);">${escapeHtml(item.serial_or_part_number)}</dd>
                </div>
              ` : ''}
              <div class="spec-parsed-row">
                <dt class="spec-parsed-k">Quantity</dt>
                <dd class="spec-parsed-v">${hasQty ? `${Number(item.quantity)} ${escapeHtml(item.unit || 'pcs')}` : 'Not counted'}</dd>
              </div>
              <div class="spec-parsed-row">
                <dt class="spec-parsed-k">Status</dt>
                <dd class="spec-parsed-v">${escapeHtml(statusLabel)}${item.status_note ? ` — ${escapeHtml(item.status_note)}` : ''}</dd>
              </div>
              <div class="spec-parsed-row">
                <dt class="spec-parsed-k">Last seen</dt>
                <dd class="spec-parsed-v">${escapeHtml(formatDate(item.last_seen_at))}</dd>
              </div>
              ${item.created_at ? `
                <div class="spec-parsed-row">
                  <dt class="spec-parsed-k">Added</dt>
                  <dd class="spec-parsed-v">${escapeHtml(formatDate(item.created_at))}</dd>
                </div>
              ` : ''}
              ${item.updated_at ? `
                <div class="spec-parsed-row">
                  <dt class="spec-parsed-k">Updated</dt>
                  <dd class="spec-parsed-v">${escapeHtml(formatDate(item.updated_at))}</dd>
                </div>
              ` : ''}
            </dl>

            ${tagList.length > 0 ? `
              <div class="item-tags-wrap">
                <h3 class="detail-section-title" style="margin-bottom: 0.35rem;">Tags</h3>
                <div class="item-tags-list">
                  ${tagList.map(t => `<span class="item-tag-chip">${escapeHtml(t)}</span>`).join('')}
                </div>
              </div>
            ` : ''}
          </section>

          <div id="item-parts-container-${safeItemId}">${partsSectionHtml}</div>

          <div class="item-add-chips" id="item-add-chips-${safeItemId}">
            <input type="file" id="item-attachment-input-${safeItemId}" multiple accept="image/*,.pdf,.svg,.csv,.txt,.md,.json,.xlsx,.xls,.doc,.docx,.zip" class="sr-only" tabindex="-1" aria-label="Attach files to item" data-change-action="handleItemAttachmentUpload" ${dataArgsAttr([safeItemId, { $ref: 'event' }], 'data-change-args')}>
            <span id="item-parts-chip-slot-${safeItemId}" style="display: contents;">${partsSectionHtml ? '' : `<button type="button" class="item-add-chip" data-action="toggleItemPartsEditor" ${dataArgsAttr([safeItemId, true])}>${lucideIcon('plus', '', 13)} Add parts list</button>`}</span>
            ${notesHtml ? '' : `<button type="button" class="item-add-chip" data-action="editItemFromView" ${dataArgsAttr([safeItemId, { focusId: 'item-description' }])}>${lucideIcon('plus', '', 13)} Add notes</button>`}
            <button type="button" class="item-add-chip" id="item-attach-chip-${safeItemId}" data-action="triggerItemAttachmentUpload" ${dataArgsAttr([safeItemId])}>${lucideIcon('plus', '', 13)} Attach file</button>
            <button type="button" class="item-add-chip" id="item-doc-studio-chip-${safeItemId}" data-action="openDocumentStudioModal" ${dataArgsAttr([safeItemId])}>${lucideIcon('fileText', '', 13)} Scan / Add Document</button>
          </div>
        </div>

        <div class="item-detail-col">
          ${notesHtml ? `<section class="item-detail-card">${notesHtml}</section>` : ''}

          <section class="item-detail-card" id="item-attachments-card-${safeItemId}" hidden>
            <div style="display: flex; justify-content: space-between; align-items: center; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 0.6rem;">
              <h2 class="detail-section-title" style="margin-bottom: 0;">Documents &amp; Files</h2>
              <div style="display: flex; gap: 0.4rem; flex-wrap: wrap;">
                <button type="button" class="btn btn-primary btn-sm" data-action="openDocumentStudioModal" ${dataArgsAttr([safeItemId])}>+ Scan / Add Document</button>
                <button type="button" class="btn btn-secondary btn-sm" data-action="triggerItemAttachmentUpload" ${dataArgsAttr([safeItemId])}>+ Quick file</button>
              </div>
            </div>
            <div id="item-attachments-list-${safeItemId}" class="item-attachments-list">
              <p class="drawer-empty-hint" style="margin: 0.25rem 0 0;">Loading files...</p>
            </div>
          </section>

          <details class="item-detail-card item-history-details" id="item-history-details-${safeItemId}">
            <summary class="detail-section-title item-history-summary">Activity History</summary>
            <div id="item-audit-history-${safeItemId}" class="item-audit-list">
              <p class="right-col-empty">Loading history…</p>
            </div>
          </details>
        </div>
      </div>
    </div>
  `;

  if (!options?.skipFetch) {
    loadItemAuditHistory(safeItemId);
    loadItemAttachmentsIntoView(safeItemId);
  }
}

let itemAuditLoadSeq = 0;

async function loadItemAuditHistory(itemId) {
  const container = document.getElementById(`item-audit-history-${itemId}`);
  if (!container) return;
  const reqSeq = ++itemAuditLoadSeq;
  try {
    const detail = await apiGet(`/api/v1/items/${itemId}`, 'Could not load item history.');
    if (reqSeq !== itemAuditLoadSeq) return;
    const target = document.getElementById(`item-audit-history-${itemId}`);
    if (!target) return;
    const logs = Array.isArray(detail.audit_logs) ? detail.audit_logs : [];
    if (logs.length === 0) {
      target.innerHTML = `<p class="right-col-empty">No activity recorded yet.</p>`;
      return;
    }
    target.innerHTML = logs.slice(0, 10).map(log => {
      const actionLabel = String(log.action || 'updated')
        .replace(/_/g, ' ')
        .replace(/\b\w/g, c => c.toUpperCase());
      return `
        <div class="item-audit-row">
          <div class="item-audit-main">
            <span class="item-audit-action">${escapeHtml(actionLabel)}</span>
            ${log.notes ? `<span class="item-audit-note">${escapeHtml(log.notes)}</span>` : ''}
          </div>
          <span class="item-audit-date">${escapeHtml(formatDate(log.recorded_at))}</span>
        </div>
      `;
    }).join('');
  } catch {
    if (reqSeq !== itemAuditLoadSeq) return;
    const target = document.getElementById(`item-audit-history-${itemId}`);
    if (target) target.innerHTML = `<p class="right-col-empty">History unavailable.</p>`;
  }
}


function renderItemPartsSection(item) {
  const safeItemId = Number(item.id);
  const parsed = parseItemDescriptionAndParts(item.description);
  const isEditing = itemPartsEditorState && itemPartsEditorState.itemId === safeItemId;

  if (!isEditing && parsed.parts.length === 0) {
    return `
      <section class="item-detail-card">
        <div style="display: flex; justify-content: space-between; align-items: center; gap: 0.6rem; flex-wrap: wrap;">
          <div>
            <span class="detail-section-title" style="margin-bottom: 0.15rem;">Parts List / Assortment Contents</span>
            <p class="drawer-empty-hint" style="margin: 0;">Track individual components or values inside this container or kit.</p>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" data-action="toggleItemPartsEditor" ${dataArgsAttr([safeItemId, true])}>
            ${lucideIcon('plus', '', 14)} Add parts list
          </button>
        </div>
      </section>
    `;
  }

  if (isEditing) {
    const editParts = itemPartsEditorState.parts || [];
    return `
      <section class="item-detail-card item-parts-editor">
        <div style="display: flex; justify-content: space-between; align-items: center; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 0.65rem;">
          <span class="detail-section-title" style="margin-bottom: 0;">Edit Parts List (${pluralize(editParts.length, 'part')})</span>
          <div style="display: flex; gap: 0.4rem;">
            <button type="button" class="btn btn-secondary btn-sm" data-action="toggleItemPartsEditor" ${dataArgsAttr([safeItemId, false])}>Cancel</button>
            <button type="button" class="btn btn-primary btn-sm" id="save-item-parts-btn-${safeItemId}" data-action="saveItemPartsList" ${dataArgsAttr([safeItemId])}>Save parts list</button>
          </div>
        </div>
        <div class="ai-results-list" style="margin-bottom: 0.65rem;">
          ${editParts.length > 0 ? editParts.map((part, idx) => `
            <div class="ai-detected-row ai-editable-row">
              <div class="ai-editable-fields">
                <div class="ai-editable-top">
                  <input
                    type="text"
                    class="ai-edit-input ai-edit-name"
                    value="${escapeHtml(part.name || '')}"
                    placeholder="Part name (e.g., M3 x 12mm Screw)"
                    aria-label="Part name"
                    data-input-action="updateItemPartField"
                    ${dataArgsAttr([safeItemId, idx, 'name', { $ref: 'value' }], 'data-input-args')}
                  >
                  <div class="ai-edit-qty-wrap" title="Quantity">
                    <span class="ai-edit-qty-prefix">×</span>
                    <input
                      type="number"
                      class="ai-edit-input ai-edit-qty"
                      min="1"
                      max="1000000"
                      value="${Math.max(1, Number(part.qty || 1))}"
                      aria-label="Quantity"
                      data-input-action="updateItemPartField"
                      ${dataArgsAttr([safeItemId, idx, 'qty', { $ref: 'value' }], 'data-input-args')}
                    >
                  </div>
                  <button
                    type="button"
                    class="ai-edit-del-btn"
                    title="Remove part"
                    aria-label="Remove part"
                    data-action="removeItemPartFromEditor"
                    ${dataArgsAttr([safeItemId, idx])}
                  >×</button>
                </div>
                <div class="ai-editable-sub">
                  <input
                    type="text"
                    class="ai-edit-input ai-edit-partno"
                    value="${escapeHtml(part.partNumber || '')}"
                    placeholder="Part # / value (optional)"
                    aria-label="Part number"
                    data-input-action="updateItemPartField"
                    ${dataArgsAttr([safeItemId, idx, 'partNumber', { $ref: 'value' }], 'data-input-args')}
                  >
                  <input
                    type="text"
                    class="ai-edit-input ai-edit-specs"
                    value="${escapeHtml(part.specs || '')}"
                    placeholder="Specs / notes (optional)"
                    aria-label="Specs"
                    data-input-action="updateItemPartField"
                    ${dataArgsAttr([safeItemId, idx, 'specs', { $ref: 'value' }], 'data-input-args')}
                  >
                </div>
              </div>
            </div>
          `).join('') : `<p class="drawer-empty-hint" style="margin: 0.2rem 0;">No parts listed yet. Add parts below.</p>`}
        </div>
        <div class="rapid-add-part-row">
          <input
            type="text"
            id="item-part-quick-add-${safeItemId}"
            aria-label="Add part to list"
            placeholder="Add items (e.g., 20x M3 screws, 10mm socket, #1 Phillips)..."
            data-keydown-action="handleItemPartQuickAddKeydown"
            ${dataArgsAttr([safeItemId, { $ref: 'event' }], 'data-keydown-args')}
          >
          <button type="button" class="btn btn-secondary btn-sm" data-action="addItemPartToEditor" ${dataArgsAttr([safeItemId])}>+ Add part</button>
        </div>
      </section>
    `;
  }

  return `
    <section class="item-detail-card">
      <div style="display: flex; justify-content: space-between; align-items: center; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 0.55rem;">
        <span class="detail-section-title" style="margin-bottom: 0;">Parts in Container (${pluralize(parsed.parts.length, 'part')})</span>
        <button type="button" class="btn btn-secondary btn-xs" data-action="toggleItemPartsEditor" ${dataArgsAttr([safeItemId, true])}>
          ${lucideIcon('pencil', '', 12)} Edit / add parts
        </button>
      </div>
      <div class="item-parts-readonly-list">
        ${parsed.parts.map(p => `
          <div class="item-part-readonly-row">
            <span class="item-part-qty-pill">×${Math.max(1, Number(p.qty || 1))}</span>
            <div style="flex: 1; min-width: 0;">
              <span class="item-part-name">${escapeHtml(p.name)}</span>
              ${p.partNumber ? `<span class="item-part-code">${escapeHtml(p.partNumber)}</span>` : ''}
              ${p.specs ? `<div class="item-part-specs">${escapeHtml(p.specs)}</div>` : ''}
            </div>
          </div>
        `).join('')}
      </div>
    </section>
  `;
}

export function toggleItemPartsEditor(itemId, open) {
  const safeId = Number(itemId);
  const item = state.items.find(i => i.id === safeId);
  if (!item) return;

  if (open) {
    const parsed = parseItemDescriptionAndParts(item.description);
    itemPartsEditorState = {
      itemId: safeId,
      parts: parsed.parts.map(p => ({ ...p })),
      otherNotes: parsed.otherNotes,
    };
  } else {
    itemPartsEditorState = null;
  }
  if (!refreshItemPartsContainer(safeId)) {
    renderItemView(safeId, { skipFetch: true });
  }
  if (open) {
    requestAnimationFrame(() => {
      document.getElementById(`item-part-quick-add-${safeId}`)?.focus();
    });
  }
}

export function updateItemPartField(itemId, idx, field, value) {
  const safeId = Number(itemId);
  if (!itemPartsEditorState || itemPartsEditorState.itemId !== safeId) return;
  const part = itemPartsEditorState.parts[Number(idx)];
  if (!part) return;
  if (field === 'qty') {
    const n = parseInt(value, 10);
    part.qty = Number.isFinite(n) && n >= 1 ? n : 1;
  } else if (field === 'name') {
    part.name = String(value || '');
  } else if (field === 'partNumber') {
    part.partNumber = String(value || '').trim();
  } else if (field === 'specs') {
    part.specs = String(value || '').trim();
  }
}

export function addItemPartToEditor(itemId) {
  const safeId = Number(itemId);
  if (!itemPartsEditorState || itemPartsEditorState.itemId !== safeId) return;
  const input = document.getElementById(`item-part-quick-add-${safeId}`);
  const raw = (input?.value || '').trim();
  if (!raw) {
    itemPartsEditorState.parts.push({ qty: 1, name: '', partNumber: '', specs: '' });
    if (!refreshItemPartsContainer(safeId)) {
      renderItemView(safeId, { skipFetch: true });
    }
    return;
  }
  const chunks = raw.includes('\n') ? raw.split(/\r?\n/) : raw.split(',');
  for (const chunk of chunks) {
    const parsed = parsePartBulletLine(chunk);
    if (parsed) {
      itemPartsEditorState.parts.push(parsed);
    }
  }
  if (input) input.value = '';
  if (!refreshItemPartsContainer(safeId)) {
    renderItemView(safeId, { skipFetch: true });
  }
  requestAnimationFrame(() => {
    document.getElementById(`item-part-quick-add-${safeId}`)?.focus();
  });
}

export function removeItemPartFromEditor(itemId, idx) {
  const safeId = Number(itemId);
  if (!itemPartsEditorState || itemPartsEditorState.itemId !== safeId) return;
  const index = Number(idx);
  if (index < 0 || index >= itemPartsEditorState.parts.length) return;
  itemPartsEditorState.parts.splice(index, 1);
  if (!refreshItemPartsContainer(safeId)) {
    renderItemView(safeId, { skipFetch: true });
  }
}

export async function saveItemPartsList(itemId) {
  const safeId = Number(itemId);
  const item = state.items.find(i => i.id === safeId);
  if (!item || !itemPartsEditorState || itemPartsEditorState.itemId !== safeId) return;

  const quickInput = document.getElementById(`item-part-quick-add-${safeId}`);
  if (quickInput && quickInput.value.trim()) {
    const chunks = quickInput.value.includes('\n')
      ? quickInput.value.split(/\r?\n/)
      : quickInput.value.split(',');
    for (const chunk of chunks) {
      const parsed = parsePartBulletLine(chunk);
      if (parsed) itemPartsEditorState.parts.push(parsed);
    }
    quickInput.value = '';
  }

  const validParts = itemPartsEditorState.parts.filter(p => p && String(p.name || '').trim());
  const bulletLines = validParts.map(p => {
    const qty = Math.max(1, Number(p.qty || 1));
    const name = String(p.name).trim();
    const pn = String(p.partNumber || '').trim();
    const partSuffix = pn && !name.toLowerCase().includes(pn.toLowerCase()) ? ` [${pn}]` : '';
    const specSuffix = String(p.specs || '').trim() ? ` — ${String(p.specs).trim()}` : '';
    return `• ${qty}x ${name}${partSuffix}${specSuffix}`;
  });

  const otherNotes = String(itemPartsEditorState.otherNotes || '').trim();
  let newDescription = null;
  if (bulletLines.length > 0 && otherNotes) {
    newDescription = `Parts List:\n${bulletLines.join('\n')}\n\nNotes:\n${otherNotes}`.slice(0, 20000);
  } else if (bulletLines.length > 0) {
    newDescription = `Parts List:\n${bulletLines.join('\n')}`.slice(0, 20000);
  } else if (otherNotes) {
    newDescription = otherNotes.slice(0, 20000);
  }

  const seenTags = new Set();
  const tagTokens = [];
  const existingTags = item.tags ? String(item.tags).split(',').map(t => t.trim()).filter(Boolean) : [];
  for (const p of validParts) {
    if (p.partNumber) tagTokens.push(p.partNumber.trim());
    if (p.name) tagTokens.push(p.name.trim());
  }
  for (const t of existingTags) tagTokens.push(t);

  let mergedTags = '';
  for (const rawTok of tagTokens) {
    const tok = String(rawTok || '').trim();
    if (!tok) continue;
    const norm = tok.toLowerCase();
    if (seenTags.has(norm)) continue;
    const candidate = mergedTags ? `${mergedTags}, ${tok}` : tok;
    if (candidate.length > 300) break;
    seenTags.add(norm);
    mergedTags = candidate;
  }

  return withSubmitLock(`save-item-parts-btn-${safeId}`, 'Saving...', async () => {
    try {
      const updated = await apiPatch(
        `/api/v1/items/${safeId}`,
        { description: newDescription, tags: mergedTags || null },
        'Could not save parts list.'
      );
      itemPartsEditorState = null;
      showToast('Parts list updated!');
      if (updated && updated.id != null) {
        upsertItemInState(updated, { isNew: false });
        renderItemView(safeId, { skipFetch: true });
      } else {
        await loadAllData();
      }
    } catch (err) {
      showToast(err.message || 'Could not save parts list.', 'error');
    }
  });
}


export async function adjustItemQty(itemId, delta) {
  const item = state.items.find(i => i.id === itemId);
  if (!item) return;

  let entry = itemQtySyncState.get(itemId);
  if (entry && entry.deleting) return;

  const baseQty = entry
    ? entry.targetQty
    : (item.quantity === null || item.quantity === undefined ? 0 : Number(item.quantity));
  const next = Math.max(0, baseQty + delta);

  if (!entry) {
    entry = { targetQty: next, running: false, deleting: false };
    itemQtySyncState.set(itemId, entry);
  } else {
    entry.targetQty = next;
  }

  item.quantity = next;
  const viewQtyEl = document.getElementById('item-view-qty-val');
  if (viewQtyEl) viewQtyEl.textContent = String(next);

  if (entry.running) return;
  entry.running = true;

  try {
    let updated = null;
    while (true) {
      const desiredQty = entry.targetQty;
      updated = await apiPatch(
        `/api/v1/items/${itemId}`,
        { quantity: desiredQty },
        'Could not update count.'
      );
      if (entry.targetQty === desiredQty) break;
    }
    itemQtySyncState.delete(itemId);
    if (updated && updated.id != null) {
      upsertItemInState(updated, { isNew: false });
      const finalViewEl = document.getElementById('item-view-qty-val');
      if (finalViewEl) finalViewEl.textContent = String(updated.quantity);
    }
    renderCurrentWorkspace();
  } catch (err) {
    itemQtySyncState.delete(itemId);
    showToast(err.message, 'error');
    await loadAllData();
  }
}

export async function verifyItemFromView(itemId) {
  const item = state.items.find(i => i.id === itemId);
  if (!item) return;
  return withSubmitLock('item-view-verify-btn', 'Saving...', async () => {
    try {
      const updated = await apiPost(`/api/v1/items/${item.id}/verify`, undefined, 'Could not update last-seen time.');
      showToast(`Marked "${item.name}" as seen today!`);
      if (updated && updated.id != null) {
        upsertItemInState(updated, { isNew: false });
        renderItemView(item.id, { skipFetch: true });
      } else {
        await loadAllData();
      }
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
}

export function toggleItemRenameEdit(itemId, editing) {
  itemRenameEditId = editing ? Number(itemId) : null;
  renderItemView(Number(itemId), { skipFetch: true });
  if (editing) {
    requestAnimationFrame(() => {
      const input = document.getElementById(`item-rename-input-${Number(itemId)}`);
      if (input) {
        input.focus();
        input.select();
      }
    });
  }
}

export async function saveItemRename(itemId) {
  const input = document.getElementById(`item-rename-input-${Number(itemId)}`);
  const name = (input?.value || '').trim();
  if (!name) {
    showToast('Item name cannot be empty.', 'error');
    if (input) input.focus();
    return;
  }
  try {
    const updated = await apiPatch(`/api/v1/items/${Number(itemId)}`, { name }, 'Could not rename item.');
    itemRenameEditId = null;
    showToast('Item renamed.');
    if (updated && updated.id != null) {
      upsertItemInState(updated, { isNew: false });
      renderItemView(Number(itemId), { skipFetch: true });
    } else {
      await loadAllData();
    }
  } catch (err) {
    showToast(err.message || 'Could not rename item.', 'error');
  }
}

export function editItemFromView(itemId, options = {}) {
  const item = state.items.find(i => i.id === itemId);
  if (!item) return;
  openAddItemModal(item.location_id, item, options);
}

export async function deleteItemFromView(itemId) {
  const item = state.items.find(i => i.id === itemId);
  if (!item) return;
  if (!(await confirmAction(`Delete "${item.name}"?`, { title: 'Delete item?', confirmText: 'Delete' }))) return;

  try {
    await apiDelete(`/api/v1/items/${item.id}`, 'Could not delete item.');
    removeItemFromState(item.id, { locationId: item.location_id, category: item.category });
    showToast(`Moved "${item.name}" to Trash.`);
    handleGlobalBack();
    if (typeof state.onWorkspaceRefresh === 'function') state.onWorkspaceRefresh();
  } catch (err) {
    showToast(err.message, 'error');
  }
}


export function handleItemRenameKeydown(itemId, event) {
  if (!event) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    toggleItemRenameEdit(itemId, false);
  }
}

export function handleItemPartQuickAddKeydown(itemId, event) {
  if (!event) return;
  if (event.key === 'Enter') {
    event.preventDefault();
    addItemPartToEditor(itemId);
  }
}

export function handleItemUnitLinkClick(unitId, event) {
  if (!event || (!event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey && event.button === 0)) {
    event?.preventDefault?.();
    navToStorageUnit(unitId, true);
  }
}

export function handleItemUnitLinkKeydown(unitId, event) {
  if (event && event.key === ' ') {
    event.preventDefault();
    navToStorageUnit(unitId, true);
  }
}

