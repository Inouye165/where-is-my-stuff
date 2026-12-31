# Implementation Roadmap: WhereIsMyStuff (WIMS)

## Phase 1: Environment & Project Foundation
- [x] Initialize Python virtual environment with standard dependencies (`FastAPI`, `uvicorn`, `SQLAlchemy`, `pydantic`, `pytest`, `pillow`, `httpx`).
- [x] Configure database engine (`SQLite` with `WAL` mode and enforced foreign key constraints).
- [x] Establish base directory layouts for uploads (`originals/` and `thumbnails/`).
- [x] Set up `conftest.py` with in-memory SQLite fixture and isolated test client.

## Phase 2: Data Models & TDD Database Layer
- [x] Write unit tests for `Location` model (self-referencing hierarchical tree, breadcrumb resolution, cycles prevention).
- [x] Implement `Location` model with support for:
  - Level/type (`facility`, `room`, `rack_shelf`, `bin_container`).
  - Context photo path (where the bin sits).
  - Container photo path (what the bin looks like).
- [x] Write unit tests for `Item` model (attributes, quantity, category, tags, serial number).
- [x] Implement `Item` model with `location_id`, `last_seen_at`, and optional item photo.
- [x] Write unit tests for `AuditLog` model (tracking moves, audits, and timestamp history).
- [x] Implement `AuditLog` with foreign keys to item and location.

## Phase 3: REST API Service Layer (Modular & Headless Ready)
- [x] **Locations API** (`/api/v1/locations`):
  - [x] `POST /api/v1/locations` (Create room/shed/bin/shelf with parent reference).
  - [x] `GET /api/v1/locations` (Fetch tree or flat list with breadcrumbs).
  - [x] `GET /api/v1/locations/{id}` (Fetch location detail with child bins and items).
  - [x] `PATCH /api/v1/locations/{id}` (Update location metadata or parent).
  - [x] `DELETE /api/v1/locations/{id}` (Safe cascade / validation).
- [x] **Items API** (`/api/v1/items`):
  - [x] `POST /api/v1/items` (Create item inside a container or room).
  - [x] `GET /api/v1/items/{id}` (Fetch item details, exact location path, photos, and last-seen history).
  - [x] `PATCH /api/v1/items/{id}` (Update item fields or move to a new container).
  - [x] `POST /api/v1/items/{id}/verify` (Single-click "I verified it is here right now" audit touch).
  - [x] `DELETE /api/v1/items/{id}`.
- [x] **Search API** (`/api/v1/search`):
  - [x] `GET /api/v1/search?q={query}` (Instant search across items, tags, categories, containers, and notes).
- [x] **Photo Upload API** (`/api/v1/photos`):
  - [x] `POST /api/v1/photos/upload` (Supports container photo, location context photo, item photo).
  - [x] Automated thumbnail generation and EXIF auto-rotation.
  - [x] Serve photos securely via static mount `/uploads/...`.

## Phase 4: LAN-Accessible Web User Interface
- [x] Build responsive single-page web interface (mobile & desktop optimized).
- [x] Quick Search bar with instant typeahead results (e.g. typing "cap", "saw", "vacuum", "dog").
- [x] Visual Item Card showing:
  - Item name, category, quantity, last seen relative time badge.
  - Location breadcrumb (e.g., `Shed > Back Wall > Gray Bin #2`).
  - Dual-photo visual preview: Container exterior + Location shelf context.
  - One-tap "Mark Verified" button.
- [x] Location Explorer view (browse Facility -> Room -> Bin -> Items).
- [x] Quick Item / Container creation modal with direct camera photo upload.
- [x] LAN network runner (`python run.py`) binding to `0.0.0.0:8000` with local IP discovery printed to console.

## Phase 5: Test Suite, Regression & Verification
- [x] 100% pass on unit and integration test suites.
- [x] Regression test suite for:
  - Deeply nested location breadcrumb resolution.
  - Circular hierarchy prevention.
  - Last seen timestamp accuracy upon move vs audit.
  - Multi-term search queries with partial matching.
  - Non-ASCII and special character handling in names and tags.
  - Image upload error cases (corrupt files, unsupported formats).
- [x] Seed script with realistic examples (capacitor, reciprocating saw, portable vacuum, dog medication across house, shed, and public storage).
- [x] Verification on local network loopback.

