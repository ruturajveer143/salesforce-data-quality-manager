# 08 – Duplicate Clustering and Grouping

All clustering logic is implemented in `backend-python/app/matching/clustering.py` (`DuplicateClusteringEngine`, L9–L150) and master recommendation in `backend-python/app/matching/survivorship.py` (`FieldSurvivorshipEngine`, L186–L311) `[IMPLEMENTED]`.

---

## 1. Duplicate Pair vs Duplicate Cluster

| Concept | Definition in Codebase |
|---|---|
| **Duplicate Pair** | Two records `(i, j)` returned as a candidate by `CandidateBlockingEngine` whose `RapidIdentityMatcher.evaluate()` score satisfies `classification != NOT_DUPLICATE` (i.e., `confidence_score >= 45`). Stored as a bidirectional edge in `adj[i][j]` and `adj[j][i]` (`clustering.py` L32–L42). |
| **Duplicate Cluster (Group)** | A mutually compatible **clique** of 2 or more records built from `adj`, serialized with `clusterId`, `confidenceScore`, `matchClassification`, `suggestedMasterId`, `masterSelectionReasons`, `matchReasons`, and `records` (`clustering.py` L126–L141). |

---

## 2. How Groups Form & How Transitive Relationships Are Handled (`[IMPLEMENTED]`)

DQM **deliberately rejects naïve connected-component (transitive chaining) grouping** and uses **Complete-Linkage Clique Clustering** (`clustering.py` L44–L115):

1. Records are sorted deterministically by `Id` (`L23`).
2. Iterate unclustered anchor nodes `i` in `sorted(adj.keys())`.
3. Sort `i`'s neighbors `j` by highest pairwise confidence descending, then index ascending (`key=lambda j: (-adj[i][j].confidence_score, j)`).
4. Add neighbor `j` to `clique` **only if**:
   - `j` is not already in another cluster, **AND**
   - **`all(j in adj[m] for m in clique)`** (`L80`): record `j` must be a direct duplicate match against **every** member already inside the clique!
5. **Why Complete-Linkage Matters (Transitive False-Positive Guard)**:
   Suppose `A` matches `B` (`A ↔ B`), and `B` matches `C` (`B ↔ C`), **but `A` does NOT match `C`** (for example, `A` and `C` have conflicting identities or belong to different people). Under transitive union-find chaining, `A`, `B`, `C` would wrongly merge into one 3-record cluster (`A-B-C`), risking destructive merging of `A` into `C`. Complete-linkage forbids adding `C` unless `C` is linked to **both** `A` and `B` (`test_complete_linkage_prevents_transitive_false_positives` in `test_matching_and_quality.py`).

---

## 3. Cluster IDs, Group Scores, Counts & Multi-Record (e.g. 10-Record) Groups

- **Cluster ID Generation (`clustering.py` L48–L57, L123–L124)**:
  - `Contact` -> `DUP-CONTACT-001`, `DUP-CONTACT-002`, ...
  - `Lead` -> `DUP-LEAD-001`, `DUP-LEAD-002`, ...
  - Custom `*__c` -> `DUP-CUSTOM-001`, ...
  - Other standard objects (`Account`, etc.) -> `DUP-CLUSTER-001`, ...
- **Cluster Confidence & Worst-Edge Classification (`L107–L118`)**:
  - `confidenceScore = min(pairwise_scores)` (using `adj[i][j]` scores between anchor `i` and added clique members).
  - Cluster `matchClassification` takes the most conservative classification seen among `adj[i][j]` (`REVIEW_REQUIRED` > `POSSIBLE_DUPLICATE` > `CONFIRMED_DUPLICATE`).
- **Master Record Recommendation (`survivorship.py` L186–L311)**:
  Runs `evaluate_master_candidate` on every member strictly using business quality signals (never `Id` or timestamps):
  `score = (populated_fields * 2) + (8 if verified_email else 0) + (8 if verified_phone else 0) + min(18, len(valid_relationships) * 6) + min(16, len(priority_hits) * 3)`
  Tie-breakers: higher `score` -> higher `populatedFields` -> more verified `(email + phone)` (`L294–L303`).
- **10-Record Group Example (Observed Live on `Lead` `DUP-LEAD-002`)**:
  - Suppose 10 Leads for `"Amit Patil"` (`Amit Patil`, `Amit Patila`, `Amit Patilh`, etc.) share the `npfx`/`ntok`/`email` blocking keys and every pairwise check between each of the 9 variants and the anchor `Amit Patil` + existing members scores `69` (`REVIEW_REQUIRED` or higher).
  - Because `all(j in adj[m] for m in clique)` holds across all 10 records, all 10 form **1 Duplicate Group** (`DUP-LEAD-002`).
  - **KPI Count Distinction**:
    - `Duplicate Groups` (`clustersCount`): **`1`** group (or e.g. `13` groups total across the Lead dataset).
    - `Duplicate Records` (`duplicateCount` = `sum(len(c["records"]) for c in clusters)`): **`10`** records inside that one group (`20` records across a 20-record group, etc.).
  - **Side-by-Side Comparison (`sidepanel.js` L3273–L4070)**: Opens **all 10 records** in **Group Overview**, pins `1` fixed Master (`Amit Patil`), and lets the user step sequentially through **`Comparing 1 of 9 duplicate records` ... `Comparing 9 of 9 duplicate records`** via `Previous Record` / `Next Record` or chip clicks while preserving `activeWorkspaceOverrides` across the entire 10-record group.

---

## 4. Caching & Reuse (`api/duplicates.py` L19–L78) `[IMPLEMENTED]`

- Cluster lists are stored in **RAM only** keyed by `f"{orgId}:{canonical}"`:
  - `SCAN_CLUSTERS_CACHE`
  - `SCAN_ISSUES_CACHE`
  - `SCAN_STATS_CACHE`
  - `SCAN_SELECTED_FIELDS_CACHE`
- Calling `GET /api/duplicates/{sObjectType}` or `GET /api/dashboard/stats` reuses `SCAN_CLUSTERS_CACHE[cache_key]` if already scanned for the same `selectedFields` and `!forceRefresh`.
- Clicking **Detect Duplicates** (`runDuplicateDetectionBtn`) or changing records/matching weights calls `POST /api/scan` with `forceRefresh: true` or clears `SCAN_CLUSTERS_CACHE`, forcing fresh computation (`api/duplicates.py` L332, L339; `sidepanel.js` L4158).
- Clearing `salesforce_record_service.live_record_cache` triggers `_invalidate_scan_caches` automatically via `register_cache_invalidation_hook` (`duplicates.py` L45).
