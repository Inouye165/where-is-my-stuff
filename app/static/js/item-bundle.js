/**
 * Smart Import Modal (Multiple Items or Single Item)
 * - Multiple Items mode: 1 photo = 1 separate item in the chosen drawer/location.
 *   Each photo is scanned individually by AI (1 image per request) and reviewed in an
 *   editable list before saving all items at once.
 * - Single Item mode: Combines multiple photos, PDFs, files, web links, and copied
 *   text into 1 detailed item with all images in Photos and PDFs/docs in Documents.
 */
import { apiGet, apiPost, apiUpload } from './api.js';
import { closeModal, dataArgsAttr, escapeHtml, isDomEventOrNode, pluralize, registerModalForceCloseHook, sanitizePhotoUrl, showToast, withSubmitLock } from './dom.js';
import { openItemPhoneCaptureModal } from './phone-capture.js';
import { compressImageFile, uploadPhotoAndGetPath } from './photo-compress.js';
import { navToItem } from './router.js';
import { loadAllData, populateLocationDropdowns, state } from './state.js';
import { markModalClean } from './unsaved-guard.js';
import { ensureVisionModelReady } from './vision-guard.js';

function markModalDirty(modalId) {
  const modal = document.getElementById(modalId);
  if (modal && modal.classList.contains('open')) {
    modal.dataset.dirty = 'true';
  }
}

const BUNDLE_SCAN_TIMEOUT_MS = 130000;
const IMAGE_EXT_RE = /\.(jpg|jpeg|png|webp|gif|bmp|tif|tiff)$/i;

let stagedImages = []; // { kind: 'file'|'uploaded', file?, previewUrl, originalPath?, thumbnailPath?, name }
let mainImageIndex = 0;
let stagedDocs = []; // { kind: 'file'|'uploaded', file?, filePath?, filename, attachmentType, sizeBytes, title? }
let bundleStage = 'gather'; // 'gather' | 'review'
let bundleImportMode = 'multi'; // 'multi' | 'single'
let multiReviewItems = []; // [{ selected, imgIndex, previewUrl, originalPath, thumbnailPath, name, category, quantity, unit, part_number, tags, specs, use_case, setup_info, status, statusNote }]
let bundlePasteBound = false;
let bundleVisionMeta = null;

function revokeBundlePreviewUrls() {
  for (const img of stagedImages) {
    if (img.previewUrl && String(img.previewUrl).startsWith('blob:')) {
      try { URL.revokeObjectURL(img.previewUrl); } catch {}
    }
  }
  for (const item of multiReviewItems) {
    if (item?.previewUrl && String(item.previewUrl).startsWith('blob:')) {
      try { URL.revokeObjectURL(item.previewUrl); } catch {}
    }
  }
}

function cleanupBundleModalOnClose() {
  revokeBundlePreviewUrls();
  stagedImages = [];
  stagedDocs = [];
  multiReviewItems = [];
  mainImageIndex = 0;
}

registerModalForceCloseHook('item-bundle-modal', cleanupBundleModalOnClose);

function isImageFile(file) {
  if (!file) return false;
  if (file.type && file.type.startsWith('image/')) return true;
  return IMAGE_EXT_RE.test(file.name || '');
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (!n) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function addFilesToBundleStaging(rawFiles) {
  const files = Array.from(rawFiles || []).filter(Boolean);
  if (!files.length) return;
  let addedImgs = 0;
  let addedDocs = 0;
  for (const file of files) {
    if (isImageFile(file)) {
      stagedImages.push({
        kind: 'file',
        file,
        previewUrl: URL.createObjectURL(file),
        originalPath: null,
        thumbnailPath: null,
        name: file.name || 'image.png',
      });
      addedImgs += 1;
    } else {
      const isPdf = (file.type === 'application/pdf') || /\.pdf$/i.test(file.name || '');
      stagedDocs.push({
        kind: 'file',
        file,
        filePath: null,
        filename: file.name || 'document',
        attachmentType: isPdf ? 'pdf' : 'document',
        sizeBytes: file.size || 0,
        title: (file.name || '').replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ').trim() || null,
      });
      addedDocs += 1;
    }
  }
  if (addedDocs > 0 && bundleImportMode === 'multi') {
    bundleImportMode = 'single';
    showToast('Switched to Single Item mode for PDF/document sources.');
  }
  renderBundleStagedLists();
  syncBundleStageUI();
  markModalDirty('item-bundle-modal');
  const parts = [];
  if (addedImgs) parts.push(pluralize(addedImgs, 'image'));
  if (addedDocs) parts.push(pluralize(addedDocs, 'file'));
  if (parts.length && !(addedDocs > 0 && addedImgs === 0)) {
    showToast(`Added ${parts.join(' and ')} to import.`);
  }
}

function extractClipboardImage(clipboardData) {
  if (!clipboardData) return null;
  const items = clipboardData.items ? Array.from(clipboardData.items) : [];
  for (const it of items) {
    if (it.kind === 'file' && it.type && it.type.startsWith('image/')) {
      const blob = it.getAsFile();
      if (blob) {
        const ext = (blob.type.split('/')[1] || 'png').replace(/[^a-z0-9]/gi, '') || 'png';
        return blob.name ? blob : new File([blob], `pasted-screenshot.${ext}`, { type: blob.type || 'image/png' });
      }
    }
  }
  const files = clipboardData.files ? Array.from(clipboardData.files) : [];
  for (const f of files) {
    if (isImageFile(f)) return f;
  }
  return null;
}

function bindBundleModalEvents() {
  if (bundlePasteBound || typeof document === 'undefined') return;
  bundlePasteBound = true;

  document.addEventListener('paste', (e) => {
    const modal = document.getElementById('item-bundle-modal');
    if (!modal || !modal.classList.contains('open')) return;
    const imgFile = extractClipboardImage(e.clipboardData);
    if (!imgFile) return;
    e.preventDefault();
    addFilesToBundleStaging([imgFile]);
  });

  const dropzone = document.getElementById('bundle-dropzone');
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
      if (e.dataTransfer?.files?.length) {
        addFilesToBundleStaging(e.dataTransfer.files);
      }
    });
  }

  const bundleProviderSel = document.getElementById('bundle-vision-provider');
  if (bundleProviderSel) {
    bundleProviderSel.addEventListener('change', () => {
      const privacyNote = document.getElementById('bundle-vision-privacy-note');
      if (privacyNote) {
        privacyNote.hidden = !(bundleProviderSel.value === 'gemini' || bundleProviderSel.value === 'openai');
      }
    });
  }

  const multiList = document.getElementById('bundle-multi-review-list');
  if (multiList) {
    multiList.addEventListener('change', (e) => {
      const el = e.target;
      if (!el || !el.dataset) return;
      const idx = parseInt(el.dataset.multiIdx, 10);
      if (Number.isNaN(idx)) return;
      if (el.dataset.multiField === 'selected') {
        toggleBundleMultiItem(idx, Boolean(el.checked));
      } else if (el.dataset.multiField) {
        updateBundleMultiField(idx, el.dataset.multiField, el.value);
      }
    });
    multiList.addEventListener('input', (e) => {
      const el = e.target;
      if (!el || !el.dataset || !el.dataset.multiField || el.dataset.multiField === 'selected') return;
      const idx = parseInt(el.dataset.multiIdx, 10);
      if (Number.isNaN(idx)) return;
      updateBundleMultiField(idx, el.dataset.multiField, el.value);
    });
  }
}

