/**
 * DOM Utilities, XSS-Safe Escaping, Modal Controls, Toast & Submit Locking
 */

import { guardModalClose, markModalClean } from './unsaved-guard.js';

export function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

// Output is only safe inside a single-quoted JS string literal.
export function escapeJsStr(str) {
  if (str === null || str === undefined || str === '') return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/"/g, '&quot;')
    .replace(/</g, '\\x3c')
    .replace(/>/g, '\\x3e')
    .replace(/\r/g, '\\r')
    .replace(/\n/g, '\\n');
}

export function dataArgsAttr(args, attrName = 'data-args') {
  return `${attrName}="${escapeHtml(JSON.stringify(args))}"`;
}

export function sanitizePhotoUrl(url) {
  if (!url || typeof url !== 'string') return '';
  const trimmed = url.trim();
  if (!trimmed.startsWith('/uploads/')) return '';
  if (trimmed.includes('..') || trimmed.includes('\\') || trimmed.includes('\0')) return '';
  if (!/^\/uploads\/[a-zA-Z0-9._/\-]+$/.test(trimmed)) return '';
  return trimmed;
}

export function formatDate(isoStr) {
  if (!isoStr) return 'recently';
  try {
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  } catch {
    return String(isoStr);
  }
}

export function pluralize(count, singular, plural = singular + 's') {
  return `${count} ${count === 1 ? singular : plural}`;
}

export function showToast(msg, type = 'success') {
  const shelf = document.getElementById('toast-shelf');
  if (!shelf) return;
  const toast = document.createElement('div');
  const variantClass = type === 'error'
    ? 'toast-error'
    : (type === 'info' ? 'toast-info' : 'toast-success');
  toast.className = `toast ${variantClass}`;
  if (typeof toast.setAttribute === 'function') {
    toast.setAttribute('role', type === 'error' ? 'alert' : 'status');
  }

  let dismissed = false;
  let timerId = null;
  const dismiss = () => {
    if (dismissed) return;
    dismissed = true;
    if (timerId !== null) {
      clearTimeout(timerId);
      timerId = null;
    }
    if (toast.style) toast.style.opacity = '0';
    setTimeout(() => toast.remove?.(), 220);
  };

  if (type === 'error') {
    const textSpan = document.createElement('span');
    textSpan.className = 'toast-message';
    textSpan.textContent = msg;
    toast.textContent = msg;
    if (typeof toast.appendChild === 'function') {
      toast.textContent = '';
      toast.appendChild(textSpan);
      const closeBtn = document.createElement('button');
      closeBtn.type = 'button';
      closeBtn.className = 'toast-dismiss-btn';
      closeBtn.textContent = '×';
      closeBtn.setAttribute?.('aria-label', 'Dismiss notification');
      closeBtn.addEventListener?.('click', dismiss);
      toast.appendChild(closeBtn);
    }
  } else {
    toast.textContent = msg;
  }

  shelf.appendChild(toast);
  const durationMs = type === 'error' ? 7000 : 3000;
  const startTimer = () => {
    clearTimeout(timerId);
    timerId = setTimeout(dismiss, durationMs);
  };
  const pauseTimer = () => {
    clearTimeout(timerId);
    timerId = null;
  };
  if (type === 'error' && typeof toast.addEventListener === 'function') {
    toast.addEventListener('pointerenter', pauseTimer);
    toast.addEventListener('focusin', pauseTimer);
    toast.addEventListener('pointerleave', startTimer);
    toast.addEventListener('focusout', startTimer);
  }
  startTimer();
}

let activeConfirmResolve = null;

export function isDomEventOrNode(val) {
  if (!val || typeof val !== 'object') return false;
  return (
    typeof val.preventDefault === 'function' ||
    typeof val.stopPropagation === 'function' ||
    typeof val.nodeType === 'number' ||
    (typeof Event !== 'undefined' && val instanceof Event) ||
    (typeof Node !== 'undefined' && val instanceof Node)
  );
}

