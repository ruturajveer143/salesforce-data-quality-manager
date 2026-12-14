"""Out-of-core disk-backed blocking, pairwise matching, and complete-linkage clustering engine (1M+ record capable)."""

from __future__ import annotations

import struct
import time
from bisect import bisect_right
from collections import OrderedDict, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import multiprocessing
import os
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from app.matching.blocking import BlockingConfig, CandidateBlockingEngine
from app.matching.field_eligibility import (
    build_field_meta_map,
    extract_business_fields_detailed,
    extract_matching_features_for_scan,
    get_compiled_extraction_plan,
    normalize_selected_fields,
    pack_compact_feature_record,
)
from app.matching.matching_config import get_matching_config
from app.matching.normalizers import NameStemmer
from app.matching.rapid_matcher import MatchClassification, RapidIdentityMatcher
from app.scanning.mp_workers import _cluster_match_label
from app.matching.survivorship import FieldSurvivorshipEngine
from app.quality.rules import DataQualityEngine
from app.scanning.salesforce_retriever import ScanCancelledError
from app.scanning.sort_tags import (
    ZERO_SORT_TAG,
    SortTagTable,
    compute_sort_tag,
    load_sort_tag_table,
    write_sort_tag_sidecar,
)
from app.scanning.workspace import ScanWorkspace

# 12-byte keyed digest + 4-byte rec_idx + 12-byte inline tag field (always zero-filled since sort tags
# moved to AES-256-GCM sidecars; non-zero values only appear in workspaces written by older builds).
INDEX_ENTRY_STRUCT = struct.Struct("<12sI12s")
LEGACY_INDEX_ENTRY_STRUCT = struct.Struct("<12sI")
PAIR_ENTRY_STRUCT = struct.Struct("<II")     # two 4-byte rec indices (i < j)

NUM_INDEX_PARTITIONS = 64
NUM_PAIR_BUCKETS = 32
QUALITY_PREVIEW_CAP = 2000
TILE_CHUNK_SPAN = 6


@dataclass
class ScalePipelineConfig:
    chunk_size: int = 2000
    index_partitions: int = NUM_INDEX_PARTITIONS
    pair_buckets: int = NUM_PAIR_BUCKETS
    quality_preview_cap: int = QUALITY_PREVIEW_CAP
    tile_chunk_span: int = TILE_CHUNK_SPAN
    max_workers: int = 0  # 0 = auto min(4, cpu_count) for multi-chunk scans; 1 = single-process


