/**
 * Items Catalog & Workbench View (Server-side cursor pagination, PERF-05)
 */
import { apiGet } from './api.js';
import { dataArgsAttr, escapeHtml, formatDate, sanitizePhotoUrl } from './dom.js';
import { renderMobileFindView, shouldUseMobileCompanion } from './mobile-views.js';
import { getLocationHierarchy, getStateEpoch, hydrateItemFromLocation, state, UNASSIGNED_ROOM_LABEL } from './state.js';

const CATALOG_PAGE_SIZE = 50;
const SEARCH_DEBOUNCE_MS = 220;

const SORT_TO_API = {
  name_asc: 'name_asc',
  name_desc: 'name_desc',
  recent_seen: 'last_seen_desc',
  qty_desc: 'qty_desc',
  updated_desc: 'updated_desc',
};

let catalogReqSeq = 0;
let catalogAbortController = null;
let catalogDebounceTimer = null;

function getCatalogSignature() {
  return JSON.stringify([
    state.itemsSearchQuery || '',
    state.selectedCategory || '',
    state.selectedContainerId || '',
    state.selectedSort || 'name_asc',
  ]);
}

function getWorkspaceScroller() {
  return document.getElementById('app-workspace');
}

function renderCatalogShell(workspace) {
  const totalCount = Number.isFinite(state.itemsTotal) ? state.itemsTotal : state.items.length;
  workspace.innerHTML = `
    <h1 class="sr-only">All Inventory Items</h1>
    <div class="workspace-inner">
      <div class="items-page-controls">
        <div class="items-search-and-sort">
          <div class="items-search-box">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <circle cx="11" cy="11" r="8"></circle>
              <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
            </svg>
            <input
              type="text"
              id="items-search-input"
              aria-label="Search all items"
              placeholder="Search all ${totalCount} items..."
              value="${escapeHtml(state.itemsSearchQuery)}"
              autocomplete="off"
              data-input-action="handleItemsSearchInput"
            >
          </div>
          <select id="toolbar-storage-filter" class="select-compact" aria-label="Filter by container" data-change-action="handleSubFilterChange">
            <option value="">All containers</option>
            ${state.containers.map(c => `
              <option value="${Number(c.id)}" ${String(c.id) === String(state.selectedContainerId) ? 'selected' : ''}>
                ${escapeHtml(c.name)}
              </option>
            `).join('')}
          </select>
          <select id="toolbar-sort-select" class="select-compact" aria-label="Sort items" data-change-action="handleSubFilterChange">
            <option value="name_asc" ${state.selectedSort === 'name_asc' ? 'selected' : ''}>Name (A–Z)</option>
            <option value="recent_seen" ${state.selectedSort === 'recent_seen' ? 'selected' : ''}>Recently seen</option>
            <option value="qty_desc" ${state.selectedSort === 'qty_desc' ? 'selected' : ''}>Most on hand</option>
          </select>
        </div>
        <div class="category-scroll-strip" id="items-category-pills"></div>
      </div>
      <div id="items-catalog-results" aria-live="polite"></div>
    </div>
  `;
}

function renderCatalogPills() {
  const pillsEl = document.getElementById('items-category-pills');
  if (!pillsEl) return;
  const totalCount = Number.isFinite(state.itemsTotal) ? state.itemsTotal : state.items.length;
  const counts = state.categoryCounts || {};
  pillsEl.innerHTML = `
    <button type="button" class="category-pill ${!state.selectedCategory ? 'active' : ''}" data-action="selectCategory" ${dataArgsAttr([''])}>
      All (${totalCount})
    </button>
    ${state.categories.map(cat => {
    const count = Number(counts[cat] || 0);
    return `
        <button type="button" class="category-pill ${state.selectedCategory === cat ? 'active' : ''}" data-action="selectCategory" ${dataArgsAttr([cat])}>
          ${escapeHtml(cat)} (${count})
        </button>
      `;
  }).join('')}
  `;
}

