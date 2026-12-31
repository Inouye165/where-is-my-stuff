/**
 * Application State, Starter Room Presets & Spatial Hierarchy Indexing
 */
import { apiGet } from './api.js';
import { escapeHtml, showToast } from './dom.js';

export const UNASSIGNED_ROOM_LABEL = 'Needs a home';

export const ROOM_EMOJI_KEYWORDS = [
  { match: /garage|workshop|shop|tool|shed/i, emoji: '🔧' },
  { match: /office|desk|study|computer/i, emoji: '💻' },
  { match: /bed|guest|nursery|kids/i, emoji: '🛏️' },
  { match: /closet|hall|coat|wardrobe|pantry/i, emoji: '🚪' },
  { match: /kitchen|dining/i, emoji: '🍳' },
  { match: /living|family|den|lounge/i, emoji: '🛋️' },
  { match: /laundry|utility|mud/i, emoji: '🧺' },
  { match: /car|truck|van|rv/i, emoji: '🚗' },
  { match: /yard|patio|garden|porch/i, emoji: '🌿' },
  { match: /attic|basement|cellar|storage|locker/i, emoji: '📦' }
];

export function loadJsonStorage(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

export function saveJsonStorage(key, val) {
  try {
    localStorage.setItem(key, JSON.stringify(val));
  } catch { }
}

export const state = {
  items: [],
  itemsTotal: 0,
  trashedCount: 0,
  categoryCounts: {},
  fullInventoryLoaded: false,
  locations: [],
  locationMap: new Map(),
  namedRooms: [],
  containers: [],
  containerIdSet: new Set(),
  categories: [],
  recentItems: null,
  catalogPage: {
    items: [],
    total: 0,
    nextCursor: null,
    hasMore: false,
    cursorStack: [],
    currentCursor: null,
    loading: false,
    loaded: false,
    error: '',
    query: '',
    category: '',
    containerId: '',
    sort: 'name_asc',
    scrollTop: 0
  },

  // Navigation State
  activeTab: 'places',
  currentView: 'home',
  currentLocationId: null,
  spotlightDrawerId: null,
  historyStack: [],
  homePage: 0,

  // Search & Filter State
  homeSearchQuery: '',
  homeSearchResults: null,
  homeSearchLoading: false,
  homeSearchHintIndex: 0,
  photoSearchPreviewUrl: '',
  photoSearchLoading: false,
  unitQuickSearchQuery: '',
  unitGridZoom: {},
  globalView: loadJsonStorage('wims_global_view', { mode: 'zoom', zoom: 1 }),
  needsHomeIndex: 0,
  itemsSearchQuery: '',
  selectedCategory: '',
  selectedContainerId: '',
  selectedSort: 'name_asc',

  // Active Modals / Sheets
  storageTypeChoice: 'unit',
  quickPhotoTarget: null,
  roomEmojis: loadJsonStorage('wims_room_emojis', {}),

  // Theme ('system' | 'light' | 'dark')
  themePref: (typeof localStorage !== 'undefined' && localStorage.getItem('wims_theme_pref')) || 'dark',
  spotlightTimer: null,
  onWorkspaceRefresh: null,
  onCatalogRefresh: null,
  onCatalogClear: null,
  recentLoading: false,
  recentError: ''
};

export function isUnknownPlaceholder(loc) {
  if (!loc || !loc.name) return false;
  return loc.name.trim().toLowerCase() === 'unknown location';
}

export function getLocType(loc) {
  return (loc && (loc.location_type || loc.type)) || 'room';
}

export function indexLocations() {
  state.locationMap.clear();
  const rawRooms = [];
  const rawContainers = [];

  function walk(node, parentNode = null, ancestorCrumbs = []) {
    state.locationMap.set(node.id, node);
    const crumb = {
      id: node.id,
      name: node.name,
      label: node.label || null,
      placement: node.placement || null,
      location_type: node.location_type || 'other',
    };
    const nextCrumbs = [...ancestorCrumbs, crumb];
    if (!Array.isArray(node.breadcrumbs) || node.breadcrumbs.length === 0) {
      node.breadcrumbs = nextCrumbs;
    }
    if (!node.full_path) {
      node.full_path = nextCrumbs.map((c) => c.name).join(' > ');
    }
    const ltype = getLocType(node);
    const parentType = parentNode ? getLocType(parentNode) : null;
    const isTopOrRoomChild = !parentNode
      || parentType === 'room'
      || parentType === 'site'
      || isUnknownPlaceholder(parentNode);

    if (!node.parent_id && (ltype === 'room' || ltype === 'site') && !isUnknownPlaceholder(node)) {
      rawRooms.push(node);
    }

    const isUnassignedTopLevel = (!parentNode || isUnknownPlaceholder(parentNode))
      && !isUnknownPlaceholder(node)
      && ltype !== 'room'
      && ltype !== 'site';

    if (
      ltype === 'container' ||
      isUnassignedTopLevel ||
      (isTopOrRoomChild && node.children && node.children.length > 0 && ltype !== 'room' && ltype !== 'site')
    ) {
      rawContainers.push(node);
    }

    if (node.children && node.children.length > 0) {
      for (const child of node.children) {
        walk(child, node, nextCrumbs);
      }
    }
  }

  for (const root of state.locations) {
    walk(root, null);
  }

  const byName = new Map();
  for (const r of rawRooms) {
    const key = r.name.trim().toLowerCase();
    if (!byName.has(key)) {
      byName.set(key, [r]);
    } else {
      byName.get(key).push(r);
    }
  }

  state.namedRooms = [];
  for (const group of byName.values()) {
    if (group.length === 1) {
      state.namedRooms.push(group[0]);
    } else {
      const nonEmpty = group.filter(
        r => (r.child_count || 0) > 0 || (r.total_item_count || 0) > 0 || r.context_photo || r.container_photo
      );
      if (nonEmpty.length > 0) {
        for (const r of nonEmpty) state.namedRooms.push(r);
      } else {
        state.namedRooms.push(group[0]);
      }
    }
  }

  state.containers = rawContainers;
  state.containerIdSet = new Set(rawContainers.map(c => c.id));
  _containersCacheRef = state.containers;
  _containersCacheLen = rawContainers.length;
}

let _containersCacheRef = null;
let _containersCacheLen = -1;
let _itemsIndexRef = null;
let _itemsIndexLen = -1;
let _itemsByLocationId = new Map();
let _lastLocDropdownSig = null;
let _lastCatDatalistSig = null;

function getItemsByLocationMap() {
  const items = Array.isArray(state.items) ? state.items : [];
  if (_itemsIndexRef !== items || _itemsIndexLen !== items.length) {
    const map = new Map();
    for (const item of items) {
      if (!item || !item.location_id) continue;
      const locId = Number(item.location_id);
      let bucket = map.get(locId);
      if (!bucket) {
        bucket = [];
        map.set(locId, bucket);
      }
      bucket.push(item);
    }
    _itemsByLocationId = map;
    _itemsIndexRef = items;
    _itemsIndexLen = items.length;
  }
  return _itemsByLocationId;
}

export function getRoomEmoji(roomOrName) {
  if (!roomOrName) return '🏠';
  if (typeof roomOrName === 'object') {
    if (state.roomEmojis[roomOrName.id]) return state.roomEmojis[roomOrName.id];
    if (state.roomEmojis[roomOrName.name.toLowerCase()]) return state.roomEmojis[roomOrName.name.toLowerCase()];
  }
  const name = typeof roomOrName === 'string' ? roomOrName : roomOrName.name;
  if (state.roomEmojis[name.toLowerCase()]) return state.roomEmojis[name.toLowerCase()];

  for (const entry of ROOM_EMOJI_KEYWORDS) {
    if (entry.match.test(name)) return entry.emoji;
  }
  return '🏠';
}

export function getUnassignedContainers() {
  return state.containers.filter(c => {
    if (!c.parent_id) return true;
    const parent = state.locationMap.get(c.parent_id);
    return !parent || isUnknownPlaceholder(parent);
  });
}

export function getUnassignedLooseItems() {
  return state.items.filter(item => {
    if (!item.location_id) return true;
    const loc = state.locationMap.get(item.location_id);
    return !loc || isUnknownPlaceholder(loc);
  });
}

export function getStarterSuggestions() {
  return [];
}

export function formatHumanPath(fullPath) {
  if (!fullPath) return UNASSIGNED_ROOM_LABEL;
  const parts = fullPath
    .split(/\s*>\s*/)
    .map(p => (p.trim().toLowerCase() === 'unknown location' ? UNASSIGNED_ROOM_LABEL : p.trim()))
    .filter(Boolean);
  return parts.join(' › ') || UNASSIGNED_ROOM_LABEL;
}

export function getLocationAncestors(locationId) {
  const trail = [];
  let curr = state.locationMap.get(locationId);
  const visited = new Set();
  while (curr && !visited.has(curr.id)) {
    visited.add(curr.id);
    trail.unshift(curr);
    curr = curr.parent_id ? state.locationMap.get(curr.parent_id) : null;
  }
  return trail;
}

export function getSubtreeItems(locationId) {
  const root = state.locationMap.get(Number(locationId));
  if (!root) return [];
  const ids = new Set();
  function collect(node) {
    if (!node || ids.has(node.id)) return;
    ids.add(node.id);
    if (Array.isArray(node.children)) {
      for (const child of node.children) {
        collect(child);
      }
    }
  }
  collect(root);
  const byLoc = getItemsByLocationMap();
  const result = [];
  for (const id of ids) {
    const bucket = byLoc.get(id);
    if (bucket) {
      for (const item of bucket) result.push(item);
    }
  }
  return result;
}

export function getLocationHierarchy(locationId) {
  const loc = state.locationMap.get(locationId);
  if (!loc) {
    return {
      room: null,
      unit: null,
      drawer: null,
      box: null,
      subLocations: [],
      trail: [],
      roomName: UNASSIGNED_ROOM_LABEL,
      unitName: 'No container',
      drawerName: 'Unassigned',
      boxName: null,
      placement: null,
      humanPath: UNASSIGNED_ROOM_LABEL,
      searchPath: UNASSIGNED_ROOM_LABEL,
      isNeedsHome: true
    };
  }

  if (
    _containersCacheRef !== state.containers
    || _containersCacheLen !== state.containers.length
    || !(state.containerIdSet instanceof Set)
  ) {
    state.containerIdSet = new Set(state.containers.map(c => c.id));
    _containersCacheRef = state.containers;
    _containersCacheLen = state.containers.length;
  }
  const containerIdSet = state.containerIdSet;
  const trail = getLocationAncestors(loc.id).filter(n => !isUnknownPlaceholder(n));
  let room = null;
  let unit = null;
  const subNodes = [];

  for (const node of trail) {
    const ltype = getLocType(node);
    if (!unit && subNodes.length === 0 && (ltype === 'room' || ltype === 'site')) {
      room = node;
    } else if (!unit && subNodes.length === 0 && (ltype === 'container' || containerIdSet.has(node.id))) {
      unit = node;
    } else {
      subNodes.push(node);
    }
  }

  const drawer = subNodes[0] || null;
  const subLocations = subNodes.slice(1);
  const box = subLocations.length > 0 ? subLocations[subLocations.length - 1] : null;

  const isNeedsHome = !room;
  const roomName = room ? room.name : UNASSIGNED_ROOM_LABEL;
  const unitName = unit ? unit.name : (drawer ? 'Loose spot' : roomName);
  const drawerName = drawer ? drawer.name : (unit ? unit.name : roomName);
  const boxName = box ? box.name : null;

  const segments = isNeedsHome
    ? [UNASSIGNED_ROOM_LABEL, ...trail.map(n => n.name)]
    : trail.map(n => n.name);
  const placement = trail.slice().reverse().find(n => n.placement && String(n.placement).trim())?.placement || null;

  return {
    room,
    unit,
    drawer,
    box,
    subLocations,
    trail,
    roomName,
    unitName,
    drawerName,
    boxName,
    placement,
    humanPath: segments.length > 0 ? segments.join(' › ') : UNASSIGNED_ROOM_LABEL,
    searchPath: segments.length > 0 ? segments.join(' > ') : UNASSIGNED_ROOM_LABEL,
    isNeedsHome
  };
}

export function getQuickMoveRoomChoices() {
  const choices = [];
  const seen = new Set();

  for (const r of state.namedRooms) {
    const key = r.name.trim().toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      choices.push({ id: r.id, name: r.name, emoji: getRoomEmoji(r) });
    }
  }
  return choices;
}

