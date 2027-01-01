/**
 * Recently Deleted / Trash Modal Controller (SAF-02)
 */
import { apiDelete, apiGet, apiPost } from './api.js';
import {
  closeModal,
  confirmAction,
  escapeHtml,
  pluralize,
  registerModalForceCloseHook,
  sanitizePhotoUrl,
  showToast
} from './dom.js';
import { lucideIcon } from './icons.js';
import {
  bootstrapInventory,
  ensureItemLoaded,
  formatHumanPath,
  loadAllData,
  state,
  upsertItemInState
} from './state.js';

const pendingTrashActions = new Set();
let trashItemsCache = [];
let trashMeta = { total: 0, retentionDays: 30, autoPurgeEnabled: false };
let trashLoading = false;
let trashLoadSeq = 0;

registerModalForceCloseHook('trash-modal', () => {
  trashLoadSeq += 1;
  trashLoading = false;
});

function formatDeletionDate(isoStr) {
  if (!isoStr) return 'Unknown date';
  try {
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleDateString(undefined, {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit'
    });
  } catch {
    return String(isoStr);
  }
}

function syncTrashBadges(total) {
  const count = Math.max(0, Number(total) || 0);
  state.trashedCount = count;
  const railBadge = document.getElementById('rail-trash-badge');
  if (railBadge) {
    railBadge.textContent = count > 99 ? '99+' : String(count);
    railBadge.hidden = count === 0;
  }
  const moreBadge = document.getElementById('more-trash-badge');
  if (moreBadge) {
    moreBadge.textContent = count > 0 ? String(count) : 'Empty';
    moreBadge.classList.toggle('is-empty', count === 0);
  }
}

function focusAfterRemoval(removedItemId) {
  const modal = document.getElementById('trash-modal');
  if (!modal || !modal.classList.contains('open')) return;
  const remainingBtns = Array.from(
    modal.querySelectorAll('.trash-item-card button:not(:disabled)')
  );
  if (remainingBtns.length > 0) {
    remainingBtns[0].focus?.();
    return;
  }
  const closeBtn = modal.querySelector('.modal-close-btn') || modal.querySelector('[data-trash-done="true"]');
  closeBtn?.focus?.();
  void removedItemId;
}

