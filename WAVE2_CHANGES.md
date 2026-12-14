# Wave 2 — Audit Remediation Change Summary

Branch: `arena/ae4a31c3-salesforce-data-quality-manage`
Scope: `backend-python/`, `extension/`, root `verify_installer_lifecycle.ps1` only. The legacy Java
`backend/` tree is untouched. Nothing was committed, pushed, merged, deployed or released.

## Verification

```
cd backend-python
PYTHONDONTWRITEBYTECODE=1 python -m pytest -q
# 166 passed, 9 failed
```

The 9 failures are **all** `tests/test_large_scale_scanning.py` and **all** the pre-existing Linux
limitation `RuntimeError: Per-scan key protection requires Windows DPAPI on win32.`
(`app/scanning/dpapi_crypto.py:139`). They are identical to the Wave 1 baseline and are not skipped
or weakened. Wave 1 baseline on this platform: 142 passed / 9 failed. Wave 2: **166 passed / 9 failed**
(+24 new tests, zero regressions).

Focused suites: `test_wave2_matching_and_policy.py` 10/10, `test_wave2_fetch_and_safety.py` 13/13,
`test_wave1_client_safety.py` 43/43, `test_bulk_merge_orchestrator.py` 6/6,
`test_apply_cleanup.py` 3/3, `test_cross_org_object_and_eligibility.py` 9/9,
`test_simplified_matching_and_selection.py` 8/8, `test_phase1_stabilization.py` 33/33.

## FIX 1 — Duplicate precision & hard-conflict rules (D-1, D-2)

| File | Change |
| --- | --- |
| `app/matching/placeholders.py` *(new)* | Shared, offline identity-precision primitives: `is_placeholder_phone` (`0000000000`, `1111111111`, `1234567890`, `9999999999`, single-digit runs, `555-0100`–`555-0199`), `is_placeholder_email` (`test@`, `noreply@`, `noemail@`, `na@`, `example.com`-style), `normalize_domain`, `is_generic_website` (facebook/linkedin/instagram/na.com/none.com…), `NICKNAME_EQUIVALENTS` + `person_name_conflict`, `identifier_fields`/`identifier_conflicts` (autoNumber / unique / externalId / identifier-shaped `Name`), `placeholder_reason`, `generic_domain_placeholder_reason`. |
| `app/matching/rapid_matcher.py` | Placeholder phone/email/website blanked **before** scoring (recorded in `placeholderSignalsIgnored`, and the pre-extracted digit tuple is neutralised so the bypass path cannot reintroduce them). New hard-conflict stage (`person_name_conflict` + `identifier_conflicts`) caps the score at **49** and forces `NOT_DUPLICATE`; domain-only evidence caps at **79** so a shared email/website can never reach `confirmed` alone. `MatchResult` gained `hard_conflict_reasons`, `has_hard_conflict`, `match_label`; explanation now emits `hardConflictReasons`, `placeholderSignalsIgnored`, `matchLabel`; `MATCH_LABEL_CONFIRMED/REVIEW_REQUIRED/NOT_DUPLICATE`. |
| `app/matching/blocking.py` | Blocking keys and domain extraction drop placeholder phones/emails and generic website hosts, so junk values never create blocks (or clusters). |
| `app/matching/matching_config.py` | `customObjectMatchingFields` persisted (`get/set_custom_object_matching_fields`, `get_matching_fields_for_object`, `requires_configured_matching_fields`); sanitiser ignores it and `update_matching_config` preserves it. |
| `app/salesforce/soap_merge.py` | Custom-object consolidation refuses to run with `MATCHING_FIELDS_NOT_CONFIGURED` when no admin field set exists. |
| `app/scanning/mp_workers.py`, `app/scanning/scalable_engine.py` | Every emitted cluster carries `matchLabel` (`_cluster_match_label()`). |

Observed: placeholder pair → `NOT_DUPLICATE`/0; `John Smith` vs `Mary Smith` → 49 `not_duplicate` with a
hard reason; `Bill`/`William` and `J`/`John` → not a conflict; `INV-0001` vs `INV-0002` → 49 hard
conflict; generic-website-only → `not_duplicate`; a genuine pair still `CONFIRMED_DUPLICATE`/100.

## FIX 2 — Bulk policy, proposal durability & audit protection (B-4, B-5, B-7)

