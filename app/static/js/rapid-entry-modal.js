/**
 * Snap & Batch Entry Modal (2-Step Progressive Disclosure: Capture -> Review & Save)
 */
import { apiGet, apiPost, apiUpload } from './api.js';
import { createSubBoxFromDetectedRow } from './box-actions.js';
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
import { openDesktopFilePickerDirect, openLocationPhoneCaptureModal, requestPhotoForInput, registerDesktopPhotoHandler } from './phone-capture.js';
import { compressImageFile, uploadPhotoAndGetPath } from './photo-compress.js';
import {
  ensureSubtreeItemsLoaded,
  formatHumanPath,
  getLocType,
  isUnknownPlaceholder,
  loadAllData,
  populateLocationDropdowns,
  state
} from './state.js';
import { markModalClean, showScanAbortPrompt } from './unsaved-guard.js';
import { ensureVisionModelReady } from './vision-guard.js';
import { expandSubBox } from './views-shared.js';

const AI_SCAN_TIMEOUT_MS = 130000;

// ============================================================================
// 4. SNAP & BATCH ENTRY MODAL (2-Step Progressive Disclosure)
// ============================================================================
let rapidSelectedFiles = [];
let rapidAssortmentSpotPhotoFile = null;
let rapidPdfFile = null;
let rapidSourceAttachment = null;
let rapidRemotePhotoPath = null;
let rapidPhotoId = null;
let rapidPhotoIds = [];
let rapidSessionUploadedPhotoIds = [];
let rapidPreviewUrls = [];
let rapidScannedPhotoUrl = null;
let rapidPreviewUrl = null;
let rapidVisionMeta = null;
let rapidDetectedItems = [];
let rapidSaveMode = 'separate';
let rapidUserPickedSaveMode = false;
let rapidAiMessage = '';
let rapidAutoScanNextPick = false;
let rapidManualMode = false;
let rapidLlmMode = false;
let rapidLocationPickerExpanded = false;
let rapidIsScanning = false;
let rapidOpenSeq = 0;
let rapidScanController = null;

function abortRapidAiScan() {
  if (rapidScanController) {
    try { rapidScanController.abort(); } catch { }
    rapidScanController = null;
  }
  rapidIsScanning = false;
  const rapidModal = document.getElementById('drawer-rapid-entry-modal');
  if (rapidModal && rapidModal.dataset) {
    rapidModal.dataset.scanning = 'false';
  }
}

registerModalForceCloseHook('drawer-rapid-entry-modal', () => {
  abortRapidAiScan();
  revokeRapidBlobUrls();
  rapidPreviewUrls = [];
});

export function renderRapidPhotoPreviews(urls, activeIndex = -1) {
  const wrap = document.getElementById('rapid-photo-preview-wrap');
  if (!wrap) return;
  const cleanUrls = (urls || []).map(u => sanitizePhotoUrl(u) || (String(u || '').startsWith('blob:') ? u : '')).filter(Boolean);
  if (!cleanUrls.length) {
    wrap.style.display = 'none';
    wrap.classList.remove('is-multi');
    wrap.innerHTML = '<img id="rapid-photo-preview" src="" alt="Preview">';
    return;
  }
  wrap.style.display = cleanUrls.length > 1 ? 'flex' : 'block';
  wrap.classList.toggle('is-multi', cleanUrls.length > 1);
  wrap.innerHTML = cleanUrls.map((url, idx) => `
    <img${idx === 0 ? ' id="rapid-photo-preview"' : ''} src="${escapeHtml(url)}" alt="Preview ${idx + 1}" class="${idx === activeIndex ? 'is-scanning' : ''}">
  `).join('');
}

function updateVisionStatusUI() {
  const select = document.getElementById('rapid-vision-provider');
  const statusEl = document.getElementById('rapid-vision-status');
  const modelInput = document.getElementById('rapid-vision-model');
  const quietBtn = document.getElementById('rapid-quiet-ai-btn');
  if (!select || !statusEl) return;

  const provider = select.value || 'local';
  const privacyNote = document.getElementById('rapid-vision-privacy-note');
  if (privacyNote) {
    privacyNote.hidden = !(provider === 'gemini' || provider === 'openai');
  }
  const info = rapidVisionMeta?.providers?.[provider];
  if (!info) {
    statusEl.textContent = 'Ready';
    statusEl.className = 'ai-provider-pill';
    if (quietBtn) quietBtn.textContent = 'AI: Auto';
    return;
  }
  if (modelInput && !modelInput.value) {
    modelInput.placeholder = info.model ? `Default: ${info.model}` : 'Model name (optional)';
  }
  if (info.available) {
    statusEl.textContent = provider === 'local' ? `Ollama ready (${info.model})` : `API key ready (${info.model})`;
    statusEl.className = 'ai-provider-pill ready';
    if (quietBtn) {
      const label = provider === 'local' ? 'Local AI' : (provider === 'gemini' ? 'Gemini' : 'OpenAI');
      quietBtn.textContent = `AI: ${label} ready`;
    }
  } else {
    statusEl.textContent = provider === 'local'
      ? 'Ollama not running'
      : 'Not set up yet';
    statusEl.className = 'ai-provider-pill warn';
    if (quietBtn) quietBtn.textContent = 'AI: Set up';
  }
}

export function onVisionProviderChange() {
  const modelInput = document.getElementById('rapid-vision-model');
  if (modelInput) modelInput.value = '';
  updateVisionStatusUI();
}

async function loadVisionProviderStatus() {
  const statusEl = document.getElementById('rapid-vision-status');
  if (statusEl) {
    statusEl.textContent = 'Checking AI scanner…';
    statusEl.className = 'ai-provider-pill';
  }
  try {
    rapidVisionMeta = await apiGet('/api/v1/photos/vision-providers');
    const select = document.getElementById('rapid-vision-provider');
    if (select && rapidVisionMeta?.default_provider) {
      select.value = rapidVisionMeta.default_provider;
    }
  } catch {
    rapidVisionMeta = null;
  }
  updateVisionStatusUI();
}

function normalizeItemTokens(name) {
  const stopWords = new Set(['a', 'an', 'the', 'with', 'and', 'for', 'of', 'in', 'on']);
  const cleaned = String(name || '')
    .toLowerCase()
    .replace(/^\s*\d+\s*x?\s+/i, '')
    .replace(/(\d+(?:\.\d+)?)\s+(uf|nf|pf|mf|f|v|kv|mv|a|ma|ua|w|mw|kw|ohm|kohm|mohm|hz|khz|mhz|ghz|mm|cm|pcs|pc)\b/gi, '$1$2')
    .replace(/[^a-z0-9.\s]/g, ' ')
    .trim();
  const tokens = cleaned
    .split(/\s+/)
    .map(w => w.replace(/^\.+|\.+$/g, ''))
    .filter(w => w && !stopWords.has(w))
    .map(w => (w.length > 3 && w.endsWith('s') && !w.endsWith('ss') ? w.slice(0, -1) : w));
  return Array.from(new Set(tokens));
}

function areLikelyDuplicateItemNames(nameA, nameB) {
  const tokensA = normalizeItemTokens(nameA);
  const tokensB = normalizeItemTokens(nameB);
  if (!tokensA.length || !tokensB.length) return false;
  if (tokensA.length === tokensB.length && tokensA.every((t, i) => t === tokensB[i])) return true;

  const numTokensA = tokensA.filter(t => /\d/.test(t)).sort();
  const numTokensB = tokensB.filter(t => /\d/.test(t)).sort();
  if (numTokensA.length > 0 && numTokensB.length > 0) {
    if (
      numTokensA.length !== numTokensB.length
      || !numTokensA.every((t, i) => t === numTokensB[i])
    ) {
      return false;
    }
    const wordTokensA = tokensA.filter(t => !/\d/.test(t));
    const wordTokensB = tokensB.filter(t => !/\d/.test(t));
    if (!wordTokensA.length || !wordTokensB.length) return true;
    const [smallerW, largerW] = wordTokensA.length <= wordTokensB.length
      ? [wordTokensA, new Set(wordTokensB)]
      : [wordTokensB, new Set(wordTokensA)];
    return smallerW.every(w => largerW.has(w));
  }

  const setA = new Set(tokensA);
  const setB = new Set(tokensB);
  const [smaller, larger] = setA.size <= setB.size ? [setA, setB] : [setB, setA];
  let overlap = 0;
  for (const t of smaller) {
    if (larger.has(t)) overlap += 1;
  }
  if (smaller.size >= 2 && overlap === smaller.size) return true;
  return false;
}

function syncRapidLocationUI() {
  const locSelect = document.getElementById('rapid-location-select');
  const pillBar = document.getElementById('rapid-location-pill-bar');
  const pillName = document.getElementById('rapid-location-pill-name');
  const locField = document.getElementById('rapid-location-field');
  const existingBtn = document.getElementById('rapid-existing-photos-btn');

  const locId = parseInt(locSelect?.value, 10) || null;
  const loc = locId ? state.locationMap.get(locId) : null;

  if (loc && !rapidLocationPickerExpanded) {
    if (pillName) pillName.textContent = formatHumanPath(loc.full_path || loc.name);
    if (pillBar) pillBar.style.display = 'flex';
    if (locField) locField.style.display = 'none';
  } else {
    if (pillBar) pillBar.style.display = 'none';
    if (locField) locField.style.display = '';
  }

  if (existingBtn) {
    const savedPhotos = Array.isArray(loc?.photos) ? loc.photos : [];
    if (savedPhotos.length > 0) {
      existingBtn.style.display = 'inline-flex';
      existingBtn.textContent = savedPhotos.length > 1
        ? `Or scan ${savedPhotos.length} existing photos`
        : 'Or scan existing photo';
    } else {
      existingBtn.style.display = 'none';
    }
  }

  const roomPlacementField = document.getElementById('rapid-room-placement-field');
  if (roomPlacementField) {
    const ltype = loc ? getLocType(loc) : '';
    const isSpace = ltype === 'room' || ltype === 'site';
    roomPlacementField.style.display = (isSpace && rapidSaveMode === 'separate') ? '' : 'none';
  }
}

