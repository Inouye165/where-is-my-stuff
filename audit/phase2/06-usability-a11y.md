# Usability & Accessibility — Phase 2

## Scope & method
- **Target**: WIMS working tree at commit `942481f` plus uncommitted frontend changes across 26 files under `app/static/` (notably PR 5B accessibility edits) and untracked `tests/test_pr5b_accessibility.py`.
- **Standard**: WCAG 2.2 Level AA + core usability across journeys J1–J12 (`d:\inventory\audit\PHASE1_UNDERSTANDING.md` §6).
- **Isolated servers**: Seeded synthetic 1x instance (`app_1x`, `--photos 30`: 315 locations, 240 drawers, 60 location photos, 2,000 items, 4,101 audit logs) started on `http://127.0.0.1:8776` and empty instance (`app_empty`) started on `http://127.0.0.1:8786` via `run_isolated.py` (auth off, AI/Ollama off, scanner off). Both servers were terminated cleanly after the audit.
- **Browser subagent status (BLOCKED)**: `invoke_subagent` with `TypeName: "browser"` IS available and was invoked (`WIMS UX Walkthrough`, conversation `52d2fdc1-7668-407e-ae2a-62ca7ce7d33e`). However, the `chrome_devtools` MCP tool call (`list_pages`) timed out after 1m0s waiting for Chrome remote debugging approval (`"Allow remote debugging?"` dialog / `chrome://inspect/#remote-debugging`). No live browser pages were opened or interacted with. Per instructions, the tool call was not retried.
- **Method used**: Comprehensive static UX & WCAG 2.2 AA audit of HTML (`index.html`, `setup.html`, `capture.html`, `label-capture.html`), CSS (`app.css`, `unit-setup.css`), JS modules (`a11y.js`, `dom.js`, `events.js`, `app.js`, `unsaved-guard.js`, `home-view.js`, `unit-view.js`, `drawer-view.js`, `catalog-view.js`, `item-detail-view.js`, `grid-designer.js`, `rapid-entry-modal.js`, `document-studio.js`, `label-scan.js`, `unit-setup-wizard.js`, `mobile-unit-setup.js`, `mobile-views.js`, `capture-page.js`, `label-capture-page.js`), uncommitted `git diff app/static/`, and `tests/test_pr5b_accessibility.py`. No app code, config, tests, or `d:\inventory\data\**` were touched.

---

## Checks run (command → result)
- `git status -s app/static/` → 26 modified files confirmed (`capture.html`, `app.css`, `unit-setup.css`, `index.html`, `app.js`, `catalog-view.js`, `document-studio.js`, `dom.js`, `drawer-view.js`, `grid-designer.js`, `home-view.js`, `item-bundle.js`, `item-detail-view.js`, `item-storage-modals.js`, `label-scan.js`, `mobile-unit-setup.js`, `mobile-views.js`, `rapid-entry-modal.js`, `state.js`, `unit-setup-wizard.js`, `unit-view.js`, `unsaved-guard.js`, `utility-modals.js`, `views-shared.js`, `label-capture.html`, `sw.js`).
- `seed_synthetic.py --scale 1x --photos 30` into scratch `app_1x` → `SEED_OK scale=1x locations=315 drawers=240 location_photos=60 items=2000 audit_logs=4101 photos=30`.
- `run_isolated.py` daemons on `127.0.0.1:8776` (`app_1x`) and `127.0.0.1:8786` (`app_empty`) → started; later cancelled cleanly via `manage_task kill`.
- `invoke_subagent` (`TypeName: "browser"`, Role `"WIMS UX Walkthrough"`) → **BLOCKED**: `chrome_devtools` `list_pages` timed out after 1m0s awaiting remote debugging approval.
- Inline Python WCAG contrast & CSS audit (`app.css`, `unit-setup.css`, `capture.html`, `label-capture.html`, `setup.html`) → `app.css` & `unit-setup.css` theme tokens passed ≥4.5:1 (range `4.84:1`–`10.16:1`); **`capture.html` & `label-capture.html` status pills failed AA** (`2.02:1`–`3.94:1`); `label-capture.html` had `prefers-reduced-motion=0`, `:focus-visible=0`.
- `scratch\p2\ux\static_audit.py` (HTML parser across 4 HTML files + JS template regex scan) → 0 duplicate IDs, 0 missing `for=` targets, 0 missing `aria-*` ref targets, 0 `<img>` without `alt`, 0 positive `tabindex`, 0 empty buttons; **2 unlabeled `<textarea>` controls in `index.html`**; 14 non-interactive `data-action` containers in JS (verified the navigation cards use nested `.card-title-btn` `<button>` elements rather than wrapping nested controls in `role="button"`).
- `scratch\p2\ux\js_a11y_scan.py` (JS icon-only buttons, unlabeled controls, auth/restore UI search) → **11 unlabeled input/select/textarea/checkbox occurrences** across 4 JS modules; 1 title-only icon button (`grid-designer.js:561`); **0 matches** for `/auth/logout`, `/auth/sessions`, `logout`, `Sign out`, `Log out`, or backup restore UI.
- Inline Python CSS target-size & reflow scan (`app.css`, `unit-setup.css`) → 4 interactive controls `< 24×24 CSS px` (`.gd-break-btn`, `.cgrid-quick-btn`, `.drawer-compact-slide-del`, `.doc-crop-handle`) plus thin edge handles `.doc-crop-edge`.
- `Select-String` scans across `app/static/js/*.js` and `index.html` → confirmed drag-only grid move/swap, drag-only Document Studio handles, 0 `autofocus` attributes in `index.html`, missing `<h1>` in `home-view.js` & `catalog-view.js`, `role="tablist"` misuse in `home-view.js:420`, and Escape/menu handling in `app.js:427-500` & `unit-view.js:353-376`.
- Read `tests/test_pr5b_accessibility.py` (342 lines) → confirmed uncommitted PR 5B tests cover `app.css`/`unit-setup.css` token contrast, `display:none` file inputs, Document Studio tab `aria-selected`/`aria-controls`, selected live regions, `@media (hover: none)` hover bar, nested interactive controls inside `role="button"`, and Escape close for dropdown menus — but do not test `capture.html`/`label-capture.html` contrast, SC 2.5.7 dragging alternatives, SC 2.5.8 target sizes, dynamic JS form labels, heading hierarchy, dialog initial/nested focus, or composite tab/menu arrow navigation.