## Phase 6: Spatial Refactor, Workbench Checkout & Physical-Digital Bridge
- [x] **Pillar 1: Desktop Workspace & Photo Dead Space**:
  - [x] Expanded workspace to `max-width: 1560px` with fluid 4-column storage unit grid (fits 6 containers above the fold).
  - [x] Collapsed empty photo placeholder boxes: sleek compact header with subtle inline `📷 Snap Cover` button on hover/corner.
  - [x] Removed duplicate `+ Add Storage Unit` button inside section header.
  - [x] Added 1-click Bulk Room Assignment banner and modal for organizing unassigned units.
- [x] **Pillar 2: Frictionless Ingestion (Snap & Batch Catalog)**:
  - [x] Added `POST /api/v1/items/bulk` with quick text parsing (`4x M3 Brass Standoffs`, `Needle Nose Pliers`, etc.).
  - [x] Added `POST /api/v1/locations/{id}/analyze-photo` with Gemini Vision check and zero-key fallback.
  - [x] Added `⚡ Snap & Catalog` modal for rapid drawer ingestion with side-by-side photo preview and multi-line parsing.
- [x] **Pillar 3: Workbench / In-Use Checkout State**:
  - [x] Added `status` (`stored` | `in_use`) and `status_note` to `Item` model, schemas, and SQLite migrations.
  - [x] Added 1-click `🔧 Pull to Workbench` and `↩ Return to Bin` toggle on Item Detail Panel and Drawer view.
  - [x] Added dedicated `🔧 Workbench` tab and filter badge in toolbar (`badge-workbench-count`).
  - [x] Added amber `On Workbench` badge on item cards, table rows, and drawer listings.
- [x] **Pillar 4: Physical-to-Digital Bridge (Deep Links & Printable QR)**:
  - [x] Hash-based routing (`#/unit/{id}`, `#/drawer/{id}`, `#/room/{id}`, `#/workbench`, `#/items`).
  - [x] Added `GET /api/v1/locations/{id}/qr` endpoint generating sharp scannable PNG QR codes.
  - [x] Added Printable QR label sheet modal with `@media print` styling for printing bin and shelf labels.
- [x] **Pillar 5: Mobile LAN Ergonomics**:
  - [x] Thumb-friendly fixed bottom navigation bar on mobile (`@media (max-width: 768px)`).
  - [x] Minimum 44px touch targets on buttons, drawer cards, and steppers.

## Phase 7: "Simple by Default, Powerful on Demand" UX Audit Backlog
- [x] **Scan with Camera Modal (`#drawer-rapid-entry-modal`) & Drawer Scan Clutter**:
  - [x] Refactored into 2-step progressive disclosure (Step 1: Phone Camera vs. Upload Photo + compact location pill; Step 2: 1-line expandable part rows, auto-scan, smart save-mode visibility, and collapsed Advanced options).
- [x] **1. Add / Edit Item Modal (`#add-item-modal`)**:
  - [x] Show only *Item Name*, *compact Location pill (`[Change]`)*, *Qty*, and *Photo* upfront; collapse *Unit*, *Category*, *Brand/Model*, *Search keywords*, and *Notes* behind `+ More details ▾` (auto-expanded on edit when populated).
- [x] **2. Add Space / Container / Drawer Modal (`#add-storage-modal`)**:
  - [x] Lock/hide the 3-way type switcher when launched from a specific context, replace parent dropdown with a compact `in <Location> [Change]` pill, show *Name + Photo* upfront, and move *Auto-create drawers / grid*, *Notes*, and *Second context photo* behind optional toggles.
- [x] **3. Room View & Storage Container View Action Bars (`views.js`)**:
  - [x] Consolidate stacked/duplicate action bars to 1 primary CTA + 1 secondary CTA in the header bar, moving *Design grid*, *Edit*, *Change/Crop photo*, *Print QR*, *Move*, and *Delete* into a clean `⋯` menu.
- [x] **4. Interactive Grid Designer Toolbar (`grid-designer.js`)**:
  - [x] Show only *Rows × Cols*, interactive visual grid, and *Save Grid* upfront; group layout templates (*3×3*, *Dresser*, *Organizer*), *Fill empty*, *Auto-name*, and *Default slot type* under `Templates & tools ▾`, and reveal merge/split controls contextually on cell selection.