function renderCatalogResults() {
  const resultsEl = document.getElementById('items-catalog-results');
  if (!resultsEl) return;

  const cp = state.catalogPage;
  const totalKnown = Number.isFinite(state.itemsTotal) ? state.itemsTotal : cp.total;
  const pageItems = Array.isArray(cp.items) ? cp.items : [];
  const pageNum = (Array.isArray(cp.cursorStack) ? cp.cursorStack.length : 0) + 1;
  const hasPrev = pageNum > 1;
  const hasNext = Boolean(cp.hasMore && cp.nextCursor);
  const startIdx = pageItems.length > 0 ? (pageNum - 1) * CATALOG_PAGE_SIZE + 1 : 0;
  const endIdx = pageItems.length > 0 ? startIdx + pageItems.length - 1 : 0;
  const filteredTotal = Number.isFinite(cp.total) ? cp.total : pageItems.length;
  const hasFilters = Boolean(state.itemsSearchQuery || state.selectedCategory || state.selectedContainerId);

  if (cp.loading && pageItems.length === 0) {
    resultsEl.innerHTML = `
      <div class="empty-state" role="status">
        <h2 class="empty-state-title">Loading items…</h2>
        <p class="empty-state-desc">Fetching page ${pageNum} from your inventory.</p>
      </div>
    `;
    return;
  }

  if (cp.error && pageItems.length === 0) {
    resultsEl.innerHTML = `
      <div class="empty-state" role="alert">
        <h2 class="empty-state-title">Could not load items</h2>
        <p class="empty-state-desc">${escapeHtml(cp.error)}</p>
        <button type="button" class="btn btn-secondary btn-sm" data-action="retryCatalogLoad">Try again</button>
      </div>
    `;
    return;
  }

  if (totalKnown === 0 && pageItems.length === 0 && !hasFilters) {
    resultsEl.innerHTML = `
      <div class="empty-state">
        <h2 class="empty-state-title">No items added yet</h2>
        <p class="empty-state-desc">Add your first item to start tracking where things live.</p>
        <button type="button" class="btn btn-primary btn-sm" data-action="chooseAddAction" ${dataArgsAttr(['item'])}>+ Add item</button>
      </div>
    `;
    return;
  }

  if (pageItems.length === 0) {
    resultsEl.innerHTML = `
      <div class="empty-state">
        <h2 class="empty-state-title">No matching items</h2>
        <p class="empty-state-desc">Try clearing filters or searching with another word.</p>
        <button type="button" class="btn btn-secondary btn-sm" data-action="clearAllCatalogFilters">Reset filters</button>
      </div>
    `;
    return;
  }

  const totalPages = Math.max(pageNum, Math.ceil(filteredTotal / CATALOG_PAGE_SIZE));
  resultsEl.innerHTML = `
    ${cp.error ? `<div class="inline-error-banner" role="alert">${escapeHtml(cp.error)} <button type="button" class="btn btn-secondary btn-sm" data-action="retryCatalogLoad">Retry</button></div>` : ''}
    <div class="catalog-meta-row" style="display:flex;align-items:center;justify-content:space-between;gap:0.75rem;margin-bottom:0.75rem;flex-wrap:wrap;color:var(--text-secondary);font-size:0.875rem;">
      <span>Showing <strong>${startIdx}–${endIdx}</strong> of <strong>${filteredTotal}</strong> items${cp.loading ? ' · Updating…' : ''}</span>
      <span>Page ${pageNum} of ${totalPages}</span>
    </div>
    <div class="items-grid${cp.loading ? ' is-loading' : ''}">
      ${pageItems.map(item => renderItemCard(item)).join('')}
    </div>
    ${(hasPrev || hasNext) ? `
      <nav aria-label="Catalog pages" class="home-pagination catalog-pagination" style="display:flex;align-items:center;justify-content:center;gap:0.75rem;margin-top:1.25rem;">
        <button type="button" class="btn btn-secondary btn-sm" data-action="catalogPagePrev" ${hasPrev ? '' : 'disabled'}>← Previous</button>
        <span class="catalog-page-indicator" style="font-size:0.875rem;color:var(--text-secondary);">Page ${pageNum} of ${totalPages}</span>
        <button type="button" class="btn btn-secondary btn-sm" data-action="catalogPageNext" ${hasNext ? '' : 'disabled'}>Next →</button>
      </nav>
    ` : ''}
  `;
}

