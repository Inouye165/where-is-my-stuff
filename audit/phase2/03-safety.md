# Safety — Phase 2

## Scope & method
Audited how a single-household WIMS user (desktop + phone over Tailscale Serve with PIN auth) can lose data, lose in-progress work, be surprised by destructive defaults, or be harmed by AI/storage/offline failure modes.

- Static inspection of destructive backend services (`inventory_service.py`, `location_service.py`, `photo_service.py`, `label_scan_service.py`, `document_workflow_service.py`, `capture_session_service.py`, `unit_setup_service.py`, `backup.py`, `system.py`, `item_repository.py`, `vision_service.py`), `clean_and_rebuild_db.py` (read only, never executed), `app/static/sw.js`, and frontend modules (`unsaved-guard.js`, `dom.js`, `drawer-view.js`, `unit-view.js`, `item-detail-view.js`, `grid-designer.js`, `label-scan.js`, `unit-setup-wizard.js`, `box-actions.js`, `rapid-entry-modal.js`, `item-bundle.js`, `vision-guard.js`, `capture-page.js`, `label-capture-page.js`, `mobile-unit-setup.js`, `document-studio.js`, `photo-editor.js`, `index.html`).
- Live runtime tests against isolated WIMS on `127.0.0.1:8773` (`run_isolated.py`, scratch `DATA_DIR`, `--allow-ollama --ollama-url http://127.0.0.1:8783`) and a tiny synthetic stub Ollama server on `127.0.0.1:8783`. Both servers were killed and verified closed after testing.
- In-process Python tests against a separate scratch temp dir for `MAX_TOTAL_UPLOADS_MB`, simulated `OSError(ENOSPC)`, backup pruning, empty-DB orphan sweep refusal, `httpx.ReadTimeout`, and Ollama connection-refused behavior.
- Production `d:\inventory\data\**`, `logs\`, ports `8000`/`443`/`8443`, `*.ts.net`, and `localhost:11434` were never touched.

### Destructive action inventory
| Action | Endpoint / UI | Confirm? | Undo? | Effect on children & files (verified) |
|---|---|---|---|---|
| Delete item | `DELETE /items/{id}` (`drawer-view.js:1221`, `item-detail-view.js:1878`) | Yes (`confirmAction`) | No | Hard delete; item photo + all attachments unlinked on `after_commit` (repro `ITEM_DELETE`: files gone) |
| Decrement item qty to 0 | `adjustDrawerItemQty` (`drawer-view.js:1192-1201`) | Yes | No | Hard deletes item via `DELETE /items/{id}` |
| Delete item attachment | `DELETE /items/{id}/attachments/{att_id}` (`item-detail-view.js:96`) | Yes | No | Hard delete; attachment file unlinked on `after_commit` |
| Delete location photo | `DELETE /locations/{id}/photos/{photo_id}` (`drawer-view.js:228`, `mobile-views.js:1678`) | Yes | No | Hard delete; file unlinked if unreferenced |
| Delete room/site | `DELETE /locations/{id}` (`unit-view.js:531`, `item-storage-modals.js:753`) | Yes (explains "Needs a home") | No | Detaches containers/boxes/kits (`parent_id=None`); moves loose items to `None` with audit log (repro `ROOM_DELETE`) |
| Delete container | `DELETE /locations/{id}` (`unit-view.js:511`) | Partial (does NOT warn about nested boxes/photos/items) | No | Hard deletes drawers AND nested boxes/kits AND all their photos on disk; moves items to `None` (repro `CONTAINER_DELETE`) |
| Delete drawer/box | `DELETE /locations/{id}` (`drawer-view.js:1125`) | Yes (no item/photo count warning) | No | Hard deletes drawer/box + photos; moves items to `None` |
| Grid save removing slots | `PUT /locations/{id}/grid` (`grid-designer.js:1765`) | No | Pre-save 50-step undo only | Deletes removed drawers + photos on disk; moves items to container with audit log; reparents nested boxes (repro `GRID_REMOVE_SLOT`) |
| Grid Designer Apply Preset | `applyGridPreset` (`grid-designer.js:1054`) | No | Pre-save undo only | Reassigns DB IDs sequentially, overwrites custom names, drops excess drawers (deleted on save) |
| Convert item to box | `POST /items/{id}/convert-to-box` (`box-actions.js:62`) | No (`keep_item_inside` defaults `false`) | No | Blocks if non-image attachment exists; otherwise deletes item row & drops category/tags/qty/PN/status/audit logs (repro `CONVERT_TO_BOX`) |
| Group items into box | `POST /items/group-into-box` (`utility-modals.js:646`) | No | Manual move back | Moves items into box with `"moved"` audit log (non-destructive) |
| Apply label scan | `POST /label-scan/sessions/{token}/apply` (`label-scan.js:832`) | No extra confirm when `overwrite_existing=true` | No | Default `overwrite_existing=false` keeps custom names; `true` overwrites them and deletes session photos (repro `LABEL_SCAN_APPLY`) |
| Unit Setup "Scan & Save All" | `scanAllDrawers({ autoSave: true })` (`unit-setup-wizard.js:1019`) | No | Manual delete | Primary button; writes AI guesses directly to DB without review |
| Unit Setup uncheck/blank saved row | `saveDrawerItems` (`unit-setup-wizard.js:515,523`) | No | No | Silently calls `DELETE /locations/{savedBoxId}` or `DELETE /items/{savedItemId}` |
| Backup retention pruning | `_prune_old_backups` (`app/db/backup.py:308`) | Auto | No | Deletes oldest `.db` and `.zip` separately beyond `max_keep` (up to `2×max_keep` total) |
| Cleanup orphan uploads / unused crops | `POST /system/cleanup-*` (`app/api/system.py:121,131`) | API only (`dry_run=true` default) | No | Refuses empty DB; skips recent & active-session files |
| `clean_and_rebuild_db.py` (O5) | Standalone root script (git-ignored) | No | No | Unlinks all originals/thumbnails + `drop_all()` against configured DB |

## Checks run (command → result)
- `.\.venv\Scripts\python.exe ...\run_isolated.py --port 8773 --data-dir ...\saf\app --allow-ollama --ollama-url http://127.0.0.1:8783` → started healthy (`schema_version=13`, `app_version=1.1.0`).
- `.\.venv\Scripts\python.exe ...\stub_ollama.py 8783` → served `/api/tags`, `/api/chat`, and mode switcher (`down_500`, `malformed_json`, `truncated_json`, `wrong_schema`, `non_dict_message`, `huge_list`, `prompt_injection`, `sleep_3`).
- `.\.venv\Scripts\python.exe ...\repro_saf.py` → exit 0; full JSON saved to `...\scratch\p2\saf\repro_results.json`. Key observations:
  - `ROOM_DELETE`: `status=204`, `container_preserved=true`, `container_parent_id=null`, `drawer_item_location_id=3`, `loose_item_location_id=null`, audit=`"Location deleted; moved to Needs a home"`.
  - `CONTAINER_DELETE`: `status=204`, `drawer_status=404`, `nested_box_status=404`, `item_location_id=null`, `cont_photo_exists_after=false`, `drawer_photo_exists_after=false`, `box_photo_exists_after=false`.
  - `GRID_REMOVE_SLOT`: `status=200`, `dropped_slot_status=404`, `item_new_location_id=4`, `nested_box_new_parent_id=4`, `dropped_slot_photo_exists_after=false`, audit=`"Compartment removed from grid layout"`.
  - `ITEM_DELETE`: `status=204`, `item_after_status=404`, `txt_att_exists_after=false`, `img_att_exists_after=false`, `img_thumb_exists_after=false`.
  - `CONVERT_TO_BOX`: `drop_with_doc_status=400`, `keep_status=201`, `item_new_location_id=8`.
  - `LABEL_SCAN_APPLY`: `no_overwrite_resp` skipped `AUDIT-SYNTH CustomName` and created 1 starter item; `overwrite_resp` replaced it with `AUDIT-SYNTH Overwritten2`.
  - `AI_DOWN_500`: HTTP 200, `status="fallback"`, message surfaced HTTP 500 + stub detail.
  - `AI_MALFORMED_JSON`: HTTP 200, `status="fallback"`, `ValueError` surfaced.
  - `AI_TRUNCATED_JSON`: HTTP 200, `status="success"`, `item_count=1` (no truncation warning).
  - `AI_WRONG_SCHEMA` (`{"items": "not-a-list"}`): HTTP 200, `status="success"`, `item_count=0`, `"detected 0 item(s)."` (false success).
  - `AI_NON_DICT_MESSAGE`: HTTP 200, `status="fallback"`, `"failed (AttributeError)"`.
  - `AI_HUGE_LIST` (600 items): HTTP 200, `status="success"`, `item_count=600`, `crops_created=600` (1,200 files written in 3.62s), `first_item_qty=9999999`, `first_item_specs_len=200`.
  - `AI_PROMPT_INJECTION`: HTTP 200, raw `<script>`, `<img onerror>`, `<svg onload>`, SQLi string returned verbatim; `items_before=0`, `items_after=0` (nothing auto-saved by backend).
  - `AI_SLEEP_3`: HTTP 200, `elapsed_s=3.25`, `status="success"`, `item_count=1`.
  - `SYSTEM`: hot backup `integrity_ok=true`, full backup zip `integrity_ok=true`, `cleanup-unused-crops?dry_run=true` returned `0`, `cleanup-orphan-uploads?dry_run=true` scanned `603`, skipped all `603` as recent.
