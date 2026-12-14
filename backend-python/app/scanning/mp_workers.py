"""
Windows spawn-safe multiprocessing worker routines for 1M-record scalable duplicate detection.

Security invariants:
  - Encryption keys are NEVER passed via process arguments, environment variables, logs, or plaintext files.
  - Each spawned worker unseals `key.dpapi` independently via Windows DPAPI (`CryptUnprotectData`).
  - Workers NEVER open or write to SQLite (`scan.db`) or shared manifests; only the single coordinator process writes SQLite.
  - Workers write strictly to task/PID-owned files (`chunk_<id>.enc`, `fchunk_<id>.enc`, `sorttags_<id>.enc`,
    `part_<pid>_p<os_pid>.bin`).
  - Mega-block sort tags never reach disk in plaintext (AES-256-GCM sidecars only) and mega-block ordering is
    (plaintext sort tag, rec_idx): identical to the in-process engine and independent of per-scan key material.
"""

from __future__ import annotations

import os
import struct
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app.matching.blocking import BlockingConfig, CandidateBlockingEngine
from app.matching.field_eligibility import (
    CompiledFieldExtractionPlan,
    build_field_meta_map,
    extract_matching_features_for_scan,
    get_compiled_extraction_plan,
    pack_compact_feature_record,
)
from app.matching.rapid_matcher import RapidIdentityMatcher
from app.matching.survivorship import FieldSurvivorshipEngine
from app.quality.rules import DataQualityEngine
from app.scanning.dpapi_crypto import ScanCryptoContext
from app.scanning.sort_tags import (
    ZERO_SORT_TAG,
    SortTagTable,
    compute_sort_tag,
    load_sort_tag_table,
    write_sort_tag_sidecar,
)

INDEX_ENTRY_STRUCT = struct.Struct("<12sI12s")
LEGACY_INDEX_ENTRY_STRUCT = struct.Struct("<12sI")
PAIR_ENTRY_STRUCT = struct.Struct("<II")

_WORKER_CTX: Dict[str, Any] = {}


def init_scan_worker(
    scan_id: str,
    root_dir_str: str,
    key_file_str: str,
    s_object_type: str,
    describe_meta: Optional[Dict[str, Any]],
    selected_fields: Optional[List[str]],
    blocking_strategies: Optional[List[str]],
    max_block_size: int,
    mega_block_window: int,
    default_region: str,
    match_weights: Dict[str, int],
    index_partitions: int,
    enforce_explicit_country_code: bool = False,
) -> None:
    """Initializes worker-local DPAPI-unsealed crypto, compiled schema plan, and matching config."""
    root_dir = Path(root_dir_str)
    crypto = ScanCryptoContext.load_for_scan(scan_id, Path(key_file_str))
    bcfg = BlockingConfig.from_list(blocking_strategies, max_block_size=max_block_size)
    bcfg.mega_block_window = int(mega_block_window or 8)
    plan = get_compiled_extraction_plan(describe_meta, selected_fields)
    meta_map = build_field_meta_map(describe_meta)

    _WORKER_CTX.clear()
    _WORKER_CTX.update({
        "scan_id": scan_id,
        "root_dir": root_dir,
        "records_dir": root_dir / "records",
        "features_dir": root_dir / "features",
        "indexes_dir": root_dir / "indexes",
        "checkpoints_dir": root_dir / "checkpoints",
        "results_dir": root_dir / "results",
        "crypto": crypto,
        "s_object_type": s_object_type,
        "describe_meta": describe_meta,
        "selected_fields": selected_fields,
        "bcfg": bcfg,
        "plan": plan,
        "meta_map": meta_map,
        "default_region": default_region or "US",
        "enforce_explicit_country_code": bool(enforce_explicit_country_code),
        "match_weights": dict(match_weights),
        "index_partitions": int(index_partitions),
    })