export function resolveConfirmModal(confirmed = false) {
  const modal = document.getElementById('app-confirm-modal');
  if (modal) modal.classList.remove('open');
  if (activeConfirmResolve) {
    const fn = activeConfirmResolve;
    activeConfirmResolve = null;
    fn(confirmed === true);
  }
}

export function closeConfirmOnScrim(e) {
  if (e && e.target && e.target.id === 'app-confirm-modal') {
    resolveConfirmModal(false);
  }
}

export function confirmAction(message, options = {}) {
  const modal = document.getElementById('app-confirm-modal');
  if (!modal) {
    const fallback = typeof window !== 'undefined' && typeof window.confirm === 'function'
      ? Boolean(window.confirm(message))
      : false;
    return Promise.resolve(fallback);
  }

  if (activeConfirmResolve) {
    const superseded = activeConfirmResolve;
    activeConfirmResolve = null;
    superseded(false);
  }

  const titleEl = document.getElementById('app-confirm-title');
  const msgEl = document.getElementById('app-confirm-msg');
  const okBtn = document.getElementById('app-confirm-ok-btn');
  const cancelBtn = document.getElementById('app-confirm-cancel-btn');

  if (titleEl) titleEl.textContent = options.title || 'Confirm action';
  if (msgEl) msgEl.textContent = message;
  if (okBtn) {
    okBtn.textContent = options.confirmText || 'Delete';
    const isDanger = options.danger !== false;
    if (okBtn.classList) {
      okBtn.classList.toggle('btn-danger', isDanger);
      okBtn.classList.toggle('btn-primary', !isDanger);
    }
  }
  if (cancelBtn) cancelBtn.textContent = options.cancelText || 'Cancel';

  modal.classList.add('open');
  return new Promise((resolve) => {
    activeConfirmResolve = resolve;
  });
}

export function openLightbox(src, caption = '') {
  const safeSrc = sanitizePhotoUrl(src);
  if (!safeSrc) return;
  const img = document.getElementById('lightbox-img');
  const cap = document.getElementById('lightbox-caption');
  const modal = document.getElementById('lightbox-modal');
  if (img) img.src = safeSrc;
  if (cap) cap.textContent = caption;
  if (modal) modal.classList.add('open');
}

export function closeLightbox() {
  document.getElementById('lightbox-modal')?.classList.remove('open');
}

const forceCloseHooks = new Map();

export function registerModalForceCloseHook(modalId, fn) {
  if (modalId && typeof fn === 'function') {
    forceCloseHooks.set(modalId, fn);
  }
}

export function forceCloseModal(id) {
  markModalClean(id);
  const el = document.getElementById(id);
  if (el) {
    if (el.dataset) el.dataset.scanning = 'false';
    el.classList.remove('open');
  }
  const hook = forceCloseHooks.get(id);
  if (hook) {
    try { hook(); } catch {}
  }
}

export function closeModal(id, force = false) {
  if (force === true) {
    forceCloseModal(id);
    return;
  }
  guardModalClose(id, forceCloseModal);
}

export function closeOnScrim(e, modalId) {
  if (e && e.target && e.target.id === modalId) {
    if (e.target.dataset?.scanning === 'true') {
      showToast('AI scan is still running — wait for it to finish or click Cancel.', 'info');
      return;
    }
    closeModal(modalId);
  }
}

export function closeAllModals() {
  for (const s of document.querySelectorAll('.modal-scrim.open')) {
    if (s.id) {
      forceCloseModal(s.id);
    } else {
      s.classList.remove('open');
    }
  }
  closeLightbox();
}

const activeLocks = new Set();

export async function withSubmitLock(btnId, busyText, actionFn) {
  if (activeLocks.has(btnId)) return;
  activeLocks.add(btnId);

  const btn = btnId ? document.getElementById(btnId) : null;
  const prevText = btn ? btn.textContent : '';
  if (btn) {
    btn.disabled = true;
    if (busyText) btn.textContent = busyText;
  }

  try {
    return await actionFn();
  } finally {
    if (btn) {
      btn.disabled = false;
      if (busyText) btn.textContent = prevText;
    }
    activeLocks.delete(btnId);
  }
}

