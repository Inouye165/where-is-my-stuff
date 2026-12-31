# WIMS Phase 10 Audit Remediation Status (Authoritative)

> Generated automatically from `audit/manifest.json` via `python audit/reconcile_audit.py --write`.
> Do not hand-edit counts — update `audit/manifest.json` and regenerate.

**Total original findings reconciled:** `105`  
**Last updated:** `2026-12-31`  
**Target branch:** `fix/phase10-batch3-integrity-security-perf`  

## Summary by Disposition

| Disposition | Count | Meaning |
|---|---:|---|
| `resolved` | 42 | Complete in code and verified by automated/runtime checks |
| `partially_resolved` | 14 | Meaningful fix landed, but specific sub-items or host/verification work remain |
| `open_engineering` | 21 | Engineering defect/work not yet completed |
| `open_manual_host` | 1 | Requires host owner action outside the repo (ACL, firewall, credentials, Tailscale, off-disk backup) |
| `needs_verification` | 4 | Code implemented, pending specific runtime/hardware/CI verification |
| `deferred` | 15 | Intentionally deferred to a later batch or future multi-tenant scope |
| `informational` | 8 | Informational note / reviewed baseline, not an active defect |
| **Total** | **105** | |

## Summary by Current Severity

| Severity | All 105 Findings | Not Yet Resolved / Info |
|---|---:|---:|
| **Critical** | 0 | 0 |
| **High** | 16 | 8 |
| **Medium** | 43 | 25 |
| **Low** | 38 | 22 |
| **Info** | 8 | 0 |

## Summary by Assigned Batch

| Batch | Count |
|---|---:|
| `baseline` | 1 |
| `batch-1` | 38 |
| `batch-2` | 22 |
| `batch-3` | 26 |
| `batch-4` | 16 |
| `host-manual` | 1 |
| `saas-deferred` | 1 |

## Complete Finding-by-Finding Register (105 Findings)

