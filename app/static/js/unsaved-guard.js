/**
 * Unsaved Changes Guard
 * Protects the Grid Designer and edit/create modals from accidental data loss
 * on navigation, modal close, or browser tab close/refresh.
 */

const TRACKED_MODAL_IDS = [
  'add-item-modal',
  'add-storage-modal',
  'drawer-rapid-entry-modal',
  'item-bundle-modal',
  'attachment-viewer-modal',
  'convert-to-box-modal',
  'group-into-box-modal',
  'move-container-modal',
  'move-box-modal',
];

const customDirtyHandlers = new Map();

export function registerModalDirtyCheck(modalId, handler) {
  if (!modalId || !handler) return;
  customDirtyHandlers.set(modalId, handler);
}

let gridDirtyCheckFn = null;
let gridSaveFn = null;
let gridDiscardFn = null;
let suppressBeforeUnloadOnce = false;
let suppressBeforeUnloadTimer = null;

export function allowUnloadOnce() {
  suppressBeforeUnloadOnce = true;
  if (suppressBeforeUnloadTimer) clearTimeout(suppressBeforeUnloadTimer);
  suppressBeforeUnloadTimer = setTimeout(() => {
    suppressBeforeUnloadOnce = false;
    suppressBeforeUnloadTimer = null;
  }, 5000);
}

let activePromptResolve = null;
let activeScanAbortResolve = null;

export function registerGridUnsavedHooks({ isDirty, save, discard }) {
  gridDirtyCheckFn = isDirty;
  gridSaveFn = save;
  gridDiscardFn = discard;
}

export function isGridDirty() {
  return typeof gridDirtyCheckFn === 'function' ? Boolean(gridDirtyCheckFn()) : false;
}

export function markModalClean(modalId) {
  const el = document.getElementById(modalId);
  if (el) el.dataset.dirty = 'false';
}

export function isModalDirty(modalId) {
  const el = document.getElementById(modalId);
  if (!el || !el.classList.contains('open')) return false;
  const custom = customDirtyHandlers.get(modalId);
  if (custom && typeof custom.isDirty === 'function') {
    if (custom.isDirty()) return true;
  }
  return el.dataset.dirty === 'true';
}

export function hasAnyUnsavedChanges() {
  if (isGridDirty()) return true;
  const ids = new Set([...TRACKED_MODAL_IDS, ...customDirtyHandlers.keys()]);
  return Array.from(ids).some(id => isModalDirty(id));
}

export function resolveUnsavedPrompt(choice) {
  const modal = document.getElementById('unsaved-confirm-modal');
  if (modal) modal.classList.remove('open');
  if (activePromptResolve) {
    const fn = activePromptResolve;
    activePromptResolve = null;
    fn(choice);
  }
}

export function showUnsavedPrompt(
  message = 'You have unsaved changes. Would you like to save them before leaving?',
  { canSave = true } = {}
) {
  const modal = document.getElementById('unsaved-confirm-modal');
  const msgEl = document.getElementById('unsaved-confirm-msg');
  const saveBtn = document.getElementById('unsaved-save-btn');
  if (!modal) {
    return Promise.resolve(window.confirm(message) ? 'discard' : 'cancel');
  }
  if (activePromptResolve) {
    const superseded = activePromptResolve;
    activePromptResolve = null;
    superseded('cancel');
  }
  if (msgEl) msgEl.textContent = message;
  if (saveBtn) {
    saveBtn.hidden = !canSave;
    saveBtn.style.display = canSave ? '' : 'none';
  }
  modal.classList.add('open');

  return new Promise(resolve => {
    activePromptResolve = resolve;
  });
}

export function closeScanAbortOnScrim(e) {
  if (e && e.target && e.target.id === 'scan-abort-confirm-modal') {
    resolveScanAbortPrompt('continue');
  }
}

export function resolveScanAbortPrompt(choice = 'continue') {
  const modal = document.getElementById('scan-abort-confirm-modal');
  if (modal) modal.classList.remove('open');
  if (activeScanAbortResolve) {
    const fn = activeScanAbortResolve;
    activeScanAbortResolve = null;
    fn(choice);
  }
}

export function showScanAbortPrompt(
  message = 'The AI scan is still running. Do you want to stop the scan and save now without waiting for the remaining results?'
) {
  const modal = document.getElementById('scan-abort-confirm-modal');
  const msgEl = document.getElementById('scan-abort-confirm-msg');
  if (!modal) {
    return Promise.resolve(window.confirm(message) ? 'abort' : 'continue');
  }
  if (activeScanAbortResolve) {
    const superseded = activeScanAbortResolve;
    activeScanAbortResolve = null;
    superseded('continue');
  }
  if (msgEl) msgEl.textContent = message;
  modal.classList.add('open');

  return new Promise(resolve => {
    activeScanAbortResolve = resolve;
  });
}