- [x] **5. Photo Crop & Straighten Editor (`#photo-editor-modal`)**:
  - [x] Default to drag-crop handles + *Rotate 90°* + *Use Photo*; collapse *Fine tilt (−0.1°/+0.1°)*, *Width/Height scale*, and *4-Corner Perspective Straighten* under `Adjust & Perspective ▾`.
- [x] **6. Item Detail Page (`renderItemView` in `views.js`)**:
  - [x] Hide empty optional cards (*Parts List*, *Notes*, *Datasheets & Reference Files*) behind compact `+ Add parts list` / `+ Add notes` / `+ Attach file` chips, collapse *Activity History* by default, and move *QR label* + *Delete* into a `⋯` menu.
- [x] **7. Global `+ Add` Action Sheet (`#add-action-sheet`)**:
  - [x] Trim overlapping storage cards down to 3 clear choices (*Scan with Camera*, *Add Item Manually*, *New Space or Container*) with automatic context pre-selection from the active view.

## Phase 8: Production Readiness Audit & Remediation
- [x] **Security & Input Hardening:** Validated local/LAN Host headers and `/phone` QR redirects (`network.py`, `location_service.py`, `main.py`), added post-connect socket peer IP SSRF checks and streaming byte caps (`image_lookup_service.py`, `item_bundle_service.py`), added rate limits to bundle/PDF vision and bulk endpoints, bounded list/form payload sizes across Pydantic schemas, and released SQLite sessions across async Vision calls in `label_scan_service.py` with slot locking.
- [x] **Robustness & Modularity:** Fixed `AppError.detail` error reporting in `scanner_service.py`, lazy temp-dir allocation & shared Vision HTTP/error helpers in `vision_service.py`, atomic rollback & PDF page bounds in `document_workflow_service.py`, and resolved all `ruff` E/F/B/S lint findings across `app/` and `run.py`.
- [x] **Backend & Frontend Performance:** Added migration `v10` indexes for all asset/photo path columns, eager-loaded item attachments in `ItemRepository.get_by_id()`, replaced iterative SQL loops with single recursive CTEs and depth-batched bulk SQL deletes in `LocationService`, added 10s positive-only caching for `/api/v1/health` disk probes, and memoized `state.js` indexes and dropdown `DocumentFragment` updates.
- [x] **WCAG 2.2 AA Accessibility & UX:** Added `a11y.js` dialog focus trapping/restoration, static dialog ARIA semantics + skip link + lightbox close button, accessible `#app-confirm-modal` replacing all 7 `window.confirm()` calls in `modals.js`/`views.js`, ARIA roles on toasts/PIN overlay, keyboard activation on spatial cards, `:focus-visible` outlines, and `prefers-reduced-motion` support.
- [x] **Documentation & Manifest Sync:** Synced `pyproject.toml`, `.env.example`, `README.md`, and `ARCHITECTURE.md` with exact live routes, modules, migrations `v1–v10`, defaults, and test coverage (`tests/test_phase1..4_*.py`).

### Deferred Architectural Recommendations
- [x] Migrate remaining inline `onclick=` / `onchange=` attributes in `index.html`, `views.js`, and `modals.js` to delegated `data-action` handlers via `events.js` so the main SPA can drop `'unsafe-inline'` from `script-src` CSP completely.
- [x] Split large frontend feature renderers (`app/static/js/views.js` and `app/static/js/modals.js`) into focused per-view modules (`home-view.js`, `unit-view.js`, `drawer-view.js`, `item-detail-view.js`) once the inline event migration completes.

## Phase 9: Security Audit & Hardening (Tailscale + Public Foundation)