| File | Change |
| --- | --- |
| `app/execution/bulk_merge_orchestrator.py` | `MergePolicy.required_match_label = "confirmed"` (+ `allowReviewRequiredClusters: false` in `to_dict`). `BulkMergeItem` persists `match_label`/`hard_conflicts`. `create_job` drops every non-`confirmed` or hard-conflicted cluster **regardless of score**; `_execute_cluster_item` re-checks at execution time and marks `SKIPPED`/`SKIPPED_REVIEW_REQUIRED`. `_resolve_cluster_match_label` fails closed (no label ⇒ `review_required`). Restored jobs without a label come back `review_required`. |
| `app/api/bulk_merge.py` | `POST /jobs` now **requires** `scanId` (`SCAN_ID_REQUIRED`), validates it against `job_manager` (`SCAN_NOT_FOUND`, `CROSS_ORG_SCAN`, `SCAN_NOT_COMPLETE`, `SCAN_OBJECT_MISMATCH`), stages only confirmed clusters and returns `NO_CONFIRMED_CLUSTERS` + `excludedReviewRequiredCount`. `approvedBy` is taken from the authenticated OAuth session (`username`, else `userId`) — the request body can no longer set it; missing identity ⇒ 403 `APPROVER_IDENTITY_UNAVAILABLE`. |
| `app/database/{models,connection,bulk_job_store}.py` | `match_label`/`hard_conflicts_json` columns on `bulk_merge_items` with additive `init_db()` migrations; persisted and replayed. |
| `app/database/proposal_store.py` *(new)*, `app/database/models.py` | `ExecutionProposalModel` + `PersistentProposalStore` (upsert, `load_all`, raise-on-failure). |
| `app/execution/proposal_engine.py` | Proposals rehydrate from SQLite on first read, persist on generate/approve/reject/execute/fail, `EXECUTING` never trusted after a restart (reset to `PENDING_REVIEW`), `_persist` raises `PROPOSAL_PERSISTENCE_FAILED`. Proposal carries `matchLabel`/`hardConflicts`; `execute_proposal` refuses `REVIEW_REQUIRED_NOT_MERGEABLE`. |
| `app/api/audit.py` | Retention floor: `retentionDays < 7` ⇒ **422** `RETENTION_BELOW_FLOOR` (+ `minimumRetentionDays`); a pre-cleanup snapshot is written **before** the purge and a snapshot failure aborts with 500 `SNAPSHOT_FAILED`; response carries `preCleanupSnapshotId`/`preCleanupSnapshotRecordCount`. |
| `app/scanning/job_manager.py` | `canonical_object(scan_id)` and `get_all_clusters(scan_id)` (paged over persisted, encrypted cluster batches). |
| `extension/sidepanel/sidepanel.js` | No `(In-Memory)` claims; unchanged in this item beyond dashboard wiring below. |

## FIX 3 — Crash-resume, API limit guard & sObject Collections (F-1, F-2, F-4, F-5)

| File | Change |
| --- | --- |
| `app/scanning/workspace.py` | `_durably_write_bytes` (temp file → `flush` → `fsync` → `os.replace` → POSIX dir fsync) used for every record chunk; checkpoints written with `_atomic_write_bytes` (fsync + atomic replace), SQLite first; new `persisted_chunk_stats()` is the resume ground truth. |
| `app/scanning/salesforce_retriever.py` | `ORDER BY CreatedDate ASC, Id ASC`; `_reconcile_checkpoint_with_disk()` rebuilds counters from persisted chunks (detects both "checkpoint ahead of disk" and "chunk written, checkpoint lost"); keyset resume `(CreatedDate, Id)` via `_keyset_where`/`_apply_keyset` on `INVALID_QUERY_LOCATOR`, no offset skipping; checkpoint only advanced **after** chunks are fsynced, and now records `lastCreatedDate`/`lastId`/`keysetResume`/`skipAlreadyPersisted`. |
| `app/scanning/api_limit_guard.py` | `proactive_pause_pct` (default **80%**, `DQM_API_PROACTIVE_PAUSE_PCT`), `ensure_write_allowed(org_id, operation)` raising `SalesforceLimitExceededError(code="PROACTIVE_API_PAUSE")` in cooldown or over threshold, `proactive_state()`. |
| `app/salesforce/record_service.py` | `update_record` routed through the guard; new `update_records_bulk()` → `PATCH /services/data/vXX.X/composite/sobjects`, ≤200 records/call, Describe resolved **once** per batch, guard-checked per call, failures reported per record. |
| `app/api/proposals.py` | `/api/resolution/apply-cleanup` batches every clean update through `update_records_bulk` (falls back to per-record failure reporting, never a false success). |
| `app/salesforce/soap_merge.py` | `_guarded_write()` routes SOAP merge POSTs, master PATCH, child-reparent PATCHes and victim DELETEs through the guard. `INVALID_SESSION_ID`/401 ⇒ refresh **once** and retry the same round (`SESSION_EXPIRED` when refresh fails); `_is_invalid_session()`. |
| `app/salesforce/oauth.py` | A rotated `refresh_token` is persisted immediately via `persist_rotated_refresh_token` before returning; failure is surfaced on `last_oauth_error`. |
| `app/salesforce/token_storage.py` | `persist_all_orgs_to_disk` writes via temp file + `fsync` + `os.replace` under `_TOKEN_FILE_LOCK`; new `persist_rotated_refresh_token()` raises `OAuthKeystoreError`/`OSError` instead of swallowing storage failure. |

