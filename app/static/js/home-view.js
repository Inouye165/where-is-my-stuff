/**
 * Home Places View, Hero Search, Camera Snap Search & 'Needs a Home' View
 */
import { apiGet, apiPatch, apiPost, apiUpload } from './api.js';
import { renderItemCard } from './catalog-view.js';
import { dataArgsAttr, escapeHtml, pluralize, sanitizePhotoUrl, showToast } from './dom.js';
import { formatSlotCoord } from './grid-designer.js';
import { getRoomIconName, lucideIcon } from './icons.js';
import { renderMobileFindView, shouldUseMobileCompanion } from './mobile-views.js';
import { chooseAddAction, openAddItemModal } from './item-storage-modals.js';
import { registerDesktopPhotoHandler, requestPhotoForInput } from './phone-capture.js';
import { compressImageFile } from './photo-compress.js';
import { navToHome } from './router.js';
import {
  formatHumanPath,
  getLocationHierarchy,
  getLocType,
  getNeedsHomeCounts,
  getQuickMoveRoomChoices,
  getSubtreeItems,
  getUnassignedContainers,
  getUnassignedLooseItems,
  isUnknownPlaceholder,
  loadAllData,
  loadRecentItems,
  saveJsonStorage,
  state,
  UNASSIGNED_ROOM_LABEL
} from './state.js';
import { ensureRoomExists, renderStickyContextBar } from './views-shared.js';


export const HOME_SEARCH_HINTS = [
  'Example: "something to cut cardboard"',
  'Example: "usb charger" or "battery"',
  'Example: "drill" or "tape"',
  'Example: "cooling fan" or "switch"'
];

// ============================================================================
// 1. ZERO-SCROLL HOME VIEW ('Places') + HERO SEARCH + 'NEEDS A HOME' TILE
// ============================================================================
export function renderHomePlacesView() {
  if (shouldUseMobileCompanion()) {
    renderMobileFindView();
    return;
  }
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  workspace.classList.remove('is-unit-view');
  workspace.classList.add('is-home-canvas');

  const totalItemsCount = Number.isFinite(state.itemsTotal) ? state.itemsTotal : state.items.length;
  const totalContainersCount = state.containers.length;
  const totalRoomsCount = state.namedRooms.length;
  const { totalUnassignedCount: unassignedItemsCount } = getNeedsHomeCounts();
  const placedItemsCount = Math.max(0, totalItemsCount - unassignedItemsCount);
  const organizedPct = totalItemsCount > 0 ? Math.round((placedItemsCount / totalItemsCount) * 100) : 100;

  const currentHint = HOME_SEARCH_HINTS[state.homeSearchHintIndex % HOME_SEARCH_HINTS.length];
  const hasSearchOpen = Boolean(state.homeSearchQuery || state.photoSearchPreviewUrl || state.photoSearchLoading);

  workspace.innerHTML = `
    <h1 class="sr-only">WhereIsMyStuff — Spaces and Inventory Search</h1>
    <div class="home-canvas-inner">
      <div class="home-top-bar">
        <div class="home-search-header">
          <div class="hero-search-bar">
            ${lucideIcon('search', 'hero-search-icon', 20)}
            <input
              type="text"
              id="home-search-input"
              class="hero-search-input"
              aria-label="Search inventory"
              placeholder="What are you looking for?"
              value="${escapeHtml(state.homeSearchQuery)}"
              autocomplete="off"
              data-input-action="handleHomeSearchInput"
            >
            <button
              type="button"
              id="home-search-clear-btn"
              class="hero-search-clear"
              style="display: ${hasSearchOpen ? 'inline-flex' : 'none'};"
              data-action="clearHomeSearch"
              aria-label="Clear search"
            >
              ${lucideIcon('x', '', 16)}
            </button>
            <button
              type="button"
              class="hero-camera-btn"
              data-action="openHomeCameraSnap"
              title="Search by photo"
              aria-label="Search by photo"
            >
              ${lucideIcon('camera', '', 20)}
            </button>
          </div>
          <div id="home-search-panel" class="home-search-panel ${hasSearchOpen ? 'open' : ''}" aria-live="polite"></div>
        </div>
        <div class="home-meta-row">
          <div class="hero-search-examples" id="home-search-subtext">${escapeHtml(currentHint)}</div>
          <div class="home-stats-pills" id="home-total-line">
            <span class="home-stat-pill">${escapeHtml(pluralize(totalItemsCount, 'item'))}</span>
            <span class="home-stat-pill">${escapeHtml(pluralize(totalContainersCount, 'container'))}</span>
            <span class="home-stat-pill">${escapeHtml(pluralize(totalRoomsCount, 'space'))}</span>
            ${totalItemsCount > 0 ? `
              <span class="home-stat-pill ${organizedPct === 100 ? 'is-success' : 'is-progress'}" title="${placedItemsCount} of ${totalItemsCount} items placed in a space">
                <span class="home-progress-dot"></span>
                ${organizedPct === 100 ? 'All organized' : `${organizedPct}% put away`}
              </span>
            ` : ''}
          </div>
        </div>
      </div>

      <div class="home-main-columns">
        <div id="home-stage-body" class="home-rooms-stage"></div>
        <aside id="home-right-col" class="home-right-col" aria-label="Recently added"></aside>
      </div>
    </div>
  `;

  renderHomeStageBody();
  renderHomeSearchPanel();
  renderHomeRightColumn();
}