export function extractCategories() {
  const set = new Set();
  for (const item of state.items) {
    if (item.category && item.category.trim()) {
      set.add(item.category.trim());
    }
  }
  state.categories = Array.from(set).sort((a, b) => a.localeCompare(b));
}

function _optionCount(el) {
  if (el.options && typeof el.options.length === 'number') return el.options.length;
  return el.children ? el.children.length : 0;
}

function _replaceChildrenWithOptions(targetEl, options) {
  targetEl.innerHTML = '';
  if (typeof document.createDocumentFragment === 'function') {
    const frag = document.createDocumentFragment();
    for (const opt of options) frag.appendChild(opt);
    targetEl.appendChild(frag);
    return;
  }
  for (const opt of options) targetEl.appendChild(opt);
}

function _rebuildSelectWithFragment(selectEl, entries, placeholderText) {
  const prev = selectEl.value;
  const options = [];
  if (placeholderText !== null) {
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = placeholderText;
    options.push(placeholder);
  }
  for (const entry of entries) {
    const opt = document.createElement('option');
    opt.value = entry.loc.id;
    opt.textContent = entry.path;
    options.push(opt);
  }
  _replaceChildrenWithOptions(selectEl, options);
  if (prev) selectEl.value = prev;
}

function _rebuildCategoryDatalist(datalistEl, categories) {
  const options = [];
  for (const cat of categories) {
    const opt = document.createElement('option');
    opt.value = cat;
    options.push(opt);
  }
  _replaceChildrenWithOptions(datalistEl, options);
}