def worker_index_chunk(
    chunk_id: int,
    start_idx: int,
    records: List[Dict[str, Any]],
    preview_cap: int = 2000,
) -> Dict[str, Any]:
    """
    Encrypts chunk + compact feature chunk under AES-256-GCM, appends keyed digests
    into PID-isolated partition shards, and counts Data Quality issues.
    """
    ctx = _WORKER_CTX
    crypto: ScanCryptoContext = ctx["crypto"]
    records_dir: Path = ctx["records_dir"]
    features_dir: Path = ctx["features_dir"]
    indexes_dir: Path = ctx["indexes_dir"]
    bcfg: BlockingConfig = ctx["bcfg"]
    plan: CompiledFieldExtractionPlan = ctx["plan"]
    describe_meta = ctx["describe_meta"]
    selected_fields = ctx["selected_fields"]
    n_parts: int = ctx["index_partitions"]

    records_dir.mkdir(parents=True, exist_ok=True)
    features_dir.mkdir(parents=True, exist_ok=True)
    indexes_dir.mkdir(parents=True, exist_ok=True)

    # 1. Encrypt raw chunk (JSON + zlib + AES-256-GCM)
    rec_fname = f"chunk_{chunk_id:06d}.enc"
    rec_blob = crypto.encrypt_json(records, aad_label=f"records/{rec_fname}")
    (records_dir / rec_fname).write_bytes(rec_blob)

    # 2. Extract compact features + blocking keys once per record
    part_buffers: List[bytearray] = [bytearray() for _ in range(n_parts)]
    feature_list: List[Tuple[Any, ...]] = []
    sort_tags = bytearray()
    keys_emitted = 0
    extract_keys = CandidateBlockingEngine.extract_blocking_keys
    hash_key = crypto.hash_blocking_key
    pack_entry = INDEX_ENTRY_STRUCT.pack

    for local_i, rec in enumerate(records):
        rec_idx = start_idx + local_i
        ext = extract_matching_features_for_scan(
            rec,
            describe_meta=describe_meta,
            selected_fields=selected_fields,
            _plan=plan,
        )
        feature_list.append(pack_compact_feature_record(ext))
        # Plaintext mega-block sort tag stays in memory; persisted only inside the AES-GCM sidecar (step 3b).
        sort_tags += compute_sort_tag(ext)
        for bkey in extract_keys(
            rec,
            bcfg,
            describe_meta=describe_meta,
            selected_fields=selected_fields,
            _detailed=ext,
        ):
            digest = hash_key(bkey)
            part_id = digest[0] % n_parts
            part_buffers[part_id].extend(pack_entry(digest, rec_idx, ZERO_SORT_TAG))
            keys_emitted += 1

    # 3. Encrypt compact features chunk (pickle + zlib + AES-256-GCM)
    feat_fname = f"fchunk_{chunk_id:06d}.enc"
    feat_blob = crypto.encrypt_pickle(feature_list, aad_label=f"features/{feat_fname}")
    (features_dir / feat_fname).write_bytes(feat_blob)

    # 3b. Chunk-owned AES-256-GCM sort-tag sidecar, written before any partition entry references these records
    write_sort_tag_sidecar(crypto, indexes_dir, chunk_id, start_idx, bytes(sort_tags))

    # 4. Append into PID-isolated partition shards (zero write contention across workers)
    pid_tag = os.getpid()
    for part_id, buf in enumerate(part_buffers):
        if not buf:
            continue
        part_file = indexes_dir / f"part_{part_id:02x}_p{pid_tag}.bin"
        with open(part_file, "ab") as fh:
            fh.write(buf)

    # 5. Fast quality audit
    q_count, q_prevs = DataQualityEngine.audit_quality_issues_counts(
        records,
        s_object_type=ctx["s_object_type"],
        default_region=ctx["default_region"],
        preview_cap=max(0, int(preview_cap)),
        enforce_explicit_country_code=ctx.get("enforce_explicit_country_code", False),
    )

    return {
        "chunkId": chunk_id,
        "startIdx": start_idx,
        "recordCount": len(records),
        "fileName": rec_fname,
        "keysEmitted": keys_emitted,
        "qualityCount": q_count,
        "qualityPreviews": q_prevs,
    }


