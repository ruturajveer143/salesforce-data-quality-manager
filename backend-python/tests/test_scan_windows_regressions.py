"""Regression tests for the two Windows 11 failures reported against commit 358b53f.

1. test_api_limit_pauses_job_and_resumes_from_checkpoint
   ``PermissionError: [WinError 5] Access is denied`` from ``os.replace(tmp, manifest.json)``.
   Root cause: manifest replacement used one shared temp name, no in-process serialization and no
   tolerance for Windows rename semantics (MoveFileEx cannot replace a destination while any other
   handle is open - e.g. an antivirus/indexer scan of the freshly renamed manifest).

2. test_concurrent_scan_protection_and_job_pagination_endpoints
   ``duplicateGroupsFound`` 119 instead of 120. Root cause: mega-block members were ordered by a keyed
   HMAC tag derived from a random per-scan key, so the sliding window compared different neighbours in
   every scan; borderline REVIEW_REQUIRED edges between digit-transposed synthetic records ("P0067" vs
   "P0076") appeared in some scans only and complete-linkage then merged two true pairs into one group.
   Not a race and not data loss: all 120 true duplicate edges were present in every run.

Everything here runs on Linux and Windows. Windows-only error codes are injected where they cannot occur
natively on POSIX (POSIX OSErrors carry no ``winerror``); the "handle held open by another party" test
exercises the real sharing semantics when executed on Windows. Scan-key sealing uses real DPAPI on win32
and an in-memory test double elsewhere (tests only; production code still requires DPAPI).
"""

from __future__ import annotations

import asyncio
import errno
import os
import secrets
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Set, Tuple

import pytest
from cryptography.exceptions import InvalidTag

import app.scanning.workspace as workspace_mod
from app.matching.blocking import BlockingConfig
from app.matching.matching_config import get_matching_config
from app.scanning import mp_workers
from app.scanning.api_limit_guard import SalesforceApiLimitGuard
from app.scanning.dpapi_crypto import ScanCryptoContext
from app.scanning.job_manager import ScanJobManager
from app.scanning.scalable_engine import (
    INDEX_ENTRY_STRUCT,
    PAIR_ENTRY_STRUCT,
    ScalableDuplicateEngine,
    ScalePipelineConfig,
)
from app.scanning.sort_tags import ZERO_SORT_TAG, load_sort_tag_table, sort_tag_sidecar_name
from app.scanning.workspace import (
    ScanWorkspace,
    WorkspaceFileLockedError,
    WorkspaceStorageError,
    list_scan_workspaces,
)

LEAD_DESCRIBE: Dict[str, Any] = {
    "name": "Lead",
    "label": "Lead",
    "custom": False,
    "queryable": True,
    "retrieveable": True,
    "updateable": True,
    "deletable": True,
    "mergeable": True,
    "fields": [
        {"name": "Id", "label": "Lead ID", "type": "id", "updateable": False, "createable": False},
        {"name": "FirstName", "label": "First Name", "type": "string", "updateable": True, "createable": True},
        {"name": "LastName", "label": "Last Name", "type": "string", "updateable": True, "createable": True},
        {"name": "Name", "label": "Full Name", "type": "string", "updateable": False, "createable": False},
        {"name": "Company", "label": "Company", "type": "string", "updateable": True, "createable": True},
        {"name": "Email", "label": "Email", "type": "email", "updateable": True, "createable": True},
        {"name": "Phone", "label": "Phone", "type": "phone", "updateable": True, "createable": True},
        {"name": "CreatedDate", "label": "Created Date", "type": "datetime", "updateable": False, "createable": False},
    ],
}

N_PAIRS = 120
CHUNK = 120


def _pair_records() -> List[Dict[str, Any]]:
    """The exact synthetic dataset of test_concurrent_scan_protection_and_job_pagination_endpoints."""
    return [
        {
            "Id": f"00Q{idx:012d}",
            "FirstName": f"P{idx // 2:04d}",
            "LastName": f"Fam{idx // 2:04d}",
            "Company": f"Co{idx // 2:04d}",
            "Email": f"u{idx // 2}@co{idx // 2}.com",
            "Phone": f"415555{idx // 2:04d}",
        }
        for idx in range(N_PAIRS * 2)
    ]


def _expected_groups(records: List[Dict[str, Any]]) -> Set[FrozenSet[str]]:
    return {frozenset((records[2 * k]["Id"], records[2 * k + 1]["Id"])) for k in range(N_PAIRS)}