export async function fetchCatalogPage({ cursor = null, pushCursor = null, reset = false, includeTotal = true } = {}) {
  const cp = state.catalogPage;
  const epoch = getStateEpoch();
  const reqSeq = ++catalogReqSeq;

  if (catalogAbortController) {
    catalogAbortController.abort();
  }
  catalogAbortController = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const signal = catalogAbortController ? catalogAbortController.signal : undefined;

  if (reset) {
    cp.cursorStack = [];
    cp.currentCursor = null;
    cp.scrollTop = 0;
  } else if (pushCursor !== null) {
    cp.cursorStack.push(cp.currentCursor || '');
    cp.currentCursor = pushCursor;
  } else {
    cp.currentCursor = cursor;
  }

  cp.loading = true;
  cp.error = '';
  cp.query = state.itemsSearchQuery || '';
  cp.category = state.selectedCategory || '';
  cp.containerId = state.selectedContainerId || '';
  cp.sort = state.selectedSort || 'name_asc';
  renderCatalogResults();

  const params = new URLSearchParams();
  params.set('limit', String(CATALOG_PAGE_SIZE));
  params.set('sort', SORT_TO_API[state.selectedSort] || 'name_asc');
  params.set('include_breadcrumbs', 'false');
  params.set('include_total', includeTotal ? 'true' : 'false');
  if (state.itemsSearchQuery) params.set('q', state.itemsSearchQuery);
  if (state.selectedCategory) params.set('category', state.selectedCategory);
  if (state.selectedContainerId) {
    params.set('location_id', String(state.selectedContainerId));
    params.set('include_descendants', 'true');
  }
  if (cp.currentCursor) params.set('cursor', cp.currentCursor);

  try {
    const page = await apiGet(`/api/v1/items/page?${params.toString()}`, 'Could not load items.', { signal });
    if (reqSeq !== catalogReqSeq || epoch !== getStateEpoch()) return;

    const batch = Array.isArray(page) ? page : (Array.isArray(page?.items) ? page.items : []);
    cp.items = batch.map((it) => hydrateItemFromLocation(it));
    cp.hasMore = Boolean(page?.has_more && page?.next_cursor);
    cp.nextCursor = page?.next_cursor || null;
    if (typeof page?.total === 'number') {
      cp.total = page.total;
      if (!state.itemsSearchQuery && !state.selectedCategory && !state.selectedContainerId) {
        state.itemsTotal = page.total;
      }
    }
    cp.loaded = true;
    cp.loading = false;
    cp.error = '';
    cp._sig = getCatalogSignature();

    renderCatalogResults();
    const scroller = getWorkspaceScroller();
    if (scroller && cp.scrollTop > 0 && !reset) {
      scroller.scrollTop = cp.scrollTop;
    }
  } catch (err) {
    if (err?.name === 'UserAbortError' || reqSeq !== catalogReqSeq || epoch !== getStateEpoch()) return;
    cp.loading = false;
    cp.error = err?.message || 'Could not load items.';
    renderCatalogResults();
  }
}

export function renderCatalogView() {
  if (shouldUseMobileCompanion()) {
    renderMobileFindView();
    return;
  }
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  workspace.classList.remove('is-home-canvas', 'is-unit-view');

  const existingResults = document.getElementById('items-catalog-results');
  const existingPills = document.getElementById('items-category-pills');
  if (!existingResults || !existingPills) {
    renderCatalogShell(workspace);
  } else {
    const totalCount = Number.isFinite(state.itemsTotal) ? state.itemsTotal : state.items.length;
    const searchInput = document.getElementById('items-search-input');
    if (searchInput) searchInput.placeholder = `Search all ${totalCount} items...`;
    const containerSelect = document.getElementById('toolbar-storage-filter');
    if (containerSelect && document.activeElement !== containerSelect) {
      containerSelect.innerHTML = `
        <option value="">All containers</option>
        ${state.containers.map(c => `
          <option value="${Number(c.id)}" ${String(c.id) === String(state.selectedContainerId) ? 'selected' : ''}>
            ${escapeHtml(c.name)}
          </option>
        `).join('')}
      `;
    }
  }

  renderCatalogPills();
  renderCatalogResults();

  const sig = getCatalogSignature();
  if (!state.catalogPage.loaded || state.catalogPage._sig !== sig) {
    void fetchCatalogPage({ reset: true });
  }
}

state.onCatalogRefresh = () => {
  state.catalogPage.scrollTop = getWorkspaceScroller()?.scrollTop || 0;
  return fetchCatalogPage({ cursor: state.catalogPage.currentCursor, reset: false });
};

export function handleItemsSearchInput(e) {
  state.itemsSearchQuery = (e.target.value || '').trim();
  if (catalogDebounceTimer) clearTimeout(catalogDebounceTimer);
  catalogDebounceTimer = setTimeout(() => {
    catalogDebounceTimer = null;
    void fetchCatalogPage({ reset: true });
  }, SEARCH_DEBOUNCE_MS);
}

export function selectCategory(cat) {
  state.selectedCategory = cat;
  renderCatalogPills();
  void fetchCatalogPage({ reset: true });
}