export function populateLocationDropdowns() {
  const entries = Array.from(state.locationMap.values())
    .filter(l => !isUnknownPlaceholder(l))
    .map(loc => ({ loc, path: formatHumanPath(loc.full_path), ltype: getLocType(loc) }))
    .sort((a, b) => a.path.localeCompare(b.path));

  const locSig = entries.map(e => `${e.loc.id}:${e.path}:${e.ltype}`).join('|');
  const locChanged = locSig !== _lastLocDropdownSig;

  const itemSelect = document.getElementById('item-location-select');
  if (itemSelect && (locChanged || _optionCount(itemSelect) !== entries.length + 1)) {
    _rebuildSelectWithFragment(itemSelect, entries, 'Choose a drawer, container, or space');
  }

  const bundleSelect = document.getElementById('bundle-location-select');
  if (bundleSelect && (locChanged || _optionCount(bundleSelect) !== entries.length + 1)) {
    _rebuildSelectWithFragment(bundleSelect, entries, 'Choose a drawer, container, or space');
  }

  const rapidSelect = document.getElementById('rapid-location-select');
  if (rapidSelect && (locChanged || _optionCount(rapidSelect) !== entries.length)) {
    const leafTypes = new Set(['box', 'kit', 'bin', 'drawer', 'compartment', 'cubby']);
    const sortedForRapid = entries.slice().sort((a, b) => {
      const aIsBin = leafTypes.has(a.ltype) ? 0 : 1;
      const bIsBin = leafTypes.has(b.ltype) ? 0 : 1;
      if (aIsBin !== bIsBin) return aIsBin - bIsBin;
      return a.path.localeCompare(b.path);
    });
    _rebuildSelectWithFragment(rapidSelect, sortedForRapid, null);
  }
  _lastLocDropdownSig = locSig;

  const categories = Array.isArray(state.categories) ? state.categories : [];
  const catSig = categories.join('\u0000');
  const catChanged = catSig !== _lastCatDatalistSig;

  const itemCatDatalist = document.getElementById('item-category-datalist');
  if (itemCatDatalist && (catChanged || _optionCount(itemCatDatalist) !== categories.length)) {
    _rebuildCategoryDatalist(itemCatDatalist, categories);
  }

  const rapidCatDatalist = document.getElementById('rapid-category-datalist');
  if (rapidCatDatalist && (catChanged || _optionCount(rapidCatDatalist) !== categories.length)) {
    _rebuildCategoryDatalist(rapidCatDatalist, categories);
  }
  _lastCatDatalistSig = catSig;
}

