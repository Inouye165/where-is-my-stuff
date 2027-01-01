/**
 * WhereIsMyStuff — Modular ES Entrypoint
 * Zero-Scroll 100dvh Home ('Places') • 'What are you looking for?' Search • 'Needs a home' Spatial Flow
 */
import { apiGet, apiPost, onCrossTabSync } from './api.js';
import { initDialogA11y } from './a11y.js';
import { handleSlotCarouselWheel, scrollSlotCarousel, syncSlotCarousel } from './carousel.js';
import { initDelegatedEvents, registerActions } from './events.js';
import {
  cancelGridCellInlineEdit,
  cancelGridCellInlineEditAndScan,
  handleCompartmentUploadAndScan,
  handleCompartmentUploadPdf,
  handleGridCellQuickAddKeydown,
  handleGridCellRenameKeydown,
  openOrCreateGridCompartment,
  saveGridCellRename,
  scanCompartmentPhotosWithAi,
  startGridCellQuickAdd,
  startGridCellRename,
  submitGridCellQuickAdd,
  triggerCompartmentUploadAndScan,
  triggerCompartmentUploadPdf
} from './compartment-actions.js';
import {
  closeAllModals,
  closeConfirmOnScrim,
  closeLightbox,
  closeModal,
  closeOnScrim,
  confirmAction,
  openLightbox,
  resolveConfirmModal,
  showToast
} from './dom.js';
import { allowUnloadOnce, closeScanAbortOnScrim, hasAnyUnsavedChanges, initUnsavedGuard, resolveScanAbortPrompt, resolveUnsavedPrompt } from './unsaved-guard.js';
import { closeUnitSetupWizard, launchMobileUnitSetup, openExistingUnitCaptureWizard, openUnitSetupWizard } from './unit-setup-wizard.js';
import { openLabelScanModal, closeLabelScanModal } from './label-scan.js';
import {
  loadTrashItems,
  openTrashModal,
  permanentlyDeleteTrashedItem,
  restoreTrashedItem,
} from './trash-modal.js';
import { openConvertItemToBoxModal, openMoveBoxModal, submitConvertItemToBox, submitMoveBox } from './box-actions.js';
import {
  closeDocumentStudioModal,
  closeDocumentStudioOnScrim,
  createTypesetPdfFromAttachment,
  openDocumentStudioModal,
} from './document-studio.js';
import {
  backToBundleSources,
  handleBundleFilesSelected,
  openItemBundleModal,
  pasteBundleImage,
  removeBundleDoc,
  removeBundleImage,
  runItemBundleScan,
  setAllBundleMultiSelected,
  setBundleImportMode,
  setBundleMainImage,
  skipBundleAiToManual,
  startBundlePhoneCapture,
  submitItemBundle,
  toggleBundleMultiItem,
  triggerBundleFileInput,
  updateBundleMultiField,
} from './item-bundle.js';
import { closeNoModelModal, continueManualFromNoModel, retryVisionModelCheck } from './vision-guard.js';
import {
  chooseAddAction,
  applyPlacementChip,
  handleItemFormSubmit,
  handleItemPhotoPreview,
  handlePrintQrBaseChange,
  handleQuickPhotoSelected,
  handleRapidPdfSelected,
  handleRapidPhotoSelected,
  handleRapidSpotPhotoSelected,
  handleStorageDelete,
  handleStorageFormSubmit,
  handleStorageParentChange,
  handleStoragePhotoChange,
  handleItemLocationChange,
  switchManualItemToSmartImport,
  toggleItemLocationPicker,
  toggleStorageParentPicker,
  openAddItemModal,
  openAddSheet,
  openAddStorageModal,
  openBulkQrPrintModal,
  openEditStorageModal,
  openMoreModal,
  openPrintQrModal,
  openQuickPhotoModal,
  openRapidEntryModal,
  onVisionProviderChange,
  applyDetectedItemsToText,
  saveDetectedItemsDirect,
  setRapidSaveMode,
  toggleRapidLocationPicker,
  handleRapidLocationChange,
  openRapidManualMode,
  scanExistingLocationPhotos,
  toggleRapidAdvancedOptions,
  openRapidLlmMode,
  closeRapidLlmMode,
  refreshLlmPromptPreview,
  copyLlmInventoryPrompt,
  importLlmJsonToRapidList,
  handleRapidAddPartKeydown,
  handleRapidAddPartPaste,
  addPartToRapidList,
  toggleRapidDetectedItem,
  toggleAllRapidDetectedItems,
  clearRapidAiCrops,
  toggleRapidItemDetails,
  updateRapidDetectedItemField,
  removeRapidDetectedItem,
  toggleRapidItemAsBox,
  runRapidAiScan,
  startRapidPhoneCapture,
  resetPrintQrBaseUrl,
  selectRoomEmoji,
  setStorageTypeChoice,
  startQuickPhotoPhoneCapture,
  submitQuickPhoto,
  submitRapidEntry,
  toggleAutoDrawersUi,
  toggleUseGridUi,
  triggerBrowserPrint,
  triggerRapidPdfAndScan,
  triggerRapidPhotoInput,
  triggerRapidPhotoAndScan,
  updateDrawerBatchPreview,
  openGroupIntoBoxModal,
  startBoxPhoneScanFromModal,
  startBoxUploadScanFromModal,
  handleGroupBoxTargetChange,
  handleGroupBoxNameKeydown,
  toggleGroupBoxItem,
  toggleAllGroupBoxItems,
  submitGroupIntoBox
} from './modals.js';
import {
  addDrawerAtEmptyCell,
  applyGridPreset,
  autoNameAllDesignerSlots,
  cancelInlineGridDesigner,
  combineSelectedDesignerCells,
  designerClearSelection,
  fillAllEmptyDesignerCells,
  handleDesignerCellClick,
  handleDesignerDragEnd,
  handleDesignerDragLeave,
  handleDesignerDragOver,
  handleDesignerDragStart,
  handleDesignerDropOnEmpty,
  handleDesignerDropOnSlot,
  handleGridSlotDragEnd,
  handleGridSlotDragLeave,
  handleGridSlotDragOver,
  handleGridSlotDragStart,
  handleGridSlotDropOnEmpty,
  handleGridSlotDropOnSlot,
  openInlineGridDesigner,
  renderContainerGridHtml,
  removeSelectedDesignerSlot,
  nudgeSelectedDesignerSlot,
  resizeSelectedDesignerSlot,
  redoGridDesigner,
  saveGridDesigner,
  setDesignerDefaultType,
  splitSelectedDesignerSlot,
  undoGridDesigner,
  toggleDesignerMultiSelect,
  toggleRowSectionBreak,
  updateGridDesignerDimensions,
  updateSelectedDesignerSlotField
} from './grid-designer.js';
import {
  bindDesktopPhotoIntercepts,
  chooseDesktopFileFallback,
  closePhonePhotoModal,
  closePhonePhotoOnScrim,
  finishLocationPhoneCapture,
  setPhoneCaptureSaveMode,
  refreshPhonePhotoQr
} from './phone-capture.js';
import {
  applyPhotoEditor,
  closePhotoEditorModal,
  closePhotoEditorOnScrim,
  flattenPhotoEditorQuad,
  nudgePhotoEditorFineRotation,
  resetPhotoEditorCrop,
  rotatePhotoEditor,
  setPhotoEditorFineRotation,
  setPhotoEditorMode,
  setPhotoEditorScale,
  startPhotoEditorCornerPick
} from './photo-editor.js';
import { compressImageFile } from './photo-compress.js';
import {
  getSavedLastRoute,
  handleGlobalBack,
  handleHashRouting,
  locateDrawerInUnit,
  navToDrawer,
  navToHome,
  navToItem,
  navToNeedsHome,
  navToRoom,
  navToStorageUnit,
  registerRouteViews,
  renderCurrentWorkspace,
  restoreLastScroll,
  saveLastScroll,
  switchAppTab
} from './router.js';
import { clearInventoryState, loadAllData, state } from './state.js';
import {
  cancelLimitedItemRename,
  clearMobileFind,
  clearMobileUnitFilter,
  closeMobileNotesModal,
  deleteTouchDrawerPhoto,
  handleMobileFindInput,
  handleMobileUnitFilterInput,
  handleTouchPhotoPicked,
  isMobileOrTabletViewport,
  isPhoneViewport,
  navToTouchCapture,
  renderTouchCaptureView,
  resetMobileFindState,
  openMobileNotesModal,
  removePendingTouchPhoto,
  saveLimitedItemRename,
  saveTouchDrawerPhotos,
  selectTouchDrawer,
  selectTouchRoom,
  selectTouchUnit,
  setMobileUnitViewMode,
  startLimitedItemRename,
  stepTouchDrawer,
  toggleMobileTheme
} from './mobile-views.js';
import {
  adjustDrawerItemQty,
  adjustItemQty,
  applyGlobalViewOptions,
  applyUnitGridZoom,
  catalogPageNext,
  catalogPagePrev,
  clearAllCatalogFilters,
  retryCatalogLoad,
  clearHomeSearch,
  renderCatalogView,
  renderDrawerView,
  renderHomePlacesView,
  renderNeedsHomeView,
  renderItemView,
  renderRoomView,
  renderStorageUnitView,
  registerContainerGridRenderer,
  clearUnitQuickSearch,
  closeUnitMoreMenu,
  deleteContainerFromMenu,
  deleteSpaceFromMenu,
  deleteDrawerPhoto,
  deleteItemAttachment,
  deleteItemFromView,
  editExistingPhoto,
  editItemFromView,
  handleDrawerDirectPhotoUpload,
  handleHomePhotoSearch,
  handleHomeSearchInput,
  handleItemAttachmentUpload,
  handleItemExtraPhotoUpload,
  handleItemsSearchInput,
  openItemPhoneCapture,
  pasteItemExtraPhoto,
  pasteItemMainPhoto,
  triggerItemExtraPhotoUpload,
  handleSubFilterChange,
  handleUnitMoreKeydown,
  handleUnitQuickSearchInput,
  handleUnitQuickSearchKeydown,
  HOME_SEARCH_HINTS,
  openAddItemWithPrefill,
  openHomeCameraSnap,
  openMoveContainerModal,
  openDrawerActivePhotoViewer,
  openOverallPhotoViewer,
  openUnitPhotoViewer,
  overallViewerAddPhoto,
  overallViewerCropPhoto,
  overallViewerRemovePhoto,
  overallViewerScanPhoto,
  overallViewerSetCover,
  cancelInlineItemRename,
  deleteDrawerFromMenu,
  dismissQuickAddFeedback,
  quickAddDrawerItems,
  resetGlobalViewOptions,
  saveInlineItemRename,
  selectDrawerShowcasePhoto,
  setDrawerItemsViewMode,
  setGlobalViewMode,
  startInlineItemRename,
  stepDrawerPhotoZoom,
  stepGlobalZoom,
  toggleDrawerPhotoMagnify,
  exitDrawerPhotoZoom,
  toggleDrawerPhotosStrip,
  toggleGenericReviewMode,
  toggleGlobalViewMode,
  toggleQuickAddMoreMenu,
  quickMoveContainerToRoom,
  removeDrawerItem,
  saveDrawerLabel,
  saveItemRename,
  scanPhoneForLocation,
  selectCategory,
  selectUnitQuickSearchResult,
  setUnitGridZoom,
  setHomePage,
  stepOverallPhotoViewer,
  toggleOverallPhotoEditMode,
  skipNeedsHomeContainer,
  submitMoveContainer,
  toggleDrawerLabelEdit,
  toggleItemPartsEditor,
  toggleItemRenameEdit,
  toggleUnitMoreMenu,
  triggerDrawerDirectPhotoUpload,
  triggerItemAttachmentUpload,
  openItemSavedPhotosInDocumentStudio,
  unitViewerCropPhoto,
  unitViewerRemovePhoto,
  unitViewerReplacePhoto,
  updateItemPartField,
  addItemPartToEditor,
  removeItemPartFromEditor,
  saveItemPartsList,
  expandSubBox,
  toggleExpandSubBox,
  toggleDrawerMoreMenu,
  toggleItemRowMenu,
  toggleBoxRowMenu,
  verifyItemFromView,
  findAndImportItemPhoto,
  openBoxCoverPhotoPicker,
  setLocationCoverPhoto,
  updateItemPdfDraftTitle,
  toggleItemPdfRemoveSource,
  toggleItemPdfPhotoSelection,
  selectAllItemPdfPhotos,
  setItemMainPhotoFromSaved,
  convertSelectedItemPhotosToPdf,
  toggleItemPhotosMoreMenu,
  toggleItemPdfSelectMode,
  openAttachmentViewer,
  rotateAttachmentViewer,
  discardAttachmentViewerRotation,
  saveAttachmentViewerRotation,
  toggleAttachmentViewerFullscreen,
  closeAttachmentViewerModal,
  overallViewerScanAsBox,
  toggleDrawerPhotoBoxMode,
  toggleDrawerPhotoBoxSelection,
  selectAllDrawerBoxPhotos,
  updateDrawerPhotoBoxDraft,
  scanSelectedPhotosAsBox,
  createEmptyBoxFromSelectedPhotos,
  detachLocationFromSpace,
  convertContainerToLooseBox,
  runUnitMoreAction,
  runDrawerMoreAction,
  runQuickAddMoreAction,
  runBoxRowMenuAction,
  runItemPhotosMoreAction,
  handleInlineItemRenameKeydown,
  handleDrawerLabelKeydown,
  handleDrawerQuickAddKeydown,
  handleItemRenameKeydown,
  handleItemPartQuickAddKeydown,
  handleItemUnitLinkClick,
  handleItemUnitLinkKeydown
} from './views.js';