def _ephemeral_workspace(base: Path, scan_id: str) -> ScanWorkspace:
    """Workspace with a fresh random in-memory scan key (no DPAPI, no key file -> single-process engine)."""
    crypto = ScanCryptoContext(scan_id, secrets.token_bytes(32), base / scan_id / "key.dpapi", dpapi_active=False)
    return ScanWorkspace(scan_id=scan_id, base_dir=base, create=True, crypto=crypto)


def _new_engine(ws: ScanWorkspace) -> ScalableDuplicateEngine:
    return ScalableDuplicateEngine(
        workspace=ws,
        s_object_type="Lead",
        describe_meta=LEAD_DESCRIBE,
        pipeline_config=ScalePipelineConfig(chunk_size=CHUNK),
    )


def _index_all(engine: ScalableDuplicateEngine, records: List[Dict[str, Any]]) -> None:
    for chunk_id, start in enumerate(range(0, len(records), CHUNK)):
        engine.index_chunk(chunk_id, start, records[start : start + CHUNK])


def _candidate_pairs(ws: ScanWorkspace) -> Set[Tuple[int, int]]:
    pairs: Set[Tuple[int, int]] = set()
    for pf in ws.checkpoints_dir.glob("pairs_stripe_*.bin"):
        pairs.update(PAIR_ENTRY_STRUCT.iter_unpack(pf.read_bytes()))
    return pairs


def _manifest_temp_leftovers(ws: ScanWorkspace) -> List[str]:
    return sorted(p.name for p in ws.root_dir.glob(".manifest.json.*.tmp"))


def _windows_error(winerror: int, message: str = "Access is denied") -> PermissionError:
    """The PermissionError CPython raises for ERROR_ACCESS_DENIED / SHARING / LOCK violations on Windows."""
    exc = PermissionError(errno.EACCES, message)
    exc.winerror = winerror  # type: ignore[attr-defined]  # POSIX OSError ignores a winerror ctor argument
    return exc


@pytest.fixture
def scan_key_protection(monkeypatch):
    """Real Windows DPAPI on win32; elsewhere an in-memory test double so the logic also runs on Linux CI."""
    if sys.platform == "win32":
        yield "windows-dpapi"
        return

    sealed: Dict[str, bytes] = {}

    def _slot(path: Path) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    def _create_for_scan(cls, scan_id, key_file_path):
        key = secrets.token_bytes(32)
        sealed[_slot(key_file_path)] = key
        return cls(scan_id=scan_id, scan_key=key, key_file_path=key_file_path, dpapi_active=False)

    def _load_for_scan(cls, scan_id, key_file_path):
        key = sealed.get(_slot(key_file_path))
        if key is None:
            raise FileNotFoundError(f"Protected scan key not found at {key_file_path}")
        return cls(scan_id=scan_id, scan_key=key, key_file_path=key_file_path, dpapi_active=False)

    monkeypatch.setattr(ScanCryptoContext, "create_for_scan", classmethod(_create_for_scan))
    monkeypatch.setattr(ScanCryptoContext, "load_for_scan", classmethod(_load_for_scan))
    yield "in-memory-test-double"


# ---------------------------------------------------------------------------------------------------------
# Failure 1: Windows-safe atomic manifest replacement
# ---------------------------------------------------------------------------------------------------------


def test_manifest_replace_retries_transient_windows_sharing_violations(tmp_path: Path, monkeypatch):
    ws = _ephemeral_workspace(tmp_path / "ws", "scan_manifest_retry")
    ws.write_manifest({"state": "QUEUED", "n": 0})

    real_replace = os.replace
    attempted_sources: List[str] = []

    def flaky_replace(src, dst):
        if Path(dst).name == "manifest.json":
            attempted_sources.append(Path(src).name)
            if len(attempted_sources) <= 3:  # WinError 5, 32, 5 - then the antivirus handle is gone
                raise _windows_error(32 if len(attempted_sources) == 2 else 5)
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    ws.write_manifest({"state": "RETRIEVING", "n": 1})

    assert len(attempted_sources) == 4
    assert len(set(attempted_sources)) == 1, "the same unique temp file must be retried, never rewritten"
    assert attempted_sources[0].startswith(".manifest.json.") and attempted_sources[0].endswith(".tmp")
    assert ws.read_manifest() == {"state": "RETRIEVING", "n": 1}
    assert _manifest_temp_leftovers(ws) == []
    ws.cleanup()


