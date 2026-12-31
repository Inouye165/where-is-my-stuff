"""Automated validation of the authoritative 105-finding audit manifest."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "audit"))
import reconcile_audit  # noqa: E402


def test_audit_manifest_reconciles_all_105_findings():
    manifest_path = ROOT / "audit" / "manifest.json"
    status_path = ROOT / "audit" / "REMEDIATION_STATUS.md"
    assert manifest_path.exists(), "audit/manifest.json must exist"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors = reconcile_audit.validate_manifest(manifest)
    assert errors == [], f"Audit manifest validation errors: {errors}"
    assert status_path.exists(), "audit/REMEDIATION_STATUS.md must exist"
    expected_md = reconcile_audit.render_status_markdown(manifest)
    assert status_path.read_text(encoding="utf-8") == expected_md, (
        "audit/REMEDIATION_STATUS.md is out of sync with audit/manifest.json; "
        "run `python audit/reconcile_audit.py --write`."
    )
