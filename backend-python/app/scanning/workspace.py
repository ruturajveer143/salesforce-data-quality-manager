"""Isolated, AES-256-GCM + DPAPI encrypted temporary workspace for large-scale DQM scans."""

from __future__ import annotations

import bisect
import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple, TypeVar

from app.core.config import settings
from app.scanning.dpapi_crypto import ScanCryptoContext

SAFE_SCAN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")
DEFAULT_MIN_FREE_BYTES = 25 * 1024 * 1024  # 25 MB safety floor


class WorkspaceStorageError(RuntimeError):
    """Raised when disk space is exhausted or workspace IO fails safely."""


class WorkspaceFileLockedError(WorkspaceStorageError):
    """A workspace file stayed locked by another process beyond the bounded Windows retry budget."""


# --- Windows-safe atomic file replacement -----------------------------------------------------------
# On Windows os.replace() is MoveFileExW(MOVEFILE_REPLACE_EXISTING). It fails with ERROR_ACCESS_DENIED (5)
# while ANY handle to the destination is open - including handles that antivirus / Search-indexer services
# open on a freshly renamed file - and with ERROR_SHARING_VIOLATION (32) / ERROR_LOCK_VIOLATION (33) when a
# file is open without FILE_SHARE_DELETE (Python's open() never grants it). POSIX rename() has none of these
# failure modes. Readers/writers inside this process are therefore serialized per path, every write goes to
# a unique temp file, and ONLY the atomic replace step is retried for those transient Windows errors within
# a bounded budget; anything else, or a lock outlasting the budget, is raised to the caller.
_WIN_ERROR_ACCESS_DENIED = 5
_WIN_ERROR_SHARING_VIOLATION = 32
_WIN_ERROR_LOCK_VIOLATION = 33
_WIN_ERROR_DIR_NOT_EMPTY = 145  # rmdir after a file inside was delete-pending behind another handle
_TRANSIENT_SHARING_WINERRORS: FrozenSet[int] = frozenset(
    {_WIN_ERROR_ACCESS_DENIED, _WIN_ERROR_SHARING_VIOLATION, _WIN_ERROR_LOCK_VIOLATION}
)
_TRANSIENT_DELETE_WINERRORS: FrozenSet[int] = _TRANSIENT_SHARING_WINERRORS | {_WIN_ERROR_DIR_NOT_EMPTY}
MANIFEST_IO_RETRY_BUDGET_S = 2.0
WORKSPACE_CLEANUP_RETRY_BUDGET_S = 2.0
_RETRY_INITIAL_DELAY_S = 0.005
_RETRY_MAX_DELAY_S = 0.1

_T = TypeVar("_T")
_manifest_locks_guard = threading.Lock()
_manifest_locks: Dict[str, "threading.RLock"] = {}


def _manifest_lock(path: Path) -> "threading.RLock":
    """Process-wide lock per manifest path, shared by every ScanWorkspace handle and list_scan_workspaces()."""
    key = os.path.normcase(os.path.abspath(str(path)))
    with _manifest_locks_guard:
        lock = _manifest_locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _manifest_locks[key] = lock
        return lock


def _is_transient_windows_error(exc: BaseException, winerrors: FrozenSet[int] = _TRANSIENT_SHARING_WINERRORS) -> bool:
    """True only for the listed Windows error codes (POSIX OSErrors carry no `winerror` and are never retried)."""
    return isinstance(exc, OSError) and getattr(exc, "winerror", None) in winerrors


def _retry_transient_windows_io(
    op: Callable[[], _T],
    *,
    budget_s: float,
    winerrors: FrozenSet[int] = _TRANSIENT_SHARING_WINERRORS,
) -> _T:
    """Runs `op`, retrying ONLY transient Windows sharing/lock violations with capped exponential backoff.

    Any other error propagates immediately. When the budget is exhausted the last transient error is
    re-raised unchanged, annotated with `dqm_retry_attempts` / `dqm_retry_elapsed_s` for diagnostics.
    """
    start = time.monotonic()
    deadline = start + max(0.0, float(budget_s))
    delay = _RETRY_INITIAL_DELAY_S
    attempts = 0
    while True:
        attempts += 1
        try:
            return op()
        except OSError as exc:
            if not _is_transient_windows_error(exc, winerrors):
                raise
            now = time.monotonic()
            if now >= deadline:
                exc.dqm_retry_attempts = attempts  # type: ignore[attr-defined]
                exc.dqm_retry_elapsed_s = round(now - start, 3)  # type: ignore[attr-defined]
                raise
            time.sleep(min(delay, deadline - now))
            delay = min(delay * 2.0, _RETRY_MAX_DELAY_S)