def test_manifest_lock_outlasting_retry_budget_fails_loudly_and_keeps_previous_manifest(tmp_path: Path, monkeypatch):
    ws = _ephemeral_workspace(tmp_path / "ws", "scan_manifest_locked")
    ws.write_manifest({"state": "PAUSED_LIMIT", "v": 1})
    monkeypatch.setattr(workspace_mod, "MANIFEST_IO_RETRY_BUDGET_S", 0.05)

    real_replace = os.replace
    attempts: List[int] = []

    def permanently_locked(src, dst):
        if Path(dst).name == "manifest.json":
            attempts.append(1)
            raise _windows_error(5)
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", permanently_locked)
    with pytest.raises(WorkspaceFileLockedError) as exc_info:
        ws.write_manifest({"state": "QUEUED", "v": 2})
    monkeypatch.setattr(os, "replace", real_replace)

    err = exc_info.value
    assert isinstance(err, WorkspaceStorageError)  # job manager records it as a recoverable FAILED state
    assert isinstance(err.__cause__, PermissionError) and err.__cause__.winerror == 5
    assert "WinError 5" in str(err) and "previous version was left intact" in str(err)
    assert len(attempts) >= 2
    assert ws.read_manifest() == {"state": "PAUSED_LIMIT", "v": 1}
    assert _manifest_temp_leftovers(ws) == []
    ws.cleanup()


def test_manifest_replace_never_retries_or_masks_non_windows_errors(tmp_path: Path, monkeypatch):
    ws = _ephemeral_workspace(tmp_path / "ws", "scan_manifest_posix")
    ws.write_manifest({"v": 1})

    real_replace = os.replace
    calls: List[int] = []

    def posix_denied(src, dst):
        if Path(dst).name == "manifest.json":
            calls.append(1)
            raise PermissionError(errno.EACCES, "Permission denied")  # genuine POSIX EACCES: no winerror
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", posix_denied)
    with pytest.raises(PermissionError):
        ws.write_manifest({"v": 2})
    monkeypatch.setattr(os, "replace", real_replace)

    assert calls == [1]
    assert ws.read_manifest() == {"v": 1}
    assert _manifest_temp_leftovers(ws) == []
    ws.cleanup()


def test_manifest_temp_write_failure_keeps_previous_manifest_and_removes_temp(tmp_path: Path, monkeypatch):
    ws = _ephemeral_workspace(tmp_path / "ws", "scan_manifest_fsync")
    ws.write_manifest({"v": 1})
    real_fsync = os.fsync

    def eio_fsync(_fd):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(os, "fsync", eio_fsync)
    with pytest.raises(OSError) as io_err:
        ws.write_manifest({"v": 2})
    assert io_err.value.errno == errno.EIO

    def enospc_fsync(_fd):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fsync", enospc_fsync)
    with pytest.raises(WorkspaceStorageError, match="Disk full while updating scan manifest"):
        ws.write_manifest({"v": 3})
    monkeypatch.setattr(os, "fsync", real_fsync)

    assert ws.read_manifest() == {"v": 1}
    assert _manifest_temp_leftovers(ws) == []
    ws.cleanup()


def test_concurrent_manifest_writers_and_readers_never_observe_partial_or_missing_state(tmp_path: Path):
    ws = _ephemeral_workspace(tmp_path / "ws", "scan_manifest_concurrency")
    pad = "x" * 4096
    ws.write_manifest({"scanId": ws.scan_id, "writer": -1, "seq": -1, "pad": pad})
    # A second handle on the same workspace, as the API layer and the scan pipeline may each hold one
    second = ScanWorkspace(scan_id=ws.scan_id, base_dir=ws.workspaces_root, create=False, crypto=ws.crypto)

    n_writers, writes_each = 5, 20
    errors: List[str] = []
    reads: List[Any] = []
    stop = threading.Event()
    barrier = threading.Barrier(n_writers + 3)

    def writer(w: int) -> None:
        handle = ws if w % 2 == 0 else second
        barrier.wait()
        for seq in range(writes_each):
            try:
                handle.write_manifest({"scanId": ws.scan_id, "writer": w, "seq": seq, "pad": pad})
            except Exception as exc:  # pragma: no cover - failure path is asserted below
                errors.append(f"writer{w}: {exc!r}")

    def reader(kind: str) -> None:
        barrier.wait()
        while not stop.is_set():
            try:
                if kind == "list":
                    data = next(m for m in list_scan_workspaces(ws.workspaces_root) if m.get("scanId") == ws.scan_id)
                else:
                    data = (ws if kind == "a" else second).read_manifest()
                reads.append(data)
            except Exception as exc:  # pragma: no cover
                errors.append(f"reader-{kind}: {exc!r}")
            time.sleep(0)

    writers = [threading.Thread(target=writer, args=(w,)) for w in range(n_writers)]
    readers = [threading.Thread(target=reader, args=(k,)) for k in ("a", "b", "list")]
    for t in writers + readers:
        t.start()
    for t in writers:
        t.join(timeout=120)
    stop.set()
    for t in readers:
        t.join(timeout=120)

    assert errors == []
    assert reads, "readers must have observed the manifest"
    for data in reads:
        assert isinstance(data, dict) and data.get("pad") == pad and not data.get("corruptManifest"), data
    final = ws.read_manifest()
    assert final is not None and final["seq"] == writes_each - 1  # last write overall is some writer's last
    assert _manifest_temp_leftovers(ws) == []
    second.close()
    assert ws.cleanup() is True


