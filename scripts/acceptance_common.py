"""Shared deterministic synthetic inventory generator & oracle for Phase 10 Batch 6 Stage 6B.

Strictly enforces fail-closed isolation via prepare_isolated_environment() before
any app imports or database creation. Never touches production data/, logs/, or .env.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import io
import os
from pathlib import Path
import random
import secrets
import socket
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple
from urllib.request import urlopen

from PIL import Image

from app.core.isolation import IsolatedEnvironment, prepare_isolated_environment


REPRESENTATIVE_PARTS: List[Tuple[str, str, str, str, str]] = [
    ("ESP32-S3 DevKitC-1", "ESP32-S3-WROOM-1", "Microcontrollers", "wifi,ble,mcu", "Dual-core 240MHz MCU board"),
    ("10k resistor", "RC0805-10K", "Resistors", "smd,1/4w,pullup", "10k ohm precision resistor pack"),
    ("220 ohm resistor", "CFR25-220R", "Resistors", "led,through-hole", "220 ohm carbon film"),
    ("M3 screw assortment", "DIN912-M3", "Fasteners", "hex,stainless,metric", "M3x6 to M3x20 socket cap"),
    ("USB-C cable braided", "USBC-PD-100W", "Cables", "charging,data,pd", "2 meter USB-C power cable"),
    ("Raspberry Pi 5", "RPI5-8GB", "SBC", "linux,arm,gpio", "Single board computer 8GB RAM"),
    ("1N4007 diode", "1N4007-DO41", "Diodes", "rectifier,1000v,1a", "General purpose rectifier diode"),
    ("2.2k pullup resistor", "MFR-2K2", "Resistors", "i2c,metal-film", "2.2k ohm 1% resistor"),
    ("100uF capacitor", "EEU-FR1E101", "Capacitors", "electrolytic,25v", "100uF low ESR electrolytic"),
    ("TP4056 LiPo charger module", "TP4056-USB", "Power", "battery,charging", "5V 1A lithium charger board"),
]

MIXED_UNICODE_NAMES = [
    "Resistor 4.7kΩ ½W",
    "M2.5×8mm Brass Standoff",
    "Café Thermal Label — 50×30mm",
    "Câble USB-C «Pro» 2m",
    "Sensor #A/B (3.3V–5V)",
]

CATEGORIES = [
    "Resistors", "Capacitors", "Cables", "Fasteners", "Tools",
    "Microcontrollers", "Sensors", "Power", "Diodes", "Hardware",
]


@dataclass
class ExpectedInventoryModel:
    live_ids: set[int] = field(default_factory=set)
    trashed_ids: set[int] = field(default_factory=set)
    location_ids: set[int] = field(default_factory=set)
    file_sha256: Dict[str, str] = field(default_factory=dict)
    item_quantities: Dict[int, int] = field(default_factory=dict)

    @property
    def expected_live_count(self) -> int:
        return len(self.live_ids)

    @property
    def expected_trash_count(self) -> int:
        return len(self.trashed_ids)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def make_synthetic_image_bytes(seed: int, size: Tuple[int, int] = (320, 240), fmt: str = "JPEG") -> bytes:
    rng = random.Random(seed)  # noqa: S311 - deterministic synthetic fixture data
    rgb = (rng.randint(30, 220), rng.randint(30, 220), rng.randint(30, 220))
    img = Image.new("RGB", size, color=rgb)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def make_minimal_pdf_bytes(title: str) -> bytes:
    safe = title.replace("(", "").replace(")", "").replace("\\", "")[:60]
    return (
        b"%PDF-1.4\n"
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R >>endobj\n"
        + f"4 0 obj<< /Length {len(safe) + 32} >>stream\nBT /F1 12 Tf 20 100 Td ({safe}) Tj ET\nendstream\nendobj\n".encode("latin-1")
        + b"xref\n0 5\n0000000000 65535 f \ntrailer<< /Size 5 /Root 1 0 R >>\nstartxref\n0\n%%EOF\n"
    )


def seed_isolated_inventory(
    iso_env: IsolatedEnvironment,
    item_count: int,
    *,
    seed: int = 202606,
    photo_count: int = 8,
    pdf_count: int = 3,
    soft_deleted_count: int = 5,
) -> ExpectedInventoryModel:
    """Populate an isolated SQLite DB + bounded synthetic uploads and return oracle model."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base
    from app.db.migrations import run_migrations
    from app.models.audit import AuditLog
    from app.models.item import Item, ItemAttachment
    from app.models.location import Location

    rng = random.Random(seed)  # noqa: S311 - deterministic synthetic fixture data
    oracle = ExpectedInventoryModel()

    iso_env.originals_dir.mkdir(parents=True, exist_ok=True)
    iso_env.thumbnails_dir.mkdir(parents=True, exist_ok=True)
    iso_env.attachments_dir.mkdir(parents=True, exist_ok=True)
    iso_env.data_dir.mkdir(parents=True, exist_ok=True)

    photo_urls: List[Tuple[str, str]] = []
    for p_idx in range(photo_count):
        stem = f"synth_{seed}_{p_idx:03d}"
        orig_path = iso_env.originals_dir / f"{stem}.jpg"
        thumb_path = iso_env.thumbnails_dir / f"{stem}_thumb.webp"
        orig_path.write_bytes(make_synthetic_image_bytes(seed + p_idx, (320, 240), "JPEG"))
        thumb_path.write_bytes(make_synthetic_image_bytes(seed + p_idx, (128, 96), "WEBP"))
        orig_url = f"/uploads/originals/{orig_path.name}"
        thumb_url = f"/uploads/thumbnails/{thumb_path.name}"
        photo_urls.append((orig_url, thumb_url))
        oracle.file_sha256[orig_url] = sha256_file(orig_path)
        oracle.file_sha256[thumb_url] = sha256_file(thumb_path)

    pdf_urls: List[Tuple[str, int, str]] = []
    for d_idx in range(pdf_count):
        pdf_name = f"synth_manual_{seed}_{d_idx:02d}.pdf"
        pdf_path = iso_env.attachments_dir / pdf_name
        pdf_bytes = make_minimal_pdf_bytes(f"Synthetic WIMS Manual #{d_idx + 1}")
        pdf_path.write_bytes(pdf_bytes)
        pdf_url = f"/uploads/attachments/{pdf_name}"
        pdf_urls.append((pdf_url, len(pdf_bytes), pdf_name))
        oracle.file_sha256[pdf_url] = sha256_file(pdf_path)

    eng = create_engine(iso_env.database_url, connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    Base.metadata.create_all(bind=eng)
    run_migrations(eng)
    LocalSession = sessionmaker(bind=eng, autocommit=False, autoflush=False)
    now = datetime.now(timezone.utc)

    with LocalSession() as db:
        leaf_ids: List[int] = []
        # Deterministic nested structure: 2 synthetic spaces -> 4 units -> nested boxes & grid compartments
        for r_idx in range(2):
            room = Location(name=f"Synth Space {r_idx + 1}", location_type="room", created_at=now, updated_at=now)
            db.add(room)
            db.flush()
            oracle.location_ids.add(room.id)
            for u_idx in range(2):
                unit = Location(
                    name=f"Synth Rack {r_idx + 1}-{u_idx + 1}",
                    location_type="container",
                    parent_id=room.id,
                    grid_rows=4,
                    grid_cols=4,
                    created_at=now,
                    updated_at=now,
                )
                db.add(unit)
                db.flush()
                oracle.location_ids.add(unit.id)
                for row in range(1, 5):
                    for col in range(1, 5):
                        d = Location(
                            name=f"{chr(64 + col)}{row}",
                            location_type="drawer",
                            parent_id=unit.id,
                            grid_row=row,
                            grid_col=col,
                            grid_row_span=1,
                            grid_col_span=1,
                            created_at=now,
                            updated_at=now,
                        )
                        db.add(d)
                        db.flush()
                        oracle.location_ids.add(d.id)
                        leaf_ids.append(d.id)
                nested_box = Location(
                    name=f"Nested Box {r_idx + 1}-{u_idx + 1}",
                    location_type="box",
                    parent_id=unit.id,
                    created_at=now,
                    updated_at=now,
                )
                db.add(nested_box)
                db.flush()
                oracle.location_ids.add(nested_box.id)
                leaf_ids.append(nested_box.id)

        batch: List[Item] = []
        for i in range(item_count):
            ts = now - timedelta(seconds=item_count - i)
            if i < len(REPRESENTATIVE_PARTS):
                name, part, cat, tags, desc = REPRESENTATIVE_PARTS[i]
            elif i < len(REPRESENTATIVE_PARTS) + len(MIXED_UNICODE_NAMES):
                u_name = MIXED_UNICODE_NAMES[i - len(REPRESENTATIVE_PARTS)]
                name, part, cat, tags, desc = u_name, f"UNI-{i:05d}", "Hardware", "unicode,mixed", f"Mixed charset {u_name}"
            elif i % 150 == 0:
                name = "Duplicate Sensor Pack"
                part = f"DUP-{i:05d}"
                cat = "Sensors"
                tags = "duplicate,sensor"
                desc = f"Duplicate name entry variant #{i}"
            else:
                cat = CATEGORIES[i % len(CATEGORIES)]
                name = f"Synth {cat[:-1]} Part {i}"
                part = f"PN-{i:06d}"
                tags = f"synth,{cat.lower()},common"
                desc = f"Synthetic description for item {i} in {cat}"

            qty = rng.randint(1, 50)
            photo_url = photo_urls[i % len(photo_urls)][0] if (photo_urls and i % 4 == 0) else None
            is_trashed = i >= (item_count - soft_deleted_count) and item_count > soft_deleted_count
            loc_id = leaf_ids[i % len(leaf_ids)]
            it = Item(
                name=name,
                description=desc,
                category=cat,
                tags=tags,
                quantity=qty,
                unit="pcs",
                serial_or_part_number=part,
                item_photo=photo_url,
                location_id=loc_id,
                status="in_use" if (i % 17 == 0 and not is_trashed) else "stored",
                last_seen_at=ts,
                created_at=ts,
                updated_at=ts,
                deleted_at=(now - timedelta(days=(i % 10) + 1)) if is_trashed else None,
                deleted_from_path=f"Synth Space > Synth Rack > Leaf {loc_id}" if is_trashed else None,
            )
            batch.append(it)
            if len(batch) >= 1000:
                db.add_all(batch)
                db.flush()
                for row in batch:
                    if row.deleted_at is not None:
                        oracle.trashed_ids.add(row.id)
                    else:
                        oracle.live_ids.add(row.id)
                        oracle.item_quantities[row.id] = int(row.quantity or 0)
                batch.clear()
        if batch:
            db.add_all(batch)
            db.flush()
            for row in batch:
                if row.deleted_at is not None:
                    oracle.trashed_ids.add(row.id)
                else:
                    oracle.live_ids.add(row.id)
                    oracle.item_quantities[row.id] = int(row.quantity or 0)

        live_sample = sorted(oracle.live_ids)[: len(pdf_urls)]
        for idx, item_id in enumerate(live_sample):
            pdf_url, sz, fname = pdf_urls[idx]
            db.add(
                ItemAttachment(
                    item_id=item_id,
                    file_path=pdf_url,
                    filename=fname,
                    content_type="application/pdf",
                    attachment_type="pdf",
                    size_bytes=sz,
                    created_at=now,
                )
            )
            db.add(
                AuditLog(
                    item_id=item_id,
                    location_id=leaf_ids[idx % len(leaf_ids)],
                    action="created",
                    notes="Stage 6B synthetic seed",
                    recorded_at=now,
                )
            )
        db.commit()

    eng.dispose()
    return oracle


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class IsolatedLiveServer:
    def __init__(
        self,
        iso_env: IsolatedEnvironment,
        *,
        port: Optional[int] = None,
        extra_env: Optional[Dict[str, str]] = None,
        enable_test_telemetry: bool = False,
        enable_mem_probe: bool = False,
    ) -> None:
        self.iso_env = iso_env
        self.port = port or find_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.extra_env = extra_env or {}
        self.enable_test_telemetry = enable_test_telemetry
        self.enable_mem_probe = enable_mem_probe
        self.monitor_nonce: str = secrets.token_hex(24) if enable_test_telemetry else ""
        self.proc: Optional[subprocess.Popen[str]] = None

    @property
    def launcher_pid(self) -> Optional[int]:
        return self.proc.pid if self.proc is not None else None

    def start(self, timeout_s: float = 30.0) -> None:
        env = self.iso_env.child_env()
        env.update(
            {
                "HOST": "127.0.0.1",
                "PORT": str(self.port),
                "HTTPS_ENABLED": "false",
                "AUTO_BACKUP_ENABLED": "false",
                "TRASH_AUTO_PURGE_ENABLED": "false",
                "RATE_LIMIT_ENABLED": "false",
                "WIMS_AUTH_BYPASS_LOCALHOST": "false",
                "ALLOWED_HOSTS": "127.0.0.1,localhost",
                **self.extra_env,
            }
        )
        asgi_target = "app.main:app"
        if self.enable_test_telemetry:
            asgi_target = "scripts._test_worker_entry:app"
            env["WIMS_TEST_MONITOR_NONCE"] = self.monitor_nonce
            env["WIMS_TEST_ENABLE_MEM_PROBE"] = "1" if self.enable_mem_probe else "0"
        repo_root = Path(__file__).resolve().parent.parent
        env["PYTHONPATH"] = str(repo_root)
        self._stdout_path = self.iso_env.log_dir / f"server_{self.port}.out.log"
        self._stderr_path = self.iso_env.log_dir / f"server_{self.port}.err.log"
        self._stdout_fh = self._stdout_path.open("w", encoding="utf-8")
        self._stderr_fh = self._stderr_path.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(  # noqa: S603 - fixed local uvicorn command
            [
                sys.executable,
                "-m",
                "uvicorn",
                asgi_target,
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--log-level",
                "warning",
            ],
            cwd=str(repo_root),
            env=env,
            stdout=self._stdout_fh,
            stderr=self._stderr_fh,
            text=True,
        )
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                self._stdout_fh.close()
                self._stderr_fh.close()
                out = self._stdout_path.read_text(encoding="utf-8", errors="replace")[-2000:]
                err = self._stderr_path.read_text(encoding="utf-8", errors="replace")[-2000:]
                raise RuntimeError(f"Isolated server exited early ({self.proc.returncode}):\n{out}\n{err}")
            try:
                with urlopen(f"{self.base_url}/api/v1/health", timeout=2.0) as resp:  # noqa: S310 - loopback health check
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.25)
        self.stop()
        raise TimeoutError(f"Isolated server failed health check within {timeout_s}s")

    def stop(self, timeout_s: float = 10.0) -> None:
        if self.proc is None:
            return
        pid = self.proc.pid
        if self.proc.poll() is None:
            if os.name == "nt":
                # Terminate full process tree so venv launcher child workers never leak.
                subprocess.run(  # noqa: S603
                    ["taskkill", "/T", "/F", "/PID", str(pid)],  # noqa: S607
                    capture_output=True,
                    timeout=timeout_s,
                    check=False,
                )
            else:
                self.proc.terminate()
            try:
                self.proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self.proc = None
        for fh_name in ("_stdout_fh", "_stderr_fh"):
            fh = getattr(self, fh_name, None)
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
                setattr(self, fh_name, None)


def verify_sqlite_integrity(db_path: Path) -> Dict[str, object]:
    import sqlite3

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=10.0)
    try:
        ic = conn.execute("PRAGMA integrity_check;").fetchall()
        fk = conn.execute("PRAGMA foreign_key_check;").fetchall()
        live = int(conn.execute("SELECT COUNT(*) FROM items WHERE deleted_at IS NULL").fetchone()[0])
        trashed = int(conn.execute("SELECT COUNT(*) FROM items WHERE deleted_at IS NOT NULL").fetchone()[0])
        locs = int(conn.execute("SELECT COUNT(*) FROM locations").fetchone()[0])
        return {
            "integrity_ok": len(ic) == 1 and ic[0][0] == "ok",
            "integrity_raw": [r[0] for r in ic],
            "foreign_key_violations": len(fk),
            "live_items": live,
            "trashed_items": trashed,
            "locations": locs,
        }
    finally:
        conn.close()


def new_isolated_env(prefix: str = "wims_s6b_") -> IsolatedEnvironment:
    return prepare_isolated_environment(prefix=prefix)
