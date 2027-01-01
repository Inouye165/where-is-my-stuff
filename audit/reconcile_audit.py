"""Authoritative reconciliation validator and renderer for the 105 WIMS audit findings."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
FINDINGS_MD = ROOT / "audit" / "FINDINGS.md"
MANIFEST_PATH = ROOT / "audit" / "manifest.json"
STATUS_MD = ROOT / "audit" / "REMEDIATION_STATUS.md"

VALID_SEVERITIES = ("Critical", "High", "Medium", "Low", "Info")
VALID_DISPOSITIONS = (
    "resolved",
    "partially_resolved",
    "open_engineering",
    "open_manual_host",
    "needs_verification",
    "deferred",
    "informational",
)
REQUIRED_FIELDS = (
    "id",
    "original_severity",
    "current_severity",
    "area",
    "description",
    "disposition",
    "implementation_evidence",
    "verification_evidence",
    "regression_tests",
    "remaining_work",
    "assigned_batch",
)

_FINDING_ROW_RE = re.compile(
    r"^\|\s*\[([A-Z]+-\d+)\]\([^)]+\)\s*\|\s*\*?\*?(Critical|High|Medium|Low|Info)\*?\*?\s*\|\s*"
    r"(Critical|High|Medium|Low|Info)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*"
    r"([^|]+?)\s*\|\s*(.+?)\s*\|$",
    re.MULTILINE,
)


def parse_original_findings(findings_path: Path = FINDINGS_MD) -> list[dict[str, str]]:
    text = findings_path.read_text(encoding="utf-8")
    rows = _FINDING_ROW_RE.findall(text)
    return [
        {
            "id": r[0],
            "post_challenge_severity": r[1],
            "original_severity": r[2],
            "status_basis": r[3].strip(),
            "area": r[4].strip(),
            "effort": r[5].strip(),
            "challenge_verdict": r[6].strip(),
            "description": r[7].strip(),
        }
        for r in rows
    ]


def validate_manifest(manifest: dict[str, Any], findings_path: Path = FINDINGS_MD) -> list[str]:
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["Manifest root must be a JSON object."]

    findings = manifest.get("findings")
    if not isinstance(findings, list):
        return ["Manifest must contain a 'findings' list."]

    orig_rows = parse_original_findings(findings_path)
    orig_ids = [r["id"] for r in orig_rows]
    orig_id_set = set(orig_ids)
    orig_by_id = {r["id"]: r for r in orig_rows}

    if len(orig_ids) != 105:
        errors.append(f"Expected 105 original findings in {findings_path.name}, parsed {len(orig_ids)}.")

    if len(findings) != 105:
        errors.append(f"Expected exactly 105 findings in manifest, got {len(findings)}.")

    seen: set[str] = set()
    dupes: list[str] = []
    for idx, entry in enumerate(findings):
        if not isinstance(entry, dict):
            errors.append(f"Finding at index {idx} is not an object.")
            continue
        fid = entry.get("id")
        if not isinstance(fid, str) or not fid:
            errors.append(f"Finding at index {idx} is missing a string 'id'.")
            continue
        if fid in seen:
            dupes.append(fid)
        seen.add(fid)

        for field in REQUIRED_FIELDS:
            if field not in entry:
                errors.append(f"{fid}: missing required field '{field}'.")
        if entry.get("original_severity") not in VALID_SEVERITIES:
            errors.append(f"{fid}: invalid original_severity {entry.get('original_severity')!r}.")
        if entry.get("current_severity") not in VALID_SEVERITIES:
            errors.append(f"{fid}: invalid current_severity {entry.get('current_severity')!r}.")
        disp = entry.get("disposition")
        if disp not in VALID_DISPOSITIONS:
            errors.append(f"{fid}: invalid disposition {disp!r}.")
        if not isinstance(entry.get("regression_tests"), list):
            errors.append(f"{fid}: 'regression_tests' must be a list.")
        else:
            for ref in entry["regression_tests"]:
                if "::" not in ref:
                    errors.append(f"{fid}: invalid regression_tests reference {ref!r} (expected file.py::test_name).")
                    continue
                tfile, tname = ref.split("::", 1)
                tpath = ROOT / "tests" / tfile
                if not tpath.exists():
                    errors.append(f"{fid}: regression test file not found: {tfile}.")
                else:
                    content = tpath.read_text(encoding="utf-8")
                    if f"def {tname}(" not in content:
                        errors.append(f"{fid}: regression test function not found: {ref}.")
        if not isinstance(entry.get("remaining_work"), str):
            errors.append(f"{fid}: 'remaining_work' must be a string.")
        if disp == "resolved" and entry.get("remaining_work", "").strip() not in ("", "None", "None."):
            errors.append(f"{fid}: marked 'resolved' but has non-empty remaining_work.")
        if disp == "partially_resolved" and not entry.get("remaining_work", "").strip():
            errors.append(f"{fid}: marked 'partially_resolved' with empty remaining_work.")
        if fid in orig_by_id:
            if entry.get("original_severity") != orig_by_id[fid]["original_severity"]:
                errors.append(
                    f"{fid}: original_severity mismatch "
                    f"({entry.get('original_severity')} != {orig_by_id[fid]['original_severity']})."
                )
            if entry.get("area") != orig_by_id[fid]["area"]:
                errors.append(f"{fid}: area mismatch ({entry.get('area')} != {orig_by_id[fid]['area']}).")

    if dupes:
        errors.append(f"Duplicate finding IDs: {', '.join(sorted(set(dupes)))}.")
    missing = sorted(orig_id_set - seen)
    if missing:
        errors.append(f"Missing original finding IDs: {', '.join(missing)}.")
    extra = sorted(seen - orig_id_set)
    if extra:
        errors.append(f"Unknown finding IDs not in FINDINGS.md: {', '.join(extra)}.")

    # Ensure summary counts in manifest match computed counts if present.
    computed = compute_summary(findings)
    if "summary" in manifest and manifest["summary"] != computed:
        errors.append("Manifest 'summary' does not match counts computed from 'findings'.")

    return errors


def compute_summary(findings: list[dict[str, Any]]) -> dict[str, Any]:
    by_disposition = Counter(f["disposition"] for f in findings)
    by_current_severity = Counter(f["current_severity"] for f in findings)
    open_by_severity = Counter(
        f["current_severity"]
        for f in findings
        if f["disposition"] not in ("resolved", "informational")
    )
    by_batch = Counter(f["assigned_batch"] for f in findings)
    by_area = Counter(f["area"] for f in findings)
    return {
        "total": len(findings),
        "by_disposition": {k: by_disposition.get(k, 0) for k in VALID_DISPOSITIONS},
        "by_current_severity": {k: by_current_severity.get(k, 0) for k in VALID_SEVERITIES},
        "open_or_pending_by_severity": {k: open_by_severity.get(k, 0) for k in VALID_SEVERITIES},
        "by_batch": dict(sorted(by_batch.items())),
        "by_area": dict(sorted(by_area.items())),
    }


def render_status_markdown(manifest: dict[str, Any]) -> str:
    findings = manifest["findings"]
    summary = compute_summary(findings)
    lines: list[str] = [
        "# WIMS Phase 10 Audit Remediation Status (Authoritative)",
        "",
        "> Generated automatically from `audit/manifest.json` via `python audit/reconcile_audit.py --write`.",
        "> Do not hand-edit counts — update `audit/manifest.json` and regenerate.",
        "",
        f"**Total original findings reconciled:** `{summary['total']}`  ",
        f"**Last updated:** `{manifest.get('updated_at', 'unknown')}`  ",
        f"**Target branch:** `{manifest.get('branch', 'unknown')}`  ",
        "",
        "## Summary by Disposition",
        "",
        "| Disposition | Count | Meaning |",
        "|---|---:|---|",
        f"| `resolved` | {summary['by_disposition']['resolved']} | Complete in code and verified by automated/runtime checks |",
        f"| `partially_resolved` | {summary['by_disposition']['partially_resolved']} | Meaningful fix landed, but specific sub-items or host/verification work remain |",
        f"| `open_engineering` | {summary['by_disposition']['open_engineering']} | Engineering defect/work not yet completed |",
        f"| `open_manual_host` | {summary['by_disposition']['open_manual_host']} | Requires host owner action outside the repo (ACL, firewall, credentials, Tailscale, off-disk backup) |",
        f"| `needs_verification` | {summary['by_disposition']['needs_verification']} | Code implemented, pending specific runtime/hardware/CI verification |",
        f"| `deferred` | {summary['by_disposition']['deferred']} | Intentionally deferred to a later batch or future multi-tenant scope |",
        f"| `informational` | {summary['by_disposition']['informational']} | Informational note / reviewed baseline, not an active defect |",
        f"| **Total** | **{summary['total']}** | |",
        "",
        "## Summary by Current Severity",
        "",
        "| Severity | All 105 Findings | Not Yet Resolved / Info |",
        "|---|---:|---:|",
    ]
    for sev in VALID_SEVERITIES:
        lines.append(
            f"| **{sev}** | {summary['by_current_severity'][sev]} | {summary['open_or_pending_by_severity'][sev]} |"
        )

    lines += [
        "",
        "## Summary by Assigned Batch",
        "",
        "| Batch | Count |",
        "|---|---:|",
    ]
    for batch, count in summary["by_batch"].items():
        lines.append(f"| `{batch}` | {count} |")

    lines += [
        "",
        "## Complete Finding-by-Finding Register (105 Findings)",
        "",
        "| ID | Orig Sev | Cur Sev | Area | Disposition | Batch | Regression Tests | Remaining Work |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for f in findings:
        tests_str = ", ".join(f"`{t}`" for t in f["regression_tests"]) if f["regression_tests"] else "—"
        rem = f["remaining_work"].replace("|", "\\|") if f["remaining_work"] else "None"
        lines.append(
            f"| `{f['id']}` | {f['original_severity']} | {f['current_severity']} | {f['area']} "
            f"| `{f['disposition']}` | `{f['assigned_batch']}` | {tests_str} | {rem} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    write_mode = "--write" in argv
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if write_mode:
        manifest["summary"] = compute_summary(manifest["findings"])
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    errors = validate_manifest(manifest)
    if errors:
        print("AUDIT MANIFEST VALIDATION FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    if write_mode:
        STATUS_MD.write_text(render_status_markdown(manifest), encoding="utf-8")
        print(f"Validated 105 findings and wrote {STATUS_MD.relative_to(ROOT)}.")
    else:
        print("Validated 105 findings successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