def detect_physical_core_count() -> int:
    """Returns physical CPU cores (avoiding HT cache/memory inflation on multi-process workers)."""
    if os.name == "nt":
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            fn = getattr(k32, "GetLogicalProcessorInformationEx", None)
            if fn is not None:
                sz = wintypes.DWORD(0)
                fn(0, None, ctypes.byref(sz))
                if sz.value > 0:
                    buf = (ctypes.c_ubyte * sz.value)()
                    if fn(0, buf, ctypes.byref(sz)):
                        cores = 0
                        off = 0
                        while off + 8 <= sz.value:
                            rel = int.from_bytes(buf[off : off + 4], "little")
                            esz = int.from_bytes(buf[off + 4 : off + 8], "little")
                            if esz <= 0:
                                break
                            if rel == 0:
                                cores += 1
                            off += esz
                        if cores >= 1:
                            return cores
        except Exception:
            pass
    logical = os.cpu_count() or 1
    return max(1, logical // 2 if logical > 2 else logical)


class ScalableDuplicateEngine:
    """
    Executes duplicate detection incrementally over an encrypted ScanWorkspace:
      1. index_chunk(): Encrypts & saves chunk, extracts keyed opaque blocking keys across
         64 hash partitions, stores the chunk's mega-block sort tags in an AES-256-GCM sidecar,
         and accumulates quality issue previews without full RAM retention.
      2. generate_candidate_pair_buckets(): Reads 1/64th index partition at a time, enforces
         max_block_size + deterministic (sort tag, rec_idx) mega-bucket windows across all chunks,
         and emits pairs into 32 pair buckets.
      3. evaluate_candidate_pair_buckets(): Deduplicates & sorts each pair bucket by chunk locality,
         runs exact RapidIdentityMatcher.evaluate() via 24-chunk LRU decryption cache, commits edges.
      4. build_clusters(): Decomposes match_edges via Union-Find connected components, runs exact
         complete-linkage clique clustering + FieldSurvivorshipEngine per component (preserving
         cross-chunk duplicates cleanly), and writes encrypted paginated result chunks.
    """

    def __init__(
        self,
        workspace: ScanWorkspace,
        s_object_type: str,
        describe_meta: Optional[Dict[str, Any]] = None,
        selected_fields: Optional[List[str]] = None,
        blocking_config: Optional[BlockingConfig] = None,
        default_region: str = "US",
        enforce_explicit_country_code: bool = False,
        pipeline_config: Optional[ScalePipelineConfig] = None,
    ):
        self.workspace = workspace
        self.s_object_type = s_object_type
        self.describe_meta = describe_meta
        self.selected_fields = normalize_selected_fields(selected_fields)
        self.blocking_config = blocking_config or BlockingConfig()
        self.default_region = default_region or "US"
        self.enforce_explicit_country_code = bool(enforce_explicit_country_code)
        self.cfg = pipeline_config or ScalePipelineConfig()

        self.quality_issues_total = 0
        self.quality_previews: List[Dict[str, Any]] = []

    def resolve_worker_count(self, num_chunks: int = 0) -> int:
        if self.cfg.max_workers == 1:
            return 1
        avail = min(4, max(1, detect_physical_core_count()))
        if self.cfg.max_workers > 1:
            return min(int(self.cfg.max_workers), max(1, os.cpu_count() or 1))
        if num_chunks >= 4 and avail > 1:
            return avail
        return 1

    def create_worker_pool(self, workers: int) -> ProcessPoolExecutor:
        from app.scanning.mp_workers import init_scan_worker

        match_weights = get_matching_config()
        strats = sorted(self.blocking_config.strategies) if self.blocking_config else None
        return ProcessPoolExecutor(
            max_workers=workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=init_scan_worker,
            initargs=(
                self.workspace.scan_id,
                str(self.workspace.root_dir),
                str(self.workspace.key_path),
                self.s_object_type,
                self.describe_meta,
                self.selected_fields,
                strats,
                int(self.blocking_config.max_block_size),
                int(self.blocking_config.mega_block_window),
                self.default_region,
                match_weights,
                int(self.cfg.index_partitions),
                self.enforce_explicit_country_code,
            ),
        )

    def index_chunk(self, chunk_id: int, start_idx: int, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Stores encrypted record chunk and appends keyed blocking index entries to 64 partitions."""
        if not records:
            return {"chunkId": chunk_id, "recordsIndexed": 0, "keysEmitted": 0}

        self.workspace.ensure_disk_headroom(1024 * 1024)
        self.workspace.append_record_chunk(chunk_id, start_idx, records)

        part_buffers: List[bytearray] = [bytearray() for _ in range(self.cfg.index_partitions)]
        feature_list: List[Tuple[Any, ...]] = []
        sort_tags = bytearray()
        keys_emitted = 0
        crypto = self.workspace.crypto
        bcfg = self.blocking_config
        plan = get_compiled_extraction_plan(self.describe_meta, self.selected_fields)

        for local_i, rec in enumerate(records):
            rec_idx = start_idx + local_i
            ext = extract_matching_features_for_scan(
                rec,
                describe_meta=self.describe_meta,
                selected_fields=self.selected_fields,
                _plan=plan,
            )
            feature_list.append(pack_compact_feature_record(ext))
            # Plaintext mega-block sort tag stays in memory; persisted only inside the AES-GCM sidecar below.
            sort_tags += compute_sort_tag(ext)
            for bkey in CandidateBlockingEngine.extract_blocking_keys(
                rec,
                bcfg,
                describe_meta=self.describe_meta,
                selected_fields=self.selected_fields,
                _detailed=ext,
            ):
                digest = crypto.hash_blocking_key(bkey)
                part_id = digest[0] % self.cfg.index_partitions
                part_buffers[part_id].extend(INDEX_ENTRY_STRUCT.pack(digest, rec_idx, ZERO_SORT_TAG))
                keys_emitted += 1

        self.workspace.save_feature_chunk(chunk_id, feature_list)
        # Written before the partition appends so every indexed record has an encrypted sort tag.
        write_sort_tag_sidecar(crypto, self.workspace.indexes_dir, chunk_id, start_idx, bytes(sort_tags))

        for part_id, buf in enumerate(part_buffers):
            if not buf:
                continue
            part_file = self.workspace.indexes_dir / f"part_{part_id:02x}.bin"
            with open(part_file, "ab") as fh:
                fh.write(buf)

        # Fast single-pass Data Quality counting + bounded preview retention
        rem_cap = max(0, self.cfg.quality_preview_cap - len(self.quality_previews))
        q_count, q_prevs = DataQualityEngine.audit_quality_issues_counts(
            records,
            s_object_type=self.s_object_type,
            default_region=self.default_region,
            preview_cap=rem_cap,
            enforce_explicit_country_code=self.enforce_explicit_country_code,
        )
        self.quality_issues_total += q_count
        if q_prevs and rem_cap > 0:
            self.quality_previews.extend(q_prevs[:rem_cap])

        return {
            "chunkId": chunk_id,
            "recordsIndexed": len(records),
            "keysEmitted": keys_emitted,
            "qualityIssuesChunk": q_count,
        }

    def finalize_quality_previews(self) -> None:
        self.workspace.save_encrypted_artifact(
            "results/quality_summary.enc",
            {
                "totalCount": self.quality_issues_total,
                "previews": self.quality_previews,
            },
        )

    def _mega_bucket_sort_key(self, rec_idx: int) -> str:
        rec = self.workspace.get_record_by_index(rec_idx, self.cfg.chunk_size)
        if not rec:
            return ""
        raw = (
            CandidateBlockingEngine._extract_name(rec)
            or CandidateBlockingEngine._extract_company(rec)
            or ""
        )
        return NameStemmer.strip_legal_and_geo(raw)[:24]

    def generate_candidate_pair_buckets(
        self,
        cancel_check: Optional[Callable[[], bool]] = None,
        progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
        pool: Optional[ProcessPoolExecutor] = None,
    ) -> Dict[str, Any]:
        """
        Phase 2 of Out-of-Core Engine: reads 1/64th blocking partition at a time (in parallel when enabled),
        applies max_block_size + sliding window caps, and spills candidate pairs (i, j)
        into 2D chunk-tile stripe files on disk.
        """
        cp = self.workspace.read_checkpoint("pair_gen") or {}
        if cp.get("completed"):
            return cp

        start_part = int(cp.get("lastCompletedPart", -1)) + 1
        total_raw_pairs = int(cp.get("rawPairsEmitted", 0))
        capped_mega_blocks = int(cp.get("cappedMegaBlocks", 0))
        total_buckets_seen = int(cp.get("totalBlocks", 0))
        max_b = self.blocking_config.max_block_size
        mega_win = min(self.blocking_config.mega_block_window, max_b)

        starts, meta = self.workspace.get_chunk_bounds()
        num_chunks = len(meta)
        workers = self.resolve_worker_count(num_chunks)
        tile_span = max(1, int(self.cfg.tile_chunk_span))
        if workers > 1 and num_chunks >= 6:
            # Target >= max(8, workers * 4) independent stripes, capped at 6 chunks/tile
            # to keep per-worker RSS compact (~25-30 MB fchunk cache/worker) & balance load.
            target_stripes = max(8, workers * 4)
            tile_span = min(6, max(2, (num_chunks + target_stripes - 1) // target_stripes))
        if cp.get("tileSpan"):
            tile_span = max(1, int(cp["tileSpan"]))
        num_stripes = max(1, (num_chunks + tile_span - 1) // tile_span)

        def _stripe_of(rec_idx: int) -> int:
            if not starts:
                return 0
            pos = bisect_right(starts, rec_idx) - 1
            if pos < 0:
                pos = 0
            return pos // tile_span

        if start_part == 0:
            for existing in self.workspace.checkpoints_dir.glob("pairs_raw_*.bin"):
                existing.unlink(missing_ok=True)
            for existing in self.workspace.checkpoints_dir.glob("pairs_stripe_*.bin"):
                existing.unlink(missing_ok=True)

        workers = self.resolve_worker_count(num_chunks)
        workers = self.resolve_worker_count(num_chunks)
        if (pool is not None or (workers > 1 and (self.cfg.index_partitions - start_part) >= 4)) and self.workspace.key_path.is_file():
            from app.scanning.mp_workers import worker_pair_gen_partition

            own_pool = pool is None
            active_pool = pool or self.create_worker_pool(workers)
            try:
                futs = {
                    active_pool.submit(worker_pair_gen_partition, pid, starts, tile_span, max_b, mega_win, meta): pid
                    for pid in range(start_part, self.cfg.index_partitions)
                }
                completed_map: Dict[int, Dict[str, Any]] = {}
                next_cp_part = start_part

                for fut in as_completed(futs):
                    if cancel_check and cancel_check():
                        for pending in futs:
                            pending.cancel()
                        raise ScanCancelledError("Scan cancelled during parallel blocking pair generation.")
                    pid, b_seen, c_mega, r_pairs, out_stripes = fut.result()
                    total_buckets_seen += b_seen
                    capped_mega_blocks += c_mega
                    total_raw_pairs += r_pairs
                    total_buf_bytes = sum(len(b) for b in out_stripes.values())
                    if total_buf_bytes > 0:
                        self.workspace.ensure_disk_headroom(total_buf_bytes + 64 * 1024)
                    for st_id, pbuf in out_stripes.items():
                        if not pbuf:
                            continue
                        pf = self.workspace.checkpoints_dir / f"pairs_stripe_{st_id:04d}.bin"
                        with open(pf, "ab") as fh:
                            fh.write(pbuf)

                    completed_map[pid] = {
                        "rawPairsEmitted": total_raw_pairs,
                        "cappedMegaBlocks": capped_mega_blocks,
                        "totalBlocks": total_buckets_seen,
                    }
                    while next_cp_part in completed_map:
                        done_part = next_cp_part == self.cfg.index_partitions - 1
                        cp = {
                            "lastCompletedPart": next_cp_part,
                            "rawPairsEmitted": total_raw_pairs,
                            "cappedMegaBlocks": capped_mega_blocks,
                            "totalBlocks": total_buckets_seen,
                            "numStripes": num_stripes,
                            "tileSpan": tile_span,
                            "completed": done_part,
                        }
                        self.workspace.write_checkpoint("pair_gen", cp)
                        if progress_cb:
                            progress_cb(cp)
                        next_cp_part += 1
            finally:
                if own_pool:
                    active_pool.shutdown(wait=True, cancel_futures=False)

            return self.workspace.read_checkpoint("pair_gen") or {
                "completed": True,
                "rawPairsEmitted": total_raw_pairs,
                "cappedMegaBlocks": capped_mega_blocks,
                "totalBlocks": total_buckets_seen,
                "numStripes": num_stripes,
            }

        sort_tag_table: Optional[SortTagTable] = None  # decrypted lazily on the first mega-block

        for part_id in range(start_part, self.cfg.index_partitions):
            if cancel_check and cancel_check():
                raise ScanCancelledError("Scan cancelled during blocking pair generation.")

            shard_files = sorted(self.workspace.indexes_dir.glob(f"part_{part_id:02x}*.bin"))
            if not shard_files:
                self.workspace.write_checkpoint(
                    "pair_gen",
                    {
                        "lastCompletedPart": part_id,
                        "rawPairsEmitted": total_raw_pairs,
                        "cappedMegaBlocks": capped_mega_blocks,
                        "totalBlocks": total_buckets_seen,
                        "numStripes": num_stripes,
                        "tileSpan": tile_span,
                        "completed": part_id == self.cfg.index_partitions - 1,
                    },
                )
                continue

            buckets: Dict[bytes, List[int]] = defaultdict(list)
            tags_by_idx: Dict[int, bytes] = {}
            use_inline_tag = True
            for sf in shard_files:
                raw_bytes = sf.read_bytes()
                if len(raw_bytes) % INDEX_ENTRY_STRUCT.size == 0:
                    for digest, rec_idx, tag_bytes in INDEX_ENTRY_STRUCT.iter_unpack(raw_bytes):
                        buckets[digest].append(rec_idx)
                        if rec_idx not in tags_by_idx:
                            tags_by_idx[rec_idx] = tag_bytes
                else:
                    use_inline_tag = False
                    for digest, rec_idx in LEGACY_INDEX_ENTRY_STRUCT.iter_unpack(raw_bytes):
                        buckets[digest].append(rec_idx)
                del raw_bytes

            stripe_buffers: Dict[int, bytearray] = defaultdict(bytearray)
            pack_pair = PAIR_ENTRY_STRUCT.pack
            for indices in buckets.values():
                total_buckets_seen += 1
                uniq = list(dict.fromkeys(indices))
                size = len(uniq)
                if size < 2:
                    continue

                if size > max_b:
                    capped_mega_blocks += 1
                    if use_inline_tag:
                        if sort_tag_table is None:
                            sort_tag_table = load_sort_tag_table(self.workspace.crypto, self.workspace.indexes_dir, meta)
                        tbl = sort_tag_table
                        uniq.sort(key=lambda idx: tbl.mega_block_sort_key(idx, tags_by_idx))
                    else:
                        uniq.sort(key=self._mega_bucket_sort_key)
                    for a in range(size):
                        i = uniq[a]
                        limit_b = min(size, a + mega_win)
                        for b in range(a + 1, limit_b):
                            j = uniq[b]
                            lo, hi = (i, j) if i < j else (j, i)
                            st_id = _stripe_of(lo)
                            stripe_buffers[st_id].extend(pack_pair(lo, hi))
                            total_raw_pairs += 1
                    continue

                for a in range(size):
                    i = uniq[a]
                    for b in range(a + 1, size):
                        j = uniq[b]
                        lo, hi = (i, j) if i < j else (j, i)
                        st_id = _stripe_of(lo)
                        stripe_buffers[st_id].extend(pack_pair(lo, hi))
                        total_raw_pairs += 1

            buckets.clear()
            total_buf_bytes = sum(len(b) for b in stripe_buffers.values())
            if total_buf_bytes > 0:
                self.workspace.ensure_disk_headroom(total_buf_bytes + 64 * 1024)
            for st_id, pbuf in stripe_buffers.items():
                if not pbuf:
                    continue
                pf = self.workspace.checkpoints_dir / f"pairs_stripe_{st_id:04d}.bin"
                with open(pf, "ab") as fh:
                    fh.write(pbuf)

            done_part = part_id == self.cfg.index_partitions - 1
            cp = {
                "lastCompletedPart": part_id,
                "rawPairsEmitted": total_raw_pairs,
                "cappedMegaBlocks": capped_mega_blocks,
                "totalBlocks": total_buckets_seen,
                "numStripes": num_stripes,
                "tileSpan": tile_span,
                "completed": done_part,
            }
            self.workspace.write_checkpoint("pair_gen", cp)
            if progress_cb:
                progress_cb(cp)

        return self.workspace.read_checkpoint("pair_gen") or {
            "completed": True,
            "rawPairsEmitted": total_raw_pairs,
            "cappedMegaBlocks": capped_mega_blocks,
            "totalBlocks": total_buckets_seen,
            "numStripes": num_stripes,
        }

    def evaluate_candidate_pair_buckets(
        self,
        cancel_check: Optional[Callable[[], bool]] = None,
        progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
        pool: Optional[ProcessPoolExecutor] = None,
    ) -> Dict[str, Any]:
        """
        Phase 3 of Out-of-Core Engine (2D Chunk-Tile Streaming):
        Processes each row-chunk stripe in (right_chunk_rank, left_chunk_rank, i, j) order
        (in parallel across independent stripes when enabled). Each worker pins <= tile_chunk_span
        left chunks and streams right chunks once, eliminating 200+ chunk cache thrashing cleanly.
        """
        cp = self.workspace.read_checkpoint("matching") or {}
        if cp.get("completed"):
            return cp

        # Release raw JSON record cache before matching since matching streams compact encrypted features
        self.workspace.clear_chunk_cache()

        starts, meta = self.workspace.get_chunk_bounds()
        pg_cp = self.workspace.read_checkpoint("pair_gen") or {}
        tile_span = max(1, int(pg_cp.get("tileSpan") or self.cfg.tile_chunk_span))
        total_stripes = max(
            1,
            int(pg_cp.get("numStripes") or ((len(meta) + tile_span - 1) // tile_span) or 1),
        )

        start_stripe = int(cp.get("lastCompletedBucket", -1)) + 1
        evaluated_pairs = int(cp.get("evaluatedPairs", 0))
        positive_edges = int(cp.get("positiveEdges", 0))

        workers = self.resolve_worker_count(len(meta))
        remaining_stripes = total_stripes - start_stripe
        if (pool is not None or (workers > 1 and remaining_stripes >= 2)) and self.workspace.key_path.is_file():
            from app.scanning.mp_workers import worker_match_stripe

            own_pool = pool is None
            active_pool = pool or self.create_worker_pool(workers)
            try:
                def _stripe_size(st_id: int) -> int:
                    pf = self.workspace.checkpoints_dir / f"pairs_stripe_{st_id:04d}.bin"
                    try:
                        return pf.stat().st_size if pf.is_file() else 0
                    except OSError:
                        return 0

                ordered_stripes = sorted(
                    range(start_stripe, total_stripes),
                    key=lambda sid: (-_stripe_size(sid), sid),
                )
                futs = {
                    active_pool.submit(worker_match_stripe, st_id, starts, meta): st_id
                    for st_id in ordered_stripes
                }
                completed_stripes: Set[int] = set()
                next_cp_stripe = start_stripe

                for fut in as_completed(futs):
                    if cancel_check and cancel_check():
                        for pending in futs:
                            pending.cancel()
                        raise ScanCancelledError("Scan cancelled during parallel tile matching.")
                    st_id, ev_cnt, pos_edges = fut.result()
                    evaluated_pairs += ev_cnt
                    if pos_edges:
                        self.workspace.insert_match_edges(pos_edges)
                        positive_edges += len(pos_edges)
                    completed_stripes.add(st_id)
                    while next_cp_stripe in completed_stripes:
                        done_matching = next_cp_stripe == total_stripes - 1
                        cp = {
                            "lastCompletedBucket": next_cp_stripe,
                            "totalBuckets": total_stripes,
                            "evaluatedPairs": evaluated_pairs,
                            "positiveEdges": positive_edges,
                            "completed": done_matching,
                        }
                        self.workspace.write_checkpoint("matching", cp)
                        if progress_cb:
                            progress_cb(cp)
                        next_cp_stripe += 1
            finally:
                if own_pool:
                    active_pool.shutdown(wait=True, cancel_futures=False)

            return self.workspace.read_checkpoint("matching") or {
                "completed": True,
                "evaluatedPairs": evaluated_pairs,
                "positiveEdges": positive_edges,
            }

        match_weights = get_matching_config()
        meta_map = build_field_meta_map(self.describe_meta)
        plan = get_compiled_extraction_plan(self.describe_meta, self.selected_fields)
        _dummy_rec = {"Id": "1"}

        def _rank_and_off(rec_idx: int) -> Tuple[int, int]:
            pos = bisect_right(starts, rec_idx) - 1
            if pos < 0:
                return 0, 0
            s_idx = meta[pos][0]
            return pos, rec_idx - s_idx

        def _load_feats_for_rank(rank: int) -> List[Dict[str, Any]]:
            cid = meta[rank][2]
            feats = self.workspace.get_feature_chunk_uncached(cid)
            if feats:
                return feats
            recs = self.workspace.get_chunk_records(cid)
            return [
                extract_matching_features_for_scan(
                    r, describe_meta=self.describe_meta, selected_fields=self.selected_fields, _plan=plan
                )
                for r in recs
            ]

        for st_id in range(start_stripe, total_stripes):
            if cancel_check and cancel_check():
                raise ScanCancelledError("Scan cancelled during candidate pair matching.")

            pf = self.workspace.checkpoints_dir / f"pairs_stripe_{st_id:04d}.bin"
            if not pf.is_file():
                cp = {
                    "lastCompletedBucket": st_id,
                    "totalBuckets": total_stripes,
                    "evaluatedPairs": evaluated_pairs,
                    "positiveEdges": positive_edges,
                    "completed": st_id == total_stripes - 1,
                }
                self.workspace.write_checkpoint("matching", cp)
                if progress_cb:
                    progress_cb(cp)
                continue

            raw_bytes = pf.read_bytes()
            dedup_pairs: Set[Tuple[int, int]] = set(PAIR_ENTRY_STRUCT.iter_unpack(raw_bytes))
            del raw_bytes

            # Sort pairs by (right_chunk_rank, left_chunk_rank, i, j) so right chunks stream sequentially ONCE per stripe
            sorted_pairs_with_locs: List[Tuple[int, int, int, int, int, int]] = []
            for i, j in dedup_pairs:
                ri, oi = _rank_and_off(i)
                rj, oj = _rank_and_off(j)
                sorted_pairs_with_locs.append((rj, ri, oi, oj, i, j))
            dedup_pairs.clear()
            sorted_pairs_with_locs.sort(key=lambda item: (item[0], item[1], item[4], item[5]))

            left_feats_map: Dict[int, List[Dict[str, Any]]] = {}
            active_right_rank = -1
            active_right_feats: List[Dict[str, Any]] = []
            edges_batch: List[Tuple[int, int, int, str]] = []

            for idx_pair, (rj, ri, oi, oj, i, j) in enumerate(sorted_pairs_with_locs):
                if cancel_check and (idx_pair & 255) == 0 and cancel_check():
                    if edges_batch:
                        self.workspace.insert_match_edges(edges_batch)
                    raise ScanCancelledError("Scan cancelled during pair matching loop.")

                left_list = left_feats_map.get(ri)
                if left_list is None:
                    if active_right_rank == ri:
                        left_list = active_right_feats
                    else:
                        left_list = _load_feats_for_rank(ri)
                    left_feats_map[ri] = left_list

                if rj in left_feats_map:
                    right_list = left_feats_map[rj]
                else:
                    if active_right_rank != rj:
                        active_right_feats = _load_feats_for_rank(rj)
                        active_right_rank = rj
                    right_list = active_right_feats

                if oi >= len(left_list) or oj >= len(right_list):
                    continue

                match = RapidIdentityMatcher.evaluate(
                    _dummy_rec,
                    _dummy_rec,
                    describe_meta=self.describe_meta,
                    weights=match_weights,
                    selected_fields=self.selected_fields,
                    _meta_map=meta_map,
                    _preextracted=(left_list[oi], right_list[oj]),
                    _score_only=True,
                )
                evaluated_pairs += 1
                if match.is_duplicate_or_review_candidate:
                    edges_batch.append((i, j, match.confidence_score, match.classification))
                    positive_edges += 1
                    if len(edges_batch) >= 5000:
                        self.workspace.insert_match_edges(edges_batch)
                        edges_batch.clear()

            if edges_batch:
                self.workspace.insert_match_edges(edges_batch)
                edges_batch.clear()

            left_feats_map.clear()
            active_right_feats = []

            done_matching = st_id == total_stripes - 1
            cp = {
                "lastCompletedBucket": st_id,
                "totalBuckets": total_stripes,
                "evaluatedPairs": evaluated_pairs,
                "positiveEdges": positive_edges,
                "completed": done_matching,
            }
            self.workspace.write_checkpoint("matching", cp)
            if progress_cb:
                progress_cb(cp)

        return self.workspace.read_checkpoint("matching") or {
            "completed": True,
            "evaluatedPairs": evaluated_pairs,
            "positiveEdges": positive_edges,
        }

    def build_clusters(
        self,
        cancel_check: Optional[Callable[[], bool]] = None,
        progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
        pool: Optional[ProcessPoolExecutor] = None,
    ) -> Dict[str, Any]:
        """
        Phase 4 of Out-of-Core Engine: decomposes match_edges into connected components via
        Union-Find (preserving cross-chunk relationships 100% identically to global clustering),
        extracts exact complete-linkage cliques per component, and persists encrypted paginated
        cluster results into scan.db + results/*.enc.
        """
        cp = self.workspace.read_checkpoint("clustering") or {}
        if cp.get("completed"):
            return cp

        self.workspace.reset_clusters()
        edges = self.workspace.load_all_match_edges()
        if not edges:
            done_cp = {"completed": True, "clustersCount": 0, "duplicateRecordsCount": 0}
            self.workspace.write_checkpoint("clustering", done_cp)
            if progress_cb:
                progress_cb(done_cp)
            return done_cp

        # Disjoint-set union find for connected component decomposition
        parent: Dict[int, int] = {}

        def find(x: int) -> int:
            while parent.get(x, x) != x:
                parent[x] = parent.get(parent[x], parent[x])
                x = parent[x]
            return x

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                if ra < rb:
                    parent[rb] = ra
                else:
                    parent[ra] = rb

        for u, v, _, _ in edges:
            if u not in parent:
                parent[u] = u
            if v not in parent:
                parent[v] = v
            union(u, v)

        comp_edges: Dict[int, List[Tuple[int, int, int, str]]] = defaultdict(list)
        comp_nodes: Dict[int, Set[int]] = defaultdict(set)
        for u, v, sc, cls_name in edges:
            root = find(u)
            comp_edges[root].append((u, v, sc, cls_name))
            comp_nodes[root].add(u)
            comp_nodes[root].add(v)
        del edges
        parent.clear()

        prefix = "DUP-CLUSTER-"
        upper_type = self.s_object_type.upper()
        if upper_type == "CONTACT":
            prefix = "DUP-CONTACT-"
        elif upper_type == "LEAD":
            prefix = "DUP-LEAD-"
        elif upper_type.endswith("__C"):
            prefix = "DUP-CUSTOM-"

        chunk_sz = max(1, self.cfg.chunk_size)
        cluster_seq = 1
        duplicate_records_total = 0
        result_batch_id = 0
        out_clusters_batch: List[Dict[str, Any]] = []

        starts, meta = self.workspace.get_chunk_bounds()
        sorted_roots = sorted(comp_nodes.keys())
        total_comps = len(sorted_roots)

        # Group connected components into memory-bounded batches (up to 50K nodes/batch),
        # hydrating all active nodes per batch in one sequential chunk pass (0 -> N-1)
        node_batch_cap = 50_000
        comp_batches: List[List[int]] = []
        cur_batch: List[int] = []
        cur_nodes = 0
        for root in sorted_roots:
            c_sz = len(comp_nodes[root])
            if cur_batch and cur_nodes + c_sz > node_batch_cap:
                comp_batches.append(cur_batch)
                cur_batch = [root]
                cur_nodes = c_sz
            else:
                cur_batch.append(root)
                cur_nodes += c_sz
        if cur_batch:
            comp_batches.append(cur_batch)

        match_weights = get_matching_config()
        meta_map = build_field_meta_map(self.describe_meta)
        plan = get_compiled_extraction_plan(self.describe_meta, self.selected_fields)
        comp_idx_global = 0

        workers = self.resolve_worker_count(len(meta))
        use_parallel = (
            (pool is not None or (workers > 1 and total_comps >= 200))
            and self.workspace.key_path.is_file()
        )
        own_pool = False
        active_pool = pool
        if use_parallel and active_pool is None:
            active_pool = self.create_worker_pool(workers)
            own_pool = True

        pending_worker_jobs: List[Tuple[int, int, str, List[Dict[str, Any]]]] = []
        in_flight_futs: List[Any] = []
        max_in_flight = max(4, workers * 2)

        def _drain_cluster_futures(wait_all: bool = False) -> None:
            from concurrent.futures import FIRST_COMPLETED, wait as cf_wait
            while in_flight_futs:
                if not wait_all and len(in_flight_futs) < max_in_flight:
                    done_set = [f for f in in_flight_futs if f.done()]
                    if not done_set:
                        break
                    for f in done_set:
                        in_flight_futs.remove(f)
                        self.workspace.insert_clusters_index(f.result())
                    break
                done, _ = cf_wait(in_flight_futs, return_when=FIRST_COMPLETED)
                for f in done:
                    in_flight_futs.remove(f)
                    self.workspace.insert_clusters_index(f.result())

        try:
            for batch_roots in comp_batches:
                if cancel_check and cancel_check():
                    raise ScanCancelledError("Scan cancelled during clustering hydration.")

                needed_by_cid: Dict[int, List[Tuple[int, int]]] = defaultdict(list)
                for root in batch_roots:
                    for n in comp_nodes[root]:
                        pos = bisect_right(starts, n) - 1
                        if 0 <= pos < len(meta):
                            s_idx, e_idx, cid = meta[pos]
                            if s_idx <= n < e_idx:
                                needed_by_cid[cid].append((n, n - s_idx))

                # Sequential single-pass chunk hydration (eliminates random decrypt thrashing!)
                batch_recs: Dict[int, Dict[str, Any]] = {}
                for cid in sorted(needed_by_cid.keys()):
                    chunk_recs = self.workspace.get_chunk_records(cid)
                    for rec_idx, offset in needed_by_cid[cid]:
                        if 0 <= offset < len(chunk_recs):
                            batch_recs[rec_idx] = chunk_recs[offset]
                    chunk_recs = None
                needed_by_cid.clear()
                self.workspace.clear_chunk_cache()

                for root in batch_roots:
                    if cancel_check and (comp_idx_global & 63) == 0 and cancel_check():
                        raise ScanCancelledError("Scan cancelled during clustering stage.")

                    nodes = sorted(comp_nodes[root])
                    node_recs: Dict[int, Dict[str, Any]] = {
                        n: batch_recs[n] for n in nodes if n in batch_recs
                    }

                    # Order deterministically by Salesforce Id just like DuplicateClusteringEngine
                    id_sorted_nodes = sorted(
                        node_recs.keys(),
                        key=lambda n: str(node_recs[n].get("Id") or node_recs[n].get("id") or f"{n:012d}"),
                    )
                    node_pos = {nid: pos for pos, nid in enumerate(id_sorted_nodes)}

                    adj: Dict[int, Dict[int, Tuple[int, str]]] = defaultdict(dict)
                    for u, v, sc, cls_name in comp_edges[root]:
                        if u in node_recs and v in node_recs:
                            adj[u][v] = (sc, cls_name)
                            adj[v][u] = (sc, cls_name)

                    clustered: Set[int] = set()
                    for i in id_sorted_nodes:
                        if i in clustered or i not in adj:
                            continue

                        neighbors = sorted(
                            adj[i].keys(),
                            key=lambda j: (-adj[i][j][0], node_pos[j]),
                        )
                        clique: List[int] = []
                        pairwise_scores: List[int] = []
                        cluster_cls = MatchClassification.CONFIRMED_DUPLICATE

                        for j in neighbors:
                            if j in clustered:
                                continue
                            if clique and not all(j in adj[m] for m in clique):
                                continue
                            if not clique:
                                clique.append(i)
                            clique.append(j)
                            clustered.add(j)

                            sc, edge_cls = adj[i][j]
                            pairwise_scores.append(sc)
                            if edge_cls == MatchClassification.REVIEW_REQUIRED:
                                cluster_cls = MatchClassification.REVIEW_REQUIRED
                            elif (
                                edge_cls == MatchClassification.POSSIBLE_DUPLICATE
                                and cluster_cls != MatchClassification.REVIEW_REQUIRED
                            ):
                                cluster_cls = MatchClassification.POSSIBLE_DUPLICATE

                        if clique:
                            clustered.add(i)
                            members = [node_recs[idx] for idx in clique]
                            group_conf = min(pairwise_scores) if pairwise_scores else 90

                            if use_parallel and active_pool is not None:
                                from app.scanning.mp_workers import worker_build_cluster_batch
                                pending_worker_jobs.append((cluster_seq, group_conf, cluster_cls, members))
                                cluster_seq += 1
                                duplicate_records_total += len(members)
                                if len(pending_worker_jobs) >= 1000:
                                    in_flight_futs.append(
                                        active_pool.submit(
                                            worker_build_cluster_batch,
                                            result_batch_id,
                                            pending_worker_jobs,
                                            prefix,
                                        )
                                    )
                                    result_batch_id += 1
                                    pending_worker_jobs = []
                                    _drain_cluster_futures(wait_all=False)
                                continue

                            match_reasons: List[str] = []
                            matching_signals: List[str] = []
                            conflicting_fields: List[str] = []
                            responsible_fields: List[str] = []
                            anchor_rec = node_recs[i]
                            anchor_ext = pack_compact_feature_record(
                                extract_matching_features_for_scan(
                                    anchor_rec, describe_meta=self.describe_meta, selected_fields=self.selected_fields, _plan=plan
                                )
                            )
                            for j in clique[1:]:
                                sec_ext = pack_compact_feature_record(
                                    extract_matching_features_for_scan(
                                        node_recs[j], describe_meta=self.describe_meta, selected_fields=self.selected_fields, _plan=plan
                                    )
                                )
                                m_res = RapidIdentityMatcher.evaluate(
                                    anchor_rec,
                                    node_recs[j],
                                    describe_meta=self.describe_meta,
                                    weights=match_weights,
                                    selected_fields=self.selected_fields,
                                    _meta_map=meta_map,
                                    _preextracted=(anchor_ext, sec_ext),
                                )
                                for r in m_res.combined_match_reasons:
                                    if r not in match_reasons:
                                        match_reasons.append(r)
                                for s in m_res.matching_signals:
                                    if s not in matching_signals:
                                        matching_signals.append(s)
                                for cf in m_res.conflicting_fields:
                                    if cf not in conflicting_fields:
                                        conflicting_fields.append(cf)
                                for rf in m_res.responsible_fields:
                                    if rf not in responsible_fields:
                                        responsible_fields.append(rf)

                            suggested_master_id, master_reason, master_reasons_list, candidate_scores = (
                                FieldSurvivorshipEngine.select_suggested_master_detailed(
                                    members,
                                    describe_meta=self.describe_meta,
                                    s_object_type=self.s_object_type,
                                )
                            )
                            cluster_id = f"{prefix}{cluster_seq:03d}"
                            out_clusters_batch.append({
                                "_seq": cluster_seq,
                                "clusterId": cluster_id,
                                "confidenceScore": group_conf,
                                "matchClassification": cluster_cls,
                                "matchLabel": _cluster_match_label(cluster_cls, conflicting_fields),
                                "matchingSignals": matching_signals,
                                "responsibleFields": responsible_fields,
                                "conflictingFields": conflicting_fields,
                                "selectedFieldsUsed": self.selected_fields or [],
                                "recordCount": len(members),
                                "suggestedMasterId": suggested_master_id,
                                "masterSelectionReason": master_reason,
                                "masterSelectionReasons": master_reasons_list,
                                "candidateMasterScores": candidate_scores,
                                "matchReasons": match_reasons,
                                "recordIds": [str(m.get("Id") or m.get("id") or "") for m in members],
                                "records": members,
                            })
                            cluster_seq += 1
                            duplicate_records_total += len(members)

                            if len(out_clusters_batch) >= 1000:
                                self.workspace.write_cluster_batch(result_batch_id, out_clusters_batch)
                                result_batch_id += 1
                                out_clusters_batch.clear()

                    if progress_cb and (comp_idx_global % 100 == 0 or comp_idx_global == total_comps - 1):
                        progress_cb({
                            "processedComponents": comp_idx_global + 1,
                            "totalComponents": total_comps,
                            "clustersCount": cluster_seq - 1,
                            "duplicateRecordsCount": duplicate_records_total,
                        })
                    comp_idx_global += 1

                batch_recs.clear()

            if use_parallel and active_pool is not None:
                if pending_worker_jobs:
                    from app.scanning.mp_workers import worker_build_cluster_batch
                    in_flight_futs.append(
                        active_pool.submit(
                            worker_build_cluster_batch,
                            result_batch_id,
                            pending_worker_jobs,
                            prefix,
                        )
                    )
                    result_batch_id += 1
                    pending_worker_jobs = []
                _drain_cluster_futures(wait_all=True)

            if out_clusters_batch:
                self.workspace.write_cluster_batch(result_batch_id, out_clusters_batch)
                out_clusters_batch.clear()
        finally:
            if own_pool and active_pool is not None:
                active_pool.shutdown(wait=True, cancel_futures=False)

        done_cp = {
            "completed": True,
            "clustersCount": cluster_seq - 1,
            "duplicateRecordsCount": duplicate_records_total,
        }
        self.workspace.write_checkpoint("clustering", done_cp)
        if progress_cb:
            progress_cb(done_cp)
        return done_cp