function syncRapidStageUI() {
  const textVal = (document.getElementById('rapid-items-text')?.value || '').trim();
  const hasPhotos = Boolean(
    rapidPreviewUrls.length > 0
    || rapidSelectedFiles.length > 0
    || rapidPdfFile
    || rapidSourceAttachment
    || rapidRemotePhotoPath
    || rapidPhotoId
  );
  const isReview = Boolean(
    rapidManualMode
    || rapidIsScanning
    || rapidDetectedItems.length > 0
    || rapidAiMessage
    || hasPhotos
    || textVal
  );

  const stageCapture = document.getElementById('rapid-stage-capture');
  const stageLlm = document.getElementById('rapid-stage-llm');
  const stageReview = document.getElementById('rapid-stage-review');
  const showLlmStage = Boolean(rapidLlmMode && !isReview);
  if (stageCapture) stageCapture.style.display = (isReview || showLlmStage) ? 'none' : 'flex';
  if (stageLlm) stageLlm.style.display = showLlmStage ? 'flex' : 'none';
  if (stageReview) stageReview.style.display = isReview ? 'flex' : 'none';

  const titleEl = document.getElementById('rapid-modal-title');
  const subtitleEl = document.getElementById('rapid-modal-subtitle');
  if (titleEl && subtitleEl) {
    if (showLlmStage) {
      titleEl.textContent = 'Paste a list from Gemini / ChatGPT';
      subtitleEl.textContent = 'Copy the prompt, send it with your photo, then paste the reply';
    } else {
      titleEl.textContent = 'Scan with Camera';
      subtitleEl.textContent = 'Snap or upload a photo — AI lists the items for you';
    }
  }

  const photoStrip = document.getElementById('rapid-photo-strip');
  if (photoStrip) photoStrip.style.display = hasPhotos ? 'flex' : 'none';

  const scanBanner = document.getElementById('rapid-scanning-banner');
  if (scanBanner) scanBanner.style.display = rapidIsScanning ? 'flex' : 'none';

  const rapidModal = document.getElementById('drawer-rapid-entry-modal');
  if (rapidModal && rapidModal.dataset) {
    rapidModal.dataset.scanning = rapidIsScanning ? 'true' : 'false';
  }

  const submitBtn = document.getElementById('rapid-submit-btn');
  if (submitBtn) submitBtn.style.display = isReview ? '' : 'none';

  syncRapidLocationUI();
}

export function toggleRapidLocationPicker() {
  rapidLocationPickerExpanded = true;
  syncRapidLocationUI();
  document.getElementById('rapid-location-select')?.focus();
}

export function handleRapidLocationChange() {
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  if (locId) {
    rapidLocationPickerExpanded = false;
  }
  syncRapidLocationUI();
  if (rapidDetectedItems.length > 0) {
    renderRapidAiResults(rapidDetectedItems, rapidAiMessage, locId);
  }
}

export function openRapidManualMode() {
  rapidLlmMode = false;
  rapidManualMode = true;
  syncRapidStageUI();
  document.getElementById('rapid-add-part-input')?.focus();
}

export function openRapidLlmMode() {
  rapidLlmMode = true;
  rapidManualMode = false;
  refreshLlmPromptPreview();
  syncRapidStageUI();
  document.getElementById('rapid-llm-json-input')?.focus();
}

export function closeRapidLlmMode() {
  rapidLlmMode = false;
  syncRapidStageUI();
}

export async function scanExistingLocationPhotos() {
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  if (!locId) {
    showToast('Please choose a bin or drawer first.', 'error');
    return;
  }
  const loc = state.locationMap.get(locId);
  const savedPhotos = Array.isArray(loc?.photos) ? loc.photos : [];
  if (!savedPhotos.length) {
    showToast('No saved photos on this location yet.', 'info');
    return;
  }
  revokeRapidBlobUrls();
  rapidPhotoIds = savedPhotos.map(p => Number(p.id)).filter(Boolean);
  rapidPhotoId = rapidPhotoIds[0] || null;
  rapidPreviewUrls = savedPhotos.map(p => sanitizePhotoUrl(p.photo_path || '')).filter(Boolean);
  rapidScannedPhotoUrl = rapidPreviewUrls[0] || null;
  const filenameEl = document.getElementById('rapid-photo-filename');
  if (filenameEl) {
    filenameEl.textContent = rapidPhotoIds.length > 1
      ? `Using ${rapidPhotoIds.length} photos`
      : 'Using saved photo';
  }
  renderRapidPhotoPreviews(rapidPreviewUrls);
  syncRapidStageUI();
  await runRapidAiScan();
}

export function toggleRapidAdvancedOptions() {
  const detailsEl = document.getElementById('rapid-advanced-details');
  if (!detailsEl) return;
  detailsEl.open = !detailsEl.open;
  if (detailsEl.open) {
    detailsEl.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
}

export function syncRapidSubmitButtonLabel() {
  const btn = document.getElementById('rapid-submit-btn');
  const includedCount = rapidDetectedItems.filter(
    it => it && it.included !== false && String(it.name || '').trim()
  ).length;

  if (includedCount < 2 && !rapidUserPickedSaveMode && rapidSaveMode !== 'separate') {
    setRapidSaveMode('separate', false);
    return;
  }

  const saveModeBox = document.getElementById('rapid-save-mode-box');
  if (saveModeBox) {
    saveModeBox.style.display = (rapidIsScanning || includedCount >= 2 || rapidSaveMode === 'box' || rapidSaveMode === 'assortment') ? '' : 'none';
  }
  const sepBtn = document.getElementById('rapid-mode-separate');
  if (sepBtn) {
    sepBtn.textContent = includedCount >= 2 ? `Individual (${includedCount} items)` : 'Individual items';
  }

  if (btn) {
    const hasOnlyPhoto = includedCount === 0
      && !(document.getElementById('rapid-items-text')?.value || '').trim()
      && (rapidSelectedFiles.length > 0 || Boolean(rapidRemotePhotoPath) || Boolean(rapidPhotoId));

    if (rapidSaveMode === 'box') {
      btn.textContent = includedCount > 0 ? `Save Box / Kit (${includedCount} items)` : 'Save Box / Kit';
    } else if (rapidSaveMode === 'assortment') {
      btn.textContent = includedCount > 0 ? `Save Checklist (${includedCount} items)` : 'Save Checklist';
    } else if (includedCount > 0) {
      btn.textContent = `Save ${pluralize(includedCount, 'item')}`;
    } else if (hasOnlyPhoto) {
      btn.textContent = 'Save photo';
    } else {
      btn.textContent = 'Save items';
    }
  }
  syncRapidStageUI();
}

export function setRapidSaveMode(mode, explicit = true) {
  rapidSaveMode = (mode === 'box' || mode === 'assortment') ? mode : 'separate';
  if (explicit) rapidUserPickedSaveMode = true;

  const modalTitle = document.getElementById('rapid-modal-title');
  const modalSub = document.getElementById('rapid-modal-subtitle');
  if (modalTitle) {
    modalTitle.textContent = rapidSaveMode === 'box' ? 'Scan a Box / Kit' : 'Scan with Camera';
  }
  if (modalSub) {
    modalSub.textContent = rapidSaveMode === 'box'
      ? 'Saves your photos as 1 Box / Kit and crops each item inside'
      : 'Snap or upload a photo — AI lists the items for you';
  }

  const sepBtn = document.getElementById('rapid-mode-separate');
  const boxBtn = document.getElementById('rapid-mode-box');
  const kitBtn = document.getElementById('rapid-mode-assortment');
  const fieldsWrap = document.getElementById('rapid-assortment-fields');
  const nameLabel = document.getElementById('rapid-assortment-name-label');
  const hintEl = document.getElementById('rapid-save-mode-hint');

  if (sepBtn) sepBtn.classList.toggle('active', rapidSaveMode === 'separate');
  if (boxBtn) boxBtn.classList.toggle('active', rapidSaveMode === 'box');
  if (kitBtn) kitBtn.classList.toggle('active', rapidSaveMode === 'assortment');
  if (fieldsWrap) fieldsWrap.style.display = (rapidSaveMode === 'box' || rapidSaveMode === 'assortment') ? 'flex' : 'none';
  const labelWrap = document.getElementById('rapid-assortment-label-wrap');
  if (labelWrap) labelWrap.style.display = rapidSaveMode === 'box' ? 'flex' : 'none';
  const placementWrap = document.getElementById('rapid-assortment-placement-wrap');
  if (placementWrap) placementWrap.style.display = rapidSaveMode === 'box' ? 'flex' : 'none';
  if (nameLabel) {
    nameLabel.textContent = rapidSaveMode === 'box' ? 'Box / container / kit name' : 'Checklist item name';
  }
  if (hintEl) {
    if (rapidSaveMode === 'box') {
      hintEl.textContent = 'Each checked item is saved inside this Box / Kit with its cropped photo.';
    } else if (rapidSaveMode === 'assortment') {
      hintEl.textContent = 'Saves 1 grouped checklist item (e.g., Assorted Tools or Fastener Kit) with a searchable, editable contents list.';
    } else {
      hintEl.textContent = 'Saves each checked item individually in this location.';
    }
  }
  syncRapidSubmitButtonLabel();
}

export function parseJsonInventoryInput(rawText) {
  let cleaned = String(rawText || '').trim();
  if (!cleaned) return null;
  const fenceMatch = cleaned.match(/```(?:json)?\s*([\s\S]*?)```/i);
  if (fenceMatch) cleaned = fenceMatch[1].trim();
  if (!cleaned.startsWith('{') && !cleaned.startsWith('[')) return null;

  let parsed;
  try {
    parsed = JSON.parse(cleaned);
  } catch {
    return null;
  }

  let groupName = null;
  let groupCategory = null;
  let rawItems = [];
  if (Array.isArray(parsed)) {
    rawItems = parsed;
  } else if (parsed && typeof parsed === 'object') {
    groupName = String(parsed.suggested_group_name || parsed.group_name || parsed.box_name || '').trim() || null;
    groupCategory = String(parsed.suggested_category || parsed.category || '').trim() || null;
    if (Array.isArray(parsed.items)) rawItems = parsed.items;
  }

  const items = [];
  for (const row of rawItems) {
    if (!row || typeof row !== 'object') continue;
    const name = String(row.name || '').trim();
    if (!name) continue;
    const rawTags = Array.isArray(row.tags)
      ? row.tags.map(t => String(t).trim()).filter(Boolean)
      : (typeof row.tags === 'string' ? row.tags.split(',').map(t => t.trim()).filter(Boolean) : []);
    const cond = String(row.condition || '').trim().toLowerCase();
    const validCond = ['new', 'good', 'worn', 'broken', 'missing_parts'].includes(cond) ? cond : null;
    items.push({
      name: name.slice(0, 160),
      part_number: String(row.part_number || row.serial_or_part_number || '').trim().slice(0, 120) || null,
      category: String(row.category || groupCategory || '').trim().slice(0, 80) || null,
      estimated_qty: Math.max(1, parseInt(row.estimated_qty ?? row.quantity ?? 1, 10) || 1),
      brief_specs: String(row.brief_specs || row.description || '').trim().slice(0, 2000) || null,
      condition: validCond,
      tags: rawTags.length ? rawTags : null,
      _manual: true,
    });
  }
  if (!items.length) return null;
  return { groupName, groupCategory, items };
}

export function buildLlmInventoryPrompt() {
  const expectedVal = parseInt(document.getElementById('rapid-expected-count')?.value || '', 10);
  const countLine = expectedVal > 0
    ? `- There are ${expectedVal} distinct item types/values here. List all ${expectedVal} without skipping or merging.\n`
    : '';
  return (
    `List every distinct item/value/compartment from the attached photo(s) as JSON for my inventory app.

Rules:
- Put ONE entry in "items" for each distinct value or compartment (never collapse a kit into 1 item).
${countLine}- Only include part numbers, values, or specs you can clearly read.
- Reply with ONLY valid JSON matching this schema (all fields optional except "name"):
{
  "suggested_group_name": "Box or kit name (optional)",
  "suggested_category": "Category (e.g. Electrolytic Capacitors)",
  "items": [
    {
      "name": "Item name with value/rating (e.g. 10uF 25V Electrolytic Capacitor)",
      "part_number": "Part or value code (e.g. 10uF 25V, L7824)",
      "category": "Category",
      "estimated_qty": 10,
      "brief_specs": "Size, voltage, package, or notes",
      "condition": "new | good | worn | broken | missing_parts",
      "tags": ["optional", "tags"]
    }
  ]
}`
  );
}

export function refreshLlmPromptPreview() {
  const preview = document.getElementById('rapid-llm-prompt-preview');
  if (preview) preview.value = buildLlmInventoryPrompt();
}

export async function copyLlmInventoryPrompt() {
  const promptText = buildLlmInventoryPrompt();
  refreshLlmPromptPreview();
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(promptText);
      showToast('Prompt copied! Paste it + your photo into Gemini or ChatGPT.');
      return;
    }
  } catch {
    // Fall through to non-blocking select/copy fallback.
  }
  const preview = document.getElementById('rapid-llm-prompt-preview');
  const details = preview?.closest?.('details');
  if (details) details.open = true;
  if (preview) {
    preview.focus?.();
    if (typeof preview.select === 'function') {
      preview.select();
    } else if (typeof window !== 'undefined' && typeof window.getSelection === 'function') {
      const sel = window.getSelection();
      sel?.selectAllChildren?.(preview);
    }
  }
  let copiedLegacy = false;
  try {
    copiedLegacy = Boolean(typeof document !== 'undefined' && document.execCommand && document.execCommand('copy'));
  } catch {
    copiedLegacy = false;
  }
  if (copiedLegacy) {
    showToast('Prompt copied! Paste it + your photo into Gemini or ChatGPT.');
  } else {
    showToast('Prompt selected below — press Ctrl+C (or tap Copy) to copy.');
  }
}

