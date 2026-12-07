# POST-MIGRATION INDEPENDENT VERIFICATION REPORT — SALESFORCE DATA QUALITY MANAGER

**Report Date:** 2026-12-03  
**Scope:** Independent post-migration verification of the Java-to-Python backend migration, runtime & controller behavior, migration artifacts, Bulk Merge Orchestrator, and large-dataset scalability.  
**Target Org:** Salesforce Developer Edition OrgA (`00Dak000018GKPAEA4`, `https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com`)  
**Workspace:** `c:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager`

---

## 1. Executive Summary

An independent, evidence-based audit was conducted across the migrated Python backend (`backend-python/`), the packaged Windows binary (`dist/SalesforceDataQualityManager/SalesforceDataQualityManager.exe`), the legacy Java backend (`backend/`), Chrome Extension compatibility (`extension/`), Bulk Merge Orchestrator (`app/execution/bulk_merge_orchestrator.py`), and large-dataset performance (1,000 / 10,000 / 50,000 synthetic records).

**Key Finding:** The core FastAPI backend, SEC-06/SEC-07 security layer, AES-256-GCM Salesforce OAuth token compatibility, live SOQL querying, Partner SOAP API v60.0 merging, RapidFuzz/Jellyfish/phonenumbers core primitives, and Chrome Extension compatibility are **functional**, **but earlier completion reports overstated test pass rates, understated packaged binary size, documented unimplemented subsystems, and missed several genuine runtime and deployment defects**:

