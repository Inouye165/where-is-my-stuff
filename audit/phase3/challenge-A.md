# Phase 3 Challenge — Challenger A (DI + SAF + REL)

Audit target: `d:\inventory` (commit `942481f` + uncommitted frontend/test changes). Date: 2026-12-27.
Read-only challenge against Phase 2 reports `01-data-integrity.md` (`DI-01`–`DI-09`), `03-safety.md` (`SAF-01`–`SAF-10`), and `05-reliability-ops.md` (`REL-01`).

> **Scope note:** The assignment header mentioned "19 findings total" while enumerating **20** distinct IDs (`DI-01`–`DI-09` = 9, `SAF-01`–`SAF-10` = 10, `REL-01` = 1). All **20** findings were challenged below.

## Verdict Counts
- **UPHELD**: 14 (`DI-01`, `DI-02`, `DI-03`, `DI-04`, `DI-05`, `DI-09`, `SAF-02`, `SAF-03`, `SAF-04`, `SAF-05`, `SAF-06`, `SAF-08`, `SAF-10`, `REL-01`)
- **DOWNGRADED**: 6 (`DI-06`, `DI-07`, `DI-08`, `SAF-01`, `SAF-07`, `SAF-09`)
- **REJECTED**: 0
- **UNVERIFIABLE**: 0

No `CONFIRMED` labels were found to be unsubstantiated, though several reports missed partial mitigations (or overstated severity for this single-process, single-household, no-cloud-keys deployment), and `SAF-05` contained one minor factual inaccuracy regarding scrim-click blocking during active unit-setup scans. Conversely, `DI-01` is **more severe in practice** than Phase 2 stated because live UI buttons send `container_photo: null` / `context_photo: null`.