def _worker_sort_tag_table(chunk_meta: Optional[List[Tuple[int, int, int]]]) -> Optional[SortTagTable]:
    """Decrypts the sort-tag sidecars once per worker and chunk layout (reused across partitions)."""
    if not chunk_meta:
        return None
    ctx = _WORKER_CTX
    sig = tuple((int(s), int(e), int(c)) for s, e, c in chunk_meta)
    if ctx.get("_sort_tag_sig") != sig:
        ctx["_sort_tag_table"] = load_sort_tag_table(ctx["crypto"], ctx["indexes_dir"], sig)
        ctx["_sort_tag_sig"] = sig
    return ctx["_sort_tag_table"]


def worker_pair_gen_partition(
    part_id: int,
    starts: List[int],
    tile_span: int,
    max_b: int,
    mega_win: int,
    chunk_meta: Optional[List[Tuple[int, int, int]]] = None,
) -> Tuple[int, int, int, int, Dict[int, bytes]]:
    """
    Processes one index partition (summing any single- or multi-PID shard files),
    returns stripe-partitioned raw pairs bytes to the coordinator.
    """
    ctx = _WORKER_CTX
    indexes_dir: Path = ctx["indexes_dir"]
    shard_files = sorted(indexes_dir.glob(f"part_{part_id:02x}*.bin"))
    if not shard_files:
        return part_id, 0, 0, 0, {}

    buckets: Dict[bytes, List[int]] = defaultdict(list)
    tags_by_idx: Dict[int, bytes] = {}
    has_legacy = False

    for sf in shard_files:
        raw_bytes = sf.read_bytes()
        if len(raw_bytes) % INDEX_ENTRY_STRUCT.size == 0:
            for digest, rec_idx, tag_bytes in INDEX_ENTRY_STRUCT.iter_unpack(raw_bytes):
                buckets[digest].append(rec_idx)
                if rec_idx not in tags_by_idx:
                    tags_by_idx[rec_idx] = tag_bytes
        else:
            has_legacy = True
            for digest, rec_idx in LEGACY_INDEX_ENTRY_STRUCT.iter_unpack(raw_bytes):
                buckets[digest].append(rec_idx)
        del raw_bytes

    def _stripe_of(rec_idx: int) -> int:
        if not starts:
            return 0
        pos = bisect_right(starts, rec_idx) - 1
        if pos < 0:
            pos = 0
        return pos // tile_span

    stripe_buffers: Dict[int, bytearray] = defaultdict(bytearray)
    pack_pair = PAIR_ENTRY_STRUCT.pack
    total_buckets_seen = 0
    capped_mega_blocks = 0
    total_raw_pairs = 0
    sort_tbl: Optional[SortTagTable] = None
    sort_tbl_resolved = False  # sidecars decrypted lazily, once per partition task (and cached per worker)

    for indices in buckets.values():
        total_buckets_seen += 1
        uniq = list(dict.fromkeys(indices))
        size = len(uniq)
        if size < 2:
            continue

        if size > max_b:
            capped_mega_blocks += 1
            if not has_legacy:
                if not sort_tbl_resolved:
                    sort_tbl = _worker_sort_tag_table(chunk_meta)
                    sort_tbl_resolved = True
                if sort_tbl is not None:
                    tbl = sort_tbl
                    uniq.sort(key=lambda idx: tbl.mega_block_sort_key(idx, tags_by_idx))
                else:
                    uniq.sort(key=lambda idx: (tags_by_idx.get(idx, ZERO_SORT_TAG), idx))
            else:
                uniq.sort()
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

    out_bytes = {st_id: bytes(buf) for st_id, buf in stripe_buffers.items() if buf}
    return part_id, total_buckets_seen, capped_mega_blocks, total_raw_pairs, out_bytes