export function importLlmJsonToRapidList() {
  const textarea = document.getElementById('rapid-llm-json-input');
  const raw = (textarea?.value || '').trim();
  if (!raw) {
    showToast('Paste the reply from Gemini or ChatGPT first.', 'error');
    textarea?.focus();
    return;
  }
  const jsonResult = parseJsonInventoryInput(raw);
  if (!jsonResult || !jsonResult.items.length) {
    showToast('Could not read any items from that reply. Make sure you pasted the full reply from Gemini or ChatGPT.', 'error');
    textarea?.focus();
    return;
  }

  const assortmentInput = document.getElementById('rapid-assortment-name');
  if (assortmentInput && !assortmentInput.value.trim() && jsonResult.groupName) {
    assortmentInput.value = jsonResult.groupName;
  }
  const catInput = document.getElementById('rapid-category-input');
  if (catInput && !catInput.value.trim() && jsonResult.groupCategory) {
    catInput.value = jsonResult.groupCategory;
  }

  const beforeLen = rapidDetectedItems.length;
  rapidDetectedItems = mergeDetectedItems([...rapidDetectedItems, ...jsonResult.items]);
  const collapsedDupes = Math.max(0, (beforeLen + jsonResult.items.length) - rapidDetectedItems.length);
  if (textarea) textarea.value = '';
  rapidLlmMode = false;
  rapidManualMode = true;

  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  const targetLoc = locId ? state.locationMap.get(locId) : null;
  const targetIsAlreadyBox = ['box', 'kit'].includes(getLocType(targetLoc));
  if (!rapidUserPickedSaveMode && jsonResult.groupName && rapidDetectedItems.length >= 2 && !targetIsAlreadyBox) {
    setRapidSaveMode('box', false);
  }

  markModalDirty('drawer-rapid-entry-modal');
  const dupNote = collapsedDupes > 0 ? ` (${collapsedDupes} duplicate${collapsedDupes === 1 ? '' : 's'} merged)` : '';
  renderRapidAiResults(
    rapidDetectedItems,
    `Loaded ${pluralize(rapidDetectedItems.length, 'item')}${dupNote}`,
    locId
  );
  syncRapidStageUI();
  showToast(`Loaded ${pluralize(jsonResult.items.length, 'item')}!`);
}

function parseManualPartEntries(rawText) {
  const jsonResult = parseJsonInventoryInput(rawText);
  if (jsonResult) {
    const assortmentInput = document.getElementById('rapid-assortment-name');
    if (assortmentInput && !assortmentInput.value.trim() && jsonResult.groupName) {
      assortmentInput.value = jsonResult.groupName;
    }
    const catInput = document.getElementById('rapid-category-input');
    if (catInput && !catInput.value.trim() && jsonResult.groupCategory) {
      catInput.value = jsonResult.groupCategory;
    }
    return jsonResult.items;
  }

  const raw = String(rawText || '').trim();
  if (!raw) return [];
  const chunks = raw.includes('\n')
    ? raw.split(/\r?\n/)
    : raw.split(',');

  const parsed = [];
  for (const chunk of chunks) {
    let line = chunk.trim().replace(/^(?:\d+[\.\)]\s*|[-*•]\s*)/, '').trim();
    if (!line) continue;

    let qty = 1;
    const qtyMatch = line.match(/^(\d+)\s*[xX]\s+(.*)$/);
    if (qtyMatch) {
      qty = Math.max(1, parseInt(qtyMatch[1], 10) || 1);
      line = qtyMatch[2].trim();
    } else {
      const unitMatch = line.match(/^(\d+)\s+(?:pcs|pieces|sets?|kits?|packs?|rolls?|boxes?)\s+(.*)$/i);
      if (unitMatch) {
        qty = Math.max(1, parseInt(unitMatch[1], 10) || 1);
        line = unitMatch[2].trim();
      }
    }

    let briefSpecs = '';
    if (line.includes(' — ')) {
      const [head, tail] = line.split(' — ', 2);
      if (head.trim()) {
        line = head.trim();
        briefSpecs = (tail || '').trim();
      }
    }

    let partNumber = '';
    const bracketMatch = line.match(/\[([^\]]+)\]\s*$/);
    if (bracketMatch) {
      partNumber = bracketMatch[1].trim();
      line = line.slice(0, bracketMatch.index).trim();
    }

    if (line) {
      parsed.push({
        name: line.slice(0, 160),
        part_number: partNumber.slice(0, 120) || null,
        category: null,
        estimated_qty: qty,
        brief_specs: briefSpecs.slice(0, 200) || null,
        included: true,
        _manual: true,
      });
    }
  }
  return parsed;
}

export function handleRapidAddPartKeydown(e) {
  if (e && e.key === 'Enter') {
    e.preventDefault();
    addPartToRapidList();
  }
}

export function handleRapidAddPartPaste(e) {
  const text = e?.clipboardData?.getData ? e.clipboardData.getData('text') : '';
  const trimmed = String(text || '').trim();
  const looksLikeJson = trimmed.startsWith('{') || trimmed.startsWith('[') || trimmed.startsWith('```');
  if (text && (looksLikeJson || /[\r\n]/.test(text))) {
    e.preventDefault();
    const input = document.getElementById('rapid-add-part-input');
    const prefix = (!looksLikeJson && input?.value) ? `${input.value}\n` : '';
    if (input) input.value = '';
    const added = addPartToRapidList(`${prefix}${text}`);
    if (looksLikeJson && added > 0) {
      showToast(`Imported ${pluralize(added, 'item')}!`);
    }
  }
}

export function addPartToRapidList(rawOverride = null) {
  const input = document.getElementById('rapid-add-part-input');
  const hasStringOverride = typeof rawOverride === 'string';
  const raw = hasStringOverride ? rawOverride : (input?.value || '');
  const entries = parseManualPartEntries(raw);
  if (!entries.length) {
    if (!hasStringOverride) {
      showToast('Type an item name or paste a list first.', 'error');
      input?.focus();
    }
    return 0;
  }

  const beforeLen = rapidDetectedItems.length;
  rapidDetectedItems = mergeDetectedItems([...rapidDetectedItems, ...entries]);
  const addedCount = Math.max(0, rapidDetectedItems.length - beforeLen);
  if (!hasStringOverride && input) {
    input.value = '';
  }
  markModalDirty('drawer-rapid-entry-modal');
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  renderRapidAiResults(
    rapidDetectedItems,
    rapidAiMessage || `Parts list (${pluralize(rapidDetectedItems.length, 'part')})`,
    locId
  );
  if (!hasStringOverride && input) {
    input.focus();
  }
  return addedCount || entries.length;
}

export function toggleRapidDetectedItem(idx, checked) {
  const item = rapidDetectedItems[Number(idx)];
  if (!item) return;
  item.included = Boolean(checked);
  markModalDirty('drawer-rapid-entry-modal');
  syncRapidSubmitButtonLabel();
}