- Stub killed → `curl.exe -s http://127.0.0.1:8773/api/v1/photos/vision-providers` → `"local":{"available":false,...}`.
- `.\.venv\Scripts\python.exe ...\inproc_saf.py` → exit 0:
  - `quota_attachment_1_1mb`: `REJECTED 413: Storage upload quota exceeded.`
  - `quota_second_upload`: `REJECTED 413: Storage upload quota exceeded.`
  - `enospc_photo`: `BadRequestError("Failed to process image file.")`, `leftover_tmps: 0`
  - `enospc_backup`: `OSError([Errno 28] No space left on device)`, `leftover_tmps: [".inventory_backup_20261227T181454Z_732246.db.tmp"]`
  - `backup_prune_max_keep_2`: `total_files: 4`, `db_files: 2`, `zip_files: 2`
  - `orphan_sweep_empty_db_crops`: `0`, `orphan_sweep_empty_db_uploads`: `scanned_count: 0`, `old_crop_survived_empty_db: true`
  - `orphan_sweep_nonempty_dry`: `1`, `orphan_sweep_nonempty_delete`: `1`, `old_crop_exists_after_delete: false`
  - `ai_timeout`: `status="fallback"`, `"Could not reach local vision model (ReadTimeout)."`
  - `ai_conn_refused`: `status="fallback"`, `"Could not reach local vision model (ConnectError)."`, `provider_status_local_avail: false`