## Summary Table
| ID | Original Sev | Original Status | Verdict | Final Sev | Reproduced? | Summary Reason |
|---|---|---|---|---|---|---|
| DI-01 | High | CONFIRMED | UPHELD | High | Yes (port 8791) | Confirmed 4→0 gallery wipe + disk deletion; **worse than reported** because `unit-view.js:424` and `drawer-view.js:416-417` send `null` from live UI. |
| DI-02 | High | CONFIRMED | UPHELD | High | Yes (port 8791 + uvicorn probe) | Confirmed `dep_commit_start → client_got_204 → dep_commit_end` and `att_exists_at_0ms=true` → `false` at 150ms on `fastapi 0.162.2` / `starlette 1.10.0`. |
| DI-03 | High | CONFIRMED | UPHELD | High | Yes (port 8791) | Zero restore tooling/docs and same-disk backups confirmed. Nuance missed: UI button (`app.js:933`) and auto-backup *do* pass/use `include_uploads=true`. Duplicate of `REL-01`. |
| DI-04 | Medium | CONFIRMED | UPHELD | Medium | Yes (port 8791) | 8 concurrent `PATCH /items/{id}` returned `200`, lost 6 of 8 increments (`actual_qty=12` vs `18`). No version/ETag/`If-Match` check. |
| DI-05 | Medium | CONFIRMED | UPHELD | Medium | Yes (port 8791) | 2 concurrent `POST /items/bulk` created 4 items. Partial UI mitigation missed (`rapid-entry-modal.js:1694`, `unit-setup-wizard.js:499`), but `compartment-actions.js:244,251` has no lock. |
| DI-06 | Medium | CONFIRMED | DOWNGRADED | Low | Yes (in-proc) | Reproduced caller-session commit leak (`CHAL-Uncommitted` persisted after rollback). Downgraded: no current route composes two committing services, and `analyze-photo` keeping photos on AI failure is arguably desirable UX. |
| DI-07 | Medium | CONFIRMED | DOWNGRADED | Low | Yes (2-proc) | Reproduced overlapping slots across 2 processes (`(1,1,2x2)` + `(2,2,1x1)`). Downgraded: current deployment is single-process on Windows (Phase 1 A5); single-process locks serialize properly. |
| DI-08 | Medium | CONFIRMED | DOWNGRADED | Low | Yes (in-proc v6→v13) | Reproduced silent skip (`uq_locations_parent_grid_pos` absent at v13, no warning). Downgraded: requires pre-v7 duplicate coords and single-process lock prevents new runtime dupes. |
| DI-09 | Medium | CONFIRMED | UPHELD | Medium | Yes (port 8791) | Confirmed `save_grid_layout` deletes `UnplacedShelf` (`404`) while preserving `UnplacedBox` (`200`), and `convert-to-box` (`keep_item_inside=false`) wipes audit logs (`0` left). |
| SAF-01 | Critical | CONFIRMED | DOWNGRADED | High | Static only (never executed) | Script wipes DB + originals/thumbnails with no prompt, but both `clean_and_rebuild_db.py` and `import_electronics.py` are git-ignored (`.gitignore:10-11`), unreachable via UI/API/network, requiring deliberate CLI invocation. |
| SAF-02 | High | CONFIRMED | UPHELD | High | Yes (port 8791) | Container delete hard-deleted drawer, nested box, and nested-box photo on disk while `unit-view.js:509` only asks `Delete "${unit.name}" and its drawers?`. No undo/trash. |
| SAF-03 | High | CONFIRMED | UPHELD | High | Code verified | `applyGridPreset` remaps DB IDs sequentially, overwrites names on `dresser_3_2`, and drops excess drawers; `saveGridDesigner` saves deletions with no confirmation; `location_service.py:865-912` deletes removed drawers + photos. |
| SAF-04 | High | CONFIRMED | UPHELD | High | Code verified | `"Scan & Save All"` is `btn-primary` and calls `scanAllDrawers({ autoSave: true })` (`unit-setup-wizard.js:472-478,1019-1024,1239`), skipping review. |
| SAF-05 | Medium | CONFIRMED | UPHELD | Medium | Code verified | Only 5 of 27 `.modal-scrim`s in `index.html` are tracked in `unsaved-guard.js:7`. **Correction:** `unit-setup-modal` *does* block scrim close while scanning (`dataset.scanning='true'`, `dom.js:209`), though review edits are lost on scrim close when idle and the `X` button aborts scans. |
| SAF-06 | Medium | CONFIRMED | UPHELD | Medium | Yes (in-proc) | `_parse_detected_items` returned 600 items with `estimated_qty=9999999`; `crop_many_and_save` created **600/600** crops (`600` orig + `600` thumb files in 54s). `DetectedItem` has no upper bounds. |
| SAF-07 | Medium | CONFIRMED | DOWNGRADED | Low | Yes (in-proc mock `ENOSPC`) | Reproduced `create_hot_backup` leaking `.tmp` and `process_and_save` returning HTTP `400`. Downgraded: UI button and auto-backup use `create_full_backup_archive`, which *does* clean up `zip_tmp_path` (`backup.py:177-182`). |
| SAF-08 | Medium | CONFIRMED | UPHELD | Medium | Yes (port 8791) | `convert-to-box` with `{}` deleted source item (`404`) and lost category/qty/part number/audits (`description=null`); `box-actions.js:62` initializes `keepEl.checked = false`. |
| SAF-09 | Medium | CONFIRMED | DOWNGRADED | Low | Code verified | All 3 UI selectors lack off-host upload disclosure. Downgraded: production has **no cloud API keys configured** (Phase 1 A6; local Ollama only), so risk is latent until keys are added. |
| SAF-10 | Medium | CONFIRMED | UPHELD | Medium | Code verified | `saveDrawerItems()` (`unit-setup-wizard.js:512-526`) calls `DELETE /locations/{id}` or `DELETE /items/{id}` with no `confirmAction` when a saved row is unchecked, converted, or blanked. |
| REL-01 | High | CONFIRMED | UPHELD | High | Yes (port 8791) | Zero restore tooling/docs and same-disk `BACKUP_DIR`. Nuance missed: UI button (`app.js:933`) passes `?include_uploads=true`, so UI backups *do* reset `_latest_full_backup_mtime`. Duplicate of `DI-03`. |

---

## Detailed Challenges