export function toggleRapidItemAsBox(idx) {
  const item = rapidDetectedItems[Number(idx)];
  if (!item) return;
  item.save_as_box = !item.save_as_box;
  if (item.save_as_box) item.included = true;
  markModalDirty('drawer-rapid-entry-modal');
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  renderRapidAiResults(rapidDetectedItems, rapidAiMessage, locId);
}

export function toggleAllRapidDetectedItems(checked) {
  const flag = Boolean(checked);
  for (const item of rapidDetectedItems) {
    if (item) item.included = flag;
  }
  markModalDirty('drawer-rapid-entry-modal');
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  renderRapidAiResults(rapidDetectedItems, rapidAiMessage, locId);
}

export function clearRapidAiCrops() {
  for (const item of rapidDetectedItems) {
    if (item) {
      item.crop_photo_path = null;
      item._photoPath = null;
    }
  }
  markModalDirty('drawer-rapid-entry-modal');
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  renderRapidAiResults(rapidDetectedItems, rapidAiMessage, locId);
  showToast('Cleared AI crops — items will use the drawer/box photo instead.');
}

export function toggleRapidItemDetails(idx) {
  const item = rapidDetectedItems[Number(idx)];
  if (!item) return;
  item._expanded = !item._expanded;
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  renderRapidAiResults(rapidDetectedItems, rapidAiMessage, locId);
}

export function updateRapidDetectedItemField(idx, field, value) {
  const item = rapidDetectedItems[Number(idx)];
  if (!item) return;
  if (field === 'estimated_qty') {
    const n = parseInt(value, 10);
    item.estimated_qty = Number.isFinite(n) && n >= 1 ? n : 1;
  } else if (field === 'name') {
    item.name = String(value || '');
  } else if (field === 'part_number') {
    item.part_number = String(value || '').trim() || null;
  } else if (field === 'brief_specs') {
    item.brief_specs = String(value || '').trim() || null;
  } else if (field === 'category') {
    item.category = String(value || '').trim() || null;
  } else if (field === 'box_label') {
    item.box_label = String(value || '').trim().slice(0, 40) || null;
  }
  markModalDirty('drawer-rapid-entry-modal');
  syncRapidSubmitButtonLabel();
}

export function removeRapidDetectedItem(idx) {
  const index = Number(idx);
  if (index < 0 || index >= rapidDetectedItems.length) return;
  rapidDetectedItems.splice(index, 1);
  markModalDirty('drawer-rapid-entry-modal');
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  renderRapidAiResults(
    rapidDetectedItems,
    rapidDetectedItems.length ? (rapidAiMessage || `Parts list (${pluralize(rapidDetectedItems.length, 'part')})`) : 'All parts removed from list. Add parts below or re-scan.',
    locId
  );
}

function renderRapidAiResults(items, message, locId = null) {
  const box = document.getElementById('rapid-ai-results');
  if (!box) return;
  rapidDetectedItems = items || [];
  rapidAiMessage = message || '';

  if (!rapidDetectedItems.length) {
    box.style.display = message ? 'block' : 'none';
    box.innerHTML = message
      ? `<p class="ai-results-msg">${escapeHtml(message)}</p>`
      : '';
    syncRapidSubmitButtonLabel();
    return;
  }

  const targetLocId = locId || parseInt(document.getElementById('rapid-location-select')?.value, 10) || null;
  if (targetLocId && rapidSaveMode === 'separate') {
    const locNode = state.locationMap.get(Number(targetLocId));
    const expectedCount = typeof locNode?.item_count === 'number' ? locNode.item_count : null;
    const cachedCount = state.items.filter(it => Number(it.location_id) === Number(targetLocId)).length;
    if (expectedCount !== null && expectedCount > cachedCount && !items._wimsDupChecked) {
      void ensureSubtreeItemsLoaded(targetLocId).then(() => {
        const tagged = (items || []).slice();
        tagged._wimsDupChecked = true;
        renderRapidAiResults(tagged, message, targetLocId);
      }).catch(() => {});
    }
  }
  const existingInBin = (targetLocId && rapidSaveMode === 'separate')
    ? state.items.filter(it => Number(it.location_id) === Number(targetLocId))
    : [];

  const isDupInBin = (it) => {
    if (!existingInBin.length) return false;
    const partKey = normalizePartKey(it.part_number);
    return existingInBin.some(ex => {
      if (partKey && normalizePartKey(ex.serial_or_part_number) === partKey) return true;
      return areLikelyDuplicateItemNames(ex.name, it.name);
    });
  };

  let dupInBoxCount = 0;
  const fromAsyncDupCheck = Boolean(items && items._wimsDupChecked);
  for (const it of rapidDetectedItems) {
    const already = isDupInBin(it);
    if (already) dupInBoxCount += 1;
    if (it && (it.included === undefined || (fromAsyncDupCheck && already))) {
      it.included = !already;
    }
  }

  const baseMessage = message || `Items list (${pluralize(rapidDetectedItems.length, 'item')})`;
  const boxDupSummary = existingInBin.length > 0
    ? (dupInBoxCount > 0
      ? ` · ${dupInBoxCount} already here (unchecked)`
      : ' · 0 already here')
    : '';

  box.style.display = 'block';
  if (rapidDetectedItems.length > 0) {
    markModalDirty('drawer-rapid-entry-modal');
  }
  const hasAnyCrop = rapidDetectedItems.some(it => it && it.crop_photo_path);
  box.innerHTML = `
    <div class="ai-results-header">
      <span>${escapeHtml(`${baseMessage}${boxDupSummary}`)}</span>
      <div style="display: flex; gap: 0.35rem; flex-wrap: wrap;">
        ${hasAnyCrop ? `<button type="button" class="btn btn-secondary btn-xs" data-action="clearRapidAiCrops" title="Remove AI crop thumbnails if boxes were misaligned">Clear crops</button>` : ''}
        <button type="button" class="btn btn-secondary btn-xs" data-action="toggleAllRapidDetectedItems" ${dataArgsAttr([true])}>Select all</button>
        <button type="button" class="btn btn-secondary btn-xs" data-action="toggleAllRapidDetectedItems" ${dataArgsAttr([false])}>Deselect all</button>
      </div>
    </div>
    <div class="ai-results-list">
      ${rapidDetectedItems.map((it, idx) => {
    const alreadyInBin = isDupInBin(it);
    const itemThumb = sanitizePhotoUrl(it.crop_photo_path || it._photoPath || '');
    const isChecked = it.included !== false;
    const isBox = Boolean(it.save_as_box) && rapidSaveMode === 'separate';
    const isExpanded = Boolean(it._expanded);
    const hasExtra = Boolean(it.part_number || it.brief_specs);
    return `
        <div class="ai-detected-row ai-editable-row ${isBox ? 'ai-row-is-box' : ''}">
          <input
            type="checkbox"
            class="ai-detected-chk"
            data-idx="${idx}"
            aria-label="Include ${escapeHtml(it.name || `item ${idx + 1}`)}"
            ${isChecked ? 'checked' : ''}
            data-change-action="toggleRapidDetectedItem"
            ${dataArgsAttr([idx, { $ref: 'checked' }], 'data-change-args')}
            style="margin-top: 0.42rem;"
          >
          ${itemThumb ? `<img src="${escapeHtml(itemThumb)}" alt="${escapeHtml(it.name || 'Part')}" class="ai-editable-thumb" loading="lazy">` : ''}
          <div class="ai-editable-fields">
            <div class="ai-editable-top">
              <input
                type="text"
                class="ai-edit-input ai-edit-name"
                value="${escapeHtml(it.name || '')}"
                placeholder="${isBox ? 'Box / container name' : 'Part or item name'}"
                aria-label="Part name"
                data-input-action="updateRapidDetectedItemField"
                ${dataArgsAttr([idx, 'name', { $ref: 'value' }], 'data-input-args')}
              >
              ${alreadyInBin ? `<span class="drawer-badge-count" title="Already in this container — check to add anyway">Already here</span>` : ''}
              ${!isBox ? `
                <div class="ai-edit-qty-wrap" title="Quantity">
                  <span class="ai-edit-qty-prefix">×</span>
                  <input
                    type="number"
                    class="ai-edit-input ai-edit-qty"
                    min="1"
                    max="1000000"
                    value="${Math.max(1, Number(it.estimated_qty || 1))}"
                    aria-label="Quantity"
                    data-input-action="updateRapidDetectedItemField"
                    ${dataArgsAttr([idx, 'estimated_qty', { $ref: 'value' }], 'data-input-args')}
                  >
                </div>
              ` : ''}
              ${rapidSaveMode === 'separate' ? `
                <button
                  type="button"
                  class="ai-box-toggle-btn ${isBox ? 'active' : ''}"
                  title="Convert this entry into an openable Box / Container using its photo"
                  data-action="toggleRapidItemAsBox"
                  ${dataArgsAttr([idx])}
                >${isBox ? '📦 Box' : '→ Box'}</button>
              ` : ''}
              <button
                type="button"
                class="ai-edit-more-btn ${isExpanded ? 'active' : ''}"
                title="${isExpanded ? 'Hide part # and specs' : 'Edit part # or specs'}"
                aria-label="Toggle part details"
                data-action="toggleRapidItemDetails"
                ${dataArgsAttr([idx])}
              >⋯</button>
              <button
                type="button"
                class="ai-edit-del-btn"
                title="Remove item"
                aria-label="Remove item"
                data-action="removeRapidDetectedItem"
                ${dataArgsAttr([idx])}
              >×</button>
            </div>
            ${isBox ? `
              <div class="ai-box-meta-row">
                <span class="ai-box-badge">Saves as Box / Container inside this drawer (using this photo)</span>
                <input
                  type="text"
                  class="ai-edit-input ai-box-label-input"
                  value="${escapeHtml(it.box_label || '')}"
                  maxlength="40"
                  placeholder="Label (e.g. M2)"
                  aria-label="Box label"
                  data-input-action="updateRapidDetectedItemField"
                  ${dataArgsAttr([idx, 'box_label', { $ref: 'value' }], 'data-input-args')}
                >
              </div>
            ` : ''}
            ${isExpanded ? `
              <div class="ai-editable-sub">
                <input
                  type="text"
                  class="ai-edit-input ai-edit-partno"
                  value="${escapeHtml(it.part_number || '')}"
                  placeholder="Part # / value (e.g. 2N2222, 10kΩ)"
                  aria-label="Part number or value"
                  data-input-action="updateRapidDetectedItemField"
                  ${dataArgsAttr([idx, 'part_number', { $ref: 'value' }], 'data-input-args')}
                >
                <input
                  type="text"
                  class="ai-edit-input ai-edit-specs"
                  value="${escapeHtml(it.brief_specs || '')}"
                  placeholder="Specs / notes (optional)"
                  aria-label="Specs or notes"
                  data-input-action="updateRapidDetectedItemField"
                  ${dataArgsAttr([idx, 'brief_specs', { $ref: 'value' }], 'data-input-args')}
                >
              </div>
            ` : (hasExtra ? `
              <button type="button" class="ai-row-specs-pill" data-action="toggleRapidItemDetails" ${dataArgsAttr([idx])} title="Click to edit part # or specs">
                ${it.part_number ? `<span class="ai-row-partno-tag">${escapeHtml(it.part_number)}</span>` : ''}
                ${it.brief_specs ? `<span class="ai-row-specs-text">${escapeHtml(it.brief_specs)}</span>` : ''}
                <span class="ai-row-edit-hint">Edit</span>
              </button>
            ` : '')}
          </div>
        </div>
      `;
  }).join('')}
    </div>
  `;
  syncRapidSubmitButtonLabel();
}