def test_manifest_replace_waits_out_another_party_holding_manifest_open(tmp_path: Path):
    """On Windows this is the reported failure: os.replace() onto manifest.json while another handle is open
    raised PermissionError [WinError 5]. The bounded retry must ride it out. On POSIX, rename() succeeds
    immediately, so the test passes trivially there."""
    ws = _ephemeral_workspace(tmp_path / "ws", "scan_manifest_held_open")
    ws.write_manifest({"v": 1})
    opened = threading.Event()

    def external_holder() -> None:
        with open(ws.manifest_path, "rb") as fh:  # plain open(): no FILE_SHARE_DELETE on Windows
            fh.read(1)
            opened.set()
            time.sleep(0.3)

    holder = threading.Thread(target=external_holder)
    holder.start()
    assert opened.wait(5)
    ws.write_manifest({"v": 2})
    holder.join(5)

    assert ws.read_manifest() == {"v": 2}
    assert _manifest_temp_leftovers(ws) == []
    assert ws.cleanup() is True


def test_workspace_cleanup_retries_transient_windows_delete_failures_only_inside_workspace(tmp_path: Path, monkeypatch):
    base = tmp_path / "ws"
    unrelated = tmp_path / "keep_me.txt"
    unrelated.write_text("keep", encoding="utf-8")
    real_rmtree = shutil.rmtree

    ws = _ephemeral_workspace(base, "scan_cleanup_transient")
    ws.write_manifest({"v": 1})
    calls: List[int] = []

    def flaky_rmtree(path, *args, **kwargs):
        if Path(path) == ws.root_dir:
            calls.append(1)
            if len(calls) == 1:
                exc = OSError(errno.ENOTEMPTY, "The directory is not empty")
                exc.winerror = 145  # type: ignore[attr-defined]  # file inside still delete-pending (AV handle)
                raise exc
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", flaky_rmtree)
    assert ws.cleanup() is True
    assert len(calls) == 2
    assert not ws.root_dir.exists()

    ws2 = _ephemeral_workspace(base, "scan_cleanup_locked")
    monkeypatch.setattr(workspace_mod, "WORKSPACE_CLEANUP_RETRY_BUDGET_S", 0.05)

    def always_locked(path, *args, **kwargs):
        if Path(path) == ws2.root_dir:
            raise _windows_error(32, "The process cannot access the file because it is being used by another process")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", always_locked)
    assert ws2.cleanup() is False  # existing contract: report failure, never raise from cleanup
    assert ws2.root_dir.is_dir()
    assert unrelated.read_text(encoding="utf-8") == "keep"


# ---------------------------------------------------------------------------------------------------------
# Failure 2: deterministic, complete duplicate groups
# ---------------------------------------------------------------------------------------------------------