All live reproductions ran against an isolated WIMS instance on `127.0.0.1:8791` (`run_isolated.py`, scratch dir `SCRATCH\p3\A\app`). Real `d:\inventory\data\**`, `logs\`, ports `8000`/`443`/`8443`, `*.ts.net`, and Ollama (`11434`) were never touched. Server was stopped and port `8791` verified closed (`NO_LISTENER_8791`).

### DI-01 — UPHELD (High)
- **Code & mitigations checked:** `app/services/location_service.py:433-448` unconditionally deletes every `LocationPhoto` matching `(location_id, photo_type)` whenever `container_photo` or `context_photo` is set to `None`, queuing all `row.photo_path` entries for physical deletion. No schema guard blocks `null` on those fields (`app/schemas/location.py:67-95` only rejects explicit `null` for `name` and `location_type`).
- **Additional severity evidence missed in Phase 2:** Two real frontend callers invoke this path:
  - `app/static/js/unit-view.js:424` (`unitViewerRemovePhoto`) sends `{ container_photo: null, context_photo: null }` when the user clicks to remove a container's cover photo.
  - `app/static/js/drawer-view.js:416-417` (`overallViewerRemovePhoto`) sends `container_photo: null` / `context_photo: null` when `!current.id`.
- **Repro output (port 8791):**
  ```json
  "DI-01": { "before_count": 4, "after_count": 0, "disk_exists_after": [false, false, false, false] }
  ```
- **Assessment:** Upheld at `High` — actually more urgent than Phase 2 characterized because a standard UI button triggers multi-photo data loss.

### DI-02 — UPHELD (High)
- **Code & mitigations checked:** `app/core/database.py:39-48` commits inside `get_db()`'s post-`yield` block. Installed versions: `fastapi 0.162.2`, `starlette 1.10.0`, `uvicorn 0.54.0`, `sqlalchemy 2.1.8`. No route-level explicit commit wrapper exists for most item/photo/attachment endpoints.
- **Repro output:**
  - Ephemeral-port uvicorn timing probe (`port 43076`):
    `EVENTS: ['dep_enter', 'route_return', 'dep_commit_start', 'client_got_204', 'dep_commit_end', 'dep_close']`
  - Live WIMS repro (port 8791):
    `"DI-02": { "delete_status": 204, "att_exists_at_0ms": true, "att_exists_at_150ms": false }`
- **Assessment:** Upheld at `High`. Although local SQLite WAL commits usually finish within milliseconds right after sending, sending `200`/`201`/`204` before commit durability violates basic transactional contract across nearly every mutating endpoint, can falsely acknowledge a failed commit (e.g., `busy_timeout`/disk-full), and is masked by `TestClient`.

### DI-03 — UPHELD (High)
- **Code & mitigations checked:** Repo-wide search of `README.md`, `ARCHITECTURE.md`, `app/**/*.py`, and `app/static/js/*.js` found zero restore scripts, endpoints, or documented restore steps. `app/core/config.py:55` puts `BACKUP_DIR` under `DATA_DIR_DEFAULT / "backups"` (same disk as DB/uploads).
- **Mitigation missed in Phase 2:** While raw `POST /api/v1/system/backup` defaults to `include_uploads=False` (`app/api/system.py:76`, confirmed below returning `.db`), the UI button `triggerBackupNow()` (`app/static/js/app.js:933`) explicitly passes `?include_uploads=true`, and the 24h auto-backup calls `create_full_backup_archive_unlocked()`. Normal users are **not** silently getting DB-only backups.
- **Repro output (port 8791):**
  `"REL-01_DI-03": { "default_backup_status": 201, "default_backup_filename": "inventory_backup_20261227T182132Z_0e8067.db" }`
- **Assessment:** Upheld at `High` solely on the strength of missing restore tooling/runbook + same-disk backups. Recommend merging with `REL-01` in Phase 4.

### DI-04 — UPHELD (Medium)
- **Code & mitigations checked:** `app/api/items.py:135-140` and `app/services/inventory_service.py:610-635` have no `version`/`updated_at`/ETag/`If-Match` check and no lock.
- **Repro output (port 8791):**
  ```json
  "DI-04": { "statuses": [200, 200, 200, 200, 200, 200, 200, 200], "expected_qty": 18, "actual_qty": 12, "lost_updates": 6 }
  ```
- **Assessment:** Upheld at `Medium` — fits single-household desktop+phone concurrent editing risk.

### DI-05 — UPHELD (Medium)
- **Code & mitigations checked:** `app/api/items.py:39-42` and `app/services/inventory_service.py:290-465` have no `Idempotency-Key` or deduplication.
- **Partial mitigations missed in Phase 2:**
  - `app/static/js/rapid-entry-modal.js:1694` wraps bulk submission in `withSubmitLock('rapid-submit-btn', ...)`.
  - `app/static/js/unit-setup-wizard.js:499` guards `if (!d || d.saving) return true;`.
  - However, `app/static/js/compartment-actions.js:244,251` (`quickAddItemsToCompartment`) has **no** submit lock, and retries/multi-tab submits bypass client locks.
- **Repro output (port 8791):**
  `"DI-05": { "responses": [[201, 2], [201, 2]], "db_item_count": 4 }`
- **Assessment:** Upheld at `Medium`.

### DI-06 — DOWNGRADED (Medium → Low)
- **Code & mitigations checked:** Confirmed `db.commit()` calls in `auth_session_service.py:232`, `label_scan_service.py:1456`, `location_service.py:282,374,380,496,640,733,946,1221`, and `unit_setup_service.py:456`.
- **Repro output (in-proc):**
  `"DI-06": { "uncommitted_item_persisted_after_rollback": ["CHAL-Uncommitted"] }`
- **Why downgraded:** No current production route composes two committing service methods inside one DB transaction (only `app/api/locations.py` calls the committing `location_service` methods directly). The only user-visible partial commit (`analyze-photo` keeping the snapped photo if Ollama falls back) is arguably intentional UX so users don't lose their photo. It remains a valid latent composability hazard (`Low`), while `DI-02` already covers the active commit-timing defect.

### DI-07 — DOWNGRADED (Medium → Low)
- **Code & mitigations checked:** `_GRID_SLOT_LOCK`, `_REPARENT_LOCK`, `_UNIT_CREATE_LOCK`, `_REGISTER_LOCK` are process-local `threading` locks; `uq_locations_parent_grid_pos` only indexes `(parent_id, grid_row, grid_col)` (anchor cell, not span).
- **Repro output (2 subprocesses):**
  ```json
  "DI-07": {
    "p1": "OK created=True id=3 pos=(1,1,2x2)",
    "p2": "OK created=True id=2 pos=(2,2,1x1)",
    "db_slots": [[2, "ProcB", 2, 2, 1, 1], [3, "ProcA", 1, 1, 2, 2]]
  }
  ```
- **Why downgraded:** Deployment (Phase 1 A5) is explicitly a **single Python process** on a single Windows host. Phase 2 itself confirmed single-process concurrency is serialized cleanly by the locks. Rating a multi-process-only race `Medium` overstates risk for this deployment.

### DI-08 — DOWNGRADED (Medium → Low)
- **Code & mitigations checked:** `app/db/migrations.py:119-137` silently skips creating `uq_locations_parent_grid_pos` if legacy duplicate rows exist, logs no warning, and still marks v7 applied.
- **Repro output (in-proc v6→v13 upgrade with duplicate `(1, 1)` slots):**
  `"DI-08": { "schema_version": 13, "uq_index_after_upgrade": null }`
- **Why downgraded:** Only triggers on a pre-v7 DB that already had duplicate coordinates, and single-process `_GRID_SLOT_LOCK` prevents new duplicate creation at runtime. Still worth adding a startup warning log (`Low`), and worth checking once whether production has the index.

### DI-09 — UPHELD (Medium)
- **Code & mitigations checked:**
  - `app/services/location_service.py:865-874` only exempts `ch.location_type in ("box", "kit") and cid in originally_unplaced_ids`; unplaced `shelf` (and `drawer`/`bin`/`compartment`/`cubby`/`other`) children are deleted if omitted from a grid save.
  - `app/models/audit.py:16-21`: `audit_logs.item_id` is `ON DELETE CASCADE` and `audit_logs.location_id` is `ON DELETE SET NULL`.
  - `app/services/inventory_service.py:943-965`: `convert-to-box` with `keep_item_inside=False` deletes the source item (cascading all its audit rows).
- **Repro output (port 8791):**
  ```json
  "DI-09": {
    "unplaced_shelf_status": 404,
    "unplaced_box_status": 200,
    "item_on_shelf_new_loc": 3,
    "conv_box_id": 7,
    "audits_left_after_convert": 0
  }
  ```
- **Assessment:** Upheld at `Medium`.

### SAF-01 — DOWNGRADED (Critical → High)
- **Code & mitigations checked:** `clean_and_rebuild_db.py:16-26` (read-only, never executed) unconditionally unlinks every file in `settings.ORIGINALS_DIR` and `settings.THUMBNAILS_DIR`, runs `Base.metadata.drop_all(bind=engine)`, recreates tables, and imports `RAW_DATA` from `import_electronics.py` (verified present at repo root). No confirmation prompt, no `APP_ENV` guard, no backup.
- **Mitigation check:** `git check-ignore -v` confirmed `.gitignore:10:import_electronics.py` and `.gitignore:11:clean_and_rebuild_db.py`. Neither is referenced by `run.py`, `inventory.ps1`, or `app/`.
- **Why downgraded:** Impact is total DB + photo loss, but likelihood is restricted to someone manually invoking a git-ignored developer script from the repo root (not reachable via UI, API, or network). `High` better reflects real household risk than `Critical`.

### SAF-02 — UPHELD (High)
- **Code & mitigations checked:**
  - `app/static/js/unit-view.js:509`: `Delete "${unit.name}" and its drawers?` (omits nested boxes, photos, and item unassignment; contrasts with accurate room-delete prompt at `unit-view.js:529`).
  - `app/static/js/drawer-view.js:1125` and `app/static/js/item-detail-view.js:1878`: no item/photo/attachment counts.
  - No soft-delete/trash exists; photo/attachment unlinks happen on `after_commit`.
- **Repro output (port 8791):**
  ```json
  "SAF-02": {
    "container_delete_status": 204,
    "drawer_status": 404,
    "nested_box_status": 404,
    "nested_box_photo_exists": false,
    "item_location_after": null
  }
  ```
- **Assessment:** Upheld at `High`.

### SAF-03 — UPHELD (High)
- **Code & mitigations checked:**
  - `app/static/js/grid-designer.js:1054-1155` (`applyGridPreset`) shifts existing DB IDs sequentially via `existingQueue.shift()`, overwrites custom names on `dresser_3_2`, and drops excess existing drawers without confirmation.
  - `app/static/js/grid-designer.js:1388-1395` (`removeSelectedDesignerSlot`) and `:1755-1792` (`saveGridDesigner`) apply removals with no pre-save confirmation listing affected drawers/items/photos. (`withSubmitLock` only blocks double-click; pre-save undo does not protect after Save.)
  - `app/services/location_service.py:865-912` deletes removed drawers and schedules photo cleanup.
- **Assessment:** Upheld at `High`.

### SAF-04 — UPHELD (High)
- **Code & mitigations checked:**
  - `app/static/js/unit-setup-wizard.js:1019-1024`: `#usw-scan-autoinsert-btn` (`Scan & Save All`) uses `btn-primary`; `#usw-scan-all-btn` (`Scan All (Review Only)`) uses `btn-secondary`.
  - `app/static/js/unit-setup-wizard.js:1239` calls `scanAllDrawers({ autoSave: true })`, and `:472-478` immediately calls `saveDrawerItems(idx)` before the user inspects results.
- **Assessment:** Upheld at `High`.

### SAF-05 — UPHELD (Medium)
- **Code & mitigations checked:**
  - `app/static/js/unsaved-guard.js:7` tracks exactly 5 modals (`add-item-modal`, `add-storage-modal`, `drawer-rapid-entry-modal`, `item-bundle-modal`, `attachment-viewer-modal`).
  - `app/static/index.html` contains **27** `class="modal-scrim` elements.
  - `document-studio-modal` (`index.html:1558`, `document-studio.js:1831-1840`) calls `cleanupStudioResources()` + `closeModal(..., true)` on scrim click.
  - `photo-editor-modal` (`index.html:1221`, `photo-editor.js:617-633`) revokes object URL and removes `.open` on scrim click.
  - `label-scan-modal` (`index.html:1379`, `label-scan.js:85-103`) is untracked (`dataset.dirty` never set).
- **Factual correction to Phase 2:** Phase 2 stated `unit-setup-modal` *"aborts active scans and closes immediately on scrim click"*. In fact, `unit-setup-wizard.js:460` and `:1270` set `modal.dataset.scanning = 'true'`, and `dom.js:209` **blocks scrim-click closing while `dataset.scanning === 'true'`**. However, when *not* scanning, scrim click discards unsaved review edits immediately, and clicking the `X` button (`closeUnitSetupWizard()` → `closeModal('unit-setup-modal', true)`) *does* abort active scans without prompting.
- **Assessment:** Upheld at `Medium` with the active-scan scrim correction noted.

### SAF-06 — UPHELD (Medium)
- **Code & mitigations checked:**
  - `app/services/vision_service.py:227-261` (`_parse_detected_items`) has no cap on list length and clamps `estimated_qty` only at `>= 1`.
  - `app/schemas/item.py:219-226` (`DetectedItem`) has no `le=` constraint on `estimated_qty` (unlike `ItemBase.quantity` `le=1_000_000` at `item.py:14`).
  - `app/services/photo_service.py:470` (`crop_many_and_save`) imposes no upper cap on the number of crops written per call.
- **Repro output (in-proc):**
  - `_parse_detected_items` on 600 items with `estimated_qty: 9999999`: `parsed_count: 600`, `first_qty: 9999999`.
  - `crop_many_and_save` on `[[0, 0, 1000, 1000]] * 600`: `SAF-06 crops: 600 of 600`, `SAF-06 orig files: 600`, `SAF-06 thumb files: 600` (1,200 files written in ~54s).
- **Assessment:** Upheld at `Medium`.

### SAF-07 — DOWNGRADED (Medium → Low)
- **Code & mitigations checked:**
  - `app/db/backup.py:92-102`: `create_hot_backup` does not wrap `os.replace(temp_path, final_path)` in error cleanup.
  - `app/services/photo_service.py:225-234`: `process_and_save` catches generic `Exception`, cleans temp files, and raises `BadRequestError("Failed to process image file.")` (`400`) even for `ENOSPC`.
- **Repro output (in-proc mocked `os.replace` raising `OSError(ENOSPC)`):**
  - `create_hot_backup`: raised `[Errno 28] No space left on device`, left `.inventory_backup_20261227T182143Z_86e573.db.tmp`.
  - `process_and_save`: `BadRequestError Failed to process image file. status= 400`, leftovers `0 0`.
- **Mitigation missed in Phase 2 / why downgraded:** `create_full_backup_archive` (`backup.py:177-182`) **does** properly unlink `zip_tmp_path` on exception, and both the UI manual backup button (`app.js:933`) and the 24h auto-backup call `create_full_backup_archive`. Only raw API callers omitting `include_uploads=true` hit `create_hot_backup`. Combined with rare `ENOSPC` likelihood, `Low` fits better.

### SAF-08 — UPHELD (Medium)
- **Code & mitigations checked:** `app/static/js/box-actions.js:62` explicitly sets `keepEl.checked = false` on open. `app/static/index.html:1446-1448` says `"Also keep this item inside the new box (uncheck if this was just the box itself)"` — misleading when unchecked by default, with no warning about dropped metadata or audit history. `app/schemas/item.py:90` also defaults `keep_item_inside: bool = False`.
- **Repro output (port 8791):**
  ```json
  "SAF-08": { "status": 201, "source_item_after_status": 404, "new_box_has_description": null }
  ```
- **Assessment:** Upheld at `Medium`.

### SAF-09 — DOWNGRADED (Medium → Low)
- **Code & mitigations checked:** Verified all 3 cloud-provider UI menus omit off-host upload disclosure:
  - `app/static/index.html:732-733` (`Paid: Google Gemini` / `Paid: OpenAI Vision`)
  - `app/static/js/unit-setup-wizard.js:1030-1034` (`AI: Google Gemini ✓` / `AI: OpenAI ✓`)
  - `app/static/index.html:1912-1913` (`Google Gemini` / `OpenAI`)
- **Why downgraded:** Production has **no cloud AI keys configured** (`GEMINI_API_KEY` and `OPENAI_API_KEY` unset; local Ollama only — Phase 1 A6). Photos cannot currently leave the host via this UI until the owner manually adds a paid API key. Worth fixing before enabling cloud AI, but `Low` in the current deployment.

### SAF-10 — UPHELD (Medium)
- **Code & mitigations checked:** `app/static/js/unit-setup-wizard.js:512-526` (`saveDrawerItems`) filters previously saved rows that are unchecked, switched via `saveAsBox`, or cleared to blank name and immediately calls `apiDelete('/api/v1/locations/' + it.savedBoxId)` or `apiDelete('/api/v1/items/' + it.savedItemId)` with no `confirmAction`.
- **Assessment:** Upheld at `Medium`.

### REL-01 — UPHELD (High)
- **Code & mitigations checked:** Same core evidence as `DI-03`: zero restore script/endpoint/docs anywhere in repo, `app/core/config.py:55` places `BACKUP_DIR` on the same disk as live data, and `app/db/backup.py:249-251` (`_latest_full_backup_mtime`) only checks `inventory_full_backup_*.zip`.
- **Mitigation missed in Phase 2:** The UI manual backup button (`app/static/js/app.js:933`) passes `?include_uploads=true`, so UI-triggered backups *do* create `.zip` archives and *do* reset the scheduled backup timer (only raw API calls without `include_uploads=true` produce DB-only `.db` files that don't reset the timer).
- **Assessment:** Upheld at `High` (missing restore runbook/tooling + same-disk backups). Recommend deduplicating with `DI-03` in Phase 4.

---

## Cleanup Verification
- Isolated server on port `8791` stopped (`manage_task kill`).
- `Get-NetTCPConnection -LocalPort 8791` returned `NO_LISTENER_8791`.
- Zero edits to app code, tests, config, `.env`, `.gitignore`, requirements, `.venv`, or `d:\inventory\data\**`.