export async function saveDetectedItemsDirect() {
  return submitRapidEntry();
}

export function applyDetectedItemsToText() {
  const checks = Array.from(document.querySelectorAll('.ai-detected-chk:checked'));
  const textarea = document.getElementById('rapid-items-text');
  const existingLines = textarea
    ? textarea.value.split(/\r?\n/).map(l => l.trim()).filter(Boolean)
    : [];

  const lines = [];
  let skippedDupes = 0;
  for (const chk of checks) {
    const idx = Number(chk.dataset.idx);
    const it = rapidDetectedItems[idx];
    if (!it || !String(it.name || '').trim()) continue;
    const alreadyListed = existingLines.some(line => areLikelyDuplicateItemNames(line, it.name))
      || lines.some(line => areLikelyDuplicateItemNames(line, it.name));
    if (alreadyListed) {
      skippedDupes += 1;
      continue;
    }
    const qty = Math.max(1, Number(it.estimated_qty || 1));
    const head = qty > 1 ? `${qty}x ${it.name.trim()}` : it.name.trim();
    const specs = it.brief_specs ? ` — ${String(it.brief_specs).trim()}` : '';
    lines.push(`${head}${specs}`);
  }
  if (!lines.length) {
    showToast(
      skippedDupes > 0 ? 'All selected items are already in the list.' : 'Select at least one detected item.',
      skippedDupes > 0 ? 'info' : 'error'
    );
    return;
  }
  if (textarea) {
    const existing = textarea.value.trim();
    textarea.value = existing ? `${existing}\n${lines.join('\n')}` : lines.join('\n');
  }
  const catInput = document.getElementById('rapid-category-input');
  if (catInput && !catInput.value.trim()) {
    const firstCat = rapidDetectedItems.find(it => it.category)?.category;
    if (firstCat) catInput.value = firstCat;
  }
  const dupeNote = skippedDupes > 0 ? ` (${skippedDupes} duplicate skipped)` : '';
  showToast(`Copied ${pluralize(lines.length, 'item')} to list${dupeNote}.`);
}

function normalizePartKey(val) {
  return String(val || '').toLowerCase().replace(/[^a-z0-9]/g, '');
}

function mergeDetectedItems(items) {
  const merged = [];
  for (const raw of items) {
    const name = String(raw?.name || '').trim();
    if (!name) continue;
    const qty = Math.max(1, Number(raw.estimated_qty || 1));
    const preferredPhoto = raw.crop_photo_path || raw._photoPath || null;
    const rawPartKey = normalizePartKey(raw.part_number);
    const existing = merged.find(item => {
      if (rawPartKey && normalizePartKey(item.part_number) === rawPartKey) return true;
      return areLikelyDuplicateItemNames(item.name, name);
    });
    if (!existing) {
      merged.push({ ...raw, name, estimated_qty: qty, _photoPath: preferredPhoto });
      continue;
    }
    if (normalizeItemTokens(name).length > normalizeItemTokens(existing.name).length) {
      existing.name = name;
    }
    existing.estimated_qty = Math.max(existing.estimated_qty, qty);
    if (!existing.part_number && raw.part_number) existing.part_number = raw.part_number;
    if (!existing.category && raw.category) existing.category = raw.category;
    if (!existing.condition && raw.condition) existing.condition = raw.condition;
    if ((!existing.tags || !existing.tags.length) && Array.isArray(raw.tags) && raw.tags.length) existing.tags = raw.tags;
    if (raw.brief_specs && (!existing.brief_specs || raw.brief_specs.length > existing.brief_specs.length)) {
      existing.brief_specs = raw.brief_specs;
    }
    if (raw.crop_photo_path && !existing.crop_photo_path) {
      existing.crop_photo_path = raw.crop_photo_path;
      existing._photoPath = raw.crop_photo_path;
    } else if (!existing._photoPath && preferredPhoto) {
      existing._photoPath = preferredPhoto;
    }
  }
  return merged;
}

export function revokeRapidBlobUrls() {
  for (const url of rapidPreviewUrls) {
    if (typeof url === 'string' && url.startsWith('blob:')) {
      try { URL.revokeObjectURL(url); } catch { }
    }
  }
  if (rapidPreviewUrl && typeof rapidPreviewUrl === 'string' && rapidPreviewUrl.startsWith('blob:') && !rapidPreviewUrls.includes(rapidPreviewUrl)) {
    try { URL.revokeObjectURL(rapidPreviewUrl); } catch { }
  }
  rapidPreviewUrl = null;
}

export function markModalDirty(modalId) {
  const modal = document.getElementById(modalId);
  if (modal && modal.classList.contains('open')) {
    modal.dataset.dirty = 'true';
  }
}

export async function openRapidEntryModal(defaultLocationId = null, options = {}) {
  if (defaultLocationId && typeof defaultLocationId === 'object') defaultLocationId = null;
  if (!options || typeof options !== 'object' || typeof options.preventDefault === 'function' || typeof options.nodeType === 'number') {
    options = {};
  }
  abortRapidAiScan();
  populateLocationDropdowns();
  revokeRapidBlobUrls();
  rapidSelectedFiles = [];
  rapidRemotePhotoPath = null;
  rapidDetectedItems = [];
  rapidAiMessage = '';
  rapidManualMode = Boolean(options.manual);
  rapidLlmMode = Boolean(options.openLlmPanel);
  rapidIsScanning = false;
  rapidLocationPickerExpanded = !defaultLocationId;
  rapidSessionUploadedPhotoIds = Array.isArray(options.sessionPhotoIds)
    ? options.sessionPhotoIds.map(Number).filter(Boolean)
    : [];

  const detailsEl = document.getElementById('rapid-advanced-details');
  if (detailsEl) detailsEl.open = false;
  const llmInput = document.getElementById('rapid-llm-json-input');
  if (llmInput) llmInput.value = '';
  const expectedInput = document.getElementById('rapid-expected-count');
  if (expectedInput) expectedInput.value = '';
  refreshLlmPromptPreview();

  const optIds = Array.isArray(options.photoIds) ? options.photoIds.map(Number).filter(Boolean) : [];
  rapidPdfFile = options.pdfFile || null;
  rapidSourceAttachment = null;
  const hasExplicitPhotos = Boolean(optIds.length > 0 || options.photoId || options.photoUrl || options.autoScan);
  const defaultLoc = defaultLocationId ? state.locationMap.get(Number(defaultLocationId)) : null;
  const savedPhotos = Array.isArray(defaultLoc?.photos) ? defaultLoc.photos : [];

  if (optIds.length > 0) {
    rapidPhotoIds = optIds;
    rapidPhotoId = optIds[0];
  } else if (options.photoId) {
    rapidPhotoIds = [Number(options.photoId)];
    rapidPhotoId = Number(options.photoId);
  } else if (options.autoScan && savedPhotos.length > 0) {
    rapidPhotoIds = savedPhotos.map(p => Number(p.id)).filter(Boolean);
    rapidPhotoId = rapidPhotoIds[0] || null;
  } else {
    rapidPhotoIds = [];
    rapidPhotoId = null;
  }

  if (hasExplicitPhotos) {
    const photoUrlMap = new Map(savedPhotos.map(p => [Number(p.id), p.photo_path]));
    const drawerPreviewUrls = rapidPhotoIds.length > 0
      ? rapidPhotoIds.map(id => photoUrlMap.get(id)).filter(Boolean)
      : [];
    const fallbackPhotoUrl = savedPhotos[0]?.photo_path || defaultLoc?.container_photo || '';
    const safeExistingUrl = sanitizePhotoUrl(options.photoUrl || drawerPreviewUrls[0] || fallbackPhotoUrl);
    rapidPreviewUrls = drawerPreviewUrls.length > 0
      ? drawerPreviewUrls
      : (safeExistingUrl ? [safeExistingUrl] : []);
    rapidScannedPhotoUrl = safeExistingUrl || null;
  } else {
    rapidPreviewUrls = [];
    rapidScannedPhotoUrl = null;
  }

  const locSelect = document.getElementById('rapid-location-select');
  if (locSelect && defaultLocationId) {
    locSelect.value = String(defaultLocationId);
  }

  const fileInput = document.getElementById('rapid-photo-input');
  if (fileInput) fileInput.value = '';
  const pdfInput = document.getElementById('rapid-pdf-input');
  if (pdfInput) pdfInput.value = '';

  const addPartInput = document.getElementById('rapid-add-part-input');
  if (addPartInput) addPartInput.value = '';

  const assortmentNameInput = document.getElementById('rapid-assortment-name');
  if (assortmentNameInput) assortmentNameInput.value = options.initialBoxName ? String(options.initialBoxName) : '';
  const assortmentLabelInput = document.getElementById('rapid-assortment-label');
  if (assortmentLabelInput) assortmentLabelInput.value = options.initialBoxLabel ? String(options.initialBoxLabel) : '';
  const assortmentPlacementInput = document.getElementById('rapid-assortment-placement');
  if (assortmentPlacementInput) assortmentPlacementInput.value = options.initialBoxPlacement ? String(options.initialBoxPlacement) : '';
  rapidAssortmentSpotPhotoFile = null;
  const spotPhotoInput = document.getElementById('rapid-assortment-spot-photo');
  if (spotPhotoInput) spotPhotoInput.value = '';
  const spotPhotoLabel = document.getElementById('rapid-assortment-spot-photo-label');
  if (spotPhotoLabel) spotPhotoLabel.textContent = 'Photo of where it sits (optional)';
  const roomPlacementInput = document.getElementById('rapid-room-placement');
  if (roomPlacementInput) roomPlacementInput.value = options.initialPlacement ? String(options.initialPlacement) : '';

  const resultsBox = document.getElementById('rapid-ai-results');
  if (resultsBox) {
    resultsBox.style.display = 'none';
    resultsBox.innerHTML = '';
  }

  const filenameEl = document.getElementById('rapid-photo-filename');
  if (rapidPdfFile) {
    if (filenameEl) filenameEl.textContent = `PDF: ${rapidPdfFile.name} (will attach on save)`;
    renderRapidPhotoPreviews([]);
  } else if (rapidPreviewUrls.length > 0) {
    if (filenameEl) {
      filenameEl.textContent = rapidPhotoIds.length > 1
        ? `Using ${rapidPhotoIds.length} photos`
        : 'Using selected photo';
    }
    renderRapidPhotoPreviews(rapidPreviewUrls);
  } else {
    if (filenameEl) filenameEl.textContent = 'No photo selected';
    renderRapidPhotoPreviews([]);
  }

  const itemsTextEl = document.getElementById('rapid-items-text');
  if (itemsTextEl) itemsTextEl.value = '';
  const catInputEl = document.getElementById('rapid-category-input');
  if (catInputEl) catInputEl.value = '';

  rapidUserPickedSaveMode = Boolean(options.saveMode);
  setRapidSaveMode(options.saveMode || 'separate', Boolean(options.saveMode));
  markModalClean('drawer-rapid-entry-modal');
  document.getElementById('drawer-rapid-entry-modal')?.classList.add('open');

  const openSeq = ++rapidOpenSeq;
  await loadVisionProviderStatus();
  const stillOpen = openSeq === rapidOpenSeq
    && document.getElementById('drawer-rapid-entry-modal')?.classList.contains('open');
  if (stillOpen && options.autoScan && (rapidPdfFile || rapidPhotoIds.length > 0 || rapidScannedPhotoUrl)) {
    await runRapidAiScan();
  }
}