### Tier 1 — Remote Tailscale Hardening (Completed)
- [x] **F-02 — Fix Unit-Setup Auth Bypass:** Require auth on `GET /api/v1/unit-setup/sessions/active` and scope `POST /api/v1/unit-setup/sessions/{token}/connect` cookies strictly to unit-setup photo/rename endpoints.
- [x] **F-03 — Close PIN Header Brute-Force Bypass:** Enforce `RATE_LIMIT_AUTH_PER_MIN` on failed `Authorization: Bearer` and `X-WIMS-Token` attempts across all endpoints.
- [x] **F-05 — Safe Local Proxy / Tailscale Serve Handling:** Ignore `WIMS_AUTH_BYPASS_LOCALHOST` when proxy headers are present, preserve `Secure` session cookies behind loopback TLS termination (`TRUST_LOCAL_PROXY_HEADERS`), and resolve forwarded client IPs for rate limiting.
- [x] **F-01 / F-08 — Localhost Bind, NTFS ACLs & Tailscale Serve:** Configure `.env` with `HOST="127.0.0.1"`, `HTTPS_ENABLED="false"`, `PUBLIC_BASE_URL`, `WIMS_ACCESS_PIN`, and `WIMS_SESSION_SECRET`; restrict NTFS permissions on `.env` and `data/`; enable `tailscale serve --bg --https=443 http://127.0.0.1:8000` (tailnet-only HTTPS, Funnel off).

### Manual & Optional Host / Tailscale Tasks (User Action Required)
- [ ] **Windows Firewall Cleanup (Elevated PowerShell):** Disable broad `Allow 8000` and `python.exe` inbound firewall rules (`Disable-NetFirewallRule -DisplayName "Allow 8000"`; `Get-NetFirewallRule -DisplayName "python.exe" | Disable-NetFirewallRule`) and optionally scope `Tailscale-In`.
- [ ] **Tailscale Admin Console Least-Privilege `grants`:** Replace the default `* -> *:*` policy with `grants` permitting only authorized devices (`<your-phone>`, `<your-computer>`) to reach `<your-host>` on `tcp:443`, and remove any unused offline nodes if no longer needed.
- [ ] **Verify Remote Cellular Workflow:** Test `https://<your-tailscale-host>.ts.net` from your phone over cellular (Wi-Fi off) to confirm trusted TLS, PIN unlock, and camera upload.
- [ ] **Verify Home Router WAN Exposure:** Confirm router Port Forwarding, DMZ, and UPnP do not expose host ports to the public internet.
- [ ] **Optional — Strong Passphrase for `WIMS_ACCESS_PIN`:** Replace the 4-digit PIN (`<your-pin>`) with a 16+ character random passphrase stored in a password manager before sharing or wider exposure.
- [ ] **Optional — Upgrade Host Python Runtime:** Upgrade Python `3.11.5` on the host machine to the latest `3.11.x` / `3.12.x` / `3.13.x` security patch release.

### Tier 2 — Foundation Hardening (Completed)
- [x] **F-04 — CSRF / Origin & Host DNS-Rebinding Protection:** Enforce `Host` validation (`is_allowed_request_host` / `ALLOWED_HOSTS`) and `Origin` / `Sec-Fetch-Site` same-origin checks on state-changing mutations.
- [x] **F-06 — Fix SSRF Peer-IP Check & Pre-Connect IP Pinning:** Fix `verify_response_peer_is_public` (`server_addr` + fail-closed), add `PinnedPublicNetworkBackend` pre-connect DNS pinning, and restrict bundle URL fetching to ports `80`/`443`.
- [x] **F-07 — Hardware Scanner Hardening:** Add `SCANNER_ENABLED` opt-in gate, rate-limit `GET /api/v1/documents/scanners`, and sanitize PowerShell error output.
- [x] **F-09 — Docs Auth Gate, Log Redaction & Storage Hygiene:** Gate `/docs`, `/redoc`, `/openapi.json` when auth is enabled, redact `/sessions/<token>` in request logs, force `Content-Disposition: attachment` on `.svg` uploads, sanitize client error details, and enforce `MAX_TOTAL_UPLOADS_MB` quota.
- [x] **F-10 — Toolchain, Lockfile & CI:** Upgrade `pip` and `setuptools`, generate `requirements.lock`, and add `.github/workflows/ci.yml` (`pytest`, `ruff`, `pip-audit`).

