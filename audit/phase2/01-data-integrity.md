# Data Integrity — Phase 2

## Scope & method
Audit-only assessment of WIMS (`d:\inventory`, commit `942481f` + uncommitted frontend changes) covering:
1. Relational schema, foreign-key/`ON DELETE` semantics, partial unique index, `CHECK` constraints, and API-vs-DB validation.
2. Transaction boundaries (all 11 `db.commit()` calls in `app/services/*.py`) and FastAPI `yield` dependency commit timing over live `uvicorn`.
3. Concurrency and races (≤8 concurrent clients against isolated server on port `8771`, plus a two-process race bypassing process-local locks).
4. Schema migrations (legacy pre-v3 DB upgrade, legacy duplicate grid coords on v7, idempotency, mid-way DDL failure rollback).
5. File↔DB consistency (shared photos, delete cleanup timing, gallery clearing, `convert-to-box`, orphan sweep).
6. SQLite timezone round-trip and string-ordering behavior in cursor pagination.
7. Full backup (`include_uploads=true` and default `false`), SHA-256 manifest verification, WAL snapshot consistency, and tested restore booted on port `8781` (O4).

All runtime tests ran against synthetic data (`SYNTH`/`AUDIT-SYNTH`) in `C:\Users\Ron\.gemini\antigravity\brain\e6e2de88-b1ee-4127-995d-4c15717fe4d1\scratch\p2\di`. Real `d:\inventory\data\**`, `d:\inventory\logs`, ports `8000`/`443`/`8443`, `*.ts.net`, Ollama, and cloud AI APIs were never touched.