export function populateStorageParentDropdown(kind, selectedParentId = null, excludeId = null) {
  const parentSelect = document.getElementById('storage-parent-select');
  if (!parentSelect) return;

  parentSelect.innerHTML = '';

  if (kind === 'room') {
    const topOpt = document.createElement('option');
    topOpt.value = '';
    topOpt.textContent = 'Top-level space';
    parentSelect.appendChild(topOpt);

    const newRoomOpt = document.createElement('option');
    newRoomOpt.value = '__new__';
    newRoomOpt.textContent = '+ Create a new space…';
    parentSelect.appendChild(newRoomOpt);

    const allRooms = Array.from(state.locationMap.values())
      .filter(l => !isUnknownPlaceholder(l) && (getLocType(l) === 'room' || getLocType(l) === 'site'))
      .sort((a, b) => a.name.localeCompare(b.name));

    for (const room of allRooms) {
      if (excludeId && (room.id === excludeId || getLocationAncestors(room.id).some(a => a.id === excludeId))) {
        continue;
      }
      const opt = document.createElement('option');
      opt.value = room.id;
      opt.textContent = formatHumanPath(room.full_path);
      parentSelect.appendChild(opt);
    }
  } else if (kind === 'unit' || kind === 'box') {
    const noneOpt = document.createElement('option');
    noneOpt.value = '';
    noneOpt.textContent = 'Decide later (Needs a home)';
    parentSelect.appendChild(noneOpt);

    const newRoomOpt = document.createElement('option');
    newRoomOpt.value = '__new__';
    newRoomOpt.textContent = '+ Create a new space…';
    parentSelect.appendChild(newRoomOpt);

    for (const room of state.namedRooms) {
      if (excludeId && room.id === excludeId) continue;
      const opt = document.createElement('option');
      opt.value = room.id;
      opt.textContent = `${getRoomEmoji(room)} ${room.name}`;
      parentSelect.appendChild(opt);
    }

    const namedRoomIds = new Set(state.namedRooms.map(r => r.id));
    const nestedRooms = Array.from(state.locationMap.values())
      .filter(l => l.parent_id && !namedRoomIds.has(l.id) && !isUnknownPlaceholder(l)
        && (getLocType(l) === 'room' || getLocType(l) === 'site'))
      .sort((a, b) => formatHumanPath(a.full_path).localeCompare(formatHumanPath(b.full_path)));
    for (const room of nestedRooms) {
      if (excludeId && (room.id === excludeId || getLocationAncestors(room.id).some(a => a.id === excludeId))) continue;
      const opt = document.createElement('option');
      opt.value = room.id;
      opt.textContent = `${getRoomEmoji(room)} ${formatHumanPath(room.full_path)}`;
      parentSelect.appendChild(opt);
    }
  } else if (kind === 'drawer') {
    const containerIds = new Set(state.containers.map(c => c.id));
    for (const c of state.containers) {
      if (excludeId && (c.id === excludeId || getLocationAncestors(c.id).some(a => a.id === excludeId))) continue;
      const opt = document.createElement('option');
      opt.value = c.id;
      opt.textContent = formatHumanPath(c.full_path);
      parentSelect.appendChild(opt);
    }
    const subParents = Array.from(state.locationMap.values())
      .filter(l => {
        if (isUnknownPlaceholder(l) || containerIds.has(l.id)) return false;
        const lt = getLocType(l);
        return lt !== 'room' && lt !== 'site';
      })
      .sort((a, b) => formatHumanPath(a.full_path).localeCompare(formatHumanPath(b.full_path)));
    for (const sp of subParents) {
      if (excludeId && (sp.id === excludeId || getLocationAncestors(sp.id).some(a => a.id === excludeId))) continue;
      const opt = document.createElement('option');
      opt.value = sp.id;
      opt.textContent = formatHumanPath(sp.full_path);
      parentSelect.appendChild(opt);
    }
    for (const room of state.namedRooms) {
      const opt = document.createElement('option');
      opt.value = room.id;
      opt.textContent = `${getRoomEmoji(room)} ${room.name}`;
      parentSelect.appendChild(opt);
    }
  }

  if (selectedParentId) {
    const parentNode = state.locationMap.get(selectedParentId);
    if (parentNode && !isUnknownPlaceholder(parentNode)) {
      const value = String(selectedParentId);
      // Keep the current parent selectable even if the filters above excluded it;
      // otherwise the select falls back to '' and saving silently detaches the location.
      if (!Array.from(parentSelect.options).some(o => o.value === value)) {
        const opt = document.createElement('option');
        opt.value = value;
        opt.textContent = formatHumanPath(parentNode.full_path);
        parentSelect.appendChild(opt);
      }
      parentSelect.value = value;
    }
  }
}

export function updateNavStateAndCounts() {
  const isPlaces = state.activeTab === 'places';
  const isItems = state.activeTab === 'items';
  const isCapture = state.activeTab === 'touch-capture';

  const railPlaces = document.getElementById('rail-nav-places');
  const railItems = document.getElementById('rail-nav-items');
  const mobilePlaces = document.getElementById('mobile-nav-places');
  const mobileCapture = document.getElementById('mobile-nav-capture');

  railPlaces?.classList.toggle('active', isPlaces);
  railItems?.classList.toggle('active', isItems);
  mobilePlaces?.classList.toggle('active', !isCapture);
  mobileCapture?.classList.toggle('active', isCapture);

  const syncAriaCurrent = (el, active) => {
    if (!el) return;
    if (active) el.setAttribute?.('aria-current', 'page');
    else el.removeAttribute?.('aria-current');
  };
  syncAriaCurrent(railPlaces, isPlaces);
  syncAriaCurrent(railItems, isItems);
  syncAriaCurrent(mobilePlaces, !isCapture);
  syncAriaCurrent(mobileCapture, isCapture);

  let totalDrawers = 0;
  for (const c of state.containers) {
    totalDrawers += c.children ? c.children.length : (c.child_count || 0);
  }
  const itemsEl = document.getElementById('more-total-items');
  const contEl = document.getElementById('more-total-containers');
  const drawEl = document.getElementById('more-total-drawers');
  if (itemsEl) {
    const total = Number.isFinite(state.itemsTotal) && state.itemsTotal >= 0 ? state.itemsTotal : state.items.length;
    itemsEl.textContent = String(total);
  }
  if (contEl) contEl.textContent = String(state.containers.length);
  if (drawEl) drawEl.textContent = String(totalDrawers);
  const trashCount = Math.max(0, Number(state.trashedCount) || 0);
  const railTrashBadge = document.getElementById('rail-trash-badge');
  if (railTrashBadge) {
    railTrashBadge.textContent = trashCount > 99 ? '99+' : String(trashCount);
    railTrashBadge.hidden = trashCount === 0;
  }
  const moreTrashBadge = document.getElementById('more-trash-badge');
  if (moreTrashBadge) {
    moreTrashBadge.textContent = trashCount > 0 ? String(trashCount) : 'Empty';
    moreTrashBadge.classList.toggle('is-empty', trashCount === 0);
  }
}

let loadAllDataSeq = 0;
let stateEpoch = 0;
let locationsTreeSeq = 0;
let summarySeq = 0;
let recentSeq = 0;
const _scopeSeq = new Map();
const _itemSeq = new Map();
let hasCompletedInitialLoad = false;
let initialRetryTimer = null;
let initialRetryCount = 0;
const MAX_INITIAL_RETRIES = 20;
const INITIAL_RETRY_DELAY_MS = 1500;
const MAX_SCOPE_CACHE = 40;
const MAX_STATE_ITEMS_CACHE = 2500;
const _loadedScopes = new Map();
const _inFlightScopes = new Map();
const _inFlightItems = new Map();
let _bootstrapInFlight = null;

function _invalidateItemsIndex() {
  _itemsIndexRef = null;
  _itemsIndexLen = -1;
}

function _touchScopeCache(key, ts) {
  if (_loadedScopes.has(key)) _loadedScopes.delete(key);
  _loadedScopes.set(key, ts);
  while (_loadedScopes.size > MAX_SCOPE_CACHE) {
    const oldest = _loadedScopes.keys().next().value;
    _loadedScopes.delete(oldest);
  }
}

export function getStateEpoch() {
  return stateEpoch;
}