function resolveEffectiveTheme(pref) {
  if (pref === 'light' || pref === 'dark') return pref;
  if (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) {
    return 'light';
  }
  return 'dark';
}

function syncThemeColorMeta(effectiveTheme) {
  if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute('content', effectiveTheme === 'light' ? '#f8fafc' : '#0b1120');
  }
}

export function initTheme() {
  const effective = resolveEffectiveTheme(state.themePref);
  document.documentElement.setAttribute('data-theme', effective);
  syncThemeColorMeta(effective);

  const sysBtn = document.getElementById('theme-btn-system');
  const lightBtn = document.getElementById('theme-btn-light');
  const darkBtn = document.getElementById('theme-btn-dark');
  if (sysBtn) sysBtn.classList.toggle('active', state.themePref === 'system');
  if (lightBtn) lightBtn.classList.toggle('active', state.themePref === 'light');
  if (darkBtn) darkBtn.classList.toggle('active', state.themePref === 'dark');

  if (window.matchMedia && !state._mediaListenerBound) {
    state._mediaListenerBound = true;
    const mq = window.matchMedia('(prefers-color-scheme: light)');
    const onChange = () => {
      if (state.themePref === 'system') {
        const next = resolveEffectiveTheme('system');
        document.documentElement.setAttribute('data-theme', next);
        syncThemeColorMeta(next);
      }
    };
    if (typeof mq.addEventListener === 'function') {
      mq.addEventListener('change', onChange);
    }
  }
}

export function setAppTheme(pref) {
  state.themePref = pref;
  try {
    localStorage.setItem('wims_theme_pref', pref);
  } catch { }
  initTheme();
}