## Checks run
| Check / command | Result |
|---|---|
| `seed_synthetic.py --scale 1x --photos 20` into `scratch\p2\di\app\audit.db` | `SEED_OK locations=315 drawers=240 location_photos=60 items=2000 audit_logs=4103 photos=20` |
| `run_isolated.py --port 8771` | Booted cleanly (`schema_version=13`) |
| `di_backup_test.py` (upload 1 PDF + 1 PNG, default backup, full backup, download, extract, SHA-256 verify, `integrity_check`, `foreign_key_check`) | Default `.db` omits uploads (2,134,016 B). Full `.zip` (801,487 B): 44/44 SHA-256 verified, 0 missing/extra, `integrity_check=[('ok',)]`, `foreign_key_check=[]`, all 11 table counts equal |
| `run_isolated.py --port 8781` on restored `boot\` dir + `di_verify_restored.py` | Health `200 healthy`; `locations=315`, `items=2000`; sample item/PDF/PNG/thumb all HTTP `200` with exact sizes |
| `di_live_tests.py` (schema PRAGMAs, tree delete, `container_photo=null`, `analyze-photo` partial commit, 8-way concurrency races, file↔DB, validation, TZ) | Confirmed DI-01, DI-04, DI-05, DI-06, DI-09, DI-10, DI-12 (see Findings); single-process grid locks serialized cleanly |
| `di_migrations_and_tx_tests.py` (pre-v3 upgrade, dup grid v7, mid-way failure, missing CHECKs, caller tx leak, TZ cursor mix) | Confirmed DI-06, DI-08, DI-11, DI-12, DI-13; verified clean rollback on mid-way DDL failure and migration idempotency |
| `di_extra_tests.py` (two-process span overlap race, `convert-to-box` audit cascade, empty grid save on unplaced shelf, foreign `slot.id`, post-response delete timing, WAL hot backup) | Confirmed DI-02, DI-07, DI-09, DI-12; verified SQLite `.backup()` captured uncheckpointed WAL row (`WAL_SIZE=3559712`) |
| `uvicorn` + `FastAPI 0.162.2` dependency timing probe | Confirmed `get_db()` commits **after** HTTP `204` is received by client (`route_return -> dep_commit_start -> client_got_204 -> dep_commit_end`) |
| `pytest_isolated.py tests/test_models.py tests/test_grid_layout.py tests/test_auto_and_ui_backup.py tests/test_pr3_orphan_cleanup.py -q` | `14 passed in 2.32s` |
| Repo search `Select-String README.md, ARCHITECTURE.md, app\**\*.py -Pattern 'restore'` | 0 matches (confirms O4) |
| Post-run listener check on ports `8771, 8781, 8799` | Servers killed; no listeners remain |

Counts by severity: **Critical: 0 · High: 3 · Medium: 6 · Low: 3 · Info: 1**

## Findings

### DI-01 `PATCH /locations/{id}` with `container_photo: null` wipes all gallery photos of that type
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [location_service.py](file:///d:/inventory/app/services/location_service.py#L433-L448): when `new_val is None` for `container_photo` or `context_photo`, it queries and deletes **all** `LocationPhoto` rows matching `(location_id, photo_type)` and adds every `row.photo_path` to `photo_cleanup_candidates`.
  - Live repro (`di_live_tests.py` §3 on port `8771`): created a location with 3 container gallery photos (`GALLERY_BEFORE_COUNT: 3`), sent `PATCH /api/v1/locations/{id}` with `{"container_photo": null}` → `200`, `GALLERY_AFTER_COUNT: 0`. After post-response commit completed (`di_verify_restored.py`), all 3 files were deleted from disk (`p2_exists_now: False`, `ORPHAN_ORIGINALS_ON_DISK: []`).
- Impact: Any user or client clearing the primary `container_photo` or `context_photo` field via `PATCH`/`PUT` permanently deletes the entire photo gallery of that type for that location, including unrelated photos on disk. High risk in a single-household inventory where photos are primary evidence of bin contents.
- Confidence: High
- Recommended fix: When `container_photo` or `context_photo` is set to `None`, only clear the pointer column (or delete only the single `LocationPhoto` row matching the previous `old_photo` value), and optionally promote the next remaining photo only via explicit `DELETE /locations/{id}/photos/{photo_id}` semantics.
- Effort: S

### DI-02 `get_db()` commits after uvicorn sends the HTTP response
- Severity: High
- Status: CONFIRMED
- Evidence:
  - [database.py](file:///d:/inventory/app/core/database.py#L40-L48): `get_db()` calls `db.commit()` in the post-`yield` teardown block.
  - Installed stack: `fastapi 0.162.2`, `starlette 1.10.0`, `sqlalchemy 2.1.8`.
  - Live uvicorn timing probe:
    `EVENTS: ['dep_enter', 'route_return', 'dep_commit_start', 'client_got_204', 'dep_commit_end', 'dep_close']`
  - Live WIMS repro (`di_extra_tests.py` X3 on port `8771`): `DELETE /api/v1/items/{id}` returned `204` while the unreferenced attachment file still existed at `t=0ms` (`EXISTS_AT_0ms=True`, `EXISTS_AT_50ms=False`). Earlier in `di_live_tests.py` §3 and §6, immediate checks saw `p2 disk_exists=True` and `AFTER_ITEM_DELETE: file_exists=True`, both gone seconds later (`ORPHAN_ORIGINALS_ON_DISK: []`).
  - By contrast, in-process `TestClient` waits for teardown before returning (`['dep_enter', 'route_return', 'dep_commit', 'dep_close', 'client_got_response']`), so the entire pytest suite hides this behavior.
- Impact: Every mutating route that relies on `get_db()` to commit (most item, attachment, photo, search/session endpoints) sends `200`/`201`/`204` *before* durability is guaranteed. If `db.commit()` raises `IntegrityError` or `OperationalError` (e.g., busy timeout, disk full), the client already believes the write succeeded. An immediate follow-up `GET` from the SPA can read stale pre-commit data.
- Confidence: High
- Recommended fix: Commit explicitly inside route handlers (or wrap mutations in a helper/context manager that commits before returning the response), keeping `get_db()` teardown strictly for `rollback()` on unhandled error + `close()`. Verify over real `uvicorn`, not only `TestClient`.
- Effort: M

### DI-03 No restore tooling or documented restore procedure (O4); backups sit on same disk and default backup omits uploads
- Severity: High
- Status: CONFIRMED
- Evidence:
  - Repo search across `README.md`, `ARCHITECTURE.md`, and `app/**/*.py` for `restore` returned 0 matches.
  - [system.py](file:///d:/inventory/app/api/system.py#L76): `POST /api/v1/system/backup` defaults to `include_uploads: bool = Query(default=False)` (DB-only `.db` snapshot, omitting all photos and PDF attachments). Note that the scheduled 24h auto-backup in [main.py](file:///d:/inventory/app/main.py#L84-L99) calls `backup_service.maybe_create_scheduled_backup`, which *does* create full `.zip` archives including uploads.
  - [backup.py](file:///d:/inventory/app/db/backup.py#L140-L202): writes verified snapshots to `settings.BACKUP_DIR` (`data/backups`), on the same disk as `data/inventory.db` and `data/uploads`. `.env` (PIN/session secret) and `data/certs/` are not included (which is safer for secret hygiene, but undocumented).
  - Verified restore drill (using `inventory_full_backup_20261227T181342Z_02c588.zip`, 801,487 B):
    - `manifest.json`: 44/44 SHA-256 digests matched; 0 missing, 0 extra uploads.
    - `PRAGMA integrity_check;` → `[('ok',)]`; `PRAGMA foreign_key_check;` → `[]`.
    - Row counts identical across all 11 tables (`items=2000`, `locations=315`, `location_photos=61`, `item_attachments=1`, `audit_logs=4103`, `schema_migrations=13`, others `0`).
    - Booted cleanly on port `8781`: `/api/v1/health` → `200 healthy`, sample item (`atts=1`), PDF (`200`, 51 B), PNG (`200`, 184 B), WebP thumbnail (`200`, 88 B).
  - **Restore procedure invented for this drill** (none exists in repo):
    1. Stop the running WIMS server process so SQLite WAL files are closed.
    2. Move existing `data\inventory.db`, `inventory.db-wal`, `inventory.db-shm`, and `data\uploads\` aside as a safety rollback copy (do not overwrite in place).
    3. Extract `inventory_full_backup_*.zip` to a temporary directory.
    4. Verify every entry's SHA-256 in `manifest.json` against the extracted files and run `PRAGMA integrity_check;` and `PRAGMA foreign_key_check;` on `inventory.db`.
    5. Copy `inventory.db` → `data\inventory.db` (or `audit.db` for `run_isolated.py`) and copy `uploads\` → `data\uploads\`. Ensure `.env` (PIN/secret) is already in place or restored from separate secure storage.
    6. Start WIMS, verify `/api/v1/health`, counts, and sample uploaded images/attachments.
- Impact: In a DB corruption or hardware failure scenario, the owner has no tested script or instructions to recover safely (and might forget to remove stale `-wal`/`-shm` files, silently corrupting the restored DB). Same-disk backups do not survive disk loss or ransomware.
- Confidence: High
- Recommended fix: Add a documented restore procedure in `README.md` (including removing stale `-wal`/`-shm` files and backing up `.env` separately), add a standalone CLI `restore_backup.py` with manifest/integrity verification and dry-run, and encourage off-host backup sync (e.g., external drive/cloud). Consider clarifying the API/UI default so manual backups clearly state DB-only vs full archive.
- Effort: M

### DI-04 Concurrent `PATCH /items/{id}` silently loses updates
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L617-L684): `update()` performs no row version / `If-Match` / `updated_at` check and uses no lock.
  - Live repro (`di_live_tests.py` §5d): 8 concurrent clients read `GET /api/v1/items/{id}` (starting `quantity=10`) and sent `PATCH` with `quantity + 1` and distinct `status_note`. Result: `EXPECTED_QTY=18 ACTUAL_QTY=15 FINAL_NOTE=writer-7` (3 increments lost; all 8 returned `200`).
- Impact: In a household with desktop and phone tabs open simultaneously, editing the same item silently overwrites the earlier user's changes (especially quantity adjustments or notes).
- Confidence: High
- Recommended fix: Add an integer `version` column (or use `updated_at` / ETag) with optional `If-Match` / `expected_version` returning `409 Conflict` on mismatch, plus an atomic quantity adjustment endpoint (`PATCH /items/{id}/quantity` or delta field) if concurrent quantity edits are expected.
- Effort: M

### DI-05 Double-submitted `POST /items/bulk` creates duplicate items
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [items.py](file:///d:/inventory/app/api/items.py#L39-L42), [inventory_service.py](file:///d:/inventory/app/services/inventory_service.py#L293-L457): no idempotency key or deduplication.
  - Live repro (`di_live_tests.py` §5e): 2 concurrent identical `POST /api/v1/items/bulk` payloads (2 items each) returned `[(201, 2), (201, 2)]` and inserted 4 duplicate items in the drawer.
- Impact: A double-click, browser retry, or flaky mobile Tailscale connection during bulk entry/AI scan save silently duplicates items and audit logs.
- Confidence: High
- Recommended fix: Support an optional `Idempotency-Key` header (persisted briefly in SQLite with a unique index or response cache) for `POST /items/bulk`, `POST /items`, and `POST /items/from-bundle`, and disable submit buttons in-flight in the UI.
- Effort: M

### DI-06 Service-layer `db.commit()` calls break transaction boundaries and cause partial commits
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - All 11 `db.commit()` calls in `app/services/*.py`:
    1. [auth_session_service.py:232](file:///d:/inventory/app/services/auth_session_service.py#L232) (`register_user_locked`)
    2. [label_scan_service.py:1456](file:///d:/inventory/app/services/label_scan_service.py#L1456) (`apply_labels`)
    3. [location_service.py:282](file:///d:/inventory/app/services/location_service.py#L282) (`create` with `parent_id` + grid coords)
    4. [location_service.py:374](file:///d:/inventory/app/services/location_service.py#L374) (`update` when reparenting)
    5. [location_service.py:380](file:///d:/inventory/app/services/location_service.py#L380) (`update` when modifying grid)
    6. [location_service.py:496](file:///d:/inventory/app/services/location_service.py#L496) (`delete`)
    7. [location_service.py:640](file:///d:/inventory/app/services/location_service.py#L640) (`ensure_grid_slot` when created)
    8. [location_service.py:733](file:///d:/inventory/app/services/location_service.py#L733) (`save_grid_layout`)
    9. [location_service.py:946](file:///d:/inventory/app/services/location_service.py#L946) (`move_grid_slot`)
    10. [location_service.py:1221](file:///d:/inventory/app/services/location_service.py#L1221) (`_prepare_drawer_photos_for_analysis` when `file` uploaded)
    11. [unit_setup_service.py:456](file:///d:/inventory/app/services/unit_setup_service.py#L456) (`_create_unit_reserved`; also calls `db.rollback()` at lines 340, 345)
  - Repro 1 (`di_migrations_and_tx_tests.py` M5): calling `location_service.create()` with grid coords inside a caller's uncommitted session committed an unrelated pending `Item` so the caller's subsequent `db.rollback()` could not undo it (`UNCOMMITTED_CALLER_ITEM_PERSISTED_AFTER_ROLLBACK: [('SYNTH UncommittedCallerItem',)]`).
  - Repro 2 (`di_live_tests.py` §4): `POST /api/v1/locations/{id}/analyze-photo` with a file upload committed the `LocationPhoto` before calling vision AI; when AI fell back (`status="fallback"`, Ollama disabled), `PHOTOS_BEFORE: 0 PHOTOS_AFTER: 1` (photo persisted permanently despite analysis failing). Note: this may be intentional UX to preserve the snapped photo, but is undocumented as a partial commit if an HTTP error occurs mid-analysis.
  - Note: currently only `app/api/locations.py` invokes the committing `location_service.*` methods directly, limiting immediate cross-service leakage.
- Impact: Any future composite service/endpoint calling these methods cannot compose them atomically; `db.expire_all()` + `db.commit()` inside locks silently commits unrelated pending writes.
- Confidence: High
- Recommended fix: Move lock acquisition + transaction ownership (`session_scope` / explicit commit) to the API/unit-of-work boundary, or pass an explicit `commit: bool = False` / separate `_locked` methods using `db.flush()` only. Document whether `analyze-photo` intentionally retains uploaded photos on AI failure.
- Effort: M

### DI-07 Process-local locks and anchor-only unique index allow overlapping grid slots across processes
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [location_service.py](file:///d:/inventory/app/services/location_service.py#L32-L33) (`_GRID_SLOT_LOCK`, `_REPARENT_LOCK`), [unit_setup_service.py](file:///d:/inventory/app/services/unit_setup_service.py#L44) (`_UNIT_CREATE_LOCK`), and [auth_session_service.py](file:///d:/inventory/app/services/auth_session_service.py#L16-L17) (`_REGISTER_LOCK`, `_REVOCATION_LOCK`) are process-local `threading.Lock`/`RLock` instances.
  - [migrations.py](file:///d:/inventory/app/db/migrations.py#L130-L137): `uq_locations_parent_grid_pos` only enforces uniqueness on `(parent_id, grid_row, grid_col)` (top-left anchor cell), not spanned occupancy.
  - Two-process repro (`di_extra_tests.py` X1): two subprocesses simultaneously calling `location_service.ensure_grid_slot` for `(1,1) span 2x2` and `(2,2) span 1x1` on the same container both succeeded (`CREATED=True`) and persisted overlapping slots:
    `DB_SLOTS_AFTER_XPROC: [(2, 'SYNTH ProcA', 1, 1, 2, 2), (3, 'SYNTH ProcB', 2, 2, 1, 1)]`.
  - Positive contrast: inside a **single** process on port `8771`, 8 concurrent `ensure_grid_slot` calls on the same cell produced 1× `201`, 7× `200`, 1 unique slot ID; 8 overlapping-span calls returned 1× `201`, 7× `200`, 1 slot ID; 8 interleaved `move`/`save` calls all returned `200`.
- Impact: Low in the current single-process deployment, **high** if WIMS is ever run with multiple workers, behind gunicorn, or alongside a concurrent CLI/script mutating the same SQLite DB.
- Confidence: High
- Recommended fix: On SQLite, issue `BEGIN IMMEDIATE` inside grid/reparent write transactions (so `busy_timeout=5000` serializes writers across processes); on PostgreSQL, use `pg_advisory_xact_lock` or `SELECT ... FOR UPDATE` on the parent container row. Document single-process requirement until fixed.
- Effort: M

### DI-08 Migration v7 silently skips creating `uq_locations_parent_grid_pos` if legacy duplicates exist
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - [migrations.py](file:///d:/inventory/app/db/migrations.py#L119-L137): if duplicate `(parent_id, grid_row, grid_col)` rows exist when v7 runs, it skips `CREATE UNIQUE INDEX` with no log warning and still records version `7` in `schema_migrations`.
  - Repro (`di_migrations_and_tx_tests.py` M2): created a v6 DB with two drawers at `(1, 1)`, ran `run_migrations` → `VER=13 UQ_WITH_DUPS=None`. Deleted the duplicate and re-ran `run_migrations` → `VER_RERUN=13 UQ_AFTER_CLEANUP_AND_RERUN=None`.
- Impact: Any upgraded legacy DB with even one duplicate slot permanently loses the DB-level uniqueness safeguard with no operator visibility.
- Confidence: High
- Recommended fix: Log a `WARNING` (listing conflicting `parent_id, grid_row, grid_col` tuples) when skipped, and expose index presence in `/api/v1/health` or a startup self-check so the index can be created once duplicates are resolved.
- Effort: S

### DI-09 Destructive location/item operations silently drop audit history or non-box unplaced children
- Severity: Medium
- Status: CONFIRMED
- Evidence:
  - **Location deletion** ([location_service.py:553](file:///d:/inventory/app/services/location_service.py#L553), [audit.py:20](file:///d:/inventory/app/models/audit.py#L20)): deleting a `room`/`site` detaches `container`/`box`/`kit` children (`parent_id=None`) and moves loose items to `location_id=None` ("Needs a home") with an audit row, **but** deleting a non-space (`shelf`) cascades and deletes child `box`es (`NON_SPACE_SHELF_DEL: box2_status=404 item_in_box2_loc=None`), and `audit_logs.location_id` is `ON DELETE SET NULL` so prior audit entries lose which location they occurred in.
  - **`convert-to-box` (`keep_item_inside=false`)** ([inventory_service.py:965](file:///d:/inventory/app/services/inventory_service.py#L965)): deletes the source item and `ON DELETE CASCADE` wipes all of its `audit_logs` (`BEFORE_CONV_AUDITS: 2`, `LEFT_AUDIT_ROWS_FOR_CONVERTED_ITEM: 0`).
  - **`save_grid_layout` with omitted unplaced children** ([location_service.py:865-874](file:///d:/inventory/app/services/location_service.py#L865-L874)): explicitly preserves unplaced `box`/`kit` children, **but** deletes unplaced `shelf` (and `drawer`/`bin`/`compartment`/`cubby`/`other`) children (`unplaced_shelf_status: 404`, `unplaced_box_status: 200`, `item_on_shelf_loc_after: 332`).
- Impact: Users reorganizing a grid or converting an item into a box lose unplaced shelves (their names/descriptions/photos) or item audit history without warning.
- Confidence: High
- Recommended fix: Record the deleted location's `full_path` text in the `"moved"` audit note (e.g., `"Deleted location 'Room > Shelf > Drawer'; moved to Needs a home"`), preserve all originally unplaced children in `save_grid_layout` regardless of `location_type` (or restrict deletion to children that had `grid_row`/`grid_col`), and document/confirm audit-history removal when `keep_item_inside=false` (or preserve a summary note on the new box description).
- Effort: S

### DI-10 Session tables lack foreign keys to `locations`, leaving dangling IDs after deletion
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [session.py](file:///d:/inventory/app/models/session.py#L41) (`capture_sessions.location_id`), [session.py:52,55](file:///d:/inventory/app/models/session.py#L52-L55) (`unit_setup_sessions.room_id`, `unit_id`), [session.py:65](file:///d:/inventory/app/models/session.py#L65) (`label_scan_sessions.container_id`) declare no `ForeignKey` (`PRAGMA foreign_key_list` confirmed `fks=0` on all three tables).
  - Live repro (`di_live_tests.py` §2): after deleting the target locations, `capture_sessions` retained `location_id=317` and `label_scan_sessions` retained `container_id=322`.
- Impact: Short-lived (TTL-pruned) handoff sessions remain referencing deleted location IDs; endpoints handle missing locations gracefully on read/upload, so impact is minor cleanup/integrity drift.
- Confidence: High
- Recommended fix: Add nullable `ForeignKey("locations.id", ondelete="SET NULL")` on `capture_sessions.location_id` and `unit_setup_sessions.{room_id,unit_id}`, and `ondelete="CASCADE"` on `label_scan_sessions.container_id` (plus migration).
- Effort: S

### DI-11 SQLite drops non-UTC timezone offsets on write and mixes ISO `+00:00` with space-separated naive timestamps
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - [migrations.py:83](file:///d:/inventory/app/db/migrations.py#L83): `_migration_004_location_photos` inserts `datetime.now(timezone.utc).isoformat()` (uses `T` and `+00:00`), and leaves `thumbnail_path=None` even if a matching `_thumb.webp` exists. Meanwhile SQLAlchemy writes space-separated naive UTC (`'2026-12-27 18:13:53.596472'`).
  - Repro (`di_migrations_and_tx_tests.py` M6):
    - In SQLite string comparison, `'T'` (ASCII 84) > `' '` (ASCII 32), so `'2026-12-27T10:00:00+00:00'` sorted **before** `'2026-12-27 12:00:00.000000'` in `list_page(last_seen_desc)`.
    - Storing an aware `+05:30` datetime (`15:30+05:30` = `10:00Z`) via SQLAlchemy on SQLite wrote raw `'2026-12-27 15:30:00.000000'` (silently dropping the offset without converting to UTC), which [common.py:10-14](file:///d:/inventory/app/schemas/common.py#L10-L14) (`_as_utc`) then labels as UTC.
  - Note: live API writes currently pass `datetime.now(timezone.utc)` (`API_RETURNED_TZ: 2026-12-27T18:13:53.596472Z`, raw `'2026-12-27 18:13:53.596472'`), so this is not actively triggered via current JSON endpoints.
- Impact: Latent ordering/timezone bug if any future import, migration, or script inserts offset-aware datetimes or ISO `T` strings into timestamp columns used by cursor pagination.
- Confidence: High
- Recommended fix: Add a SQLAlchemy `TypeDecorator` (`UTCDateTimeType`) that normalizes any aware datetime to UTC and stores a single canonical format on SQLite (matching SQLAlchemy's space-separated naive UTC format), and normalize `_migration_004_location_photos`'s timestamp format.
- Effort: S

### DI-12 No DB-level `CHECK` constraints, plus minor API validation gaps
- Severity: Low
- Status: CONFIRMED
- Evidence:
  - Live `sqlite_master` check (`di_live_tests.py` §1): `has_CHECK=False` across all 11 tables.
  - Repro (`di_migrations_and_tx_tests.py` M4): direct SQL accepted `items.quantity=-999`, `items.status='totally_invalid_status'`, `locations.grid_rows=-5`, and overlapping spans.
  - Live API checks:
    - `POST /api/v1/locations` with `parent_id=null, grid_row=1` (missing `grid_col`) returned `201` because [location_service.py:241-244](file:///d:/inventory/app/services/location_service.py#L241-L244) only validates paired coords when `parent is not None`.
    - `PUT /api/v1/locations/{id}/grid` with a `slot.id` belonging to a *different* container ([location_service.py:792](file:///d:/inventory/app/services/location_service.py#L792)) silently ignored the foreign ID and created a brand-new slot (`FOREIGN_SLOT_ID_SENT: 337` → created `338`).
  - Positive API validation checks: `label` len 41 → `422`, bad `location_type` → `422`, `quantity=-1` → `422`, bad `status` → `422`, whitespace `name` → `422`, `parent_id=self` → `400`, child `grid_row` without `grid_col` → `400`.
- Impact: Any manual SQL repair or future internal writer bypassing Pydantic can persist invalid enum/negative values; API callers passing a wrong-container `slot.id` silently duplicate slots instead of getting `400`/`404`.
- Confidence: High
- Recommended fix: Add `CheckConstraint`s for `quantity >= 0`, `status`, `location_type`, `grid_rows`/`grid_cols`/`grid_row`/`grid_col`/`grid_row_span`/`grid_col_span >= 1` (via SQLite batch table migration); validate paired `grid_row`/`grid_col` in `LocationBase` schema regardless of `parent_id`; reject foreign `slot.id` in `save_grid_layout` with `400`/`404`.
- Effort: S–M

### DI-13 `_migration_001_initial_schema` uses live ORM metadata instead of frozen DDL
- Severity: Info
- Status: CONFIRMED
- Evidence: [migrations.py](file:///d:/inventory/app/db/migrations.py#L18-L19) calls `Base.metadata.create_all(bind=conn)`.
- Impact: Fresh installs get all current columns at v1 (harmless because later migrations check column existence), and running `MIGRATIONS[:k]` does not simulate historical schemas; future schema changes that remove/rename columns must be carefully tested against authentic pre-migration snapshots.
- Confidence: High
- Recommended fix: Keep an explicit historical fixture DB in `tests/` (pre-v3/v6/v11) for upgrade regression testing; no immediate rewrite required.
- Effort: S

## Verified positives
- **SQLite PRAGMAs**: `foreign_keys=ON`, `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=5000` enforced on every connection ([database.py:19-28](file:///d:/inventory/app/core/database.py#L19-L28)).
- **Transactional migrations & idempotency**: mid-way DDL failure inside `run_migrations()` rolled back cleanly (`PARTIAL_TABLE_LEAKED: False`, `AFTER_FAILURE_TABLES: []`), and re-running `run_migrations()` on v13 is idempotent.
- **WAL hot backup integrity**: `backup_service` `.backup()` captured uncheckpointed WAL pages (`WAL_SIZE=3559712`, marker item verified inside backup).
- **Shared photo protection**: deleting a shelf whose photo was shared with an item kept the disk file (`SHARED_PHOTO_EXISTS_ON_DISK: True`) while deleting an unshared drawer photo (`UNSHARED_PHOTO_EXISTS_ON_DISK: False`).
- **Single-process grid concurrency**: 8 concurrent `ensure_grid_slot` calls on the same cell created 1 slot (`1× 201`, `7× 200`); 8 overlapping-span calls returned 1 slot; 8 interleaved `move`/`save` calls all returned `200`.

## Could not check
- **PostgreSQL compatibility**: no Postgres instance in scope; only SQLite behavior was executed.
- **Cross-process race under real dual-uvicorn production config**: only tested via two Python subprocesses sharing a scratch SQLite DB.
- **Production DB migration history / legacy duplicates**: strictly prohibited from opening `d:\inventory\data\inventory.db`, so whether prod has `uq_locations_parent_grid_pos` or any orphaned files/rows was not checked.
- **Actual disk-full / power-loss / antivirus file-lock behavior** on Windows during `os.replace` or `db.commit()`.
- **`unit_setup_service` and `label_scan_service` concurrent multi-step races** (only inspected code; focused live harness on grid ensure/move/save, item PATCH, and bulk create).
- **All `after_commit` / `after_rollback` failure modes** during concurrent photo uploads + orphan sweeps.

## Redesign signal
No architectural rewrite is required. Every finding is fixable with targeted, incremental changes:
- DI-01, DI-08, DI-09, DI-10, DI-11, DI-12 are small, localized fixes.
- DI-02 (commit before HTTP response), DI-03 (restore script + docs + off-host guidance), DI-04 (optimistic locking), DI-05 (idempotency keys), DI-06 (transaction ownership at API layer), and DI-07 (`BEGIN IMMEDIATE` for SQLite grid writes) are clean incremental refactors on the existing FastAPI + SQLAlchemy + SQLite stack.
- SQLite remains a good fit for this single-household deployment; moving to PostgreSQL is unnecessary unless multi-host/multi-worker concurrency becomes a requirement.
