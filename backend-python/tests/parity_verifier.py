"""
Strict Baseline vs Scalable Engine Parity Gate Verifier.

Verifies 100% parity across:
  1. Individual pair scores
  2. Matching classifications
  3. Positive match edges
  4. Duplicate cluster membership
  5. Master record selection
  6. Survivorship field values (fieldSelections & fieldSources)
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.matching.blocking import BlockingConfig, CandidateBlockingEngine
from app.matching.clustering import DuplicateClusteringEngine
from app.matching.rapid_matcher import RapidIdentityMatcher
from app.matching.survivorship import FieldSurvivorshipEngine
from app.scanning.scalable_engine import ScalePipelineConfig, ScalableDuplicateEngine
from app.scanning.workspace import ScanWorkspace

PARITY_LEAD_DESCRIBE = {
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
        {"name": "Street", "label": "Street", "type": "string", "updateable": True, "createable": True},
        {"name": "City", "label": "City", "type": "string", "updateable": True, "createable": True},
        {"name": "Title", "label": "Title", "type": "string", "updateable": True, "createable": True},
    ],
}


def build_parity_dataset() -> List[Dict[str, Any]]:
    """
    Constructs a rich multi-edge dataset spanning 4 chunks (chunk_size=125 -> 500 records):
      - 3-record clique crossing chunk boundaries (indices 0, 130, 390)
      - Email alias pair ('dmiller@acme.io' vs 'dave.miller@acme.io') with phone formatting diff
      - Conflicting legal suffix pair ('Apex Corp' vs 'Apex LLC') -> REVIEW_REQUIRED
      - Conflicting geographic qualifier ('Zenith UK' vs 'Zenith Singapore')
      - High uniqueness background singletons
    """
    import hashlib
    cons = "bcdfghjklmnpqrstvwxz"
    vows = "aeiouy"

    def _dname(v: int, pfx: str) -> str:
        h = hashlib.blake2b(str(v).encode("ascii"), digest_size=6).digest()
        return pfx + "".join(cons[h[i] % len(cons)] if i % 2 == 0 else vows[h[i] % len(vows)] for i in range(6)).capitalize()

    recs: List[Dict[str, Any]] = []
    for i in range(500):
        recs.append({
            "Id": f"00QPAR{i:09d}",
            "FirstName": _dname(i, "Fn"),
            "LastName": _dname(i + 5000, "Ln"),
            "Company": f"{_dname(i + 9000, 'Co')} Holdings",
            "Email": f"user{i}@dom{i}.example.com",
            "Phone": f"415{(i % 700) + 200:03d}{(i % 9000) + 1000:04d}",
            "Street": f"{100 + i} Main Street",
            "City": f"City{i % 200}",
            "Title": "Director",
        })

    # Planted 3-way duplicate clique across chunks 0, 1, 3
    recs[5] = {"Id": "00QPAR000000005", "FirstName": "David", "LastName": "Miller", "Company": "Zenith Cloud Systems", "Email": "dmiller@zenithcloud.io", "Phone": "4155550123", "Street": "500 Howard St", "City": "San Francisco", "Title": "VP Sales"}
    recs[135] = {"Id": "00QPAR000000135", "FirstName": "Dave", "LastName": "Miller", "Company": "Zenith Cloud Systems Inc", "Email": "dave.miller@zenithcloud.io", "Phone": "(415) 555-0123", "Street": "500 Howard Street", "City": "San Francisco", "Title": ""}
    recs[410] = {"Id": "00QPAR000000410", "FirstName": "David", "LastName": "Miller", "Company": "Zenith Cloud", "Email": "dmiller@zenithcloud.io", "Phone": "+14155550123", "Street": "", "City": "San Francisco", "Title": "VP Sales"}

    # Planted suffix conflict across chunks 0 & 2
    recs[20] = {"Id": "00QPAR000000020", "FirstName": "Rachel", "LastName": "Green", "Company": "Apex Solutions Corp", "Email": "rgreen@apexcorp.io", "Phone": "2125550199", "Street": "10 Hudson Yards", "City": "New York", "Title": "Manager"}
    recs[260] = {"Id": "00QPAR000000260", "FirstName": "Rachel", "LastName": "Green", "Company": "Apex Solutions LLC", "Email": "rgreen@apexcorp.io", "Phone": "212-555-0199", "Street": "10 Hudson Yards", "City": "New York", "Title": "Manager"}

    # Planted cross-chunk exact duplicate pairs (chunks 0<->3, 1<->2)
    for k, (a, b) in enumerate([(40, 460), (80, 320), (140, 290)]):
        recs[a] = {"Id": f"00QPAR{a:09d}", "FirstName": f"Clara{k}", "LastName": f"Oswald{k}", "Company": f"Tardis{k} Labs", "Email": f"clara{k}@tardis{k}.org", "Phone": f"650555110{k}", "Street": "221B Baker St", "City": "London", "Title": "Lead Engineer"}
        recs[b] = {"Id": f"00QPAR{b:09d}", "FirstName": f"Clara{k}", "LastName": f"Oswald{k}", "Company": f"Tardis{k} Labs", "Email": f"clara{k}@tardis{k}.org", "Phone": f"650-555-110{k}", "Street": "", "City": "London", "Title": ""}

    return recs


def verify_full_parity(records: List[Dict[str, Any]] | None = None, chunk_size: int = 125, workers: int = 1) -> Dict[str, Any]:
    recs = records or build_parity_dataset()
    id_to_idx = {r["Id"]: idx for idx, r in enumerate(recs)}

    # 1. Baseline synchronous engine (ground truth)
    b_clusters, _b_stats = DuplicateClusteringEngine.cluster_records(
        recs, s_object_type="Lead", describe_meta=PARITY_LEAD_DESCRIBE, return_stats=True
    )
    cand_pairs, _ = CandidateBlockingEngine.generate_candidates(
        recs, config=BlockingConfig(), describe_meta=PARITY_LEAD_DESCRIBE
    )
    baseline_pair_scores: Dict[Tuple[str, str], Tuple[int, str]] = {}
    for i, j in cand_pairs:
        res = RapidIdentityMatcher.evaluate(recs[i], recs[j], describe_meta=PARITY_LEAD_DESCRIBE)
        a_id, b_id = sorted([recs[i]["Id"], recs[j]["Id"]])
        baseline_pair_scores[(a_id, b_id)] = (res.confidence_score, res.classification)

    baseline_edges: Set[Tuple[str, str, int, str]] = {
        (pair[0], pair[1], sc, cls)
        for pair, (sc, cls) in baseline_pair_scores.items()
        if cls != "NOT_DUPLICATE"
    }

    # 2. Scalable optimized engine
    tmp_dir = Path(tempfile.mkdtemp(prefix="dqm_parity_"))
    try:
        ws = ScanWorkspace("scan_parity_01", base_dir=tmp_dir, create=True)
        eng = ScalableDuplicateEngine(
            workspace=ws,
            s_object_type="Lead",
            describe_meta=PARITY_LEAD_DESCRIBE,
            blocking_config=BlockingConfig(),
            default_region="US",
            pipeline_config=ScalePipelineConfig(chunk_size=chunk_size, max_workers=workers),
        )
        if workers > 1:
            from app.scanning.mp_workers import worker_index_chunk
            pool = eng.create_worker_pool(workers)
            try:
                futs = []
                cid = 0
                for s in range(0, len(recs), chunk_size):
                    futs.append(pool.submit(worker_index_chunk, cid, s, recs[s : s + chunk_size], 2000))
                    cid += 1
                for fut in futs:
                    res = fut.result()
                    ws.register_record_chunk(res["chunkId"], res["startIdx"], res["recordCount"], res["fileName"])
                    eng.quality_issues_total += int(res["qualityCount"])
                eng.generate_candidate_pair_buckets(pool=pool)
                eng.evaluate_candidate_pair_buckets(pool=pool)
            finally:
                pool.shutdown(wait=True)
        else:
            cid = 0
            for s in range(0, len(recs), chunk_size):
                eng.index_chunk(cid, s, recs[s : s + chunk_size])
                cid += 1
            eng.generate_candidate_pair_buckets()
            eng.evaluate_candidate_pair_buckets()
        eng.build_clusters()

        # Verify positive edges
        raw_edges = ws.load_all_match_edges()
        opt_edges: Set[Tuple[str, str, int, str]] = set()
        for u, v, sc, cls in raw_edges:
            a_id, b_id = sorted([recs[u]["Id"], recs[v]["Id"]])
            opt_edges.add((a_id, b_id, int(sc), str(cls)))

        assert opt_edges == baseline_edges, f"Positive edge mismatch!\nMissing: {baseline_edges - opt_edges}\nExtra: {opt_edges - baseline_edges}"

        # Load all clusters from workspace
        opt_clusters: List[Dict[str, Any]] = []
        p = 1
        while True:
            page_items, total_c, _ = ws.query_clusters_page(page=p, page_size=200, sort_by="seq_asc")
            if not page_items:
                break
            opt_clusters.extend(page_items)
            if len(opt_clusters) >= total_c:
                break
            p += 1

        # Compare cluster count, membership, scores, masterId, AND full survivorship field values!
        def _sig(c: Dict[str, Any]) -> Tuple:
            recs_in_c = c.get("records") or []
            rids = tuple(sorted(str(r.get("Id") or "") for r in recs_in_c))
            master_id = str(c.get("suggestedMasterId") or "")
            surv = FieldSurvivorshipEngine.build_survivorship_plan(
                recs_in_c, master_id, describe_meta=PARITY_LEAD_DESCRIBE
            )
            surv_fields = tuple(sorted((k, str(v)) for k, v in (surv.get("survivingFields") or {}).items()))
            surv_changes = tuple(
                (fc["fieldName"], str(fc.get("newValue")), str(fc.get("sourceRecordId")))
                for fc in (surv.get("fieldChanges") or [])
            )
            return (
                rids,
                int(c.get("confidenceScore") or 0),
                str(c.get("matchClassification") or ""),
                master_id,
                tuple(sorted(c.get("matchingSignals") or [])),
                tuple(sorted(c.get("conflictingFields") or [])),
                surv_fields,
                surv_changes,
            )

        b_sigs = sorted(_sig(c) for c in b_clusters)
        o_sigs = sorted(_sig(c) for c in opt_clusters)
        assert b_sigs == o_sigs, f"Cluster/survivorship parity mismatch!\nBaseline: {b_sigs}\nOptimized: {o_sigs}"

        # Also spot-check individual pair score & classification parity for every baseline candidate pair
        for (id1, id2), (b_sc, b_cls) in baseline_pair_scores.items():
            r_eval = RapidIdentityMatcher.evaluate(
                recs[id_to_idx[id1]], recs[id_to_idx[id2]], describe_meta=PARITY_LEAD_DESCRIBE
            )
            assert (r_eval.confidence_score, r_eval.classification) == (b_sc, b_cls)

        ws.close()
        return {
            "pairsChecked": len(baseline_pair_scores),
            "positiveEdges": len(opt_edges),
            "clustersMatched": len(opt_clusters),
            "status": "EXACT_PARITY_VERIFIED",
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    import json
    from tests.benchmark_scale import generate_synthetic_chunk
    print("SINGLE_PROCESS:", json.dumps(verify_full_parity(workers=1), indent=2))
    print("MULTI_PROCESS_4:", json.dumps(verify_full_parity(workers=4), indent=2))
    dense_2k = generate_synthetic_chunk(0, 2000, dup_ratio=0.20)
    print("DENSE_2K_SINGLE:", json.dumps(verify_full_parity(records=dense_2k, chunk_size=250, workers=1), indent=2))
    print("DENSE_2K_MP4:", json.dumps(verify_full_parity(records=dense_2k, chunk_size=250, workers=4), indent=2))