---

## Findings

Summary: **0 Critical · 3 High · 8 Medium · 3 Low** (14 total)

### UX-01 Drag-only move/swap in Grid Designer and live Container Grid (WCAG 2.5.7, 2.1.1)
- Severity: High
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\js\grid-designer.js:1505-1606`: slot inspector provides name, type, Width/Height `−`/`+`, Split, Combine, and Remove — **no Move/Swap button, coordinate selector, or arrow-key handler**.
  - `d:\inventory\app\static\js\grid-designer.js:1675-1755`: `handleDesignerDropOnSlot` and `handleDesignerDropOnEmpty` are only reachable via HTML5 drag-and-drop (`draggable="true"`).
  - `d:\inventory\app\static\js\grid-designer.js:1780-1890`: live Container Grid (`handleGridSlotDropOnSlot`, `handleGridSlotDropOnEmpty`) likewise exposes `draggable="true"` at lines `570-578` with no non-drag alternative.
- Impact: Keyboard-only users, screen-reader users, touch/mobile users where HTML5 drag-and-drop is unreliable or unsupported, and users with motor impairments cannot reorder or move drawers/compartments in J3. High likelihood on mobile/tablet and for assistive-tech users.
- Confidence: High
- Recommended fix: Add accessible single-pointer controls in the Grid Designer inspector (e.g., "Move / Swap" target picker or Up/Down/Left/Right nudges + Row/Col numeric inputs) and an equivalent "Move to slot…" action on the live grid view's compartment menu/actions.
- Effort: M (≤2 days)

### UX-02 No UI for Backup Restore (J11) or Sign Out / Session Revocation (J12)
- Severity: High
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\index.html:925-975` (`#more-modal`): provides "Back Up Inventory Now" and a "Download latest backup →" link, but no restore workflow, instructions, or backup list.
  - `scratch\p2\ux\js_a11y_scan.py` search across all 37 files in `app/static/js/*.js` returned **0 matches** for `/auth/logout`, `/auth/sessions`, `logout`, `Sign out`, `Log out`, or backup restore actions (all `restore` hits were UI/editor/grid state restores).
- Impact: In a PIN-protected household deployment, users cannot sign out on a shared tablet/laptop or revoke a lost device session from the UI, and cannot see or execute recovery steps from the app if data is corrupted or accidentally deleted.
- Confidence: High
- Recommended fix: Add a "Security / Session" section in `#more-modal` (shown when auth is enabled) with "Sign out" and "Sign out other devices" wired to existing auth endpoints, and add a "Backups" restore notice/link (pointing to documented restore steps or a gated restore flow).
- Effort: M (≤2 days)