let homePhotoSearchSeq = 0;
let homeTextSearchSeq = 0;
let homeTextSearchTimer = null;

async function runHomeTextSearch(query) {
  const reqSeq = ++homeTextSearchSeq;
  state.homeSearchLoading = true;
  renderHomeSearchPanel();
  try {
    const res = await apiGet(`/api/v1/search?q=${encodeURIComponent(query)}&limit=50`, 'Could not search items.');
    if (reqSeq !== homeTextSearchSeq) return;
    state.homeSearchResults = Array.isArray(res?.items) ? res.items : [];
    state.homeSearchLoading = false;
    renderHomeSearchPanel();
  } catch {
    if (reqSeq !== homeTextSearchSeq) return;
    state.homeSearchResults = [];
    state.homeSearchLoading = false;
    renderHomeSearchPanel();
  }
}

export function handleHomeSearchInput(e) {
  const val = e.target.value || '';
  state.homeSearchQuery = val.trim();
  if (homeTextSearchTimer) {
    clearTimeout(homeTextSearchTimer);
    homeTextSearchTimer = null;
  }
  if (!state.homeSearchQuery && !state.photoSearchPreviewUrl) {
    state.photoSearchLoading = false;
  }

  const clearBtn = document.getElementById('home-search-clear-btn');
  if (clearBtn) {
    clearBtn.style.display = (val.length > 0 || state.photoSearchPreviewUrl) ? 'inline-flex' : 'none';
  }

  if (!state.homeSearchQuery) {
    homeTextSearchSeq += 1;
    state.homeSearchResults = null;
    state.homeSearchLoading = false;
    renderHomeSearchPanel();
    return;
  }

  state.homeSearchLoading = true;
  renderHomeSearchPanel();
  const q = state.homeSearchQuery;
  homeTextSearchTimer = setTimeout(() => {
    homeTextSearchTimer = null;
    runHomeTextSearch(q);
  }, 100);
}

export function clearHomeSearch() {
  homePhotoSearchSeq += 1;
  homeTextSearchSeq += 1;
  if (homeTextSearchTimer) {
    clearTimeout(homeTextSearchTimer);
    homeTextSearchTimer = null;
  }
  state.homeSearchQuery = '';
  state.homeSearchResults = null;
  state.homeSearchLoading = false;
  if (state.photoSearchPreviewUrl) {
    try {
      URL.revokeObjectURL(state.photoSearchPreviewUrl);
    } catch { }
  }
  state.photoSearchPreviewUrl = '';
  state.photoSearchLoading = false;

  const fileInput = document.getElementById('home-photo-search-input');
  if (fileInput) fileInput.value = '';

  const input = document.getElementById('home-search-input');
  if (input) {
    input.value = '';
    input.focus();
  }
  const clearBtn = document.getElementById('home-search-clear-btn');
  if (clearBtn) clearBtn.style.display = 'none';
  renderHomeSearchPanel();
}


export function openHomeCameraSnap() {
  const fileInput = document.getElementById('home-photo-search-input');
  if (fileInput) {
    requestPhotoForInput('home-photo-search-input');
  } else {
    chooseAddAction('snap');
  }
}

registerDesktopPhotoHandler('home-photo-search-input', {
  label: 'Search by photo',
  onPhotoReceived: async (photo) => {
    const safeUrl = sanitizePhotoUrl(photo.original_path);
    if (!safeUrl) return;
    try {
      const blobController = new AbortController();
      const blobTimer = setTimeout(() => blobController.abort(), 30000);
      let resp;
      try {
        resp = await fetch(safeUrl, { signal: blobController.signal });
      } finally {
        clearTimeout(blobTimer);
      }
      const blob = await resp.blob();
      const file = new File([blob], photo.filename || 'phone-photo.jpg', {
        type: blob.type || 'image/jpeg',
      });
      await handleHomePhotoSearch({ target: { files: [file] } });
    } catch {
      showToast('Could not load photo from phone.', 'error');
    }
  },
});

export async function handleHomePhotoSearch(e) {
  const file = e && e.target && e.target.files && e.target.files[0];
  if (!file) return;

  const reqSeq = ++homePhotoSearchSeq;

  if (state.photoSearchPreviewUrl) {
    try {
      URL.revokeObjectURL(state.photoSearchPreviewUrl);
    } catch { }
  }
  state.photoSearchPreviewUrl = URL.createObjectURL(file);
  state.photoSearchLoading = true;

  const clearBtn = document.getElementById('home-search-clear-btn');
  if (clearBtn) clearBtn.style.display = 'inline-flex';
  renderHomeSearchPanel();

  try {
    const fd = new FormData();
    fd.append('file', file);
    const res = await apiUpload('/api/v1/search/photo', fd, 'Could not search by photo.', { timeoutMs: 70000 });
    if (reqSeq !== homePhotoSearchSeq) return;
    homeTextSearchSeq += 1;
    state.photoSearchLoading = false;
    state.homeSearchLoading = false;
    state.homeSearchResults = Array.isArray(res?.items) ? res.items : [];
    if (res && res.vision_error) {
      showToast(res.vision_error, 'error');
    }
    if (res && res.query) {
      state.homeSearchQuery = res.query;
      const input = document.getElementById('home-search-input');
      if (input) input.value = res.query;
    }
    renderHomeSearchPanel();
  } catch (err) {
    if (reqSeq !== homePhotoSearchSeq) return;
    state.photoSearchLoading = false;
    showToast(err.message || 'Photo search failed.', 'error');
    renderHomeSearchPanel();
  }
}