export function triggerRapidPhotoInput() {
  rapidAutoScanNextPick = false;
  openDesktopFilePickerDirect('rapid-photo-input');
}

export function triggerRapidPhotoAndScan() {
  rapidAutoScanNextPick = true;
  openDesktopFilePickerDirect('rapid-photo-input');
}

export function triggerRapidPdfAndScan() {
  const input = document.getElementById('rapid-pdf-input');
  if (input) input.click();
}

export function handleRapidPdfSelected(e) {
  const file = e.target?.files?.[0];
  if (e.target) e.target.value = '';
  if (!file) return;
  rapidPdfFile = file;
  rapidSourceAttachment = null;
  const filenameEl = document.getElementById('rapid-photo-filename');
  if (filenameEl) filenameEl.textContent = `PDF: ${file.name} (will attach on save)`;
  markModalDirty('drawer-rapid-entry-modal');
  syncRapidStageUI();
  syncRapidSubmitButtonLabel();
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10);
  if (locId) {
    runRapidAiScan();
  }
}

export function startRapidPhoneCapture() {
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10);
  if (!locId) {
    showToast('Please choose a bin or drawer first.', 'error');
    rapidLocationPickerExpanded = true;
    syncRapidLocationUI();
    return;
  }
  const loc = state.locationMap.get(locId);
  const isBoxAlready = Boolean(loc && ['box', 'kit'].includes(String(loc.location_type || '').toLowerCase()));
  openLocationPhoneCaptureModal({
    locationId: locId,
    locationName: loc ? loc.name : 'Drawer',
    defaultMode: isBoxAlready ? 'separate' : 'box',
    onDone: async ({ photos, shouldScan, saveMode, userPickedMode }) => {
      await loadAllData();
      if (photos && photos.length > 0) {
        revokeRapidBlobUrls();
        const coverPhoto = photos[0];
        const safeUrl = sanitizePhotoUrl(coverPhoto.original_path || '');
        const updatedLoc = state.locationMap.get(locId);
        const savedList = Array.isArray(updatedLoc?.photos) ? updatedLoc.photos : [];
        const capturedPaths = new Set(photos.map(p => p.original_path).filter(Boolean));
        const matchedIds = savedList
          .filter(p => capturedPaths.has(p.photo_path))
          .map(p => Number(p.id))
          .filter(Boolean);
        rapidPhotoIds = matchedIds.length > 0
          ? matchedIds
          : savedList.slice(0, photos.length).map(p => Number(p.id)).filter(Boolean);
        rapidPhotoId = rapidPhotoIds[0] || null;
        rapidSessionUploadedPhotoIds = [...rapidPhotoIds];

        if (safeUrl) {
          rapidScannedPhotoUrl = safeUrl;
          rapidRemotePhotoPath = rapidPhotoIds.length > 0 ? null : safeUrl;
          rapidSelectedFiles = [];
          rapidPreviewUrls = photos.map(p => sanitizePhotoUrl(p.original_path || '')).filter(Boolean);
          if (!rapidPreviewUrls.length) rapidPreviewUrls = [safeUrl];
          const filenameEl = document.getElementById('rapid-photo-filename');
          if (filenameEl) filenameEl.textContent = `${photos.length} photo(s) from phone`;
          renderRapidPhotoPreviews(rapidPreviewUrls);
        }
        if (saveMode && !isBoxAlready) {
          setRapidSaveMode(saveMode, Boolean(userPickedMode));
        }
        syncRapidStageUI();
        if (shouldScan) {
          await runRapidAiScan();
        }
      }
    },
  });
}

export function handleRapidSpotPhotoSelected(e) {
  const file = e?.target?.files?.[0] || null;
  rapidAssortmentSpotPhotoFile = file;
  const label = document.getElementById('rapid-assortment-spot-photo-label');
  if (label) label.textContent = file ? file.name : 'Photo of where it sits (optional)';
  if (file) markModalDirty('drawer-rapid-entry-modal');
}

export function handleRapidPhotoSelected(e) {
  const files = Array.from(e.target.files || []).filter(Boolean);
  const shouldAutoScan = rapidAutoScanNextPick;
  rapidAutoScanNextPick = false;
  if (!files.length) return;
  revokeRapidBlobUrls();
  rapidSelectedFiles = files;
  rapidRemotePhotoPath = null;
  rapidPhotoId = null;
  rapidPhotoIds = [];
  rapidPreviewUrls = files.map(f => URL.createObjectURL(f));
  rapidPreviewUrl = rapidPreviewUrls[0] || null;
  const filenameEl = document.getElementById('rapid-photo-filename');
  if (filenameEl) {
    filenameEl.textContent = files.length === 1
      ? files[0].name
      : `${files.length} photos selected`;
  }
  renderRapidPhotoPreviews(rapidPreviewUrls);
  markModalDirty('drawer-rapid-entry-modal');
  syncRapidSubmitButtonLabel();
  if (shouldAutoScan) {
    const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10);
    if (locId) {
      runRapidAiScan();
    }
  }
}

