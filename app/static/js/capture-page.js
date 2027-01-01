import { compressImageFile } from './photo-compress.js';

const params = new URLSearchParams(window.location.search);
const token = params.get('token') || '';
const highRes = params.get('hq') === '1';
const titleEl = document.getElementById('capture-title');
const subtitleEl = document.getElementById('capture-subtitle');
const triggerEl = document.getElementById('capture-trigger');
const galleryTriggerEl = document.getElementById('gallery-trigger');
const btnLabelEl = document.getElementById('capture-btn-label');
const inputEl = document.getElementById('mobile-camera-input');
const galleryInputEl = document.getElementById('mobile-gallery-input');
const previewWrap = document.getElementById('preview-wrap');
const previewImg = document.getElementById('preview-img');
const thumbsStrip = document.getElementById('thumbs-strip');
const statusArea = document.getElementById('status-area');
let uploadedCount = 0;
let failedFiles = [];
const createdPreviewUrls = [];

function syncOfflineBanner() {
  const banner = document.getElementById('offline-banner');
  if (!banner) return;
  const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
  banner.hidden = !offline;
}

syncOfflineBanner();
window.addEventListener('offline', syncOfflineBanner);
window.addEventListener('online', syncOfflineBanner);

window.addEventListener('pagehide', () => {
  for (const u of createdPreviewUrls) {
    try { URL.revokeObjectURL(u); } catch {}
  }
  createdPreviewUrls.length = 0;
});

function setStatus(msg, kind) {
  statusArea.innerHTML = '';
  if (!msg) return;
  const pill = document.createElement('div');
  pill.className = `status-pill ${kind}`;
  pill.textContent = msg;
  statusArea.appendChild(pill);
}

function showExpired(msg) {
  failedFiles = [];
  triggerEl.style.display = 'none';
  galleryTriggerEl.style.display = 'none';
  subtitleEl.textContent = msg || 'This QR code has expired. Open a new one on your computer.';
  setStatus('Link expired', 'error');
}

async function fetchWithTimeout(url, options = {}, timeoutMs = 15000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function init() {
  if (!token) {
    showExpired('Scan the QR code on your computer screen to start.');
    return;
  }
  try {
    const res = await fetchWithTimeout(`/api/v1/photos/capture-sessions/${encodeURIComponent(token)}`, {}, 15000);
    if (!res.ok) {
      showExpired('This link is invalid or has expired.');
      return;
    }
    const data = await res.json();
    if (data.status === 'expired') {
      showExpired();
      return;
    }
    if (data.label) {
      titleEl.textContent = data.label;
    }
  } catch {
    setStatus('Could not reach your computer on Wi-Fi.', 'error');
  }
}

async function handleFiles(fileList) {
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length || !token) return;
  triggerEl.classList.add('disabled');
  galleryTriggerEl.style.pointerEvents = 'none';
  btnLabelEl.textContent = `Sending ${files.length > 1 ? files.length + ' photos' : 'photo'}...`;
  setStatus('', '');

  try {
    for (const file of files) {
      const compressed = highRes
        ? await compressImageFile(file, 3200, 0.92)
        : await compressImageFile(file);
      const fd = new FormData();
      fd.append('file', compressed);
      const uploadUrl = highRes
        ? `/api/v1/photos/capture-sessions/${encodeURIComponent(token)}/upload?max_dimension=3200`
        : `/api/v1/photos/capture-sessions/${encodeURIComponent(token)}/upload`;
      const res = await fetchWithTimeout(uploadUrl, {
        method: 'POST',
        body: fd,
      }, 45000);
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (res.status === 410 || res.status === 404) {
          showExpired(body.detail);
          return;
        }
        throw new Error(body.detail || 'Upload failed.');
      }

      uploadedCount += 1;
      failedFiles = [];
      const previewUrl = URL.createObjectURL(compressed);
      createdPreviewUrls.push(previewUrl);
      previewImg.src = previewUrl;
      previewWrap.style.display = 'block';
      const thumb = document.createElement('img');
      thumb.src = previewUrl;
      thumb.alt = `Photo ${uploadedCount}`;
      thumbsStrip.appendChild(thumb);
    }

    triggerEl.classList.remove('disabled');
    galleryTriggerEl.style.pointerEvents = 'auto';
    btnLabelEl.textContent = 'Take another photo';
    subtitleEl.textContent = 'Keep snapping or close this tab when finished.';
    setStatus(`✓ ${uploadedCount} ${uploadedCount === 1 ? 'photo' : 'photos'} sent to your computer!`, 'success');
  } catch (err) {
    failedFiles = files.slice();
    triggerEl.classList.remove('disabled');
    galleryTriggerEl.style.pointerEvents = 'auto';
    btnLabelEl.textContent = 'Tap to open camera';
    setStatus(err.message || 'Upload failed. Try again.', 'error');
    const retryBtn = document.createElement('button');
    retryBtn.type = 'button';
    retryBtn.id = 'retry-upload-btn';
    retryBtn.className = 'retry-btn';
    retryBtn.textContent = 'Retry Upload';
    retryBtn.addEventListener('click', () => {
      if (failedFiles.length) handleFiles(failedFiles);
    });
    statusArea.appendChild(retryBtn);
  }
}

inputEl.addEventListener('change', (e) => {
  handleFiles(e.target.files);
  inputEl.value = '';
});

galleryInputEl.addEventListener('change', (e) => {
  handleFiles(e.target.files);
  galleryInputEl.value = '';
});

init();