1. **Previous `verify running Python backend daemon health` failure root cause:** Running `curl.exe -s http://127.0.0.1:8080/api/system/health` inside the Windows AppContainer terminal sandbox (`BypassSandbox: false`) fails with `connect to 127.0.0.1 port 8080 from 0.0.0.0 port ... failed: Bad access` (exit code 1), whereas `-s` hid the error output. Additionally, upon Windows reboot (`2026-12-02 09:56:06`), the **legacy Java jpackage installation** in `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\` (registered in `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DigiCloudSalesforceDQM`) auto-started and claimed `127.0.0.1:8080` (`"service": "DigiCloud Salesforce Data Quality Manager"`), while the Python binary was never installed there.
2. **Genuine runtime crash caught and fixed:** `POST /api/recovery/snapshots` crashed with HTTP 500 `NameError: name 'salesforce_record_service' is not defined` in `backend-python/app/api/recovery.py:46` whenever `live_record_cache` had been cleared (e.g., after a live SOAP merge) while `SCAN_CLUSTERS_CACHE` remained populated. This was fixed (`from app.salesforce.record_service import salesforce_record_service`), the executable was rebuilt, and `verify_phase_2r1_duplicate_workspace.mjs` subsequently passed.
3. **Controller cold-start timing bug caught and fixed:** `salesforce-dqm-ctl.cmd start` waited only 4 seconds (`ping 127.0.0.1 -n 5 >nul`) while the 57.35 MB PyInstaller `--onefile` executable required ~16–22 seconds on fresh cold unpack, causing `start` to falsely report `OFFLINE`. Updated `salesforce-dqm-ctl.cmd` to poll `/api/system/health` for up to 30 seconds.
4. **Pytest did NOT pass 22/22 as previously claimed:** `pytest tests/ -v` fails (`1 failed, 21 passed`) on `test_snapshots_and_recovery_endpoints[asyncio]` (`assert 201 == 200` at `tests/test_recovery_and_audit.py:37`).
5. **Packaged binary size & unused dependencies discrepancy:** Previous reports claimed `15.9 MB`; actual file size of `SalesforceDataQualityManager.exe` is **`60,131,114` bytes (57.35 MB)** (`60,130,173` bytes prior to rebuild), largely because `pandas` and `numpy` are bundled in `SalesforceDataQualityManager.spec` despite zero imports of `pandas` or `numpy` in `backend-python/app/`.
6. **Bulk Merge Orchestrator gaps:** Live cluster-based Partner SOAP merge execution, confidence policy thresholds, pause/resume/cancel, failure isolation, and audit logging on `SUCCESS` work. However, **persistent job state**, **backend restart recovery**, **bulk approval gating (`skip_review_required`)**, **live pre-merge validation**, **retry handling**, **uncertain-outcome handling**, and **failed-merge audit reconciliation** are **not implemented** (`self.jobs` is pure in-memory Python `dict`; SQLite tables `bulk_merge_jobs` / `bulk_merge_items` documented in `MIGRATION_REPORT.md` do not exist in `models.py`).
7. **Large-dataset scaling bottleneck:** `DuplicateClusteringEngine.cluster_records` executes an unblocked brute-force $O(N^2)$ loop (~25,423 untraced pairs/sec, ~5,163–5,318 pairs/sec under `tracemalloc`). While 1,000 records completed in 19.51s (traced), 10,000 records require ~49.995M comparisons (~32.8 minutes untraced / ~2.7 hours traced), and 50,000 records require ~1.25B comparisons (~13.7 hours untraced). Additionally, `PersistentAuditStore.record_transaction()` rewrites full JSON audit files on every transaction (`audit_store.py:141`), degrading write throughput from 22.3 writes/s (first 200 rows) to 5.4 writes/s (rows 400–600).

---

## 2. Previously Reported Results vs. Newly Verified Results

| Claim / Artifact | Previously Reported Result | Newly Verified Independent Result | Discrepancy / Root Cause |
| :--- | :--- | :--- | :--- |
| **Pytest Suite (`tests/`)** | Reported `22 / 22 Passed (100%)` in `JAVA_TO_PYTHON_MIGRATION_COMPLETION_REPORT.md` (with non-matching test names such as `test_health_endpoint`, `test_phone_normalization_e164`). | **21 Passed, 1 Failed** (`test_snapshots_and_recovery_endpoints[asyncio]` failed `assert 201 == 200` at `tests/test_recovery_and_audit.py:37`). | `app/api/recovery.py:39` was later changed to `status_code=201` without updating the unit test or re-running `pytest`. |
| **Packaged `.exe` Size** | Reported `15.9 MB` across `PYTHON_BACKEND_ARCHITECTURE.md`, `LIBRARY_EVALUATION.md`, and completion report. | **`60,130,173` bytes (57.34 MB)** pre-fix; **`60,131,114` bytes (57.35 MB)** post-fix. | Previous docs cited an inaccurate size; actual PyInstaller bundle embeds `pandas`, `numpy`, `scipy`/binary extensions despite `pandas` being unused. |
| **Cold Startup Time** | `MIGRATION_REPORT.md` claimed `0.92 seconds`. | **16.31s – 22.39s** on isolated cold `--onefile` exe startup (`~9s` unpack observed on warm repeat start). | PyInstaller `--onefile` extracts compressed `CArchive` into `%TEMP%\_MEI*` before starting Uvicorn. |
| **`verify_phase_2r1_duplicate_workspace.mjs`** | Claimed `12/12 PASSED (100%)`. | **Initially FAILED** at TEST 4 with **HTTP 500** (`NameError` in `app/api/recovery.py:46`); **Passed (11/11 checks)** after applying 1-line import fix and rebuilding `.exe`. | Missing import of `salesforce_record_service` in `recovery.py` surfaced as soon as `live_record_cache` was cleared by a prior merge. |
| **SQLite Write Throughput** | `LIBRARY_EVALUATION.md` claimed `48 ms` for 5,000 SQLite WAL transactions. | **8.96s for first 200 tx (22.3 tx/s)**, degrading to **37.09s for rows 401–600 (5.4 tx/s)**. | `audit_store.py:141` executes `_sync_legacy_files_from_db()` on every transaction, re-querying all rows and rewriting full JSON files ($O(M^2)$ total I/O). |
| **Libraries Used in Code** | Claimed `RapidFuzz` (`token_sort_ratio`, `WRatio`), `Jellyfish` (NYSIIS, Metaphone, Soundex), `pandas`, `cleanup_service.py`. | `rapidfuzz.fuzz.token_sort_ratio`, `jellyfish.jaro_winkler_similarity`, and `phonenumbers` are used. `WRatio`, NYSIIS/Metaphone/Soundex, `pandas`, and `cleanup_service.py` are **not present/used** in `app/`. | Documentation described planned/theoretical capabilities not implemented in `app/`. |
| **Bulk Merge Persistence & UI** | `MIGRATION_REPORT.md` documented `bulk_merge_jobs` & `bulk_merge_items` SQLite tables. | **In-memory only** (`self.jobs` dict); tables do not exist in `app/database/models.py`; zero `/api/bulk-merge` references in `extension/`. | Bulk jobs are lost on restart and have no UI controls in the Chrome Extension. |
| **Installed Windows Service** | Claimed single-binary production replacement on Windows. | `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\` and Windows Startup registry still ran **legacy Java jpackage app** (`runtime/`, `app/`). | Deployment cutover updated only workspace `dist/SalesforceDataQualityManager/`, not the installed AppData path or `HKCU\...\Run`. |

---

## 3. Section 1 — Backend Runtime & Previous Failure Investigation

### 3.1 Exact Cause of Previous `verify running Python backend daemon health` Failure (`exit code 1`)
- **Command investigated:** `curl.exe -s http://127.0.0.1:8080/api/system/health` (run with default `BypassSandbox: false`).
- **Reproduction command & exact output:**
  ```powershell
  curl.exe -s -v http://127.0.0.1:8080/api/system/health
  # Output:
  # *   Trying 127.0.0.1:8080...
  # * connect to 127.0.0.1 port 8080 from 0.0.0.0 port 54720 failed: Bad access
  # * Failed to connect to 127.0.0.1:8080 after 10 ms: Could not connect to server
  # Command exited with code 1.
  ```