export async function runRapidAiScan() {
  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10);
  if (!locId) {
    showToast('Please choose a bin or drawer first.', 'error');
    rapidLocationPickerExpanded = true;
    syncRapidLocationUI();
    return;
  }

  const providerSelect = document.getElementById('rapid-vision-provider');
  let provider = providerSelect?.value || 'local';
  const readiness = await ensureVisionModelReady({
    provider,
    onSwitchProvider: (nextProv) => {
      if (providerSelect && nextProv) {
        providerSelect.value = nextProv;
        onVisionProviderChange();
      }
    },
    onRetry: () => runRapidAiScan(),
    onManual: () => {
      rapidManualMode = true;
      syncRapidStageUI();
      document.getElementById('rapid-add-part-input')?.focus();
    },
  });
  if (!readiness.ok) {
    if (readiness.meta) {
      rapidVisionMeta = readiness.meta;
      updateVisionStatusUI();
    }
    return;
  }
  provider = readiness.provider;
  const model = document.getElementById('rapid-vision-model')?.value.trim() || '';
  const scanBtn = document.getElementById('rapid-ai-scan-btn');
  const scanBannerText = document.getElementById('rapid-scanning-text');

  if (rapidIsScanning) return;
  const scanController = new AbortController();
  rapidScanController = scanController;
  rapidIsScanning = true;
  if (scanBannerText) scanBannerText.textContent = rapidPdfFile ? 'Reading PDF and extracting items...' : 'Scanning photo for items...';
  syncRapidStageUI();

  return withSubmitLock('rapid-ai-scan-btn', 'Scanning...', async () => {
    try {
      const priorItems = rapidDetectedItems.filter(it => it && String(it.name || '').trim());
      const expectedCountRaw = parseInt(document.getElementById('rapid-expected-count')?.value || '', 10);
      const expectedCount = expectedCountRaw > 0 ? expectedCountRaw : null;
      const collectedItems = [];
      let successCount = 0;
      let totalScanned = 0;
      let lastMessage = '';
      let lastFailureMessage = '';
      let suggestedGroupName = '';
      let suggestedCategory = '';

      if (!rapidSelectedFiles.length && !rapidPhotoIds.length && rapidRemotePhotoPath) {
        const attached = await apiPost(
          `/api/v1/locations/${locId}/photos/attach`,
          { photo_path: rapidRemotePhotoPath, photo_type: 'container' },
          'Could not attach phone photo.',
          { signal: scanController.signal }
        );
        if (scanController.signal.aborted) return;
        await loadAllData();
        rapidScannedPhotoUrl = rapidRemotePhotoPath;
        rapidRemotePhotoPath = null;
        if (attached && attached.id) {
          rapidPhotoIds = [Number(attached.id)];
          rapidPhotoId = Number(attached.id);
        }
      }

      if (rapidPdfFile) {
        totalScanned = 1;
        const pdfToScan = rapidPdfFile;
        const fd = new FormData();
        fd.append('provider', provider);
        if (model) fd.append('model', model);
        if (expectedCount) fd.append('expected_count', String(expectedCount));
        fd.append('file', pdfToScan);

        const data = await apiUpload(
          `/api/v1/locations/${locId}/analyze-pdf`,
          fd,
          'PDF AI scan failed.',
          { timeoutMs: AI_SCAN_TIMEOUT_MS, signal: scanController.signal }
        );
        if (scanController.signal.aborted) return;
        rapidPdfFile = null;
        if (data.source_attachment_path) {
          const baseTitle = String(data.source_attachment_filename || pdfToScan.name || '')
            .replace(/\.pdf$/i, '')
            .replace(/[_-]+/g, ' ')
            .trim();
          rapidSourceAttachment = {
            path: data.source_attachment_path,
            filename: data.source_attachment_filename || pdfToScan.name || 'document.pdf',
            title: baseTitle || null,
          };
          const filenameEl = document.getElementById('rapid-photo-filename');
          if (filenameEl) {
            filenameEl.textContent = `PDF ready: ${rapidSourceAttachment.filename} (will attach to saved item)`;
          }
        }
        lastMessage = data.message || lastMessage;
        if (data.status === 'success') {
          successCount += 1;
          if (!suggestedGroupName && data.suggested_group_name) suggestedGroupName = String(data.suggested_group_name).trim();
          if (!suggestedCategory && data.suggested_category) suggestedCategory = String(data.suggested_category).trim();
          for (const it of data.items || []) collectedItems.push(it);
        } else if (data.message) {
          lastFailureMessage = data.message;
        }
      } else if (rapidSelectedFiles.length > 0) {
        const filesToScan = [...rapidSelectedFiles];
        totalScanned = filesToScan.length;
        let idx = 0;
        for (const file of filesToScan) {
          if (scanController.signal.aborted) return;
          idx += 1;
          if (totalScanned > 1) {
            if (scanBtn) scanBtn.textContent = `Scanning ${idx}/${totalScanned}...`;
            if (scanBannerText) scanBannerText.textContent = `Scanning photo ${idx} of ${totalScanned}...`;
          }
          if (rapidPreviewUrls.length > 1) renderRapidPhotoPreviews(rapidPreviewUrls, idx - 1);
          const fd = new FormData();
          fd.append('provider', provider);
          if (model) fd.append('model', model);
          if (expectedCount) fd.append('expected_count', String(expectedCount));
          const compressed = await compressImageFile(file);
          if (scanController.signal.aborted) return;
          fd.append('file', compressed);

          const data = await apiUpload(
            `/api/v1/locations/${locId}/analyze-photo`,
            fd,
            'AI scan failed.',
            { timeoutMs: AI_SCAN_TIMEOUT_MS, signal: scanController.signal }
          );
          if (scanController.signal.aborted) return;
          rapidSelectedFiles.shift();
          lastMessage = data.message || lastMessage;
          if (data.status === 'success') {
            successCount += 1;
            if (!suggestedGroupName && data.suggested_group_name) suggestedGroupName = String(data.suggested_group_name).trim();
            if (!suggestedCategory && data.suggested_category) suggestedCategory = String(data.suggested_category).trim();
            for (const it of data.items || []) collectedItems.push(it);
          } else if (data.message) {
            lastFailureMessage = data.message;
          }
        }
        await loadAllData();
        if (scanController.signal.aborted) return;
        const updatedLoc = state.locationMap.get(locId);
        const savedPhotos = Array.isArray(updatedLoc?.photos) ? updatedLoc.photos : [];
        if (savedPhotos.length > 0) {
          revokeRapidBlobUrls();
          rapidPhotoIds = savedPhotos.slice(0, totalScanned).map(p => Number(p.id)).filter(Boolean);
          rapidPhotoId = rapidPhotoIds[0] || null;
          rapidSessionUploadedPhotoIds = [...rapidPhotoIds];
          rapidScannedPhotoUrl = savedPhotos[0].photo_path || rapidScannedPhotoUrl;
          rapidPreviewUrls = savedPhotos.slice(0, totalScanned).map(p => p.photo_path).filter(Boolean);
        }
      } else if (rapidPhotoIds.length > 0) {
        const loc = state.locationMap.get(locId);
        const photoMap = new Map((loc?.photos || []).map(p => [Number(p.id), p.photo_path]));
        totalScanned = rapidPhotoIds.length;
        let idx = 0;
        for (const pid of rapidPhotoIds) {
          if (scanController.signal.aborted) return;
          idx += 1;
          if (totalScanned > 1) {
            if (scanBtn) scanBtn.textContent = `Scanning ${idx}/${totalScanned}...`;
            if (scanBannerText) scanBannerText.textContent = `Scanning photo ${idx} of ${totalScanned}...`;
          }
          if (rapidPreviewUrls.length > 1) renderRapidPhotoPreviews(rapidPreviewUrls, idx - 1);
          const fd = new FormData();
          fd.append('provider', provider);
          if (model) fd.append('model', model);
          if (expectedCount) fd.append('expected_count', String(expectedCount));
          fd.append('photo_id', String(pid));

          const data = await apiUpload(
            `/api/v1/locations/${locId}/analyze-photo`,
            fd,
            'AI scan failed.',
            { timeoutMs: AI_SCAN_TIMEOUT_MS, signal: scanController.signal }
          );
          if (scanController.signal.aborted) return;
          lastMessage = data.message || lastMessage;
          if (data.status === 'success') {
            successCount += 1;
            if (!suggestedGroupName && data.suggested_group_name) suggestedGroupName = String(data.suggested_group_name).trim();
            if (!suggestedCategory && data.suggested_category) suggestedCategory = String(data.suggested_category).trim();
            const photoPath = photoMap.get(Number(pid)) || rapidScannedPhotoUrl || null;
            for (const it of data.items || []) {
              const bestPhoto = it.crop_photo_path || photoPath;
              collectedItems.push(bestPhoto ? { ...it, _photoPath: bestPhoto } : it);
            }
          } else if (data.message) {
            lastFailureMessage = data.message;
          }
        }
      } else {
        totalScanned = 1;
        const fd = new FormData();
        fd.append('provider', provider);
        if (model) fd.append('model', model);
        if (expectedCount) fd.append('expected_count', String(expectedCount));
        const data = await apiUpload(
          `/api/v1/locations/${locId}/analyze-photo`,
          fd,
          'AI scan failed.',
          { timeoutMs: AI_SCAN_TIMEOUT_MS, signal: scanController.signal }
        );
        if (scanController.signal.aborted) return;
        lastMessage = data.message || '';
        if (data.status === 'success') {
          successCount = 1;
          if (data.suggested_group_name) suggestedGroupName = String(data.suggested_group_name).trim();
          if (data.suggested_category) suggestedCategory = String(data.suggested_category).trim();
          for (const it of data.items || []) collectedItems.push(it);
        } else if (data.message) {
          lastFailureMessage = data.message;
        }
      }

      if (scanController.signal.aborted) return;
      if (rapidPreviewUrls.length > 1) renderRapidPhotoPreviews(rapidPreviewUrls, -1);

      const mergedAiItems = mergeDetectedItems(collectedItems);
      const combinedItems = mergeDetectedItems([...priorItems, ...mergedAiItems]);

      const assortmentInput = document.getElementById('rapid-assortment-name');
      if (assortmentInput && !assortmentInput.value.trim() && suggestedGroupName) {
        assortmentInput.value = suggestedGroupName;
      }
      const targetLoc = state.locationMap.get(locId);
      const targetIsAlreadyBox = ['box', 'kit'].includes(getLocType(targetLoc));
      if (!rapidUserPickedSaveMode && suggestedGroupName && combinedItems.length >= 2 && !targetIsAlreadyBox) {
        setRapidSaveMode('box', false);
      }
      const catInput = document.getElementById('rapid-category-input');
      if (catInput && !catInput.value.trim()) {
        const autoCat = suggestedCategory || mergedAiItems.find(it => it.category)?.category || '';
        if (autoCat) catInput.value = autoCat;
      }

      const failedCount = totalScanned - successCount;
      let summaryMsg = totalScanned > 1
        ? `Scanned ${successCount}/${totalScanned} photos — ${pluralize(combinedItems.length, 'unique item')}.`
        : (lastMessage || lastFailureMessage);
      if (expectedCount && combinedItems.length < expectedCount) {
        summaryMsg = `Found ${combinedItems.length} of ${expectedCount} expected item types — add another photo or paste a list below.`;
      }
      if (totalScanned > 1 && failedCount > 0 && successCount > 0) {
        summaryMsg += ` (${failedCount} failed${lastFailureMessage ? `: ${lastFailureMessage}` : ''})`;
      }

      if (rapidScanController === scanController) {
        rapidScanController = null;
      }
      rapidIsScanning = false;
      renderRapidAiResults(
        combinedItems,
        successCount === 0 && lastFailureMessage ? lastFailureMessage : summaryMsg,
        locId
      );
      document.getElementById('rapid-ai-results')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

      if (successCount === 0) {
        showToast(lastFailureMessage || 'No items found in this photo.', 'error');
      } else if (failedCount > 0) {
        showToast(`Scanned ${successCount}/${totalScanned} photos (${failedCount} failed).`, 'error');
      } else if (mergedAiItems.length === 0) {
        showToast(
          totalScanned > 1
            ? `Scanned ${totalScanned} photos, but no items were detected.`
            : 'AI scan finished, but no items were detected in this photo.',
          'info'
        );
      } else {
        showToast(`AI found ${pluralize(mergedAiItems.length, 'item')} — review or add items below, then click Save.`);
      }
    } catch (err) {
      if (err?.name === 'UserAbortError' || scanController.signal.aborted) {
        return;
      }
      showToast(err.message || 'AI scan failed.', 'error');
    } finally {
      if (rapidScanController === scanController) {
        rapidScanController = null;
        rapidIsScanning = false;
        syncRapidStageUI();
      }
    }
  });
}