export function clearInventoryState() {
  stateEpoch += 1;
  loadAllDataSeq += 1;
  locationsTreeSeq += 1;
  summarySeq += 1;
  recentSeq += 1;
  hasCompletedInitialLoad = false;
  initialRetryCount = 0;
  if (initialRetryTimer) {
    clearTimeout(initialRetryTimer);
    initialRetryTimer = null;
  }
  if (typeof state.onCatalogClear === 'function') {
    state.onCatalogClear();
  }
  _loadedScopes.clear();
  _inFlightScopes.clear();
  _inFlightItems.clear();
  _scopeSeq.clear();
  _itemSeq.clear();
  _bootstrapInFlight = null;
  state.items = [];
  state.itemsTotal = 0;
  state.categoryCounts = {};
  state.fullInventoryLoaded = false;
  state.locations = [];
  state.locationMap.clear();
  state.namedRooms = [];
  state.containers = [];
  state.containerIdSet = new Set();
  state.categories = [];
  state.recentItems = null;
  state.recentLoading = false;
  state.recentError = '';
  state.homeSearchQuery = '';
  state.homeSearchResults = null;
  state.homeSearchLoading = false;
  state.unitQuickSearchQuery = '';
  state.itemsSearchQuery = '';
  state.selectedCategory = '';
  state.selectedContainerId = '';
  state.selectedSort = 'name_asc';
  state.catalogPage = {
    items: [],
    total: 0,
    nextCursor: null,
    hasMore: false,
    cursorStack: [],
    currentCursor: null,
    loading: false,
    loaded: false,
    error: '',
    query: '',
    category: '',
    containerId: '',
    sort: 'name_asc',
    scrollTop: 0
  };
  _lastLocDropdownSig = null;
  _lastCatDatalistSig = null;
  _invalidateItemsIndex();
  updateNavStateAndCounts();
}

export function hydrateItemFromLocation(it) {
  if (!it || it.location_id == null) return it;
  const locNode = state.locationMap.get(Number(it.location_id));
  if (!locNode) return it;
  if (!Array.isArray(it.location_breadcrumbs) || it.location_breadcrumbs.length === 0) {
    if (Array.isArray(locNode.breadcrumbs)) it.location_breadcrumbs = locNode.breadcrumbs;
  }
  if (!it.location_full_path && locNode.full_path) it.location_full_path = locNode.full_path;
  if (!it.location_photos) {
    let inheritedContainer = null;
    let inheritedContext = null;
    let cur = locNode;
    const seen = new Set();
    while (cur && !seen.has(cur.id)) {
      seen.add(cur.id);
      if (!inheritedContainer && cur.container_photo) inheritedContainer = cur.container_photo;
      if (!inheritedContext && cur.context_photo) inheritedContext = cur.context_photo;
      if (inheritedContainer && inheritedContext) break;
      cur = cur.parent_id != null ? state.locationMap.get(cur.parent_id) : null;
    }
    it.location_photos = {
      container_photo: inheritedContainer,
      context_photo: inheritedContext,
    };
  }
  return it;
}

function _adjustAncestorCounts(locationId, delta) {
  if (!locationId || !delta) return;
  let cur = state.locationMap.get(Number(locationId));
  let isDirect = true;
  const seen = new Set();
  while (cur && !seen.has(cur.id)) {
    seen.add(cur.id);
    if (isDirect && typeof cur.item_count === 'number') {
      cur.item_count = Math.max(0, cur.item_count + delta);
    }
    if (typeof cur.total_item_count === 'number') {
      cur.total_item_count = Math.max(0, cur.total_item_count + delta);
    }
    isDirect = false;
    cur = cur.parent_id != null ? state.locationMap.get(Number(cur.parent_id)) : null;
  }
}

function _syncCategoryFromCounts() {
  state.categories = Object.keys(state.categoryCounts || {}).sort((a, b) => a.localeCompare(b));
}

function _bumpCategoryCount(cat, delta) {
  const key = cat && String(cat).trim();
  if (!key) return;
  const counts = state.categoryCounts || (state.categoryCounts = {});
  const next = (Number(counts[key]) || 0) + delta;
  if (next <= 0) delete counts[key];
  else counts[key] = next;
}

function _mergeItemsIntoCache(items, { replaceScopeIds = null } = {}) {
  const byId = new Map();
  if (replaceScopeIds && replaceScopeIds.size > 0) {
    for (const existing of state.items) {
      if (existing && !replaceScopeIds.has(Number(existing.location_id))) {
        byId.set(Number(existing.id), existing);
      }
    }
  } else {
    for (const existing of state.items) {
      if (existing) byId.set(Number(existing.id), existing);
    }
  }
  for (const raw of items) {
    if (!raw || raw.id == null) continue;
    byId.set(Number(raw.id), hydrateItemFromLocation(raw));
  }
  let merged = Array.from(byId.values());
  if (!state.fullInventoryLoaded && merged.length > MAX_STATE_ITEMS_CACHE) {
    // Keep the most recently merged entries and prune _loadedScopes so evicted locations re-fetch.
    merged = merged.slice(merged.length - MAX_STATE_ITEMS_CACHE);
    _loadedScopes.clear();
  }
  state.items = merged;
  _invalidateItemsIndex();
}

