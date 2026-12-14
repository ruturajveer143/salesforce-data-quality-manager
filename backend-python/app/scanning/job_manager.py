"""Managed background scan job orchestrator with checkpointing, cancellation, recovery, and stats."""

from __future__ import annotations

import asyncio
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from app.core.config import settings
from app.matching.blocking import BlockingConfig
from app.matching.field_eligibility import get_eligible_matching_fields_from_describe, normalize_selected_fields
from app.matching.rapid_matcher import RapidIdentityMatcher
from app.scanning.api_limit_guard import (
    SalesforceApiLimitGuard,
    SalesforceAuthExpiredError,
    SalesforceLimitExceededError,
    SalesforcePermissionError,
    TransientSalesforceError,
    api_limit_guard,
)
from app.scanning.salesforce_retriever import (
    SalesforceScaleRetriever,
    ScanCancelledError,
)
from app.scanning.scalable_engine import ScalePipelineConfig, ScalableDuplicateEngine, detect_physical_core_count
from app.scanning.workspace import (
    ScanWorkspace,
    WorkspaceStorageError,
    list_scan_workspaces,
)

JOB_STATES = {
    "QUEUED",
    "RETRIEVING",
    "INDEXING",
    "MATCHING",
    "CLUSTERING",
    "COMPLETED",
    "CANCELLING",
    "CANCELLED",
    "FAILED",
    "PAUSED_LIMIT",
}
ACTIVE_STATES = {"QUEUED", "RETRIEVING", "INDEXING", "MATCHING", "CLUSTERING", "CANCELLING"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_process_rss_mb() -> Optional[float]:
    """Reads current process working set / RSS cleanly on Windows via kernel32 without extra deps."""
    try:
        import sys
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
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

            psapi = ctypes.windll.psapi
            kernel32 = ctypes.windll.kernel32
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return round(pmc.WorkingSetSize / (1024 * 1024), 2)
    except Exception:
        pass
    return None


class ScanJobConflictError(RuntimeError):
    """Raised when another large scan is already active for the same organization."""


class ScanJobManager:
    """
    Coordinates asynchronous background duplicate detection jobs backed by isolated
    DPAPI + AES-256-GCM encrypted workspaces.
    """

    def __init__(
        self,
        workspaces_base_dir: Optional[Path] = None,
        limit_guard: Optional[SalesforceApiLimitGuard] = None,
        retriever: Optional[SalesforceScaleRetriever] = None,
        default_chunk_size: int = 5000,
        default_bulk_threshold: int = 5000,
    ):
        self.workspaces_base_dir = workspaces_base_dir
        self.limit_guard = limit_guard or api_limit_guard
        self.retriever = retriever or SalesforceScaleRetriever(limit_guard=self.limit_guard)
        self.default_chunk_size = max(100, int(default_chunk_size))
        self.default_bulk_threshold = max(100, int(default_bulk_threshold))

        self._lock = threading.RLock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._workspaces: Dict[str, ScanWorkspace] = {}
        self._tasks: Dict[str, asyncio.Task] = {}
        self._cancel_flags: Dict[str, bool] = {}

        self.recover_interrupted_workspaces()

    def _base_dir(self) -> Path:
        return (self.workspaces_base_dir or (settings.dqm_dir / "scan-workspaces")).resolve()

    def recover_interrupted_workspaces(self) -> None:
        """Marks interrupted workspaces from previous process runs as recoverable FAILED/PAUSED_LIMIT."""
        for mf in list_scan_workspaces(self._base_dir()):
            sid = mf.get("scanId")
            if not sid:
                continue
            state = str(mf.get("state") or "FAILED")
            if state in ACTIVE_STATES:
                mf["state"] = "FAILED"
                mf["error"] = mf.get("error") or "Scan was interrupted when the backend stopped; checkpoint preserved for Resume."
                mf["interruptedAt"] = _now_iso()
                mf["recoverable"] = True
                try:
                    ws = self._get_or_open_workspace(sid, create=False)
                    ws.write_manifest(mf)
                except Exception:
                    pass
            with self._lock:
                self._jobs.setdefault(sid, mf)

    def _get_or_open_workspace(self, scan_id: str, create: bool = False) -> ScanWorkspace:
        with self._lock:
            ws = self._workspaces.get(scan_id)
            if ws is not None:
                return ws
        ws = ScanWorkspace(scan_id=scan_id, base_dir=self._base_dir(), create=create)
        with self._lock:
            self._workspaces[scan_id] = ws
        return ws

    def _persist_job_manifest(self, scan_id: str) -> None:
        with self._lock:
            job = dict(self._jobs[scan_id])
        ws = self._get_or_open_workspace(scan_id, create=False)
        job["diskUsageBytes"] = ws.compute_disk_usage_bytes()
        ws.write_manifest(job)
        with self._lock:
            self._jobs[scan_id]["diskUsageBytes"] = job["diskUsageBytes"]

    def _is_cancelled(self, scan_id: str) -> bool:
        with self._lock:
            return bool(self._cancel_flags.get(scan_id, False))

    def get_job(self, scan_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(scan_id)
            if job is not None:
                snap = dict(job)
                snap["apiUsage"] = self.limit_guard.get_usage_snapshot(snap.get("orgId"))
                return snap
        # Try loading lazily from disk workspace manifest
        try:
            ws = self._get_or_open_workspace(scan_id, create=False)
            mf = ws.read_manifest()
            if mf:
                with self._lock:
                    self._jobs[scan_id] = mf
                snap = dict(mf)
                snap["apiUsage"] = self.limit_guard.get_usage_snapshot(snap.get("orgId"))
                return snap
        except Exception:
            pass
        return None

    def list_jobs(self, org_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            vals = [dict(j) for j in self._jobs.values() if not org_id or j.get("orgId") == org_id]
        vals.sort(key=lambda j: j.get("createdAt") or "", reverse=True)
        return vals

    def start_job(
        self,
        s_object_type: str,
        org_id: str,
        default_region: str = "US",
        enforce_explicit_country_code: bool = False,
        selected_fields: Optional[List[str]] = None,
        blocking_strategies: Optional[List[str]] = None,
        max_block_size: int = 50,
        retrieval_strategy: str = "AUTO",
        chunk_size: Optional[int] = None,
        bulk_threshold: Optional[int] = None,
        max_records: Optional[int] = None,
        custom_chunk_source: Optional[Callable[[Any, Any], Any]] = None,
        describe_meta_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from app.salesforce.record_service import salesforce_record_service

        canonical = salesforce_record_service.canonicalize_object(s_object_type)
        eff_org_id = (org_id or "DISCONNECTED").strip() or "DISCONNECTED"
        scan_id = f"scan_{int(time.time())}_{secrets.token_hex(4)}"

        acquired, conflicting_scan_id = self.limit_guard.try_acquire_scan_slot(eff_org_id, scan_id)
        if not acquired:
            raise ScanJobConflictError(
                f"Another scan ({conflicting_scan_id}) is already running for organization {eff_org_id}."
            )

        try:
            ws = self._get_or_open_workspace(scan_id, create=True)
            ws.describe_meta = describe_meta_override
            eff_chunk_size = max(100, int(chunk_size or self.default_chunk_size))
            eff_bulk_thresh = max(100, int(bulk_threshold or self.default_bulk_threshold))
            sel_norm = normalize_selected_fields(selected_fields) or []

            manifest: Dict[str, Any] = {
                "scanId": scan_id,
                "orgId": eff_org_id,
                "sObjectType": canonical,
                "state": "QUEUED",
                "stage": "QUEUED",
                "retrievalStrategyRequested": (retrieval_strategy or "AUTO").upper(),
                "retrievalStrategyUsed": None,
                "defaultRegion": default_region or "US",
                "enforceExplicitCountryCode": bool(enforce_explicit_country_code),
                "selectedFieldsUsed": sel_norm,
                "blockingStrategies": blocking_strategies,
                "maxBlockSize": int(max_block_size or 50),
                "chunkSize": eff_chunk_size,
                "bulkThreshold": eff_bulk_thresh,
                "maxRecords": int(max_records) if max_records else None,
                "dpapiProtected": ws.crypto.dpapi_active,
                "totalExpectedRecords": None,
                "recordsRetrieved": 0,
                "recordsProcessed": 0,
                "candidatePairsGenerated": 0,
                "candidatePairsEvaluated": 0,
                "positiveMatchEdges": 0,
                "duplicateGroupsFound": 0,
                "duplicateRecordsFound": 0,
                "qualityIssuesFound": 0,
                "retrievalProgressPct": 0.0,
                "processingProgressPct": 0.0,
                "diskUsageBytes": 0,
                "peakRssMb": _get_process_rss_mb(),
                "error": None,
                "pausedReason": None,
                "cooldownUntil": None,
                "recoverable": False,
                "createdAt": _now_iso(),
                "startedAt": None,
                "completedAt": None,
                "timingsSeconds": {},
            }
            ws.write_manifest(manifest)
            with self._lock:
                self._jobs[scan_id] = manifest
                self._cancel_flags[scan_id] = False

            task = asyncio.create_task(
                self._execute_scan_pipeline(
                    scan_id=scan_id,
                    custom_chunk_source=custom_chunk_source,
                    describe_meta_override=describe_meta_override,
                )
            )
            with self._lock:
                self._tasks[scan_id] = task
            return self.get_job(scan_id) or manifest
        except Exception:
            self.limit_guard.release_scan_slot(eff_org_id, scan_id)
            raise

    async def cancel_job(self, scan_id: str) -> Optional[Dict[str, Any]]:
        job = self.get_job(scan_id)
        if not job:
            return None
        state = job.get("state")
        with self._lock:
            self._cancel_flags[scan_id] = True
            task = self._tasks.get(scan_id)

        if state in ACTIVE_STATES and task and not task.done():
            with self._lock:
                self._jobs[scan_id]["state"] = "CANCELLING"
                self._jobs[scan_id]["stage"] = "CANCELLING"
            self._persist_job_manifest(scan_id)
            return self.get_job(scan_id)

        if state in ("QUEUED", "PAUSED_LIMIT", "FAILED", "RETRIEVING", "INDEXING", "MATCHING", "CLUSTERING"):
            with self._lock:
                self._jobs[scan_id]["state"] = "CANCELLED"
                self._jobs[scan_id]["stage"] = "CANCELLED"
                self._jobs[scan_id]["completedAt"] = _now_iso()
            self._persist_job_manifest(scan_id)
        return self.get_job(scan_id)

    async def resume_job(
        self,
        scan_id: str,
        bypass_cooldown: bool = False,
        custom_chunk_source: Optional[Callable[[Any, Any], Any]] = None,
        describe_meta_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        job = self.get_job(scan_id)
        if not job:
            raise FileNotFoundError(f"Scan job '{scan_id}' not found.")

        state = job.get("state")
        if state in ACTIVE_STATES:
            raise ScanJobConflictError(f"Scan job '{scan_id}' is already running ({state}).")
        if state == "COMPLETED":
            return job
        if state == "CANCELLED":
            raise RuntimeError(f"Scan job '{scan_id}' was cancelled cleanly and cannot be resumed.")

        eff_org_id = str(job.get("orgId") or "DISCONNECTED")
        acquired, conflicting_id = self.limit_guard.try_acquire_scan_slot(eff_org_id, scan_id)
        if not acquired:
            raise ScanJobConflictError(
                f"Another scan ({conflicting_id}) is already running for organization {eff_org_id}."
            )

        try:
            # Respect active Salesforce cooldown unless cooldown has expired or user explicitly confirms retry
            st = self.limit_guard._get_state(eff_org_id)
            now = time.time()
            if st.paused_until > now:
                if bypass_cooldown:
                    st.paused_until = 0.0
                    st.paused_reason = None
                else:
                    rem = round(st.paused_until - now, 1)
                    raise SalesforceLimitExceededError(
                        st.paused_reason or f"Salesforce limit cooldown active ({rem}s remaining).",
                        retry_after_seconds=rem,
                    )

            ws = self._get_or_open_workspace(scan_id, create=False)
            with self._lock:
                self._cancel_flags[scan_id] = False
                self._jobs[scan_id]["state"] = "QUEUED"
                self._jobs[scan_id]["error"] = None
                self._jobs[scan_id]["pausedReason"] = None
                self._jobs[scan_id]["cooldownUntil"] = None
            ws.write_manifest(self._jobs[scan_id])

            task = asyncio.create_task(
                self._execute_scan_pipeline(
                    scan_id=scan_id,
                    custom_chunk_source=custom_chunk_source,
                    describe_meta_override=describe_meta_override or ws.describe_meta,
                )
            )
            with self._lock:
                self._tasks[scan_id] = task
            return self.get_job(scan_id)
        except Exception:
            self.limit_guard.release_scan_slot(eff_org_id, scan_id)
            raise

    def cleanup_job(self, scan_id: str) -> bool:
        job = self.get_job(scan_id)
        if job and job.get("state") in ACTIVE_STATES:
            raise ScanJobConflictError(f"Cannot clean up active scan job '{scan_id}' while in state {job.get('state')}.")
        with self._lock:
            ws = self._workspaces.pop(scan_id, None)
            self._jobs.pop(scan_id, None)
            self._tasks.pop(scan_id, None)
            self._cancel_flags.pop(scan_id, None)
        if ws is None:
            try:
                ws = ScanWorkspace(scan_id=scan_id, base_dir=self._base_dir(), create=False)
            except FileNotFoundError:
                return False
        return ws.cleanup()

    def _update_job_fields(self, scan_id: str, **updates: Any) -> None:
        with self._lock:
            job = self._jobs.get(scan_id)
            if job is None:
                return
            job.update(updates)
            rss = _get_process_rss_mb()
            if rss is not None:
                prev_peak = job.get("peakRssMb") or 0.0
                job["peakRssMb"] = max(prev_peak, rss)

    async def _execute_scan_pipeline(
        self,
        scan_id: str,
        custom_chunk_source: Optional[Callable[[Any, Any], Any]] = None,
        describe_meta_override: Optional[Dict[str, Any]] = None,
    ) -> None:
        from app.salesforce.record_service import evaluate_object_capabilities, salesforce_record_service

        job = self.get_job(scan_id)
        if not job:
            return
        org_id = str(job.get("orgId") or "DISCONNECTED")
        s_object_type = str(job.get("sObjectType") or "Account")
        ws = self._get_or_open_workspace(scan_id, create=False)
        t_start = time.perf_counter()

        try:
            self._update_job_fields(scan_id, startedAt=job.get("startedAt") or _now_iso(), state="RETRIEVING", stage="RETRIEVING")
            self._persist_job_manifest(scan_id)

            describe_meta = describe_meta_override or ws.describe_meta
            if describe_meta is None:
                try:
                    describe_meta = await salesforce_record_service.describe_object(s_object_type)
                except Exception:
                    describe_meta = None
            ws.describe_meta = describe_meta

            # Capability check before scanning
            if describe_meta is not None:
                caps = evaluate_object_capabilities(describe_meta)
                if describe_meta.get("queryable") is False or not caps.get("duplicateDetectionSupported"):
                    raise SalesforcePermissionError(caps.get("unsupportedReason") or f"Object '{s_object_type}' does not support duplicate detection.")
                eligible = get_eligible_matching_fields_from_describe(describe_meta)
                if not eligible:
                    self._update_job_fields(
                        scan_id,
                        state="COMPLETED",
                        stage="COMPLETED",
                        retrievalProgressPct=100.0,
                        processingProgressPct=100.0,
                        completedAt=_now_iso(),
                    )
                    self._persist_job_manifest(scan_id)
                    return

            bcfg = BlockingConfig.from_list(
                job.get("blockingStrategies"),
                max_block_size=int(job.get("maxBlockSize") or 50),
            )
            chunk_sz = int(job.get("chunkSize") or self.default_chunk_size)
            engine = ScalableDuplicateEngine(
                workspace=ws,
                s_object_type=s_object_type,
                describe_meta=describe_meta,
                selected_fields=job.get("selectedFieldsUsed") or None,
                blocking_config=bcfg,
                default_region=str(job.get("defaultRegion") or "US"),
                enforce_explicit_country_code=bool(job.get("enforceExplicitCountryCode")),
                pipeline_config=ScalePipelineConfig(chunk_size=chunk_sz),
            )

            # Restore prior quality counts if resuming past indexing
            q_cp = ws.read_checkpoint("quality")
            if q_cp:
                engine.quality_issues_total = int(q_cp.get("totalCount") or 0)

            t_ret_start = time.perf_counter()
            indexed_total = int(job.get("recordsProcessed") or 0)
            submitted_total = indexed_total
            mp_pool = None
            mp_workers = min(4, max(1, detect_physical_core_count()))
            chunk_queue: asyncio.Queue = asyncio.Queue(maxsize=max(4, mp_workers * 2))
            _QUEUE_DONE = object()
            _chunks_logged = 0

            def _ensure_pool_if_large(expected_total: Optional[int], chunk_id: int) -> None:
                nonlocal mp_pool
                if mp_pool is not None or mp_workers <= 1 or not ws.key_path.is_file():
                    return
                if (expected_total is not None and expected_total >= 15000) or chunk_id >= 3:
                    mp_pool = engine.create_worker_pool(mp_workers)

            async def _record_worker_index_res(res: Dict[str, Any], expected_total: Optional[int], used_strategy: str) -> None:
                nonlocal indexed_total, _chunks_logged
                ws.register_record_chunk(
                    res["chunkId"],
                    res["startIdx"],
                    res["recordCount"],
                    res["fileName"],
                )
                indexed_total += int(res["recordCount"])
                engine.quality_issues_total += int(res["qualityCount"])
                rem_cap = max(0, engine.cfg.quality_preview_cap - len(engine.quality_previews))
                if rem_cap > 0 and res.get("qualityPreviews"):
                    engine.quality_previews.extend(res["qualityPreviews"][:rem_cap])
                _chunks_logged += 1
                if (_chunks_logged & 3) == 0 or (expected_total and indexed_total >= expected_total):
                    ws.write_checkpoint("quality", {"totalCount": engine.quality_issues_total})
                ret_pct = (
                    min(100.0, round((indexed_total / expected_total) * 100.0, 1))
                    if expected_total and expected_total > 0
                    else 0.0
                )
                self._update_job_fields(
                    scan_id,
                    retrievalStrategyUsed=used_strategy,
                    totalExpectedRecords=expected_total,
                    recordsRetrieved=indexed_total,
                    recordsProcessed=indexed_total,
                    qualityIssuesFound=engine.quality_issues_total,
                    retrievalProgressPct=ret_pct,
                    processingProgressPct=round(ret_pct * 0.35, 1),
                )
                if (_chunks_logged & 3) == 0 or (expected_total and indexed_total >= expected_total):
                    self._persist_job_manifest(scan_id)

            async def _index_consumer() -> None:
                nonlocal indexed_total, submitted_total
                pending: Dict[asyncio.Future, Tuple[Optional[int], str]] = {}
                max_inflight = max(4, mp_workers * 2)
                preview_dispatched = len(engine.quality_previews)

                async def _harvest_one_or_more(wait_all: bool = False) -> None:
                    while pending:
                        if not wait_all and len(pending) < max_inflight:
                            done_now = [af for af in pending if af.done()]
                            if not done_now:
                                break
                            for af in done_now:
                                exp0, strat0 = pending.pop(af)
                                res = af.result()
                                await _record_worker_index_res(res, exp0, strat0)
                            break
                        done_set, _ = await asyncio.wait(
                            pending.keys(), return_when=asyncio.FIRST_COMPLETED
                        )
                        for af in done_set:
                            exp0, strat0 = pending.pop(af)
                            res = af.result()
                            await _record_worker_index_res(res, exp0, strat0)

                try:
                    while True:
                        item = await chunk_queue.get()
                        try:
                            if item is _QUEUE_DONE:
                                break
                            chunk_records, chunk_id, expected_total, used_strategy = item
                            if self._is_cancelled(scan_id):
                                raise ScanCancelledError("Scan cancelled cleanly.")

                            _ensure_pool_if_large(expected_total, chunk_id)
                            if mp_pool is not None:
                                from app.scanning.mp_workers import worker_index_chunk
                                ws.ensure_disk_headroom(1024 * 1024)
                                start_idx = submitted_total
                                submitted_total += len(chunk_records)
                                rem_cap = max(0, engine.cfg.quality_preview_cap - preview_dispatched)
                                # Cap concurrent preview extraction once early chunks satisfy quality cap
                                if rem_cap > 0:
                                    preview_dispatched += min(rem_cap, len(chunk_records))
                                cfut = mp_pool.submit(worker_index_chunk, chunk_id, start_idx, chunk_records, rem_cap)
                                afut = asyncio.wrap_future(cfut)
                                pending[afut] = (expected_total, used_strategy)
                                await _harvest_one_or_more(wait_all=False)
                                continue

                            start_idx = submitted_total
                            submitted_total += len(chunk_records)
                            await asyncio.to_thread(engine.index_chunk, chunk_id, start_idx, chunk_records)
                            indexed_total = start_idx + len(chunk_records)
                            ws.write_checkpoint("quality", {"totalCount": engine.quality_issues_total})
                            ret_pct = (
                                min(100.0, round((indexed_total / expected_total) * 100.0, 1))
                                if expected_total and expected_total > 0
                                else 0.0
                            )
                            self._update_job_fields(
                                scan_id,
                                retrievalStrategyUsed=used_strategy,
                                totalExpectedRecords=expected_total,
                                recordsRetrieved=indexed_total,
                                recordsProcessed=indexed_total,
                                qualityIssuesFound=engine.quality_issues_total,
                                retrievalProgressPct=ret_pct,
                                processingProgressPct=round(ret_pct * 0.35, 1),
                            )
                            self._persist_job_manifest(scan_id)
                        finally:
                            chunk_queue.task_done()
                    await _harvest_one_or_more(wait_all=True)
                    ws.write_checkpoint("quality", {"totalCount": engine.quality_issues_total})
                    self._persist_job_manifest(scan_id)
                except Exception:
                    for af in list(pending.keys()):
                        af.cancel()
                    raise

            async def _on_chunk(chunk_records: List[Dict[str, Any]], chunk_id: int, expected_total: Optional[int], used_strategy: str) -> None:
                if self._is_cancelled(scan_id):
                    raise ScanCancelledError("Scan cancelled cleanly.")
                await chunk_queue.put((chunk_records, chunk_id, expected_total, used_strategy))

            async def _on_ret_progress(info: Dict[str, Any]) -> None:
                exp = info.get("expectedTotal")
                ret = info.get("retrievedCount") or 0
                pct = min(100.0, round((ret / exp) * 100.0, 1)) if exp else 0.0
                self._update_job_fields(
                    scan_id,
                    retrievalStrategyUsed=info.get("strategy"),
                    totalExpectedRecords=exp,
                    recordsRetrieved=ret,
                    retrievalProgressPct=pct,
                )

            try:
                consumer_task = asyncio.create_task(_index_consumer())
                try:
                    if custom_chunk_source is not None:
                        ret_cp = ws.read_checkpoint("retrieval") or {}
                        if not ret_cp.get("completed"):
                            maybe_coro = custom_chunk_source(ws, _on_chunk)
                            if asyncio.iscoroutine(maybe_coro):
                                await maybe_coro
                            await chunk_queue.put(_QUEUE_DONE)
                            await consumer_task
                            ws.write_checkpoint(
                                "retrieval",
                                {"strategy": "SYNTHETIC", "retrievedCount": indexed_total, "expectedTotal": indexed_total, "completed": True},
                            )
                        else:
                            await chunk_queue.put(_QUEUE_DONE)
                            await consumer_task
                    else:
                        await self.retriever.retrieve_into_workspace(
                            workspace=ws,
                            s_object_type=s_object_type,
                            org_id=org_id,
                            selected_fields=job.get("selectedFieldsUsed") or None,
                            requested_strategy=str(job.get("retrievalStrategyRequested") or "AUTO"),
                            bulk_threshold=int(job.get("bulkThreshold") or self.default_bulk_threshold),
                            rest_batch_size=chunk_sz,
                            bulk_chunk_size=chunk_sz,
                            max_records=job.get("maxRecords"),
                            on_chunk=_on_chunk,
                            on_progress=_on_ret_progress,
                            cancel_check=lambda: self._is_cancelled(scan_id),
                        )
                        await chunk_queue.put(_QUEUE_DONE)
                        await consumer_task
                except Exception as exc:
                    if not consumer_task.done():
                        if isinstance(exc, ScanCancelledError) or self._is_cancelled(scan_id):
                            consumer_task.cancel()
                        else:
                            try:
                                await chunk_queue.put(_QUEUE_DONE)
                            except Exception:
                                consumer_task.cancel()
                        try:
                            await consumer_task
                        except BaseException:
                            pass
                    raise

                if not (ws.results_dir / "quality_summary.enc").is_file() or engine.quality_previews:
                    await asyncio.to_thread(engine.finalize_quality_previews)
                t_ret_elapsed = round(time.perf_counter() - t_ret_start, 3)

                # Release Salesforce chunk cache temporarily between stages cleanly
                ws.clear_chunk_cache()
                final_ret_cp = ws.read_checkpoint("retrieval") or {}
                total_recs = int(final_ret_cp.get("retrievedCount") or indexed_total)
                self._update_job_fields(
                    scan_id,
                    recordsRetrieved=total_recs,
                    recordsProcessed=total_recs,
                    retrievalProgressPct=100.0,
                    state="INDEXING",
                    stage="INDEXING",
                    processingProgressPct=40.0,
                )
                self._persist_job_manifest(scan_id)

                # Lazily spawn worker pool before pair_gen / matching if not yet spawned and multi-chunk
                if mp_pool is None and mp_workers > 1 and ws.key_path.is_file():
                    _, c_meta = ws.get_chunk_bounds()
                    if len(c_meta) >= 4:
                        mp_pool = engine.create_worker_pool(mp_workers)

                # Stage 2: Disk-backed candidate pair generation
                t_idx_start = time.perf_counter()

                def _on_pair_progress(cp_info: Dict[str, Any]) -> None:
                    part = int(cp_info.get("lastCompletedPart", -1)) + 1
                    pct = 40.0 + round((part / engine.cfg.index_partitions) * 20.0, 1)
                    self._update_job_fields(
                        scan_id,
                        candidatePairsGenerated=int(cp_info.get("rawPairsEmitted") or 0),
                        processingProgressPct=pct,
                    )

                pair_stats = await asyncio.to_thread(
                    engine.generate_candidate_pair_buckets,
                    lambda: self._is_cancelled(scan_id),
                    _on_pair_progress,
                    mp_pool,
                )
                t_idx_elapsed = round(time.perf_counter() - t_idx_start, 3)

                # Stage 3: Incremental chunk-local pairwise matching
                self._update_job_fields(scan_id, state="MATCHING", stage="MATCHING", processingProgressPct=60.0)
                self._persist_job_manifest(scan_id)
                t_match_start = time.perf_counter()

                def _on_match_progress(cp_info: Dict[str, Any]) -> None:
                    pb = int(cp_info.get("lastCompletedBucket", -1)) + 1
                    tot_b = max(1, int(cp_info.get("totalBuckets") or engine.cfg.pair_buckets))
                    pct = 60.0 + round((pb / tot_b) * 25.0, 1)
                    self._update_job_fields(
                        scan_id,
                        candidatePairsEvaluated=int(cp_info.get("evaluatedPairs") or 0),
                        positiveMatchEdges=int(cp_info.get("positiveEdges") or 0),
                        processingProgressPct=pct,
                    )
                    self._persist_job_manifest(scan_id)

                match_stats = await asyncio.to_thread(
                    engine.evaluate_candidate_pair_buckets,
                    lambda: self._is_cancelled(scan_id),
                    _on_match_progress,
                    mp_pool,
                )
                t_match_elapsed = round(time.perf_counter() - t_match_start, 3)

                # Stage 4: Global connected-component complete-linkage clustering (parallel batch survivorship)
                self._update_job_fields(scan_id, state="CLUSTERING", stage="CLUSTERING", processingProgressPct=85.0)
                self._persist_job_manifest(scan_id)
                t_clust_start = time.perf_counter()

                def _on_clust_progress(cp_info: Dict[str, Any]) -> None:
                    done_c = int(cp_info.get("processedComponents") or 0)
                    tot_c = int(cp_info.get("totalComponents") or 1)
                    pct = 85.0 + round((done_c / max(1, tot_c)) * 15.0, 1)
                    self._update_job_fields(
                        scan_id,
                        duplicateGroupsFound=int(cp_info.get("clustersCount") or 0),
                        duplicateRecordsFound=int(cp_info.get("duplicateRecordsCount") or 0),
                        processingProgressPct=min(99.9, pct),
                    )

                clust_stats = await asyncio.to_thread(
                    engine.build_clusters,
                    lambda: self._is_cancelled(scan_id),
                    _on_clust_progress,
                    mp_pool,
                )
                t_clust_elapsed = round(time.perf_counter() - t_clust_start, 3)
            finally:
                if mp_pool is not None:
                    mp_pool.shutdown(wait=True, cancel_futures=False)
                    mp_pool = None

            total_elapsed = round(time.perf_counter() - t_start, 3)

            self._update_job_fields(
                scan_id,
                state="COMPLETED",
                stage="COMPLETED",
                retrievalProgressPct=100.0,
                processingProgressPct=100.0,
                candidatePairsGenerated=int(pair_stats.get("rawPairsEmitted") or 0),
                candidatePairsEvaluated=int(match_stats.get("evaluatedPairs") or 0),
                positiveMatchEdges=int(match_stats.get("positiveEdges") or 0),
                duplicateGroupsFound=int(clust_stats.get("clustersCount") or 0),
                duplicateRecordsFound=int(clust_stats.get("duplicateRecordsCount") or 0),
                qualityIssuesFound=engine.quality_issues_total,
                completedAt=_now_iso(),
                recoverable=False,
                timingsSeconds={
                    "retrievalAndIndexChunking": t_ret_elapsed,
                    "pairBucketGeneration": t_idx_elapsed,
                    "pairwiseMatching": t_match_elapsed,
                    "clustering": t_clust_elapsed,
                    "total": total_elapsed,
                },
            )
            self._persist_job_manifest(scan_id)

        except ScanCancelledError as ce:
            self._update_job_fields(
                scan_id,
                state="CANCELLED",
                stage="CANCELLED",
                error=str(ce),
                completedAt=_now_iso(),
                recoverable=False,
            )
            self._persist_job_manifest(scan_id)
        except SalesforceLimitExceededError as le:
            st = self.limit_guard.get_usage_snapshot(org_id)
            self._update_job_fields(
                scan_id,
                state="PAUSED_LIMIT",
                stage="PAUSED_LIMIT",
                pausedReason=str(le),
                cooldownUntil=st.get("pausedUntil"),
                recoverable=True,
                error=str(le),
            )
            self._persist_job_manifest(scan_id)
        except (SalesforceAuthExpiredError, SalesforcePermissionError, TransientSalesforceError, WorkspaceStorageError) as rec_err:
            self._update_job_fields(
                scan_id,
                state="FAILED",
                stage=self.get_job(scan_id).get("stage") if self.get_job(scan_id) else "FAILED",
                error=str(rec_err),
                recoverable=True,
                completedAt=_now_iso(),
            )
            self._persist_job_manifest(scan_id)
        except Exception as exc:
            self._update_job_fields(
                scan_id,
                state="FAILED",
                error=f"{type(exc).__name__}: {exc}",
                recoverable=True,
                completedAt=_now_iso(),
            )
            try:
                self._persist_job_manifest(scan_id)
            except Exception:
                pass
        finally:
            self.limit_guard.release_scan_slot(org_id, scan_id)

    def get_results_page(
        self,
        scan_id: str,
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "score_desc",
        min_score: Optional[int] = None,
        classification: Optional[str] = None,
    ) -> Dict[str, Any]:
        job = self.get_job(scan_id)
        if not job:
            raise FileNotFoundError(f"Scan job '{scan_id}' not found.")
        eff_page = max(1, int(page))
        eff_size = max(1, min(200, int(page_size)))
        ws = self._get_or_open_workspace(scan_id, create=False)
        items, total_clusters, total_dup_records = ws.query_clusters_page(
            page=eff_page,
            page_size=eff_size,
            sort_by=sort_by,
            min_score=min_score,
            classification=classification,
        )
        total_pages = max(1, (total_clusters + eff_size - 1) // eff_size) if total_clusters > 0 else 1
        return {
            "scanId": scan_id,
            "sObjectType": job.get("sObjectType"),
            "state": job.get("state"),
            "page": eff_page,
            "pageSize": eff_size,
            "totalPages": total_pages,
            "totalClusters": total_clusters,
            "totalDuplicateRecords": total_dup_records,
            "hasNext": eff_page < total_pages,
            "hasPrev": eff_page > 1,
            "sortBy": sort_by,
            "classification": classification or "ALL",
            "minScore": min_score,
            "items": items,
        }

    def canonical_object(self, scan_id: str) -> Optional[str]:
        """Canonical sObjectType a scan job covers (used to bind bulk merge to the right object)."""
        job = self.get_job(scan_id)
        return str(job.get("sObjectType") or "") or None if job else None

    def get_all_clusters(self, scan_id: str) -> List[Dict[str, Any]]:
        """
        Materialises every cluster of a completed scan (used by the bulk-merge staging path).

        Reads the persisted, encrypted cluster batches page by page so this never requires the
        full cluster set to be resident in memory at once.
        """
        job = self.get_job(scan_id)
        if not job:
            raise FileNotFoundError(f"Scan job '{scan_id}' not found.")
        ws = self._get_or_open_workspace(scan_id, create=False)
        out: List[Dict[str, Any]] = []
        page = 1
        page_size = 200
        while True:
            batch, total, _ = ws.query_clusters_page(
                page=page, page_size=page_size, sort_by="score_desc"
            )
            out.extend(batch)
            if not batch or len(out) >= total:
                break
            page += 1
        return out

    def get_cluster(self, scan_id: str, cluster_id: str) -> Optional[Dict[str, Any]]:
        job = self.get_job(scan_id)
        if not job:
            return None
        ws = self._get_or_open_workspace(scan_id, create=False)
        return ws.get_cluster_by_id(cluster_id)

    def get_records_page(self, scan_id: str, page: int = 1, page_size: int = 50) -> Dict[str, Any]:
        job = self.get_job(scan_id)
        if not job:
            raise FileNotFoundError(f"Scan job '{scan_id}' not found.")
        eff_page = max(1, int(page))
        eff_size = max(1, min(200, int(page_size)))
        chunk_sz = int(job.get("chunkSize") or self.default_chunk_size)
        ws = self._get_or_open_workspace(scan_id, create=False)
        items, total = ws.get_records_page(eff_page, eff_size, chunk_sz)
        total_pages = max(1, (total + eff_size - 1) // eff_size) if total > 0 else 1
        return {
            "scanId": scan_id,
            "sObjectType": job.get("sObjectType"),
            "state": job.get("state"),
            "page": eff_page,
            "pageSize": eff_size,
            "totalPages": total_pages,
            "totalRecords": total,
            "hasNext": eff_page < total_pages,
            "hasPrev": eff_page > 1,
            "records": items,
        }

    def get_quality_previews(self, scan_id: str) -> Dict[str, Any]:
        job = self.get_job(scan_id)
        if not job:
            raise FileNotFoundError(f"Scan job '{scan_id}' not found.")
        ws = self._get_or_open_workspace(scan_id, create=False)
        q_art = ws.load_encrypted_artifact("results/quality_summary.enc") or {}
        return {
            "scanId": scan_id,
            "sObjectType": job.get("sObjectType"),
            "totalCount": int(q_art.get("totalCount") or job.get("qualityIssuesFound") or 0),
            "previews": list(q_art.get("previews") or []),
        }

    def get_stats(self, scan_id: str) -> Dict[str, Any]:
        job = self.get_job(scan_id)
        if not job:
            raise FileNotFoundError(f"Scan job '{scan_id}' not found.")
        ws = self._get_or_open_workspace(scan_id, create=False)
        return {
            "scanId": scan_id,
            "sObjectType": job.get("sObjectType"),
            "orgId": job.get("orgId"),
            "state": job.get("state"),
            "stage": job.get("stage"),
            "retrievalStrategyUsed": job.get("retrievalStrategyUsed"),
            "recordsRetrieved": job.get("recordsRetrieved", 0),
            "recordsProcessed": job.get("recordsProcessed", 0),
            "totalExpectedRecords": job.get("totalExpectedRecords"),
            "candidatePairsGenerated": job.get("candidatePairsGenerated", 0),
            "candidatePairsEvaluated": job.get("candidatePairsEvaluated", 0),
            "positiveMatchEdges": job.get("positiveMatchEdges", 0),
            "duplicateGroupsFound": job.get("duplicateGroupsFound", 0),
            "duplicateRecordsFound": job.get("duplicateRecordsFound", 0),
            "qualityIssuesFound": job.get("qualityIssuesFound", 0),
            "diskUsageBytes": ws.compute_disk_usage_bytes(),
            "peakRssMb": job.get("peakRssMb"),
            "timingsSeconds": job.get("timingsSeconds") or {},
            "apiUsage": self.limit_guard.get_usage_snapshot(job.get("orgId")),
            "checkpoints": {
                "retrieval": ws.read_checkpoint("retrieval"),
                "pairGen": ws.read_checkpoint("pair_gen"),
                "matching": ws.read_checkpoint("matching"),
                "clustering": ws.read_checkpoint("clustering"),
            },
        }


scan_job_manager = ScanJobManager()