def worker_match_stripe(
    st_id: int,
    starts: List[int],
    meta: List[Tuple[int, int, int]],
) -> Tuple[int, int, List[Tuple[int, int, int, str]]]:
    """
    Evaluates one independent 2D chunk-tile row stripe using pre-extracted AES-GCM encrypted features
    with bounded stripe memory (`<= tile_span + 1` feature chunks live in RAM).
    """
    ctx = _WORKER_CTX
    checkpoints_dir: Path = ctx["checkpoints_dir"]
    pf = checkpoints_dir / f"pairs_stripe_{st_id:04d}.bin"
    if not pf.is_file():
        return st_id, 0, []

    crypto: ScanCryptoContext = ctx["crypto"]
    features_dir: Path = ctx["features_dir"]
    records_dir: Path = ctx["records_dir"]
    describe_meta = ctx["describe_meta"]
    selected_fields = ctx["selected_fields"]
    plan: CompiledFieldExtractionPlan = ctx["plan"]
    meta_map = ctx["meta_map"]
    match_weights = ctx["match_weights"]

    raw_bytes = pf.read_bytes()
    dedup_pairs: Set[Tuple[int, int]] = set(PAIR_ENTRY_STRUCT.iter_unpack(raw_bytes))
    del raw_bytes

    def _rank_and_off(rec_idx: int) -> Tuple[int, int]:
        pos = bisect_right(starts, rec_idx) - 1
        if pos < 0:
            return 0, 0
        s_idx = meta[pos][0]
        return pos, rec_idx - s_idx

    sorted_pairs_with_locs: List[Tuple[int, int, int, int, int, int]] = []
    for i, j in dedup_pairs:
        ri, oi = _rank_and_off(i)
        rj, oj = _rank_and_off(j)
        sorted_pairs_with_locs.append((rj, ri, oi, oj, i, j))
    dedup_pairs.clear()
    sorted_pairs_with_locs.sort(key=lambda item: (item[0], item[1], item[4], item[5]))

    def _load_feats_for_rank(rank: int) -> List[Dict[str, Any]]:
        cid = meta[rank][2]
        ffname = f"fchunk_{cid:06d}.enc"
        ftarget = features_dir / ffname
        if ftarget.is_file():
            return crypto.decrypt_pickle(ftarget.read_bytes(), aad_label=f"features/{ffname}")
        rfname = f"chunk_{cid:06d}.enc"
        rtarget = records_dir / rfname
        if not rtarget.is_file():
            return []
        recs = crypto.decrypt_json(rtarget.read_bytes(), aad_label=f"records/{rfname}")
        return [
            extract_matching_features_for_scan(
                r, describe_meta=describe_meta, selected_fields=selected_fields, _plan=plan
            )
            for r in recs
        ]

    left_feats_map: Dict[int, List[Dict[str, Any]]] = {}
    active_right_rank = -1
    active_right_feats: List[Dict[str, Any]] = []
    evaluated_pairs = 0
    pos_edges: List[Tuple[int, int, int, str]] = []
    _dummy_rec = {"Id": "1"}
    eval_fn = RapidIdentityMatcher.evaluate

    for rj, ri, oi, oj, i, j in sorted_pairs_with_locs:
        left_list = left_feats_map.get(ri)
        if left_list is None:
            left_list = active_right_feats if active_right_rank == ri else _load_feats_for_rank(ri)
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

        match = eval_fn(
            _dummy_rec,
            _dummy_rec,
            describe_meta=describe_meta,
            weights=match_weights,
            selected_fields=selected_fields,
            _meta_map=meta_map,
            _preextracted=(left_list[oi], right_list[oj]),
            _score_only=True,
        )
        evaluated_pairs += 1
        if match.is_duplicate_or_review_candidate:
            pos_edges.append((i, j, match.confidence_score, match.classification))

    left_feats_map.clear()
    active_right_feats = []
    sorted_pairs_with_locs.clear()
    return st_id, evaluated_pairs, pos_edges


MATCH_LABEL_CONFIRMED = "confirmed"
MATCH_LABEL_REVIEW_REQUIRED = "review_required"


