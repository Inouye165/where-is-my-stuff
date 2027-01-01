/**
 * Items Catalog & Workbench View
 */
import { dataArgsAttr, escapeHtml, formatDate } from './dom.js';
import { renderMobileFindView, shouldUseMobileCompanion } from './mobile-views.js';
import { getLocationHierarchy, getSubtreeItems, state, UNASSIGNED_ROOM_LABEL } from './state.js';

// ============================================================================
// 4. ITEMS TAB & IN-USE TAB
// ============================================================================
export function renderCatalogView() {
  if (shouldUseMobileCompanion()) {
    renderMobileFindView();
    return;
  }
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  workspace.classList.remove('is-home-canvas', 'is-unit-view');

  let filtered = state.items.slice();

  if (state.itemsSearchQuery) {
    const q = state.itemsSearchQuery.toLowerCase();
    filtered = filtered.filter(item => {
      const hier = getLocationHierarchy(item.location_id);
      const effectivePlacement = (item.placement || hier.placement || '').toLowerCase();
      return (
        (item.name && item.name.toLowerCase().includes(q)) ||
        (item.serial_or_part_number && item.serial_or_part_number.toLowerCase().includes(q)) ||
        (item.category && item.category.toLowerCase().includes(q)) ||
        (item.tags && item.tags.toLowerCase().includes(q)) ||
        (item.description && item.description.toLowerCase().includes(q)) ||
        (effectivePlacement && effectivePlacement.includes(q)) ||
        hier.humanPath.toLowerCase().includes(q)
      );
    });
  }

  if (state.selectedCategory) {
    filtered = filtered.filter(item => item.category === state.selectedCategory);
  }

  if (state.selectedContainerId) {
    const target = state.locationMap.get(parseInt(state.selectedContainerId, 10));
    if (target) {
      const allowed = new Set(getSubtreeItems(target.id).map(item => item.id));
      filtered = filtered.filter(item => allowed.has(item.id));
    }
  }

  if (state.selectedSort === 'name_asc') {
    filtered.sort((a, b) => a.name.localeCompare(b.name));
  } else if (state.selectedSort === 'recent_seen') {
    filtered.sort((a, b) => new Date(b.last_seen_at || 0) - new Date(a.last_seen_at || 0));
  } else if (state.selectedSort === 'qty_desc') {
    filtered.sort((a, b) => (b.quantity || 0) - (a.quantity || 0));
  }

  const existingResults = document.getElementById('items-catalog-results');
  const existingPills = document.getElementById('items-category-pills');
  if (!existingResults || !existingPills) {
    workspace.innerHTML = `
      <h1 class="sr-only">All Inventory Items</h1>
      <div class="workspace-inner">
        <div class="items-page-controls">
          <div class="items-search-and-sort">
            <div class="items-search-box">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <circle cx="11" cy="11" r="8"></circle>
                <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
              </svg>
              <input
                type="text"
                id="items-search-input"
                aria-label="Search all items"
                placeholder="Search all ${state.items.length} items..."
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
  } else {
    // Toolbar persists across re-renders to keep input focus; refresh data-derived parts.
    const searchInput = document.getElementById('items-search-input');
    if (searchInput) searchInput.placeholder = `Search all ${state.items.length} items...`;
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

  const pillsEl = document.getElementById('items-category-pills');
  if (pillsEl) {
    pillsEl.innerHTML = `
      <button type="button" class="category-pill ${!state.selectedCategory ? 'active' : ''}" data-action="selectCategory" ${dataArgsAttr([''])}>
        All (${state.items.length})
      </button>
      ${state.categories.map(cat => {
      const count = state.items.filter(i => i.category === cat).length;
      return `
          <button type="button" class="category-pill ${state.selectedCategory === cat ? 'active' : ''}" data-action="selectCategory" ${dataArgsAttr([cat])}>
            ${escapeHtml(cat)} (${count})
          </button>
        `;
    }).join('')}
    `;
  }

  const resultsEl = document.getElementById('items-catalog-results');
  if (resultsEl) {
    if (state.items.length === 0) {
      resultsEl.innerHTML = `
        <div class="empty-state">
          <h2 class="empty-state-title">No items added yet</h2>
          <p class="empty-state-desc">Add your first item to start tracking where things live.</p>
          <button type="button" class="btn btn-primary btn-sm" data-action="chooseAddAction" ${dataArgsAttr(['item'])}>+ Add item</button>
        </div>
      `;
    } else if (filtered.length === 0) {
      resultsEl.innerHTML = `
        <div class="empty-state">
          <h2 class="empty-state-title">No matching items</h2>
          <p class="empty-state-desc">Try clearing filters or searching with another word.</p>
          <button type="button" class="btn btn-secondary btn-sm" data-action="clearAllCatalogFilters">Reset filters</button>
        </div>
      `;
    } else {
      resultsEl.innerHTML = `
        <div class="items-grid">
          ${filtered.map(item => renderItemCard(item)).join('')}
        </div>
      `;
    }
  }
}

export function handleItemsSearchInput(e) {
  state.itemsSearchQuery = (e.target.value || '').trim();
  renderCatalogView();
}

export function selectCategory(cat) {
  state.selectedCategory = cat;
  renderCatalogView();
}

export function handleSubFilterChange() {
  const contSelect = document.getElementById('toolbar-storage-filter');
  const sortSelect = document.getElementById('toolbar-sort-select');
  if (contSelect) state.selectedContainerId = contSelect.value;
  if (sortSelect) state.selectedSort = sortSelect.value;
  renderCatalogView();
}

export function clearAllCatalogFilters() {
  state.itemsSearchQuery = '';
  state.selectedCategory = '';
  state.selectedContainerId = '';
  const input = document.getElementById('items-search-input');
  if (input) input.value = '';
  renderCatalogView();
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

  return `
    <div class="item-card" data-action="navToItem" ${dataArgsAttr([safeItemId])}>
      <div class="item-card-header">
        <div>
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

