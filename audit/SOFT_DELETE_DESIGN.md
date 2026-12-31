# SAF-02 Soft-Delete & 30-Day Trash Design Plan (Deferred Architecture)

> Status: **Design Document Only** (no invasive schema change applied in Phase 10 Batch 3B).

## Problem Statement
Item and location deletions in WIMS are currently hard deletes guarded by accessible confirmation dialogs with nested counts (`SAF-02`). While accidental clicks are well-mitigated, a confirmed delete of an item, box, or room cannot be undone inside the app without restoring from a full backup archive (`restore_backup.py`).

## Proposed Minimal Schema Change (SQLite + PostgreSQL Compatible)
Add nullable columns via a forward-only migration (next available version after `v14`):
- `items`: `deleted_at` (`UTCDateTimeType`, indexed, nullable), `deleted_by_user_id` (nullable FK to `users.id` `ON DELETE SET NULL`), `deleted_reason` (nullable `VARCHAR(200)`).
- `locations`: `deleted_at` (`UTCDateTimeType`, indexed, nullable), `deleted_by_user_id` (nullable FK to `users.id` `ON DELETE SET NULL`).
- Keep existing foreign keys (`items.location_id` `SET NULL`, `location_photos`, `item_attachments`) intact so files are **never** unlinked during soft-delete.

## Query & Uniqueness Compatibility
- Default repository/service reads filter `deleted_at IS NULL`.
- Partial unique index on `locations(parent_id, grid_row, grid_col)` must be recreated with `WHERE deleted_at IS NULL AND grid_row IS NOT NULL AND grid_col IS NOT NULL` so soft-deleted drawers do not block new drawers occupying the same grid slot.
- `audit_logs` records `"soft_deleted"` and `"restored"` actions with full location breadcrumb snapshots.

## Retention & Physical Purge Job
- Daily background maintenance (only when `AUTO_BACKUP_ENABLED` / retention is active) purges rows where `deleted_at < utc_now() - 30 days`.
- Physical upload/attachment deletion runs **only** during permanent purge (and checks shared-reference safety across live and trashed rows).

## API & UI Contract
- `DELETE /api/v1/items/{id}` and `DELETE /api/v1/locations/{id}` default to soft-delete; `?permanent=true` requires confirmation (and `admin` role in `accounts` mode).
- `GET /api/v1/trash`, `POST /api/v1/trash/items/{id}/restore`, `POST /api/v1/trash/locations/{id}/restore`, `DELETE /api/v1/trash/{entity}/{id}`.
- `#more-modal` → "Recently Deleted (30 days)" view with single-click Restore and explicit Permanent Delete.

## Rollout & Backup Compatibility
- Forward-only migration with automatic `pre_migration_*.db` hot backup.
- `BackupService` continues capturing both active and soft-deleted rows and their files so restores preserve Trash state.
- Recommended target: **Phase 10 Batch 4 or post-scaling UX batch** once `PERF-01` query scoping lands (so `deleted_at IS NULL` is added consistently across the new paginated query layer).