def _cluster_match_label(classification: str, conflicting_fields: Optional[List[str]] = None) -> str:
    """
    Finding B-4: the persisted cluster label is the ONLY thing bulk-merge policies may trust.
    Anything that is not a clean CONFIRMED_DUPLICATE (or that carries conflicting fields) is
    'review_required' and therefore never eligible for unattended bulk merge.
    """
    if conflicting_fields:
        return MATCH_LABEL_REVIEW_REQUIRED
    if str(classification or "").upper() == "CONFIRMED_DUPLICATE":
        return MATCH_LABEL_CONFIRMED
    return MATCH_LABEL_REVIEW_REQUIRED


def worker_build_cluster_batch(
    batch_id: int,
    clique_jobs: List[Tuple[int, int, str, List[Dict[str, Any]]]],
    prefix: str,
) -> List[Tuple[int, str, int, str, int, str, int]]:
    """
    Computes match rationale, master record survivorship, and AES-GCM encrypted cluster JSON
    for a disjoint batch of deterministic cliques, returning lightweight index rows for SQLite.
    """
    ctx = _WORKER_CTX
    crypto: ScanCryptoContext = ctx["crypto"]
    results_dir: Path = ctx["results_dir"]
    describe_meta = ctx["describe_meta"]
    selected_fields = ctx["selected_fields"]
    plan: CompiledFieldExtractionPlan = ctx["plan"]
    meta_map = ctx["meta_map"]
    match_weights = ctx["match_weights"]
    s_object_type = ctx["s_object_type"]

    results_dir.mkdir(parents=True, exist_ok=True)
    out_clusters: List[Dict[str, Any]] = []
    rows: List[Tuple[int, str, int, str, int, str, int]] = []
    file_name = f"clusters_{batch_id:06d}.enc"

    eval_fn = RapidIdentityMatcher.evaluate
    surv_fn = FieldSurvivorshipEngine.select_suggested_master_detailed

    for idx_in_batch, (cluster_seq, group_conf, cluster_cls, members) in enumerate(clique_jobs):
        match_reasons: List[str] = []
        matching_signals: List[str] = []
        conflicting_fields: List[str] = []
        responsible_fields: List[str] = []

        anchor_rec = members[0]
        anchor_ext = pack_compact_feature_record(
            extract_matching_features_for_scan(
                anchor_rec, describe_meta=describe_meta, selected_fields=selected_fields, _plan=plan
            )
        )
        for sec_rec in members[1:]:
            sec_ext = pack_compact_feature_record(
                extract_matching_features_for_scan(
                    sec_rec, describe_meta=describe_meta, selected_fields=selected_fields, _plan=plan
                )
            )
            m_res = eval_fn(
                anchor_rec,
                sec_rec,
                describe_meta=describe_meta,
                weights=match_weights,
                selected_fields=selected_fields,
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

        suggested_master_id, master_reason, master_reasons_list, candidate_scores = surv_fn(
            members,
            describe_meta=describe_meta,
            s_object_type=s_object_type,
        )
        cluster_id = f"{prefix}{cluster_seq:03d}"
        out_clusters.append({
            "_seq": cluster_seq,
            "clusterId": cluster_id,
            "confidenceScore": group_conf,
            "matchClassification": cluster_cls,
            "matchLabel": _cluster_match_label(cluster_cls, conflicting_fields),
            "matchingSignals": matching_signals,
            "responsibleFields": responsible_fields,
            "conflictingFields": conflicting_fields,
            "selectedFieldsUsed": selected_fields or [],
            "recordCount": len(members),
            "suggestedMasterId": suggested_master_id,
            "masterSelectionReason": master_reason,
            "masterSelectionReasons": master_reasons_list,
            "candidateMasterScores": candidate_scores,
            "matchReasons": match_reasons,
            "recordIds": [str(m.get("Id") or m.get("id") or "") for m in members],
            "records": members,
        })
        rows.append((
            cluster_seq,
            cluster_id,
            int(group_conf),
            str(cluster_cls or "REVIEW_REQUIRED"),
            len(members),
            file_name,
            idx_in_batch,
        ))

    blob = crypto.encrypt_json(out_clusters, aad_label=f"results/{file_name}")
    (results_dir / file_name).write_bytes(blob)
    return rows