export async function guardModalClose(modalId, forceCloseFn) {
  const modalEl = document.getElementById(modalId);
  const isScanning = Boolean(modalEl && modalEl.classList.contains('open') && modalEl.dataset?.scanning === 'true');
  const dirty = isModalDirty(modalId);

  if (!dirty && !isScanning) {
    forceCloseFn(modalId);
    return true;
  }

  if (isScanning && !dirty) {
    const choice = await showUnsavedPrompt('The AI scan is still running. Discard and stop scanning?');
    if (choice === 'discard') {
      markModalClean(modalId);
      forceCloseFn(modalId);
      return true;
    }
    if (choice !== 'save') return false;
    return submitModalSave(modalId);
  }

  const custom = customDirtyHandlers.get(modalId);
  const canSave = custom
    ? (typeof custom.canSave === 'function' ? Boolean(custom.canSave()) : Boolean(custom.onSave))
    : true;
  const promptMsg = custom?.message
    || (canSave
      ? 'You have unsaved changes. Save before closing?'
      : 'You have unsaved changes that cannot be auto-saved yet. Keep editing or discard them?');
  const choice = await showUnsavedPrompt(promptMsg, { canSave });
  if (choice === 'cancel') return false;

  if (choice === 'discard') {
    markModalClean(modalId);
    forceCloseFn(modalId);
    return true;
  }

  if (choice === 'save') {
    if (custom && typeof custom.onSave === 'function') {
      await custom.onSave();
      return true;
    }
    if (modalEl && modalEl.dataset) modalEl.dataset.closeAfterSave = 'true';
    return submitModalSave(modalId);
  }
  return false;
}

function submitModalSave(modalId) {
  const modalEl = document.getElementById(modalId);
  const form = (modalEl && typeof modalEl.querySelector === 'function' ? modalEl.querySelector('form') : null)
    || document.querySelector(`#${modalId} form`);
  if (form && typeof form.requestSubmit === 'function') {
    form.requestSubmit();
    return true;
  }
  let submitBtn = (modalEl && typeof modalEl.querySelector === 'function'
    ? modalEl.querySelector('[data-modal-save], #rapid-submit-btn')
    : null) || (modalId === 'drawer-rapid-entry-modal' ? document.getElementById('rapid-submit-btn') : null);
  if (!submitBtn && modalEl) {
    const candidates = typeof modalEl.querySelectorAll === 'function'
      ? Array.from(modalEl.querySelectorAll('.modal-bottom .btn-primary'))
      : [];
    submitBtn = candidates.find(btn => btn?.style?.display !== 'none' && !btn?.hidden)
      || (typeof modalEl.querySelector === 'function' ? modalEl.querySelector('.modal-bottom .btn-primary') : null);
  }
  if (submitBtn && typeof submitBtn.click === 'function') {
    submitBtn.click();
    return true;
  }
  return false;
}

export async function guardNavigation(proceedFn) {
  if (!isGridDirty()) {
    proceedFn();
    return true;
  }

  const choice = await showUnsavedPrompt('You have unsaved grid layout changes. Save before leaving this page?');
  if (choice === 'cancel') return false;

  if (choice === 'discard') {
    if (typeof gridDiscardFn === 'function') gridDiscardFn();
    proceedFn();
    return true;
  }

  if (choice === 'save') {
    if (typeof gridSaveFn === 'function') {
      const ok = await gridSaveFn();
      if (ok !== false) {
        proceedFn();
        return true;
      }
    }
  }
  return false;
}

export function initUnsavedGuard() {
  if (typeof document === 'undefined') return;

  for (const id of TRACKED_MODAL_IDS) {
    const modal = document.getElementById(id);
    if (!modal) continue;
    modal.addEventListener('input', () => {
      if (modal.classList.contains('open')) modal.dataset.dirty = 'true';
    });
    modal.addEventListener('change', () => {
      if (modal.classList.contains('open')) modal.dataset.dirty = 'true';
    });
  }

  window.addEventListener('beforeunload', e => {
    if (suppressBeforeUnloadOnce) {
      suppressBeforeUnloadOnce = false;
      if (suppressBeforeUnloadTimer) {
        clearTimeout(suppressBeforeUnloadTimer);
        suppressBeforeUnloadTimer = null;
      }
      return;
    }
    if (hasAnyUnsavedChanges()) {
      e.preventDefault();
      e.returnValue = '';
    }
  });
}