## FIX 4 — Dashboard truth, Describe-driven quality & prod hygiene (F-3, Q-5, X-1)

| File | Change |
| --- | --- |
| `app/api/duplicates.py` | `/api/dashboard/stats`, `/api/quality/intelligence[/{obj}]` now accept `sObjectType` and are backed by `_latest_completed_full_scan(org, obj)` + `job_manager` stats/quality/clusters (`source: FULL_SCAN`, `isSample: false`). Only a scan whose `recordsProcessed >= totalExpectedRecords` counts as full. Otherwise the bounded 200-record sample is returned with `isSample: true`, `sampleLimit: 200`, `sampleBadge: "Sample (Oldest 200 Records)"`. No hardcoded `Account`. Seeded fixtures now require `DQM_DEV_MODE=1`. |
| `app/quality/rules.py` | Phone/email fields discovered from Describe (`type == "phone"`/`"email"`) in both audit paths; `_resolve_mandatory_fields` honours per-object `set_completeness_rules()/get_completeness_rules()` (persisted in `matching-config.json`) and still intersect with Describe. |
| `app/core/config.py` | `settings.dev_mode` — true only for `DQM_DEV_MODE` in {1,true,yes,on}, **off by default**. |
| `app/salesforce/org_manager.py`, `app/api/oauth.py` | Mock fixtures hidden/unloadable outside dev mode (404/403 `DEV_MODE_DISABLED`). |
| `extension/sidepanel/sidepanel.js`, `sidepanel.css` | Dashboard requests `?sObjectType=…`; a sample result renders the amber `Sample (Oldest 200 Records)` badge (`.sample-data-badge`), a full scan renders `<obj> Scanned Dataset` with the scan id as tooltip. |
| `verify_installer_lifecycle.ps1` | New `param([switch]$AllowDestructiveTest)`. Refuses to run (exit 2) when a real install/data directory exists (`%LOCALAPPDATA%\DigiCloud\…`, `%USERPROFILE%\.salesforce-dqm`, `$env:DQM_DIR`) unless explicitly acknowledged. |

## New tests

`backend-python/tests/test_wave2_matching_and_policy.py` (10) and
`backend-python/tests/test_wave2_fetch_and_safety.py` (13) cover the seven required scenarios:

1. `0000000000` placeholder and `John Smith` vs `Mary Smith` never `confirmed`.
2. `INV-0001` vs `INV-0002` hard conflict / never merged.
3. bulk policy rejecting `review_required` at score 96/97/99 (both at staging and at execution).
4. simulated mid-retrieval crash + resume ⇒ exactly 100%, zero drops, zero duplicates, checkpoint never
   ahead of durable chunks, `(CreatedDate, Id)` keyset predicate present.
5. cleanup batching via `composite/sobjects` (250 records ⇒ 2 calls of ≤200) and the guard blocking
   writes above 80%.
6. rotated `refresh_token` persisted atomically (no temp files left, decryptable) + failure paths raise;
   SOAP `INVALID_SESSION_ID` refresh-once-and-retry (asserted: exactly two POSTs).
7. dashboard `isSample: true` + `sampleLimit: 200` vs full-scan totals (1,000,000 records / 4,210
   clusters / 987 issues, `isSample: false`).

Plus: audit retention floor + pre-purge snapshot, dev-mode fixture gating, Describe-driven quality
fields, configurable completeness rules, and bulk `scanId`/confirmed-only staging.

## Test adjustments required by the hardening (no assertions weakened)

- `tests/conftest.py`: seeds `DQM_DEV_MODE=1` (the offline suite exercises fixture paths) and gives the
  synthetic org a `username`/`user_id` so audit approvals are attributable.
- `tests/test_bulk_merge_orchestrator.py`, `tests/test_phase1_stabilization.py`: clusters now declare
  `"matchLabel": "confirmed"`; the approval test no longer injects `approvedBy` (server-derived) and
  asserts the OAuth username is recorded.
- `tests/test_apply_cleanup.py`, `tests/test_wave1_client_safety.py`: cleanup assertions target
  `update_records_bulk` (the batched sObject Collections path).
- `tests/test_cross_org_object_and_eligibility.py`: the custom-consolidation test configures the
  matching field set that D-2 now requires.