export async function submitRapidEntry() {
  if (rapidIsScanning) {
    const choice = await showScanAbortPrompt(
      'The AI scan is still running. Do you want to stop the scan and save now without waiting for the remaining results?'
    );
    if (choice !== 'abort') {
      return;
    }
    abortRapidAiScan();
    syncRapidStageUI();
  }

  const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10);
  if (!locId) {
    showToast('Please choose where these items go first.', 'error');
    return;
  }

  const pendingPartInput = document.getElementById('rapid-add-part-input');
  if (pendingPartInput && pendingPartInput.value.trim()) {
    addPartToRapidList();
  }

  const checkedParts = rapidDetectedItems.filter(
    it => it && it.included !== false && String(it.name || '').trim()
  );
  const text = (document.getElementById('rapid-items-text')?.value || '').trim();
  const category = (document.getElementById('rapid-category-input')?.value || '').trim() || null;
  const assortmentName = (document.getElementById('rapid-assortment-name')?.value || '').trim() || null;
  const assortmentLabel = (document.getElementById('rapid-assortment-label')?.value || '').trim().slice(0, 40) || null;
  const assortmentPlacement = (document.getElementById('rapid-assortment-placement')?.value || '').trim().slice(0, 200) || null;
  const roomPlacement = (document.getElementById('rapid-room-placement')?.value || '').trim().slice(0, 200) || null;

  if (!checkedParts.length && !text && !rapidSelectedFiles.length && !rapidRemotePhotoPath && !rapidPhotoId) {
    showToast('Scan a photo or add at least one item to save.', 'error');
    return;
  }

  return withSubmitLock('rapid-submit-btn', 'Saving...', async () => {
    try {
      let latestUploadedPhotoPath = null;
      if (rapidSelectedFiles.length > 0) {
        // Drop each file once saved so a retry after a mid-batch failure doesn't duplicate it.
        while (rapidSelectedFiles.length > 0) {
          const compressed = await compressImageFile(rapidSelectedFiles[0]);
          const fd = new FormData();
          fd.append('file', compressed);
          const savedPhoto = await apiUpload(`/api/v1/locations/${locId}/photos`, fd, 'Could not save photo.');
          rapidSelectedFiles.shift();
          if (savedPhoto && savedPhoto.photo_path) {
            latestUploadedPhotoPath = savedPhoto.photo_path;
          }
          if (savedPhoto && savedPhoto.id) {
            rapidSessionUploadedPhotoIds.push(Number(savedPhoto.id));
          }
        }
      } else if (rapidRemotePhotoPath && !rapidPhotoId) {
        const attached = await apiPost(
          `/api/v1/locations/${locId}/photos/attach`,
          { photo_path: rapidRemotePhotoPath, photo_type: 'container' },
          'Could not save photo.'
        );
        latestUploadedPhotoPath = attached?.photo_path || rapidRemotePhotoPath;
        if (attached && attached.id) {
          rapidSessionUploadedPhotoIds.push(Number(attached.id));
        }
        rapidRemotePhotoPath = null;
      }

      const loc = state.locationMap.get(locId);
      const defaultPhotoUrl = sanitizePhotoUrl(
        latestUploadedPhotoPath
        || rapidScannedPhotoUrl
        || loc?.photos?.[0]?.photo_path
        || loc?.container_photo
        || ''
      ) || null;

      const boxParts = rapidSaveMode === 'separate'
        ? checkedParts.filter(it => Boolean(it.save_as_box))
        : [];
      const regularParts = rapidSaveMode === 'separate'
        ? checkedParts.filter(it => !it.save_as_box)
        : checkedParts;

      const createdBoxes = [];
      for (const bp of boxParts) {
        const boxRes = await createSubBoxFromDetectedRow(locId, {
          ...bp,
          crop_photo_path: bp.crop_photo_path || bp._photoPath || defaultPhotoUrl,
        });
        if (boxRes && boxRes.id) {
          createdBoxes.push(boxRes);
          expandSubBox(boxRes.id);
        }
      }

      const targetLoc = state.locationMap.get(locId);
      const targetIsSpace = Boolean(targetLoc && ['room', 'site'].includes(getLocType(targetLoc)));
      const effectiveRoomPlacement = (rapidSaveMode === 'separate' && targetIsSpace && roomPlacement) ? roomPlacement : null;
      const parsedTextEntries = (effectiveRoomPlacement && text) ? parseManualPartEntries(text) : [];
      const combinedParts = parsedTextEntries.length > 0 ? [...regularParts, ...parsedTextEntries] : regularParts;
      const effectiveText = parsedTextEntries.length > 0 ? '' : text;

      const structuredItems = combinedParts.map(it => {
        const candidateName = String(it.name || '').trim().slice(0, 160);
        const candidatePart = (it.part_number && String(it.part_number).trim().slice(0, 120)) || null;
        const cropPhoto = sanitizePhotoUrl(it.crop_photo_path || '') || null;
        const fallbackItemPhoto = rapidSaveMode === 'box'
          ? null
          : (sanitizePhotoUrl(it._photoPath || defaultPhotoUrl || '') || null);
        const itemPhoto = cropPhoto || fallbackItemPhoto;
        const itemPayload = {
          name: candidateName,
          quantity: Math.min(1000000, Math.max(1, Math.round(Number(it.estimated_qty || 1)) || 1)),
          category: ((it.category && String(it.category).trim()) || category || '').slice(0, 80) || null,
          serial_or_part_number: candidatePart,
          description: (it.brief_specs && String(it.brief_specs).trim().slice(0, 20000)) || null,
          item_photo: itemPhoto,
          location_id: locId,
        };
        if (effectiveRoomPlacement) itemPayload.placement = effectiveRoomPlacement;
        if (Array.isArray(it.tags) && it.tags.length) {
          const tagStr = it.tags.map(t => String(t || '').trim()).filter(Boolean).join(', ').slice(0, 300);
          if (tagStr) itemPayload.tags = tagStr;
        } else if (typeof it.tags === 'string' && it.tags.trim()) {
          itemPayload.tags = it.tags.trim().slice(0, 300);
        }
        return itemPayload;
      });

      if (structuredItems.length > 0 || effectiveText) {
        const bulkPayload = {
          location_id: locId,
          save_mode: rapidSaveMode,
          category: category ? category.slice(0, 80) : null,
        };
        if (structuredItems.length > 0) bulkPayload.items = structuredItems;
        if (effectiveText) bulkPayload.raw_lines = effectiveText;
        if (rapidSourceAttachment && rapidSourceAttachment.path) {
          bulkPayload.source_attachment_path = rapidSourceAttachment.path;
          bulkPayload.source_attachment_filename = rapidSourceAttachment.filename || null;
          bulkPayload.source_attachment_title = rapidSourceAttachment.title || null;
        }
        if (rapidSaveMode === 'box' || rapidSaveMode === 'assortment') {
          bulkPayload.assortment_name = assortmentName ? assortmentName.slice(0, 160) : null;
          bulkPayload.assortment_photo = defaultPhotoUrl;
          if (rapidSaveMode === 'box') {
            if (assortmentLabel) bulkPayload.assortment_label = assortmentLabel;
            if (assortmentPlacement) bulkPayload.assortment_placement = assortmentPlacement;
            if (rapidAssortmentSpotPhotoFile) {
              const spotPath = await uploadPhotoAndGetPath(rapidAssortmentSpotPhotoFile);
              if (spotPath) bulkPayload.assortment_context_photo = spotPath;
              rapidAssortmentSpotPhotoFile = null;
            }
            if (rapidSessionUploadedPhotoIds.length > 0) {
              bulkPayload.source_photo_ids = rapidSessionUploadedPhotoIds;
            }
          }
        }

        const created = await apiPost('/api/v1/items/bulk', bulkPayload, 'Could not save items.');
        if (rapidSaveMode === 'box') {
          if (created.length > 0 && created[0].location_id) {
            expandSubBox(created[0].location_id);
          }
          showToast(`Created "${assortmentName || 'Box / Kit'}" with ${pluralize(created.length, 'item')}!`);
        } else if (rapidSaveMode === 'assortment' && created.length === 1) {
          showToast(`Saved "${created[0].name}" with searchable contents list!`);
        } else if (createdBoxes.length > 0) {
          showToast(`Added ${pluralize(created.length, 'item')} and ${pluralize(createdBoxes.length, 'container')}!`);
        } else {
          showToast(`Added ${pluralize(created.length, 'item')}!`);
        }

        const needsAutoPhoto =
          (rapidSaveMode === 'box' || rapidSaveMode === 'separate') &&
          created.some((it) => !it.item_photo);
        const targetAutoLocId =
          rapidSaveMode === 'box' && created.length > 0 && created[0].location_id
            ? created[0].location_id
            : locId;
        if (needsAutoPhoto && targetAutoLocId) {
          // Only fill items without a photo; preserve real user photo crops from AI scan.
          apiPost(`/api/v1/locations/${targetAutoLocId}/find-item-images?include_crops=false`, {}, null, { timeoutMs: 300000 })
            .then((res) => {
              if (res && res.updated_count > 0) {
                loadAllData();
              }
            })
            .catch(() => { });
        }
      } else if (createdBoxes.length > 0) {
        showToast(`Created ${pluralize(createdBoxes.length, 'container')}!`);
      } else {
        showToast('Saved photo(s)!');
      }

      revokeRapidBlobUrls();
      closeModal('drawer-rapid-entry-modal', true);
      await loadAllData();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
}

registerDesktopPhotoHandler('rapid-photo-input', {
  label: 'Scan with Camera',
  onPhotoReceived: (photo) => {
    const shouldAutoScan = rapidAutoScanNextPick;
    rapidAutoScanNextPick = false;
    revokeRapidBlobUrls();
    rapidSelectedFiles = [];
    rapidPhotoIds = [];
    rapidPhotoId = null;
    rapidRemotePhotoPath = sanitizePhotoUrl(photo.original_path || '') || null;
    const safeUrl = sanitizePhotoUrl(photo.thumbnail_path || photo.original_path || '');
    rapidPreviewUrls = safeUrl ? [safeUrl] : [];
    const filenameEl = document.getElementById('rapid-photo-filename');
    if (filenameEl) filenameEl.textContent = 'Photo from phone';
    renderRapidPhotoPreviews(rapidPreviewUrls);
    markModalDirty('drawer-rapid-entry-modal');
    syncRapidSubmitButtonLabel();
    showToast('Photo received from phone!');
    if (shouldAutoScan) {
      const locId = parseInt(document.getElementById('rapid-location-select')?.value, 10);
      if (locId) {
        runRapidAiScan();
      }
    }
  },
});