def test_mega_block_candidates_and_groups_are_identical_across_scan_keys(tmp_path: Path):
    records = _pair_records()
    expected = _expected_groups(records)
    true_edges = {(2 * k, 2 * k + 1) for k in range(N_PAIRS)}
    runs = []
    for run in range(3):  # three scans of identical data, each with its own random scan key
        ws = _ephemeral_workspace(tmp_path / f"run{run}", f"scan_determinism_{run:02d}")
        engine = _new_engine(ws)
        _index_all(engine, records)
        engine.finalize_quality_previews()
        pair_cp = engine.generate_candidate_pair_buckets()
        candidates = _candidate_pairs(ws)
        engine.evaluate_candidate_pair_buckets()
        edges = {(u, v) for u, v, _, _ in ws.load_all_match_edges()}
        stats = engine.build_clusters()
        page, total, dup_records = ws.query_clusters_page(page=1, page_size=500, sort_by="seq_asc")
        runs.append((candidates, edges, {frozenset(c["recordIds"]) for c in page}))

        assert pair_cp["cappedMegaBlocks"] > 0, "dataset must exercise the mega-block window path"
        assert true_edges <= edges, "every true duplicate edge must be found"
        assert stats["clustersCount"] == total == N_PAIRS
        assert dup_records == 2 * N_PAIRS
        assert all(c["recordCount"] == 2 for c in page)
        assert {frozenset(c["recordIds"]) for c in page} == expected
        assert ws.cleanup() is True

    assert runs[0][0] == runs[1][0] == runs[2][0], "candidate pairs must not depend on the per-scan key"
    assert runs[0][1] == runs[1][1] == runs[2][1], "match edges must not depend on the per-scan key"


def test_sort_tag_sidecars_are_plaintext_free_authenticated_and_index_tags_zeroed(tmp_path: Path):
    ws = _ephemeral_workspace(tmp_path / "ws", "scan_sorttag_security")
    engine = _new_engine(ws)
    records = [
        {"Id": "00QSEC000000001", "FirstName": "Zelda", "LastName": "Quixotic", "Company": "Ultraviolet Holdings", "Email": "zelda@ultraviolet.io", "Phone": "6505550101"},
        {"Id": "00QSEC000000002", "FirstName": "Zelda", "LastName": "Quixotic", "Company": "Ultraviolet Holdings", "Email": "zelda@ultraviolet.io", "Phone": "6505550101"},
        {"Id": "00QSEC000000003", "FirstName": "Marmaduke", "LastName": "Fennimore", "Company": "Obsidian Works", "Email": "mfen@obsidian.example", "Phone": "6505550199"},
    ]
    engine.index_chunk(0, 0, records[:2])
    engine.index_chunk(1, 2, records[2:])
    probes = (b"zelda", b"quixot", b"marmaduke", b"fennimore", b"ultraviolet", b"obsidian")

    shards = sorted(ws.indexes_dir.glob("part_*.bin"))
    assert shards
    for shard in shards:
        raw = shard.read_bytes()
        assert len(raw) % INDEX_ENTRY_STRUCT.size == 0
        assert all(tag == ZERO_SORT_TAG for _d, _i, tag in INDEX_ENTRY_STRUCT.iter_unpack(raw))
        assert not any(p in raw.lower() for p in probes)

    sidecars = sorted(ws.indexes_dir.glob("sorttags_*.enc"))
    assert [p.name for p in sidecars] == [sort_tag_sidecar_name(0), sort_tag_sidecar_name(1)]
    for sidecar in sidecars:
        assert not any(p in sidecar.read_bytes().lower() for p in probes)

    _, meta = ws.get_chunk_bounds()
    table = load_sort_tag_table(ws.crypto, ws.indexes_dir, meta)
    assert table.covered_records == 3
    assert table.get(0) == table.get(1) and table.get(0).startswith(b"zelda")
    assert table.get(2).startswith(b"marmaduke")
    # Plaintext lexicographic order ("marmaduke..." < "zelda..."), rec_idx breaks ties between equal tags
    assert table.mega_block_sort_key(2) < table.mega_block_sort_key(0) < table.mega_block_sort_key(1)

    original = sidecars[0].read_bytes()
    tampered = bytearray(original)
    tampered[-1] ^= 0x01
    sidecars[0].write_bytes(bytes(tampered))
    with pytest.raises(InvalidTag):
        load_sort_tag_table(ws.crypto, ws.indexes_dir, meta)
    sidecars[0].write_bytes(sidecars[1].read_bytes())  # swapped sidecar: AAD is bound to the file name
    with pytest.raises(InvalidTag):
        load_sort_tag_table(ws.crypto, ws.indexes_dir, meta)
    sidecars[0].write_bytes(original)
    assert load_sort_tag_table(ws.crypto, ws.indexes_dir, meta).covered_records == 3
    assert ws.cleanup() is True