function buildHomeTiles() {
  const { unassignedContainers, looseItemsCount, totalUnassignedCount } = getNeedsHomeCounts();
  const hasNeedsHome = unassignedContainers.length > 0 || looseItemsCount > 0;

  let needsHomeBanner = null;
  if (hasNeedsHome) {
    const subtitle = unassignedContainers.length > 0
      ? `${pluralize(totalUnassignedCount, 'item')} in ${pluralize(unassignedContainers.length, 'container')}`
      : `${pluralize(looseItemsCount, 'item')} to place`;

    needsHomeBanner = {
      count: unassignedContainers.length > 0 ? unassignedContainers.length : looseItemsCount,
      subtitle
    };
  }

  const populatedTiles = [];
  const emptyTiles = [];

  for (const room of state.namedRooms) {
    const containersInRoom = (room.children || []).filter(
      c => getLocType(c) === 'container' || (c.children && c.children.length > 0)
    );
    const containerCount = containersInRoom.length;
    const itemCount = room.total_item_count || 0;
    const photo = sanitizePhotoUrl(room.context_photo || room.container_photo || '');

    if (containerCount === 0 && itemCount === 0) {
      emptyTiles.push({
        kind: 'empty-room',
        id: room.id,
        name: room.name,
        iconName: getRoomIconName(room)
      });
    } else {
      const containerPreviews = containersInRoom.slice(0, 3).map(c => ({
        id: c.id,
        name: c.name,
        photo: sanitizePhotoUrl(c.container_photo || c.context_photo || ''),
        itemCount: c.total_item_count || 0
      }));
      populatedTiles.push({
        kind: 'room',
        id: room.id,
        name: room.name,
        iconName: getRoomIconName(room),
        photo,
        itemCount,
        containerCount,
        containerPreviews,
        subtitle: `${pluralize(itemCount, 'item')} · ${pluralize(containerCount, 'container')}`
      });
    }
  }

  populatedTiles.sort((a, b) => {
    if (b.itemCount !== a.itemCount) return b.itemCount - a.itemCount;
    return b.containerCount - a.containerCount;
  });

  const allTiles = [...populatedTiles, ...emptyTiles];
  if (allTiles.length === 0) {
    allTiles.push({ kind: 'add-room' }, { kind: 'add-item' });
  }

  const pages = [];
  let rest = allTiles.slice();
  while (rest.length > 0) {
    pages.push(rest.slice(0, 6));
    rest = rest.slice(6);
  }
  if (pages.length === 0) {
    pages.push([{ kind: 'add-room' }, { kind: 'add-item' }]);
  }

  return { needsHomeBanner, pages };
}

export function setHomePage(idx) {
  state.homePage = idx;
  renderHomeStageBody();
}

export function renderHomeStageBody() {
  const stageBody = document.getElementById('home-stage-body');
  if (!stageBody) return;

  const { needsHomeBanner, pages } = buildHomeTiles();
  const looseCount = getUnassignedContainers().length;
  if (state.homePage >= pages.length) state.homePage = 0;
  const activeTiles = pages[state.homePage] || [];

  stageBody.innerHTML = `
    ${needsHomeBanner ? `
      <div class="needs-home-banner" data-action="navToNeedsHome" ${dataArgsAttr([true])} role="button" tabindex="0">
        <div class="needs-home-banner-left">
          <span class="needs-home-pill">${Number(needsHomeBanner.count) || 0}</span>
          <div class="needs-home-banner-text">
            <h2 class="needs-home-banner-title">Needs a home</h2>
            <span class="needs-home-banner-sub">${escapeHtml(needsHomeBanner.subtitle)} waiting for a space</span>
          </div>
        </div>
        <span class="needs-home-banner-cta">View &amp; attach ${lucideIcon('chevronRight', '', 16)}</span>
      </div>
    ` : ''}

    <div class="home-section-hdr">
      <div class="home-section-title-wrap">
        <h2 class="home-section-title">Your spaces</h2>
        <span class="home-section-sub">Areas and rooms where your containers live</span>
      </div>
      <div class="home-section-actions">
        <button type="button" class="btn btn-secondary btn-sm" data-action="navToNeedsHome" ${dataArgsAttr([true])} title="View all containers and boxes not attached to a space">
          ${lucideIcon('inbox', '', 15)} Loose boxes${looseCount > 0 ? ` (${looseCount})` : ''}
        </button>
        <button type="button" class="btn btn-secondary btn-sm" data-action="openUnitSetupWizard" ${dataArgsAttr([null])} title="Add a box or container via Phone QR or manually (attach to a space later)">
          ${lucideIcon('plus', '', 15)} New container
        </button>
        <button type="button" class="btn btn-secondary btn-sm" data-action="openAddStorageModal" ${dataArgsAttr([null, 'room', { lockType: true }])}>
          ${lucideIcon('plus', '', 15)} New space
        </button>
      </div>
    </div>

    <div class="home-rooms-grid">
      ${activeTiles.map(tile => renderHomeTileHtml(tile)).join('')}
    </div>
    ${pages.length > 1 ? `
      <nav class="home-page-dots" aria-label="Spaces pages">
        ${pages.map((_, idx) => `
          <button
            type="button"
            class="page-dot-btn ${idx === state.homePage ? 'active' : ''}"
            data-action="setHomePage"
            ${dataArgsAttr([idx])}
            aria-label="Page ${idx + 1} of ${pages.length}"
            ${idx === state.homePage ? 'aria-current="page"' : ''}
          >
            Page ${idx + 1}
          </button>
        `).join('')}
      </nav>
    ` : ''}
  `;
}