| ID | Orig Sev | Cur Sev | Area | Disposition | Batch | Regression Tests | Remaining Work |
|---|---|---|---|---|---|---|---|
| `DI-01` | High | High | data-integrity | `resolved` | `batch-1` | `test_audit_remediation.py::test_patch_location_null_cover_preserves_other_gallery_photos`, `test_phase10_batch2.py::test_b1_1_location_cover_photo_replacement_cleans_up_old_file` | None |
| `DI-02` | High | High | data-integrity | `resolved` | `batch-1` | `test_phase10_batch2.py::test_di02_commit_failure_surfaces_server_error_instead_of_201` | None |
| `DI-03` | High | High | data-integrity | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_default_backup_api_creates_full_zip_and_restore_verifies`, `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip` | Manual host task: configure off-disk/off-device backup copy and quarterly restore drill. |
| `DOC-01` | High | High | documentation | `resolved` | `batch-1` | `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip` | None |
| `PERF-01` | High | High | performance | `deferred` | `batch-4` | — | Replace eager loadAllData() with incremental cache updates & server pagination (Batch 4). |
| `PERF-02` | High | High | performance | `open_engineering` | `batch-3` | — | Eliminate double Pydantic dump/validation in _assemble_tree_map (Batch 3). |
| `PERF-03` | High | High | performance | `deferred` | `batch-4` | — | Implement SQLite FTS5 & Postgres tsvector search (Batch 4). |
| `REL-01` | High | High | reliability-ops | `partially_resolved` | `batch-1` | `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip` | Manual host task: copy data/backups/ off-disk/off-device periodically. |
| `SAF-01` | Critical | High | safety | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_clean_and_rebuild_script_refuses_without_guards` | Manual host task: delete clean_and_rebuild_db.py from repo root if no longer needed. |
| `SAF-02` | High | High | safety | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | Optional enhancement: soft-delete / 30-day trash (deferred; hard delete remains). |
| `SAF-03` | High | High | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SAF-04` | High | High | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SEC-02` | High | High | security-privacy | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_auth_login_and_bearer_header_share_single_rate_limit_bucket`, `test_audit_remediation.py::test_logout_does_not_consume_login_rate_limit` | Manual host task: replace 4-digit WIMS_ACCESS_PIN with 16+ char passphrase; add startup short-PIN warning (Batch 3). |
| `UX-01` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-02` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-03` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `DI-04` | Medium | Medium | data-integrity | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_item_patch_optimistic_concurrency_conflict`, `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | Optional API enhancement: HTTP ETag/If-Match & atomic quantity delta endpoint for non-UI clients. |
| `DI-05` | Medium | Medium | data-integrity | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | Optional backend enhancement: server-side Idempotency-Key header for POST /items/bulk. |
| `DI-09` | Medium | Medium | data-integrity | `resolved` | `batch-1` | `test_audit_remediation.py::test_location_delete_records_path_and_grid_preserves_unplaced_shelf` | None |
| `DOC-02` | High | Medium | documentation | `resolved` | `batch-2` | — | None |
| `DOC-03` | Medium | Medium | documentation | `resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | None |
| `DOC-04` | Medium | Medium | documentation | `open_engineering` | `batch-3` | — | Add concise day-to-day ops, Windows Task Scheduler, and upgrade/rollback runbook (Batch 3). |
| `DOC-05` | Medium | Medium | documentation | `partially_resolved` | `batch-1` | — | Update ARCHITECTURE.md for Batch 3 schema v14, middleware, and rate limits. |
| `DOC-06` | Medium | Medium | documentation | `deferred` | `batch-4` | — | Add Pydantic response schemas, securitySchemes, and route docstrings (Batch 4). |
| `ARCH-01` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Break core -> services -> main inversion (Batch 4). |
| `ARCH-02` | Medium | Medium | modularity-architecture | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | Defer remaining import-time side effects & dynamic derived Settings paths (Batch 4). |
| `ARCH-03` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Consolidate AI provider client (Batch 4). |
| `ARCH-04` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Untangle JS circular dependencies (Batch 4). |
| `ARCH-05` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Split oversized modules incrementally (Batch 4). |
| `ARCH-06` | Medium | Medium | modularity-architecture | `open_engineering` | `batch-3` | — | Resolve db.commit() ownership in Batch 3; decide repository convention in Batch 4. |
| `PERF-04` | Medium | Medium | performance | `open_engineering` | `batch-3` | — | Implement selective GZip, Cache-Control, SW upgrade coherence & unsaved-input banner (Batch 3). |
| `PERF-05` | Medium | Medium | performance | `deferred` | `batch-4` | — | Paginate catalog view & debounce search input (Batch 4). |
| `PERF-06` | Medium | Medium | performance | `open_engineering` | `batch-3` | — | Add compact breadcrumb flag & omit empty location_photos when include_photos=false (Batch 3). |
| `PERF-07` | Medium | Medium | performance | `open_engineering` | `batch-3` | — | Expose item_thumbnail & use thumbnails in inventory/search cards with fallback (Batch 3). |
| `REL-02` | Medium | Medium | reliability-ops | `resolved` | `batch-1` | `test_audit_remediation.py::test_hot_backup_cleans_tmp_on_enospc_and_records_status` | None |
| `REL-03` | Medium | Medium | reliability-ops | `open_engineering` | `batch-3` | — | Add scripts/install_windows_task.ps1 with -DryRun and document auto-restart (Batch 3). |
| `REL-04` | Medium | Medium | reliability-ops | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `REL-05` | Medium | Medium | reliability-ops | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_di08_di12_rel05_and_saf11_hardening` | Document rollback as restoring pre-migration backup (forward-only by design; Batch 3 docs). |
| `REL-06` | Medium | Medium | reliability-ops | `resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | None |
| `SAF-05` | Medium | Medium | safety | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `SAF-06` | Medium | Medium | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_vision_parse_caps_items_qty_and_validates_schema` | None |
| `SAF-08` | Medium | Medium | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SAF-10` | Medium | Medium | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SEC-01` | High | Medium | security-privacy | `open_manual_host` | `host-manual` | — | Manual host task: restrict NTFS ACL on logs/ to Administrators/SYSTEM/owner and archive/delete pre-Nov-30 logs/wims.log. |
| `SEC-05` | Medium | Medium | security-privacy | `resolved` | `batch-2` | `test_phase10_batch2.py::test_sec05_session_photo_cap_and_max_lifetime_cap` | None |
| `TEST-01` | High | Medium | tests | `resolved` | `batch-1` | `test_audit_remediation.py::test_legacy_populated_pre_v4_db_upgrades_to_v13` | None |
| `TEST-02` | Medium | Medium | tests | `resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | None |
| `TEST-03` | Medium | Medium | tests | `open_engineering` | `batch-3` | — | Add direct Node tests for 8 JS modules, fix vacuous inline-handler check, and run Chromium E2E verification (Batch 3). |
| `TEST-04` | Medium | Medium | tests | `resolved` | `batch-2` | — | None |
| `TEST-05` | Medium | Medium | tests | `open_engineering` | `batch-3` | — | Add operational runtime path tests in Batch 3. |
| `TEST-06` | Medium | Medium | tests | `open_engineering` | `batch-3` | — | Add branch coverage tests for label_scan, vision, item_bundle, document_workflow (Batch 3). |
| `UX-04` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-05` | Medium | Medium | usability-a11y | `needs_verification` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | Verify rendered bounding-box dimensions in Chromium (Batch 3). |
| `UX-06` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-07` | Medium | Medium | usability-a11y | `needs_verification` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | Verify Document Studio keyboard controls in Chromium (Batch 3). |
| `UX-08` | Medium | Medium | usability-a11y | `needs_verification` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | Verify pagination semantics and menu/tab arrow-key nav in Chromium (Batch 3). |
| `UX-09` | Medium | Medium | usability-a11y | `needs_verification` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | Verify accessible heading hierarchy in Chromium (Batch 3). |
| `UX-10` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-11` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `DI-06` | Medium | Low | data-integrity | `open_engineering` | `batch-3` | — | Move commit ownership out of location_service and isolate async/cross-request writes (Batch 3). |
| `DI-07` | Medium | Low | data-integrity | `open_engineering` | `batch-3` | — | Add BEGIN IMMEDIATE / pg_advisory_xact_lock write lock helper and 2-process test (Batch 3). |
| `DI-08` | Medium | Low | data-integrity | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_di08_di12_rel05_and_saf11_hardening` | Optional enhancement: surface missing-index flag in /api/v1/health. |
| `DI-10` | Low | Low | data-integrity | `open_engineering` | `batch-3` | — | Add FKs on models + migration v14 table rebuild with dangling-row cleanup (Batch 3). |
| `DI-11` | Low | Low | data-integrity | `open_engineering` | `batch-3` | — | Add UTCDateTimeType TypeDecorator & normalize legacy timestamps in v14 (Batch 3). |
| `DI-12` | Low | Low | data-integrity | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_di08_di12_rel05_and_saf11_hardening` | Optional DB hardening: SQLite CHECK constraints via batch rebuild (Batch 4). |
| `DOC-07` | Low | Low | documentation | `open_engineering` | `batch-3` | — | Sync AGENTS.md counts, Tailscale binding guidance, and ORM wording (Batch 3). |
| `DOC-08` | Low | Low | documentation | `open_engineering` | `batch-3` | — | Clarify dated snapshot / auth-gated uploads / git-ignored seed scripts (Batch 3). |
| `DOC-09` | Low | Low | documentation | `open_engineering` | `batch-3` | — | Update README.md in Batch 3. |
| `DOC-10` | Low | Low | documentation | `resolved` | `batch-2` | `test_phase10_batch2.py::test_rel09_and_doc10_runner_port_precheck_and_loopback_banner` | None |
| `ARCH-07` | Low | Low | modularity-architecture | `deferred` | `batch-4` | — | Consolidate helpers in Batch 4. |
| `ARCH-08` | Low | Low | modularity-architecture | `deferred` | `batch-4` | — | Share utilities across handoff pages in Batch 4. |
| `ARCH-09` | Low | Low | modularity-architecture | `deferred` | `batch-4` | — | Remove unnecessary window globals in Batch 4. |
| `ARCH-10` | Low | Low | modularity-architecture | `deferred` | `batch-4` | — | Prune verified dead code in Batch 4. |
| `PERF-08` | Low | Low | performance | `deferred` | `batch-4` | — | Index hygiene & row-value cursor seek in Batch 4. |
| `PERF-09` | Low | Low | performance | `deferred` | `batch-4` | — | Optimize PIN middleware & polling backoff in Batch 4. |
| `REL-07` | Low | Low | reliability-ops | `resolved` | `batch-1` | `test_phase10_batch2.py::test_rel09_and_doc10_runner_port_precheck_and_loopback_banner` | None |
| `REL-08` | Low | Low | reliability-ops | `resolved` | `batch-2` | `test_phase10_batch2.py::test_rel08_health_checks_latest_schema_version_and_upload_subdirs` | None |
| `REL-09` | Low | Low | reliability-ops | `resolved` | `batch-2` | `test_phase10_batch2.py::test_rel09_and_doc10_runner_port_precheck_and_loopback_banner` | None |
| `REL-10` | Low | Low | reliability-ops | `resolved` | `batch-2` | `test_phase10_batch2.py::test_rel10_migration_lock_preserves_live_pid_and_evicts_dead_pid` | None |
| `REL-11` | Low | Low | reliability-ops | `resolved` | `batch-2` | `test_phase10_batch2.py::test_rel11_photo_search_surfaces_vision_error_and_lookup_retries` | None |
| `SAF-07` | Medium | Low | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_hot_backup_cleans_tmp_on_enospc_and_records_status`, `test_audit_remediation.py::test_photo_upload_returns_507_on_enospc`, `test_phase10_batch2.py::test_b1_3_enospc_returns_507_across_all_photo_service_writers` | None |
| `SAF-09` | Medium | Low | safety | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `SAF-11` | Low | Low | safety | `resolved` | `batch-2` | `test_audit_remediation.py::test_vision_parse_caps_items_qty_and_validates_schema`, `test_phase10_batch2.py::test_di08_di12_rel05_and_saf11_hardening` | None |
| `SAF-12` | Low | Low | safety | `partially_resolved` | `batch-1` | `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip` | Optional: clarify or unify per-type (.db vs .zip) retention pruning. |
| `SAF-13` | Low | Low | safety | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `SAF-14` | Low | Low | safety | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `SEC-03` | Medium | Low | security-privacy | `open_engineering` | `batch-3` | — | Validate proxy IPs & align X-Forwarded-Proto last-hop parsing (Batch 3). |
| `SEC-04` | Medium | Low | security-privacy | `resolved` | `batch-1` | `test_audit_remediation.py::test_non_ascii_pin_returns_401_not_500` | None |
| `SEC-06` | Medium | Low | security-privacy | `deferred` | `saas-deferred` | — | Multi-tenant SaaS ownership/RBAC explicitly deferred. |
| `SEC-07` | Low | Low | security-privacy | `open_engineering` | `batch-3` | — | Tighten CSRF checks for cookie-authenticated mutations (Batch 3). |
| `SEC-08` | Low | Low | security-privacy | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_logout_does_not_consume_login_rate_limit` | Apply rate-limit policy across remaining 44/86 OpenAPI operations (Batch 3). |
| `SEC-09` | Low | Low | security-privacy | `open_engineering` | `batch-3` | — | Add CSP on docs, HSTS on HTTPS, Host check on network-info, pin *.ts.net to PUBLIC_BASE_URL (Batch 3). |
| `TEST-07` | Low | Low | tests | `resolved` | `batch-2` | — | None |
| `TEST-08` | Low | Low | tests | `open_engineering` | `batch-3` | — | Consolidate node --check, add slow marker & WAL concurrency tests (Batch 3); split test_regression.py later. |
| `UX-12` | Low | Low | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-13` | Low | Low | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-14` | Low | Low | usability-a11y | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `DI-13` | Info | Info | data-integrity | `informational` | `batch-3` | `test_audit_remediation.py::test_legacy_populated_pre_v4_db_upgrades_to_v13` | None |
| `DOC-11` | Info | Info | documentation | `informational` | `batch-4` | — | None |
| `ARCH-11` | Info | Info | modularity-architecture | `informational` | `batch-4` | — | None |
| `PERF-10` | Info | Info | performance | `informational` | `batch-3` | — | None |
| `REL-12` | Info | Info | reliability-ops | `informational` | `baseline` | — | None |
| `SAF-15` | Info | Info | safety | `informational` | `batch-3` | — | None |
| `SEC-10` | Info | Info | security-privacy | `informational` | `batch-3` | — | Upgrade pillow once >=13.1.0 is published on PyPI. |
| `TEST-09` | Info | Info | tests | `informational` | `batch-3` | — | None |
