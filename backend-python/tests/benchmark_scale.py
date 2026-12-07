"""
Synthetic Scale Benchmark Suite (10,000 / 100,000 / 1,000,000 Salesforce records).

Measures:
  - Peak RSS memory (MB) via Windows GetProcessMemoryInfo (fallback resource/tracemalloc)
  - CPU time (seconds) and wall duration (seconds)
  - Encrypted workspace disk size (MB) & chunk count
  - Candidate pairs generated / evaluated, positive edges, clusters detected
  - Simulated Salesforce API request counts vs Org Limits (REST cursor & Bulk API 2.0)
  - UI Page query latency (50, 100, 200 records & duplicate groups)
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
from ctypes import wintypes
import gc
import json
import math
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.scanning.api_limit_guard import SalesforceApiLimitGuard
from app.scanning.job_manager import ScanJobManager

LEAD_DESCRIBE = {
    "name": "Lead",
    "label": "Lead",
    "custom": False,
    "queryable": True,
    "retrieveable": True,
    "fields": [
        {"name": "Id", "label": "Lead ID", "type": "id", "updateable": False, "createable": False},
        {"name": "FirstName", "label": "First Name", "type": "string", "updateable": True, "createable": True},
        {"name": "LastName", "label": "Last Name", "type": "string", "updateable": True, "createable": True},
        {"name": "Company", "label": "Company", "type": "string", "updateable": True, "createable": True},
        {"name": "Email", "label": "Email", "type": "email", "updateable": True, "createable": True},
        {"name": "Phone", "label": "Phone", "type": "phone", "updateable": True, "createable": True},
    ],
}


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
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
    ]


def get_memory_mb() -> Dict[str, float]:
    """Reads exact OS WorkingSet and PeakWorkingSet via Win32 K32GetProcessMemoryInfo / psapi."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        hproc = kernel32.GetCurrentProcess()
        pmc = _PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)

        k32_fn = getattr(kernel32, "K32GetProcessMemoryInfo", None)
        if k32_fn is not None:
            k32_fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
            k32_fn.restype = wintypes.BOOL
            if k32_fn(hproc, ctypes.byref(pmc), pmc.cb):
                return {
                    "currentRssMb": round(pmc.WorkingSetSize / (1024 * 1024), 2),
                    "peakRssMb": round(pmc.PeakWorkingSetSize / (1024 * 1024), 2),
                }

        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        p_fn = psapi.GetProcessMemoryInfo
        p_fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        p_fn.restype = wintypes.BOOL
        if p_fn(hproc, ctypes.byref(pmc), pmc.cb):
            return {
                "currentRssMb": round(pmc.WorkingSetSize / (1024 * 1024), 2),
                "peakRssMb": round(pmc.PeakWorkingSetSize / (1024 * 1024), 2),
            }
    except Exception:
        pass
    return {"currentRssMb": 0.0, "peakRssMb": 0.0}


class _PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_char * 260),
    ]


class _TreeMemoryMonitor:
    """Samples coordinator + all child worker processes periodically to measure true combined Peak RSS."""

    def __init__(self, root_pid: int, interval_s: float = 0.2) -> None:
        self.root_pid = int(root_pid)
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.peak_combined_mb = 0.0
        self.peak_worker_max_mb = 0.0
        self.max_child_count = 0

    def _sample_once(self) -> None:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
            if snap == wintypes.HANDLE(-1).value:
                return
            try:
                pe = _PROCESSENTRY32()
                pe.dwSize = ctypes.sizeof(_PROCESSENTRY32)
                parent_map: Dict[int, List[int]] = {}
                if kernel32.Process32First(snap, ctypes.byref(pe)):
                    while True:
                        parent_map.setdefault(int(pe.th32ParentProcessID), []).append(int(pe.th32ProcessID))
                        if not kernel32.Process32Next(snap, ctypes.byref(pe)):
                            break
            finally:
                kernel32.CloseHandle(snap)

            # BFS descendants of root_pid
            tree_pids = [self.root_pid]
            queue = [self.root_pid]
            seen = {self.root_pid}
            while queue:
                cur = queue.pop(0)
                for ch in parent_map.get(cur, ()):
                    if ch not in seen:
                        seen.add(ch)
                        tree_pids.append(ch)
                        queue.append(ch)

            self.max_child_count = max(self.max_child_count, len(tree_pids) - 1)
            k32_pmi = getattr(kernel32, "K32GetProcessMemoryInfo", None)
            if k32_pmi is None:
                return
            combined_bytes = 0
            for pid in tree_pids:
                h = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)
                if not h:
                    continue
                try:
                    pmc = _PROCESS_MEMORY_COUNTERS()
                    pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
                    if k32_pmi(h, ctypes.byref(pmc), pmc.cb):
                        combined_bytes += int(pmc.WorkingSetSize)
                        if pid != self.root_pid:
                            w_peak_mb = pmc.PeakWorkingSetSize / (1024 * 1024)
                            if w_peak_mb > self.peak_worker_max_mb:
                                self.peak_worker_max_mb = w_peak_mb
                finally:
                    kernel32.CloseHandle(h)
            comb_mb = combined_bytes / (1024 * 1024)
            if comb_mb > self.peak_combined_mb:
                self.peak_combined_mb = comb_mb
        except Exception:
            pass

    def start(self) -> None:
        self._sample_once()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            self._sample_once()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._sample_once()