- PowerShell comparison of `d:\inventory\app\static\sw.js` `APP_SHELL_URLS` vs `d:\inventory\app\static\js\*.js` → exact match (0 missing, 0 extra).
- `Get-NetTCPConnection -LocalPort 8773,8783` after stopping tasks → no listeners remaining.

## Findings

### SAF-01 `clean_and_rebuild_db.py` wipes DB and all photos with no confirmation (O5)
- Severity: Critical
- Status: CONFIRMED
- Evidence: [clean_and_rebuild_db.py](file:///d:/inventory/clean_and_rebuild_db.py#L16-L26) (read only; never run). Unconditionally unlinks every file in `settings.ORIGINALS_DIR` and `settings.THUMBNAILS_DIR`, calls `Base.metadata.drop_all(bind=engine)`, recreates tables, and imports `RAW_DATA` from `import_electronics.py` (confirmed present at repo root). No confirmation prompt, no `APP_ENV` check, no automatic backup, and does not clear `ATTACHMENTS_DIR`.
- Impact: Anyone running `python clean_and_rebuild_db.py` in `d:\inventory` permanently destroys the live household inventory, audit history, and all original/thumbnail photos (leaving orphaned attachments). Likelihood is low-moderate (developer/owner accidental invocation of a git-ignored root script), impact is total data loss.
- Confidence: High
- Recommended fix: Move out of repo root (or delete after owner confirms), or require an explicit `--i-understand-destroy-all-data` flag + interactive typed confirmation + refuse when `APP_ENV=production` or `data/inventory.db` exists without a fresh backup taken first.
- Effort: S

### SAF-02 Hard deletes have no undo/trash, and container delete hides nested-box and photo deletion
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L678-L693) (`delete`), [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L863-L880) (`delete_attachment`), [location_service.py](file:///d:/inventory/app/services/location_service.py#L456-L530) (`_delete_unlocked`), [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L851-L875) (immediate unlink on `after_commit`).
  - Live repro `CONTAINER_DELETE`: returned `204`, hard-deleted drawer (`404`), nested box (`404`), and all 3 photos on disk (`false`/`false`/`false`), while setting item `location_id=null`.
  - Live repro `ITEM_DELETE`: returned `204`, hard-deleted item (`404`) and both attachment files on disk (`false`/`false`/`false`).
  - [unit-view.js](file:///d:/inventory/app/static/js/unit-view.js#L509) only asks `Delete "${unit.name}" and its drawers?` — omits nested boxes, photos, and item unassignment. Contrast: [unit-view.js](file:///d:/inventory/app/static/js/unit-view.js#L529) accurately describes room delete behavior.
  - [drawer-view.js](file:///d:/inventory/app/static/js/drawer-view.js#L1125) and [item-detail-view.js](file:///d:/inventory/app/static/js/item-detail-view.js#L1878) give no affected item/photo/attachment counts.
- Impact: Any accidental delete confirmation permanently destroys photos, attachments, drawer structure, and audit history. With no restore endpoint or documented restore flow (O4), recovery from a single mis-click is hard and loses changes since the last 24h backup.
- Confidence: High
- Recommended fix: Update delete confirmations to list exact counts (drawers, nested boxes, photos, attachments, items moved to "Needs a home"). Consider soft-delete / 30-day trash (delaying physical file unlink) for items, locations, and photos.
- Effort: M (rich warnings: S; soft-delete trash: M–L)

### SAF-03 Grid Designer silently drops drawers, deletes their photos, and remaps IDs on presets
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1054-L1155) (`applyGridPreset`) shifts existing DB IDs sequentially into preset slots, overwrites custom names (e.g., `dresser_3_2` forces `"Top Left"`, `"Top Center"`, etc.), and drops excess existing drawers without warning.
  - [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1388-L1395) (`removeSelectedDesignerSlot`) and [grid-designer.js](file:///d:/inventory/app/static/js/grid-designer.js#L1765-L1792) (`saveGridDesigner`) perform no confirmation before committing deletions.
  - [location_service.py](file:///d:/inventory/app/services/location_service.py#L866-L912) deletes unkept drawers and schedules photo cleanup.
  - Live repro `GRID_REMOVE_SLOT`: dropped slot returned `404`, its photo was deleted from disk (`dropped_slot_photo_exists_after: false`), its item moved to the container (`location_id: 4`, audit `"Compartment removed from grid layout"`), and its nested box was reparented (`parent_id: 4`).
- Impact: A user rearranging an organizer or clicking a preset template (e.g., `3×3` on a 16-drawer cabinet) and saving permanently deletes the excess drawers and their photos and scrambles which existing items belong to which named drawer. Pre-save undo does not help after clicking Save.
- Confidence: High
- Recommended fix: Show a pre-save summary confirmation whenever `saveGridDesigner()` removes existing slots, naming affected drawers and reporting item/photo counts that will be relocated or deleted. Warn before `applyGridPreset()` when existing compartments will be renamed or dropped, and preserve existing names where possible.
- Effort: M

### SAF-04 Unit Setup Wizard "Scan & Save All" is the primary action and skips user review
- Severity: High
- Status: CONFIRMED
- Evidence: [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L472-L478), [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L1019-L1024), [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L1239). `"Scan & Save All"` uses `btn-primary` and invokes `scanAllDrawers({ autoSave: true })`, which calls `saveDrawerItems(idx)` immediately after AI returns results, before the user sees them. `"Scan All (Review Only)"` is demoted to `btn-secondary`.
- Impact: One click populates an entire storage unit with unreviewed AI hallucinations, wrong quantities, or injected text from photographed labels/packaging. Directly weakens the human-review guarantee seen in the backend `analyze-photo` endpoint (which did not write to DB in live repro).
- Confidence: High
- Recommended fix: Make `"Scan All (Review Only)"` the primary button and either remove auto-save or demote it behind an explicit secondary action + confirmation explaining AI guesses will be saved unreviewed.
- Effort: S

### SAF-05 Unsaved-changes guard covers only 5 of 27 modals; major editing modals discard work on scrim click
- Severity: Medium
- Status: CONFIRMED
- Evidence: [unsaved-guard.js](file:///d:/inventory/app/static/js/unsaved-guard.js#L7) lists only `add-item-modal`, `add-storage-modal`, `drawer-rapid-entry-modal`, `item-bundle-modal`, `attachment-viewer-modal`. Not tracked:
  - `document-studio-modal`: [document-studio.js](file:///d:/inventory/app/static/js/document-studio.js#L1831-L1840) closes and runs `cleanupStudioResources()` immediately on scrim click/close.
  - `photo-editor-modal`: [photo-editor.js](file:///d:/inventory/app/static/js/photo-editor.js#L617-L633) revokes preview URL and closes immediately on scrim click/close.
  - `label-scan-modal`: [index.html](file:///d:/inventory/app/static/index.html#L1379), [label-scan.js](file:///d:/inventory/app/static/js/label-scan.js#L100) discards reviewed/edited label drafts immediately on scrim click.
  - `unit-setup-modal`: [index.html](file:///d:/inventory/app/static/index.html#L1362), [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L79) aborts active scans and closes immediately on scrim click, losing unsaved edits in review drawers.
  - `convert-to-box-modal`, `group-into-box-modal`, `move-container-modal`, `move-box-modal` are also untracked.
- Impact: Accidental click outside a modal (very common on desktop) or tab refresh destroys multi-page document enhancements/stitches, cropped photos, edited drawer labels, or unit-setup review edits.
- Confidence: High
- Recommended fix: Register dirty checks and `guardModalClose` / `beforeunload` hooks for `document-studio-modal`, `photo-editor-modal`, `label-scan-modal`, and `unit-setup-modal` (and disable scrim-click close while dirty or editing).
- Effort: M

### SAF-06 Unbounded AI item list writes hundreds of crop files and unvalidated quantities
- Severity: Medium
- Status: CONFIRMED
- Evidence: [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L216-L254) (`_parse_detected_items`) imposes no cap on list length and clamps `estimated_qty` only at `>= 1` (no upper bound). [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L772-L799) crops every returned bbox to disk. Live repro `AI_HUGE_LIST` (600 items from stub Ollama): returned `item_count: 600`, wrote `600` crop JPEGs + `600` WebP thumbnails (1,200 files) in 3.62s, and returned `first_item_qty: 9999999` (exceeds `ItemBase.quantity` `le=1_000_000` in [item.py](file:///d:/inventory/app/schemas/item.py#L14) and `ItemBulkCreate` max 500 in [item.py](file:///d:/inventory/app/schemas/item.py#L55)).
- Impact: A looping/hallucinating local model or adversarial text on a photographed sheet can spam disk with orphan `ai_crop_*` files and produce a review list that fails to save with HTTP 422.
- Confidence: High
- Recommended fix: Cap `_parse_detected_items` (e.g. 200 items, matching or below `ItemBulkCreate` max), clamp `estimated_qty` to `1..1_000_000`, and surface a warning when items are truncated. Cap crops created per request (e.g. 100).
- Effort: S

### SAF-07 Hot backup leaks `.tmp` file on `ENOSPC`; photo upload reports disk-full as HTTP 400
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [backup.py](file:///d:/inventory/app/db/backup.py#L92-L102): `os.replace(temp_path, final_path)` in `create_hot_backup` is not wrapped in cleanup-on-error. In-process repro mocking `os.replace` to raise `OSError(ENOSPC)` raised `OSError` and left `.inventory_backup_20261227T181454Z_732246.db.tmp` in `backups/`. (By contrast, `create_full_backup_archive` at lines 177-182 properly unlinks `zip_tmp_path`.)
  - [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L216-L223): catches `OSError(ENOSPC)`, cleans up temp files (`leftover_tmps: 0`), but raises `BadRequestError("Failed to process image file.")` (HTTP 400), blaming the user's image instead of server storage.
- Impact: When disk runs low, failed hot backups worsen disk exhaustion by leaving full-sized temp DBs behind, and failed photo uploads mislead the user into retrying or blaming a valid photo.
- Confidence: High
- Recommended fix: Wrap `os.replace` in `create_hot_backup` with `try/except: temp_path.unlink(missing_ok=True); raise`. In `photo_service.py`, handle `OSError` with `errno == errno.ENOSPC` separately and return HTTP 507 (`Insufficient Storage`) with a clear disk-full message.
- Effort: S

### SAF-08 Convert-to-Box defaults to deleting the item record without confirmation or metadata-loss warning
- Severity: Medium
- Status: CONFIRMED
- Evidence: [box-actions.js](file:///d:/inventory/app/static/js/box-actions.js#L62) forces `keepEl.checked = false` whenever the modal opens. [index.html](file:///d:/inventory/app/static/index.html#L1446-L1448) only says `uncheck if this was just the box itself`. [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L930-L954) blocks removal if non-image attachments exist (verified: `drop_with_doc_status=400`), migrates image attachments and description, but otherwise permanently deletes the `Item` row — discarding `category`, `tags`, `quantity`, `unit`, `serial_or_part_number`, `status`, `status_note`, and `audit_logs` with no confirmation.
- Impact: A user converting an item with rich metadata/history loses those fields and audit history silently if they leave the checkbox unchecked.
- Confidence: High
- Recommended fix: Default `keep_item_inside` to `true`, or explicitly warn in the modal/confirmation which fields and audit logs will be removed when unchecked.
- Effort: S

### SAF-09 No privacy disclosure that photos/PDFs leave the host when cloud AI is used
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [index.html](file:///d:/inventory/app/static/index.html#L732-L733) (Rapid Entry): `Paid: Google Gemini` / `Paid: OpenAI Vision` (mentions cost only, not off-host upload).
  - [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L1030-L1034): `AI: Google Gemini ✓` / `AI: OpenAI ✓` (no cost or cloud disclosure).
  - [index.html](file:///d:/inventory/app/static/index.html#L1912-L1913) (Smart Import bundle modal): `Google Gemini` / `OpenAI` (no cost or cloud disclosure).
  - Production currently has no cloud keys (Phase 1 A6), so photos stay local today; the risk occurs as soon as a user configures a key or selects a cloud provider.
- Impact: Household photos showing interiors, layouts, or valuables could be uploaded to third-party servers without explicit informed notice in the UI.
- Confidence: High
- Recommended fix: Label cloud options consistently across all 3 modals (e.g., `Cloud (Paid): Google Gemini — uploads photo`) and display a one-line privacy notice when a non-local provider is selected.
- Effort: S

### SAF-10 Unit Setup Wizard silently deletes previously saved boxes/items when unchecked or blanked
- Severity: Medium
- Status: CONFIRMED
- Evidence: [unit-setup-wizard.js](file:///d:/inventory/app/static/js/unit-setup-wizard.js#L512-L526). In `saveDrawerItems()`, unchecking a row, switching `saveAsBox`, or clearing its name triggers `apiDelete('/api/v1/locations/' + it.savedBoxId)` or `apiDelete('/api/v1/items/' + it.savedItemId)` without confirmation.
- Impact: Toggling a checkbox or clearing text on an already-saved box row permanently deletes the box and its photos on Save.
- Confidence: High
- Recommended fix: Prompt with `confirmAction` listing items/boxes to be deleted before issuing `DELETE` inside `saveDrawerItems()`.
- Effort: S

### SAF-11 Malformed/wrong-schema and truncated Ollama responses reported as `status="success"`
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L217): `raw_items = parsed.get("items") or []` does not check `isinstance(raw_items, list)`. Live repro `AI_WRONG_SCHEMA` (`{"items": "not-a-list"}`) returned HTTP 200, `status="success"`, `item_count=0`, `"detected 0 item(s)."`.
  - [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L204-L206): Live repro `AI_TRUNCATED_JSON` recovered 1 partial item and returned `status="success"` with no warning that remaining items may be missing.
  - [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L521): `_analyze_with_ollama` accesses `(resp_data.get("message") or {}).get("content")` instead of `_extract_provider_text`, causing `AI_NON_DICT_MESSAGE` to raise `AttributeError` (caught as generic `fallback`).
- Impact: Users may believe a drawer had 0 items or all items were captured when the model actually produced invalid or cut-off output.
- Confidence: High
- Recommended fix: Validate `isinstance(raw_items, list)` (raise `ValueError` otherwise), reuse `_extract_provider_text(resp_data, "local")`, and add a `truncated`/warning note when `_recover_items_from_partial_json` is used.
- Effort: S

### SAF-12 Backup pruning applies `max_keep` separately to `.db` and `.zip`; full zip not re-verified
- Severity: Low
- Status: CONFIRMED
- Evidence: [backup.py](file:///d:/inventory/app/db/backup.py#L100) and [backup.py](file:///d:/inventory/app/db/backup.py#L187). In-process repro with `max_keep=2` after 4 hot + 4 full backups kept `total_files: 4` (`db_files: 2`, `zip_files: 2`). With prod `BACKUP_RETENTION_COUNT=10`, up to 20 archives accumulate on the same disk as `data/inventory.db` (see O4). `create_full_backup_archive` checks SQLite integrity before zipping, but never re-reads the written zip to confirm readability/CRCs.
- Impact: Higher disk consumption than expected from `BACKUP_RETENTION_COUNT` (amplified by same-disk storage).
- Confidence: High
- Recommended fix: Document per-type retention (or prune jointly if intended), verify written zip with `zipfile.ZipFile.testzip()` before `os.replace`, and surface a backup-age/same-disk hint.
- Effort: S

### SAF-13 Phone handoff expiry & error-recovery edge cases
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [mobile-unit-setup.js](file:///d:/inventory/app/static/js/mobile-unit-setup.js#L1353-L1363): `enqueueDrawerUpload` catch sets `entry.status = 'error'` and toasts, without handling `410`/`404` expired sessions cleanly.
  - [label-capture-page.js](file:///d:/inventory/app/static/js/label-capture-page.js#L46-L66): when a label-scan token expires, `tryAutoJoinActiveSetupSession()` fetches `/api/v1/unit-setup/active` and redirects the phone into an unrelated **unit-setup** session.
  - [capture-page.js](file:///d:/inventory/app/static/js/capture-page.js#L114-L119): after an upload failure (e.g., transient Wi-Fi loss), no in-page Retry button retains the failed photo blob.
- Impact: Confusing recovery on phone mid-capture; users may be redirected to the wrong workflow or forced to re-shoot failed photos.
- Confidence: High
- Recommended fix: Check `404`/`410` in `enqueueDrawerUpload`, remove the cross-workflow redirect from `label-capture-page.js`, and retain failed blobs with a Retry button on `capture-page.js`.
- Effort: S

### SAF-14 Service worker offline shell has no stale/offline indicator and activates immediately
- Severity: Low
- Status: CONFIRMED
- Evidence: [sw.js](file:///d:/inventory/app/static/sw.js#L50-L98). Uses network-first (good when online), falls back to cached shell on fetch error with no offline banner; uses `self.skipWaiting()` + `clients.claim()`, which can swap caches under open tabs running older JS modules. `APP_SHELL_URLS` matches all 37 JS files on disk (no drift).
- Impact: Offline phones opening handoff pages see stale cached shells and fail API calls confusingly; app upgrades may cause transient module mismatch in open tabs.
- Confidence: High
- Recommended fix: Add a lightweight offline status banner in the SPA and phone pages; consider prompting to reload on SW update rather than unconditional `skipWaiting()` + `clients.claim()`.
- Effort: S

### SAF-15 Orphan cleanup endpoints have safe defaults but no UI surface
- Severity: Info
- Status: CONFIRMED
- Evidence: [system.py](file:///d:/inventory/app/api/system.py#L121-L151), [photo_service.py](file:///d:/inventory/app/services/photo_service.py#L725-L840), [item_repository.py](file:///d:/inventory/app/repositories/item_repository.py#L210-L275). Both default to `dry_run=true`, refuse to run against an empty DB (verified: `old_crop_survived_empty_db: true`), and preserve active `capture_sessions` and `label_scan_sessions` references. No UI button exists to run them, so orphan `ai_crop_*` files (e.g., 601 from `AI_HUGE_LIST`) remain on disk until called via API.
- Impact: Gradual disk growth from abandoned AI scans without manual API cleanup.
- Confidence: High
- Recommended fix: Expose dry-run preview + cleanup trigger in the System/More UI if desired.
- Effort: S

## Could not check
- Real browser interactive verification of scrim-click data loss and `confirmAction` dialogs (covered by the Usability/a11y browser auditor; findings above verified by code inspection + API repro).
- Real local Ollama (`localhost:11434`) model output quality (prohibited by audit rules; stubbed on `127.0.0.1:8783`).
- Real cloud Gemini/OpenAI API calls and error responses (prohibited by audit rules; no keys in prod).
- Real OS disk-full condition (simulated via `mock.patch` of `os.replace` raising `OSError(ENOSPC)`).
- Full `120s` wall-clock wait on `sleep_timeout` stub (verified `ReadTimeout` handling via mocked `httpx.AsyncClient.post` and `timeout=120.0` in [vision_service.py](file:///d:/inventory/app/services/vision_service.py#L510); live `sleep_3` verified end-to-end).
- Restore drill (no restore endpoint/tooling exists — O4, owned by Reliability/Ops).

## Redesign signal
No architectural redesign is required for Safety. Most findings are targeted fixes (S) or incremental UX safeguards (M): adding warning counts, defaulting Convert-to-Box and Unit Setup batch scan to safe non-destructive modes, extending `unsaved-guard.js` to 4 existing modals, capping AI response size, fixing `ENOSPC` temp cleanup/status code, and adding cloud-AI privacy labels. The only potentially larger enhancement is optional soft-delete/trash (deferred physical file unlink for 30 days), which would be worthwhile if the household relies heavily on destructive edits without off-disk backups.