export function upsertItemInState(item, { oldLocationId = null, oldCategory = null, isNew = null } = {}) {
  if (!item || item.id == null) return item;
  const hydrated = hydrateItemFromLocation(item);
  const idx = state.items.findIndex((it) => Number(it.id) === Number(hydrated.id));
  const existed = idx >= 0;
  const prev = existed ? state.items[idx] : null;
  const hasKnownPrevLoc = oldLocationId != null || existed;
  const hasKnownPrevCat = oldCategory !== null || existed;
  const prevLocId = oldLocationId != null ? Number(oldLocationId) : (prev ? Number(prev.location_id) : null);
  const prevCat = oldCategory !== null ? oldCategory : (prev ? prev.category : null);
  const newLocId = hydrated.location_id != null ? Number(hydrated.location_id) : null;
  const newCat = hydrated.category || null;
  const treatedAsNew = isNew !== null ? Boolean(isNew) : !existed;

  if (existed) {
    state.items.splice(idx, 1);
  }
  state.items.push(hydrated);
  if (!state.fullInventoryLoaded && state.items.length > MAX_STATE_ITEMS_CACHE) {
    state.items.shift();
    _loadedScopes.clear();
  }
  _invalidateItemsIndex();

  if (treatedAsNew && !existed) {
    state.itemsTotal = Math.max(0, Number(state.itemsTotal || 0) + 1);
    _adjustAncestorCounts(newLocId, 1);
    _bumpCategoryCount(newCat, 1);
    _syncCategoryFromCounts();
  } else if (!treatedAsNew) {
    if (hasKnownPrevLoc && prevLocId !== newLocId) {
      _adjustAncestorCounts(prevLocId, -1);
      _adjustAncestorCounts(newLocId, 1);
    }
    if (hasKnownPrevCat && (prevCat || '') !== (newCat || '')) {
      _bumpCategoryCount(prevCat, -1);
      _bumpCategoryCount(newCat, 1);
      _syncCategoryFromCounts();
    }
  }

  const cp = state.catalogPage;
  const hasCatalogFilters = Boolean(cp?.query || cp?.category || cp?.containerId);
  if (Array.isArray(cp?.items)) {
    const cIdx = cp.items.findIndex((it) => Number(it.id) === Number(hydrated.id));
    if (cIdx >= 0) {
      cp.items[cIdx] = hydrated;
    }
    if (treatedAsNew && !existed && cp.loaded) {
      if (!hasCatalogFilters) cp.total = Math.max(0, Number(cp.total || 0) + 1);
      else cp.loaded = false;
    } else if (!treatedAsNew && hasCatalogFilters && cp.loaded && (
      (hasKnownPrevLoc && prevLocId !== newLocId) || (hasKnownPrevCat && (prevCat || '') !== (newCat || ''))
    )) {
      cp.loaded = false;
    }
  }

  if (Array.isArray(state.recentItems)) {
    const rIdx = state.recentItems.findIndex((it) => Number(it.id) === Number(hydrated.id));
    if (rIdx >= 0) state.recentItems[rIdx] = hydrated;
    else state.recentItems = [hydrated, ...state.recentItems].slice(0, 6);
  }

  populateLocationDropdowns();
  updateNavStateAndCounts();
  return hydrated;
}

export function removeItemFromState(itemId, { locationId = null, category = null } = {}) {
  const numId = Number(itemId);
  const idx = state.items.findIndex((it) => Number(it.id) === numId);
  const prev = idx >= 0 ? state.items[idx] : null;
  const locId = locationId != null ? Number(locationId) : (prev ? Number(prev.location_id) : null);
  const cat = category !== null ? category : (prev ? prev.category : null);

  if (idx >= 0) {
    state.items.splice(idx, 1);
    _invalidateItemsIndex();
  }
  state.itemsTotal = Math.max(0, Number(state.itemsTotal || 0) - 1);
  state.trashedCount = Math.max(0, Number(state.trashedCount || 0) + 1);
  if (locId) _adjustAncestorCounts(locId, -1);
  if (cat) {
    _bumpCategoryCount(cat, -1);
    _syncCategoryFromCounts();
  }
  const cp = state.catalogPage;
  if (Array.isArray(cp?.items)) {
    const wasOnPage = cp.items.some((it) => Number(it.id) === numId);
    cp.items = cp.items.filter((it) => Number(it.id) !== numId);
    if (cp.loaded && wasOnPage) {
      cp.total = Math.max(0, Number(cp.total || 0) - 1);
    } else if (cp.loaded && (cp.query || cp.category || cp.containerId)) {
      cp.loaded = false;
    } else if (cp.loaded) {
      cp.total = Math.max(0, Number(cp.total || 0) - 1);
    }
  }
  if (Array.isArray(state.recentItems)) {
    state.recentItems = state.recentItems.filter((it) => Number(it.id) !== numId);
  }
  updateNavStateAndCounts();
}

export async function refreshLocationsTree() {
  const epoch = stateEpoch;
  const seq = ++locationsTreeSeq;
  const locations = await apiGet('/api/v1/locations/tree?include_breadcrumbs=false', 'Could not load spaces and containers.');
  if (epoch !== stateEpoch || seq !== locationsTreeSeq) return null;
  state.locations = locations;
  indexLocations();
  populateLocationDropdowns();
  updateNavStateAndCounts();
  return locations;
}

export async function refreshSummary() {
  const epoch = stateEpoch;
  const seq = ++summarySeq;
  const summary = await apiGet('/api/v1/items/summary', 'Could not load inventory summary.');
  if (epoch !== stateEpoch || seq !== summarySeq) return null;
  state.itemsTotal = Number(summary?.total_items ?? summary?.total ?? 0);
  if (typeof summary?.trashed_items === 'number') {
    state.trashedCount = Math.max(0, summary.trashed_items);
  }
  const counts = {};
  if (Array.isArray(summary?.categories)) {
    for (const c of summary.categories) {
      if (c && c.name) counts[c.name] = Number(c.count || 0);
    }
  }
  state.categoryCounts = counts;
  _syncCategoryFromCounts();
  populateLocationDropdowns();
  updateNavStateAndCounts();
  return summary;
}

export async function bootstrapInventory({ force = false } = {}) {
  const epoch = stateEpoch;
  if (!force && _bootstrapInFlight && _bootstrapInFlight.epoch === epoch) {
    return _bootstrapInFlight.promise;
  }
  const treeReqSeq = ++locationsTreeSeq;
  const sumReqSeq = ++summarySeq;
  const promise = (async () => {
    const [locations, summary] = await Promise.all([
      apiGet('/api/v1/locations/tree?include_breadcrumbs=false', 'Could not load spaces and containers.'),
      apiGet('/api/v1/items/summary', 'Could not load inventory summary.')
    ]);
    if (epoch !== stateEpoch || treeReqSeq !== locationsTreeSeq || sumReqSeq !== summarySeq) return null;
    state.locations = locations;
    state.itemsTotal = Number(summary?.total_items ?? summary?.total ?? 0);
    if (typeof summary?.trashed_items === 'number') {
      state.trashedCount = Math.max(0, summary.trashed_items);
    }
    const counts = {};
    if (Array.isArray(summary?.categories)) {
      for (const c of summary.categories) {
        if (c && c.name) counts[c.name] = Number(c.count || 0);
      }
    }
    state.categoryCounts = counts;
    state.fullInventoryLoaded = false;
    indexLocations();
    _syncCategoryFromCounts();
    populateLocationDropdowns();
    updateNavStateAndCounts();
    return { locations, summary };
  })();
  _bootstrapInFlight = { epoch, promise };
  try {
    return await promise;
  } finally {
    if (_bootstrapInFlight && _bootstrapInFlight.promise === promise) {
      _bootstrapInFlight = null;
    }
  }
}