function renderHomeTileHtml(tile) {
  if (tile.kind === 'add-room') {
    const sub = state.namedRooms.length === 0 ? 'No spaces added yet' : 'Create a new space';
    return `
      <div class="room-tile add-room-tile" data-action="openAddStorageModal" ${dataArgsAttr([null, 'room', { lockType: true }])} role="button" tabindex="0">
        <div class="room-tile-visual is-empty-visual">
          <div class="room-tile-empty-badge">${lucideIcon('plus', '', 24)}</div>
        </div>
        <div class="room-tile-footer">
          <div class="room-tile-title-row">
            <h2 class="room-tile-name">Add a space</h2>
          </div>
          <span class="room-tile-sub">${escapeHtml(sub)}</span>
        </div>
      </div>
    `;
  }

  if (tile.kind === 'add-item') {
    const totalCount = Number.isFinite(state.itemsTotal) ? state.itemsTotal : state.items.length;
    const sub = totalCount === 0 ? 'Snap a photo or type an item' : 'Add something new';
    return `
      <div class="room-tile add-room-tile" data-action="chooseAddAction" ${dataArgsAttr(['item'])} role="button" tabindex="0">
        <div class="room-tile-visual is-empty-visual">
          <div class="room-tile-empty-badge">${lucideIcon('package', '', 24)}</div>
        </div>
        <div class="room-tile-footer">
          <div class="room-tile-title-row">
            <h2 class="room-tile-name">Add an item</h2>
          </div>
          <span class="room-tile-sub">${escapeHtml(sub)}</span>
        </div>
      </div>
    `;
  }

  if (tile.kind === 'empty-room') {
    const safeId = Number(tile.id);
    return `
      <div
        class="room-tile is-dimmed-room"
        data-action="openUnitSetupWizard"
        ${dataArgsAttr([safeId])}
      >
        <div class="room-tile-visual is-empty-visual">
          <div class="room-tile-empty-badge">${lucideIcon(tile.iconName || 'home', '', 24)}</div>
          <div class="room-tile-floating-actions">
            <button
              type="button"
              class="room-tile-add-photo-btn"
              data-action="openQuickPhotoModal"
              ${dataArgsAttr([{ kind: 'spot', id: safeId, title: 'Add a photo' }])}
              data-stop-propagation
            >
              ${lucideIcon('camera', '', 13)}
              <span>Add a photo</span>
            </button>
            <div style="display: flex; align-items: center; gap: 0.35rem;">
              <button
                type="button"
                class="room-tile-edit-btn"
                title="Edit or remove ${escapeHtml(tile.name)}"
                aria-label="Edit or remove ${escapeHtml(tile.name)}"
                data-action="openEditStorageModal"
                ${dataArgsAttr([safeId])}
                data-stop-propagation
              >
                ${lucideIcon('pencil', '', 14)}
              </button>
              <button
                type="button"
                class="room-tile-plus-btn"
                title="Add container to ${escapeHtml(tile.name)}"
                aria-label="Add container to ${escapeHtml(tile.name)}"
                data-action="openUnitSetupWizard"
                ${dataArgsAttr([safeId])}
                data-stop-propagation
              >
                ${lucideIcon('plus', '', 15)}
              </button>
            </div>
          </div>
        </div>
        <div class="room-tile-footer">
          <div class="room-tile-title-row">
            <h2 class="room-tile-name"><button type="button" class="card-title-btn" data-action="openUnitSetupWizard" ${dataArgsAttr([safeId])} data-stop-propagation>${escapeHtml(tile.name)}</button></h2>
          </div>
          <span class="room-tile-sub">Empty so far — add your first container</span>
        </div>
      </div>
    `;
  }

  const safePhoto = sanitizePhotoUrl(tile.photo);
  const hasPhoto = Boolean(safePhoto);
  const safeId = Number(tile.id);
  const previews = Array.isArray(tile.containerPreviews) ? tile.containerPreviews : [];
  const previewPhotos = previews.filter(p => p.photo);

  return `
    <div class="room-tile ${hasPhoto ? 'has-photo' : 'no-photo'}" data-action="navToRoom" ${dataArgsAttr([safeId, true])}>
      <div class="room-tile-visual">
        ${hasPhoto ? `
          <img class="room-tile-cover-img" src="${escapeHtml(safePhoto)}" alt="${escapeHtml(tile.name)}" loading="lazy">
        ` : previewPhotos.length > 0 ? `
          <div class="room-tile-collage count-${Math.min(3, previewPhotos.length)}">
            ${previewPhotos.slice(0, 3).map(p => `
              <div class="room-tile-collage-cell">
                <img src="${escapeHtml(p.photo)}" alt="${escapeHtml(p.name)}" loading="lazy">
              </div>
            `).join('')}
          </div>
        ` : `
          <div class="room-tile-empty-badge">${lucideIcon(tile.iconName || 'home', '', 26)}</div>
        `}
        <div class="room-tile-floating-actions">
          ${!hasPhoto ? `
            <button
              type="button"
              class="room-tile-add-photo-btn"
              data-action="openQuickPhotoModal"
              ${dataArgsAttr([{ kind: 'spot', id: safeId, title: 'Add a photo' }])}
              data-stop-propagation
            >
              ${lucideIcon('camera', '', 13)}
              <span>Add a photo</span>
            </button>
          ` : ''}
          <button
            type="button"
            class="room-tile-edit-btn"
            title="Edit room"
            aria-label="Edit ${escapeHtml(tile.name)}"
            data-action="openEditStorageModal"
            ${dataArgsAttr([safeId])}
            data-stop-propagation
          >
            ${lucideIcon('pencil', '', 14)}
          </button>
        </div>
      </div>

      <div class="room-tile-footer">
        <div class="room-tile-title-row">
          <span class="room-tile-icon-chip">${lucideIcon(tile.iconName || 'home', '', 16)}</span>
          <h2 class="room-tile-name"><button type="button" class="card-title-btn" data-action="navToRoom" ${dataArgsAttr([safeId, true])} data-stop-propagation>${escapeHtml(tile.name)}</button></h2>
        </div>
        <span class="room-tile-sub">${escapeHtml(tile.subtitle)}</span>
        ${previews.length > 0 ? `
          <div class="room-tile-chips">
            ${previews.slice(0, 2).map(c => `
              <button
                type="button"
                class="room-container-chip"
                data-action="navToStorageUnit"
                ${dataArgsAttr([Number(c.id), true])}
                data-stop-propagation
                title="Open ${escapeHtml(c.name)}"
              >
                ${escapeHtml(c.name)}
              </button>
            `).join('')}
            ${tile.containerCount > 2 ? `<span class="room-container-more">+${tile.containerCount - 2}</span>` : ''}
          </div>
        ` : ''}
      </div>
    </div>
  `;
}

