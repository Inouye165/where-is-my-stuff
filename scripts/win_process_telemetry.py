"""Windows/POSIX process-tree telemetry with verified Uvicorn worker correlation.

Stdlib-only (uses ctypes kernel32/psapi on Windows, /proc on Linux).
Never substitutes 0 for unreadable/missing metrics — fails clearly via
TelemetryVerificationError when the verified worker cannot be inspected.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import time
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen


class TelemetryVerificationError(RuntimeError):
    """Raised when the monitored application worker cannot be verified or measured."""


@dataclass(frozen=True)
class ProcessSnapshotEntry:
    pid: int
    ppid: int
    threads: int
    exe_name: str


@dataclass(frozen=True)
class ProcessMetrics:
    pid: int
    alive: bool
    rss_mb: float | None
    peak_rss_mb: float | None
    private_mb: float | None
    handles: int | None
    threads: int | None
    cpu_s: float | None
    create_time_100ns: int | None
    exe_path: str | None


def _win_snapshot_processes() -> dict[int, ProcessSnapshotEntry]:
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or not snap:
        raise TelemetryVerificationError("CreateToolhelp32Snapshot failed")
    entries: dict[int, ProcessSnapshotEntry] = {}
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            entries[int(pe.th32ProcessID)] = ProcessSnapshotEntry(
                pid=int(pe.th32ProcessID),
                ppid=int(pe.th32ParentProcessID),
                threads=int(pe.cntThreads),
                exe_name=str(pe.szExeFile),
            )
            ok = kernel32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        kernel32.CloseHandle(snap)
    return entries


def _linux_snapshot_processes() -> dict[int, ProcessSnapshotEntry]:
    entries: dict[int, ProcessSnapshotEntry] = {}
    proc = Path("/proc")
    if not proc.exists():
        return entries
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            stat_text = (entry / "stat").read_text(encoding="ascii", errors="replace")
            rparen = stat_text.rfind(")")
            lparen = stat_text.find("(")
            if rparen == -1 or lparen == -1:
                continue
            comm = stat_text[lparen + 1 : rparen]
            fields = stat_text[rparen + 2 :].split()
            ppid = int(fields[1])
            threads = int(fields[17])
            entries[pid] = ProcessSnapshotEntry(pid=pid, ppid=ppid, threads=threads, exe_name=comm)
        except OSError:
            continue
    return entries


def snapshot_process_table() -> dict[int, ProcessSnapshotEntry]:
    if os.name == "nt":
        return _win_snapshot_processes()
    return _linux_snapshot_processes()


def get_descendant_pids(root_pid: int, table: dict[int, ProcessSnapshotEntry] | None = None) -> list[int]:
    proc_table = table if table is not None else snapshot_process_table()
    children_by_parent: dict[int, list[int]] = {}
    for entry in proc_table.values():
        children_by_parent.setdefault(entry.ppid, []).append(entry.pid)
    descendants: list[int] = []
    stack = list(children_by_parent.get(root_pid, []))
    seen: set[int] = {root_pid}
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        descendants.append(pid)
        stack.extend(children_by_parent.get(pid, []))
    return sorted(descendants)


def is_same_or_descendant(candidate_pid: int, root_pid: int, table: dict[int, ProcessSnapshotEntry] | None = None) -> bool:
    if candidate_pid == root_pid:
        return True
    return candidate_pid in get_descendant_pids(root_pid, table)


def _win_process_metrics(pid: int, threads_hint: int | None = None) -> ProcessMetrics:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_VM_READ = 0x0010
    STILL_ACTIVE = 259
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi

    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.GetProcessHandleCount.restype = wintypes.BOOL
    kernel32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), wintypes.DWORD]

    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, int(pid))
    if not hproc:
        return ProcessMetrics(
            pid=pid,
            alive=False,
            rss_mb=None,
            peak_rss_mb=None,
            private_mb=None,
            handles=None,
            threads=None,
            cpu_s=None,
            create_time_100ns=None,
            exe_path=None,
        )
    try:
        exit_code = wintypes.DWORD(0)
        alive = False
        if kernel32.GetExitCodeProcess(hproc, ctypes.byref(exit_code)):
            alive = int(exit_code.value) == STILL_ACTIVE
        if not alive:
            # Never report zombie/exit-object counters as live metrics.
            return ProcessMetrics(
                pid=pid,
                alive=False,
                rss_mb=None,
                peak_rss_mb=None,
                private_mb=None,
                handles=None,
                threads=None,
                cpu_s=None,
                create_time_100ns=None,
                exe_path=None,
            )

        pmc = PROCESS_MEMORY_COUNTERS_EX()
        pmc.cb = ctypes.sizeof(pmc)
        rss_mb: float | None = None
        peak_rss_mb: float | None = None
        private_mb: float | None = None
        if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
            rss_mb = round(pmc.WorkingSetSize / (1024 * 1024), 3)
            peak_rss_mb = round(pmc.PeakWorkingSetSize / (1024 * 1024), 3)
            private_mb = round(pmc.PrivateUsage / (1024 * 1024), 3)

        ct = wintypes.FILETIME()
        et = wintypes.FILETIME()
        kt = wintypes.FILETIME()
        ut = wintypes.FILETIME()
        cpu_s: float | None = None
        create_time_100ns: int | None = None
        if kernel32.GetProcessTimes(hproc, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
            k_val = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
            u_val = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
            cpu_s = round((k_val + u_val) / 1e7, 4)
            create_time_100ns = int((ct.dwHighDateTime << 32) | ct.dwLowDateTime)

        hcount = wintypes.DWORD(0)
        handles: int | None = None
        if kernel32.GetProcessHandleCount(hproc, ctypes.byref(hcount)):
            handles = int(hcount.value)

        exe_buf = ctypes.create_unicode_buffer(1024)
        exe_len = wintypes.DWORD(len(exe_buf))
        exe_path: str | None = None
        if kernel32.QueryFullProcessImageNameW(hproc, 0, exe_buf, ctypes.byref(exe_len)):
            exe_path = exe_buf.value

        return ProcessMetrics(
            pid=pid,
            alive=alive,
            rss_mb=rss_mb,
            peak_rss_mb=peak_rss_mb,
            private_mb=private_mb,
            handles=handles,
            threads=threads_hint,
            cpu_s=cpu_s,
            create_time_100ns=create_time_100ns,
            exe_path=exe_path,
        )
    finally:
        kernel32.CloseHandle(hproc)


def _linux_process_metrics(pid: int, threads_hint: int | None = None) -> ProcessMetrics:
    proc_dir = Path(f"/proc/{pid}")
    if not proc_dir.exists():
        return ProcessMetrics(pid, False, None, None, None, None, None, None, None, None)
    rss_mb: float | None = None
    peak_rss_mb: float | None = None
    private_mb: float | None = None
    threads = threads_hint
    cpu_s: float | None = None
    handles: int | None = None
    exe_path: str | None = None
    try:
        status_text = (proc_dir / "status").read_text(encoding="utf-8", errors="replace")
        for line in status_text.splitlines():
            if line.startswith("VmRSS:"):
                rss_mb = round(int(line.split()[1]) / 1024.0, 3)
            elif line.startswith("VmHWM:"):
                peak_rss_mb = round(int(line.split()[1]) / 1024.0, 3)
            elif line.startswith("RssAnon:"):
                private_mb = round(int(line.split()[1]) / 1024.0, 3)
            elif line.startswith("Threads:"):
                threads = int(line.split()[1])
    except OSError:
        pass
    try:
        stat_text = (proc_dir / "stat").read_text(encoding="ascii", errors="replace")
        rparen = stat_text.rfind(")")
        fields = stat_text[rparen + 2 :].split()
        clk = os.sysconf("SC_CLK_TCK")
        cpu_s = round((int(fields[11]) + int(fields[12])) / float(clk), 4)
    except (OSError, ValueError, IndexError):
        pass
    try:
        handles = len(list((proc_dir / "fd").iterdir()))
    except OSError:
        pass
    try:
        exe_path = os.readlink(str(proc_dir / "exe"))
    except OSError:
        pass
    return ProcessMetrics(pid, True, rss_mb, peak_rss_mb, private_mb, handles, threads, cpu_s, None, exe_path)


def get_process_metrics(pid: int, table: dict[int, ProcessSnapshotEntry] | None = None) -> ProcessMetrics:
    threads_hint: int | None = None
    if table is not None and pid in table:
        threads_hint = table[pid].threads
    else:
        try:
            snap = snapshot_process_table()
            if pid in snap:
                threads_hint = snap[pid].threads
        except TelemetryVerificationError:
            pass
    if os.name == "nt":
        return _win_process_metrics(pid, threads_hint=threads_hint)
    return _linux_process_metrics(pid, threads_hint=threads_hint)


def measure_process_tree_memory(root_pid: int) -> dict[str, Any]:
    """Measure a process tree (e.g., Chromium) separating root RSS and sum of private bytes."""
    table = snapshot_process_table()
    pids = [root_pid] + get_descendant_pids(root_pid, table)
    rss_vals: list[float] = []
    priv_vals: list[float] = []
    alive_count = 0
    for pid in pids:
        m = get_process_metrics(pid, table)
        if not m.alive:
            continue
        alive_count += 1
        if m.rss_mb is not None:
            rss_vals.append(m.rss_mb)
        if m.private_mb is not None:
            priv_vals.append(m.private_mb)
    return {
        "process_count": alive_count,
        "rss_sum_mb": round(sum(rss_vals), 2) if rss_vals else None,
        "private_sum_mb": round(sum(priv_vals), 2) if priv_vals else None,
    }


def fetch_worker_identity(base_url: str, monitor_nonce: str, timeout_s: float = 5.0) -> dict[str, Any]:
    if not monitor_nonce:
        raise TelemetryVerificationError("Missing monitor nonce for worker identity verification")
    req = Request(  # noqa: S310 - loopback test probe
        f"{base_url.rstrip('/')}/__test_worker_identity",
        headers={"X-Test-Monitor-Nonce": monitor_nonce},
        method="GET",
    )
    try:
        with urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - loopback test probe
            if resp.status != 200:
                raise TelemetryVerificationError(f"Worker identity endpoint returned HTTP {resp.status}")
            return json.loads(resp.read().decode("utf-8"))
    except URLError as exc:
        raise TelemetryVerificationError(f"Failed to query worker identity endpoint: {exc}") from exc
    except (ValueError, json.JSONDecodeError) as exc:
        raise TelemetryVerificationError(f"Invalid worker identity payload: {exc}") from exc


class WorkerProcessMonitor:
    """Tracks and cross-verifies the actual Uvicorn worker serving HTTP requests."""

    def __init__(self, *, base_url: str, launcher_pid: int, monitor_nonce: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.launcher_pid = int(launcher_pid)
        self.monitor_nonce = monitor_nonce

        self.worker_pid: int | None = None
        self.worker_instance_id: str | None = None
        self.worker_create_time_100ns: int | None = None
        self.worker_started_at_utc: str | None = None
        self.worker_exe: str | None = None
        self.launcher_exe: str | None = None
        self.worker_restart_count = 0
        self.restart_events: list[dict[str, Any]] = []

        self._prev_cpu_s: float | None = None
        self._prev_mono_t: float | None = None

    def verify_initial_worker(self) -> dict[str, Any]:
        ident = fetch_worker_identity(self.base_url, self.monitor_nonce)
        worker_pid = int(ident["pid"])
        table = snapshot_process_table()

        if not is_same_or_descendant(worker_pid, self.launcher_pid, table):
            raise TelemetryVerificationError(
                f"Reported worker PID {worker_pid} is not launcher PID {self.launcher_pid} or any descendant"
            )

        launcher_m = get_process_metrics(self.launcher_pid, table)
        worker_m = get_process_metrics(worker_pid, table)
        if not worker_m.alive:
            raise TelemetryVerificationError(f"Reported worker PID {worker_pid} is not alive")
        if worker_m.rss_mb is None or worker_m.private_mb is None:
            raise TelemetryVerificationError(f"Cannot read memory counters for worker PID {worker_pid}")

        # Windows venv launcher stub (.venv\Scripts\python.exe) spawns a real Python child.
        launcher_children = get_descendant_pids(self.launcher_pid, table)
        if os.name == "nt" and launcher_m.exe_path and "\\scripts\\python" in launcher_m.exe_path.lower():
            if launcher_children and worker_pid == self.launcher_pid:
                raise TelemetryVerificationError(
                    f"Launcher stub {self.launcher_pid} has child PIDs {launcher_children}, "
                    "so monitoring launcher PID would measure the stub instead of the worker"
                )

        if ident.get("process_create_time_100ns") is not None and worker_m.create_time_100ns is not None:
            if int(ident["process_create_time_100ns"]) != int(worker_m.create_time_100ns):
                raise TelemetryVerificationError(
                    f"Worker PID {worker_pid} create time mismatch between app and OS"
                )

        self.worker_pid = worker_pid
        self.worker_instance_id = str(ident["worker_instance_id"])
        self.worker_create_time_100ns = worker_m.create_time_100ns
        self.worker_started_at_utc = str(ident.get("started_at_utc") or "")
        self.worker_exe = worker_m.exe_path or str(ident.get("executable") or "")
        self.launcher_exe = launcher_m.exe_path
        self._prev_cpu_s = worker_m.cpu_s
        self._prev_mono_t = time.monotonic()

        return {
            "launcher_pid": self.launcher_pid,
            "launcher_exe": self.launcher_exe,
            "worker_pid": self.worker_pid,
            "worker_exe": self.worker_exe,
            "worker_distinct_from_launcher": self.worker_pid != self.launcher_pid,
            "worker_instance_id": self.worker_instance_id,
            "worker_started_at_utc": self.worker_started_at_utc,
            "worker_create_time_100ns": self.worker_create_time_100ns,
            "initial_worker_rss_mb": worker_m.rss_mb,
            "initial_worker_private_mb": worker_m.private_mb,
            "initial_launcher_rss_mb": launcher_m.rss_mb,
        }

    def sample(self) -> dict[str, Any]:
        if self.worker_pid is None or self.worker_instance_id is None:
            raise TelemetryVerificationError("verify_initial_worker() must succeed before sample()")

        now_mono = time.monotonic()
        ident = fetch_worker_identity(self.base_url, self.monitor_nonce)
        reported_pid = int(ident["pid"])
        reported_inst = str(ident["worker_instance_id"])
        table = snapshot_process_table()

        if not is_same_or_descendant(reported_pid, self.launcher_pid, table):
            raise TelemetryVerificationError(
                f"Worker PID {reported_pid} is outside launcher {self.launcher_pid} process tree"
            )

        restarted = False
        if reported_pid != self.worker_pid or reported_inst != self.worker_instance_id:
            restarted = True
            self.worker_restart_count += 1
            self.restart_events.append(
                {
                    "prev_pid": self.worker_pid,
                    "new_pid": reported_pid,
                    "prev_instance_id": self.worker_instance_id,
                    "new_instance_id": reported_inst,
                    "detected_at_mono": round(now_mono, 2),
                }
            )
            self.worker_pid = reported_pid
            self.worker_instance_id = reported_inst
            self.worker_started_at_utc = str(ident.get("started_at_utc") or "")
            self._prev_cpu_s = None
            self._prev_mono_t = None

        worker_m = get_process_metrics(self.worker_pid, table)
        launcher_m = get_process_metrics(self.launcher_pid, table)
        if not worker_m.alive:
            raise TelemetryVerificationError(f"Verified worker PID {self.worker_pid} is no longer alive")
        if worker_m.rss_mb is None or worker_m.private_mb is None:
            raise TelemetryVerificationError(f"Unreadable memory metrics for worker PID {self.worker_pid}")
        if (
            not restarted
            and self.worker_create_time_100ns is not None
            and worker_m.create_time_100ns is not None
            and worker_m.create_time_100ns != self.worker_create_time_100ns
        ):
            raise TelemetryVerificationError(
                f"OS create time changed unexpectedly for PID {self.worker_pid} (PID reuse detected)"
            )
        if restarted:
            if (
                ident.get("process_create_time_100ns") is not None
                and worker_m.create_time_100ns is not None
                and int(ident["process_create_time_100ns"]) != int(worker_m.create_time_100ns)
            ):
                raise TelemetryVerificationError(
                    f"Restarted worker PID {self.worker_pid} create time mismatch between app and OS"
                )
            self.worker_create_time_100ns = worker_m.create_time_100ns

        cpu_pct: float | None = None
        if (
            worker_m.cpu_s is not None
            and self._prev_cpu_s is not None
            and self._prev_mono_t is not None
            and now_mono > self._prev_mono_t
        ):
            cpu_pct = round(((worker_m.cpu_s - self._prev_cpu_s) / (now_mono - self._prev_mono_t)) * 100.0, 2)
        self._prev_cpu_s = worker_m.cpu_s
        self._prev_mono_t = now_mono

        child_pids = get_descendant_pids(self.worker_pid, table)
        child_priv_vals: list[float] = []
        child_handles_vals: list[int] = []
        unreadable_children = 0
        for cpid in child_pids:
            cm = get_process_metrics(cpid, table)
            if cm.alive:
                if cm.private_mb is not None:
                    child_priv_vals.append(cm.private_mb)
                else:
                    unreadable_children += 1
                if cm.handles is not None:
                    child_handles_vals.append(cm.handles)
                else:
                    unreadable_children += 1

        if not child_pids:
            child_priv_sum: float | None = 0.0
            child_handles_sum: int | None = 0
        else:
            child_priv_sum = round(sum(child_priv_vals), 3) if child_priv_vals else None
            child_handles_sum = sum(child_handles_vals) if child_handles_vals else None

        pool = ident.get("db_pool") or {}
        return {
            "launcher_pid": self.launcher_pid,
            "launcher_rss_mb": launcher_m.rss_mb,
            "worker_pid": self.worker_pid,
            "worker_verified": True,
            "worker_instance_id": self.worker_instance_id,
            "worker_restarted": restarted,
            "worker_restarts": self.worker_restart_count,
            "worker_rss_mb": worker_m.rss_mb,
            "worker_peak_rss_mb": worker_m.peak_rss_mb,
            "worker_private_mb": worker_m.private_mb,
            "worker_handles": worker_m.handles,
            "worker_threads": worker_m.threads if worker_m.threads is not None else ident.get("thread_count"),
            "worker_cpu_s": worker_m.cpu_s,
            "worker_cpu_pct": cpu_pct,
            "child_count": len(child_pids),
            "child_pids": child_pids,
            "child_private_mb_sum": child_priv_sum,
            "child_handles_sum": child_handles_sum,
            "child_unreadable_fields": unreadable_children,
            "asyncio_tasks": ident.get("asyncio_tasks"),
            "db_pool_size": pool.get("size"),
            "db_pool_checked_in": pool.get("checked_in"),
            "db_pool_checked_out": pool.get("checked_out"),
            "db_pool_overflow": pool.get("overflow"),
        }