### Tier 3 — Public Internet Release Foundation & Cloud Readiness
- [x] **Server-Side Revocable Sessions:** Persist `auth_sessions` (`v12` migration) with immediate server-side revocation on logout, `GET /api/v1/auth/sessions`, `DELETE /api/v1/auth/sessions/{id}`, and `POST /api/v1/auth/sessions/revoke-all`.
- [x] **Opt-In Multi-User Accounts & Admin RBAC:** Add `users` table (`v12`), salted `scrypt` password hashing, `WIMS_AUTH_MODE="accounts"`, registration controls (`ALLOW_SELF_REGISTRATION`), `GET /api/v1/auth/me`, and `admin` role enforcement on `/api/v1/system/*`.
- [x] **Host-Local AI Guard & Security Audit Logging:** Add `ALLOW_LOCAL_OLLAMA` toggle, structured JSON security audit logging (`wims.security`), and `SECURITY_PUBLIC_LAUNCH.md` runbook.
- [ ] **Future External Cloud Infrastructure (Deferred Until Public SaaS Launch):** Full per-tenant `owner_id` isolation across locations/items/uploads with signed object-storage URLs, managed PostgreSQL + Redis rate limiting/sessions, external OIDC/passkey IdP + WAF, and scheduled offsite encrypted backup restore drills.

## Phase 10: Deep Audit Remediation (2026-12-27 Audit Report)

### Completed in Code
- [x] **Test Log Isolation (`TEST-02`, `ARCH-02`, `REL-06`):** Made `LOG_DIR` env-configurable (`app/core/config.py`), propagated `wims.security` through `wims`'s rotating handler (`app/core/logging_config.py`), and set isolated `DATA_DIR`/`LOG_DIR` before imports in `tests/conftest.py` so bare `pytest` never writes to `logs/wims.log`.
- [x] **Destructive CLI Script Guard (`SAF-01`):** Added `--yes-wipe-all-data`, `WIMS_ALLOW_DESTRUCTIVE_REBUILD=1`, `--force-production`, and interactive `"DELETE ALL DATA"` confirmation to `clean_and_rebuild_db.py`.
- [x] **Auth Rate-Limit & PIN Hardening (`SEC-02`, `SEC-04`, `SEC-08`):** Unified `auth_header` and `auth` rate-limit buckets (`app/core/middleware.py`), moved `/api/v1/auth/logout` out of the `auth` bucket (`app/core/rate_limit.py`), and encoded PINs as UTF-8 bytes before `secrets.compare_digest()` so non-ASCII PINs return `401` instead of `500` (`app/core/security.py`).
- [x] **Location Photo Gallery Wipe Fix (`DI-01`):** Fixed `LocationService.update()` so clearing `container_photo` or `context_photo` to `null` deletes only the matching previous cover `LocationPhoto` row rather than wiping the entire gallery of that type.
- [x] **Commit-Before-Response Ordering (`DI-02`):** Switched all 71 `Depends(get_db)` sites across `app/api/*.py` and `app/main.py` to `Depends(get_db, scope="function")` so SQLite commits complete before HTTP responses are sent.
- [x] **Backup Default, Verified Restore CLI & Failure Visibility (`DI-03`, `REL-01`, `REL-02`, `DOC-01`, `SAF-07`, `SAF-12`):** Changed `POST /api/v1/system/backup` default to `include_uploads=true`, added `zipfile.testzip()` CRC verification, cleaned `.tmp` on `ENOSPC` in `create_hot_backup`, returned HTTP `507` on `ENOSPC` in photo uploads, tracked/exposed runtime backup failure status on `GET /api/v1/system/backups` and `#more-modal`, added `BackupService.restore_backup()` + standalone `restore_backup.py` CLI (`--verify-only`, SHA-256 + traversal + integrity checks), and documented restore steps in `README.md`, `ARCHITECTURE.md`, and `SECURITY_PUBLIC_LAUNCH.md`.
- [x] **Optimistic Concurrency & Location Safety (`DI-04`, `DI-05`, `DI-09`):** Added optional `expected_updated_at` check returning HTTP `409 Conflict` on `PATCH /api/v1/items/{id}` (wired in `item-storage-modals.js`), added in-flight double-submit lock in `compartment-actions.js`, recorded deleted location full paths in `"moved"` audit notes, and preserved unplaced `box`/`kit`/`shelf` subcontainers in `save_grid_layout()` (omitted `drawer`/`bin` slots are still removed as tested).
- [x] **AI Vision Response Bounds (`SAF-06`, `SAF-11`):** Capped `_parse_detected_items()` at 200 items, clamped `estimated_qty` to `1..1_000_000`, capped crops per analysis at 100, validated `isinstance(raw_items, list)`, and reused `_extract_provider_text(resp_data, "local")` in `_analyze_with_ollama()`.
- [x] **Graceful Shutdown & Client Timeouts (`REL-04`, `REL-07`):** Passed `timeout_graceful_shutdown=15` in `run.py` and added `AbortController` timeouts to raw `fetch()` calls in `capture-page.js`, `label-capture-page.js`, `mobile-unit-setup.js`, `app.js` PIN modal, `document-studio.js`, and `home-view.js`.
- [x] **Frontend Safety & Accessibility (`SAF-02`, `SAF-03`, `SAF-04`, `SAF-08`, `SAF-10`, `UX-01`, `UX-02`, `UX-03`, `UX-04`, `UX-06`, `UX-10`, `UX-11`, `UX-12`, `UX-13`):**
  - Swapped Unit Setup Wizard primary action to `"Scan All (Review First)"` and confirmed before auto-save (`SAF-04`) or deleting previously saved boxes/items (`SAF-10`).
  - Defaulted Convert-to-Box `keep_item_inside` to `checked` with metadata/audit-loss warning (`SAF-08`).
  - Added nested drawer/box/photo/item counts to container delete confirmation (`SAF-02`).
  - Added pre-save/preset confirmations (`SAF-03`), keyboard Move/Swap directional buttons (`UX-01`), undo-history validation ordering (`UX-12`), and AI scan button `aria-label` (`UX-13`) in Grid Designer.
  - Added **"Security & Session"** (`Sign Out`, `Sign Out All Devices`), backup error banner, and restore instructions to `#more-modal` (`UX-02`, `REL-02`).
  - Added `aria-label` attributes to previously unlabeled controls across `index.html`, `rapid-entry-modal.js`, `label-scan.js`, `mobile-unit-setup.js`, and `unit-setup-wizard.js` (`UX-03`).
  - Upgraded status pill contrast to WCAG AA and added `:focus-visible` + `prefers-reduced-motion` on `capture.html` / `label-capture.html` (`UX-04`, `UX-06`).
  - Added safe `autofocus` targets, nested-dialog opener focus restoration in `a11y.js` (`UX-10`), and hover/focus timer pause on error toasts in `dom.js` (`UX-11`).