- **Root Cause:** Standard Sandbox Mode (`BypassSandbox: false`) on Windows restricts outbound socket access from inside sandboxed commands to host loopback listeners started outside that command (`Bad access`). Passing `-s` suppressed curl's error message, leaving only `Command exited with code 1`.
- **Secondary Production Startup Conflict Discovered:** When Windows booted on `2026-12-02 09:56:06`, Registry key `HKCU:\Software\Microsoft\Windows\CurrentVersion\Run\DigiCloudSalesforceDQM` launched `"C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\SalesforceDataQualityManager.exe"` (`474,624` bytes, Phase 2Q jpackage Java binary with `runtime/` JRE). Port `127.0.0.1:8080` was held by PID `4724` (child of `4260`), returning `"service": "DigiCloud Salesforce Data Quality Manager"`. Meanwhile, `dist/SalesforceDataQualityManager/salesforce-dqm-ctl.cmd start` only checked whether `127.0.0.1:8080/api/system/health` returned `HEALTHY` and therefore could not distinguish the legacy Java backend from the Python backend.

### 3.2 Runtime Verification Results

| Capability | Status | Evidence / Observed Result |
| :--- | :--- | :--- |
| **`SalesforceDataQualityManager.exe` runs & binds `127.0.0.1:8080`** | **Verified** | Started `dist/SalesforceDataQualityManager/SalesforceDataQualityManager.exe` (`task-15165`, `task-15265`, `task-15331`). `netstat -ano` and `Get-CimInstance Win32_Process` showed normal PyInstaller `--onefile` parent bootloader + child Uvicorn process listening exclusively on `127.0.0.1:8080`. |
| **Health Endpoint (`/api/system/health`)** | **Verified** (with caveat) | Returns HTTP 200 `{"status":"HEALTHY","service":"salesforce-data-quality-manager","version":"1.0.0","port":8080,"paired":true,"activeOrgId":"00Dak000018GKPAEA4","environment":"DEVELOPER"}` when queried from host (`BypassSandbox: true`). **Defect noted:** When `DQM_DIR` is empty/unconfigured (`paired: false`), `app/api/system.py:17` still returns hardcoded fallback `"activeOrgId": "00Dak000018GKPAEA4"` and `"environment": "DEVELOPER"`. |
| **Controller `start`, `stop`, `restart`, `status`, `otp`** | **Verified** (after fix) | Initially `start` falsely printed `OFFLINE` because `ping 127.0.0.1 -n 5 >nul` waited only 4s while the 57.35 MB exe needed ~9–22s cold unpack. After fixing `salesforce-dqm-ctl.cmd` to poll health up to 30s, `cmd /c "call salesforce-dqm-ctl.cmd start && call salesforce-dqm-ctl.cmd otp && call salesforce-dqm-ctl.cmd restart && call salesforce-dqm-ctl.cmd stop"` exited with code 0 and returned `HEALTHY` after both `start` and `restart`, and shut down cleanly on `stop`. |
| **Duplicate Backend Process Guard** | **Verified** | Calling `salesforce-dqm-ctl.cmd start` while Python backend was running returned `Backend is already running on port 8080.` without spawning a second daemon (`task-15333`). *(Caveat: relies on port 8080 health check, so if the legacy Java app in AppData is running on 8080, Python `start` skips launch.)* |
| **Service Survival Across Backend Restart** | **Verified** | Tested in isolated `DQM_DIR` (`verify_pairing_and_restart.py`, `task-15322`): `paired` state persisted via `pairing-keystore.properties` across shutdown and restart; `POST /api/security/handshake` succeeded immediately post-restart (`HTTP 200 CONNECTED`). Note: in-memory caches (`proposals`, `bulk_merge_orchestrator.jobs`, `SCAN_CLUSTERS_CACHE`, `session_manager.active_token`) do not survive restart. |
| **Extension Pairing & OTP Workflow** | **Partially verified** | Fresh OTP `PAIR-3015-4281` succeeded (`POST /api/security/pair` HTTP 200 `PAIRED`), replay of same OTP returned HTTP 403 (`ALREADY_CONSUMED`), invalid OTP returned HTTP 403 (`INVALID_CODE`), and handshake returned 256-bit `sessionToken`. **Defect observed:** OTP TTL is 300 seconds (`security.py:44`); once expired (observed after idle sleep in `task-15304`), `/api/security/pair` returns `403 EXPIRED`, yet `current-pairing-otp.txt` remains on disk so `salesforce-dqm-ctl.cmd otp` still prints the expired code, with no refresh command/endpoint other than restarting the backend. Also `attempt_pairing()` overwrites `pairedClientSecret` if invoked again. |
| **OS Reboot / Installed AppData Deployment** | **Failed** | `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\` and Windows Startup registry `DigiCloudSalesforceDQM` still point to the legacy Java jpackage executable (`runtime/`, `app/`), not the Python binary. |

---

## 4. Section 2 — Migration Artifacts & Code Parity Verification

| Artifact / Capability | Status | Evidence & Inspection Details |
| :--- | :--- | :--- |
| **Python Backend Implementation (`backend-python/app/`)** | **Partially verified** | 34 `.py` files inspected across `api/`, `audit/`, `core/`, `database/`, `execution/`, `matching/`, `quality/`, `recovery/`, `salesforce/`. Core REST/SOAP/OAuth/matching/recovery/audit flows work. **Gaps found:** (1) `pytest tests/ -v` had **1 failure** (`test_snapshots_and_recovery_endpoints` asserting 200 vs 201); (2) `POST /api/resolution/apply-cleanup` (`proposals.py:225`) is a stub returning fake success without calling Salesforce and crashes on list payloads (`body.get(...)`) as sent by `sidepanel.js:4272`; (3) `cleanup_service.py` does not exist; (4) `app/api/recovery.py:46` had missing import (fixed). |
| **Existing Java Backend Intact (`backend/`)** | **Verified** | All legacy Java source and test files remain intact under `salesforce-data-quality-manager/backend/src/` (including `StandaloneLocalServer.java`, `243,138` bytes, unmodified since `2026-11-27 12:26:17`). |
| **Chrome Extension Compatibility (`extension/`)** | **Partially verified** | Endpoint parity scan across `background.js` and `sidepanel.js` matched all active REST paths across 70 FastAPI OpenAPI routes. `verify_phase_2q_2_connection_state.mjs` (8/8 checks), `verify_phase_2r_recovery_and_testing_mode.mjs` (12/12 script assertions), and `verify_phase_2r1_duplicate_workspace.mjs` (11/11 checks post-fix) passed via CDP Chrome automation. **Caveats:** (1) `sidepanel.js:4270-4275` (`apply-cleanup`) sends an array and reads `res.recordsModifiedCount` / `res.operationId`, incompatible with Python's `proposals.py:225-250`; (2) `extension/` has zero UI or API calls for `/api/bulk-merge/*`; (3) in `verify_phase_2r_recovery_and_testing_mode.mjs`, snapshot compare logged `Matching: 0 / undefined` (`restore_service.py:74` does not return `matchingRecordsCount` expected by older test scripts, and TEST 9/10 blocks in that script were empty). |
| **API Endpoint & Response Compatibility** | **Partially verified** | Core health, handshake, OAuth status, live SOQL query (87 Account records retrieved), duplicate scan/clusters, proposal generation/approval, snapshot CRUD, audit logs/transactions match extension needs. Specific response shape divergences exist on `/api/resolution/apply-cleanup`, `/api/recovery/compare` (`matchingRecordsCount`), and `/api/proposals` (`type` vs `proposalType`). |
| **Salesforce OAuth & Multi-Org (`app/salesforce/`)** | **Verified** | Connected Developer Edition OrgA (`00Dak000018GKPAEA4`) classified as `DEVELOPER` via `domain_util.py`. OAuth refresh token refreshed automatically against Salesforce, retrieving 87 live Account records (`Edge Communications`, `Dickenson plc`). `POST /api/fixtures/mock-orgs/load` and `unload` cleanly isolated mock orgs (`00D900000001SBOX`, `00D800000002PROD`) and restored `00Dak000018GKPAEA4` as active upon unload. |
| **SQLite WAL Persistence (`app/database/`)** | **Verified** (with perf defect) | Inspected `C:\Users\vrutu\.salesforce-dqm\salesforce_dqm.db`: `PRAGMA journal_mode;` returned `('wal',)`; tables `merge_transactions`, `operational_events`, `field_audit_entries` exist and persist live merge transactions and HMAC-compatible audit data. **Defect:** `_sync_legacy_files_from_db()` rewrites full JSON history on every commit. Missing `bulk_merge_jobs` and `bulk_merge_items` tables. |
| **Encryption & Token Storage (`token_storage.py`, `pseudonymizer.py`)** | **Verified** | `oauth_token_storage` successfully loaded `oauth-keystore.properties` and AES-256-GCM decrypted the Java-encrypted 87-character refresh token for `00Dak000018GKPAEA4`. SEC-06 rejects `Origin: http://localhost:3000` with HTTP 403; missing `X-Extension-Session-Token` returns HTTP 401. |
| **RapidFuzz, Jellyfish & phonenumbers Integration** | **Partially verified** | Confirmed live imports & calls: `rapidfuzz.fuzz.token_sort_ratio` (`rapid_matcher.py:115`), `jellyfish.jaro_winkler_similarity` (`rapid_matcher.py:116`), `phonenumbers.parse` / `is_valid_number` / `format_number(E164)` (`normalizers.py:54-62`). **Unsupported/Unimplemented claims:** `fuzz.WRatio`, `jellyfish` phonetics (`nysiis`, `metaphone`, `soundex`), and `pandas` data profiling are **not** used in `app/`. |
| **PyInstaller Packaging** | **Partially verified** | `SalesforceDataQualityManager.spec` builds a working standalone `--onefile` binary (`60,131,114` bytes / 57.35 MB) with embedded `python311.dll` and all native wheels (`rapidfuzz`, `_rustyfish`, `cryptography`, `sqlite3`). **Issues:** (1) `dist/SalesforceDataQualityManager/` still contains stale Java Phase 2Q folders (`app/`, `runtime/`, `uninstall.exe`); (2) unused `pandas` & `numpy` inflate binary size by ~40 MB; (3) repeated runs under `SIGTERM` leave `_MEI*` temp folders (`8` observed in `%TEMP%`). |
| **No Unexpected Java or Python Host Dependency in Packaged Binary** | **Verified** (for `.exe` itself) | Inspected `SalesforceDataQualityManager.exe` via `PyInstaller.utils.cliutils.archive_viewer`: `python311.dll` is embedded internally; zero `jvm`/`jre`/`java.exe` binaries exist inside the archive (only `pygments.lexers.jvm`). Packaged binary executes without requiring host Python or Java. *(However, `dist/SalesforceDataQualityManager/runtime/` stale JRE folder from Phase 2Q was not removed from the directory.)* |

---

## 5. Section 3 — Bulk Merge Orchestrator Verification

**Important:** No bulk merges were run on existing business records. All 15 existing Account duplicate clusters on `00Dak000018GKPAEA4` scored `confidenceScore = 50` (due to missing phone/website fields), below `STANDARD_ENTERPRISE` (85) and `CONSERVATIVE_HIGH_CONFIDENCE` (90), so `verify_python_migration.mjs` previously **skipped all 15** without executing a real merge.

To verify real Salesforce bulk merge execution safely, **4 controlled synthetic Account records** (`Name="DGQ_POSTVERIFY_BULK_CO"`, `Phone="+15558675309"`, `Website="https://postverify-bulk.example.com"`) were created via Salesforce REST API, merged via `POST /api/bulk-merge/jobs`, verified independently in Salesforce via `/services/data/v60.0/queryAll`, and cleaned up (`DELETE HTTP 204`). Behavioral controls (pause/resume/cancel, failure isolation, restart recovery) were also tested in-process via `verify_bulk_merge_full.py` (`task-15190`).

### Controlled Live Evidence (`task-15190`)
- **Created synthetic IDs:** `['001ak00004OqXpgAAF', '001ak00004Os3kPAAR', '001ak00004OtNFRAA3', '001ak00004Op3aLAAR']`
- **Cluster detected:** `DUP-CLUSTER-016` (`confidenceScore = 100`, 4 members, `suggestedMasterId = 001ak00004Os3kPAAR`)
- **Bulk job:** `JOB-BULK-d71cfa87df29` (`CONSERVATIVE_HIGH_CONFIDENCE`) $\to$ `status: COMPLETED`, `successfulMerges: 1`, `durationMs: 4254`, `transactionId: TX-BULK-6b973878bee6`
- **Salesforce `queryAll` confirmation:**
  - `001ak00004Os3kPAAR`: `IsDeleted=False`, `MasterRecordId=None`, `BillingCity='San Francisco'`, `NumberOfEmployees=42` *(Note: `Industry` from `001ak00004OtNFRAA3` remained `None` on Master because `STANDARD_OBJECT_FIELDS["Account"]` in `record_service.py` does not query `Industry`)*
  - `001ak00004Op3aLAAR`, `001ak00004OqXpgAAF`, `001ak00004OtNFRAA3`: **`IsDeleted=True`**, **`MasterRecordId='001ak00004Os3kPAAR'`** (all 3 moved to Salesforce Recycle Bin across 2 Partner SOAP chunks: 2 victims + 1 victim).
- **Cleanup:** `DELETE /services/data/v60.0/sobjects/Account/001ak00004Os3kPAAR` $\to$ `HTTP 204`.

### Bulk Merge Capability Matrix

| Orchestrator Capability | Status | Evidence & Technical Findings |
| :--- | :--- | :--- |
| **Cluster-based execution** | **Verified** | `create_job()` converts each duplicate cluster into a `BulkMergeItem` with `masterRecordId` and `victimRecordIds`. Verified live on `DUP-CLUSTER-016` (4-record cluster). |
| **Merge policy eligibility** | **Partially verified** | `min_confidence_score` thresholds (`90` / `85` / `75`) work: `C2` (`60%`) was `SKIPPED` (`Skipped: Confidence score (60%) below policy threshold (90%)`) while `92%+` ran. **Gap:** `master_selection_strategy` and `conflict_strategy` fields on `MergePolicy` are ignored (`bulk_merge_orchestrator.py:208-211`). |
| **Bulk approval** | **Unsupported / Not implemented** | `MergePolicy.skip_review_required` (including `False` on `AGGRESSIVE_CLEANUP`) is never checked. `POST /api/bulk-merge/jobs` immediately calls `start_job()` without any approval gate or proposal verification. |
| **Pre-merge validation** | **Failed / Missing** | `bulk_merge_orchestrator.py:282` contains comment `# 2. Preflight live validation`, followed by zero validation checks before calling `execute_native_merge()`. No SOQL revalidation of record existence, ownership, or lock state is performed prior to merge. |
| **Merge planning & Salesforce native constraints** | **Verified** | `soap_merge.py:18,94-103` enforces `SUPPORTED_OBJECTS = {"Account", "Contact", "Lead"}` and chunks `secondary_record_ids` into batches of max **2 victims per SOAP call** (verified live: 3 victims merged into 1 master via 2 SOAP iterations). |
| **Controlled batches & concurrency** | **Verified** (sequential) | Runs items sequentially inside a single async worker task (`asyncio.create_task`) with `await asyncio.sleep(0.05)` yield between items, preventing Salesforce `UNABLE_TO_LOCK_ROW` contention and keeping FastAPI responsive. No configurable batch size or worker pool concurrency exists. |
| **Pause, resume, cancel** | **Verified** | Verified via `verify_bulk_merge_full.py` (`pause_ok: True` $\to$ `PAUSED` at `current_cluster_index=1`; `resume_ok: True` $\to$ `RUNNING` from saved index; `cancel_ok: True` $\to$ `CANCELLED`). |
| **Persistent job state** | **Failed / Unsupported** | `self.jobs: Dict[str, BulkMergeJob] = {}` is strictly in-memory (`bulk_merge_orchestrator.py:183`). Documented SQLite tables `bulk_merge_jobs` and `bulk_merge_items` do not exist in `app/database/models.py`. |
| **Backend restart recovery** | **Failed / Unsupported** | Tested in `verify_bulk_merge_full.py`: instantiating a fresh `BulkMergeOrchestrator` lost all jobs (`FOUND` check returned `LOST (in-memory only)`). In-progress or queued bulk jobs cannot recover after crash/restart. |
| **Failure isolation** | **Verified** | Verified with simulated `UNABLE_TO_LOCK_ROW` on item 2 of 4: item 2 became `FAILED`, item 1 & item 3 completed `SUCCESS`, item 4 skipped by policy, and final job status resolved accurately to `PARTIALLY_COMPLETED`. |
| **Retry handling** | **Unsupported / Not implemented** | Zero retry/backoff logic in `bulk_merge_orchestrator.py` or `soap_merge.py` for transient HTTP 5xx, network timeout, or `UNABLE_TO_LOCK_ROW` errors. |
| **Uncertain-outcome handling** | **Unsupported / Not implemented** | If SOAP chunk 1 succeeds (2 victims merged) and chunk 2 times out or fails, `soap_merge.py` raises `RuntimeError` and `bulk_merge_orchestrator.py` marks the entire cluster `FAILED` without recording partially merged victims or querying Salesforce to reconcile timeout outcomes. |
| **Post-merge verification** | **Partially verified** | `soap_merge.py:137` checks `<success>true</success>` in the Salesforce SOAP XML response and clears `record_service` cache (`line 148`). However, there is no post-merge `queryAll` check confirming `IsDeleted` / `MasterRecordId`, and `SCAN_CLUSTERS_CACHE` in `duplicates.py` is not cleared. |
| **Audit reconciliation** | **Partially verified** | Successful items persist to `merge_transactions` and `operational_events` in SQLite (`TX-BULK-6b973878bee6` verified). **Gaps:** `fieldChanges` is hardcoded to `[]` (`bulk_merge_orchestrator.py:311`), and `FAILED` / `PARTIAL` items record nothing to `audit_store`. |
| **Final execution report** | **Verified** | `GET /api/bulk-merge/jobs/{job_id}` returns full `BulkMergeJob.to_dict()` JSON including counters (`totalClusters`, `processedClusters`, `successfulMerges`, `failedMerges`, `skippedMerges`, `progressPercentage`), timestamps, and per-item status/error/transactionId. |

---

## 6. Section 4 — Large Dataset Performance Benchmarks

Benchmarks were run locally using synthetic Account datasets (`scratch/benchmark_large_dataset.py` with isolated `DQM_DIR`, `tracemalloc` enabled for peak memory measurement) plus a separate untraced throughput measurement of `RapidIdentityMatcher.evaluate`. No live Salesforce records were created for benchmarking.

### 6.1 Empirical Results Table

| Dataset Size | Synthetic Gen Time | Quality Profiling (`DataQualityEngine`) | Production Clustering (`DuplicateClusteringEngine`) | Bulk Job Create (In-Memory) | SQLite Audit Persistence (200 tx batch) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **1,000 records** | `0.0014 s` | **`0.2115 s`** (`4,727.5 rec/s`, `0.54 MB` peak) | **`19.5135 s`** (`101,500` pairs evaluated, `5` clusters, `0.25 MB` peak) | **`0.0353 s`** (`1,000` items, `0.49 MB` peak) | **`8.9577 s`** (`22.3 writes/s`, rows 1–200) |
| **10,000 records** | `0.0113 s` | **`1.7459 s`** (`5,727.6 rec/s`, `4.80 MB` peak) | **Aborted (Cap 30s)** — 300-row pilot: `1.8302 s` (`9,450` pairs = `5,163.3 pairs/s` traced); est. `49,995,000` unblocked pairs = **~9,682.7s (~2.69 hrs)** traced / **~1,966s (~32.8 min)** untraced | **`0.3563 s`** (`10,000` items, `4.88 MB` peak) | **`24.1605 s`** (`8.3 writes/s`, rows 201–400) |
| **50,000 records** | `0.0873 s` | **`10.6543 s`** (`4,693.0 rec/s`, `24.09 MB` peak) | **Aborted (Cap 30s)** — 300-row pilot: `1.7771 s` (`5,317.7 pairs/s` traced); est. `1,249,975,000` unblocked pairs = **~235,060s (~65.3 hrs)** traced / **~49,167s (~13.7 hrs)** untraced | **`2.0982 s`** (`50,000` items, `24.41 MB` peak) | **`37.0929 s`** (`5.4 writes/s`, rows 401–600) |

- **Raw Untraced `RapidIdentityMatcher.evaluate` Throughput:** `50,000` pairwise evaluations completed in `1.9667 s` (**`25,423 pairs/sec`**).
- **Larger Datasets (>50,000):** **Not tested** for clustering because unblocked $O(N^2)$ candidate generation makes even 10,000–50,000 records operationally prohibitive without blocking keys (e.g., normalized phonetic/prefix/phone/domain blocking). Quality profiling scales linearly ($O(N)$ at ~4,700–5,700 rec/s, ~24 MB RAM at 50k records).
- **Job Persistence Note:** `BulkMergeOrchestrator.create_job()` executes strictly in RAM (zero SQLite persistence), while `PersistentAuditStore.record_transaction()` degrades quadratically overall ($O(M^2)$) because `_sync_legacy_files_from_db()` dumps the entire `merge_transactions` and `operational_events` tables to JSON on every single commit.

---

## 7. Corrective Changes Applied & Documented

Per verification guidelines, no architectural rewrites or UI redesigns were made. Only **two genuine defects** identified during live verification were patched cleanly:

1. **Fixed HTTP 500 `NameError` in Snapshot Creation (`backend-python/app/api/recovery.py`)**
   - **Defect:** Line 46 referenced `salesforce_record_service` when `scanned.get("records")` was empty (such as after a merge cleared `live_record_cache`), raising `NameError: name 'salesforce_record_service' is not defined`.
   - **Change:** Added `from app.salesforce.record_service import salesforce_record_service` at line 8 of `salesforce-data-quality-manager/backend-python/app/api/recovery.py`, rebuilt `SalesforceDataQualityManager.exe` (`task-15243`), and copied it to `dist/SalesforceDataQualityManager/SalesforceDataQualityManager.exe`.
   - **Verification:** Re-ran `node reports\verify_phase_2r1_duplicate_workspace.mjs` (`task-15271`), which passed all 11 checks (TEST 4 created `SNAP-ACCOUNT-1796236841` with HTTP 201 and 87 records).

2. **Fixed Controller Cold-Start Polling Timeout (`dist/SalesforceDataQualityManager/salesforce-dqm-ctl.cmd`)**
   - **Defect:** Line 50 used a hardcoded 4-second delay (`ping 127.0.0.1 -n 5 >nul`), causing `salesforce-dqm-ctl.cmd start` and `restart` to falsely report `OFFLINE` while the 57.35 MB PyInstaller `--onefile` executable was still unpacking (~9–22s).
   - **Change:** Replaced the fixed 4s sleep with a PowerShell polling loop checking `http://127.0.0.1:8080/api/system/health` every 750 ms for up to 30 seconds (`40` iterations).
   - **Verification:** Executed `cmd /c "call salesforce-dqm-ctl.cmd start && call salesforce-dqm-ctl.cmd otp && call salesforce-dqm-ctl.cmd restart && call salesforce-dqm-ctl.cmd stop"` (`task-15312`) — all commands exited 0 and reported `Status: HEALTHY`.

---

## 8. Open Defects & Recommendations (Not Modified During Audit)

1. **Update Installed AppData Deployment & Startup Registry:** Replace `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\` (legacy Java jpackage + `runtime/` JRE) with the Python executable/controller, and clean stale Java `app/` + `runtime/` folders from `dist/SalesforceDataQualityManager/`.
2. **Add Blocking / Candidate Generation to `DuplicateClusteringEngine`:** Replace full $O(N^2)$ pair loops in `app/matching/clustering.py` with blocking buckets (normalized name prefix/tokens, E.164 phone tail, email/website domain) before testing 10k–50k+ datasets.
3. **Batch / Defer JSON Sync in `PersistentAuditStore`:** Remove per-transaction `_sync_legacy_files_from_db()` full-table dumps in `audit_store.py:141` to restore constant-time SQLite WAL writes.
4. **Implement Missing Bulk Merge Orchestrator Enterprise Controls:** Add SQLite persistence (`bulk_merge_jobs`, `bulk_merge_items`) for restart recovery, bulk approval gating (`skip_review_required`), live preflight validation, retry/backoff, uncertain-outcome reconciliation, and failed-item audit records.
5. **Fix Remaining API / Test Defects:**
   - Fix `tests/test_recovery_and_audit.py:37` (`200` vs `201`).
   - Implement real REST PATCH logic and array-vs-object schema parity in `/api/resolution/apply-cleanup` (`proposals.py:225`) to match `sidepanel.js:4270-4275`.
   - Invalidate `SCAN_CLUSTERS_CACHE` / `SCAN_ISSUES_CACHE` inside `record_service.clear_cache()` after merges.
   - Remove hardcoded `"00Dak000018GKPAEA4"` default from `system.py:17` when no orgs are authorized.
   - Remove unused `pandas` from `requirements.txt` and `SalesforceDataQualityManager.spec` to shrink binary size and cold-unpack time.
   - Clean up or auto-refresh expired OTP files in `LocalPairingSecretManager`.