def _discard_temp_file(path: Path) -> None:
    """Best-effort removal of OUR uniquely named temp file; callers always re-raise their original error."""
    try:
        path.unlink()
    except OSError:
        pass


def _atomic_write_bytes(target: Path, data: bytes, *, replace_budget_s: float) -> None:
    """Crash-safe replace: unique temp file in the same directory -> flush + fsync -> atomic os.replace().

    Readers observe either the complete previous file or the complete new file. On failure the temp file
    is removed and the previous file is left untouched.
    """
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            _retry_transient_windows_io(lambda: os.replace(tmp_path, target), budget_s=replace_budget_s)
        except OSError as exc:
            if not _is_transient_windows_error(exc):
                raise
            raise WorkspaceFileLockedError(
                f"Could not atomically replace '{target.name}': Windows access-denied/sharing violation "
                f"(WinError {getattr(exc, 'winerror', '?')}) persisted for "
                f"{getattr(exc, 'dqm_retry_elapsed_s', '?')}s over {getattr(exc, 'dqm_retry_attempts', '?')} "
                "attempts. The file is most likely held open by another process (for example antivirus, a "
                "file indexer or backup software); if this keeps happening, also check the permissions of "
                "the scan workspace folder. The previous version was left intact."
            ) from exc
    except BaseException:
        _discard_temp_file(tmp_path)
        raise


def _read_manifest_file(path: Path) -> Optional[Dict[str, Any]]:
    """Reads one manifest under the same in-process lock as writers (transient Windows locks retried)."""
    with _manifest_lock(path):
        try:
            raw = _retry_transient_windows_io(path.read_bytes, budget_s=MANIFEST_IO_RETRY_BUDGET_S)
        except FileNotFoundError:
            return None
    data = json.loads(raw.decode("utf-8"))
    return data if isinstance(data, dict) else None