@pytest.mark.anyio
async def test_concurrent_scans_report_complete_identical_duplicate_groups(tmp_path: Path, scan_key_protection):
    guard = SalesforceApiLimitGuard(base_interval_ms=0.0, max_concurrent_large_scans_per_org=1)
    mgr = ScanJobManager(workspaces_base_dir=tmp_path / "ws", limit_guard=guard)
    records = _pair_records()
    expected = _expected_groups(records)

    def make_source():
        async def fake_source(_ws, on_chunk):
            await on_chunk(records[:CHUNK], 0, len(records), "SYNTHETIC")
            await asyncio.sleep(0)  # let the concurrent pipeline interleave
            await on_chunk(records[CHUNK:], 1, len(records), "SYNTHETIC")
        return fake_source

    for round_no in range(3):
        jobs = [
            mgr.start_job(
                "Lead",
                org_id=org_id,
                chunk_size=CHUNK,
                custom_chunk_source=make_source(),
                describe_meta_override=LEAD_DESCRIBE,
            )
            for org_id in ("00DWINA00000001AAA", "00DWINB00000001AAA")  # one active-scan slot per org
        ]
        scan_ids = [j["scanId"] for j in jobs]
        stop = asyncio.Event()

        async def poll_status_while_running() -> None:
            while not stop.is_set():
                for sid in scan_ids:
                    assert mgr.get_job(sid) is not None
                    mgr.get_stats(sid)  # disk-usage walk + checkpoint reads racing the pipelines' writes
                await asyncio.sleep(0)

        poller = asyncio.create_task(poll_status_while_running())
        await asyncio.gather(*(mgr._tasks[sid] for sid in scan_ids))
        stop.set()
        await poller

        for sid in scan_ids:
            done = mgr.get_job(sid)
            assert done["state"] == "COMPLETED", done.get("error")
            assert done["duplicateGroupsFound"] == N_PAIRS, f"round {round_no}: {done['duplicateGroupsFound']}"
            assert done["duplicateRecordsFound"] == 2 * N_PAIRS
            page = mgr.get_results_page(sid, page=1, page_size=200)
            assert page["totalClusters"] == N_PAIRS
            assert {frozenset(c["recordIds"]) for c in page["items"]} == expected
            assert mgr.get_stats(sid)["duplicateGroupsFound"] == N_PAIRS
            on_disk = mgr._workspaces[sid].read_manifest()
            assert on_disk["state"] == "COMPLETED" and on_disk["duplicateGroupsFound"] == N_PAIRS
            assert _manifest_temp_leftovers(mgr._workspaces[sid]) == []
        for sid in scan_ids:
            assert mgr.cleanup_job(sid) is True
            assert not (tmp_path / "ws" / sid).exists()


def test_worker_pair_generation_matches_in_process_engine_and_is_key_independent(tmp_path: Path, scan_key_protection):
    records = _pair_records()
    strategies = sorted(BlockingConfig().strategies)
    worker_runs: List[Set[Tuple[int, int]]] = []
    try:
        for run in range(2):
            ref_ws = _ephemeral_workspace(tmp_path / f"inproc{run}", f"scan_inproc_{run:02d}")
            ref_engine = _new_engine(ref_ws)
            _index_all(ref_engine, records)
            ref_engine.generate_candidate_pair_buckets()
            in_process_pairs = _candidate_pairs(ref_ws)
            assert ref_ws.cleanup() is True

            # Worker routines executed in-process exactly as a spawned pool worker runs them
            wws = ScanWorkspace(scan_id=f"scan_worker_{run:02d}", base_dir=tmp_path / f"worker{run}", create=True)
            mp_workers.init_scan_worker(
                wws.scan_id, str(wws.root_dir), str(wws.key_path), "Lead", LEAD_DESCRIBE, None,
                strategies, 50, 8, "US", get_matching_config(), 64,
            )
            for chunk_id, start in enumerate(range(0, len(records), CHUNK)):
                res = mp_workers.worker_index_chunk(chunk_id, start, records[start : start + CHUNK], 0)
                wws.register_record_chunk(res["chunkId"], res["startIdx"], res["recordCount"], res["fileName"])
            starts, meta = wws.get_chunk_bounds()
            worker_pairs: Set[Tuple[int, int]] = set()
            mega_blocks = 0
            for part_id in range(64):
                _pid, _blocks, capped, _raw, out = mp_workers.worker_pair_gen_partition(part_id, starts, 6, 50, 8, meta)
                mega_blocks += capped
                for buf in out.values():
                    worker_pairs.update(PAIR_ENTRY_STRUCT.iter_unpack(buf))
            assert mega_blocks > 0
            assert worker_pairs == in_process_pairs
            worker_runs.append(worker_pairs)
            assert wws.cleanup() is True
    finally:
        mp_workers._WORKER_CTX.clear()

    assert worker_runs[0] == worker_runs[1]
