# WIMS Phase 10 Audit Remediation Status (Authoritative)

> Generated automatically from `audit/manifest.json` via `python audit/reconcile_audit.py --write`.
> Do not hand-edit counts — update `audit/manifest.json` and regenerate.

**Total original findings reconciled:** `105`  
**Last updated:** `2026-12-31`  
**Target branch:** `fix/phase10-batch3b-verification-isolation`  

## Summary by Disposition

| Disposition | Count | Meaning |
|---|---:|---|
| `resolved` | 66 | Complete in code and verified by automated/runtime checks |
| `partially_resolved` | 20 | Meaningful fix landed, but specific sub-items or host/verification work remain |
| `open_engineering` | 0 | Engineering defect/work not yet completed |
| `open_manual_host` | 1 | Requires host owner action outside the repo (ACL, firewall, credentials, Tailscale, off-disk backup) |
| `needs_verification` | 0 | Code implemented, pending specific runtime/hardware/CI verification |
| `deferred` | 10 | Intentionally deferred to a later batch or future multi-tenant scope |
| `informational` | 8 | Informational note / reviewed baseline, not an active defect |
| **Total** | **105** | |

## Summary by Current Severity

| Severity | All 105 Findings | Not Yet Resolved / Info |
|---|---:|---:|
| **Critical** | 0 | 0 |
| **High** | 16 | 6 |
| **Medium** | 43 | 15 |
| **Low** | 38 | 10 |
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
| `DI-03` | High | High | data-integrity | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_default_backup_api_creates_full_zip_and_restore_verifies`, `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip`, `test_phase10_batch3b_backup_drill.py::test_full_isolated_backup_restore_drill_and_app_boot`, `test_phase10_batch3b_backup_drill.py::test_backup_fault_simulations_unavailable_crc_symlink_extra_and_sha` | Manual host task: configure off-disk/off-device backup copy and quarterly restore drill. |
| `DOC-01` | High | High | documentation | `resolved` | `batch-1` | `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip` | None |
| `PERF-01` | High | High | performance | `resolved` | `batch-4` | `test_phase10_batch4_scoped_state.py::test_perf01_scoped_bootstrap_incremental_counts_and_coalescing`, `test_e2e_batch4_scaling.py::test_e2e_batch4_scoped_load_zero_reload_edit_and_catalog_pagination`, `test_e2e_batch4_scaling.py::test_e2e_batch4_expired_session_clears_state_and_prompts_pin` | None |
| `PERF-02` | High | High | performance | `resolved` | `batch-3` | `test_phase10_batch3_perf.py::test_perf02_and_perf06_locations_tree_and_items_page_compact_mode` | None |
| `PERF-03` | High | High | performance | `partially_resolved` | `batch-4` | `test_phase10_batch4_search.py::test_perf03_representative_inventory_and_substring_searches`, `test_phase10_batch4_search.py::test_perf03_fts5_special_characters_and_injection_safe`, `test_phase10_batch4_search.py::test_perf03_fts5_trigger_sync_and_index_rebuild_recovery`, `test_phase10_batch4_search.py::test_perf03_backup_restore_remains_searchable`, `test_phase10_batch4_search.py::test_perf03_pg_tsquery_compound_grouping_and_unicode_punctuation`, `test_phase10_batch4_search.py::test_perf03_fts5_limit_saturation_still_includes_descendant_location_match`, `test_postgres_integration.py::test_postgres_utc_datetime_and_advisory_lock_and_fk_enforcement` | Catalog GET /api/v1/items/page?q= still uses ILIKE rather than FTS5/GIN; non-saturated/miss queries run ILIKE fallback to preserve internal substring hits ('4056' -> 'TP4056'). Trigram/FTS-backed catalog q= deferred as optional follow-up. |
| `REL-01` | High | High | reliability-ops | `partially_resolved` | `batch-1` | `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip`, `test_phase10_batch3b_backup_drill.py::test_full_isolated_backup_restore_drill_and_app_boot`, `test_phase10_batch3b_backup_drill.py::test_backup_fault_simulations_unavailable_crc_symlink_extra_and_sha` | Manual host task: copy data/backups/ off-disk/off-device periodically. |
| `SAF-01` | Critical | High | safety | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_clean_and_rebuild_script_refuses_without_guards` | Manual host task: delete clean_and_rebuild_db.py from repo root if no longer needed. |
| `SAF-02` | High | High | safety | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | Optional enhancement: implement 30-day soft-delete/trash per audit/SOFT_DELETE_DESIGN.md after PERF-01. |
| `SAF-03` | High | High | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SAF-04` | High | High | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SEC-02` | High | High | security-privacy | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_auth_login_and_bearer_header_share_single_rate_limit_bucket`, `test_audit_remediation.py::test_logout_does_not_consume_login_rate_limit`, `test_phase10_batch3_security.py::test_sec02_startup_warns_on_short_pin` | Manual host task: replace 4-digit WIMS_ACCESS_PIN in .env with a 16+ character passphrase. |
| `UX-01` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-02` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-03` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `DI-04` | Medium | Medium | data-integrity | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_item_patch_optimistic_concurrency_conflict`, `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | Optional API enhancement: HTTP ETag/If-Match & atomic quantity delta endpoint for non-UI clients. |
| `DI-05` | Medium | Medium | data-integrity | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | Optional backend enhancement: server-side Idempotency-Key header for POST /items/bulk. |
| `DI-09` | Medium | Medium | data-integrity | `resolved` | `batch-1` | `test_audit_remediation.py::test_location_delete_records_path_and_grid_preserves_unplaced_shelf` | None |
| `DOC-02` | High | Medium | documentation | `resolved` | `batch-2` | — | None |
| `DOC-03` | Medium | Medium | documentation | `resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | None |
| `DOC-04` | Medium | Medium | documentation | `resolved` | `batch-3` | — | None |
| `DOC-05` | Medium | Medium | documentation | `resolved` | `batch-1` | — | None |
| `DOC-06` | Medium | Medium | documentation | `deferred` | `batch-4` | — | Add richer Pydantic response/error schemas, binary schemas, and route docstrings (Batch 4). |
| `ARCH-01` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Break core -> services -> main inversion (Batch 4). |
| `ARCH-02` | Medium | Medium | modularity-architecture | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | Defer remaining import-time side effects & dynamic derived Settings paths (Batch 4). |
| `ARCH-03` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Consolidate AI provider client (Batch 4). |
| `ARCH-04` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Untangle JS circular dependencies (Batch 4). |
| `ARCH-05` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Split oversized modules incrementally (Batch 4). |
| `ARCH-06` | Medium | Medium | modularity-architecture | `partially_resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di06_location_service_does_not_commit_caller_pending_writes`, `test_phase10_batch4_search.py::test_perf03_fts5_trigger_sync_and_index_rebuild_recovery` | Broader repository-vs-service query convention cleanup remains for future modularity work. |
| `PERF-04` | Medium | Medium | performance | `resolved` | `batch-3` | `test_phase10_batch3_perf.py::test_perf04_selective_gzip_cache_control_and_asset_version`, `test_phase10_batch3_perf.py::test_perf04_sw_and_app_update_banner_preserve_unsaved_input`, `test_e2e_sw_upgrade.py::test_perf04_sw_upgrade_v75_to_v76_preserves_unsaved_input` | None |
| `PERF-05` | Medium | Medium | performance | `resolved` | `batch-4` | `test_phase10_batch4_pagination_and_auth.py::test_perf05_summary_endpoint_and_paginated_filters`, `test_phase10_batch4_scoped_state.py::test_perf05_catalog_cursor_stack_and_stale_response_rejection`, `test_e2e_batch4_scaling.py::test_e2e_batch4_scoped_load_zero_reload_edit_and_catalog_pagination` | None |
| `PERF-06` | Medium | Medium | performance | `resolved` | `batch-3` | `test_phase10_batch3_perf.py::test_perf02_and_perf06_locations_tree_and_items_page_compact_mode` | None |
| `PERF-07` | Medium | Medium | performance | `resolved` | `batch-3` | `test_phase10_batch3_perf.py::test_perf07_item_thumbnail_exposed_with_safe_fallback` | None |
| `REL-02` | Medium | Medium | reliability-ops | `resolved` | `batch-1` | `test_audit_remediation.py::test_hot_backup_cleans_tmp_on_enospc_and_records_status` | None |
| `REL-03` | Medium | Medium | reliability-ops | `resolved` | `batch-3` | `test_phase10_batch3_reliability.py::test_rel03_windows_task_script_dry_run` | None |
| `REL-04` | Medium | Medium | reliability-ops | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `REL-05` | Medium | Medium | reliability-ops | `resolved` | `batch-2` | `test_phase10_batch2.py::test_di08_di12_rel05_and_saf11_hardening` | None |
| `REL-06` | Medium | Medium | reliability-ops | `resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | None |
| `SAF-05` | Medium | Medium | safety | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `SAF-06` | Medium | Medium | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_vision_parse_caps_items_qty_and_validates_schema` | None |
| `SAF-08` | Medium | Medium | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SAF-10` | Medium | Medium | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SEC-01` | High | Medium | security-privacy | `open_manual_host` | `host-manual` | — | Manual host task: restrict NTFS ACL on logs/ to Administrators/SYSTEM/owner and archive/delete pre-Nov-30 logs/wims.log. |
| `SEC-05` | Medium | Medium | security-privacy | `resolved` | `batch-2` | `test_phase10_batch2.py::test_sec05_session_photo_cap_and_max_lifetime_cap` | None |
| `TEST-01` | High | Medium | tests | `resolved` | `batch-1` | `test_audit_remediation.py::test_legacy_populated_pre_v4_db_upgrades_to_v13` | None |
| `TEST-02` | Medium | Medium | tests | `resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | None |
| `TEST-03` | Medium | Medium | tests | `partially_resolved` | `batch-3` | `test_phase10_batch3_frontend_modules.py::test_test03_photo_compress_theme_init_and_icons_in_node`, `test_phase10_batch3_frontend_modules.py::test_test03_standalone_and_wizard_js_modules_load_cleanly_in_node`, `test_e2e_browser.py::test_e2e_full_inventory_workflow_and_persistence`, `test_e2e_browser.py::test_e2e_pin_auth_login_and_logout` | Expand UI delete-confirm & /#/item/999999 flows; perform manual physical iPhone Safari acceptance checklist. |
| `TEST-04` | Medium | Medium | tests | `resolved` | `batch-2` | — | None |
| `TEST-05` | Medium | Medium | tests | `resolved` | `batch-3` | `test_phase10_batch3_reliability.py::test_test05_get_db_commits_and_rolls_back_on_error`, `test_phase10_batch3_reliability.py::test_test05_tls_cert_generation_reuse_and_san_regeneration`, `test_phase10_batch3_reliability.py::test_test05_restore_and_boot_create_app`, `test_phase10_batch3_reliability.py::test_test05_auto_backup_loop_invoked_on_lifespan`, `test_phase10_batch3_reliability.py::test_test05_run_prebind_check_detects_busy_port` | None |
| `TEST-06` | Medium | Medium | tests | `resolved` | `batch-3` | `test_phase10_batch3_reliability.py::test_test06_label_scan_rapidocr_crop_and_tiled`, `test_phase10_batch3_reliability.py::test_test06_vision_pdf_and_bundle_cloud_error_branches`, `test_phase10_batch3_reliability.py::test_test06_document_workflow_scanned_pdf_typeset` | None |
| `UX-04` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-05` | Medium | Medium | usability-a11y | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node`, `test_e2e_a11y_mobile.py::test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard` | Add dedicated Chromium touch-target assertions for Grid Designer, Drawer photo strip, and Document Studio crop handles (Batch 4). |
| `UX-06` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-07` | Medium | Medium | usability-a11y | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node`, `test_e2e_a11y_mobile.py::test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard` | Add Chromium test uploading a page to exercise Arrow/Shift+Arrow quad, pan, camera crop, and compare-slider keyboard controls (Batch 4). |
| `UX-08` | Medium | Medium | usability-a11y | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node`, `test_e2e_a11y_mobile.py::test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard` | Seed multi-page spaces in Chromium E2E to test Home pagination <nav>, ArrowUp/Home/End, and [role='tablist'] (Batch 4). |
| `UX-09` | Medium | Medium | usability-a11y | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node`, `test_e2e_a11y_mobile.py::test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard` | Manual physical iPhone Safari / VoiceOver verification and Catalog/Home light-mode automated contrast expansion remain. |
| `UX-10` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-11` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `DI-06` | Medium | Low | data-integrity | `resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di06_location_service_does_not_commit_caller_pending_writes`, `test_phase10_batch3_data_integrity.py::test_di06_fault_injection_rollback_preserves_consistency`, `test_phase10_batch3_data_integrity.py::test_di06_register_user_locked_isolated_from_caller_tx` | None |
| `DI-07` | Medium | Low | data-integrity | `resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di07_cross_process_overlapping_grid_slots_blocked`, `test_phase10_batch3_data_integrity.py::test_di07_acquire_write_lock_supports_connection_bind_and_translates_busy` | None |
| `DI-08` | Medium | Low | data-integrity | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_di08_di12_rel05_and_saf11_hardening` | Optional enhancement: surface missing-index flag in /api/v1/health. |
| `DI-10` | Low | Low | data-integrity | `resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di10_session_tables_enforce_foreign_keys_fresh_and_v13_upgrade` | None |
| `DI-11` | Low | Low | data-integrity | `resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di11_utc_datetime_normalizes_non_utc_offsets_and_sorts_canonically`, `test_phase10_batch3_data_integrity.py::test_di11_v14_normalizes_negative_offsets_and_missing_microseconds` | None |
| `DI-12` | Low | Low | data-integrity | `partially_resolved` | `batch-2` | `test_phase10_batch2.py::test_di08_di12_rel05_and_saf11_hardening` | Optional DB hardening: SQLite CHECK constraints via batch rebuild (Batch 4). |
| `DOC-07` | Low | Low | documentation | `resolved` | `batch-3` | — | None |
| `DOC-08` | Low | Low | documentation | `resolved` | `batch-3` | — | None |
| `DOC-09` | Low | Low | documentation | `resolved` | `batch-3` | — | None |
| `DOC-10` | Low | Low | documentation | `resolved` | `batch-2` | `test_phase10_batch2.py::test_rel09_and_doc10_runner_port_precheck_and_loopback_banner` | None |
| `ARCH-07` | Low | Low | modularity-architecture | `deferred` | `batch-4` | — | Consolidate helpers in Batch 4. |
| `ARCH-08` | Low | Low | modularity-architecture | `deferred` | `batch-4` | — | Share utilities across handoff pages in Batch 4. |
| `ARCH-09` | Low | Low | modularity-architecture | `deferred` | `batch-4` | — | Remove unnecessary window globals in Batch 4. |
| `ARCH-10` | Low | Low | modularity-architecture | `deferred` | `batch-4` | — | Prune verified dead code in Batch 4. |
| `PERF-08` | Low | Low | performance | `resolved` | `batch-4` | `test_phase10_batch4_pagination_and_auth.py::test_perf08_explain_query_plan_uses_v15_indexes`, `test_phase10_batch4_pagination_and_auth.py::test_perf05_summary_endpoint_and_paginated_filters` | None |
| `PERF-09` | Low | Low | performance | `resolved` | `batch-4` | `test_phase10_batch4_pagination_and_auth.py::test_perf09_middleware_resolves_identity_once_per_request` | None |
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
| `SEC-03` | Medium | Low | security-privacy | `resolved` | `batch-3` | `test_phase10_batch3_security.py::test_sec03_proxy_ip_validation_and_xfp_last_hop` | None |
| `SEC-04` | Medium | Low | security-privacy | `resolved` | `batch-1` | `test_audit_remediation.py::test_non_ascii_pin_returns_401_not_500` | None |
| `SEC-06` | Medium | Low | security-privacy | `deferred` | `saas-deferred` | — | Multi-tenant SaaS ownership/RBAC explicitly deferred. |
| `SEC-07` | Low | Low | security-privacy | `resolved` | `batch-3` | `test_phase10_batch3_security.py::test_sec07_csrf_cookie_mutation_requires_origin_or_same_origin` | None |
| `SEC-08` | Low | Low | security-privacy | `resolved` | `batch-1` | `test_audit_remediation.py::test_logout_does_not_consume_login_rate_limit`, `test_phase10_batch3_security.py::test_sec08_all_openapi_ops_covered_except_health_and_enforcement` | None |
| `SEC-09` | Low | Low | security-privacy | `resolved` | `batch-3` | `test_phase10_batch3_security.py::test_sec09_docs_csp_hsts_network_info_host_and_tsnet_pinning` | None |
| `TEST-07` | Low | Low | tests | `partially_resolved` | `batch-2` | — | Migrate remaining per-request cookies= calls in test_regression.py and test_tier3_security_foundation.py (Batch 4). |
| `TEST-08` | Low | Low | tests | `partially_resolved` | `batch-3` | `test_phase10_batch3_reliability.py::test_test08_all_js_modules_pass_node_syntax_check`, `test_phase10_batch3_reliability.py::test_test08_wal_concurrent_session_revocation_and_item_updates` | Split test_regression.py by domain and remove redundant node --check loops in older test files (Batch 4). |
| `UX-12` | Low | Low | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-13` | Low | Low | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-14` | Low | Low | usability-a11y | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `DI-13` | Info | Info | data-integrity | `informational` | `batch-3` | `test_audit_remediation.py::test_legacy_populated_pre_v4_db_upgrades_to_v13`, `test_phase10_batch3_data_integrity.py::test_di10_session_tables_enforce_foreign_keys_fresh_and_v13_upgrade` | None |
| `DOC-11` | Info | Info | documentation | `informational` | `batch-4` | — | None |
| `ARCH-11` | Info | Info | modularity-architecture | `informational` | `batch-4` | — | None |
| `PERF-10` | Info | Info | performance | `informational` | `batch-3` | — | None |
| `REL-12` | Info | Info | reliability-ops | `informational` | `baseline` | — | None |
| `SAF-15` | Info | Info | safety | `informational` | `batch-3` | — | None |
| `SEC-10` | Info | Info | security-privacy | `informational` | `batch-3` | — | Upgrade pillow once >=13.1.0 is published on PyPI. |
| `TEST-09` | Info | Info | tests | `informational` | `batch-3` | — | None |