function isInputFocused() {
  const el = document.activeElement;
  return Boolean(el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT'));
}

function initKeyboardAndRouter() {
  window.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      const lightbox = document.getElementById('lightbox-modal');
      if (lightbox && lightbox.classList.contains('open')) {
        closeLightbox();
        return;
      }
      const confirmModal = document.getElementById('app-confirm-modal');
      if (confirmModal && confirmModal.classList.contains('open')) {
        resolveConfirmModal(false);
        return;
      }
      const scanAbortModal = document.getElementById('scan-abort-confirm-modal');
      if (scanAbortModal && scanAbortModal.classList.contains('open')) {
        resolveScanAbortPrompt('continue');
        return;
      }
      const unsavedModal = document.getElementById('unsaved-confirm-modal');
      if (unsavedModal && unsavedModal.classList.contains('open')) {
        resolveUnsavedPrompt('cancel');
        return;
      }
      const editorModal = document.getElementById('photo-editor-modal');
      if (editorModal && editorModal.classList.contains('open')) {
        closePhotoEditorModal();
        return;
      }
      const docStudioModal = document.getElementById('document-studio-modal');
      if (docStudioModal && docStudioModal.classList.contains('open')) {
        closeDocumentStudioModal();
        return;
      }
      const phoneModal = document.getElementById('phone-photo-modal');
      if (phoneModal && phoneModal.classList.contains('open')) {
        closePhonePhotoModal();
        return;
      }
      const openScrims = Array.from(document.querySelectorAll('.modal-scrim.open'));
      if (openScrims.length > 0) {
        const topScrim = openScrims[openScrims.length - 1];
        if (topScrim && topScrim.id) {
          closeModal(topScrim.id);
        } else {
          closeAllModals();
        }
        return;
      }
      const openMenu = document.querySelector('.unit-more-menu:not([hidden]), .drawer-row-menu:not([hidden])');
      if (openMenu) {
        openMenu.hidden = true;
        const labelledBy = openMenu.getAttribute?.('aria-labelledby');
        const trigger = (labelledBy ? document.getElementById(labelledBy) : null)
          || openMenu.closest?.('.drawer-row-more-wrap, .unit-more-wrap')?.querySelector?.('button[aria-haspopup="menu"]');
        if (trigger) {
          trigger.setAttribute?.('aria-expanded', 'false');
          trigger.focus?.();
        }
        e.preventDefault();
        return;
      }
      if (exitDrawerPhotoZoom()) {
        e.preventDefault();
        return;
      }
      if (state.activeTab === 'places' && state.currentView === 'home' && state.homeSearchQuery) {
        clearHomeSearch();
        return;
      }
    }

    if ((e.ctrlKey || e.metaKey) && !isInputFocused() && state.currentView === 'unit') {
      const k = e.key.toLowerCase();
      if (k === 'z' && !e.shiftKey) {
        e.preventDefault();
        undoGridDesigner();
        return;
      }
      if (k === 'y' || (k === 'z' && e.shiftKey)) {
        e.preventDefault();
        redoGridDesigner();
        return;
      }
    }

    if ((e.key === '/' || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k')) && !isInputFocused()) {
      e.preventDefault();
      const unitQuickInput = document.getElementById('unit-quick-search-input');
      const homeInput = document.getElementById('home-search-input');
      const itemsInput = document.getElementById('items-search-input');
      if (unitQuickInput) {
        unitQuickInput.focus();
        unitQuickInput.select();
      } else if (homeInput) {
        homeInput.focus();
        homeInput.select();
      } else if (itemsInput) {
        itemsInput.focus();
        itemsInput.select();
      } else {
        switchAppTab('places');
        setTimeout(() => document.getElementById('home-search-input')?.focus(), 40);
      }
    }
  });

  let routeSyncTimer = null;
  const scheduleHashRouting = () => {
    if (routeSyncTimer !== null) return;
    routeSyncTimer = setTimeout(() => {
      routeSyncTimer = null;
      handleHashRouting();
    }, 0);
  };
  window.addEventListener('hashchange', scheduleHashRouting);
  window.addEventListener('popstate', scheduleHashRouting);

  let lastBucket = `${isMobileOrTabletViewport()}:${isPhoneViewport()}`;
  let resizeTimer = null;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      const nextBucket = `${isMobileOrTabletViewport()}:${isPhoneViewport()}`;
      if (nextBucket !== lastBucket) {
        lastBucket = nextBucket;
        if (!isInputFocused()) {
          renderCurrentWorkspace();
        }
      } else if (state.globalView?.mode === 'fit-all' || state.globalView?.mode === 'fit-width' || (state.currentView === 'unit' && state.currentLocationId && state.unitGridZoom?.[state.currentLocationId] === 'fit')) {
        applyGlobalViewOptions();
      }
    }, 120);
  });
}

let deferredInstallPrompt = null;
let initialRouteRestored = false;

export function openMobileSearch() {
  switchAppTab('places');
  setTimeout(() => {
    const input = document.getElementById('mobile-find-input') || document.getElementById('home-search-input');
    if (input) {
      input.focus();
      input.select();
    }
  }, 50);
}

export function isStandalonePwa() {
  if (typeof window === 'undefined') return false;
  return Boolean(
    (window.matchMedia && (
      window.matchMedia('(display-mode: standalone)').matches ||
      window.matchMedia('(display-mode: fullscreen)').matches
    )) ||
    window.navigator?.standalone === true
  );
}

function syncStandaloneClass() {
  if (typeof document === 'undefined' || !document.documentElement?.classList) return;
  document.documentElement.classList.toggle('is-standalone', isStandalonePwa());
}

function syncInstallButtons() {
  const standalone = isStandalonePwa();
  const moreBtn = document.getElementById('more-install-app-btn');
  if (moreBtn) {
    moreBtn.style.display = standalone ? 'none' : 'inline-flex';
  }
  const mobileBtn = document.getElementById('m-install-app-btn');
  if (mobileBtn) {
    mobileBtn.style.display = standalone ? 'none' : 'inline-flex';
  }
  const nativeBtn = document.getElementById('pwa-install-native-btn');
  if (nativeBtn) {
    nativeBtn.style.display = (!standalone && deferredInstallPrompt) ? 'inline-flex' : 'none';
  }
}

