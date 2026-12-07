# 06 – Complete Duplicate Detection Execution Flow

This document traces the **exact execution path** when the user clicks **Detect Duplicates** (`#runDuplicateDetectionBtn`) in DQM (`[IMPLEMENTED]`).

---

## 1. End-to-End 20-Step Trace

| Step | Stage | Exact File & Function/Class | Input | Processing Logic | Output / Next Component |
|---|---|---|---|---|---|
| **1** | **JS Button Click Event** | `extension/sidepanel/sidepanel.js` L4146–L4165 (`runDuplicateDetectionBtn` listener) | User click on `#runDuplicateDetectionBtn` | Verifies `isSalesforceConnected === true`, reads `sObj` from `#liveObjectSelectedValue` (or `#liveObjectSearchInput`), disables button. If `liveRecords` is empty, calls `fetchLiveRecords('FIRST')`; otherwise calls `fetchLiveAnalysis(sObj, { forceRefresh: true })`, then activates `Duplicates` tab. | Calls `fetchLiveAnalysis(sObjectType, opts)` |
| **2** | **Selected Object & Selected Fields Read** | `sidepanel.js` L2578–L2595 (`fetchLiveAnalysis`) | `sObjectType`, `liveSelectedFields`, `#liveRegionSelect`, `#liveEnforceExplicitCheck` | Increments `liveAnalysisRequestSeq` (stale-response guard). Reads `defaultRegion` (default `"US"`), `enforceExplicit`, and sets `selectedFields: liveSelectedFields.length > 0 ? liveSelectedFields : null`. | Builds JSON payload for `POST /api/scan` |
| **3** | **API Request Construction & Authenticated Proxy** | `sidepanel.js` L7122–L7141 (`sendApiRequest`) -> `extension/scripts/background.js` L1073–L1082, L1225–L1272 (`executeApiRequest`) | Endpoint `/api/scan?source=LIVE&sObjectType=...`, JSON body | `sidepanel.js` messages service worker `background.js` (`API_REQUEST`). `background.js` verifies/refreshes 256-bit `activeSessionToken` via `performHandshake()` if missing or within 10s of expiry, then sends HTTP `POST http://127.0.0.1:8080/api/scan` with header `X-Extension-Session-Token`. Auto-rehandshakes once on HTTP 401. | HTTP request hits FastAPI middleware |
| **4** | **Middleware & Security Gate** | `backend-python/app/core/middleware.py` L29–L67 (`loopback_security_middleware`) | FastAPI `Request` | Verifies TCP client is `127.0.0.1`/`::1`/`testclient`, validates `Origin == chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk`, validates `X-Extension-Session-Token` via `session_manager.validate_token()`, attaches CORS headers. | Dispatches to `scan_salesforce_records` |
| **5** | **Backend API Route & Request Validation** | `backend-python/app/api/duplicates.py` L247–L298 (`scan_salesforce_records`), L48–L244 (`_ensure_object_scanned`) | JSON body `{sObjectType, defaultRegion, forceRefresh, selectedFields, blockingStrategies, maxBlockSize}` | Extracts parameters, normalizes/deduplicates `selectedFields` via `normalize_selected_fields()`, optionally builds `BlockingConfig`. Calls `_ensure_object_scanned()`, which canonicalizes object name (`Account`/`Contact`/`Lead` or exact custom name), computes org-scoped `cache_key = f"{orgId}:{canonical}"`, and returns cached scan if `!force_refresh` and `SCAN_SELECTED_FIELDS_CACHE[cache_key] == selected_norm`. | Proceeds to Describe + Query |
| **6** | **Salesforce Describe & Live Record Retrieval** | `backend-python/app/salesforce/record_service.py` L336–L365 (`describe_object`), L447–L541 (`query_records`) | `canonical`, `limit=200`, `force_refresh`, `selected_norm` | Calls `describe_object(canonical)` (cached per org/object, else REST `GET /services/data/v60.0/sobjects/{canonical}/describe`). Then calls `query_records()` which builds SOQL up to 85 prioritized fields (`_select_soql_fields_from_describe`, including `selected_norm` and `__c` fields), runs `GET /query?q=SELECT ... LIMIT 200`, strips `"attributes"`, and updates `live_record_cache[cache_key]`. | Returns `describe_meta` + `records` list (up to 200 records) |
| **7** | **Object Capability & Schema Field Filtering** | `backend-python/app/api/duplicates.py` L199–L227; `app/matching/field_eligibility.py` L202–L330 (`get_eligible_matching_fields_from_describe`, `filter_record_by_selected_fields`) | `describe_meta`, `records`, `selected_norm` | Verifies object is queryable and `duplicateDetectionSupported`, and has `>= 1` eligible fields. During matching/blocking on each record, `filter_record_by_selected_fields()` keeps `Id` + only `selected_fields` (or all keys when unselected), synthesizing compound `Name` from `FirstName + LastName` if `"Name"` was chosen. | Filtered working record + `eligible_fields` |
| **8** | **Business Field Extraction & Normalization** | `app/matching/field_eligibility.py` L336–L498 (`extract_business_fields_detailed`); `app/matching/normalizers.py` (`EmailNormalizer`, `PhoneNormalizer`, `NameStemmer`, `AddressNormalizer`) | Working record + `describe_meta` + `selected_norm` | Maps eligible fields into structured identity slots (`name`, `company`, `phone`, `email`, `website`) + `secondary_texts`, strictly skipping `SYSTEM_NON_BUSINESS_FIELDS`, `autoNumber`, and `calculated` fields. Normalizers lowercase/split emails, strip legal/geo suffixes from names/companies, parse E.164/digits from phones, and abbreviate/normalize addresses. | Normalized field values passed to blocking & matcher |
| **9** | **Record Ordering & Candidate Generation** | `app/matching/clustering.py` L23–L29; `app/matching/blocking.py` L220–L282 (`CandidateBlockingEngine.generate_candidates`) | `records`, `BlockingConfig` | If `< 2` records, returns `[]`. Otherwise sorts records deterministically by `Id` (`L23`) and calls `generate_candidates()`, returning sorted unique index pairs `(i, j)` with `i < j`. | `candidate_pairs` + `block_stats` |
| **10** | **Multi-Key Blocking Logic** | `app/matching/blocking.py` L96–L218 (`extract_blocking_keys`) | Single record, `BlockingConfig`, `describe_meta`, `selected_fields` | Extracts inverted-index keys per active strategy (`email:*`, `edom_l1:*`, `phone:*`, `dom:*`, `npfx:*`, `ntok:*`, `nmeta:*`, `cpfx:*`, `ctok:*`, `comp_np:*`, `comp_nd:*`, `comp_nc:*`, plus `btext:*` for custom/selected fields). Caps buckets `> max_block_size` (`50` default; `200` if passed from `/api/scan` config) using sorted adjacent windowing (`mega_block_window = 8`). | Deduplicated `(i, j)` pair indices |
| **11–16** | **Pairwise Evaluation (Exact, Fuzzy, Field Comparison, Weights, Evidence, Score)** | `app/matching/clustering.py` L33–L42 -> `app/matching/rapid_matcher.py` L115–L1069 (`evaluate` -> `evaluate_detailed`) | Candidate pair `(r1, r2)`, `describe_meta`, `selected_fields`, `matching_config` | Evaluates 6 sections cleanly:<br>1. **Name** (Fuzzy `token_sort_ratio` + `jaro_winkler_similarity` on stemmed names, legal suffix & geo penalties).<br>2. **Company** (`FirstName+LastName` separated from `Company`).<br>3. **Phone** (10-digit tail exact match vs mismatch penalty).<br>4. **Email** (Exact vs fuzzy local part on corporate/public domains, public-domain guard, 1-char domain typo).<br>5. **Website/Domain** & **4B. Address** (normalized `token_sort_ratio`).<br>6. **Secondary / Custom `__c` Fields** (exact numeric/date/picklist/boolean/lookup; normalized token similarity `>= 0.90` for text).<br>Sums `positive_total`, subtracts `penalty_total`, counts `matched_strong_fields`, applies score caps (`69` if conflict, `79` if single-field or `< 2` strong matches), clamps `[0, 100]`. | `MatchResult` (`classification`, `confidence_score`, reasons, signals, conflicting/responsible fields) |
| **17** | **Threshold Classification** | `rapid_matcher.py` L1070–L1082 | `final_score`, conflict flags | If any identity/suffix/geo conflict: `REVIEW_REQUIRED` (`>= 45`) else `NOT_DUPLICATE`. Without conflicts: `>= 85` `CONFIRMED_DUPLICATE`, `>= 65` `POSSIBLE_DUPLICATE`, `>= 45` `REVIEW_REQUIRED`, `< 45` `NOT_DUPLICATE`. | Positive match edge stored if `!= NOT_DUPLICATE` |
| **18** | **Duplicate Clustering & Master Recommendation** | `app/matching/clustering.py` L44–L142 (`DuplicateClusteringEngine.cluster_records`); `app/matching/survivorship.py` L186–L311 | Positive adjacency graph `adj` | Builds cliques using **complete-linkage** (a candidate `j` joins a clique only if `j` matched **every** member already in that clique). Computes group score (`min(pairwise_scores)`), worst classification, merged reasons/signals, `DUP-*` cluster ID, and recommends Master strictly from business completeness/validity scores. | `clusters` list |
| **19** | **Quality Audit + Scan Cache + Response JSON** | `app/api/duplicates.py` L231–L298; `app/quality/rules.py` L10–L170 (`DataQualityEngine.audit_quality_issues`) | `clusters`, `records`, `block_stats` | Runs `audit_quality_issues(records, canonical, default_region)` for the Quality & Diff tab, caches `clusters`, `issues`, `stats`, and `selected_norm` in RAM (`SCAN_*_CACHE[f"{orgId}:{canonical}"]`), and returns JSON summary with `clustersCount`, `duplicateCount`, `qualityIssuesCount`, `clusters`, `issues`, `blockingStats`, `selectedFieldsUsed`. | HTTP 200 JSON back to `background.js` -> `sidepanel.js` |
| **20** | **UI Rendering & Comparison Trigger** | `sidepanel.js` L2580–L2612 (`fetchLiveAnalysis`), L2900–L3150 (`renderLiveDuplicates`), L4070–L4133 (`renderLiveQualityDiffs`), L3273–L4070 (`openDuplicateWorkspace`) | JSON scan response | Guards against stale async response (`reqSeq === liveAnalysisRequestSeq && currentObj === sObjectType`). Updates 4 KPI cards (`#liveTotalCountVal`, `#liveLoadedCountVal`, `#liveDupClustersVal`, `#liveQualityIssuesVal`), tab counts, summary banner, and renders cluster cards. Clicking **Review & Compare** opens the live Side-by-Side Workspace via `/api/salesforce/record/...`, `/lookups/resolve`, and `POST /api/duplicates/explain`. | User inspects duplicate groups, match breakdown, and field-by-field comparison |