- [x] **Packaging, Docs & Test Suite (`DOC-02`, `DOC-03`, `TEST-01`):** Updated `pyproject.toml` dependency upper bounds to match tested packages (`sqlalchemy<3.0.0`, `pillow<14.0.0`), synced `ARCHITECTURE.md` migrations `v1–v13` (now `v1–v14` in Batch 3), fixed `PORT`-sensitive assertions in `tests/test_drawer_contents_capture.py`, bumped `sw.js` cache to `wims-shell-v73` (now `wims-shell-v76` in Batch 3), and added `tests/test_audit_remediation.py` (including populated legacy pre-v4 → v13/v14 migration upgrade test).

### Completed in Code (Phase 10 — Batch 2)
- [x] **Batch 1 Independent Review & Live Browser Fixes (`B1-1`..`B1-6`, `B2-LIVE-1`..`3`):** Fixed `LocationService.update()` replaced cover-photo file leak (`old_photo_by_field`), hardened `BackupService.restore_backup()` (`PRAGMA foreign_key_check`, manifest extra-file rejection, clean `uploads/` swap for empty-upload archives, transactional `db_prev` rollback), mapped `ENOSPC` → HTTP `507` across all 5 `photo_service` writers, added `409 Conflict` edit-preserving recovery in `item-storage-modals.js`, removed duplicate GUI `opencv-python` from `requirements.lock` and aligned CI/ruff/mypy, fixed missing `confirmAction` import + 2 stray duplicated `if (autoSave)` blocks in `unit-setup-wizard.js`, and fixed delegated-event trailing `(event, el)` collisions (`closeModal` strict `force === true`, `openAddItemModal`/`openAddStorageModal`/`openItemBundleModal`/`openRapidEntryModal`/`openUnitSetupWizard`/`launchMobileUnitSetup`/`router.js` DOM-event guards, and removed `,true` from `convert-to-box-modal` & `move-box-modal` Close/Cancel buttons; `sw.js` `wims-shell-v75`).
- [x] **Remaining Safety & Reliability (`SAF-05`, `SAF-09`, `SAF-11`, `SAF-13`, `SAF-14`, `REL-05`, `REL-08`, `REL-09`, `REL-10`, `REL-11`, `SEC-05`, `DI-08`, `DI-12`, `DOC-10`, `TEST-07`):**
  - Expanded unsaved-changes guard (`registerModalDirtyCheck`, `canSave: false` hides `#unsaved-save-btn`) across `document-studio-modal`, `photo-editor-modal`, `label-scan-modal`, `unit-setup-modal`, and box/move modals (`SAF-05`).
  - Added explicit off-host upload privacy disclosures and `#*-vision-privacy-note` on cloud AI selectors (`SAF-09`).
  - Appended truncation notice to `VisionAnalysisResponse.message` when partial JSON recovery runs (`SAF-11`).
  - Removed cross-workflow redirect from `label-capture-page.js`, retained failed files with Retry buttons across `capture-page.js`, `label-capture-page.js`, and `mobile-unit-setup.js`, and stopped uploads on `404`/`410` session expiry (`SAF-13`).
  - Added accessible `#offline-banner` (`online`/`offline` events) across `index.html`, `capture.html`, `setup.html`, `label-capture.html` and bumped `sw.js` to `wims-shell-v74` (`SAF-14`).
  - Added automatic pre-migration SQLite hot backup (`pre_migration_vX_to_vY_*.db`) when upgrading existing DBs (`REL-05`).
  - Deepened `/api/v1/health` to check `LATEST_SCHEMA_VERSION` and probe all upload subdirectories (`ORIGINALS_DIR`, `THUMBNAILS_DIR`, `ATTACHMENTS_DIR`) with `5s` TTL (`REL-08`).
  - Added TCP pre-bind check before lifespan migrations and accurate loopback banner output in `run.py` (`REL-09`, `DOC-10`).
  - Added dead-PID detection and separate `stale_lock_seconds=300.0` in `_cross_process_migration_lock` (`REL-10`).
  - Surfaced photo-search `vision_error` via `ContextVar` (preserving 2-tuple mocks) + toast in `home-view.js`, and added transient `502`/`503`/`504`/`TransportError` retry in `image_lookup_service.py` (`REL-11`).
  - Added `MAX_PHOTOS_PER_SESSION=30` in `CaptureSessionService` and `4h` absolute max lifetime cap on `UnitSetupService`/`LabelScanService` (`SEC-05`).
  - Logged warnings when migration v7 skips `uq_locations_parent_grid_pos` due to legacy dupes (`DI-08`), validated unpaired `grid_row`/`grid_col` even with `parent_id=None`, and rejected foreign `slot.id` in `save_grid_layout()` (`DI-12`).
  - Closed leaked HTTP server socket in `tests/test_tier2_security_hardening.py` (`TEST-07`).
