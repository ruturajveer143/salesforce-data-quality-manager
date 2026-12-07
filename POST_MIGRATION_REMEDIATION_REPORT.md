# POST-MIGRATION DEFECT REMEDIATION REPORT — SALESFORCE DATA QUALITY MANAGER

**Report Date:** 2026-12-03  
**Architecture:** Python-Only Production Backend (Python 3.11.9 / FastAPI / Uvicorn / RapidFuzz / Jellyfish / phonenumbers / SQLite WAL / PyInstaller)  
**Target Org:** Salesforce Developer Edition OrgA (`00Dak000018GKPAEA4`, `https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com`)  
**Workspace:** `c:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager`  
**Installed Production Path:** `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\`

---

## 1. Executive Summary

Following the findings in `POST_MIGRATION_VERIFICATION_REPORT.md` and the architectural directive establishing a **Python-only final production deployment**, remediation was executed across five phases covering runtime & API correctness, enterprise bulk merge safety, candidate-blocked matching scalability, SQLite WAL persistence optimization, Windows installer/AppData cutover, and end-to-end verification.

The final packaged application (`SalesforceDataQualityManager.exe`, **`40,827,105` bytes / 38.94 MB**) and Windows Installer (`SalesforceDataQualityManager-Setup.exe`, **38 MB**) operate completely without Java or host Python dependencies. Legacy Java source remains intact in `backend/` and an archived rollback backup is preserved outside the production installation directory at `C:\Users\vrutu\.salesforce-dqm-java-backup\`, leaving **zero Java binaries or runtimes** inside `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\`.

---

## 2. Issue-by-Issue Remediation Log

### Issue 1: Windows Startup Conflict & Stale AppData Legacy Java Deployment
- **Original Defect:** `HKCU:\Software\Microsoft\Windows\CurrentVersion\Run\DigiCloudSalesforceDQM` pointed to `AppData\Local\DigiCloud\SalesforceDataQualityManager\SalesforceDataQualityManager.exe`, which still held the legacy Java jpackage executable (`474,624` bytes) and `runtime/` JRE, auto-starting Java on port `8080` at login. `dist/SalesforceDataQualityManager/` also retained stale `app/` and `runtime/` Java folders.
- **Root Cause:** Phase I PyInstaller packaging only placed the new Python binary in workspace `dist/` without cutting over AppData, removing stale Java payload directories, or making `Setup.cs` / `salesforce-dqm-ctl.cmd` Java-free and conflict-aware.
- **Files Modified / Added:**
  - `installer/Setup.cs` (updated wording to standalone Python backend; added `BackupLegacyJavaIfPresent` to archive old `runtime/` and `app/` cleanly into `_java_rollback`)
  - `installer/salesforce-dqm-ctl.cmd` (added legacy-service warning check on port `8080`; fixed `:otp` parentheses crash and 30s health polling loop)
  - `installer/cutover_appdata_to_python.ps1` (new safe AppData cutover script preserving `_java_rollback`)
  - `installer/rollback_appdata_to_java.ps1` (new rollback script restoring Java if needed)
  - Cleaned stale `app/` and `runtime/` from `dist/SalesforceDataQualityManager/`
- **Fix Implemented:** Executed `installer/cutover_appdata_to_python.ps1` and rebuilt/ran `SalesforceDataQualityManager-Setup.exe /S` into `AppData\Local\DigiCloud\SalesforceDataQualityManager\`. Verified `Get-Process -Name "*java*"` returns empty while Python PIDs `28072` (bootloader) / `19552` (Uvicorn) serve `127.0.0.1:8080`.
- **Tests Executed:**
  - Isolated install/uninstall test (`SalesforceDataQualityManager-Setup.exe /S /NOSTARTUP /NORUN /D=%TEMP%\dqm_inst_test` and `uninstall.exe /S`)
  - Silent production install (`SalesforceDataQualityManager-Setup.exe /S`)
  - `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\salesforce-dqm-ctl.cmd status`
  - Controller lifecycle test (`start`, `otp`, `restart`, `stop`)
- **Actual Result:** Verified. Silent install extracted 4 Python-only files (`SalesforceDataQualityManager.exe`, `salesforce-dqm-ctl.cmd`, `SalesforceDataQualityManager.ico`, `uninstall.exe`); silent uninstall removed temp directory (`Test-Path == False`); `salesforce-dqm-ctl.cmd` fixed to preserve exit codes across `endlocal` (`status` offline returns `1`) and spawn detached hidden processes; legacy `_java_rollback/` moved out of AppData to `C:\Users\vrutu\.salesforce-dqm-java-backup\`; production AppData service runs cleanly on `127.0.0.1:8080` with `service: salesforce-data-quality-manager`, zero Java artifacts in AppData, and zero Java processes.
- **Remaining Limitation:** Archived legacy backup (`C:\Users\vrutu\.salesforce-dqm-java-backup\`) and workspace source `backend/` remain on disk outside production runtime for rollback reference.

---

### Issue 2: `POST /api/resolution/apply-cleanup` Stub & Array Payload Crash
- **Original Defect:** `app/api/proposals.py:225` returned a fabricated static `"SUCCESS"` response without patching Salesforce, hardcoded `body.get(...)` expecting a JSON object when `extension/sidepanel/sidepanel.js:4272` sends a JSON array `[...]`, and omitted `currentValue` / `proposedValue` / `ruleApplied` keys expected by the UI preview table (`sidepanel.js:4220-4223`).
- **Root Cause:** Incomplete migration of `StandaloneLocalServer.handleApplyCleanup` and `handleQualityPreviews`.
- **Files Modified:**
  - `backend-python/app/api/proposals.py` (`resolution_apply_cleanup` completely implemented)
  - `backend-python/app/quality/rules.py` (added `currentValue`, `proposedValue`, `ruleApplied`, `approved`, `cleanupEligible` alongside existing fields)
  - `backend-python/app/salesforce/record_service.py` (added `force_refresh=True` on `get_record`, mock org mutation guard on `update_record`, cache-invalidation hooks)
  - `backend-python/app/api/duplicates.py` (registered scan cache invalidation hook with `record_service`)
  - `backend-python/tests/test_apply_cleanup.py` (new unit test suite)
- **Fix Implemented:** Accepts both UI arrays and structured dicts; blocks unauthenticated or mock orgs (`403 MOCK_ORG_FORBIDDEN`); enforces proposal approval or explicit `approved: true` items (`403 APPROVAL_REQUIRED` / `400`); validates live record existence and stale-value drift (`force_refresh=True`); executes real Salesforce REST `PATCH`; persists `BULK_CLEANUP` transactions and `fieldChanges` to SQLite; returns truthful `recordsModifiedCount`, `operationId`, `staleRejectedCount`, `failedCount`, and `auditLogged`.
- **Tests Executed:**
  - `pytest tests/test_apply_cleanup.py -v` (3 tests: approval gate, mock block, live PATCH + stale rejection)
  - Live Salesforce verification (`scratch/verify_phase5_live_operations.py`): created controlled Account `001ak00004PKpGDAA1` (`Phone="4155550199"`), executed `POST /api/resolution/apply-cleanup`, verified live Salesforce record updated to `+14155550199`, verified `OP-CLEANUP-82c35660a23b` in audit store, then deleted test record (`HTTP 204`).
- **Actual Result:** Verified (3/3 unit tests passed; live Salesforce PATCH + audit verified).
- **Remaining Limitation:** Missing mandatory field placeholders (`proposedValue="POPULATE_REQUIRED"`) remain non-actionable until the user enters an explicit value in UI/payload.

---

### Issue 3: Failing Snapshot Unit Test & Post-Merge Snapshot Cache Bug
- **Original Defect:** `tests/test_recovery_and_audit.py:37` asserted `status_code == 200` on `POST /api/recovery/snapshots` while the endpoint returned `201 Created`. Additionally, `app/api/recovery.py:46` lacked an import for `salesforce_record_service`, causing HTTP 500 `NameError` after cache clears, and `app/api/system.py:17` hardcoded fallback `"00Dak000018GKPAEA4"` when unconfigured.
- **Root Cause:** Outdated unit test assertion vs verified Java contract (`StandaloneLocalServer.java:4350` sends `201`); missing import in `recovery.py`.
- **Files Modified:**
  - `backend-python/app/api/recovery.py` (added missing import)
  - `backend-python/tests/test_recovery_and_audit.py` (updated assertion to `201`)
  - `backend-python/app/api/system.py` (removed hardcoded fallback org ID when disconnected; added shutdown legacy JSON flush)
  - `backend-python/app/core/security.py` (unlinks expired `current-pairing-otp.txt` upon expiration check)
- **Tests Executed:**
  - `pytest tests/test_recovery_and_audit.py -v`
  - `node reports/verify_phase_2r1_duplicate_workspace.mjs`
- **Actual Result:** Verified (`test_snapshots_and_recovery_endpoints` passed; `verify_phase_2r1_duplicate_workspace.mjs` passed 11/11 checks).
- **Remaining Limitation:** `LocalPairingSecretManager` still expires OTP codes after 300s without a runtime OTP regeneration endpoint (requires restarting backend to issue a fresh OTP after expiration).

---

### Issue 4: Unused Dependencies (`pandas` / `numpy`) Inflating Executable Size
- **Original Defect:** `requirements.txt` and `SalesforceDataQualityManager.spec` bundled `pandas` (and transitively `numpy`), swelling the `.exe` to `60,131,114` bytes (57.35 MB) despite zero usage in `backend-python/app/`.
- **Root Cause:** Over-specified requirements and unpruned PyInstaller spec.
- **Files Modified:**
  - `backend-python/requirements.txt` (removed `pandas`)
  - `backend-python/SalesforceDataQualityManager.spec` (removed `pandas` hiddenimport; added `excludes=['pandas', 'numpy', 'matplotlib', 'scipy', 'tkinter']`)
- **Tests Executed:**
  - Rebuilt `.exe` via `pyinstaller --clean --noconfirm SalesforceDataQualityManager.spec`
  - Inspected bundle contents via `PyInstaller.utils.cliutils.archive_viewer`
- **Actual Result:** Binary size reduced by **32%** from **`60,131,114` bytes (57.35 MB)** to **`40,827,105` bytes (38.94 MB)** (`Setup.exe`: **38 MB**). Zero `pandas` binaries or Java runtimes exist inside the archive.
- **Remaining Limitation:** `collect_all('sqlalchemy')` inside `.spec` still bundles `sqlalchemy.testing` and its `pytest`/`setuptools` helpers (~5–8 MB additional weight) as a tradeoff to ensure all SQLite dialect plugins stay bundled.

---

### Issue 5: Bulk Merge Orchestrator Missing Enterprise Persistence, Approval Gate & Resilience
- **Original Defect:** `BulkMergeOrchestrator` kept jobs purely in memory (`self.jobs` dict), ignored `skip_review_required` (executing jobs immediately on creation), performed no live Salesforce preflight or post-merge `queryAll` checks, lacked retry/uncertain-outcome state reconciliation, and recorded no audit rows for failed/uncertain merges.
- **Root Cause:** Initial Phase H migration omitted relational persistence, preflight checks, and error state machines.
- **Files Modified:**
  - `backend-python/app/database/models.py` (added `BulkMergeJobModel` / `bulk_merge_jobs` and `BulkMergeItemModel` / `bulk_merge_items`)
  - `backend-python/app/database/connection.py` (added additive column/index migrations in `init_db`)
  - `backend-python/app/database/bulk_job_store.py` (new SQLite persistent store & restart recovery)
  - `backend-python/app/matching/survivorship.py` (implemented `COMPLETENESS`, `OLDEST`, `NEWEST` master strategies and `FILL_EMPTY` vs `MASTER_PRIORITY`)
  - `backend-python/app/salesforce/soap_merge.py` (added `MergeExecutionError`, `validate_merge_permissions`, `verify_records_state` via `/queryAll`, transient vs uncertain classification)
  - `backend-python/app/execution/bulk_merge_orchestrator.py` (implemented `PENDING_APPROVAL` gate, SQLite save/load, restart recovery marking in-flight items `UNCERTAIN`, live preflight, 2-retry transient backoff, pre-retry `queryAll` reconciliation on uncertain outcomes, post-merge `queryAll` verification, audit recording for all outcomes)
  - `backend-python/app/api/bulk_merge.py` (enforced `PENDING_APPROVAL` on `POST /jobs`, added `POST /jobs/{id}/approve`, blocked unapproved `/resume` with HTTP 403)
  - `backend-python/tests/test_bulk_merge_orchestrator.py` & `reports/verify_python_migration.mjs`
- **Tests Executed:**
  - `pytest tests/test_bulk_merge_orchestrator.py -v` (4/4 tests: policies, approval gate + preflight/post-merge, retry + uncertain-state reconciliation + failed audit, SQLite persistence + simulated crash restart recovery)
  - Live controlled Salesforce bulk merge (`verify_phase5_live_operations.py`): 3 synthetic Accounts merged into `001ak00004PKvJRAA1` via `JOB-BULK-3ce32708b39c`, `PENDING_APPROVAL` -> `403` unapproved resume -> explicit `/approve` -> `COMPLETED` (`verifiedMerges: 1`, `verificationStatus: "VERIFIED"`, `queryAll` confirmed `IsDeleted=True` & `MasterRecordId` on victims, cleaned up via `HTTP 204`).
- **Actual Result:** Verified across both automated unit/integration tests and controlled live Salesforce execution.
- **Remaining Limitation:** Chrome Extension UI (`extension/sidepanel/`) does not yet render dedicated controls for `/api/bulk-merge/*`; bulk jobs are triggered and approved via backend API. Sequential worker execution remains single-threaded per backend instance (no multi-worker parallel SOAP pool, by design to avoid Salesforce row locks).

---

### Issue 6: Matching Engine $O(N^2)$ Scaling Bottleneck
- **Original Defect:** `DuplicateClusteringEngine.cluster_records` iterated over all $N(N-1)/2$ pairs (~25,423 pairs/s untraced), making 10k records take ~33 min and 50k records ~13.7 hrs.
- **Root Cause:** Complete absence of candidate blocking and repeated pairwise evaluation during clique checks.
- **Files Modified:**
  - `backend-python/app/matching/blocking.py` (new configurable `CandidateBlockingEngine` & `BlockingConfig` supporting `EMAIL`, `PHONE`, `DOMAIN`, `NAME`, `COMPANY`, `COMPOSITE` strategies, deduplicated candidate pairs, and sorted sliding-window capping on mega-blocks)
  - `backend-python/app/matching/clustering.py` (rewrote clustering to evaluate deduplicated candidate pairs once into a positive adjacency map and enforce $O(1)$-lookup complete-linkage clique validation)
  - `backend-python/app/api/duplicates.py` (exposed optional `blockingStrategies` & `maxBlockSize` on `POST /api/scan`, returned `blockingStats`)
  - `backend-python/tests/test_matching_and_quality.py` (added blocking strategy, deduplication, and transitive false-positive tests)
- **Tests Executed & Benchmark Results (`scratch/benchmark_blocking.py`, synthetic Accounts with 5% duplicate rate):**

| Dataset Size | Pre-Fix Brute Force | Post-Fix Candidate Gen | Post-Fix Full Match + Cluster | Candidate Pairs | Peak Traced Memory |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **1,000 records** | `19.51 s` (`101,500` pairs) | **`0.0843 s`** | **`1.0106 s`** (`376` clusters) | `14,866` (-97.0% vs $N^2$) | `3.10 MB` |
| **10,000 records** | Aborted (`~32.8 min` untraced est.) | **`0.8964 s`** | **`7.0020 s`** (`4,187` clusters) | `132,824` (-99.7% vs $N^2$) | `29.95 MB` |
| **50,000 records** | Aborted (`~13.7 hrs` untraced est.) | **`4.6806 s`** | **`39.7861 s`** (`12,784` clusters) | `745,398` (-99.94% vs $N^2$) | `206.39 MB` |

- **Actual Result:** Verified (`6/6` tests in `test_matching_and_quality.py`; 91 live Dev OrgA Accounts produced identical 15 existing clusters evaluating only 232 pairs vs 4,095 brute-force; 50k synthetic benchmark finished in 39.79s).
- **Remaining Limitation:** Datasets significantly above 50,000 records (>100k+) would benefit from SQLite-backed inverted index persistence or multiprocessing if scanned repeatedly; mega-blocks exceeding `max_block_size` (default 50) rely on sorted normalized name proximity (`mega_block_window = 8`), so two records sharing only a pathological stop-word with completely different prefixes and missing phone/email/domain would not be paired if separated by >8 alphabetically sorted neighbors.

---

### Issue 7: Audit Persistence Quadratic $O(M^2)$ JSON Rewrite & Cross-Org Leakage
- **Original Defect:** `PersistentAuditStore.record_transaction()` called `_sync_legacy_files_from_db()` on every single transaction (dumping full JSON files), causing throughput to drop from 22.3 to 5.4 writes/s by row 600, and `get_transaction()`, `get_sync_status()`, `export_csv()` lacked `org_id` isolation. Also upserts duplicated child `field_audit_entries`.
- **Root Cause:** Synchronous full-table JSON serialization in the write hot path and un-scoped queries.
- **Files Modified:**
  - `backend-python/app/database/audit_store.py` (removed per-write JSON rewrite; replaced with SQLite WAL single source of truth, additive legacy JSON import without overwriting existing DB history, clean child entry replacement on upsert, org-scoped queries/exports, real date-based `purge_audit`, and on-demand `export_legacy_json_snapshot()` wired to shutdown & `/api/audit/export-json`)
  - `backend-python/app/api/audit.py` (passed active `org_id` to detail/sync-status/export/purge endpoints; added `/api/audit/export-json`)
- **Tests Executed (`scratch/benchmark_audit_store.py`, isolated SQLite DB with legacy JSON seed):**
  - Batch 1 (rows 1–200): `1.7534 s` (**`114.1 writes/sec`** vs `22.3` prior)
  - Batch 2 (rows 201–400): `1.3250 s` (**`150.9 writes/sec`** vs `8.3` prior)
  - Batch 3 (rows 401–600): `1.0212 s` (**`195.9 writes/sec`** vs `5.4` prior — **36x speedup**)
  - Restart & Org Isolation check: `OrgA=301` (preserved seeded legacy record + 300 writes), `OrgB=300` (strictly isolated).
- **Actual Result:** Verified.
- **Remaining Limitation:** Legacy JSON files (`merge-audit-history.json`, `operational-events.json`) are updated on explicit `GET /api/audit/export-json` and graceful `POST /api/system/shutdown`, rather than continuously on hard process kill (`SIGKILL`).

---

## 3. Final Phase 5 End-to-End Verification Matrix

| Verification Dimension | Status | Executed Evidence |
| :--- | :--- | :--- |
| **Pytest Unit & Integration Suite** | **Verified (30/30 Passed)** | `python -m pytest tests/ -v` -> `30 passed, 0 failed, 0 skipped in 10.89s` (6 bulk merge tests, 6 matching/quality tests, 4 OAuth/record tests, 3 cleanup tests, 3 proposal/merge tests, 3 recovery/audit tests, 5 security tests). |
| **Python-Only Runtime Startup, Restart, Shutdown & Zero Java** | **Verified** | AppData `SalesforceDataQualityManager.exe` running (`PID 3280`/`4872`), clean-PATH isolated launch (`PATH=C:\Windows\system32;C:\Windows`, `JAVA_HOME=""`) reached `HEALTHY` with 0 external Python/Java DLLs; `salesforce-dqm-ctl.cmd` `status`/`start`/`restart`/`otp`/`stop`/`start` all passed; `Get-Process -Name "*java*"` = `0`, Java artifacts in AppData = `0`. |
| **Java/Python Deployment Cutover** | **Verified** | AppData cutover executed; legacy `_java_rollback` moved outside AppData to `C:\Users\vrutu\.salesforce-dqm-java-backup`; `HKCU\...\Run\DigiCloudSalesforceDQM` points to Python exe; `~/.salesforce-dqm/` credentials/orgs/audit/snapshots preserved; live recovery & CTL restart verified post-cutover. |
| **Extension API & CDP UI Compatibility** | **Verified** | `verify_python_migration.mjs` (9/9 stages), `verify_phase_2q_2_connection_state.mjs` (8/8 checks), `verify_phase_2r_recovery_and_testing_mode.mjs` (12/12 assertions), `verify_phase_2r1_duplicate_workspace.mjs` (11/11 checks) all exited `0` against packaged Python binary; `extension/` untouched. |
| **Real Cleanup, Bulk Merge & Recovery Lifecycle** | **Verified** | Packaged `.exe` passed full 10-step live lifecycle (`verify_gate5_full_lifecycle.py`): `OP-CLEANUP-6398bfb9f389`, bulk job `JOB-BULK-81384f2818bf` (`COMPLETED`, `queryAll`-verified), audit (`19` tx, `2867`B CSV), snapshot `SNAP-ACCOUNT-1796281577` live restore, and real OS process restart job recovery (`JOB-BULK-ae2627a3ea99` across `PID 26256` -> `PID 26520`). |
| **Large Dataset Matching Benchmarks (1k / 10k / 50k)** | **Verified** | Strict-timeout benchmarks (`benchmark_blocking_single.py`): `0.68s` / `3.22 MB` (1k, 15s cap), `7.01s` / `30.05 MB` (10k, 45s cap), `37.37s` / `485.53 MB` RSS (50k, 120s cap, `99.9404%` pair reduction). |
| **Audit Persistence & Org Isolation** | **Verified** | `benchmark_audit_store.py`: `1,000` writes in `10.93s` (`91.5 writes/sec`), paginated read `28.62 ms`, `100` point lookups `119.70 ms` (`835.5/sec`), `501`-event read `6.99 ms`, CSV export `11.09 ms`, per-org isolation Alpha=`501` / Beta=`500`. |
| **Installer & Uninstaller** | **Verified** | `SalesforceDataQualityManager-Setup.exe` (38 MB, Java-free) silently installed & uninstalled cleanly in temp dir (`uninstall.exe /S` removed dir) and silently installed cleanly into AppData (`/S /NORUN` exit `0`). |