---

## 2. Duplicate Detection Sequence Diagram

```mermaid
sequenceDiagram
    actor User
    participant UI as sidepanel.js (#runDuplicateDetectionBtn)
    participant BG as background.js (Service Worker)
    participant API as FastAPI duplicates.py (/api/scan)
    participant SFRec as record_service.py (Salesforce REST)
    participant Block as blocking.py (CandidateBlockingEngine)
    participant Match as rapid_matcher.py (RapidIdentityMatcher)
    participant Clust as clustering.py + survivorship.py

    User->>UI: Click "Detect Duplicates"
    UI->>UI: Increment liveAnalysisRequestSeq, read liveSelectedFields
    UI->>BG: sendMessage(API_REQUEST, POST /api/scan)
    BG->>API: HTTP POST /api/scan + X-Extension-Session-Token + Origin
    API->>API: loopback_security_middleware validates Origin & sessionToken
    API->>API: _ensure_object_scanned(sObjectType, selected_fields)
    API->>SFRec: describe_object(canonical) + query_records(limit=200, selected_fields)
    SFRec-->>API: Describe schema + clean records
    API->>Clust: cluster_records(records, canonical, describe_meta, selected_fields)
    Clust->>Block: generate_candidates(sorted_records, BlockingConfig)
    Block-->>Clust: deduplicated candidate pairs (i, j)
    loop For each candidate pair (i, j)
        Clust->>Match: evaluate(r1, r2, describe_meta, selected_fields)
        Match-->>Clust: MatchResult (score, classification, reasons, conflicts)
    end
    Clust->>Clust: Complete-linkage clique grouping + select_suggested_master_detailed()
    Clust-->>API: clusters + blockingStats
    API->>API: DataQualityEngine.audit_quality_issues() + update SCAN_*_CACHE
    API-->>BG: 200 OK {clustersCount, duplicateCount, clusters, issues, ...}
    BG-->>UI: scanResult JSON
    UI->>UI: Guard stale reqSeq/object -> render KPIs, Duplicates tab, Cluster cards
```