function renderTrashBody() {
  const body = document.getElementById('trash-modal-body');
  const retentionNote = document.getElementById('trash-retention-banner');
  const countEl = document.getElementById('trash-modal-count');
  if (countEl) {
    countEl.textContent = trashMeta.total > 0 ? pluralize(trashMeta.total, 'item') : 'Empty';
  }
  if (retentionNote) {
    const days = Number(trashMeta.retentionDays || 30);
    const baseText = trashMeta.autoPurgeEnabled
      ? `Deleted items stay recoverable for ${days} days before automatic cleanup. Restoring brings back saved photos and attachments.`
      : `Deleted items stay safely in Trash until you delete them forever (automatic ${days}-day cleanup is currently off). Restoring brings back saved photos and attachments.`;
    const truncNote = trashMeta.total > trashItemsCache.length
      ? ` Showing the ${trashItemsCache.length} most recently deleted items of ${trashMeta.total}.`
      : '';
    retentionNote.textContent = baseText + truncNote;
  }
  if (!body) return;

  if (trashLoading) {
    body.innerHTML = `
      <div class="trash-state-box" role="status" aria-live="polite">
        <div class="app-boot-spinner" aria-hidden="true"></div>
        <p>Loading recently deleted items…</p>
      </div>
    `;
    return;
  }

  if (trashItemsCache.length === 0) {
    body.innerHTML = `
      <div class="trash-empty-state" role="status">
        <div class="trash-empty-icon" aria-hidden="true">${lucideIcon('trash', '', 28)}</div>
        <h4 class="trash-empty-title">Trash is empty</h4>
        <p class="trash-empty-sub">When you delete an item, it moves here so you can restore it if needed.</p>
      </div>
    `;
    return;
  }

  body.innerHTML = `
    <div class="trash-items-list" role="list" aria-label="Deleted items">
      ${trashItemsCache.map((it) => {
    const itemId = Number(it.id);
    const busy = pendingTrashActions.has(itemId);
    const thumbUrl = sanitizePhotoUrl(it.item_thumbnail || it.item_photo);
    const rawFormer = it.deleted_from_path || it.location_full_path || it.location_name || '';
    const formerLoc = rawFormer ? formatHumanPath(rawFormer) : 'Needs a home';
    const missingLoc = it.original_location_exists === false;
    const deletedLabel = formatDeletionDate(it.deleted_at);
    const daysLeft = typeof it.days_remaining === 'number' ? Math.max(0, it.days_remaining) : null;
    const expiryLabel = daysLeft === null
      ? ''
      : (trashMeta.autoPurgeEnabled
        ? (daysLeft === 0 ? 'Eligible for cleanup' : `${pluralize(daysLeft, 'day')} left`)
        : `${pluralize(daysLeft, 'day')} of ${trashMeta.retentionDays || 30}-day window`);

    return `
          <article class="trash-item-card" role="listitem" data-trash-item-id="${itemId}">
            <div class="trash-item-thumb">
              ${thumbUrl
        ? `<img src="${escapeHtml(thumbUrl)}" alt="${escapeHtml(it.name || 'Deleted item')}" loading="lazy">`
        : `<span class="trash-item-thumb-placeholder" aria-hidden="true">${lucideIcon('package', '', 22)}</span>`
      }
            </div>
            <div class="trash-item-info">
              <div class="trash-item-name">${escapeHtml(it.name || 'Untitled item')}</div>
              <div class="trash-item-meta">
                <span>Former location: <strong>${escapeHtml(formerLoc)}</strong></span>
                ${missingLoc ? `<span class="trash-loc-missing-note">Original location no longer exists — restores to Needs a home.</span>` : ''}
                <span>Deleted ${escapeHtml(deletedLabel)}${expiryLabel ? ` · ${escapeHtml(expiryLabel)}` : ''}</span>
              </div>
            </div>
            <div class="trash-item-actions">
              <button
                type="button"
                class="btn btn-primary btn-sm trash-action-btn"
                data-action="restoreTrashedItem"
                data-args='[${itemId}]'
                ${busy ? 'disabled aria-busy="true"' : ''}
                aria-label="Restore ${escapeHtml(it.name || 'item')}"
              >${busy ? 'Working…' : 'Restore'}</button>
              <button
                type="button"
                class="btn btn-danger btn-sm trash-action-btn"
                data-action="permanentlyDeleteTrashedItem"
                data-args='[${itemId}]'
                ${busy ? 'disabled aria-busy="true"' : ''}
                aria-label="Delete ${escapeHtml(it.name || 'item')} forever"
              >Delete Forever</button>
            </div>
          </article>
        `;
  }).join('')}
    </div>
  `;
}

export async function loadTrashItems() {
  const seq = ++trashLoadSeq;
  trashLoading = true;
  renderTrashBody();
  try {
    const data = await apiGet('/api/v1/items/trash?limit=200', 'Could not load Trash.');
    if (seq !== trashLoadSeq) return;
    trashItemsCache = Array.isArray(data?.items) ? data.items : [];
    trashMeta = {
      total: typeof data?.total === 'number' ? data.total : trashItemsCache.length,
      retentionDays: typeof data?.retention_days === 'number' ? data.retention_days : 30,
      autoPurgeEnabled: Boolean(data?.auto_purge_enabled)
    };
    syncTrashBadges(trashMeta.total);
  } catch (err) {
    if (seq !== trashLoadSeq) return;
    const body = document.getElementById('trash-modal-body');
    if (body) {
      body.innerHTML = `
        <div class="trash-empty-state" role="alert">
          <p class="trash-empty-title">Could not load Trash</p>
          <p class="trash-empty-sub">${escapeHtml(err?.message || 'Please try again.')}</p>
          <button type="button" class="btn btn-secondary btn-sm" data-action="loadTrashItems">Retry</button>
        </div>
      `;
    }
    return;
  } finally {
    if (seq === trashLoadSeq) {
      trashLoading = false;
    }
  }
  renderTrashBody();
}