### UX-03 Unlabeled form controls across modals, wizards, and phone setup (WCAG 1.3.1, 4.1.2)
- Severity: High
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\index.html:581`: `<textarea id="rapid-llm-prompt-preview" ... readonly>` has no `<label>`, `aria-label`, or `aria-labelledby`.
  - `d:\inventory\app\static\index.html:587`: `<textarea id="rapid-llm-json-input" ...>` has no `<label>`, `aria-label`, or `aria-labelledby`.
  - `d:\inventory\app\static\js\rapid-entry-modal.js:878`: `<input type="checkbox" class="ai-detected-chk" ...>` has no `<label>`, `aria-label`, or `title`.
  - `d:\inventory\app\static\js\label-scan.js:1062` (`.lscan-name-input`) and `:1071` (`.lscan-desc-input`): rely on `placeholder` only.
  - `d:\inventory\app\static\js\mobile-unit-setup.js:516` (`#setup-slot-name-input`), `:572` (`#setup-describe-input`), `:765` (`#setup-rename-input`): no `<label>` or `aria-label`.
  - `d:\inventory\app\static\js\unit-setup-wizard.js:923` (`<label class="usw-item-check" title="Include this entry"><input type="checkbox">`), `:929` (`.usw-field-name`), `:951` (part number), `:959` (category), `:967` (notes), `:1122` (`#usw-quick-add-input`): empty label text or `placeholder` only.
- Impact: Screen-reader and voice-control users encounter unlabeled checkboxes and text inputs ("edit text", "checkbox not checked") when importing AI lists, reviewing scan results, auto-labeling compartments, or setting up a unit on phone/desktop.
- Confidence: High
- Recommended fix: Add explicit `<label for="...">` elements (or descriptive `aria-label` attributes including row/item context, e.g. `aria-label="Include item ${name}"`, `aria-label="Compartment ${coord} label"`) on every listed control.
- Effort: S (≤½ day)

### UX-04 Status pills in `capture.html` and `label-capture.html` fail WCAG AA contrast (WCAG 1.4.3)
- Severity: Medium
- Status: CONFIRMED
- Evidence: Computed contrast ratios against the card background blended with pill `rgba()` fill:
  - `d:\inventory\app\static\capture.html:122-130`:
    - Light success pill (`#22c55e` on `#e0f7e8`): **2.02:1** (FAIL < 4.5:1)
    - Light danger pill (`#ef4444` on `#fde5e5`): **3.14:1** (FAIL < 4.5:1)
    - Dark danger pill (`#ef4444` on `#362228`): **3.94:1** (FAIL < 4.5:1)
  - `d:\inventory\app\static\label-capture.html:178-190`:
    - Light success pill (`#10b981` on `#d9f4eb`): **2.19:1** (FAIL < 4.5:1)
    - Light accent pill (`#0ea5e9` on `#d8f1fb`): **2.36:1** (FAIL < 4.5:1)
    - Light danger pill (`#ef4444` on `#fce1e1`): **3.05:1** (FAIL < 4.5:1)
    - Dark danger pill (`#ef4444` on `#3a2228`): **3.88:1** (FAIL < 4.5:1)
  - Note: `tests/test_pr5b_accessibility.py` checks `app.css` and `unit-setup.css` tokens only (all verified ≥4.84:1), missing both phone capture pages.
- Impact: Upload confirmation, info, and error messages on phone handoff pages (J4/J6) are difficult to read, especially outdoors or in bright light mode.
- Confidence: High
- Recommended fix: Reuse the accessible semantic token palette already passing in `app.css`/`unit-setup.css` (e.g., light: `#047857` success, `#0369a1` accent, `#b91c1c` danger; dark: `#f87171` danger), and extend `test_pr5b_accessibility.py` to cover `capture.html` and `label-capture.html`.
- Effort: S (≤½ day)

### UX-05 Interactive controls smaller than 24×24 CSS px (WCAG 2.5.8)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\css\app.css:4961`: `.gd-break-btn` (Grid Designer row divider toggle) is `width: 16px; height: 16px;`.
  - `d:\inventory\app\static\css\app.css:5187`: `.cgrid-quick-btn` (grid slot rename / quick-add buttons, exposed on touch via `@media (hover: none)`) is `width: 20px; height: 20px;`.
  - `d:\inventory\app\static\css\app.css:7998`: `.drawer-compact-slide-del` (delete slide button) is `width: 18px; height: 18px;`.
  - `d:\inventory\app\static\css\app.css:12442`: `.doc-crop-handle` is `width: 14px; height: 14px;`; `.doc-crop-edge.n/.s` is `28px × 10px` and `.w/.e` is `10px × 28px`.