export function openPwaInstallGuide() {
  if (typeof document === 'undefined') return;
  const modal = document.getElementById('pwa-install-modal');
  const body = document.getElementById('pwa-install-modal-body');
  if (!modal || !body) return;

  const ua = (typeof navigator !== 'undefined' && navigator.userAgent) ? navigator.userAgent : '';
  const isIos = /iPad|iPhone|iPod/i.test(ua) || (typeof navigator !== 'undefined' && navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const isAndroid = /Android/i.test(ua);
  const proto = typeof window !== 'undefined' ? window.location.protocol : 'https:';
  const host = typeof window !== 'undefined' ? window.location.hostname : 'localhost';
  const isLocalHost = host === 'localhost' || host === '127.0.0.1' || host === '::1';
  const needsHttpsHint = proto === 'http:' && !isLocalHost;

  let stepsHtml = '';
  if (isIos) {
    stepsHtml = `
      <ol class="pwa-install-steps">
        <li>Open this page in <strong>Safari</strong>.</li>
        <li>Tap the <strong>Share</strong> button (square with an up arrow).</li>
        <li>Scroll down and tap <strong>Add to Home Screen</strong>.</li>
        <li>Tap <strong>Add</strong> — launching from the icon opens full screen without Safari bars.</li>
      </ol>
    `;
  } else if (isAndroid) {
    stepsHtml = `
      <ol class="pwa-install-steps">
        <li>Open this page in <strong>Chrome</strong>.</li>
        <li>Tap the <strong>⋮</strong> menu in the top-right corner.</li>
        <li>Tap <strong>Install app</strong> (or <strong>Add to Home screen</strong>).</li>
        <li>Tap <strong>Install</strong> — launching from the Home Screen opens full screen.</li>
      </ol>
      ${needsHttpsHint ? `
        <p class="pwa-install-note">
          Note: Over local Wi-Fi, Chrome requires the server's <strong>HTTPS</strong> address (port 8443) to install as a full-screen app without a browser bar.
        </p>
      ` : ''}
    `;
  } else {
    stepsHtml = `
      <ol class="pwa-install-steps">
        <li>In <strong>Chrome</strong> or <strong>Edge</strong>, click the <strong>Install</strong> icon on the right side of the address bar.</li>
        <li>Or open the browser <strong>⋮</strong> menu → <strong>Cast, save, and share</strong> → <strong>Install page as app</strong>.</li>
      </ol>
      ${needsHttpsHint ? `
        <p class="pwa-install-note">
          Note: Over local Wi-Fi, browsers require <strong>HTTPS</strong> (port 8443) or localhost to enable one-click full-screen app install.
        </p>
      ` : ''}
    `;
  }

  body.innerHTML = stepsHtml;
  syncInstallButtons();
  modal.classList.add('open');
}

export async function triggerPwaInstall() {
  if (!deferredInstallPrompt) {
    openPwaInstallGuide();
    return;
  }
  const promptEvent = deferredInstallPrompt;
  deferredInstallPrompt = null;
  promptEvent.prompt();
  try {
    const choice = await promptEvent.userChoice;
    if (choice && choice.outcome === 'accepted') {
      closeModal('pwa-install-modal', true);
    }
  } catch { }
  syncInstallButtons();
}

function syncFullscreenButton() {
  const btn = document.getElementById('more-fullscreen-btn');
  if (!btn) return;
  btn.textContent = document.fullscreenElement ? 'Exit full screen' : 'Full screen';
}

export async function toggleFullScreenMode() {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch { }
  syncFullscreenButton();
}

export function openAppPopupWindow() {
  const w = Math.min(1280, Math.max(900, Math.round(window.screen.availWidth * 0.82)));
  const h = Math.min(860, Math.max(640, Math.round(window.screen.availHeight * 0.85)));
  const left = Math.round((window.screen.availWidth - w) / 2);
  const top = Math.round((window.screen.availHeight - h) / 2);
  const win = window.open(
    window.location.href,
    'WhereIsMyStuffApp',
    `popup=yes,width=${w},height=${h},left=${left},top=${top},resizable=yes`
  );
  if (win) {
    win.focus();
    closeModal('more-modal');
  }
}

let userApprovedSwReload = false;
let swReloadFallbackTimer = null;
let swRefreshing = false;

function showSwUpdateBanner(waitingWorker) {
  if (typeof document === 'undefined' || document.getElementById('sw-update-banner')) return;
  const banner = document.createElement('div');
  banner.id = 'sw-update-banner';
  banner.setAttribute('role', 'status');
  banner.setAttribute('aria-live', 'polite');
  banner.style.cssText = 'position:fixed;top:calc(env(safe-area-inset-top, 0px) + 0.75rem);left:50%;transform:translateX(-50%);z-index:10001;background:#1e293b;color:#f8fafc;padding:0.65rem 1rem;border-radius:10px;border:1px solid #334155;box-shadow:0 6px 24px rgba(0,0,0,0.35);display:flex;align-items:center;gap:0.75rem;font-size:0.875rem;max-width:calc(100vw - 2rem);';
  const msg = document.createElement('span');
  msg.textContent = 'App update ready — save your changes, then reload.';
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'btn btn-primary btn-xs';
  btn.textContent = 'Reload';
  btn.addEventListener('click', () => {
    if (btn.disabled) return;
    btn.disabled = true;
    btn.textContent = 'Reloading…';
    userApprovedSwReload = true;
    allowUnloadOnce();
    if (waitingWorker && waitingWorker.state !== 'activated' && waitingWorker.state !== 'redundant') {
      waitingWorker.postMessage({ type: 'SKIP_WAITING' });
      swReloadFallbackTimer = window.setTimeout(() => {
        if (!swRefreshing) {
          swRefreshing = true;
          window.location.reload();
        }
      }, 2500);
    } else {
      swRefreshing = true;
      window.location.reload();
    }
  });
  banner.appendChild(msg);
  banner.appendChild(btn);
  document.body.appendChild(banner);
}

function handleWaitingServiceWorker(waitingWorker) {
  if (!waitingWorker) return;
  if (typeof hasAnyUnsavedChanges === 'function' && hasAnyUnsavedChanges()) {
    showSwUpdateBanner(waitingWorker);
    return;
  }
  waitingWorker.postMessage({ type: 'SKIP_WAITING' });
}

function initPwaAndWindowModes() {
  if (typeof window === 'undefined') return;

  if ('serviceWorker' in navigator) {
    const hadController = Boolean(navigator.serviceWorker.controller);
    navigator.serviceWorker.addEventListener('controllerchange', () => {
      if (!hadController || swRefreshing) return;
      if (!userApprovedSwReload && typeof hasAnyUnsavedChanges === 'function' && hasAnyUnsavedChanges()) {
        showSwUpdateBanner(null);
        return;
      }
      if (swReloadFallbackTimer) {
        clearTimeout(swReloadFallbackTimer);
        swReloadFallbackTimer = null;
      }
      swRefreshing = true;
      window.location.reload();
    });
    navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).then((reg) => {
      if (reg && reg.waiting && navigator.serviceWorker.controller) {
        handleWaitingServiceWorker(reg.waiting);
      }
      if (reg && typeof reg.addEventListener === 'function') {
        reg.addEventListener('updatefound', () => {
          const installing = reg.installing;
          if (!installing || typeof installing.addEventListener !== 'function') return;
          installing.addEventListener('statechange', () => {
            if (installing.state === 'installed' && navigator.serviceWorker.controller) {
              handleWaitingServiceWorker(installing);
            }
          });
        });
      }
    }).catch(() => { });
  }

  syncStandaloneClass();
  syncInstallButtons();

  if (window.matchMedia) {
    const standaloneMq = window.matchMedia('(display-mode: standalone)');
    const onDisplayModeChange = () => {
      syncStandaloneClass();
      syncInstallButtons();
    };
    if (typeof standaloneMq.addEventListener === 'function') {
      standaloneMq.addEventListener('change', onDisplayModeChange);
    }
  }

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    syncInstallButtons();
  });

  window.addEventListener('appinstalled', () => {
    deferredInstallPrompt = null;
    closeModal('pwa-install-modal', true);
    syncStandaloneClass();
    syncInstallButtons();
  });

  document.addEventListener('fullscreenchange', syncFullscreenButton);
  syncFullscreenButton();

  let scrollSaveTimer = null;
  document.addEventListener(
    'scroll',
    (e) => {
      const target = e.target;
      if (target && (target.id === 'unit-scroll-region' || target.id === 'app-workspace')) {
        clearTimeout(scrollSaveTimer);
        scrollSaveTimer = setTimeout(() => saveLastScroll(target.scrollTop), 150);
      }
    },
    true
  );
}

state.onWorkspaceRefresh = () => {
  if (!initialRouteRestored) {
    initialRouteRestored = true;
    const currentHash = window.location.hash;
    if (!currentHash || currentHash === '#' || currentHash === '#/') {
      const saved = getSavedLastRoute();
      if (saved && saved !== '#' && saved !== '#/') {
        history.replaceState(null, '', saved);
        handleHashRouting();
        restoreLastScroll();
        return;
      }
    }
  }

  if (window.location.hash && window.location.hash !== '#' && window.location.hash !== '#/') {
    handleHashRouting();
  } else {
    renderCurrentWorkspace();
  }
};

function startHintRotation() {
  if (typeof window === 'undefined') return;
  const prefersReduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (prefersReduced) return;

  setInterval(() => {
    if ((typeof document !== 'undefined' && document.hidden) || state.activeTab !== 'places' || state.currentView !== 'home' || state.homeSearchQuery) return;
    state.homeSearchHintIndex = (state.homeSearchHintIndex + 1) % HOME_SEARCH_HINTS.length;
    const sub = document.getElementById('home-search-subtext');
    if (sub) sub.textContent = HOME_SEARCH_HINTS[state.homeSearchHintIndex];
  }, 4200);
}

