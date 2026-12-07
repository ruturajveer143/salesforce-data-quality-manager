from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple
from app.matching.blocking import BlockingConfig, CandidateBlockingEngine
from app.matching.field_eligibility import normalize_selected_fields
from app.matching.rapid_matcher import MatchClassification, MatchResult, RapidIdentityMatcher
from app.matching.survivorship import FieldSurvivorshipEngine


class DuplicateClusteringEngine:
    @staticmethod
    def cluster_records(
        records: List[Dict[str, Any]],
        s_object_type: str = "Account",
        blocking_config: Optional[BlockingConfig] = None,
        return_stats: bool = False,
        describe_meta: Optional[Dict[str, Any]] = None,
        selected_fields: Optional[List[str]] = None,
    ):
        selected_norm = normalize_selected_fields(selected_fields)
        if not records or len(records) < 2:
            return ([], {"totalRecords": len(records or []), "candidatePairsCount": 0, "clustersCount": 0, "selectedFieldsUsed": selected_norm or []}) if return_stats else []

        sorted_records = sorted(records, key=lambda r: str(r.get("Id", "")))

        # 1. Configurable candidate generation (replaces brute-force O(N^2))
        cfg = blocking_config or BlockingConfig()
        candidate_pairs, block_stats = CandidateBlockingEngine.generate_candidates(
            sorted_records, cfg, describe_meta=describe_meta, selected_fields=selected_norm
        )

        # 2. Single-pass deduplicated pairwise matching & positive adjacency graph
        adj: Dict[int, Dict[int, MatchResult]] = defaultdict(dict)
        for i, j in candidate_pairs:
            match = RapidIdentityMatcher.evaluate(
                sorted_records[i],
                sorted_records[j],
                describe_meta=describe_meta,
                selected_fields=selected_norm,
            )
            if match.is_duplicate_or_review_candidate:
                adj[i][j] = match
                adj[j][i] = match

        # 3. Complete-linkage clique clustering over positive match graph
        clustered_indices: Set[int] = set()
        clusters: List[Dict[str, Any]] = []

        cluster_seq = 1
        prefix = "DUP-CLUSTER-"
        upper_type = s_object_type.upper()
        if upper_type == "CONTACT":
            prefix = "DUP-CONTACT-"
        elif upper_type == "LEAD":
            prefix = "DUP-LEAD-"
        elif upper_type.endswith("__C"):
            prefix = "DUP-CUSTOM-"

        for i in sorted(adj.keys()):
            if i in clustered_indices:
                continue

            # Deterministic neighbor order sorted by confidence descending, then index ascending
            neighbors = sorted(
                adj[i].keys(),
                key=lambda j: (-adj[i][j].confidence_score, j),
            )
            clique: List[int] = []
            match_reasons: List[str] = []
            matching_signals: List[str] = []
            conflicting_fields: List[str] = []
            responsible_fields: List[str] = []
            pairwise_scores: List[int] = []
            cluster_classification = MatchClassification.CONFIRMED_DUPLICATE

            for j in neighbors:
                if j in clustered_indices:
                    continue

                # Complete-linkage check: j must be directly linked to ALL existing clique members
                if clique and not all(j in adj[m] for m in clique):
                    continue

                if not clique:
                    clique.append(i)
                clique.append(j)
                clustered_indices.add(j)

                match = adj[i][j]
                pairwise_scores.append(match.confidence_score)

                for reason in match.combined_match_reasons:
                    if reason not in match_reasons:
                        match_reasons.append(reason)

                for sig in match.matching_signals:
                    if sig not in matching_signals:
                        matching_signals.append(sig)

                for cf in match.conflicting_fields:
                    if cf not in conflicting_fields:
                        conflicting_fields.append(cf)

                for rf in match.responsible_fields:
                    if rf not in responsible_fields:
                        responsible_fields.append(rf)

                if match.classification == MatchClassification.REVIEW_REQUIRED:
                    cluster_classification = MatchClassification.REVIEW_REQUIRED
                elif (
                    match.classification == MatchClassification.POSSIBLE_DUPLICATE
                    and cluster_classification != MatchClassification.REVIEW_REQUIRED
                ):
                    cluster_classification = MatchClassification.POSSIBLE_DUPLICATE

            if clique:
                clustered_indices.add(i)
                cluster_members = [sorted_records[idx] for idx in clique]
                group_confidence = min(pairwise_scores) if pairwise_scores else 90
                suggested_master_id, master_reason, master_reasons_list, candidate_scores = FieldSurvivorshipEngine.select_suggested_master_detailed(
                    cluster_members, describe_meta=describe_meta, s_object_type=s_object_type
                )

                cluster_id = f"{prefix}{cluster_seq:03d}"
                cluster_seq += 1

                clusters.append({
                    "clusterId": cluster_id,
                    "confidenceScore": group_confidence,
                    "matchClassification": cluster_classification,
                    "matchingSignals": matching_signals,
                    "responsibleFields": responsible_fields,
                    "conflictingFields": conflicting_fields,
                    "selectedFieldsUsed": selected_norm or [],
                    "recordCount": len(cluster_members),
                    "suggestedMasterId": suggested_master_id,
                    "masterSelectionReason": master_reason,
                    "masterSelectionReasons": master_reasons_list,
                    "candidateMasterScores": candidate_scores,
                    "matchReasons": match_reasons,
                    "records": cluster_members,
                })

        if return_stats:
            stats = dict(block_stats)
            stats["positiveEdgesCount"] = sum(len(v) for v in adj.values()) // 2
            stats["clustersCount"] = len(clusters)
            stats["selectedFieldsUsed"] = selected_norm or []
            return clusters, stats

        return clusters