- [x] **Usability & Accessibility (`UX-05`, `UX-07`, `UX-08`, `UX-09`, `UX-14`):**
  - Enlarged `.gd-break-btn`, `.cgrid-quick-btn`, `.drawer-compact-slide-del`, `.doc-crop-handle`, and `.doc-crop-edge` hit areas to `>= 24×24px` (`>= 28–32px` on touch/coarse pointers) (`UX-05`).
  - Added keyboard/non-drag alternatives in Document Studio: Arrow/Shift+Arrow camera crop frame, Before/After `#doc-compare-split-range` slider, zoomed canvas Arrow pan, and 4-tap/Arrow quad corner controls (`UX-07`).
  - Converted Home pagination from `role="tablist"` to `<nav aria-label="Spaces pages">` with `aria-current="page"`, and added Arrow/Home/End/Escape keyboard navigation for `[role="menu"]` and `[role="tablist"]` in `a11y.js` (`UX-08`).
  - Added `<h1 class="sr-only">` landmarks on Home and Catalog views and fixed skipped `<h3>`/`<h4>` heading levels in `catalog-view.js` (`UX-09`).
  - Replaced blocking `window.prompt()` clipboard fallback with non-blocking preview select + toast in `rapid-entry-modal.js` (`UX-14`).
- [x] **CI, Lockfile, Ruff & Mypy Alignment (`DOC-02`, `TEST-04`):** Removed duplicate GUI `opencv-python` from `requirements.lock`, aligned `requirements.txt` upper bounds with `pyproject.toml`, enabled `explicit_package_bases = true` and fixed all `mypy app` errors (0 errors across 58 files), aligned `ruff` rule set (`E/F/W/B/S`), and updated `.github/workflows/ci.yml` to install from `requirements.lock` with Node 22, `mypy`, `node --check`, and `pip-audit --ignore-vuln CVE-2026-137940`.

