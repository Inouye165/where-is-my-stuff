# WIMS Phase 10 Audit Remediation Status (Authoritative)

> Generated automatically from `audit/manifest.json` via `python audit/reconcile_audit.py --write`.
> Do not hand-edit counts — update `audit/manifest.json` and regenerate.

**Total original findings reconciled:** `105`  
**Last updated:** `2026-12-31`  
**Target branch:** `fix/phase10-batch6-completion-acceptance`  

## Summary by Disposition

| Disposition | Count | Meaning |
|---|---:|---|
| `resolved` | 87 | Complete in code and verified by automated/runtime checks |
| `partially_resolved` | 7 | Meaningful fix landed, but specific sub-items or host/verification work remain |
| `open_engineering` | 0 | Engineering defect/work not yet completed |
| `open_manual_host` | 1 | Requires host owner action outside the repo (ACL, firewall, credentials, Tailscale, off-disk backup) |
| `needs_verification` | 0 | Code implemented, pending specific runtime/hardware/CI verification |
| `deferred` | 2 | Intentionally deferred to a later batch or future multi-tenant scope |
| `informational` | 8 | Informational note / reviewed baseline, not an active defect |
| **Total** | **105** | |

## Summary by Current Severity

| Severity | All 105 Findings | Not Yet Resolved / Info |
|---|---:|---:|
| **Critical** | 0 | 0 |
| **High** | 16 | 4 |
| **Medium** | 43 | 5 |
| **Low** | 38 | 1 |
| **Info** | 8 | 0 |

## Summary by Assigned Batch

| Batch | Count |
|---|---:|
| `Phase 10 Batch 6` | 17 |
| `baseline` | 1 |
| `batch-1` | 33 |
| `batch-2` | 20 |
| `batch-3` | 25 |
| `batch-4` | 7 |
| `host-manual` | 1 |
| `saas-deferred` | 1 |

## Complete Finding-by-Finding Register (105 Findings)