export function renderHomeSearchPanel() {
  const panel = document.getElementById('home-search-panel');
  if (!panel) return;

  const query = (state.homeSearchQuery || '').trim();
  const hasPhoto = Boolean(state.photoSearchPreviewUrl);
  if (!query && !hasPhoto && !state.photoSearchLoading) {
    panel.classList.remove('open');
    panel.innerHTML = '';
    return;
  }

  panel.classList.add('open');

  if (state.photoSearchLoading || state.homeSearchLoading) {
    panel.innerHTML = `
      <div class="search-panel-photo-bar">
        ${hasPhoto ? `<img class="search-panel-preview-img" src="${escapeHtml(state.photoSearchPreviewUrl)}" alt="Photo search">` : ''}
        <div class="search-panel-status">Looking for matching items...</div>
      </div>
    `;
    return;
  }

  const matchingItems = Array.isArray(state.homeSearchResults) ? state.homeSearchResults : [];
  const queryLow = query.toLowerCase();
  const locWords = query ? queryLow.split(/\s+/).filter(w => w.length > 0) : [];
  const matchingLocations = locWords.length > 0
    ? Array.from(state.locationMap.values())
      .map(loc => {
        if (isUnknownPlaceholder(loc)) return null;
        const nameLow = (loc.name || '').toLowerCase();
        const labelLow = (loc.label || '').toLowerCase();
        const placementLow = (loc.placement || '').toLowerCase();
        const coord = (Number(loc.grid_row) >= 1 && Number(loc.grid_col) >= 1)
          ? formatSlotCoord(loc.grid_row, loc.grid_col, loc.grid_row_span || 1, loc.grid_col_span || 1).toLowerCase()
          : '';
        const matched = locWords.every(tok =>
          nameLow.includes(tok)
          || (labelLow && labelLow.includes(tok))
          || (placementLow && placementLow.includes(tok))
          || (coord && coord.includes(tok))
        );
        if (!matched) return null;
        let score = 0;
        if (labelLow && labelLow === queryLow) score += 100;
        else if (labelLow && labelLow.startsWith(queryLow)) score += 70;
        else if (labelLow && labelLow.includes(queryLow)) score += 50;
        if (coord && coord === queryLow) score += 90;
        if (nameLow === queryLow) score += 80;
        else if (nameLow.startsWith(queryLow)) score += 40;
        else score += 10;
        return { loc, score };
      })
      .filter(Boolean)
      .sort((a, b) => b.score - a.score)
      .map(entry => entry.loc)
    : [];

  const photoHeader = hasPhoto
    ? `
      <div class="search-panel-photo-bar">
        <img class="search-panel-preview-img" src="${escapeHtml(state.photoSearchPreviewUrl)}" alt="Searched photo">
        <div class="search-panel-status">
          ${query ? `Matched keywords: <strong>${escapeHtml(query)}</strong>` : 'Type what is in this photo above to search'}
        </div>
      </div>
    `
    : '';

  if (matchingItems.length === 0 && matchingLocations.length === 0) {
    panel.innerHTML = `
      ${photoHeader}
      <div class="search-panel-empty">
        <div class="search-panel-empty-text">
          No match${query ? ` for "${escapeHtml(query)}"` : ''}.
        </div>
        <button type="button" class="btn btn-primary btn-sm" data-action="openAddItemWithPrefill" ${dataArgsAttr([query])}>
          ${lucideIcon('plus', '', 15)} Add it
        </button>
      </div>
    `;
    return;
  }

  panel.innerHTML = `
    ${photoHeader}
    <div class="search-panel-list">
      ${matchingItems.slice(0, 12).map(item => {
    const hier = getLocationHierarchy(item.location_id);
    const safePhoto = sanitizePhotoUrl(item.item_thumbnail || item.item_photo);
    const safeItemId = Number(item.id);
    return `
          <button type="button" class="search-result-row" data-action="navToItem" ${dataArgsAttr([safeItemId])}>
            <span class="search-result-thumb">
              ${safePhoto
        ? `<img src="${escapeHtml(safePhoto)}" alt="${escapeHtml(item.name)}" loading="lazy">`
        : lucideIcon('package', '', 20)
      }
            </span>
            <span class="search-result-info">
              <span class="search-result-name">${escapeHtml(item.name)}</span>
              <span class="search-result-place">${escapeHtml(hier.searchPath)}${(item.placement || hier.placement) ? ` · 📍 ${escapeHtml(item.placement || hier.placement)}` : ''}</span>
            </span>
          </button>
        `;
  }).join('')}
      ${matchingLocations.slice(0, 8).map(loc => {
    const ltype = getLocType(loc);
    const safeLocId = Number(loc.id);
    const clickActionName =
      ltype === 'room' || ltype === 'site'
        ? 'navToRoom'
        : ltype === 'container'
          ? 'navToStorageUnit'
          : 'navToDrawer';
    const hier = getLocationHierarchy(safeLocId);
    const parentUnitId = (hier.unit && Number(hier.unit.id) !== safeLocId) ? Number(hier.unit.id) : null;
    const placeStr = formatHumanPath(loc.full_path).replace(/\s*›\s*/g, ' > ');
    return `
          <div class="search-result-row-wrap">
            <button type="button" class="search-result-row" data-action="${clickActionName}" ${dataArgsAttr([safeLocId, true])}>
              <span class="search-result-thumb">${lucideIcon(getRoomIconName(loc), '', 20)}</span>
              <span class="search-result-info">
                <span class="search-result-name">${loc.label ? `<span class="box-label-badge">${escapeHtml(loc.label)}</span> ` : ''}${escapeHtml(loc.name)}</span>
                <span class="search-result-place">${escapeHtml(placeStr)}${loc.placement ? ` · 📍 ${escapeHtml(loc.placement)}` : ''}</span>
              </span>
              <span class="drawer-badge-count">${pluralize(loc.total_item_count || 0, 'item')}</span>
            </button>
            ${parentUnitId ? `
              <button
                type="button"
                class="btn btn-secondary btn-xs search-locate-btn"
                data-action="locateDrawerInUnit"
                ${dataArgsAttr([parentUnitId, safeLocId])}
                data-stop-propagation
                title="Highlight in organizer"
              >
                ${lucideIcon('crosshair', '', 13)} Locate
              </button>
            ` : ''}
          </div>
        `;
  }).join('')}
    </div>
  `;
}

