"""Phase 10 Batch 6 Stage 6B — Real Browser Time-to-Usable-Screen (10,000 items).

Measures genuine Playwright Chromium navigation, catalog, and search latency
against a freshly seeded 10,000-item isolated instance.

Outputs: audit/acceptance/browser_perf_10k.json
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import statistics
import sys
import time
from typing import Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Enforce strict fail-closed isolation BEFORE any app.* imports.
from app.core.isolation import prepare_isolated_environment  # noqa: E402

ISO_ENV = prepare_isolated_environment(prefix="wims_s6b_bperf_")

from scripts.acceptance_common import IsolatedLiveServer, seed_isolated_inventory  # noqa: E402

OUT_PATH = REPO_ROOT / "audit" / "acceptance" / "browser_perf_10k.json"


def _stats_ms(samples: List[float]) -> Dict[str, float]:
    s = sorted(samples)
    if not s:
        return {"count": 0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    p95_idx = min(len(s) - 1, int(round(0.95 * (len(s) - 1))))
    return {
        "count": len(s),
        "mean_ms": round(statistics.mean(s), 2),
        "p50_ms": round(statistics.median(s), 2),
        "p95_ms": round(s[p95_idx], 2),
        "max_ms": round(max(s), 2),
    }


def main() -> int:
    from playwright.sync_api import sync_playwright

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(timezone.utc).isoformat()
    seed_t0 = time.monotonic()
    oracle = seed_isolated_inventory(
        ISO_ENV, item_count=10000, seed=2026063, photo_count=8, pdf_count=3, soft_deleted_count=5
    )
    seed_s = round(time.monotonic() - seed_t0, 2)

    srv = IsolatedLiveServer(ISO_ENV)
    srv.start()
    home_ms: List[float] = []
    catalog_ms: List[float] = []
    search_ms: List[float] = []
    trash_ms: List[float] = []
    console_errors: List[str] = []
    http_errors: List[str] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("response", lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)

            for _ in range(3):
                t0 = time.perf_counter()
                page.goto(srv.base_url, wait_until="networkidle", timeout=30000)
                page.wait_for_selector("#app-workspace", state="visible", timeout=15000)
                home_ms.append((time.perf_counter() - t0) * 1000.0)

            for _ in range(3):
                t0 = time.perf_counter()
                page.locator("#rail-nav-items, [data-action='switchAppTab'][data-args*='items']").first.click()
                page.wait_for_selector(".catalog-card, .item-row, [data-action='navToItem']", timeout=15000)
                catalog_ms.append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                page.locator("#rail-nav-home, [data-action='navToHome']").first.click()
                page.wait_for_selector("#home-search-input", state="visible", timeout=10000)
                page.locator("#home-search-input").fill("ESP32-S3")
                page.wait_for_function(
                    "() => document.body.innerText.includes('ESP32-S3')",
                    timeout=10000,
                )
                search_ms.append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                page.locator("#rail-nav-trash").click()
                page.wait_for_selector("#trash-modal.open .trash-item-card", timeout=10000)
                trash_ms.append((time.perf_counter() - t0) * 1000.0)
                page.keyboard.press("Escape")
                page.wait_for_timeout(150)

            ctx.close()
            browser.close()
    finally:
        srv.stop()

    report = {
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "item_count": oracle.expected_live_count,
        "seed_elapsed_s": seed_s,
        "home_initial_usable": _stats_ms(home_ms),
        "catalog_open_usable": _stats_ms(catalog_ms),
        "search_esp32_usable": _stats_ms(search_ms),
        "trash_modal_usable": _stats_ms(trash_ms),
        "console_errors": console_errors,
        "http_errors": http_errors,
        "passed": len(console_errors) == 0 and len(http_errors) == 0,
    }
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "home_p50_ms": report["home_initial_usable"]["p50_ms"], "out": str(OUT_PATH)}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