export async function openTrashModal() {
  closeModal('more-modal', true);
  const modal = document.getElementById('trash-modal');
  if (modal) modal.classList.add('open');
  await loadTrashItems();
}

export async function restoreTrashedItem(itemId) {
  const id = Number(itemId);
  if (!id || pendingTrashActions.has(id)) return;
  pendingTrashActions.add(id);
  renderTrashBody();

  try {
    const restored = await apiPost(`/api/v1/items/${id}/restore`, {}, 'Could not restore item.');
    trashItemsCache = trashItemsCache.filter((it) => Number(it.id) !== id);
    trashMeta.total = Math.max(0, trashMeta.total - 1);
    syncTrashBadges(trashMeta.total);
    if (restored && restored.id != null) {
      upsertItemInState(restored, { isNew: true });
    }
    if (restored?.restored_to_unassigned) {
      showToast(`Restored "${restored.name}" to Needs a home (original location was missing).`, 'info');
    } else {
      showToast(`Restored "${restored?.name || 'item'}".`);
    }
    // Remove the restored row immediately before background refreshes settle.
    renderTrashBody();
    focusAfterRemoval(id);
    await Promise.allSettled([
      bootstrapInventory({ force: true }),
      restored?.id != null ? ensureItemLoaded(restored.id, { force: true }) : Promise.resolve()
    ]);
    if (typeof state.onWorkspaceRefresh === 'function') state.onWorkspaceRefresh();
    if (state.activeTab === 'items' && typeof state.onCatalogRefresh === 'function') {
      state.onCatalogRefresh();
    }
  } catch (err) {
    showToast(err?.message || 'Could not restore item.', 'error');
    await loadTrashItems();
    const retryBtn = document.querySelector(`[data-trash-item-id="${id}"] [data-action="restoreTrashedItem"]`);
    retryBtn?.focus?.();
  } finally {
    pendingTrashActions.delete(id);
    if (document.getElementById('trash-modal')?.classList.contains('open')) {
      renderTrashBody();
    }
  }
}

export async function permanentlyDeleteTrashedItem(itemId) {
  const id = Number(itemId);
  if (!id || pendingTrashActions.has(id)) return;
  const entry = trashItemsCache.find((it) => Number(it.id) === id);
  const label = entry?.name || 'this item';

  const confirmed = await confirmAction(
    `Permanently delete "${label}"? This cannot be undone. Any photos or documents not used by another item will also be removed.`,
    { title: 'Delete forever?', confirmText: 'Delete Forever', cancelText: 'Keep in Trash' }
  );
  if (!confirmed) return;
  if (pendingTrashActions.has(id)) return;

  pendingTrashActions.add(id);
  renderTrashBody();

  try {
    await apiDelete(`/api/v1/items/${id}?permanent=true`, 'Could not permanently delete item.');
    trashItemsCache = trashItemsCache.filter((it) => Number(it.id) !== id);
    trashMeta.total = Math.max(0, trashMeta.total - 1);
    syncTrashBadges(trashMeta.total);
    showToast(`Permanently deleted "${label}".`);
    renderTrashBody();
    focusAfterRemoval(id);
    await loadAllData().catch(() => {});
  } catch (err) {
    showToast(err?.message || 'Could not permanently delete item.', 'error');
    await loadTrashItems();
  } finally {
    pendingTrashActions.delete(id);
    if (document.getElementById('trash-modal')?.classList.contains('open')) {
      renderTrashBody();
    }
  }
}

export { syncTrashBadges };