export function renderHomeRightColumn() {
  const rightCol = document.getElementById('home-right-col');
  if (!rightCol) return;

  const totalCount = Number.isFinite(state.itemsTotal) ? state.itemsTotal : state.items.length;
  if (totalCount > 0 && state.recentItems === null && !state.recentLoading && !state.recentError) {
    state.recentLoading = true;
    void loadRecentItems(6)
      .then(() => {
        if (state.currentView === 'home' && document.getElementById('home-right-col')) {
          renderHomeRightColumn();
        }
      })
      .catch(() => {
        state.recentError = 'Could not load recent items.';
        if (state.currentView === 'home' && document.getElementById('home-right-col')) {
          renderHomeRightColumn();
        }
      })
      .finally(() => {
        state.recentLoading = false;
      });
  }

  const recentItems = Array.isArray(state.recentItems)
    ? state.recentItems.slice(0, 6)
    : [];

  const renderMiniItemRow = item => {
    const hier = getLocationHierarchy(item.location_id);
    const safePhoto = sanitizePhotoUrl(item.item_thumbnail || item.item_photo);
    const safeItemId = Number(item.id);
    return `
      <button type="button" class="right-col-item-row" data-action="navToItem" ${dataArgsAttr([safeItemId])}>
        <span class="right-col-thumb">
          ${safePhoto
        ? `<img src="${escapeHtml(safePhoto)}" alt="${escapeHtml(item.name)}" loading="lazy">`
        : lucideIcon('package', '', 16)
      }
        </span>
        <span class="right-col-item-text">
          <span class="right-col-item-name">${escapeHtml(item.name)}</span>
          <span class="right-col-item-place">${escapeHtml(hier.searchPath)}</span>
        </span>
      </button>
    `;
  };

  let recentBodyHtml = `<p class="right-col-empty">No items added yet. Items you add will show up here.</p>`;
  if (state.recentLoading && recentItems.length === 0) {
    recentBodyHtml = `<p class="right-col-empty" role="status">Loading recent items…</p>`;
  } else if (state.recentError && recentItems.length === 0) {
    recentBodyHtml = `<p class="right-col-empty" role="alert">${escapeHtml(state.recentError)}</p>`;
  } else if (recentItems.length > 0) {
    recentBodyHtml = `<div class="right-col-list">${recentItems.map(renderMiniItemRow).join('')}</div>`;
  }

  rightCol.innerHTML = `
    <section class="right-col-card right-col-recent-card">
      <div class="right-col-heading-row">
        <h3 class="right-col-heading">Recently added</h3>
        <button type="button" class="right-col-link-btn" data-action="switchAppTab" ${dataArgsAttr(['items'])}>View all →</button>
      </div>
      ${recentBodyHtml}
    </section>

    <section class="right-col-card right-col-actions-card">
      <h3 class="right-col-heading">Quick actions</h3>
      <div class="right-col-actions-grid">
        <button type="button" class="quick-action-tile" data-action="chooseAddAction" ${dataArgsAttr(['snap'])}>
          <span class="quick-action-icon">${lucideIcon('camera', '', 16)}</span>
          <span class="quick-action-text">
            <strong>Scan with Camera</strong>
            <span>Snap items or a drawer</span>
          </span>
        </button>
        <button type="button" class="quick-action-tile" data-action="chooseAddAction" ${dataArgsAttr(['manual'])}>
          <span class="quick-action-icon">${lucideIcon('package', '', 16)}</span>
          <span class="quick-action-text">
            <strong>Add Item</strong>
            <span>Save a single item quickly</span>
          </span>
        </button>
        <button type="button" class="quick-action-tile" data-action="chooseAddAction" ${dataArgsAttr(['location'])}>
          <span class="quick-action-icon">${lucideIcon('archive', '', 16)}</span>
          <span class="quick-action-text">
            <strong>Add Container</strong>
            <span>Box, cabinet, or shelf</span>
          </span>
        </button>
      </div>
    </section>
  `;
}