export function handleSubFilterChange() {
  const contSelect = document.getElementById('toolbar-storage-filter');
  const sortSelect = document.getElementById('toolbar-sort-select');
  if (contSelect) state.selectedContainerId = contSelect.value;
  if (sortSelect) state.selectedSort = sortSelect.value;
  void fetchCatalogPage({ reset: true });
}

export function clearAllCatalogFilters() {
  state.itemsSearchQuery = '';
  state.selectedCategory = '';
  state.selectedContainerId = '';
  const input = document.getElementById('items-search-input');
  if (input) input.value = '';
  const contSelect = document.getElementById('toolbar-storage-filter');
  if (contSelect) contSelect.value = '';
  renderCatalogPills();
  void fetchCatalogPage({ reset: true });
}

export function catalogPageNext() {
  const cp = state.catalogPage;
  if (!cp.hasMore || !cp.nextCursor) return;
  cp.scrollTop = 0;
  const scroller = getWorkspaceScroller();
  if (scroller) scroller.scrollTop = 0;
  void fetchCatalogPage({ pushCursor: cp.nextCursor });
}

export function catalogPagePrev() {
  const cp = state.catalogPage;
  if (!Array.isArray(cp.cursorStack) || cp.cursorStack.length === 0) return;
  const prev = cp.cursorStack.pop() || null;
  cp.scrollTop = 0;
  const scroller = getWorkspaceScroller();
  if (scroller) scroller.scrollTop = 0;
  void fetchCatalogPage({ cursor: prev || null });
}

export function retryCatalogLoad() {
  void fetchCatalogPage({ cursor: state.catalogPage.currentCursor });
}

export function renderItemCard(item) {
  const safeItemId = Number(item.id);
  const hasQty = item.quantity !== null && item.quantity !== undefined;
  const qtyBadge = hasQty
    ? `<span class="item-qty-badge">${Number(item.quantity)} ${escapeHtml(item.unit || 'pcs')}</span>`
    : '';

  const hier = getLocationHierarchy(item.location_id);
  const effectivePlacement = (item.placement || hier.placement || '').trim();
  const parentLine = hier.room
    ? `${hier.roomName}${hier.unit ? ' · ' + hier.unitName : ''}`
    : hier.unit
      ? `Needs a home · ${hier.unitName}`
      : UNASSIGNED_ROOM_LABEL;
  const safeUnitId = Number(hier.unit?.id || item.location_id || 0);
  const safeDrawerId = Number(hier.drawer?.id || item.location_id || 0);
  const thumb = sanitizePhotoUrl(item.item_thumbnail || item.item_photo);

  return `
    <div class="item-card" data-action="navToItem" ${dataArgsAttr([safeItemId])}>
      <div class="item-card-header">
        ${thumb ? `<img class="item-card-thumb" src="${escapeHtml(thumb)}" alt="" loading="lazy" style="width:44px;height:44px;object-fit:cover;border-radius:8px;flex-shrink:0;">` : ''}
        <div style="min-width:0;flex:1;">
          <div style="display: flex; gap: 0.4rem; align-items: center; margin-bottom: 0.2rem; flex-wrap: wrap;">
            ${item.category ? `<span class="item-card-category">${escapeHtml(item.category)}</span>` : ''}
          </div>
          <h2 class="item-card-name"><button type="button" class="card-title-btn" data-action="navToItem" ${dataArgsAttr([safeItemId])} data-stop-propagation>${escapeHtml(item.name)}</button></h2>
          ${item.serial_or_part_number ? `<span class="item-card-serial">${escapeHtml(item.serial_or_part_number)}</span>` : ''}
        </div>
        ${qtyBadge}
      </div>

      <button
        type="button"
        class="item-card-loc-box"
        aria-label="Show ${escapeHtml(item.name)} in container"
        data-action="locateDrawerInUnit"
        ${dataArgsAttr([safeUnitId, safeDrawerId])}
        data-stop-propagation
        title="Show in container"
      >
        <span class="item-card-loc-parent">${escapeHtml(parentLine)}</span>
        <span class="item-card-loc-bin">↳ ${escapeHtml(hier.drawerName)}</span>
        ${effectivePlacement ? `<span class="placement-pill">📍 ${escapeHtml(effectivePlacement)}</span>` : ''}
      </button>

      <div class="item-card-footer">
        <span>Seen ${escapeHtml(formatDate(item.last_seen_at))}</span>
        <span style="color: var(--accent-text); font-weight: 700;">Open →</span>
      </div>
    </div>
  `;
}
