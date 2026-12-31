# SAF-02 Soft-Delete & 30-Day Trash Design Plan (Deferred Architecture)

> Status: **Design Document Only** (no invasive schema change applied in Phase 10 Batch 3B).

## Problem Statement
Item and location deletions in WIMS are currently hard deletes guarded by accessible confirmation dialogs with nested counts (`SAF-02`). While accidental clicks are well-mitigated, a confirmed delete of an item, box, or room cannot be undone inside the app without restoring from a full backup archive (`restore_backup.py`).

## Proposed Minimal Schema Change (SQLite + PostgreSQL Compatible)
Add nullable columns via a forward-only migration (next available version after `v14`):
- `items`: `deleted_at` (`UTCDateTimeType`, indexed, nullable), `deleted_by_user_id` (nullable FK to `users.id` `ON DELETE SET NULL`), `deleted_reason` (nullable `VARCHAR(200)`).
- `locations`: `deleted_at` (`UTCDateTimeType`, indexed, nullable), `deleted_by_user_id` (nullable FK to `users.id` `ON DELETE SET NULL`).
- Keep existing foreign keys intact during soft-delete so physical photos and attachments are **never** unlinked while rows live in Trash.

## Hierarchy, Cascade & Restore Invariants
- `locations.parent_id` uses `ON DELETE CASCADE` (with ORM `cascade="all, delete-orphan"` on `children` and `photos`). Soft-deleting a location MUST recursively stamp `deleted_at` on descendant locations (recording a shared `delete_batch_id` or parent timestamp) so child drawers do not become orphaned under a trashed container.
- Displaced items inside a soft-deleted location must either soft-delete together with the batch (recommended default when chosen) or record `deleted_from_location_path` before moving to `parent_id` / unassigned.
- **Restoring a child location** whose parent is still soft-deleted must either restore its ancestor chain or reparent it to top-level unassigned (`parent_id = None`) — never leave a live row beneath a trashed parent.
- **Purging an expired parent** must check that no descendant location or item remains live (or has a newer `deleted_at`).

## Query, Uniqueness, Sessions & Audit Compatibility
- Default repository/service reads filter `deleted_at IS NULL`.
- Partial unique index `uq_locations_parent_grid_pos` MUST preserve its existing `parent_id IS NOT NULL` predicate alongside `deleted_at IS NULL`:
  `WHERE deleted_at IS NULL AND parent_id IS NOT NULL AND grid_row IS NOT NULL AND grid_col IS NOT NULL`.
- **Active sessions:** `capture_sessions.location_id` / `unit_setup_sessions.{room_id,unit_id}` (`SET NULL`) and `label_scan_sessions.container_id` (`CASCADE`): soft-deleting a location should expire/reject new mutations on active QR sessions targeting that location so background phone uploads cannot attach files to a trashed container.
- **Orphan cleanup:** `cleanup-unused-photos` / `cleanup-unused-crops` MUST treat file paths referenced by soft-deleted items and locations as **live references** until permanent purge.
- **`audit_logs` retention:** Because `audit_logs.item_id` is `ON DELETE CASCADE`, permanent purge erases item history unless `audit_logs` is either retained with nullable `item_id` (`SET NULL`) + `item_name_snapshot`, or explicitly documented as purged together with Trash expiry. Record `"soft_deleted"` and `"restored"` actions with full location breadcrumb snapshots.

## Retention & Physical Purge Job
- Daily background maintenance (only when `AUTO_BACKUP_ENABLED` / retention is active) purges rows where `deleted_at < utc_now() - 30 days`.
- Physical upload/attachment deletion runs **only** during permanent purge after verifying zero remaining references across both live and trashed rows.

## API & UI Contract
- `DELETE /api/v1/items/{id}` and `DELETE /api/v1/locations/{id}` default to soft-delete; `?permanent=true` requires confirmation (and `admin` role in `accounts` mode).
- `GET /api/v1/trash`, `POST /api/v1/trash/items/{id}/restore`, `POST /api/v1/trash/locations/{id}/restore`, `DELETE /api/v1/trash/{entity}/{id}`.
- `#more-modal` → "Recently Deleted (30 days)" view with single-click Restore and explicit Permanent Delete.

## Rollout & Backup Compatibility
- Forward-only migration with automatic `pre_migration_*.db` hot backup.
- `BackupService` continues capturing both active and soft-deleted rows and their files so restores preserve Trash state.
- Recommended target: **Phase 10 Batch 4 or post-scaling UX batch** once `PERF-01` query scoping lands (so `deleted_at IS NULL` is added consistently across the new paginated query layer).