export function openAddItemWithPrefill(nameText) {
  openAddItemModal(null, null);
  const nameInput = document.getElementById('item-name');
  if (nameInput) nameInput.value = nameText;
}


// ============================================================================
export function skipNeedsHomeContainer(total) {
  if (total > 1) {
    state.needsHomeIndex = (state.needsHomeIndex + 1) % total;
    renderNeedsHomeView();
  }
}

export function renderNeedsHomeView() {
  if (shouldUseMobileCompanion()) {
    renderMobileFindView();
    return;
  }
  const workspace = document.getElementById('app-workspace');
  if (!workspace) return;
  workspace.classList.remove('is-home-canvas', 'is-unit-view');
  workspace.scrollTop = 0;

  const { unassignedContainers, looseItemsCount } = getNeedsHomeCounts();
  const unassignedItems = getUnassignedLooseItems();

  const headerActions = `
    <button type="button" class="btn btn-secondary btn-sm" data-action="openUnitSetupWizard" ${dataArgsAttr([null])}>
      ${lucideIcon('smartphone', '', 15)} Guided setup
    </button>
    <button type="button" class="btn btn-primary btn-sm" data-action="openAddStorageModal" ${dataArgsAttr([null, 'unit', { lockType: true }])}>
      ${lucideIcon('plus', '', 15)} New loose container
    </button>
  `;

  if (unassignedContainers.length === 0 && unassignedItems.length === 0 && looseItemsCount === 0) {
    state.needsHomeIndex = 0;
    workspace.innerHTML = `
      <div class="workspace-inner">
        ${renderStickyContextBar([{ label: `${UNASSIGNED_ROOM_LABEL} · Loose boxes` }], headerActions)}
        <div class="empty-state">
          <h3 class="empty-state-title">No loose containers or boxes</h3>
          <p class="empty-state-desc">All of your containers and boxes are currently attached to a space. You can add a loose container anytime and attach it to a room later.</p>
          <div style="display: flex; gap: 0.5rem; justify-content: center; flex-wrap: wrap;">
            <button type="button" class="btn btn-primary" data-action="openAddStorageModal" ${dataArgsAttr([null, 'unit', { lockType: true }])}>+ Add loose container</button>
            <button type="button" class="btn btn-secondary" data-action="navToHome">Back to Spaces</button>
          </div>
        </div>
      </div>
    `;
    return;
  }

  const roomChoices = getQuickMoveRoomChoices();

  workspace.innerHTML = `
    <div class="workspace-inner">
      ${renderStickyContextBar([{ label: `${UNASSIGNED_ROOM_LABEL} · Loose boxes` }], headerActions)}

      ${unassignedContainers.length > 0 ? `
        <div class="detail-section">
          <div class="loose-section-hdr">
            <span class="detail-section-title" style="margin: 0;">
              Loose containers &amp; boxes (${unassignedContainers.length})
            </span>
            <span class="loose-section-sub">Not attached to a space yet — open to manage contents or attach to a space anytime.</span>
          </div>
          <div class="loose-containers-grid">
            ${unassignedContainers.map(c => {
    const safeId = Number(c.id);
    const ltype = getLocType(c);
    const isLeafBox = ['box', 'kit', 'bin', 'drawer', 'cubby', 'compartment'].includes(ltype)
      && (!Array.isArray(c.children) || c.children.length === 0);
    const photosArr = Array.isArray(c.photos) ? c.photos : [];
    const matchingContainerPhoto = photosArr.find(
      (p) => (c.container_photo && p.photo_path === c.container_photo) || p.photo_type === 'container'
    );
    const photo = sanitizePhotoUrl(
      matchingContainerPhoto?.thumbnail_path
      || c.container_photo
      || matchingContainerPhoto?.photo_path
      || photosArr[0]?.thumbnail_path
      || photosArr[0]?.photo_path
      || c.context_photo
      || ''
    );
    const itemCount = getSubtreeItems(safeId).length || Number(c.total_item_count || 0);
    const drawerCount = Array.isArray(c.children) ? c.children.length : 0;
    const openActionName = isLeafBox ? 'navToDrawer' : 'navToStorageUnit';
    const openActionArgs = [safeId, true];
    const attachActionName = isLeafBox ? 'openMoveBoxModal' : 'openMoveContainerModal';
    const attachActionArgs = [safeId];
    return `
                <div class="loose-container-card">
                  <div class="loose-container-top" data-action="${openActionName}" ${dataArgsAttr(openActionArgs)} role="button" tabindex="0">
                    <div class="loose-container-thumb">
                      ${photo
        ? `<img src="${escapeHtml(photo)}" alt="${escapeHtml(c.name)}" loading="lazy">`
        : lucideIcon(isLeafBox ? 'package' : 'archive', '', 28)
      }
                    </div>
                    <div class="loose-container-info">
                      <div class="loose-container-title-row">
                        ${c.label ? `<span class="box-label-badge">${escapeHtml(c.label)}</span>` : ''}
                        <h3 class="loose-container-name">${escapeHtml(c.name)}</h3>
                      </div>
                      <p class="loose-container-meta">
                        ${isLeafBox ? 'Loose box' : (drawerCount > 0 ? pluralize(drawerCount, 'drawer') : 'Container')} · ${pluralize(itemCount, 'item')}
                      </p>
                    </div>
                  </div>
                  <div class="loose-container-actions">
                    <button type="button" class="btn btn-secondary btn-xs" data-action="${openActionName}" ${dataArgsAttr(openActionArgs)}>Open</button>
                    <button type="button" class="btn btn-primary btn-xs" data-action="${attachActionName}" ${dataArgsAttr(attachActionArgs)}>
                      ${lucideIcon('arrowRight', '', 13)} Attach to space…
                    </button>
                  </div>
                  ${roomChoices.length > 0 ? `
                    <div class="loose-quick-attach">
                      <span class="loose-quick-attach-lbl">Where does this live?</span>
                      ${roomChoices.slice(0, 4).map(r => `
                        <button
                          type="button"
                          class="move-room-pill"
                          data-action="quickMoveContainerToRoom"
                          ${dataArgsAttr([safeId, r.id ? Number(r.id) : null, r.name, r.emoji])}
                        >${escapeHtml(r.name)}</button>
                      `).join('')}
                    </div>
                  ` : ''}
                </div>
              `;
  }).join('')}
          </div>
        </div>
      ` : ''}

      ${unassignedItems.length > 0 ? `
        <div class="detail-section">
          <span class="detail-section-title">Loose Items to Place (${unassignedItems.length})</span>
          <div class="items-grid">
            ${unassignedItems.map(item => renderItemCard(item)).join('')}
          </div>
        </div>
      ` : ''}
    </div>
  `;
}

export async function quickMoveContainerToRoom(containerId, roomId, roomName, emoji) {
  try {
    let targetRoomId = roomId;
    if (!targetRoomId) {
      const created = await ensureRoomExists(roomName, emoji || '🏠');
      targetRoomId = created.id;
    }

    const container = state.locationMap.get(containerId);
    await apiPatch(
      `/api/v1/locations/${containerId}`,
      { parent_id: targetRoomId },
      'Could not move container.'
    );

    showToast(`Moved "${container ? container.name : 'Container'}" to ${roomName}`);
    await loadAllData();

    const { unassignedContainers: remContainers, looseItemsCount: remLoose } = getNeedsHomeCounts();
    if (
      state.currentView === 'needs-home' &&
      remContainers.length === 0 &&
      remLoose === 0
    ) {
      navToHome();
    }
  } catch (err) {
    showToast(err.message, 'error');
  }
}