### Remaining Host / Manual Tasks (User Action Required)
- [ ] **Tighten `logs/` NTFS ACL & Archive Old Log (`SEC-01`):** Restrict `d:\inventory\logs` NTFS permissions to match `data/` and `.env` (Administrators, SYSTEM, owner only) and archive/delete the pre-Nov-30 `logs/wims.log` containing historical dead `/sessions/<token>` entries.
- [ ] **Off-Disk Backup Copy (`DI-03` / `REL-01`):** Periodically copy `data/backups/` to an external drive, NAS, or encrypted cloud folder (and run `restore_backup.py --verify-only` quarterly).
- [ ] **Remove or Keep Guarded `clean_and_rebuild_db.py` (`SAF-01`):** Optionally delete `clean_and_rebuild_db.py` from the repo root if no longer needed (now requires explicit flags + env var + interactive confirmation).
- [ ] **Strong Passphrase for `WIMS_ACCESS_PIN` (`SEC-02`):** Replace the 4-digit PIN in `.env` with a 16+ character passphrase (also listed in Phase 9 above).

### Remaining Audit Items — Next (Live Browser Verification)
- [ ] **Live Chrome Browser Walkthrough (Unchecked in Audit):** Re-run J1–J12 desktop (`1366×768`) + mobile (`390×844`), 320px reflow, 200% zoom, WCAG 2.4.11 focus-not-obscured, computed runtime contrast, and LCP checks with Chrome remote debugging approved.

### Remaining Audit Items — Later (1–3+ Months — Performance & Architecture Batch)
- See [`audit/REMEDIATION_STATUS.md`](audit/REMEDIATION_STATUS.md) (generated from [`audit/manifest.json`](audit/manifest.json)) for the authoritative, reconciled status of all 105 audit findings.
- [ ] **10x Scale Performance (`PERF-01`, `PERF-03`, `PERF-05`, `PERF-08`–`PERF-10`):** Replace eager `loadAllData()` (69 callers) with scoped/paginated fetches using `/api/v1/items/page`; add SQLite FTS5 (and Postgres `tsvector` fallback) for search; redesign catalog pagination; review index hygiene & auth threadpool hops. (`PERF-02`, `PERF-04`, `PERF-06`, `PERF-07` addressed in Phase 10 Batch 3; SW cache bumped to `wims-shell-v76`.)
- [ ] **Modularity & Architecture (`ARCH-01`–`ARCH-11`):** Break `core/security.py` → `services` layer inversion and `auth_session_service.py` `sys.modules` lookup; unify the duplicated Gemini/OpenAI/Ollama request/parsing blocks across `vision_service.py`, `item_bundle_service.py`, and `label_scan_service.py`; untangle the 16-file JS circular import SCC; shrink `window` globals and split oversized views/`app.css`; clean up dead CSS/exports.
- [ ] **Data Integrity & Ops Follow-ups:** Batch 3 resolved `DI-06`, `DI-07`, `DI-10`, `DI-11` (migration `v14`), reviewed `DI-13`, and added opt-in `scripts/install_windows_task.ps1` (`REL-03`). Remaining host/manual work: register scheduled task if desired, tighten `logs/` NTFS ACL, off-disk backups, strong `WIMS_ACCESS_PIN`.
- [ ] **Security Hardening (`SEC-06`):** Batch 3 resolved `SEC-03`, `SEC-07`, `SEC-08`, `SEC-09`, added short-PIN startup warning for `SEC-02`, and re-verified `SEC-10` (`pillow` `13.0.0` latest on PyPI; `ImageMath` unused). Multi-user ownership/RBAC (`SEC-06`) remains deferred until public multi-tenant launch.
- [ ] **Test & Documentation Completeness (`TEST-03`, `TEST-05`–`TEST-09`, `DOC-04`–`DOC-11`, `SAF-15`):** Batch 3 added direct Node smoke execution for 8 previously unexecuted JS modules, reliability/backup/WAL tests, and updated docs; Playwright real-browser E2E, full `DeprecationWarning` cleanup (`TEST-07`), and `test_regression.py` splitting remain follow-up work.