function showPinUnlockModal() {
  if (typeof document === 'undefined' || document.getElementById('wims-pin-unlock-overlay')) {
    return;
  }
  const overlay = document.createElement('div');
  overlay.id = 'wims-pin-unlock-overlay';
  overlay.className = 'pin-unlock-overlay';
  overlay.setAttribute('role', 'dialog');
  overlay.setAttribute('aria-modal', 'true');
  overlay.setAttribute('aria-labelledby', 'pin-unlock-title');
  overlay.style.cssText = [
    'position:fixed', 'inset:0', 'z-index:9999', 'display:flex',
    'align-items:center', 'justify-content:center', 'padding:16px',
    'background:rgba(15,23,42,0.82)', 'backdrop-filter:blur(4px)'
  ].join(';');

  const card = document.createElement('form');
  card.className = 'pin-unlock-card';
  card.style.cssText = [
    'width:100%', 'max-width:340px', 'padding:20px', 'border-radius:14px',
    'background:var(--surface-card, #131c31)', 'color:var(--text-primary, #f8fafc)',
    'border:1px solid var(--border-subtle, rgba(148,163,184,0.25))', 'box-shadow:0 20px 40px rgba(0,0,0,0.45)'
  ].join(';');

  const title = document.createElement('h2');
  title.id = 'pin-unlock-title';
  title.textContent = 'Enter Access PIN';
  title.style.cssText = 'margin:0 0 8px 0;font-size:1.1rem;font-weight:700;';

  const sub = document.createElement('p');
  sub.textContent = 'This WhereIsMyStuff inventory is protected by a PIN.';
  sub.style.cssText = 'margin:0 0 14px 0;font-size:0.875rem;opacity:0.8;';

  const label = document.createElement('label');
  label.htmlFor = 'pin-unlock-input';
  label.className = 'sr-only';
  label.textContent = 'Access PIN';

  const input = document.createElement('input');
  input.id = 'pin-unlock-input';
  input.className = 'pin-unlock-input';
  input.type = 'password';
  input.autocomplete = 'current-password';
  input.placeholder = 'Enter PIN';
  input.required = true;
  input.style.cssText = [
    'width:100%', 'box-sizing:border-box', 'padding:10px 12px', 'border-radius:8px',
    'border:1px solid var(--border-subtle, rgba(148,163,184,0.35))', 'background:var(--surface-input, #0f172a)',
    'color:inherit', 'font-size:1rem', 'margin-bottom:10px'
  ].join(';');

  const errEl = document.createElement('div');
  errEl.setAttribute('role', 'alert');
  errEl.setAttribute('aria-live', 'assertive');
  errEl.style.cssText = 'min-height:18px;font-size:0.82rem;color:var(--danger-500, #f87171);margin-bottom:10px;';

  const submitBtn = document.createElement('button');
  submitBtn.type = 'submit';
  submitBtn.textContent = 'Unlock';
  submitBtn.style.cssText = [
    'width:100%', 'padding:10px 14px', 'border:0', 'border-radius:8px',
    'background:var(--accent-primary, #0284c7)', 'color:#fff', 'font-weight:600', 'cursor:pointer'
  ].join(';');

  card.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    errEl.textContent = '';
    submitBtn.disabled = true;
    try {
      const loginController = new AbortController();
      const loginTimer = setTimeout(() => loginController.abort(), 15000);
      let resp;
      try {
        resp = await fetch('/api/v1/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ pin: input.value }),
          signal: loginController.signal
        });
      } finally {
        clearTimeout(loginTimer);
      }
      if (!resp.ok) {
        const body = await resp.json().catch(() => null);
        errEl.textContent = body?.error?.message || 'Incorrect PIN. Please try again.';
        input.focus();
        return;
      }
      overlay.remove();
      loadAllData();
    } catch {
      errEl.textContent = 'Could not connect. Please try again.';
    } finally {
      submitBtn.disabled = false;
    }
  });

  card.append(title, sub, label, input, errEl, submitBtn);
  overlay.appendChild(card);
  document.body.appendChild(overlay);
  input.focus();
}

async function refreshSecurityStatusUi() {
  if (typeof document === 'undefined') return;
  const secSection = document.getElementById('more-security-section');
  if (!secSection) return;
  try {
    const auth = await apiGet('/api/v1/auth/status', '');
    secSection.style.display = auth && auth.auth_enabled ? '' : 'none';
  } catch {
    secSection.style.display = 'none';
  }
}

async function signOutCurrentSession() {
  try {
    await apiPost('/api/v1/auth/logout', undefined, 'Could not sign out.');
    clearInventoryState();
    closeModal('more-modal', true);
    showToast('Signed out.');
    showPinUnlockModal();
  } catch (err) {
    showToast(err?.message || 'Could not sign out.', 'error');
  }
}

async function revokeAllSessions() {
  const ok = await confirmAction(
    'Sign out every device and browser session? You will need to enter your PIN or password again.',
    { title: 'Sign out all devices?', confirmText: 'Sign Out All' }
  );
  if (!ok) return;
  try {
    await apiPost('/api/v1/auth/sessions/revoke-all', undefined, 'Could not revoke sessions.');
    clearInventoryState();
    closeModal('more-modal', true);
    showToast('Signed out all devices.');
    showPinUnlockModal();
  } catch (err) {
    showToast(err?.message || 'Could not revoke sessions.', 'error');
  }
}

async function refreshBackupStatusUi() {
  if (typeof document === 'undefined') return;
  const statusEl = document.getElementById('more-backup-status');
  const errEl = document.getElementById('more-backup-error');
  const dlLink = document.getElementById('more-backup-download-link');
  if (!statusEl) return;

  try {
    const data = await apiGet('/api/v1/system/backups', 'Could not load backup status.');
    const autoText = data.auto_backup_enabled
      ? `Auto-backup: every ${data.interval_hours}h (keeps last ${data.retention_count})`
      : 'Auto-backup: off';
    if (data.latest_backup) {
      const mb = (data.latest_backup.size_bytes / (1024 * 1024)).toFixed(2);
      const when = new Date(data.latest_backup.created_at).toLocaleString();
      statusEl.textContent = `${autoText} • Last: ${when} (${mb} MB)`;
      if (dlLink) {
        dlLink.href = `/api/v1/system/backups/${encodeURIComponent(data.latest_backup.filename)}`;
        dlLink.textContent = `Download ${data.latest_backup.filename} →`;
        dlLink.style.display = 'inline-block';
      }
    } else {
      statusEl.textContent = `${autoText} • No backups yet`;
      if (dlLink) dlLink.style.display = 'none';
    }
    if (errEl) {
      if (data.last_error) {
        const failCount = Number(data.consecutive_failures) || 1;
        errEl.textContent = `Last backup error (${failCount} failure${failCount === 1 ? '' : 's'}): ${data.last_error}`;
        errEl.style.display = 'block';
      } else {
        errEl.textContent = '';
        errEl.style.display = 'none';
      }
    }
  } catch {
    if (errEl) {
      errEl.textContent = 'Could not reach server to verify backup status.';
      errEl.style.display = 'block';
    }
  }
}

async function triggerBackupNow() {
  const btn = document.getElementById('more-backup-btn');
  const titleEl = document.getElementById('more-backup-btn-title');
  if (btn && btn.disabled) return;
  if (btn) btn.disabled = true;
  if (titleEl) titleEl.textContent = 'Backing up...';

  try {
    const res = await apiPost('/api/v1/system/backup?include_uploads=true', undefined, 'Backup failed.', {
      timeoutMs: 120000
    });
    const mb = (res.size_bytes / (1024 * 1024)).toFixed(2);
    showToast(`Backup saved: ${res.filename} (${mb} MB)`);
    await refreshBackupStatusUi();
  } catch (err) {
    showToast(err?.message || 'Backup failed.', 'error');
  } finally {
    if (btn) btn.disabled = false;
    if (titleEl) titleEl.textContent = 'Back Up Inventory Now';
  }
}

