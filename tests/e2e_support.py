"""Reusable isolated Uvicorn server harness for Playwright E2E tests (Batch 3B)."""
from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from typing import Optional
from urllib.request import urlopen

from PIL import Image

from app.core.isolation import IsolatedEnvironment, prepare_isolated_environment

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = ROOT / "audit" / "browser_evidence"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def make_synthetic_jpeg_bytes(color: tuple[int, int, int] = (30, 120, 210), size: tuple[int, int] = (640, 480)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def wait_for_health(base_url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    last_err: Optional[Exception] = None
    while time.monotonic() < deadline:
        try:
            with urlopen(f"{base_url}/api/v1/health", timeout=2.0) as resp:  # noqa: S310
                if resp.status == 200:
                    return
        except Exception as exc:
            last_err = exc
        time.sleep(0.15)
    raise RuntimeError(f"Isolated WIMS server did not become healthy at {base_url}: {last_err}")


@dataclass
class IsolatedServer:
    env: IsolatedEnvironment
    port: int
    base_url: str
    proc: subprocess.Popen[bytes]
    _log_fh: Optional[object] = None

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        if self._log_fh is not None:
            try:
                self._log_fh.close()  # type: ignore[union-attr]
            except Exception:
                pass
            self._log_fh = None


def start_isolated_server(
    env: Optional[IsolatedEnvironment] = None,
    *,
    port: Optional[int] = None,
    pin: Optional[str] = None,
    extra_env: Optional[dict[str, str]] = None,
    static_override_dir: Optional[Path] = None,
) -> tuple[IsolatedServer, bool]:
    """Start uvicorn in a child process bound to 127.0.0.1 using strictly isolated dirs."""
    owns_env = env is None
    iso = env if env is not None else prepare_isolated_environment(prefix="wims_e2e_")
    use_port = port if port is not None else free_port()
    base_url = f"http://127.0.0.1:{use_port}"

    child_env = iso.child_env()
    child_env["PYTHONPATH"] = str(ROOT)
    child_env["PORT"] = str(use_port)
    child_env["ALLOWED_HOSTS"] = f"127.0.0.1:{use_port},localhost:{use_port},127.0.0.1,localhost"
    child_env["RATE_LIMIT_ENABLED"] = "false"
    if pin:
        child_env["WIMS_ACCESS_PIN"] = pin
        child_env["WIMS_AUTH_BYPASS_LOCALHOST"] = "false"
    if extra_env:
        child_env.update(extra_env)

    if static_override_dir is not None:
        override_base = static_override_dir.parent / "_wims_static_override_base"
        override_static = override_base / "app" / "static"
        if override_base.exists():
            shutil.rmtree(override_base)
        override_static.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(static_override_dir, override_static)
        runner_code = (
            "from pathlib import Path\n"
            "import uvicorn\n"
            "from app.core.config import settings\n"
            f"settings.BASE_DIR = Path({str(override_base)!r})\n"
            "import app.main as main_mod\n"
            "app = main_mod.create_app()\n"
            f"uvicorn.run(app, host='127.0.0.1', port={use_port}, log_level='warning')\n"
        )
        cmd = [sys.executable, "-c", runner_code]
    else:
        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(use_port),
            "--log-level",
            "warning",
        ]

    server_log = iso.log_dir / f"e2e_uvicorn_{use_port}.log"
    log_fh = server_log.open("ab")
    proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        env=child_env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for_health(base_url, timeout=20.0)
    except Exception as exc:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        log_fh.close()
        stderr = server_log.read_text(encoding="utf-8", errors="replace") if server_log.exists() else ""
        if owns_env:
            iso.cleanup()
        raise RuntimeError(f"Failed starting isolated server on {base_url}. log:\n{stderr}") from exc

    return IsolatedServer(env=iso, port=use_port, base_url=base_url, proc=proc, _log_fh=log_fh), owns_env


def clone_static_dir_with_sw_version(dest: Path, *, cache_name: str, extra_js_banner: Optional[str] = None) -> Path:
    src = ROOT / "app" / "static"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    sw_path = dest / "sw.js"
    import re

    sw_src = sw_path.read_text(encoding="utf-8")
    updated_sw, count = re.subn(
        r"const CACHE_NAME = 'wims-shell-v\d+';",
        f"const CACHE_NAME = '{cache_name}';",
        sw_src,
        count=1,
    )
    assert count == 1, f"Could not patch CACHE_NAME in {sw_path}"
    sw_path.write_text(updated_sw, encoding="utf-8")
    if extra_js_banner:
        state_js = dest / "js" / "state.js"
        state_js.write_text(state_js.read_text(encoding="utf-8") + f"\n// {extra_js_banner}\n", encoding="utf-8")
    return dest


def ensure_evidence_dir() -> Path:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    return EVIDENCE_DIR