export async function ensureSubtreeItemsLoaded(locationId, { force = false, maxItems = 500 } = {}) {
  const numId = Number(locationId);
  if (!numId || Number.isNaN(numId)) return [];
  const epoch = stateEpoch;
  const key = `loc:${numId}`;
  if (state.fullInventoryLoaded && !force) {
    return getSubtreeItems(numId);
  }
  if (!force && _loadedScopes.has(key)) {
    _touchScopeCache(key, Date.now());
    return getSubtreeItems(numId);
  }
  if (_inFlightScopes.has(key) && !force) {
    return _inFlightScopes.get(key);
  }
  const reqSeq = (_scopeSeq.get(key) || 0) + 1;
  _scopeSeq.set(key, reqSeq);

  const root = state.locationMap.get(numId);
  const scopeIds = new Set();
  function collect(node) {
    if (!node || scopeIds.has(Number(node.id))) return;
    scopeIds.add(Number(node.id));
    if (Array.isArray(node.children)) {
      for (const child of node.children) collect(child);
    }
  }
  if (root) collect(root);
  else scopeIds.add(numId);

  const promise = (async () => {
    const collected = [];
    let cursor = null;
    let truncated = false;
    for (let p = 0; p < 10 && collected.length < maxItems; p++) {
      const qs = `/api/v1/items/page?location_id=${numId}&include_descendants=true&include_breadcrumbs=false&include_total=false&limit=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`;
      const page = await apiGet(qs, 'Could not load items for this location.');
      if (epoch !== stateEpoch || _scopeSeq.get(key) !== reqSeq) return [];
      const batch = Array.isArray(page) ? page : (Array.isArray(page?.items) ? page.items : null);
      if (batch === null) {
        // Unexpected non-page payload: do not wipe already cached items in this scope.
        return getSubtreeItems(numId);
      }
      collected.push(...batch);
      if (!page?.has_more || !page?.next_cursor) {
        truncated = false;
        break;
      }
      truncated = true;
      cursor = page.next_cursor;
    }
    if (epoch !== stateEpoch || _scopeSeq.get(key) !== reqSeq) return [];
    _mergeItemsIntoCache(collected, { replaceScopeIds: scopeIds });
    if (!truncated && collected.length < maxItems) {
      _touchScopeCache(key, Date.now());
    }
    return collected;
  })();

  _inFlightScopes.set(key, promise);
  try {
    return await promise;
  } finally {
    if (_inFlightScopes.get(key) === promise) _inFlightScopes.delete(key);
  }
}

export async function ensureItemLoaded(itemId, { force = false } = {}) {
  const numId = Number(itemId);
  if (!numId || Number.isNaN(numId)) return null;
  const epoch = stateEpoch;
  if (!force) {
    const existing = state.items.find((it) => Number(it.id) === numId);
    if (existing) return existing;
  }
  const key = `item:${numId}`;
  if (_inFlightItems.has(key) && !force) return _inFlightItems.get(key);
  const reqSeq = (_itemSeq.get(key) || 0) + 1;
  _itemSeq.set(key, reqSeq);
  const promise = (async () => {
    const item = await apiGet(`/api/v1/items/${numId}`, 'Could not load item.');
    if (epoch !== stateEpoch || _itemSeq.get(key) !== reqSeq) return null;
    if (item && item.id != null) {
      const hydrated = hydrateItemFromLocation(item);
      const idx = state.items.findIndex((it) => Number(it.id) === Number(hydrated.id));
      if (idx >= 0) state.items.splice(idx, 1);
      state.items.push(hydrated);
      if (!state.fullInventoryLoaded && state.items.length > MAX_STATE_ITEMS_CACHE) {
        state.items.shift();
        _loadedScopes.clear();
      }
      _invalidateItemsIndex();
      return hydrated;
    }
    return null;
  })();
  _inFlightItems.set(key, promise);
  try {
    return await promise;
  } finally {
    if (_inFlightItems.get(key) === promise) _inFlightItems.delete(key);
  }
}

export async function loadRecentItems(limit = 6) {
  const epoch = stateEpoch;
  const seq = ++recentSeq;
  const page = await apiGet(`/api/v1/items/page?limit=${Math.max(1, limit)}&sort=updated_desc&include_breadcrumbs=false&include_total=false`, 'Could not load recent items.');
  if (epoch !== stateEpoch || seq !== recentSeq) return [];
  const items = Array.isArray(page) ? page : (Array.isArray(page?.items) ? page.items : []);
  state.recentItems = items.map((it) => hydrateItemFromLocation(it));
  state.recentError = '';
  return state.recentItems;
}

export function getUnassignedLocationNode() {
  for (const loc of state.locationMap.values()) {
    if (isUnknownPlaceholder(loc)) return loc;
  }
  return null;
}

export function getNeedsHomeCounts() {
  const unassignedContainers = getUnassignedContainers();
  const unknownLoc = getUnassignedLocationNode();
  let looseItemsCount = 0;
  if (unknownLoc && typeof unknownLoc.item_count === 'number') {
    looseItemsCount = unknownLoc.item_count;
  } else {
    looseItemsCount = getUnassignedLooseItems().length;
  }
  let containerItemsCount = 0;
  for (const c of unassignedContainers) {
    containerItemsCount += Number(c.total_item_count || 0);
  }
  return {
    unassignedContainers,
    looseItemsCount,
    totalUnassignedCount: looseItemsCount + containerItemsCount
  };
}