function updateBundleMultiHint() {
  const hintWrap = document.getElementById('bundle-multi-hint');
  const hintText = document.getElementById('bundle-multi-hint-text');
  if (!hintWrap || !hintText) return;
  const urlsVal = (document.getElementById('bundle-urls-input')?.value || '').trim();
  const textVal = (document.getElementById('bundle-text-input')?.value || '').trim();
  const show = bundleImportMode === 'single' && stagedImages.length >= 2 && stagedDocs.length === 0 && !urlsVal && !textVal;
  if (show) {
    hintText.textContent = `Right now all ${stagedImages.length} photos will be attached to 1 item. Adding ${stagedImages.length} different items instead?`;
    hintWrap.style.display = 'flex';
  } else {
    hintWrap.style.display = 'none';
  }
}

function renderBundleStagedLists() {
  const imgCountEl = document.getElementById('bundle-images-count');
  const docCountEl = document.getElementById('bundle-docs-count');
  const imgGrid = document.getElementById('bundle-staged-images-grid');
  const docList = document.getElementById('bundle-staged-docs-list');
  const reviewImgGrid = document.getElementById('bundle-review-images-grid');
  const reviewDocList = document.getElementById('bundle-review-docs-list');

  if (mainImageIndex >= stagedImages.length) {
    mainImageIndex = Math.max(0, stagedImages.length - 1);
  }
  if (imgCountEl) imgCountEl.textContent = String(stagedImages.length);
  if (docCountEl) docCountEl.textContent = String(stagedDocs.length);

  const isSingle = bundleImportMode === 'single';

  const renderImgHtml = (interactiveMain) => {
    if (!stagedImages.length) {
      return `<p class="drawer-empty-hint" style="margin: 0.25rem 0; grid-column: 1 / -1;">No photos added yet — paste (Ctrl+V), drop files, or snap with phone.</p>`;
    }
    return stagedImages.map((img, idx) => {
      const isMain = isSingle && idx === mainImageIndex;
      const src = sanitizePhotoUrl(img.previewUrl) || (String(img.previewUrl || '').startsWith('blob:') ? img.previewUrl : '');
      return `
        <div class="bundle-thumb-card ${isMain ? 'is-main' : ''}">
          ${isSingle
        ? `<button type="button" class="img-lightbox-btn" data-action="setBundleMainImage" ${dataArgsAttr([idx])} aria-label="Set ${escapeHtml(img.name || `Image ${idx + 1}`)} as main item photo" title="Click to set as main item photo"><img src="${escapeHtml(src)}" alt="${escapeHtml(img.name || `Image ${idx + 1}`)}" loading="lazy"></button>`
        : `<img src="${escapeHtml(src)}" alt="${escapeHtml(img.name || `Image ${idx + 1}`)}" loading="lazy" title="Item #${idx + 1}">`
      }
          ${isMain ? `<span class="bundle-main-pill">Main</span>` : (!isSingle ? `<span class="bundle-main-pill">#${idx + 1}</span>` : '')}
          <div class="bundle-thumb-actions">
            ${(isSingle && !isMain && interactiveMain) ? `<button type="button" class="bundle-thumb-btn" data-action="setBundleMainImage" ${dataArgsAttr([idx])}>Set main</button>` : ''}
            <button type="button" class="bundle-thumb-btn danger-text" data-action="removeBundleImage" ${dataArgsAttr([idx])} title="Remove" aria-label="Remove image ${escapeHtml(img.name || String(idx + 1))}">✕</button>
          </div>
        </div>
      `;
    }).join('');
  };

  const renderDocsHtml = () => {
    if (!stagedDocs.length) {
      return `<p class="drawer-empty-hint" style="margin: 0.25rem 0;">No PDFs or files added yet.</p>`;
    }
    return stagedDocs.map((doc, idx) => {
      const badge = String(doc.attachmentType || 'file').toUpperCase();
      const sizeStr = formatBytes(doc.sizeBytes);
      return `
        <div class="bundle-doc-row">
          <div class="bundle-doc-left">
            <span class="item-attachment-badge">${escapeHtml(badge)}</span>
            <span class="bundle-doc-name">${escapeHtml(doc.filename || 'Document')}</span>
            ${sizeStr ? `<span class="bundle-doc-size">${escapeHtml(sizeStr)}</span>` : ''}
          </div>
          <button type="button" class="btn btn-secondary btn-xs danger-text" data-action="removeBundleDoc" ${dataArgsAttr([idx])}>Remove</button>
        </div>
      `;
    }).join('');
  };

  if (imgGrid) imgGrid.innerHTML = renderImgHtml(true);
  if (reviewImgGrid) reviewImgGrid.innerHTML = renderImgHtml(true);
  if (docList) docList.innerHTML = renderDocsHtml();
  if (reviewDocList) reviewDocList.innerHTML = renderDocsHtml();
  updateBundleMultiHint();
}

function updateMultiReviewSummaryAndButton() {
  const summaryEl = document.getElementById('bundle-multi-review-summary');
  const saveBtn = document.getElementById('bundle-save-btn');
  const total = multiReviewItems.length;
  const selectedCount = multiReviewItems.filter(it => it.selected).length;
  if (summaryEl) {
    summaryEl.textContent = `${selectedCount} of ${total} ${total === 1 ? 'item' : 'items'} selected to save`;
  }
  if (saveBtn && bundleImportMode === 'multi' && bundleStage === 'review') {
    saveBtn.textContent = selectedCount === 1 ? 'Save 1 Item' : `Save ${selectedCount} Items`;
    saveBtn.disabled = selectedCount === 0;
  }
}

function renderMultiReviewList() {
  const listEl = document.getElementById('bundle-multi-review-list');
  if (!listEl) return;

  listEl.innerHTML = multiReviewItems.map((it, idx) => {
    const src = sanitizePhotoUrl(it.previewUrl) || (String(it.previewUrl || '').startsWith('blob:') ? it.previewUrl : '');
    const statusCls = it.status === 'ok' ? 'is-ok' : (it.status === 'warn' ? 'is-warn' : '');
    const statusLabel = it.status === 'ok' ? 'AI Scanned' : (it.status === 'warn' ? 'Needs Name' : 'Manual');
    return `
      <div class="bundle-multi-item-card ${it.selected ? '' : 'is-unchecked'}" data-multi-card="${idx}">
        <input type="checkbox" class="bundle-multi-item-check" data-multi-idx="${idx}" data-multi-field="selected" ${it.selected ? 'checked' : ''} aria-label="Include item ${idx + 1}">
        <img class="bundle-multi-item-thumb" src="${escapeHtml(src)}" alt="Item ${idx + 1}" loading="lazy">
        <div class="bundle-multi-item-fields">
          <div class="bundle-multi-item-top">
            <input type="text" value="${escapeHtml(it.name || '')}" placeholder="Item name *" aria-label="Item ${idx + 1} name" data-multi-idx="${idx}" data-multi-field="name">
            <span class="bundle-multi-status ${statusCls}" title="${escapeHtml(it.statusNote || '')}">${escapeHtml(statusLabel)}</span>
          </div>
          <div class="bundle-multi-item-meta">
            <input type="text" value="${escapeHtml(it.category || '')}" placeholder="Category" aria-label="Item ${idx + 1} category" list="item-category-datalist" data-multi-idx="${idx}" data-multi-field="category">
            <input type="number" min="0" value="${it.quantity !== null && it.quantity !== undefined ? escapeHtml(String(it.quantity)) : '1'}" placeholder="Qty" aria-label="Item ${idx + 1} quantity" data-multi-idx="${idx}" data-multi-field="quantity">
            <input type="text" value="${escapeHtml(it.unit || 'pcs')}" placeholder="Unit" aria-label="Item ${idx + 1} unit" data-multi-idx="${idx}" data-multi-field="unit">
            <input type="text" value="${escapeHtml(it.part_number || '')}" placeholder="Brand / Part #" aria-label="Item ${idx + 1} brand or part number" data-multi-idx="${idx}" data-multi-field="part_number">
          </div>
          <input type="text" value="${escapeHtml(it.specs || '')}" placeholder="Specs / notes (optional)" aria-label="Item ${idx + 1} specs or notes" data-multi-idx="${idx}" data-multi-field="specs">
        </div>
      </div>
    `;
  }).join('');

  updateMultiReviewSummaryAndButton();
}

export function toggleBundleMultiItem(idx, checked) {
  if (!multiReviewItems[idx]) return;
  multiReviewItems[idx].selected = Boolean(checked);
  const card = document.querySelector(`[data-multi-card="${idx}"]`);
  if (card) card.classList.toggle('is-unchecked', !checked);
  updateMultiReviewSummaryAndButton();
}

export function setAllBundleMultiSelected(checked) {
  for (const it of multiReviewItems) {
    it.selected = Boolean(checked);
  }
  renderMultiReviewList();
}

export function updateBundleMultiField(idx, field, value) {
  const item = multiReviewItems[idx];
  if (!item) return;
  if (field === 'quantity') {
    const trimmed = String(value || '').trim();
    const parsed = trimmed === '' ? null : parseInt(trimmed, 10);
    item.quantity = Number.isNaN(parsed) ? null : parsed;
  } else {
    item[field] = value;
  }
}

export function setBundleImportMode(mode) {
  const next = mode === 'single' ? 'single' : 'multi';
  if (bundleImportMode === next && bundleStage === 'gather') {
    syncBundleStageUI();
    return;
  }
  bundleImportMode = next;
  bundleStage = 'gather';
  renderBundleStagedLists();
  syncBundleStageUI();
}

function syncBundleStageUI() {
  const gatherEl = document.getElementById('bundle-stage-gather');
  const reviewEl = document.getElementById('bundle-stage-review');
  const multiReviewEl = document.getElementById('bundle-stage-multi-review');
  const modePicker = document.getElementById('bundle-mode-picker');
  const multiBtn = document.getElementById('bundle-mode-multi');
  const singleBtn = document.getElementById('bundle-mode-single');
  const locLabel = document.getElementById('bundle-location-label');
  const dropTitle = document.getElementById('bundle-dropzone-title');
  const addFilesBtn = document.getElementById('bundle-add-files-btn');
  const singleOnlyFields = document.getElementById('bundle-single-only-fields');
  const imagesHeading = document.getElementById('bundle-images-heading');
  const imagesHint = document.getElementById('bundle-images-hint');
  const scanBtn = document.getElementById('bundle-scan-btn');
  const manualBtn = document.getElementById('bundle-skip-ai-btn');
  const backBtn = document.getElementById('bundle-back-btn');
  const saveBtn = document.getElementById('bundle-save-btn');
  const subtitle = document.getElementById('bundle-modal-subtitle');

  const isReview = bundleStage === 'review';
  const isMulti = bundleImportMode === 'multi';
  const count = stagedImages.length;

  if (modePicker) modePicker.style.display = isReview ? 'none' : 'grid';
  if (multiBtn) {
    multiBtn.classList.toggle('active', isMulti);
    multiBtn.setAttribute('aria-checked', isMulti ? 'true' : 'false');
  }
  if (singleBtn) {
    singleBtn.classList.toggle('active', !isMulti);
    singleBtn.setAttribute('aria-checked', !isMulti ? 'true' : 'false');
  }

  if (locLabel) {
    locLabel.textContent = isMulti ? 'Where are these items kept?' : 'Where is this item kept?';
  }
  if (dropTitle) {
    dropTitle.innerHTML = isMulti
      ? 'Add 1 photo per item — drop photos, press <kbd>Ctrl+V</kbd>, or snap with your phone'
      : 'Drop PDFs, photos, or files for 1 item — or press <kbd>Ctrl+V</kbd> to paste screenshots';
  }
  if (addFilesBtn) {
    addFilesBtn.textContent = isMulti ? '+ Add Photos' : '+ Add PDFs / Files / Photos';
  }
  if (singleOnlyFields) {
    singleOnlyFields.style.display = isMulti ? 'none' : 'flex';
  }
  if (imagesHeading) {
    imagesHeading.innerHTML = isMulti
      ? `Item Photos (<span id="bundle-images-count">${count}</span>)`
      : `Images → 1 Item's Photos (<span id="bundle-images-count">${count}</span>)`;
  }
  if (imagesHint) {
    imagesHint.textContent = isMulti
      ? (count > 0 ? `Will create ${pluralize(count, 'separate item')}` : 'Each photo becomes 1 separate item')
      : 'All images attach to 1 item • Click to set Main';
  }

  if (gatherEl) gatherEl.style.display = isReview ? 'none' : 'flex';
  if (reviewEl) reviewEl.style.display = (isReview && !isMulti) ? 'flex' : 'none';
  if (multiReviewEl) multiReviewEl.style.display = (isReview && isMulti) ? 'flex' : 'none';

  if (scanBtn) {
    scanBtn.style.display = isReview ? 'none' : '';
    scanBtn.textContent = isMulti
      ? (count > 0 ? `Scan ${pluralize(count, 'Item')} (AI)` : 'Scan Items (AI)')
      : 'Scan & Autofill (1 Item)';
  }
  if (manualBtn) {
    manualBtn.style.display = isReview ? 'none' : '';
    manualBtn.textContent = isMulti
      ? (count > 0 ? `Fill ${pluralize(count, 'Item')} Manually` : 'Fill Manually')
      : 'Fill Manually';
  }
  if (backBtn) backBtn.style.display = isReview ? '' : 'none';
  if (saveBtn) {
    saveBtn.style.display = isReview ? '' : 'none';
    saveBtn.disabled = false;
    if (!isMulti) {
      saveBtn.textContent = 'Save 1 Item';
    } else if (isReview) {
      updateMultiReviewSummaryAndButton();
    }
  }
  if (subtitle) {
    if (isReview) {
      subtitle.textContent = isMulti
        ? 'Review each detected item, edit names if needed, and save all to your drawer'
        : 'Review AI-populated details, pick the main image, and save 1 item';
    } else {
      subtitle.textContent = isMulti
        ? 'Snap or drop photos of multiple items — each photo becomes its own item'
        : 'Add PDFs, screenshots, photos, links & text for 1 item — then click Scan & Autofill';
    }
  }
  updateBundleMultiHint();
}

async function loadBundleProviderStatus() {
  const select = document.getElementById('bundle-vision-provider');
  const pill = document.getElementById('bundle-vision-status');
  try {
    bundleVisionMeta = await apiGet('/api/v1/photos/vision-providers');
    if (select && bundleVisionMeta?.default_provider) {
      select.value = bundleVisionMeta.default_provider;
    }
    const prov = select?.value || 'local';
    const privacyNote = document.getElementById('bundle-vision-privacy-note');
    if (privacyNote) {
      privacyNote.hidden = !(prov === 'gemini' || prov === 'openai');
    }
    const info = bundleVisionMeta?.providers?.[prov];
    if (pill && info) {
      pill.textContent = info.available
        ? (prov === 'local' ? `Ollama ready (${info.model})` : `Ready (${info.model})`)
        : 'AI not running';
      pill.className = `ai-provider-pill ${info.available ? 'ready' : 'warn'}`;
    }
  } catch {
    bundleVisionMeta = null;
    if (pill) {
      pill.textContent = 'Auto';
      pill.className = 'ai-provider-pill';
    }
  }
}

export async function openItemBundleModal(defaultLocationId = null, defaultMode = 'multi') {
  if (isDomEventOrNode(defaultLocationId)) defaultLocationId = null;
  if (typeof defaultMode !== 'string') defaultMode = 'multi';
  bindBundleModalEvents();
  revokeBundlePreviewUrls();
  stagedImages = [];
  stagedDocs = [];
  multiReviewItems = [];
  mainImageIndex = 0;
  bundleStage = 'gather';
  bundleImportMode = defaultMode === 'single' ? 'single' : 'multi';

  populateLocationDropdowns();
  const locSelect = document.getElementById('bundle-location-select');
  if (locSelect) {
    locSelect.value = defaultLocationId ? String(defaultLocationId) : '';
  }

  for (const id of [
    'bundle-urls-input',
    'bundle-text-input',
    'bundle-item-name',
    'bundle-item-qty',
    'bundle-item-category',
    'bundle-item-part',
    'bundle-item-tags',
    'bundle-item-specs',
    'bundle-item-usecase',
    'bundle-item-setup',
    'bundle-item-links',
  ]) {
    const el = document.getElementById(id);
    if (el) el.value = '';
  }
  const unitEl = document.getElementById('bundle-item-unit');
  if (unitEl) unitEl.value = 'pcs';
  const fileInput = document.getElementById('bundle-files-input');
  if (fileInput) fileInput.value = '';
  const statusBanner = document.getElementById('bundle-scan-banner');
  if (statusBanner) statusBanner.style.display = 'none';
  const gatherErr = document.getElementById('bundle-gather-error');
  if (gatherErr) {
    gatherErr.style.display = 'none';
    gatherErr.textContent = '';
  }
  const reviewAlert = document.getElementById('bundle-review-alert');
  if (reviewAlert) {
    reviewAlert.style.display = 'none';
    reviewAlert.textContent = '';
  }

  renderBundleStagedLists();
  syncBundleStageUI();
  markModalClean('item-bundle-modal');
  document.getElementById('item-bundle-modal')?.classList.add('open');
  await loadBundleProviderStatus();
}

export function triggerBundleFileInput() {
  document.getElementById('bundle-files-input')?.click();
}

export function handleBundleFilesSelected(e) {
  const files = Array.from(e?.target?.files || []).filter(Boolean);
  if (e?.target) e.target.value = '';
  addFilesToBundleStaging(files);
}

export async function pasteBundleImage() {
  if (navigator.clipboard && typeof navigator.clipboard.read === 'function') {
    try {
      const items = await navigator.clipboard.read();
      for (const clipItem of items) {
        const imgType = (clipItem.types || []).find(t => t.startsWith('image/'));
        if (imgType) {
          const blob = await clipItem.getType(imgType);
          if (blob) {
            const ext = (imgType.split('/')[1] || 'png').replace(/[^a-z0-9]/gi, '') || 'png';
            const f = new File([blob], `pasted-screenshot.${ext}`, { type: imgType });
            addFilesToBundleStaging([f]);
            return;
          }
        }
      }
    } catch {
      // Clipboard read permission denied over HTTP — fall back to Ctrl+V prompt
    }
  }
  showToast('Press Ctrl+V to paste a screenshot or image into this window.');
}

export function startBundlePhoneCapture() {
  openItemPhoneCaptureModal({
    itemId: 0,
    itemName: bundleImportMode === 'multi' ? 'Multiple Items Import' : 'Single Item Import',
    onDone: async ({ photos }) => {
      if (!photos || !photos.length) return;
      for (const p of photos) {
        if (!p || !p.original_path) continue;
        stagedImages.push({
          kind: 'uploaded',
          file: null,
          previewUrl: p.thumbnail_path || p.original_path,
          originalPath: p.original_path,
          thumbnailPath: p.thumbnail_path || null,
          name: 'Phone photo',
        });
      }
      renderBundleStagedLists();
      syncBundleStageUI();
      markModalDirty('item-bundle-modal');
      showToast(`Added ${pluralize(photos.length, 'phone photo')}!`);
    },
  });
}

export function setBundleMainImage(idx) {
  if (idx >= 0 && idx < stagedImages.length) {
    mainImageIndex = idx;
    renderBundleStagedLists();
  }
}

export function removeBundleImage(idx) {
  if (idx < 0 || idx >= stagedImages.length) return;
  const [removed] = stagedImages.splice(idx, 1);
  if (removed?.previewUrl && String(removed.previewUrl).startsWith('blob:')) {
    try { URL.revokeObjectURL(removed.previewUrl); } catch {}
  }
  if (mainImageIndex >= stagedImages.length) {
    mainImageIndex = Math.max(0, stagedImages.length - 1);
  }
  renderBundleStagedLists();
  syncBundleStageUI();
}

export function removeBundleDoc(idx) {
  if (idx < 0 || idx >= stagedDocs.length) return;
  stagedDocs.splice(idx, 1);
  renderBundleStagedLists();
  syncBundleStageUI();
}

export function backToBundleSources() {
  bundleStage = 'gather';
  syncBundleStageUI();
}

function parseUrlLines(raw) {
  return String(raw || '')
    .split(/[\s,]+/)
    .map(s => s.trim())
    .filter(s => /^https?:\/\//i.test(s));
}

async function buildSingleImageFormData(img, locId, provider) {
  const fd = new FormData();
  if (locId) fd.append('location_id', String(locId));
  if (provider) fd.append('provider', provider);
  if (img.kind === 'uploaded' && img.originalPath) {
    fd.append('photo_paths', img.originalPath);
  } else if (img.kind === 'file' && img.file) {
    const compressed = await compressImageFile(img.file);
    fd.append('files', compressed, img.name || compressed.name || 'image.jpg');
  }
  return fd;
}

async function buildBundleFormData(provider) {
  const fd = new FormData();
  const locId = document.getElementById('bundle-location-select')?.value;
  if (locId) fd.append('location_id', String(locId));
  const urlsVal = (document.getElementById('bundle-urls-input')?.value || '').trim();
  const textVal = (document.getElementById('bundle-text-input')?.value || '').trim();
  if (urlsVal) fd.append('urls', urlsVal);
  if (textVal) fd.append('pasted_text', textVal);
  if (provider) fd.append('provider', provider);

  for (const img of stagedImages) {
    if (img.kind === 'uploaded' && img.originalPath) {
      fd.append('photo_paths', img.originalPath);
    } else if (img.kind === 'file' && img.file) {
      const compressed = await compressImageFile(img.file);
      fd.append('files', compressed, img.name || compressed.name || 'image.jpg');
    }
  }
  for (const doc of stagedDocs) {
    if (doc.kind === 'file' && doc.file) {
      fd.append('files', doc.file, doc.filename || doc.file.name || 'document');
    }
  }
  return fd;
}

function applyServerSavedMedia(res) {
  if (Array.isArray(res?.saved_images) && res.saved_images.length > 0) {
    const prevMainName = stagedImages[mainImageIndex]?.name;
    revokeBundlePreviewUrls();
    stagedImages = res.saved_images.map(s => ({
      kind: 'uploaded',
      file: null,
      previewUrl: s.thumbnail_path || s.file_path,
      originalPath: s.file_path,
      thumbnailPath: s.thumbnail_path || null,
      name: s.filename || 'Image',
    }));
    const matchIdx = prevMainName ? stagedImages.findIndex(i => i.name === prevMainName) : -1;
    mainImageIndex = matchIdx >= 0 ? matchIdx : Math.min(mainImageIndex, Math.max(0, stagedImages.length - 1));
  }
  if (Array.isArray(res?.saved_documents) && res.saved_documents.length > 0) {
    const existingUploaded = stagedDocs.filter(d => d.kind === 'uploaded');
    const seen = new Set(existingUploaded.map(d => d.filePath));
    const merged = [...existingUploaded];
    for (const s of res.saved_documents) {
      if (s.file_path && !seen.has(s.file_path)) {
        seen.add(s.file_path);
        merged.push({
          kind: 'uploaded',
          file: null,
          filePath: s.file_path,
          filename: s.filename,
          attachmentType: s.attachment_type || 'document',
          sizeBytes: s.size_bytes || 0,
          title: s.title || null,
        });
      }
    }
    stagedDocs = merged;
  }
  renderBundleStagedLists();
}

async function runMultiItemScan(provider) {
  const banner = document.getElementById('bundle-scan-banner');
  const bannerText = document.getElementById('bundle-scan-banner-text');
  const gatherErr = document.getElementById('bundle-gather-error');
  const locId = document.getElementById('bundle-location-select')?.value;

  if (gatherErr) {
    gatherErr.style.display = 'none';
    gatherErr.textContent = '';
  }
  if (banner) banner.style.display = 'flex';

  return withSubmitLock('bundle-scan-btn', 'Scanning...', async () => {
    const results = [];
    let okCount = 0;
    try {
      for (let i = 0; i < stagedImages.length; i += 1) {
        const img = stagedImages[i];
        if (bannerText) {
          bannerText.textContent = `Scanning item ${i + 1} of ${stagedImages.length} with AI...`;
        }
        try {
          const fd = await buildSingleImageFormData(img, locId, provider);
          const res = await apiUpload('/api/v1/items/analyze-bundle', fd, 'AI scan failed.', {
            timeoutMs: BUNDLE_SCAN_TIMEOUT_MS,
          });
          const saved = Array.isArray(res?.saved_images) && res.saved_images[0] ? res.saved_images[0] : null;
          if (saved && saved.file_path) {
            const nextPreview = saved.thumbnail_path || saved.file_path;
            if (img.previewUrl && img.previewUrl !== nextPreview && String(img.previewUrl).startsWith('blob:')) {
              try { URL.revokeObjectURL(img.previewUrl); } catch {}
            }
            img.kind = 'uploaded';
            img.originalPath = saved.file_path;
            img.thumbnailPath = saved.thumbnail_path || img.thumbnailPath || null;
            img.previewUrl = nextPreview;
          }
          if (res.status === 'success' && (res.name || '').trim()) {
            okCount += 1;
            results.push({
              selected: true,
              imgIndex: i,
              previewUrl: img.previewUrl,
              originalPath: img.originalPath,
              thumbnailPath: img.thumbnailPath,
              name: res.name || '',
              category: res.category || '',
              quantity: res.quantity !== null && res.quantity !== undefined ? res.quantity : 1,
              unit: res.unit || 'pcs',
              part_number: res.part_number || '',
              tags: res.tags || '',
              specs: res.specs || '',
              use_case: res.use_case || '',
              setup_info: res.setup_info || '',
              status: 'ok',
              statusNote: '',
            });
          } else {
            results.push({
              selected: true,
              imgIndex: i,
              previewUrl: img.previewUrl,
              originalPath: img.originalPath,
              thumbnailPath: img.thumbnailPath,
              name: '',
              category: '',
              quantity: 1,
              unit: 'pcs',
              part_number: '',
              tags: '',
              specs: '',
              use_case: '',
              setup_info: '',
              status: 'warn',
              statusNote: res.message || 'AI could not identify this photo — enter a name manually.',
            });
          }
        } catch (err) {
          results.push({
            selected: true,
            imgIndex: i,
            previewUrl: img.previewUrl,
            originalPath: img.originalPath,
            thumbnailPath: img.thumbnailPath,
            name: '',
            category: '',
            quantity: 1,
            unit: 'pcs',
            part_number: '',
            tags: '',
            specs: '',
            use_case: '',
            setup_info: '',
            status: 'warn',
            statusNote: err.message || 'Scan failed — enter a name manually.',
          });
        }
      }

      multiReviewItems = results;
      bundleStage = 'review';
      renderMultiReviewList();
      syncBundleStageUI();
      const scrollBody = document.querySelector('#item-bundle-modal .modal-body-scroll');
      if (scrollBody) scrollBody.scrollTop = 0;
      showToast(`Scanned ${okCount} of ${results.length} items! Review and click Save.`);
    } finally {
      if (banner) banner.style.display = 'none';
    }
  });
}

export async function runItemBundleScan() {
  if (bundleImportMode === 'multi') {
    if (!stagedImages.length) {
      showToast('Add at least one photo first.', 'error');
      return;
    }
    const providerSelect = document.getElementById('bundle-vision-provider');
    let provider = providerSelect?.value || 'local';
    const readiness = await ensureVisionModelReady({
      provider,
      onSwitchProvider: (nextProv) => {
        if (providerSelect && nextProv) providerSelect.value = nextProv;
      },
      onRetry: () => runItemBundleScan(),
      onManual: () => skipBundleAiToManual(),
    });
    if (!readiness.ok) return;
    provider = readiness.provider;
    return runMultiItemScan(provider);
  }

  const urlsVal = (document.getElementById('bundle-urls-input')?.value || '').trim();
  const textVal = (document.getElementById('bundle-text-input')?.value || '').trim();
  if (!stagedImages.length && !stagedDocs.length && !urlsVal && !textVal) {
    showToast('Add at least one PDF, image, link, or copied text first.', 'error');
    return;
  }

  const providerSelect = document.getElementById('bundle-vision-provider');
  let provider = providerSelect?.value || 'local';
  const readiness = await ensureVisionModelReady({
    provider,
    onSwitchProvider: (nextProv) => {
      if (providerSelect && nextProv) providerSelect.value = nextProv;
    },
    onRetry: () => runItemBundleScan(),
    onManual: () => skipBundleAiToManual(),
  });
  if (!readiness.ok) return;
  provider = readiness.provider;

  const banner = document.getElementById('bundle-scan-banner');
  const bannerText = document.getElementById('bundle-scan-banner-text');
  const gatherErr = document.getElementById('bundle-gather-error');
  if (gatherErr) {
    gatherErr.style.display = 'none';
    gatherErr.textContent = '';
  }
  if (bannerText) bannerText.textContent = 'Scanning PDFs, images, links & text with AI...';
  if (banner) banner.style.display = 'flex';

  return withSubmitLock('bundle-scan-btn', 'Scanning...', async () => {
    try {
      const fd = await buildBundleFormData(provider);
      const res = await apiUpload('/api/v1/items/analyze-bundle', fd, 'AI scan failed.', {
        timeoutMs: BUNDLE_SCAN_TIMEOUT_MS,
      });
      applyServerSavedMedia(res);

      if (res.status !== 'success') {
        const errMsg = res.message || 'AI scan could not read these sources. Try another AI model or click Fill Manually.';
        if (gatherErr) {
          gatherErr.textContent = errMsg;
          gatherErr.style.display = 'block';
        }
        showToast(errMsg, 'error');
        return;
      }

      document.getElementById('bundle-item-name').value = res.name || '';
      document.getElementById('bundle-item-qty').value =
        res.quantity !== null && res.quantity !== undefined ? String(res.quantity) : '';
      document.getElementById('bundle-item-unit').value = res.unit || 'pcs';
      document.getElementById('bundle-item-category').value = res.category || '';
      document.getElementById('bundle-item-part').value = res.part_number || '';
      document.getElementById('bundle-item-tags').value = res.tags || '';
      document.getElementById('bundle-item-specs').value = res.specs || '';
      document.getElementById('bundle-item-usecase').value = res.use_case || '';
      document.getElementById('bundle-item-setup').value = res.setup_info || '';
      const linksList = Array.isArray(res.reference_links) && res.reference_links.length
        ? res.reference_links
        : parseUrlLines(urlsVal);
      document.getElementById('bundle-item-links').value = linksList.join('\n');

      const alertEl = document.getElementById('bundle-review-alert');
      if (alertEl) {
        const notes = [...(res.warnings || [])];
        if (notes.length > 0) {
          alertEl.textContent = notes.join(' ');
          alertEl.style.display = 'block';
        } else {
          alertEl.style.display = 'none';
        }
      }

      bundleStage = 'review';
      syncBundleStageUI();
      const scrollBody = document.querySelector('#item-bundle-modal .modal-body-scroll');
      if (scrollBody) scrollBody.scrollTop = 0;
      showToast('AI populated item details! Review and click Save 1 Item.');
    } catch (err) {
      const msg = err.message || 'Smart import scan failed.';
      if (gatherErr) {
        gatherErr.textContent = msg;
        gatherErr.style.display = 'block';
      }
      showToast(msg, 'error');
    } finally {
      if (banner) banner.style.display = 'none';
    }
  });
}

export async function skipBundleAiToManual() {
  if (bundleImportMode === 'multi') {
    if (!stagedImages.length) {
      showToast('Add at least one photo first.', 'error');
      return;
    }
    multiReviewItems = stagedImages.map((img, i) => ({
      selected: true,
      imgIndex: i,
      previewUrl: img.previewUrl,
      originalPath: img.originalPath || null,
      thumbnailPath: img.thumbnailPath || null,
      name: '',
      category: '',
      quantity: 1,
      unit: 'pcs',
      part_number: '',
      tags: '',
      specs: '',
      use_case: '',
      setup_info: '',
      status: 'manual',
      statusNote: '',
    }));
    bundleStage = 'review';
    renderMultiReviewList();
    syncBundleStageUI();
    return;
  }

  const urlsVal = (document.getElementById('bundle-urls-input')?.value || '').trim();
  const textVal = (document.getElementById('bundle-text-input')?.value || '').trim();
  if (textVal && !document.getElementById('bundle-item-setup').value.trim()) {
    document.getElementById('bundle-item-setup').value = textVal;
  }
  const links = parseUrlLines(urlsVal);
  if (links.length && !document.getElementById('bundle-item-links').value.trim()) {
    document.getElementById('bundle-item-links').value = links.join('\n');
  }
  bundleStage = 'review';
  syncBundleStageUI();
}

async function submitMultiItems() {
  const chosen = multiReviewItems.filter(it => it.selected);
  if (!chosen.length) {
    showToast('Select at least one item to save.', 'error');
    return;
  }
  const missingIdx = chosen.findIndex(it => !(it.name || '').trim());
  if (missingIdx >= 0) {
    showToast('Please enter a name for every selected item (or uncheck it).', 'error');
    const cardIdx = chosen[missingIdx].imgIndex;
    document.querySelector(`[data-multi-idx="${cardIdx}"][data-multi-field="name"]`)?.focus();
    return;
  }

  const locRaw = document.getElementById('bundle-location-select')?.value;
  const locationId = locRaw ? parseInt(locRaw, 10) : null;

  return withSubmitLock('bundle-save-btn', 'Saving...', async () => {
    const saveBtn = document.getElementById('bundle-save-btn');
    let savedCount = 0;
    try {
      for (let i = 0; i < chosen.length; i += 1) {
        const entry = chosen[i];
        if (saveBtn) saveBtn.textContent = `Saving ${i + 1} of ${chosen.length}...`;
        const srcImg = stagedImages[entry.imgIndex];
        let photoPath = entry.originalPath || srcImg?.originalPath || null;
        if (!photoPath && srcImg?.kind === 'file' && srcImg.file) {
          photoPath = await uploadPhotoAndGetPath(srcImg.file);
          srcImg.kind = 'uploaded';
          srcImg.originalPath = photoPath;
          entry.originalPath = photoPath;
        }
        const payload = {
          name: (entry.name || '').trim(),
          location_id: locationId,
          quantity: entry.quantity !== null && entry.quantity !== undefined ? entry.quantity : 1,
          unit: (entry.unit || '').trim() || 'pcs',
          category: (entry.category || '').trim() || null,
          serial_or_part_number: (entry.part_number || '').trim() || null,
          tags: (entry.tags || '').trim() || null,
          specs: (entry.specs || '').trim() || null,
          use_case: (entry.use_case || '').trim() || null,
          setup_info: (entry.setup_info || '').trim() || null,
          reference_links: [],
          main_photo_path: photoPath,
          image_paths: photoPath ? [photoPath] : [],
          documents: [],
        };
        await apiPost('/api/v1/items/from-bundle', payload, `Could not save "${payload.name}".`);
        savedCount += 1;
      }

      revokeBundlePreviewUrls();
      closeModal('item-bundle-modal', true);
      showToast(`Saved ${pluralize(savedCount, 'item')}!`);
      await loadAllData();
    } catch (err) {
      showToast(err.message || `Saved ${savedCount} items before an error occurred.`, 'error');
      if (savedCount > 0) await loadAllData();
    }
  });
}

export async function submitItemBundle() {
  if (bundleImportMode === 'multi') {
    return submitMultiItems();
  }

  const name = (document.getElementById('bundle-item-name')?.value || '').trim();
  if (!name) {
    showToast('Please enter an item name.', 'error');
    document.getElementById('bundle-item-name')?.focus();
    return;
  }

  return withSubmitLock('bundle-save-btn', 'Saving...', async () => {
    try {
      const imagePaths = [];
      for (let i = 0; i < stagedImages.length; i += 1) {
        const img = stagedImages[i];
        if (img.kind === 'uploaded' && img.originalPath) {
          imagePaths.push(img.originalPath);
        } else if (img.kind === 'file' && img.file) {
          const uploadedPath = await uploadPhotoAndGetPath(img.file);
          img.kind = 'uploaded';
          img.originalPath = uploadedPath;
          imagePaths.push(uploadedPath);
        }
      }
      const mainPhotoPath = imagePaths[mainImageIndex] || imagePaths[0] || null;

      const uploadedDocs = [];
      const pendingLocalDocs = [];
      for (const doc of stagedDocs) {
        if (doc.kind === 'uploaded' && doc.filePath) {
          uploadedDocs.push({
            file_path: doc.filePath,
            filename: doc.filename || null,
            title: doc.title || null,
          });
        } else if (doc.kind === 'file' && doc.file) {
          pendingLocalDocs.push(doc);
        }
      }

      const locRaw = document.getElementById('bundle-location-select')?.value;
      const qtyRaw = (document.getElementById('bundle-item-qty')?.value || '').trim();
      const quantity = qtyRaw === '' ? null : parseInt(qtyRaw, 10);

      const payload = {
        name,
        location_id: locRaw ? parseInt(locRaw, 10) : null,
        quantity: Number.isNaN(quantity) ? null : quantity,
        unit: (document.getElementById('bundle-item-unit')?.value || '').trim() || 'pcs',
        category: (document.getElementById('bundle-item-category')?.value || '').trim() || null,
        serial_or_part_number: (document.getElementById('bundle-item-part')?.value || '').trim() || null,
        tags: (document.getElementById('bundle-item-tags')?.value || '').trim() || null,
        specs: (document.getElementById('bundle-item-specs')?.value || '').trim() || null,
        use_case: (document.getElementById('bundle-item-usecase')?.value || '').trim() || null,
        setup_info: (document.getElementById('bundle-item-setup')?.value || '').trim() || null,
        reference_links: parseUrlLines(document.getElementById('bundle-item-links')?.value || ''),
        main_photo_path: mainPhotoPath,
        image_paths: imagePaths,
        documents: uploadedDocs,
      };

      const created = await apiPost('/api/v1/items/from-bundle', payload, 'Could not save item.');

      for (const doc of pendingLocalDocs) {
        const fd = new FormData();
        fd.append('file', doc.file, doc.filename || doc.file.name || 'document');
        if (doc.title) fd.append('title', doc.title);
        await apiUpload(`/api/v1/items/${created.id}/attachments`, fd, 'Could not attach document.');
      }

      revokeBundlePreviewUrls();
      closeModal('item-bundle-modal', true);
      showToast(`Saved "${created.name}"!`);
      await loadAllData();
      if (created && created.id) {
        navToItem(created.id, true);
      }
    } catch (err) {
      showToast(err.message || 'Could not save item.', 'error');
    }
  });
}