function bootstrapApp() {
  initTheme();
  registerContainerGridRenderer(renderContainerGridHtml);
  registerRouteViews({
    renderCatalogView,
    renderDrawerView,
    renderHomePlacesView,
    renderNeedsHomeView,
    renderItemView,
    renderRoomView,
    renderStorageUnitView,
    isPhoneViewport,
    navToTouchCapture,
    renderTouchCaptureView,
    resetMobileFindState,
  });
  registerActions(APP_ACTIONS);
  initDelegatedEvents();
  initKeyboardAndRouter();
  initDialogA11y();
  initPwaAndWindowModes();
  bindDesktopPhotoIntercepts();
  initUnsavedGuard();
  if (typeof window !== 'undefined') {
    const syncOfflineBanner = () => {
      const banner = document.getElementById('offline-banner');
      if (!banner) return;
      banner.hidden = !(typeof navigator !== 'undefined' && navigator.onLine === false);
    };
    let wasOffline = typeof navigator !== 'undefined' && navigator.onLine === false;
    syncOfflineBanner();
    window.addEventListener('offline', () => {
      wasOffline = true;
      syncOfflineBanner();
    });
    window.addEventListener('online', () => {
      syncOfflineBanner();
      if (wasOffline) {
        wasOffline = false;
        showToast('Back online.');
      }
    });
    window.addEventListener('wims:auth-required', () => {
      clearInventoryState();
      showPinUnlockModal();
    });
    window.addEventListener('wims:more-opened', () => {
      void refreshBackupStatusUi();
      void refreshSecurityStatusUi();
    });
  }
  onCrossTabSync(() => {
    loadAllData();
  });
  startHintRotation();
  loadAllData();
}