function renderBootLoadingState(title, subtitle, showRetry = false) {
  if (typeof document === 'undefined') return;
  const ws = document.getElementById('app-workspace');
  if (!ws) return;

  let container = document.getElementById('app-boot-loading');
  if (!container) {
    ws.innerHTML = '';
    container = document.createElement('div');
    container.id = 'app-boot-loading';
    container.className = 'app-boot-loading';
    container.setAttribute('role', 'status');
    container.setAttribute('aria-live', 'polite');

    const spinner = document.createElement('div');
    spinner.className = 'app-boot-spinner';
    spinner.setAttribute('aria-hidden', 'true');

    const titleEl = document.createElement('div');
    titleEl.className = 'app-boot-title';

    const subEl = document.createElement('div');
    subEl.id = 'app-boot-sub';
    subEl.className = 'app-boot-sub';

    container.append(spinner, titleEl, subEl);
    ws.appendChild(container);
  }

  const spinnerEl = container.querySelector('.app-boot-spinner');
  if (spinnerEl) spinnerEl.style.display = showRetry ? 'none' : '';
  const titleEl = container.querySelector('.app-boot-title');
  if (titleEl) titleEl.textContent = title;
  const subEl = container.querySelector('.app-boot-sub');
  if (subEl) subEl.textContent = subtitle;

  let retryBtn = container.querySelector('.app-boot-retry');
  if (showRetry) {
    if (!retryBtn) {
      retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'btn btn-primary app-boot-retry';
      retryBtn.textContent = 'Retry now';
      retryBtn.addEventListener('click', () => {
        initialRetryCount = 0;
        renderBootLoadingState('Loading inventory…', 'Connecting to WhereIsMyStuff…', false);
        loadAllData();
      });
      container.appendChild(retryBtn);
    }
  } else if (retryBtn) {
    retryBtn.remove();
  }
}

async function loadAllItemsPaginated(reqSeq) {
  const collected = [];
  let cursor = null;
  let total = 0;
  let truncated = false;

  for (let pageIdx = 0; pageIdx < 200; pageIdx++) {
    const qs = cursor
      ? `/api/v1/items/page?limit=200&include_breadcrumbs=false&cursor=${encodeURIComponent(cursor)}`
      : '/api/v1/items/page?limit=200&include_breadcrumbs=false';
    const page = await apiGet(qs, 'Could not load items.');
    if (reqSeq !== loadAllDataSeq) return null;

    if (Array.isArray(page)) {
      return { items: page, total: page.length, truncated: false };
    }
    const batch = Array.isArray(page?.items) ? page.items : [];
    collected.push(...batch);
    total = typeof page?.total === 'number' ? page.total : collected.length;
    if (!page?.has_more || !page?.next_cursor) {
      truncated = false;
      break;
    }
    truncated = true;
    cursor = page.next_cursor;
  }
  return { items: collected, total, truncated };
}

export async function loadAllData({ forceFull = false } = {}) {
  const reqSeq = ++loadAllDataSeq;
  const epoch = stateEpoch;
  if (initialRetryTimer) {
    clearTimeout(initialRetryTimer);
    initialRetryTimer = null;
  }

  try {
    if (forceFull) {
      const [itemPage, locations] = await Promise.all([
        loadAllItemsPaginated(reqSeq),
        apiGet('/api/v1/locations/tree?include_breadcrumbs=false', 'Could not load spaces and containers.')
      ]);
      if (reqSeq !== loadAllDataSeq || epoch !== stateEpoch || !itemPage) return;

      hasCompletedInitialLoad = true;
      initialRetryCount = 0;
      state.items = itemPage.items;
      state.itemsTotal = itemPage.total;
      state.fullInventoryLoaded = !itemPage.truncated;
      state.locations = locations;
      indexLocations();
      for (const it of state.items) hydrateItemFromLocation(it);
      extractCategories();
      const counts = {};
      for (const it of state.items) {
        if (it.category && it.category.trim()) {
          const k = it.category.trim();
          counts[k] = (counts[k] || 0) + 1;
        }
      }
      state.categoryCounts = counts;
      populateLocationDropdowns();
      updateNavStateAndCounts();
    } else {
      const boot = await bootstrapInventory({ force: true });
      if (reqSeq !== loadAllDataSeq || epoch !== stateEpoch || !boot) return;
      hasCompletedInitialLoad = true;
      initialRetryCount = 0;
      _loadedScopes.clear();

      // Scoped refresh of ONLY the active view's items (never downloads all 10k items on Home).
      if ((state.currentView === 'room' || state.currentView === 'unit' || state.currentView === 'drawer') && state.currentLocationId) {
        await ensureSubtreeItemsLoaded(state.currentLocationId, { force: true }).catch(() => { });
      } else if (state.currentView === 'item' && state.currentLocationId) {
        await ensureItemLoaded(state.currentLocationId, { force: true }).catch(() => { });
      } else if (state.currentView === 'needs-home') {
        const unknownLoc = getUnassignedLocationNode();
        if (unknownLoc) {
          await ensureSubtreeItemsLoaded(unknownLoc.id, { force: true }).catch(() => { });
        }
      } else if (state.activeTab === 'items' && typeof state.onCatalogRefresh === 'function') {
        if (typeof state.onWorkspaceRefresh === 'function') state.onWorkspaceRefresh();
        await state.onCatalogRefresh();
        return;
      }
      if (reqSeq !== loadAllDataSeq || epoch !== stateEpoch) return;
    }

    if (typeof state.onWorkspaceRefresh === 'function') {
      state.onWorkspaceRefresh();
    }
  } catch (err) {
    if (reqSeq !== loadAllDataSeq || epoch !== stateEpoch) return;
    const msg = (err && err.message) ? err.message : '';
    if (err?.status === 401 || msg === 'Authentication required.') {
      clearInventoryState();
      return;
    }
    console.error('Data load error:', err);
    const isConnectionError = msg.startsWith('Cannot reach the server') || msg.startsWith('Request timed out');

    if (!hasCompletedInitialLoad && isConnectionError && initialRetryCount < MAX_INITIAL_RETRIES) {
      initialRetryCount += 1;
      renderBootLoadingState(
        'Starting WhereIsMyStuff…',
        `Waiting for WhereIsMyStuff to start (attempt ${initialRetryCount}/${MAX_INITIAL_RETRIES})`,
        false
      );
      initialRetryTimer = setTimeout(() => {
        initialRetryTimer = null;
        loadAllData({ forceFull });
      }, INITIAL_RETRY_DELAY_MS);
      return;
    }

    if (!hasCompletedInitialLoad) {
      renderBootLoadingState(
        'Unable to connect to WhereIsMyStuff',
        msg || 'Make sure WhereIsMyStuff is running and try again.',
        true
      );
    }
    showToast('Could not load your items: ' + msg, 'error');
  }
}