| ID | Orig Sev | Cur Sev | Area | Disposition | Batch | Regression Tests | Remaining Work |
|---|---|---|---|---|---|---|---|
| `DI-01` | High | High | data-integrity | `resolved` | `batch-1` | `test_audit_remediation.py::test_patch_location_null_cover_preserves_other_gallery_photos`, `test_phase10_batch2.py::test_b1_1_location_cover_photo_replacement_cleans_up_old_file` | None |
| `DI-02` | High | High | data-integrity | `resolved` | `batch-1` | `test_phase10_batch2.py::test_di02_commit_failure_surfaces_server_error_instead_of_201` | None |
| `DI-03` | High | High | data-integrity | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_default_backup_api_creates_full_zip_and_restore_verifies`, `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip`, `test_phase10_batch3b_backup_drill.py::test_full_isolated_backup_restore_drill_and_app_boot`, `test_phase10_batch3b_backup_drill.py::test_backup_fault_simulations_unavailable_crc_symlink_extra_and_sha` | Manual host configuration: configure real off-disk/off-device replication of data/backups/ and periodic restore drill (synthetic isolated off-device simulation and full 24-file DR drill passed in Batch 6). |
| `DOC-01` | High | High | documentation | `resolved` | `batch-1` | `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip` | None |
| `PERF-01` | High | High | performance | `resolved` | `batch-4` | `test_phase10_batch4_scoped_state.py::test_perf01_scoped_bootstrap_incremental_counts_and_coalescing`, `test_e2e_batch4_scaling.py::test_e2e_batch4_scoped_load_zero_reload_edit_and_catalog_pagination`, `test_e2e_batch4_scaling.py::test_e2e_batch4_expired_session_clears_state_and_prompts_pin` | None |
| `PERF-02` | High | High | performance | `resolved` | `batch-3` | `test_phase10_batch3_perf.py::test_perf02_and_perf06_locations_tree_and_items_page_compact_mode` | None |
| `PERF-03` | High | High | performance | `resolved` | `Phase 10 Batch 6` | `test_phase10_batch6_search_correctness.py::test_perf03_deterministic_oracle_beyond_2000_noise`, `test_phase10_batch6_search_correctness.py::test_perf03_reviewer_b_midtoken_shorttoken_and_location_saturation`, `test_postgres_integration.py::test_postgres_migrations_v1_to_v14_and_idempotency` | None |
| `REL-01` | High | High | reliability-ops | `partially_resolved` | `batch-1` | `test_phase10_batch2.py::test_b1_2_populated_full_backup_and_restore_roundtrip`, `test_phase10_batch3b_backup_drill.py::test_full_isolated_backup_restore_drill_and_app_boot`, `test_phase10_batch3b_backup_drill.py::test_backup_fault_simulations_unavailable_crc_symlink_extra_and_sha` | Manual host configuration: copy data/backups/ to a real off-disk/off-device destination periodically (application-level backup/verify/DR drill passed in Batch 6). |
| `SAF-01` | Critical | High | safety | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_clean_and_rebuild_script_refuses_without_guards` | Manual host task: delete clean_and_rebuild_db.py from repo root if no longer needed. |
| `SAF-02` | High | High | safety | `resolved` | `Phase 10 Batch 6` | `test_phase10_batch6_trash_and_integrity.py::test_saf02_soft_delete_former_path_missing_loc_and_idempotent_restore`, `test_phase10_batch6_trash_and_integrity.py::test_saf02_shared_attachment_and_photo_preserved_on_permanent_delete`, `test_phase10_batch6_trash_and_integrity.py::test_saf02_retention_purge_expired_only`, `test_phase10_batch6_trash_and_integrity.py::test_saf02_transaction_rollback_and_backup_roundtrip_preserve_trash`, `test_phase10_batch6_trash_and_integrity.py::test_reviewer_a_purge_race_and_adjust_quantity_bounds`, `test_e2e_batch6_trash_and_ux.py::test_e2e_batch6_trash_restore_missing_loc_and_permanent_delete` | None |
| `SAF-03` | High | High | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SAF-04` | High | High | safety | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `SEC-02` | High | High | security-privacy | `partially_resolved` | `batch-1` | `test_audit_remediation.py::test_auth_login_and_bearer_header_share_single_rate_limit_bucket`, `test_audit_remediation.py::test_logout_does_not_consume_login_rate_limit`, `test_phase10_batch3_security.py::test_sec02_startup_warns_on_short_pin` | Manual host task: replace 4-digit WIMS_ACCESS_PIN in .env with a 16+ character passphrase. |
| `UX-01` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-02` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-03` | High | High | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `DI-04` | Medium | Medium | data-integrity | `resolved` | `Phase 10 Batch 6` | `test_phase10_batch6_trash_and_integrity.py::test_di04_etag_if_match_and_atomic_quantity_delta`, `test_phase10_batch6_trash_and_integrity.py::test_di04_nested_location_delete_preserves_containers_and_items` | None |
| `DI-05` | Medium | Medium | data-integrity | `resolved` | `Phase 10 Batch 6` | `test_phase10_batch6_trash_and_integrity.py::test_di05_bulk_create_idempotency_key` | None |
| `DI-09` | Medium | Medium | data-integrity | `resolved` | `batch-1` | `test_audit_remediation.py::test_location_delete_records_path_and_grid_preserves_unplaced_shelf` | None |
| `DOC-02` | High | Medium | documentation | `resolved` | `batch-2` | — | None |
| `DOC-03` | Medium | Medium | documentation | `resolved` | `batch-1` | `test_audit_remediation.py::test_security_logger_propagates_and_follows_log_dir_swap` | None |
| `DOC-04` | Medium | Medium | documentation | `resolved` | `batch-3` | — | None |
| `DOC-05` | Medium | Medium | documentation | `resolved` | `batch-1` | — | None |
| `DOC-06` | Medium | Medium | documentation | `resolved` | `Phase 10 Batch 6` | `test_phase10_batch5_search_and_trash.py::test_batch5_health_di08_and_openapi_doc06` | None |
| `ARCH-01` | Medium | Medium | modularity-architecture | `resolved` | `Phase 10 Batch 6` | `test_architecture_and_security.py::test_arch01_no_core_to_services_inversion_or_sys_modules_main` | None |
| `ARCH-02` | Medium | Medium | modularity-architecture | `resolved` | `Phase 10 Batch 6` | `test_phase10_batch6_backup_and_integrity.py::test_reviewer_e_isolation_guards_and_settings_data_dir_derivation` | None |
| `ARCH-03` | Medium | Medium | modularity-architecture | `resolved` | `Phase 10 Batch 6` | `test_regression_media_and_ai.py::test_location_photo_analysis_fallback`, `test_label_scan.py::test_label_scan_end_to_end_and_closeup_flow` | None |
| `ARCH-04` | Medium | Medium | modularity-architecture | `resolved` | `Phase 10 Batch 6` | `test_architecture_and_security.py::test_arch04_zero_circular_js_es_module_imports` | None |
| `ARCH-05` | Medium | Medium | modularity-architecture | `deferred` | `batch-4` | — | Intentionally deferred non-blocking improvement: split oversized modules (app.css, large view modules) incrementally post-release to avoid unnecessary rewrite risk before release acceptance. Does not block household production use. |
| `ARCH-06` | Medium | Medium | modularity-architecture | `partially_resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di06_location_service_does_not_commit_caller_pending_writes`, `test_phase10_batch4_search.py::test_perf03_fts5_trigger_sync_and_index_rebuild_recovery` | Non-blocking engineering improvement: broader repository-vs-service query convention cleanup remains for incremental future modularity work. Does not block household production use. |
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
| `TEST-03` | Medium | Medium | tests | `partially_resolved` | `batch-3` | `test_phase10_batch3_frontend_modules.py::test_test03_photo_compress_theme_init_and_icons_in_node`, `test_phase10_batch3_frontend_modules.py::test_test03_standalone_and_wizard_js_modules_load_cleanly_in_node`, `test_e2e_browser.py::test_e2e_full_inventory_workflow_and_persistence`, `test_e2e_browser.py::test_e2e_pin_auth_login_and_logout`, `test_e2e_batch6b_webkit_and_ux.py::test_e2e_batch6b_full_workflow_chromium_and_webkit` | Physical-device verification: manual physical iPhone Safari acceptance checklist remains (all automated UI delete-confirm, /#/item/999999, Chromium, and WebKit flows passed in Batch 6B). |
| `TEST-04` | Medium | Medium | tests | `resolved` | `batch-2` | — | None |
| `TEST-05` | Medium | Medium | tests | `resolved` | `batch-3` | `test_phase10_batch3_reliability.py::test_test05_get_db_commits_and_rolls_back_on_error`, `test_phase10_batch3_reliability.py::test_test05_tls_cert_generation_reuse_and_san_regeneration`, `test_phase10_batch3_reliability.py::test_test05_restore_and_boot_create_app`, `test_phase10_batch3_reliability.py::test_test05_auto_backup_loop_invoked_on_lifespan`, `test_phase10_batch3_reliability.py::test_test05_run_prebind_check_detects_busy_port` | None |
| `TEST-06` | Medium | Medium | tests | `resolved` | `batch-3` | `test_phase10_batch3_reliability.py::test_test06_label_scan_rapidocr_crop_and_tiled`, `test_phase10_batch3_reliability.py::test_test06_vision_pdf_and_bundle_cloud_error_branches`, `test_phase10_batch3_reliability.py::test_test06_document_workflow_scanned_pdf_typeset` | None |
| `UX-04` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-05` | Medium | Medium | usability-a11y | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node`, `test_e2e_a11y_mobile.py::test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard`, `test_e2e_batch6b_webkit_and_ux.py::test_e2e_batch6b_ux05_ux07_ux08_grid_drawer_doc_studio_tablist` | None |
| `UX-06` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-07` | Medium | Medium | usability-a11y | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node`, `test_e2e_a11y_mobile.py::test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard`, `test_e2e_batch6_trash_and_ux.py::test_e2e_batch6_doc_studio_keyboard_and_ux05_handles`, `test_e2e_batch6b_webkit_and_ux.py::test_e2e_batch6b_ux05_ux07_ux08_grid_drawer_doc_studio_tablist` | None |
| `UX-08` | Medium | Medium | usability-a11y | `resolved` | `batch-2` | `test_e2e_a11y_mobile.py::test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard`, `test_e2e_batch6_trash_and_ux.py::test_e2e_batch6_trash_restore_missing_loc_and_permanent_delete`, `test_e2e_batch6b_webkit_and_ux.py::test_e2e_batch6b_ux05_ux07_ux08_grid_drawer_doc_studio_tablist` | None |
| `UX-09` | Medium | Medium | usability-a11y | `partially_resolved` | `batch-2` | `test_e2e_a11y_mobile.py::test_e2e_a11y_desktop_mobile_reflow_zoom_and_keyboard`, `test_e2e_batch6b_webkit_and_ux.py::test_e2e_batch6b_full_workflow_chromium_and_webkit` | Physical-device verification: manual physical iPhone Safari / iOS VoiceOver acceptance checklist remains (Playwright WebKit 27.2 emulation passed in Batch 6B). |
| `UX-10` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `UX-11` | Medium | Medium | usability-a11y | `resolved` | `batch-1` | `test_audit_remediation.py::test_frontend_remediation_guards_and_a11y_contracts` | None |
| `DI-06` | Medium | Low | data-integrity | `resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di06_location_service_does_not_commit_caller_pending_writes`, `test_phase10_batch3_data_integrity.py::test_di06_fault_injection_rollback_preserves_consistency`, `test_phase10_batch3_data_integrity.py::test_di06_register_user_locked_isolated_from_caller_tx` | None |
| `DI-07` | Medium | Low | data-integrity | `resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di07_cross_process_overlapping_grid_slots_blocked`, `test_phase10_batch3_data_integrity.py::test_di07_acquire_write_lock_supports_connection_bind_and_translates_busy` | None |
| `DI-08` | Medium | Low | data-integrity | `resolved` | `batch-2` | `test_phase10_batch5_search_and_trash.py::test_batch5_health_di08_and_openapi_doc06` | None |
| `DI-10` | Low | Low | data-integrity | `resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di10_session_tables_enforce_foreign_keys_fresh_and_v13_upgrade` | None |
| `DI-11` | Low | Low | data-integrity | `resolved` | `batch-3` | `test_phase10_batch3_data_integrity.py::test_di11_utc_datetime_normalizes_non_utc_offsets_and_sorts_canonically`, `test_phase10_batch3_data_integrity.py::test_di11_v14_normalizes_negative_offsets_and_missing_microseconds` | None |
| `DI-12` | Low | Low | data-integrity | `resolved` | `Phase 10 Batch 6` | `test_phase10_batch6_trash_and_integrity.py::test_migration_v17_schema_trigram_and_constraints`, `test_postgres_integration.py::test_postgres_utc_datetime_and_advisory_lock_and_fk_enforcement` | None |
| `DOC-07` | Low | Low | documentation | `resolved` | `batch-3` | — | None |
| `DOC-08` | Low | Low | documentation | `resolved` | `batch-3` | — | None |
| `DOC-09` | Low | Low | documentation | `resolved` | `batch-3` | — | None |
| `DOC-10` | Low | Low | documentation | `resolved` | `batch-2` | `test_phase10_batch2.py::test_rel09_and_doc10_runner_port_precheck_and_loopback_banner` | None |
| `ARCH-07` | Low | Low | modularity-architecture | `resolved` | `Phase 10 Batch 6` | `test_unit_core.py::test_bulk_line_parser_edge_cases` | None |
| `ARCH-08` | Low | Low | modularity-architecture | `resolved` | `Phase 10 Batch 6` | `test_frontend_csp_and_modularity.py::test_new_frontend_modules_cached_in_sw_and_valid_syntax` | None |
| `ARCH-09` | Low | Low | modularity-architecture | `resolved` | `Phase 10 Batch 6` | `test_e2e_browser.py::test_e2e_full_inventory_workflow_and_persistence`, `test_frontend_csp_and_modularity.py::test_zero_inline_html_event_handlers_and_all_actions_registered` | None |
| `ARCH-10` | Low | Low | modularity-architecture | `resolved` | `Phase 10 Batch 6` | `test_architecture_and_security.py::test_arch01_no_core_to_services_inversion_or_sys_modules_main` | None |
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
| `SAF-12` | Low | Low | safety | `resolved` | `Phase 10 Batch 6` | `test_phase10_batch6_backup_and_integrity.py::test_saf12_deterministic_pruning_and_pre_migration_retention`, `test_phase10_batch6_backup_and_integrity.py::test_reviewer_e_pruning_protected_numeric_tiebreak_and_sidecar_rollback` | None |
| `SAF-13` | Low | Low | safety | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `SAF-14` | Low | Low | safety | `resolved` | `batch-2` | `test_phase10_batch2.py::test_batch2_frontend_unsaved_guard_conflict_a11y_and_ux_in_node` | None |
| `SEC-03` | Medium | Low | security-privacy | `resolved` | `batch-3` | `test_phase10_batch3_security.py::test_sec03_proxy_ip_validation_and_xfp_last_hop` | None |
| `SEC-04` | Medium | Low | security-privacy | `resolved` | `batch-1` | `test_audit_remediation.py::test_non_ascii_pin_returns_401_not_500` | None |
| `SEC-06` | Medium | Low | security-privacy | `deferred` | `saas-deferred` | — | Multi-tenant SaaS ownership/RBAC explicitly deferred. |
| `SEC-07` | Low | Low | security-privacy | `resolved` | `batch-3` | `test_phase10_batch3_security.py::test_sec07_csrf_cookie_mutation_requires_origin_or_same_origin` | None |
| `SEC-08` | Low | Low | security-privacy | `resolved` | `batch-1` | `test_audit_remediation.py::test_logout_does_not_consume_login_rate_limit`, `test_phase10_batch3_security.py::test_sec08_all_openapi_ops_covered_except_health_and_enforcement` | None |
| `SEC-09` | Low | Low | security-privacy | `resolved` | `batch-3` | `test_phase10_batch3_security.py::test_sec09_docs_csp_hsts_network_info_host_and_tsnet_pinning` | None |
| `TEST-07` | Low | Low | tests | `resolved` | `Phase 10 Batch 6` | `test_regression_inventory.py::test_deep_hierarchy_breadcrumbs`, `test_regression_security_and_ui.py::test_landing_page_v2_ux_invariants` | None |
| `TEST-08` | Low | Low | tests | `resolved` | `Phase 10 Batch 6` | `test_regression_inventory.py::test_unicode_and_symbols_handling`, `test_regression_media_and_ai.py::test_photo_service_dimension_capping_and_orientation`, `test_regression_security_and_ui.py::test_consumer_ux_navigation_and_jargon_free_markup` | None |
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