export const APP_ACTIONS = {
  noop: () => {},
  triggerBackupNow,
  signOutCurrentSession,
  revokeAllSessions,
  navToHome: navToHome,
  openAddSheet: openAddSheet,
  chooseAddAction: chooseAddAction,
  applyPlacementChip: applyPlacementChip,
  switchAppTab: switchAppTab,
  openMoreModal: () => openMoreModal(initTheme),
  navToItem: navToItem,
  editItemFromView: editItemFromView,
  deleteItemFromView: deleteItemFromView,
  verifyItemFromView: verifyItemFromView,
  closeOnScrim: closeOnScrim,
  closeModal: closeModal,
  resolveConfirmModal: resolveConfirmModal,
  closeConfirmOnScrim: closeConfirmOnScrim,
  resolveUnsavedPrompt: resolveUnsavedPrompt,
  resolveScanAbortPrompt: resolveScanAbortPrompt,
  closeScanAbortOnScrim: closeScanAbortOnScrim,
  handleItemFormSubmit: handleItemFormSubmit,
  handleItemPhotoPreview: handleItemPhotoPreview,
  openAddItemModal: openAddItemModal,
  openAddItemWithPrefill: openAddItemWithPrefill,
  openAddStorageModal: openAddStorageModal,
  openUnitSetupWizard: openUnitSetupWizard,
  openExistingUnitCaptureWizard: openExistingUnitCaptureWizard,
  closeUnitSetupWizard: closeUnitSetupWizard,
  launchMobileUnitSetup: launchMobileUnitSetup,
  openLabelScanModal: openLabelScanModal,
  closeLabelScanModal: closeLabelScanModal,
  closeNoModelModal: closeNoModelModal,
  retryVisionModelCheck: retryVisionModelCheck,
  continueManualFromNoModel: continueManualFromNoModel,
  openEditStorageModal: openEditStorageModal,
  handleStorageFormSubmit: handleStorageFormSubmit,
  setStorageTypeChoice: setStorageTypeChoice,
  selectRoomEmoji: selectRoomEmoji,
  handleStorageParentChange: handleStorageParentChange,
  handleItemLocationChange: handleItemLocationChange,
  switchManualItemToSmartImport: switchManualItemToSmartImport,
  toggleItemLocationPicker: toggleItemLocationPicker,
  toggleStorageParentPicker: toggleStorageParentPicker,
  toggleAutoDrawersUi: toggleAutoDrawersUi,
  toggleUseGridUi: toggleUseGridUi,
  openInlineGridDesigner: openInlineGridDesigner,
  cancelInlineGridDesigner: cancelInlineGridDesigner,
  renderCurrentWorkspace: renderCurrentWorkspace,
  updateGridDesignerDimensions: updateGridDesignerDimensions,
  applyGridPreset: applyGridPreset,
  toggleDesignerMultiSelect: toggleDesignerMultiSelect,
  toggleRowSectionBreak: toggleRowSectionBreak,
  handleDesignerCellClick: handleDesignerCellClick,
  handleDesignerDragStart: handleDesignerDragStart,
  handleDesignerDragOver: handleDesignerDragOver,
  handleDesignerDragLeave: handleDesignerDragLeave,
  handleDesignerDragEnd: handleDesignerDragEnd,
  handleDesignerDropOnSlot: handleDesignerDropOnSlot,
  handleDesignerDropOnEmpty: handleDesignerDropOnEmpty,
  handleGridSlotDragStart: handleGridSlotDragStart,
  handleGridSlotDragOver: handleGridSlotDragOver,
  handleGridSlotDragLeave: handleGridSlotDragLeave,
  handleGridSlotDragEnd: handleGridSlotDragEnd,
  handleGridSlotDropOnSlot: handleGridSlotDropOnSlot,
  handleGridSlotDropOnEmpty: handleGridSlotDropOnEmpty,
  fillAllEmptyDesignerCells: fillAllEmptyDesignerCells,
  autoNameAllDesignerSlots: autoNameAllDesignerSlots,
  setDesignerDefaultType: setDesignerDefaultType,
  addDrawerAtEmptyCell: addDrawerAtEmptyCell,
  combineSelectedDesignerCells: combineSelectedDesignerCells,
  nudgeSelectedDesignerSlot: nudgeSelectedDesignerSlot,
  resizeSelectedDesignerSlot: resizeSelectedDesignerSlot,
  splitSelectedDesignerSlot: splitSelectedDesignerSlot,
  removeSelectedDesignerSlot: removeSelectedDesignerSlot,
  updateSelectedDesignerSlotField: updateSelectedDesignerSlotField,
  designerClearSelection: designerClearSelection,
  saveGridDesigner: saveGridDesigner,
  undoGridDesigner: undoGridDesigner,
  redoGridDesigner: redoGridDesigner,
  updateDrawerBatchPreview: updateDrawerBatchPreview,
  handleStoragePhotoChange: handleStoragePhotoChange,
  handleStorageDelete: handleStorageDelete,
  openRapidEntryModal: openRapidEntryModal,
  onVisionProviderChange: onVisionProviderChange,
  applyDetectedItemsToText: applyDetectedItemsToText,
  saveDetectedItemsDirect: saveDetectedItemsDirect,
  setRapidSaveMode: setRapidSaveMode,
  toggleRapidLocationPicker: toggleRapidLocationPicker,
  handleRapidLocationChange: handleRapidLocationChange,
  openRapidManualMode: openRapidManualMode,
  scanExistingLocationPhotos: scanExistingLocationPhotos,
  toggleRapidAdvancedOptions: toggleRapidAdvancedOptions,
  openRapidLlmMode: openRapidLlmMode,
  closeRapidLlmMode: closeRapidLlmMode,
  refreshLlmPromptPreview: refreshLlmPromptPreview,
  copyLlmInventoryPrompt: copyLlmInventoryPrompt,
  importLlmJsonToRapidList: importLlmJsonToRapidList,
  handleRapidAddPartKeydown: handleRapidAddPartKeydown,
  handleRapidAddPartPaste: handleRapidAddPartPaste,
  addPartToRapidList: addPartToRapidList,
  toggleRapidDetectedItem: toggleRapidDetectedItem,
  toggleAllRapidDetectedItems: toggleAllRapidDetectedItems,
  clearRapidAiCrops: clearRapidAiCrops,
  toggleRapidItemDetails: toggleRapidItemDetails,
  updateRapidDetectedItemField: updateRapidDetectedItemField,
  removeRapidDetectedItem: removeRapidDetectedItem,
  toggleRapidItemAsBox: toggleRapidItemAsBox,
  openConvertItemToBoxModal: openConvertItemToBoxModal,
  submitConvertItemToBox: submitConvertItemToBox,
  openMoveBoxModal: openMoveBoxModal,
  submitMoveBox: submitMoveBox,
  runRapidAiScan: runRapidAiScan,
  startRapidPhoneCapture: startRapidPhoneCapture,
  triggerRapidPhotoInput: triggerRapidPhotoInput,
  triggerRapidPhotoAndScan: triggerRapidPhotoAndScan,
  triggerRapidPdfAndScan: triggerRapidPdfAndScan,
  handleRapidPhotoSelected: handleRapidPhotoSelected,
  handleRapidSpotPhotoSelected: handleRapidSpotPhotoSelected,
  handleRapidPdfSelected: handleRapidPdfSelected,
  triggerCompartmentUploadPdf: triggerCompartmentUploadPdf,
  handleCompartmentUploadPdf: handleCompartmentUploadPdf,
  submitRapidEntry: submitRapidEntry,
  finishLocationPhoneCapture: finishLocationPhoneCapture,
  setPhoneCaptureSaveMode: setPhoneCaptureSaveMode,
  toggleDrawerLabelEdit: toggleDrawerLabelEdit,
  saveDrawerLabel: saveDrawerLabel,
  scanPhoneForLocation: scanPhoneForLocation,
  triggerDrawerDirectPhotoUpload: triggerDrawerDirectPhotoUpload,
  handleDrawerDirectPhotoUpload: handleDrawerDirectPhotoUpload,
  deleteDrawerPhoto: deleteDrawerPhoto,
  triggerItemAttachmentUpload: triggerItemAttachmentUpload,
  handleItemAttachmentUpload: handleItemAttachmentUpload,
  triggerItemExtraPhotoUpload: triggerItemExtraPhotoUpload,
  handleItemExtraPhotoUpload: handleItemExtraPhotoUpload,
  pasteItemMainPhoto: pasteItemMainPhoto,
  pasteItemExtraPhoto: pasteItemExtraPhoto,
  openItemPhoneCapture: openItemPhoneCapture,
  deleteItemAttachment: deleteItemAttachment,
  openDocumentStudioModal: openDocumentStudioModal,
  closeDocumentStudioModal: closeDocumentStudioModal,
  closeDocumentStudioOnScrim: closeDocumentStudioOnScrim,
  createTypesetPdfFromAttachment: createTypesetPdfFromAttachment,
  openItemSavedPhotosInDocumentStudio: openItemSavedPhotosInDocumentStudio,
  cancelInlineItemRename: cancelInlineItemRename,
  deleteDrawerFromMenu: deleteDrawerFromMenu,
  dismissQuickAddFeedback: dismissQuickAddFeedback,
  quickAddDrawerItems: quickAddDrawerItems,
  saveInlineItemRename: saveInlineItemRename,
  selectDrawerShowcasePhoto: selectDrawerShowcasePhoto,
  setDrawerItemsViewMode: setDrawerItemsViewMode,
  startInlineItemRename: startInlineItemRename,
  stepDrawerPhotoZoom: stepDrawerPhotoZoom,
  toggleDrawerPhotoMagnify: toggleDrawerPhotoMagnify,
  toggleDrawerPhotosStrip: toggleDrawerPhotosStrip,
  openDrawerActivePhotoViewer: openDrawerActivePhotoViewer,
  toggleGenericReviewMode: toggleGenericReviewMode,
  toggleQuickAddMoreMenu: toggleQuickAddMoreMenu,
  adjustDrawerItemQty: adjustDrawerItemQty,
  removeDrawerItem: removeDrawerItem,
  openQuickPhotoModal: openQuickPhotoModal,
  handleQuickPhotoSelected: handleQuickPhotoSelected,
  startQuickPhotoPhoneCapture: startQuickPhotoPhoneCapture,
  submitQuickPhoto: submitQuickPhoto,
  openPrintQrModal: openPrintQrModal,
  openBulkQrPrintModal: openBulkQrPrintModal,
  handlePrintQrBaseChange: handlePrintQrBaseChange,
  resetPrintQrBaseUrl: resetPrintQrBaseUrl,
  triggerBrowserPrint: triggerBrowserPrint,
  setAppTheme: setAppTheme,
  openLightbox: openLightbox,
  closeLightbox: closeLightbox,
  handleGlobalBack: handleGlobalBack,
  handleHomeSearchInput: handleHomeSearchInput,
  handleHomePhotoSearch: handleHomePhotoSearch,
  clearHomeSearch: clearHomeSearch,
  handleUnitQuickSearchInput: handleUnitQuickSearchInput,
  handleUnitQuickSearchKeydown: handleUnitQuickSearchKeydown,
  clearUnitQuickSearch: clearUnitQuickSearch,
  selectUnitQuickSearchResult: selectUnitQuickSearchResult,
  setUnitGridZoom: setUnitGridZoom,
  applyGlobalViewOptions: applyGlobalViewOptions,
  stepGlobalZoom: stepGlobalZoom,
  setGlobalViewMode: setGlobalViewMode,
  toggleGlobalViewMode: toggleGlobalViewMode,
  resetGlobalViewOptions: resetGlobalViewOptions,
  openHomeCameraSnap: openHomeCameraSnap,
  setHomePage: setHomePage,
  skipNeedsHomeContainer: skipNeedsHomeContainer,
  navToNeedsHome: navToNeedsHome,
  navToRoom: navToRoom,
  navToStorageUnit: navToStorageUnit,
  navToDrawer: navToDrawer,
  scrollSlotCarousel: scrollSlotCarousel,
  syncSlotCarousel: syncSlotCarousel,
  handleSlotCarouselWheel: handleSlotCarouselWheel,
  locateDrawerInUnit: locateDrawerInUnit,
  convertContainerToLooseBox: convertContainerToLooseBox,
  quickMoveContainerToRoom: quickMoveContainerToRoom,
  handleItemsSearchInput: handleItemsSearchInput,
  selectCategory: selectCategory,
  handleSubFilterChange: handleSubFilterChange,
  clearAllCatalogFilters: clearAllCatalogFilters,
  catalogPagePrev: catalogPagePrev,
  catalogPageNext: catalogPageNext,
  retryCatalogLoad: retryCatalogLoad,
  adjustItemQty: adjustItemQty,
  compressImageFile: compressImageFile,
  closePhonePhotoModal: closePhonePhotoModal,
  closePhonePhotoOnScrim: closePhonePhotoOnScrim,
  chooseDesktopFileFallback: chooseDesktopFileFallback,
  refreshPhonePhotoQr: refreshPhonePhotoQr,
  editExistingPhoto: editExistingPhoto,
  rotatePhotoEditor: rotatePhotoEditor,
  setPhotoEditorMode: setPhotoEditorMode,
  startPhotoEditorCornerPick: startPhotoEditorCornerPick,
  flattenPhotoEditorQuad: flattenPhotoEditorQuad,
  setPhotoEditorFineRotation: setPhotoEditorFineRotation,
  nudgePhotoEditorFineRotation: nudgePhotoEditorFineRotation,
  setPhotoEditorScale: setPhotoEditorScale,
  resetPhotoEditorCrop: resetPhotoEditorCrop,
  closePhotoEditorModal: closePhotoEditorModal,
  closePhotoEditorOnScrim: closePhotoEditorOnScrim,
  applyPhotoEditor: applyPhotoEditor,
  toggleUnitMoreMenu: toggleUnitMoreMenu,
  closeUnitMoreMenu: closeUnitMoreMenu,
  handleUnitMoreKeydown: handleUnitMoreKeydown,
  openUnitPhotoViewer: openUnitPhotoViewer,
  openOverallPhotoViewer: openOverallPhotoViewer,
  stepOverallPhotoViewer: stepOverallPhotoViewer,
  toggleOverallPhotoEditMode: toggleOverallPhotoEditMode,
  overallViewerAddPhoto: overallViewerAddPhoto,
  overallViewerCropPhoto: overallViewerCropPhoto,
  overallViewerSetCover: overallViewerSetCover,
  overallViewerRemovePhoto: overallViewerRemovePhoto,
  unitViewerReplacePhoto: unitViewerReplacePhoto,
  unitViewerCropPhoto: unitViewerCropPhoto,
  unitViewerRemovePhoto: unitViewerRemovePhoto,
  openMoveContainerModal: openMoveContainerModal,
  submitMoveContainer: submitMoveContainer,
  deleteContainerFromMenu: deleteContainerFromMenu,
  deleteSpaceFromMenu: deleteSpaceFromMenu,
  openMobileSearch: openMobileSearch,
  triggerPwaInstall: triggerPwaInstall,
  openPwaInstallGuide: openPwaInstallGuide,
  isStandalonePwa: isStandalonePwa,
  toggleFullScreenMode: toggleFullScreenMode,
  openAppPopupWindow: openAppPopupWindow,
  navToTouchCapture: navToTouchCapture,
  selectTouchRoom: selectTouchRoom,
  selectTouchUnit: selectTouchUnit,
  selectTouchDrawer: selectTouchDrawer,
  stepTouchDrawer: stepTouchDrawer,
  handleTouchPhotoPicked: handleTouchPhotoPicked,
  removePendingTouchPhoto: removePendingTouchPhoto,
  saveTouchDrawerPhotos: saveTouchDrawerPhotos,
  deleteTouchDrawerPhoto: deleteTouchDrawerPhoto,
  startLimitedItemRename: startLimitedItemRename,
  cancelLimitedItemRename: cancelLimitedItemRename,
  saveLimitedItemRename: saveLimitedItemRename,
  handleMobileFindInput: handleMobileFindInput,
  clearMobileFind: clearMobileFind,
  openMobileNotesModal: openMobileNotesModal,
  closeMobileNotesModal: closeMobileNotesModal,
  toggleMobileTheme: toggleMobileTheme,
  toggleItemRenameEdit: toggleItemRenameEdit,
  saveItemRename: saveItemRename,
  toggleItemPartsEditor: toggleItemPartsEditor,
  updateItemPartField: updateItemPartField,
  addItemPartToEditor: addItemPartToEditor,
  removeItemPartFromEditor: removeItemPartFromEditor,
  saveItemPartsList: saveItemPartsList,
  openGroupIntoBoxModal: openGroupIntoBoxModal,
  startBoxPhoneScanFromModal: startBoxPhoneScanFromModal,
  startBoxUploadScanFromModal: startBoxUploadScanFromModal,
  handleGroupBoxTargetChange: handleGroupBoxTargetChange,
  handleGroupBoxNameKeydown: handleGroupBoxNameKeydown,
  toggleGroupBoxItem: toggleGroupBoxItem,
  toggleAllGroupBoxItems: toggleAllGroupBoxItems,
  submitGroupIntoBox: submitGroupIntoBox,
  expandSubBox: expandSubBox,
  toggleExpandSubBox: toggleExpandSubBox,
  toggleDrawerMoreMenu: toggleDrawerMoreMenu,
  toggleItemRowMenu: toggleItemRowMenu,
  toggleBoxRowMenu: toggleBoxRowMenu,
  findAndImportItemPhoto: findAndImportItemPhoto,
  openBoxCoverPhotoPicker: openBoxCoverPhotoPicker,
  setLocationCoverPhoto: setLocationCoverPhoto,
  openOrCreateGridCompartment: openOrCreateGridCompartment,
  startGridCellRename: startGridCellRename,
  startGridCellQuickAdd: startGridCellQuickAdd,
  cancelGridCellInlineEdit: cancelGridCellInlineEdit,
  cancelGridCellInlineEditAndScan: cancelGridCellInlineEditAndScan,
  handleGridCellRenameKeydown: handleGridCellRenameKeydown,
  handleGridCellQuickAddKeydown: handleGridCellQuickAddKeydown,
  saveGridCellRename: saveGridCellRename,
  submitGridCellQuickAdd: submitGridCellQuickAdd,
  scanCompartmentPhotosWithAi: scanCompartmentPhotosWithAi,
  triggerCompartmentUploadAndScan: triggerCompartmentUploadAndScan,
  handleCompartmentUploadAndScan: handleCompartmentUploadAndScan,
  overallViewerScanPhoto: overallViewerScanPhoto,
  updateItemPdfDraftTitle: updateItemPdfDraftTitle,
  toggleItemPdfRemoveSource: toggleItemPdfRemoveSource,
  toggleItemPdfPhotoSelection: toggleItemPdfPhotoSelection,
  selectAllItemPdfPhotos: selectAllItemPdfPhotos,
  setItemMainPhotoFromSaved: setItemMainPhotoFromSaved,
  convertSelectedItemPhotosToPdf: convertSelectedItemPhotosToPdf,
  toggleItemPhotosMoreMenu: toggleItemPhotosMoreMenu,
  toggleItemPdfSelectMode: toggleItemPdfSelectMode,
  openAttachmentViewer: openAttachmentViewer,
  rotateAttachmentViewer: rotateAttachmentViewer,
  discardAttachmentViewerRotation: discardAttachmentViewerRotation,
  saveAttachmentViewerRotation: saveAttachmentViewerRotation,
  toggleAttachmentViewerFullscreen: toggleAttachmentViewerFullscreen,
  closeAttachmentViewerModal: closeAttachmentViewerModal,
  openItemBundleModal: openItemBundleModal,
  setBundleImportMode: setBundleImportMode,
  setAllBundleMultiSelected: setAllBundleMultiSelected,
  toggleBundleMultiItem: toggleBundleMultiItem,
  updateBundleMultiField: updateBundleMultiField,
  triggerBundleFileInput: triggerBundleFileInput,
  handleBundleFilesSelected: handleBundleFilesSelected,
  pasteBundleImage: pasteBundleImage,
  startBundlePhoneCapture: startBundlePhoneCapture,
  setBundleMainImage: setBundleMainImage,
  removeBundleImage: removeBundleImage,
  removeBundleDoc: removeBundleDoc,
  runItemBundleScan: runItemBundleScan,
  skipBundleAiToManual: skipBundleAiToManual,
  backToBundleSources: backToBundleSources,
  submitItemBundle: submitItemBundle,
  overallViewerScanAsBox: overallViewerScanAsBox,
  toggleDrawerPhotoBoxMode: toggleDrawerPhotoBoxMode,
  toggleDrawerPhotoBoxSelection: toggleDrawerPhotoBoxSelection,
  selectAllDrawerBoxPhotos: selectAllDrawerBoxPhotos,
  updateDrawerPhotoBoxDraft: updateDrawerPhotoBoxDraft,
  scanSelectedPhotosAsBox: scanSelectedPhotosAsBox,
  createEmptyBoxFromSelectedPhotos: createEmptyBoxFromSelectedPhotos,
  detachLocationFromSpace: detachLocationFromSpace,
  runUnitMoreAction: runUnitMoreAction,
  runDrawerMoreAction: runDrawerMoreAction,
  runQuickAddMoreAction: runQuickAddMoreAction,
  runBoxRowMenuAction: runBoxRowMenuAction,
  runItemPhotosMoreAction: runItemPhotosMoreAction,
  handleInlineItemRenameKeydown: handleInlineItemRenameKeydown,
  handleDrawerLabelKeydown: handleDrawerLabelKeydown,
  handleDrawerQuickAddKeydown: handleDrawerQuickAddKeydown,
  handleItemRenameKeydown: handleItemRenameKeydown,
  handleItemPartQuickAddKeydown: handleItemPartQuickAddKeydown,
  handleItemUnitLinkClick: handleItemUnitLinkClick,
  handleItemUnitLinkKeydown: handleItemUnitLinkKeydown,
  setMobileUnitViewMode: setMobileUnitViewMode,
  handleMobileUnitFilterInput: handleMobileUnitFilterInput,
  clearMobileUnitFilter: clearMobileUnitFilter,
  openTrashModal: openTrashModal,
  loadTrashItems: loadTrashItems,
  restoreTrashedItem: restoreTrashedItem,
  permanentlyDeleteTrashedItem: permanentlyDeleteTrashedItem,
};

// Explicit minimal window binding kept only for router post-navigation view sync
if (typeof window !== 'undefined') {
  window.applyGlobalViewOptions = applyGlobalViewOptions;
}

if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrapApp);
  } else {
    bootstrapApp();
  }
}