- Impact: Users with tremors, limited dexterity, or using touch screens on phones/tablets frequently miss or mis-tap these targets (especially destructive delete on compact drawer slides).
- Confidence: High (exact CSS rules; runtime spacing offset for 2.5.8 exception could not be measured without browser)
- Recommended fix: Enlarge visual boxes or add transparent `::before` hit-area expansion so every control meets ≥24×24 CSS px (≥32–44px on touch viewports).
- Effort: S (≤½ day)

### UX-06 `label-capture.html` lacks `prefers-reduced-motion` and `:focus-visible` rules (WCAG 2.3.3, 2.4.7)
- Severity: Medium
- Status: CONFIRMED
- Evidence: CSS scan of `d:\inventory\app\static\label-capture.html` returned `prefers-reduced-motion=0` and `:focus-visible=0` (only `label:focus-within` exists at lines 203-206). By contrast, `capture.html` includes both `:focus-visible` and `@media (prefers-reduced-motion: reduce)`.
- Impact: Standalone auto-label phone capture page lacks consistent focus ring styling and reduced-motion safeguards.
- Confidence: High
- Recommended fix: Copy the `:focus-visible` and `@media (prefers-reduced-motion: reduce)` blocks from `capture.html:188-200` into `label-capture.html` (and add `:focus-visible` to `setup.html` inline defaults if any element isn't covered by `unit-setup.css`).
- Effort: S (≤½ day)

### UX-07 Pointer-drag-only crop, split compare, pan, and quad handles in Document Studio (WCAG 2.5.7, 2.1.1)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\js\document-studio.js:875-929`: `#doc-camera-crop-box` move/resize uses `pointerdown`/`pointermove`/`pointerup` only, with no keyboard handlers or button/numeric inputs.
  - `d:\inventory\app\static\js\document-studio.js:1345-1407`: canvas `split` compare divider, `pan`, and `quad-0`..`quad-3` corner drags use pointer drag only. (Compare with `photo-editor.js:97`, which offers a "Click 4 Corners" non-drag option for quad mode.)
- Impact: Keyboard-only and switch/pointer-challenged users cannot adjust Document Studio crop areas, compare slider, pan, or perspective corners in J9.
- Confidence: High
- Recommended fix: Add a "Click 4 Corners" mode matching `photo-editor.js`, arrow-key/Shift+arrow movement on focusable crop handles, and range/number controls for split compare ratio.
- Effort: M (≤2 days)

### UX-08 Invalid `role="tablist"` pagination in Home view and incomplete arrow-key nav on menus/tabs (WCAG 4.1.2, 2.1.1)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\js\home-view.js:420-430`: `<div class="home-page-dots" role="tablist" aria-label="More rooms">` wraps plain `<button class="page-dot-btn">` buttons with no `role="tab"`, no `aria-selected`, no `aria-controls`, no `tabpanel`, and no `aria-current="page"`.
  - `d:\inventory\app\static\js\document-studio.js:1176-1212`: `role="tablist"` tabs update `aria-selected` correctly, but `Select-String` found no `ArrowLeft`/`ArrowRight` keyboard handler.
  - `d:\inventory\app\static\js\unit-view.js:353-376`: `handleUnitMoreKeydown` handles `ArrowDown`/`ArrowUp`/`Home`/`End`/`Tab` for `#unit-more-menu`, whereas the other `role="menu"` popups (`drawer-view.js:1347, 1513, 1686, 1900` and `item-detail-view.js:958`) do not share that keyboard handler.
- Impact: Screen readers announce misleading tab semantics on room pagination and inconsistent keyboard behavior across menus and Document Studio tabs.
- Confidence: High
- Recommended fix: Change `.home-page-dots` to `<nav aria-label="Spaces pages">` with `aria-current="page"` on the active button; extract `handleUnitMoreKeydown` into `a11y.js` / `views-shared.js` for all `role="menu"` dropdowns; add Left/Right arrow navigation to Document Studio tablists.
- Effort: S (≤½ day)

### UX-09 Missing `<h1>` / skipped heading levels on desktop Home and Catalog views (WCAG 1.3.1)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `Select-String "<h1\b"` across all JS views found `<h1>` in `drawer-view.js:1822`, `item-detail-view.js:1153`, `unit-view.js:116, 650`, `mobile-views.js` (6 views), and `mobile-unit-setup.js` (5 views) — **none in `home-view.js` or `catalog-view.js`**.
  - `home-view.js:390-580` starts at `<h2>` ("Needs a home", "Your spaces", room tile names).
  - `catalog-view.js:139-213` starts at `<h3>` ("No items added yet") / `<h4>` (item card names), skipping both `<h1>` and `<h2>`.
- Impact: Screen-reader users navigating by heading level lose the primary page landmark title on the two most frequently visited desktop views (J1).
- Confidence: High
- Recommended fix: Render a visible (or clean `.sr-only` on Home if layout forbids a visible heading) `<h1>` in both `home-view.js` and `catalog-view.js`, and keep card titles one level below their section heading.
- Effort: S (≤½ day)

### UX-10 Modals lack `autofocus` (focus lands on `×` close) and nested modal close jumps to `focusables[0]` (WCAG 2.4.3)
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - `Select-String "autofocus" d:\inventory\app\static\index.html` returned **0 matches**.
  - `d:\inventory\app\static\js\a11y.js:80-90`: without `[autofocus]`, `activateDialogFocus()` focuses `focusables[0]`, which in every modal card is the top-right `.modal-close-btn` (`×`) rather than the first input (e.g., `#item-name`) or the safe `Cancel` button on destructive confirmations (`#app-confirm-cancel-btn`, `index.html:1498`).
  - `d:\inventory\app\static\js\a11y.js:105-115`: when closing a nested modal (e.g., `#app-confirm-modal` or `#unsaved-confirm-modal` opened from inside another modal), `deactivateDialogFocus()` focuses `focusables[0]` of the underlying dialog instead of restoring focus to `removed.opener`.
- Impact: Slows keyboard workflows on add/edit forms, places initial focus on an icon close button instead of Cancel on destructive confirms (J10), and drops keyboard users back to the top of parent modals after dismissing a child prompt.
- Confidence: High
- Recommended fix: Add `autofocus` to the primary safe focus target on each modal (first input in form modals, `Cancel` in `#app-confirm-modal`, `Keep editing` in `#unsaved-confirm-modal`), and in `a11y.js:105-115` restore focus to `removed.opener` whenever it is still connected inside `topDialog`.
- Effort: S (≤½ day)

### UX-11 Error toasts auto-dismiss after 7s with no pause on hover or focus (WCAG 2.2.1)
- Severity: Medium
- Status: CONFIRMED
- Evidence: `d:\inventory\app\static\js\dom.js:101-106`: `const durationMs = type === 'error' ? 7000 : 3000; timerId = setTimeout(dismiss, durationMs);`. Although PR 5B added a dismiss button (`×`) on error toasts, there is no `mouseenter`/`focusin` timer pause and no option to keep critical errors visible until dismissed.
- Impact: Users reading longer API/validation/AI-disabled error messages (or tabbing to the dismiss button with a keyboard/screen reader) can have the alert disappear before they finish reading or interacting with it.
- Confidence: High
- Recommended fix: Pause the dismissal timer on `pointerenter`/`focusin` (and resume on leave), or omit auto-dismiss entirely for `type === 'error'` toasts now that a close button exists.
- Effort: S (≤½ day)

### UX-12 Undo stack polluted when Grid Designer combine/swap fails validation
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - `d:\inventory\app\static\js\grid-designer.js:1240`: `combineSelectedDesignerCells()` calls `pushDesignerHistory()` **before** validating overlap at lines `1267-1278` (returns early after showing error toast, leaving a no-op duplicate snapshot on `undoStack`).
  - `d:\inventory\app\static\js\grid-designer.js:1694`: `handleDesignerDropOnSlot()` calls `pushDesignerHistory()` **before** the neighbor overlap check, causing the same duplicate undo entry on rejected swaps.
- Impact: Users clicking Undo after a rejected merge or swap see nothing happen on the first press, making Undo appear broken.
- Confidence: High
- Recommended fix: Move `pushDesignerHistory()` below all validation checks right before mutating `designer.slots` in both functions.
- Effort: S (≤½ day)

### UX-13 Icon-only Grid Designer scan button uses `title` only, no `aria-label` (WCAG 4.1.2)
- Severity: Low
- Status: CONFIRMED
- Evidence: `d:\inventory\app\static\js\grid-designer.js:561` renders an icon-only `<button type="button" class="btn btn-secondary btn-xs" title="Scan photo with AI" data-action="cancelGridCellInlineEditAndScan">` with no `aria-label`.
- Impact: Inconsistent accessible naming across assistive technologies and voice-control tools.
- Confidence: High
- Recommended fix: Add `aria-label="Scan photo with AI"` on the button.
- Effort: S (≤½ day)

### UX-14 Clipboard copy fallback uses native `window.prompt()`
- Severity: Low
- Status: CONFIRMED
- Evidence: `d:\inventory\app\static\js\rapid-entry-modal.js:549`: `window.prompt('Copy this prompt:', promptText);` when `navigator.clipboard.writeText()` rejects (common on plain HTTP LAN origins).
- Impact: On LAN HTTP sessions, users get a cramped single-line browser prompt dialog that truncates the multi-line AI prompt visually and breaks app modal styling/a11y.
- Confidence: High
- Recommended fix: Select the existing `#rapid-llm-prompt-preview` `<textarea>` and show an inline toast (`Press Ctrl+C to copy the selected prompt`) instead of `window.prompt()`.
- Effort: S (≤½ day)

---

## Could not check
All **live browser / runtime** checks could not be executed because the `chrome_devtools` MCP server timed out after 1m0s waiting for Chrome remote debugging approval (`list_pages`):
1. **End-to-end interactive walkthroughs J1–J12** at desktop `1366×768` and mobile emulation `390×844` on `http://127.0.0.1:8776` (seeded 1x) and `http://127.0.0.1:8786` (empty states).
2. **Error states at runtime**: invalid item inputs, AI scan failure message with Ollama disabled, missing/expired token rendering on `/capture.html`, `/setup.html`, `/label-capture.html`.
3. **Reflow at 320px width** (SC 1.4.10): actual `scrollWidth` vs `clientWidth`, header/nav clipping, and `200%` zoom layout.
4. **Focus not obscured (SC 2.4.11)** and **runtime focus-visible** ring contrast under sticky headers and mobile bottom navigation bar.
5. **Computed runtime contrast** on live DOM states (including gradients, backdrop blur overlays, disabled states, placeholders, and hover/focus states).
6. **Live Tab order, dialog focus trap wrap, Escape restore, and target-size spacing exception** (whether adjacent `<24px` controls have ≥24px center-to-center spacing).
7. **Console errors / failed network requests** across views, and iOS Safari / physical touch-device behavior (Chromium only in scope per Phase 1 A11).
8. **PIN login / logout runtime flow (J12)** (auth was disabled on both isolated instances pending walkthrough).

---

## Redesign signal
**No architectural redesign is needed.** All 14 findings are targeted, incremental fixes within the existing zero-build ES-module + CSS architecture. The uncommitted PR 5B accessibility work already demonstrates the right direction (accessible `.card-title-btn` pattern, `app.css`/`unit-setup.css` WCAG AA tokens, `aria-live` regions, `a11y.js` dialog focus trap, `.sr-only` file inputs). The main systemic gaps are:
1. Missing non-drag equivalents in two spatial widgets (Grid Designer and Document Studio — SC 2.5.7).
2. Static test coverage skipping `capture.html`/`label-capture.html` and JS-rendered form controls.
3. Missing UI affordances for session sign-out/revocation and backup restore guidance.

All can be resolved cleanly in small, independent PRs without rewriting views or switching frameworks.


---

## Runtime browser walkthrough (retry)

- **Status:** **BLOCKED** (not run).
- **Method:** Orchestrator started isolated servers on `http://127.0.0.1:8776` (`app_1x` seeded with 30 photos) and `http://127.0.0.1:8786` (`app_empty`) and invoked a fresh browser subagent (`WIMS UX Walkthrough Retry`, conv `8fcf58e3-75a3-4561-860f-837792508b93`).
- **Reason:** `mcp_chrome_devtools_list_pages` on `chrome_devtools` timed out after `1m0s` (`context deadline exceeded`), waiting for Chrome remote-debugging approval (`chrome://inspect/#remote-debugging` → click "Allow" on the "Allow remote debugging?" dialog). No URLs were visited and no data was created. Per troubleshooting guidance, it was not retried a third time.
- **Impact on findings:** Every finding in this file remains **static code/CSS analysis only** (none were upgraded via runtime walkthrough). Runtime J1–J12 journeys, 320px reflow, 200% zoom, WCAG 2.4.11 focus-not-obscured, computed runtime contrast, real focus trap/restore behavior, and console errors remain under **Could not check**. Both UX servers (`8776`, `8786`) were stopped immediately afterwards.