class ScanWorkspace:
    """
    Isolated per-scan workspace at `%USERPROFILE%/.salesforce-dqm/scan-workspaces/<scanId>/`:
      - manifest.json (safe scan state/stats metadata; zero plaintext records; atomic, lock-serialized replace)
      - key.dpapi     (Windows DPAPI-sealed ephemeral 256-bit AES-GCM key)
      - scan.db       (SQLite WAL index for chunk locators, edges, paginated clusters & checkpoints)
      - records/      (zlib + AES-256-GCM encrypted record chunks)
      - indexes/      (opaque keyed-HMAC blocking index partitions + AES-256-GCM mega-block sort-tag
                       sidecars; zero plaintext PII)
      - results/      (zlib + AES-256-GCM encrypted cluster & quality payloads)
      - checkpoints/  (incremental cursor/pair-partition files & JSON checkpoints)
    """

    def __init__(
        self,
        scan_id: str,
        base_dir: Optional[Path] = None,
        crypto: Optional[ScanCryptoContext] = None,
        create: bool = True,
        min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
    ):
        if not SAFE_SCAN_ID_RE.match(scan_id or ""):
            raise ValueError(f"Invalid scan_id '{scan_id}'")
        self.scan_id = scan_id
        self.workspaces_root = (base_dir or (settings.dqm_dir / "scan-workspaces")).resolve()
        self.root_dir = (self.workspaces_root / scan_id).resolve()
        if self.root_dir.parent != self.workspaces_root:
            raise ValueError("Scan workspace path escapes scan-workspaces root.")

        self.min_free_bytes = max(0, int(min_free_bytes))
        self.manifest_path = self.root_dir / "manifest.json"
        self.key_path = self.root_dir / "key.dpapi"
        self.db_path = self.root_dir / "scan.db"
        self.records_dir = self.root_dir / "records"
        self.features_dir = self.root_dir / "features"
        self.indexes_dir = self.root_dir / "indexes"
        self.results_dir = self.root_dir / "results"
        self.checkpoints_dir = self.root_dir / "checkpoints"

        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None
        self._chunk_cache: OrderedDict[int, List[Dict[str, Any]]] = OrderedDict()
        self._chunk_cache_limit = 6
        self._feature_cache: OrderedDict[int, List[Dict[str, Any]]] = OrderedDict()
        self._feature_cache_limit = 8
        self._chunk_starts: List[int] = []
        self._chunk_meta: List[Tuple[int, int, int]] = []  # (start_idx, end_idx, chunk_id)
        self.describe_meta: Optional[Dict[str, Any]] = None

        if create:
            self._initialize_directories()
            self.crypto = crypto or ScanCryptoContext.create_for_scan(scan_id, self.key_path)
            self._init_sqlite()
        else:
            if not self.root_dir.is_dir():
                raise FileNotFoundError(f"Workspace not found for scanId={scan_id}")
            self.crypto = crypto or ScanCryptoContext.load_for_scan(scan_id, self.key_path)
            self._init_sqlite()
            self._reload_chunk_bounds()

    def _initialize_directories(self) -> None:
        self.workspaces_root.mkdir(parents=True, exist_ok=True)
        self.ensure_disk_headroom()
        for d in (
            self.root_dir,
            self.records_dir,
            self.features_dir,
            self.indexes_dir,
            self.results_dir,
            self.checkpoints_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        self._apply_restrictive_acls()

    def _apply_restrictive_acls(self) -> None:
        """Restricts workspace directory ACLs to the current Windows user (best-effort, non-blocking)."""
        if sys.platform != "win32":
            try:
                os.chmod(self.root_dir, 0o700)
            except Exception:
                pass
            return
        try:
            username = os.environ.get("USERNAME") or ""
            domain = os.environ.get("USERDOMAIN") or ""
            principal = f"{domain}\\{username}" if (domain and username) else username
            if not principal:
                return
            subprocess.run(
                ["icacls", str(self.root_dir), "/inheritance:r", "/grant:r", f"{principal}:(OI)(CI)F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
                timeout=4,
            )
        except Exception:
            pass

    def ensure_disk_headroom(self, needed_bytes: int = 0) -> None:
        try:
            usage = shutil.disk_usage(self.workspaces_root)
            if usage.free < (self.min_free_bytes + max(0, needed_bytes)):
                raise WorkspaceStorageError(
                    f"Insufficient free disk space in scan workspace ({usage.free // (1024 * 1024)} MB remaining)."
                )
        except WorkspaceStorageError:
            raise
        except Exception:
            pass

    def _get_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
                self._conn.execute("PRAGMA foreign_keys=ON;")
                self._conn.execute("PRAGMA journal_mode=WAL;")
                self._conn.execute("PRAGMA synchronous=NORMAL;")
                self._conn.execute("PRAGMA temp_store=FILE;")
                self._conn.execute("PRAGMA cache_size=-16384;")
            return self._conn

    def _init_sqlite(self) -> None:
        conn = self._get_conn()
        with self._lock:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS record_chunks (
                    chunk_id INTEGER PRIMARY KEY,
                    start_idx INTEGER NOT NULL,
                    record_count INTEGER NOT NULL,
                    file_name TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS match_edges (
                    rec1 INTEGER NOT NULL,
                    rec2 INTEGER NOT NULL,
                    score INTEGER NOT NULL,
                    classification TEXT NOT NULL,
                    PRIMARY KEY (rec1, rec2)
                );
                CREATE INDEX IF NOT EXISTS idx_match_edges_rec2 ON match_edges(rec2);
                CREATE TABLE IF NOT EXISTS clusters_index (
                    cluster_seq INTEGER PRIMARY KEY,
                    cluster_id TEXT UNIQUE NOT NULL,
                    confidence_score INTEGER NOT NULL,
                    classification TEXT NOT NULL,
                    record_count INTEGER NOT NULL,
                    result_chunk TEXT NOT NULL,
                    result_offset INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_clusters_score ON clusters_index(confidence_score DESC, cluster_seq ASC);
                CREATE INDEX IF NOT EXISTS idx_clusters_class ON clusters_index(classification, confidence_score DESC);
                CREATE TABLE IF NOT EXISTS checkpoints (
                    stage TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            conn.commit()

    def write_manifest(self, manifest: Dict[str, Any]) -> None:
        """Atomically persists scan state/metrics metadata (must never contain plaintext CRM records).

        Serialized per manifest path across threads and workspace handles, written to a unique fsync'ed
        temp file and swapped in with os.replace(); transient Windows sharing violations on the swap are
        retried within MANIFEST_IO_RETRY_BUDGET_S, after which WorkspaceFileLockedError is raised.
        """
        self.ensure_disk_headroom(64 * 1024)
        payload = json.dumps(manifest, indent=2).encode("utf-8")
        try:
            with _manifest_lock(self.manifest_path):
                _atomic_write_bytes(self.manifest_path, payload, replace_budget_s=MANIFEST_IO_RETRY_BUDGET_S)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise WorkspaceStorageError("Disk full while updating scan manifest.") from exc
            raise

    def read_manifest(self) -> Optional[Dict[str, Any]]:
        try:
            return _read_manifest_file(self.manifest_path)
        except Exception:
            return None

    def save_encrypted_artifact(self, rel_path: str, data: Any) -> None:
        self.ensure_disk_headroom(64 * 1024)
        target = (self.root_dir / rel_path).resolve()
        if self.root_dir not in target.parents:
            raise ValueError("Artifact path escapes workspace.")
        target.parent.mkdir(parents=True, exist_ok=True)
        blob = self.crypto.encrypt_json(data, aad_label=rel_path.replace("\\", "/"))
        try:
            target.write_bytes(blob)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise WorkspaceStorageError(f"Disk full while writing encrypted artifact {rel_path}.") from exc
            raise

    def load_encrypted_artifact(self, rel_path: str) -> Any:
        target = (self.root_dir / rel_path).resolve()
        if not target.is_file():
            return None
        return self.crypto.decrypt_json(target.read_bytes(), aad_label=rel_path.replace("\\", "/"))

    def _reload_chunk_bounds(self) -> None:
        conn = self._get_conn()
        with self._lock:
            rows = conn.execute(
                "SELECT chunk_id, start_idx, record_count FROM record_chunks ORDER BY start_idx ASC, chunk_id ASC"
            ).fetchall()
            self._chunk_starts = []
            self._chunk_meta = []
            for cid, start_idx, rcount in rows:
                s = int(start_idx)
                e = s + int(rcount)
                self._chunk_starts.append(s)
                self._chunk_meta.append((s, e, int(cid)))

    @staticmethod
    def _durably_write_bytes(target: Path, data: bytes) -> None:
        """
        Wave 2 / F-1: writes a chunk file and does not return until the bytes are on stable storage.

        The retrieval checkpoint is only advanced after this returns, so a crash can never leave a
        checkpoint pointing at a chunk that was still sitting in the OS page cache.
        """
        tmp = target.with_name(target.name + ".partial")
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
            # fsync the directory too so the rename itself survives a power loss on POSIX.
            if os.name != "nt":
                try:
                    dir_fd = os.open(str(target.parent), os.O_RDONLY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                except OSError:
                    pass
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def append_record_chunk(self, chunk_id: int, start_idx: int, records: List[Dict[str, Any]]) -> str:
        """Encrypts and stores one batch of records (AES-256-GCM + zlib) and indexes chunk offsets in SQLite."""
        self.ensure_disk_headroom(1024 * 1024)
        file_name = f"chunk_{chunk_id:06d}.enc"
        rel_path = f"records/{file_name}"
        blob = self.crypto.encrypt_json(records, aad_label=rel_path)
        target = self.records_dir / file_name
        try:
            self._durably_write_bytes(target, blob)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise WorkspaceStorageError(f"Disk full while writing encrypted record chunk {file_name}.") from exc
            raise

        conn = self._get_conn()
        with self._lock:
            conn.execute(
                "INSERT OR REPLACE INTO record_chunks (chunk_id, start_idx, record_count, file_name) VALUES (?, ?, ?, ?)",
                (chunk_id, start_idx, len(records), file_name),
            )
            conn.commit()
            self._reload_chunk_bounds()
        with self._lock:
            self._chunk_cache[chunk_id] = records
            self._chunk_cache.move_to_end(chunk_id)
            while len(self._chunk_cache) > self._chunk_cache_limit:
                self._chunk_cache.popitem(last=False)
        return file_name

    def register_record_chunk(self, chunk_id: int, start_idx: int, record_count: int, file_name: str) -> None:
        """Coordinator-only SQLite registration for a chunk already encrypted to disk by a worker."""
        conn = self._get_conn()
        with self._lock:
            conn.execute(
                "INSERT OR REPLACE INTO record_chunks (chunk_id, start_idx, record_count, file_name) VALUES (?, ?, ?, ?)",
                (chunk_id, start_idx, record_count, file_name),
            )
            conn.commit()
            self._reload_chunk_bounds()

    def get_chunk_records(self, chunk_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            cached = self._chunk_cache.get(chunk_id)
            if cached is not None:
                self._chunk_cache.move_to_end(chunk_id)
                return cached
        file_name = f"chunk_{chunk_id:06d}.enc"
        target = self.records_dir / file_name
        if not target.is_file():
            return []
        recs = self.crypto.decrypt_json(target.read_bytes(), aad_label=f"records/{file_name}")
        with self._lock:
            self._chunk_cache[chunk_id] = recs
            self._chunk_cache.move_to_end(chunk_id)
            while len(self._chunk_cache) > self._chunk_cache_limit:
                self._chunk_cache.popitem(last=False)
        return recs

    def get_record_by_index(self, rec_idx: int, chunk_size: int = 2000) -> Optional[Dict[str, Any]]:
        with self._lock:
            if not self._chunk_starts:
                self._reload_chunk_bounds()
            pos = bisect.bisect_right(self._chunk_starts, rec_idx) - 1
            if pos < 0 or pos >= len(self._chunk_meta):
                return None
            s_idx, e_idx, cid = self._chunk_meta[pos]
            if rec_idx < s_idx or rec_idx >= e_idx:
                return None
        recs = self.get_chunk_records(cid)
        offset = rec_idx - s_idx
        if 0 <= offset < len(recs):
            return recs[offset]
        return None

    def save_feature_chunk(self, chunk_id: int, features: List[Dict[str, Any]]) -> str:
        """Encrypts and stores compact extracted feature tuples under AES-256-GCM + zlib."""
        self.features_dir.mkdir(parents=True, exist_ok=True)
        file_name = f"fchunk_{chunk_id:06d}.enc"
        rel_path = f"features/{file_name}"
        blob = self.crypto.encrypt_pickle(features, aad_label=rel_path)
        target = self.features_dir / file_name
        try:
            target.write_bytes(blob)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise WorkspaceStorageError(f"Disk full while writing feature chunk {file_name}.") from exc
            raise
        with self._lock:
            self._feature_cache[chunk_id] = features
            self._feature_cache.move_to_end(chunk_id)
            while len(self._feature_cache) > self._feature_cache_limit:
                self._feature_cache.popitem(last=False)
        return file_name

    def get_feature_chunk(self, chunk_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            cached = self._feature_cache.get(chunk_id)
            if cached is not None:
                self._feature_cache.move_to_end(chunk_id)
                return cached
        file_name = f"fchunk_{chunk_id:06d}.enc"
        target = self.features_dir / file_name
        if not target.is_file():
            return []
        feats = self.crypto.decrypt_pickle(target.read_bytes(), aad_label=f"features/{file_name}")
        with self._lock:
            self._feature_cache[chunk_id] = feats
            self._feature_cache.move_to_end(chunk_id)
            while len(self._feature_cache) > self._feature_cache_limit:
                self._feature_cache.popitem(last=False)
        return feats

    def get_chunk_bounds(self) -> Tuple[List[int], List[Tuple[int, int, int]]]:
        with self._lock:
            if not self._chunk_starts:
                self._reload_chunk_bounds()
            return list(self._chunk_starts), list(self._chunk_meta)

    def get_feature_chunk_uncached(self, chunk_id: int) -> List[Dict[str, Any]]:
        file_name = f"fchunk_{chunk_id:06d}.enc"
        target = self.features_dir / file_name
        if not target.is_file():
            return []
        return self.crypto.decrypt_pickle(target.read_bytes(), aad_label=f"features/{file_name}")

    def resolve_rec_chunk(self, rec_idx: int) -> Optional[Tuple[int, int]]:
        with self._lock:
            if not self._chunk_starts:
                self._reload_chunk_bounds()
            pos = bisect.bisect_right(self._chunk_starts, rec_idx) - 1
            if pos < 0 or pos >= len(self._chunk_meta):
                return None
            s_idx, e_idx, cid = self._chunk_meta[pos]
            if rec_idx < s_idx or rec_idx >= e_idx:
                return None
            return cid, rec_idx - s_idx

    def get_feature_by_index(self, rec_idx: int, chunk_size: int = 2000) -> Optional[Dict[str, Any]]:
        loc = self.resolve_rec_chunk(rec_idx)
        if not loc:
            return None
        cid, offset = loc
        feats = self.get_feature_chunk(cid)
        if 0 <= offset < len(feats):
            return feats[offset]
        # Clean fallback to raw record extraction for checkpoints created without features/
        return None

    def get_records_page(self, page: int, page_size: int, chunk_size: int = 2000) -> Tuple[List[Dict[str, Any]], int]:
        with self._lock:
            if not self._chunk_starts:
                self._reload_chunk_bounds()
            total = sum(e - s for s, e, _ in self._chunk_meta)
            bounds = list(self._chunk_meta)
        if total <= 0:
            return [], 0
        start = max(0, (page - 1) * page_size)
        end = min(total, start + page_size)
        if start >= total:
            return [], total
        out: List[Dict[str, Any]] = []
        idx = start
        b_idx = max(0, bisect.bisect_right([b[0] for b in bounds], idx) - 1)
        while idx < end and b_idx < len(bounds):
            s_idx, e_idx, cid = bounds[b_idx]
            if idx < e_idx:
                chunk_recs = self.get_chunk_records(cid)
                offset = max(0, idx - s_idx)
                take = min(end - idx, len(chunk_recs) - offset)
                if take > 0:
                    out.extend(chunk_recs[offset : offset + take])
                    idx += take
            b_idx += 1
        return out, total

    def iter_record_chunks(self) -> Iterable[Tuple[int, int, List[Dict[str, Any]]]]:
        conn = self._get_conn()
        with self._lock:
            rows = conn.execute("SELECT chunk_id, start_idx FROM record_chunks ORDER BY chunk_id ASC").fetchall()
        for cid, start_idx in rows:
            yield cid, start_idx, self.get_chunk_records(cid)

    def clear_chunk_cache(self) -> None:
        with self._lock:
            self._chunk_cache.clear()
            self._feature_cache.clear()

    def write_checkpoint(self, stage: str, payload: Dict[str, Any]) -> None:
        self.ensure_disk_headroom(64 * 1024)
        conn = self._get_conn()
        now = time.time()
        raw_json = json.dumps(payload, separators=(",", ":"))
        with self._lock:
            conn.execute(
                "INSERT OR REPLACE INTO checkpoints (stage, payload_json, updated_at) VALUES (?, ?, ?)",
                (stage, raw_json, now),
            )
            conn.commit()
        # Wave 2 / F-1: the checkpoint is the resume anchor, so it is fsync'ed and atomically
        # replaced. A torn checkpoint is worse than a stale one.
        cp_file = self.checkpoints_dir / f"{stage}.json"
        try:
            self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write_bytes(
                cp_file, raw_json.encode("utf-8"), replace_budget_s=MANIFEST_IO_RETRY_BUDGET_S
            )
        except OSError:
            # The SQLite copy above is already committed; the JSON mirror is best-effort.
            pass

    def persisted_chunk_stats(self) -> Dict[str, int]:
        """
        Ground truth for resume (Wave 2 / F-1): what is *actually* on disk + indexed, regardless of
        what the manifest or checkpoint claim.
        """
        conn = self._get_conn()
        with self._lock:
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(record_count), 0), COALESCE(MAX(chunk_id), -1) "
                "FROM record_chunks"
            ).fetchone()
        return {
            "chunkCount": int(row[0] or 0),
            "recordCount": int(row[1] or 0),
            "maxChunkId": int(row[2] if row[2] is not None else -1),
        }

    def read_checkpoint(self, stage: str) -> Optional[Dict[str, Any]]:
        conn = self._get_conn()
        with self._lock:
            row = conn.execute("SELECT payload_json FROM checkpoints WHERE stage = ?", (stage,)).fetchone()
        if row:
            try:
                return json.loads(row[0])
            except Exception:
                pass
        cp_file = self.checkpoints_dir / f"{stage}.json"
        if cp_file.is_file():
            try:
                return json.loads(cp_file.read_text(encoding="utf-8"))
            except Exception:
                return None
        return None

    def insert_match_edges(self, edges: List[Tuple[int, int, int, str]]) -> None:
        if not edges:
            return
        self.ensure_disk_headroom(256 * 1024)
        conn = self._get_conn()
        with self._lock:
            conn.executemany(
                "INSERT OR IGNORE INTO match_edges (rec1, rec2, score, classification) VALUES (?, ?, ?, ?)",
                edges,
            )
            conn.commit()

    def count_match_edges(self) -> int:
        conn = self._get_conn()
        with self._lock:
            row = conn.execute("SELECT COUNT(*) FROM match_edges").fetchone()
        return int(row[0] if row else 0)

    def load_all_match_edges(self) -> List[Tuple[int, int, int, str]]:
        conn = self._get_conn()
        with self._lock:
            return conn.execute("SELECT rec1, rec2, score, classification FROM match_edges ORDER BY rec1 ASC, rec2 ASC").fetchall()

    def reset_clusters(self) -> None:
        conn = self._get_conn()
        with self._lock:
            conn.execute("DELETE FROM clusters_index")
            conn.commit()
        for f in self.results_dir.glob("clusters_*.enc"):
            try:
                f.unlink(missing_ok=True)
            except Exception:
                pass

    def write_cluster_batch(self, batch_id: int, clusters: List[Dict[str, Any]]) -> None:
        if not clusters:
            return
        self.ensure_disk_headroom(512 * 1024)
        file_name = f"clusters_{batch_id:06d}.enc"
        rel_path = f"results/{file_name}"
        blob = self.crypto.encrypt_json(clusters, aad_label=rel_path)
        (self.results_dir / file_name).write_bytes(blob)

        conn = self._get_conn()
        rows = []
        for idx, c in enumerate(clusters):
            seq = int(c.get("_seq") or 0)
            rows.append((
                seq,
                c["clusterId"],
                int(c.get("confidenceScore", 0)),
                str(c.get("matchClassification") or "REVIEW_REQUIRED"),
                int(c.get("recordCount") or len(c.get("records", []))),
                file_name,
                idx,
            ))
        with self._lock:
            conn.executemany(
                """
                INSERT OR REPLACE INTO clusters_index
                (cluster_seq, cluster_id, confidence_score, classification, record_count, result_chunk, result_offset)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.commit()

    def insert_clusters_index(self, rows: List[Tuple[int, str, int, str, int, str, int]]) -> None:
        if not rows:
            return
        self.ensure_disk_headroom(64 * 1024)
        conn = self._get_conn()
        with self._lock:
            conn.executemany(
                """
                INSERT OR REPLACE INTO clusters_index
                (cluster_seq, cluster_id, confidence_score, classification, record_count, result_chunk, result_offset)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.commit()

    def query_clusters_page(
        self,
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "score_desc",
        min_score: Optional[int] = None,
        classification: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], int, int]:
        """Returns (clusters_page, total_matching_clusters, total_records_in_matching_clusters)."""
        where_clauses: List[str] = []
        params: List[Any] = []
        if min_score is not None:
            where_clauses.append("confidence_score >= ?")
            params.append(int(min_score))
        if classification and classification.upper() != "ALL":
            where_clauses.append("classification = ?")
            params.append(classification.upper())

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        order_sql = {
            "score_desc": "confidence_score DESC, record_count DESC, cluster_seq ASC",
            "score_asc": "confidence_score ASC, cluster_seq ASC",
            "size_desc": "record_count DESC, confidence_score DESC, cluster_seq ASC",
            "seq_asc": "cluster_seq ASC",
        }.get(sort_by or "score_desc", "confidence_score DESC, record_count DESC, cluster_seq ASC")

        conn = self._get_conn()
        with self._lock:
            agg = conn.execute(
                f"SELECT COUNT(*), COALESCE(SUM(record_count), 0) FROM clusters_index {where_sql}",
                params,
            ).fetchone()
            total_clusters = int(agg[0] if agg else 0)
            total_dup_records = int(agg[1] if agg else 0)
            if total_clusters == 0:
                return [], 0, 0
            offset = max(0, (page - 1) * page_size)
            rows = conn.execute(
                f"SELECT result_chunk, result_offset FROM clusters_index {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                [*params, int(page_size), int(offset)],
            ).fetchall()

        if not rows:
            return [], total_clusters, total_dup_records

        chunk_cache: Dict[str, List[Dict[str, Any]]] = {}
        out: List[Dict[str, Any]] = []
        for rchunk, roffset in rows:
            if rchunk not in chunk_cache:
                target = self.results_dir / rchunk
                chunk_cache[rchunk] = self.crypto.decrypt_json(target.read_bytes(), aad_label=f"results/{rchunk}")
            clist = chunk_cache[rchunk]
            if 0 <= roffset < len(clist):
                out.append(clist[roffset])
        return out, total_clusters, total_dup_records

    def get_cluster_by_id(self, cluster_id: str) -> Optional[Dict[str, Any]]:
        if not cluster_id:
            return None
        conn = self._get_conn()
        with self._lock:
            row = conn.execute(
                "SELECT result_chunk, result_offset FROM clusters_index WHERE cluster_id = ? LIMIT 1",
                (cluster_id,),
            ).fetchone()
        if not row:
            return None
        rchunk, roffset = row
        target = self.results_dir / rchunk
        if not target.is_file():
            return None
        clist = self.crypto.decrypt_json(target.read_bytes(), aad_label=f"results/{rchunk}")
        if 0 <= int(roffset) < len(clist):
            return clist[int(roffset)]
        return None

    def compute_disk_usage_bytes(self) -> int:
        total = 0
        if not self.root_dir.is_dir():
            return 0
        for p in self.root_dir.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except Exception:
                    pass
        return total

    def close(self) -> None:
        self.clear_chunk_cache()
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def cleanup(self) -> bool:
        """Safely deletes ONLY this isolated scan workspace and destroys its ephemeral key."""
        self.close()
        self.crypto.destroy()
        try:
            resolved = self.root_dir.resolve()
            if resolved.parent != self.workspaces_root:
                return False

            def _remove_tree() -> None:
                if resolved.exists():
                    shutil.rmtree(resolved, ignore_errors=False)

            # A file still held by antivirus/indexer becomes delete-pending on Windows, so the tree removal can
            # fail transiently (sharing violation / directory not empty): retry within a bounded budget only.
            _retry_transient_windows_io(
                _remove_tree,
                budget_s=WORKSPACE_CLEANUP_RETRY_BUDGET_S,
                winerrors=_TRANSIENT_DELETE_WINERRORS,
            )
            return True
        except Exception:
            return False


def list_scan_workspaces(base_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    root = (base_dir or (settings.dqm_dir / "scan-workspaces")).resolve()
    if not root.is_dir():
        return []
    found: List[Dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or not SAFE_SCAN_ID_RE.match(child.name):
            continue
        mf = child / "manifest.json"
        if mf.is_file():
            try:
                data = _read_manifest_file(mf)
                if data is not None:
                    data.setdefault("scanId", child.name)
                    found.append(data)
                    continue
            except Exception:
                pass
        found.append({"scanId": child.name, "state": "ABANDONED", "corruptManifest": True})
    return found


def safe_hmac_id(scan_crypto: ScanCryptoContext, raw_id: str) -> str:
    return hashlib.sha256(scan_crypto.hash_blocking_key(f"id:{raw_id}")).hexdigest()[:16]