_CONSONANTS = "bcdfghjklmnpqrstvwxz"
_VOWELS = "aeiouy"


def _encode_diverse_name(val: int, prefix: str = "") -> str:
    """Produces phonetically distinct strings so Metaphone/tokens mimic real 1M CRM cardinality."""
    import hashlib
    h = hashlib.blake2b(str(val).encode("ascii"), digest_size=8).digest()
    chars: List[str] = []
    for pos in range(8):
        if pos % 2 == 0:
            chars.append(_CONSONANTS[h[pos] % len(_CONSONANTS)])
        else:
            chars.append(_VOWELS[h[pos] % len(_VOWELS)])
    return f"{prefix}{''.join(chars).capitalize()}{val % 1000:03d}"


def generate_synthetic_chunk(start_idx: int, count: int, dup_ratio: float = 0.10) -> List[Dict[str, Any]]:
    """
    Generates realistic Lead records cleanly in bounded chunks:
      - `dup_ratio` of records form planted duplicate pairs spanning chunks with realistic
        minor formatting variations; remaining records have diverse phonetic names, unique
        corporate domains, and unique 10-digit NANP phone numbers (modeling 1M real CRM rows).
    """
    out: List[Dict[str, Any]] = []
    dup_mod = max(2, int(round(dup_ratio * 20)))
    for offset in range(count):
        idx = start_idx + offset
        slot = idx % 20
        if slot < dup_mod:
            pair_id = idx // 2
            fn = _encode_diverse_name(pair_id, "F")
            ln = _encode_diverse_name(pair_id + 17, "L")
            comp = f"{_encode_diverse_name(pair_id + 53)} Holdings"
            email = f"contact.{pair_id}@dom{pair_id}.example.com"
            # Unique 10-digit US NANP number from pair_id
            area = 200 + (pair_id % 700)
            exch = 200 + ((pair_id // 700) % 700)
            line = (pair_id // 490000) * 1000 + (pair_id % 1000)
            phone = f"{area:03d}{exch:03d}{line % 10000:04d}"
            if idx % 2 == 1:
                phone = f"({phone[:3]}) {phone[3:6]}-{phone[6:]}"
        else:
            fn = _encode_diverse_name(idx + 999983)
            ln = _encode_diverse_name(idx * 7 + 123457)
            comp = f"{_encode_diverse_name(idx * 13 + 7717)} Group"
            email = f"u.{idx}@firm{idx}.invalid"
            # Unique 10-digit NANP number strictly bijective on idx in 200..999 ranges
            p_num = idx + 10_000_000
            area = 200 + (p_num // 1_000_000) % 700
            exch = 200 + ((p_num // 10_000) % 700)
            line = p_num % 10_000
            phone = f"{area:03d}{exch:03d}{line:04d}"
        out.append(
            {
                "Id": f"00QBENCH{idx:010d}",
                "FirstName": fn,
                "LastName": ln,
                "Company": comp,
                "Email": email,
                "Phone": phone,
            }
        )
    return out


async def run_scale_benchmark(total_records: int, chunk_size: int, base_dir: Path) -> Dict[str, Any]:
    gc.collect()
    mem_before = get_memory_mb()
    mem_monitor = _TreeMemoryMonitor(os.getpid(), interval_s=0.2)
    mem_monitor.start()
    cpu_start = time.process_time()
    wall_start = time.perf_counter()

    guard = SalesforceApiLimitGuard(base_interval_ms=0.0)
    mgr = ScanJobManager(workspaces_base_dir=base_dir, limit_guard=guard)
    org_id = f"00DBENCH{total_records:010d}"

    synthetic_gen_seconds = 0.0

    async def synthetic_chunk_source(_ws, on_chunk):
        nonlocal synthetic_gen_seconds
        cid = 0
        for start_idx in range(0, total_records, chunk_size):
            batch_n = min(chunk_size, total_records - start_idx)
            tg0 = time.perf_counter()
            recs = generate_synthetic_chunk(start_idx, batch_n, dup_ratio=0.10)
            synthetic_gen_seconds += time.perf_counter() - tg0
            strat = "BULK_2_0" if total_records >= 5000 else "REST"
            await on_chunk(recs, cid, total_records, strat)
            del recs
            cid += 1

    # Bypass OAuth token requirement on ScanJobManager via isolated dummy auth seed
    from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage

    auth = OrgAuthorization(org_id, "https://bench.my.salesforce.com", "SANDBOX")
    auth.set_session_tokens("bench_synthetic_token", 3600)
    oauth_token_storage.authorized_orgs[org_id] = auth
    oauth_token_storage.active_org_id = org_id

    job = mgr.start_job(
        s_object_type="Lead",
        org_id=org_id,
        chunk_size=chunk_size,
        bulk_threshold=5000,
        custom_chunk_source=synthetic_chunk_source,
        describe_meta_override=LEAD_DESCRIBE,
    )
    await mgr._tasks[job["scanId"]]
    final_job = mgr.get_job(job["scanId"])

    # Measure pagination read latencies across 50, 100, and 200 page sizes
    page_timings_ms: Dict[str, float] = {}
    for ps in (50, 100, 200):
        t0 = time.perf_counter()
        p1 = mgr.get_results_page(job["scanId"], page=1, page_size=ps)
        t1 = time.perf_counter()
        page_timings_ms[f"clusters_{ps}"] = round((t1 - t0) * 1000.0, 2)
        assert p1["totalClusters"] == final_job["duplicateGroupsFound"]

        t2 = time.perf_counter()
        r1 = mgr.get_records_page(job["scanId"], page=1, page_size=ps)
        t3 = time.perf_counter()
        page_timings_ms[f"records_{ps}"] = round((t3 - t2) * 1000.0, 2)
        assert r1["totalRecords"] == total_records

    wall_end = time.perf_counter()
    cpu_end = time.process_time()
    mem_monitor.stop()
    mem_after = get_memory_mb()

    stats = mgr.get_stats(job["scanId"])
    # Simulated Salesforce API request estimate (1 COUNT + Describe + N chunks for REST or 1 create + polls + locator streams for Bulk 2.0)
    rest_calls_needed = 2 + math.ceil(total_records / 2000)
    bulk_calls_needed = 3 + math.ceil(total_records / 50000)  # 50k CSV rows per Sforce-Locator chunk

    total_wall_s = round(wall_end - wall_start, 2)
    synth_gen_s = round(synthetic_gen_seconds, 2)
    pure_pipeline_s = round(max(0.01, total_wall_s - synth_gen_s), 2)
    timings_out = dict(stats.get("timingsSeconds") or {})
    if "retrievalAndIndexChunking" in timings_out:
        timings_out["retrievalAndIndexNetOfSyntheticGen"] = round(
            max(0.0, float(timings_out["retrievalAndIndexChunking"]) - synth_gen_s), 3
        )

    result = {
        "records": total_records,
        "chunkSize": chunk_size,
        "state": final_job["state"],
        "wallSeconds": total_wall_s,
        "syntheticGenerationSeconds": synth_gen_s,
        "purePipelineSeconds": pure_pipeline_s,
        "cpuSeconds": round(cpu_end - cpu_start, 2),
        "throughputRecsPerSec": round(total_records / max(0.001, total_wall_s), 1),
        "purePipelineThroughputRecsPerSec": round(total_records / max(0.001, pure_pipeline_s), 1),
        "memoryBeforeMb": mem_before["currentRssMb"],
        "memoryAfterMb": mem_after["currentRssMb"],
        "peakRssMb": mem_after["peakRssMb"],
        "peakWorkerMaxRssMb": round(mem_monitor.peak_worker_max_mb, 2),
        "peakCombinedTreeRssMb": round(max(mem_after["peakRssMb"], mem_monitor.peak_combined_mb), 2),
        "maxWorkerProcessesObserved": mem_monitor.max_child_count,
        "diskWorkspaceMb": round((stats.get("diskUsageBytes") or 0) / (1024 * 1024), 2),
        "candidatePairsGenerated": stats.get("candidatePairsGenerated"),
        "candidatePairsEvaluated": stats.get("candidatePairsEvaluated"),
        "positiveMatchEdges": stats.get("positiveMatchEdges"),
        "duplicateGroupsFound": stats.get("duplicateGroupsFound"),
        "duplicateRecordsFound": stats.get("duplicateRecordsFound"),
        "expectedPlantedGroups": total_records // 20,
        "timingsSeconds": timings_out,
        "paginationLatencyMs": page_timings_ms,
        "simulatedSalesforceApiCalls": {
            "restCursorModel": rest_calls_needed,
            "bulk20Model": bulk_calls_needed,
        },
    }

    mgr.cleanup_job(job["scanId"])
    return result


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", nargs="+", type=int, default=[10000, 100000])
    parser.add_argument("--chunk-size", type=int, default=10000)
    args = parser.parse_args()

    tmp_root = Path(tempfile.mkdtemp(prefix="dqm_bench_"))
    try:
        reports = []
        for n in args.sizes:
            res = await run_scale_benchmark(n, args.chunk_size, tmp_root)
            reports.append(res)
            print(json.dumps(res, indent=2), flush=True)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
