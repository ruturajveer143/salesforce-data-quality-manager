# FINAL DEPLOYMENT VERIFICATION REPORT — SALESFORCE DATA QUALITY MANAGER (PYTHON-ONLY PRODUCTION CUTOVER)

**Verification Date:** 2026-12-03  
**Final Architecture:** Chrome Extension (UI) → Local Standalone Python Backend (`SalesforceDataQualityManager.exe`, Python 3.11.9 / FastAPI / Uvicorn / RapidFuzz / Jellyfish / phonenumbers / SQLite WAL) → Salesforce REST & Partner SOAP APIs  
**Connected Reference Org:** Salesforce Developer Edition OrgA (`00Dak000018GKPAEA4`, `https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com`)  
**Workspace Root:** `c:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager`  
**Production Installation Directory:** `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\`  
**Legacy Rollback Archive (Non-Production):** `C:\Users\vrutu\.salesforce-dqm-java-backup\` (legacy source preserved in `backend/`)

---

## 1. Executive Summary & Gate Status

All eight gated verification and deployment phases passed. The standalone Python backend (`SalesforceDataQualityManager.exe`, `40,827,105` bytes / `38.94 MB`) and Windows installer (`SalesforceDataQualityManager-Setup.exe`, `38 MB`) are installed in production AppData, auto-start via Windows Registry without Java or host Python dependencies, preserve all existing Salesforce OAuth credentials, org configs, snapshots, and SQLite audit history, and pass end-to-end Extension UI/API and live Salesforce operational checks.

> [!IMPORTANT]
> **Explicit Zero-Java Confirmation:**
> - **Running Java processes (`Get-Process -Name "*java*"`):** `0`
> - **Java binaries/JARs/runtimes inside `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\` (`*.jar`, `java.exe`, `javaw.exe`, `jvm.dll`):** `0`
> - **External Python/Java DLLs loaded during stripped-PATH clean execution (`PATH=C:\Windows\system32;C:\Windows`, `JAVA_HOME=""`):** `0`
> - **Windows Startup Registry (`HKCU:\Software\Microsoft\Windows\CurrentVersion\Run\DigiCloudSalesforceDQM`):** `"C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\SalesforceDataQualityManager.exe"` (no legacy Java startup entry in registry or Start Menu Startup folder).

| Gate | Scope | Verdict | Summary Evidence |
| :--- | :--- | :---: | :--- |
| **Gate 1** | Phase 2 – Bulk Merge Enterprise Safety | **PASS** | `tests/test_bulk_merge_orchestrator.py`: **6 passed, 0 failed, 0 skipped** (`11.84s`). Live Salesforce `PENDING_APPROVAL` → `403` → `/approve` → SOAP merge → `/queryAll` verified. |
| **Gate 2** | Phase 3 – Matching & Blocking | **PASS** | `tests/test_matching_and_quality.py`: **6 passed, 0 failed, 0 skipped** (`5.90s`). Strict benchmarks completed for `1,000` (`0.68s`), `10,000` (`7.01s`), and `50,000` (`37.37s`) records. |
| **Gate 3** | Phase 4 – SQLite Audit Persistence | **PASS** | `benchmark_audit_store.py`: `1,000` writes in `10.93s` (`91.5/sec`), paginated read `28.62 ms`, `100` lookups `119.70 ms`, CSV export `11.09 ms`, org isolation Alpha=`501`/Beta=`500`. |
| **Gate 4** | Phase 5 Packaging (Clean-PATH Standalone) | **PASS** | `38.94 MB` `.exe` without `pandas`/`numpy`/Java; reached `HEALTHY` in stripped `PATH`/`JAVA_HOME=""`/`PYTHONHOME=""`; `0` external modules, `0` Java processes. |
| **Gate 5** | Full 10-Step Packaged Lifecycle | **PASS** | `verify_gate5_full_lifecycle.py` (against `SalesforceDataQualityManager.exe`): all 10 steps passed including live recovery & real OS process restart job survival. |
| **Gate 6** | Chrome Extension Compatibility | **PASS** | `extension/` untouched (last modified `2026-11-27`); all 4 `.mjs` suites exited `0` (`9/9`, `8/8`, `12/12`, `11/11`). |
| **Gate 7** | Final Python-Only AppData Cutover | **PASS** | Relocated `_java_rollback`, rebuilt & ran `Setup.exe /S /NORUN` (exit `0`), preserved `~/.salesforce-dqm/`, verified `ctl` `status`/`start`/`restart`/`otp`/`stop`/`start` + post-cutover live recovery + zero Java. |
| **Gate 8** | Final Deployment Verification Report | **PASS** | Full counts, failures/fixes, benchmarks, file inventory, and risks documented. |

---

## 2. Exact Test Counts (Passed / Failed / Skipped)

### 2.1 Backend Pytest Suite (`salesforce-data-quality-manager/backend-python`)
Command: `python -m pytest tests/ -v`  
**Total:** **`30 passed, 0 failed, 0 skipped`** in `10.89s`:
- `tests/test_apply_cleanup.py`: **3 passed, 0 failed, 0 skipped** (approval gating, mock org block, live PATCH + stale drift rejection)
- `tests/test_bulk_merge_orchestrator.py`: **6 passed, 0 failed, 0 skipped** (policies, approval gate + preflight/post-merge verification, transient retry + uncertain reconciliation + failed audit, SQLite persistence + simulated restart recovery, pause/resume/cancel, preflight failures + ambiguous uncertain halt)
- `tests/test_matching_and_quality.py`: **6 passed, 0 failed, 0 skipped** (RapidMatcher pairs, legal suffix conflict, field survivorship, scan & duplicates API, configurable blocking strategies & deduplication, complete-linkage anti-transitivity)
- `tests/test_oauth_and_records.py`: **4 passed, 0 failed, 0 skipped**
- `tests/test_proposals_and_merge.py`: **3 passed, 0 failed, 0 skipped**
- `tests/test_recovery_and_audit.py`: **3 passed, 0 failed, 0 skipped**
- `tests/test_security_core.py`: **5 passed, 0 failed, 0 skipped**

### 2.2 Packaged Executable Lifecycle & Extension Compatibility Suites
- `scratch/verify_gate5_full_lifecycle.py` (run against standalone `SalesforceDataQualityManager.exe` in stripped PATH + live Salesforce OrgA): **10 / 10 lifecycle steps passed** (`Exit code 0`)
- `reports/verify_python_migration.mjs`: **9 / 9 stages passed** (`Exit code 0`)
- `reports/verify_phase_2q_2_connection_state.mjs` (Chrome CDP standalone UI): **8 / 8 checks passed** (`Exit code 0`)
- `reports/verify_phase_2r_recovery_and_testing_mode.mjs` (Chrome CDP standalone UI): **12 / 12 assertions in matrix passed** (`Exit code 0`; note: `TEST 9` and `TEST 10` in the pre-existing `.mjs` script are empty placeholders and live recovery execution was instead explicitly proven end-to-end in Gate 5 and Gate 7)
- `reports/verify_phase_2r1_duplicate_workspace.mjs` (Chrome CDP standalone UI): **11 / 11 summary checks passed** (`Exit code 0`; note: `TEST 7` in the pre-existing `.mjs` script has an empty placeholder body)
- `scratch/verify_gate7_post_cutover.py` + `salesforce-dqm-ctl.cmd`: **Passed** (`Exit code 0`)

---

## 3. Defects Found & Fixed During Remediation & Verification

1. **Legacy Java Startup & AppData Installation Conflict (`installer/Setup.cs`, `installer/salesforce-dqm-ctl.cmd`, `installer/cutover_appdata_to_python.ps1`):**
   - *Cause:* Registry Run key launched legacy Java binary from AppData while stale `app/` and `runtime/` folders existed in `dist/SalesforceDataQualityManager/` and AppData; `salesforce-dqm-ctl.cmd` also had an `endlocal` bug that reset `%ERRORLEVEL%` to `0` even when `status` reported `OFFLINE`, and `start ""` inherited stdout pipes under automated invocation.
   - *Fix:* Removed stale Java `app/` and `runtime/` folders; relocated legacy `_java_rollback` outside AppData to `C:\Users\vrutu\.salesforce-dqm-java-backup\`; updated `Setup.cs` and cutover scripts for Python-only deployment; fixed `salesforce-dqm-ctl.cmd` to preserve exit codes across `endlocal & exit /b %CTL_RC%`, spawn `SalesforceDataQualityManager.exe` via detached `Start-Process -WindowStyle Hidden`, wait cleanly for port closure on `:stop`, and detect non-Python port `8080` conflicts.
2. **Stubbed `POST /api/resolution/apply-cleanup` & Missing Preview Fields (`app/api/proposals.py`, `app/quality/rules.py`, `app/salesforce/record_service.py`, `app/api/duplicates.py`):**
   - *Cause:* Endpoint previously returned fabricated success JSON and failed on the Chrome Extension's JSON array payload (`sidepanel.js`), while previews lacked `currentValue`, `proposedValue`, `ruleApplied`, `approved`, and `cleanupEligible`.
   - *Fix:* Implemented real Salesforce REST `PATCH` execution with approval gating, mock-org rejection (`403`), live `force_refresh` stale-value drift check, cache invalidation hooks, and SQLite `BULK_CLEANUP` audit logging.
3. **Recovery Import Error, Shutdown Flush, OTP Cleanup, Test Status Mismatch (`app/api/recovery.py`, `app/api/system.py`, `app/core/security.py`, `tests/test_recovery_and_audit.py`):**
   - *Cause:* Missing `salesforce_record_service` import caused HTTP 500 `NameError` after cache clears; `/shutdown` did not flush JSON snapshots; expired `current-pairing-otp.txt` lingered on disk; fallback org ID masked disconnected state in `system.py`; `test_recovery_and_audit.py` checked `200` instead of `201`.
   - *Fix:* Restored import, removed hardcoded fallback org ID, flushed legacy JSON snapshot on shutdown, unlinked expired OTP file, updated test assertion to match `StandaloneLocalServer.java` (`201 Created`).
4. **Unused `pandas`/`numpy` Bloat (`requirements.txt`, `SalesforceDataQualityManager.spec`):**
   - *Cause:* Unused dependencies inflated PyInstaller `.exe` from `38.94 MB` target up to `60,131,114` bytes (`57.35 MB`).
   - *Fix:* Excluded `pandas`, `numpy`, `matplotlib`, `scipy`, and `tkinter`; verified embedded `python311.dll` with final `.exe` size `40,827,105` bytes (`38.94 MB`) and `Setup.exe` `38 MB`.
5. **Enterprise Bulk Merge Safety Gaps (`app/execution/bulk_merge_orchestrator.py`, `app/database/bulk_job_store.py`, `app/salesforce/soap_merge.py`, `app/matching/survivorship.py`, `app/api/bulk_merge.py`):**
   - *Cause:* Jobs were in-memory only, bypassed `PENDING_APPROVAL`, and lacked live preflight, retries, `queryAll` verification, and failure auditing.
   - *Fix:* Added SQLite `bulk_merge_jobs` / `bulk_merge_items`, mandatory `PENDING_APPROVAL` gate + `/approve` endpoint (`403 APPROVAL_REQUIRED` on unapproved `/resume`), live permission preflight, 2-retry transient backoff, pre-retry `/queryAll` uncertain reconciliation, post-merge `/queryAll` state verification, crash-restart recovery (`PAUSED`/`UNCERTAIN`), and full audit recording.
6. **Matching $O(N^2)$ Bottleneck (`app/matching/blocking.py`, `app/matching/clustering.py`, `app/api/duplicates.py`):**
   - *Cause:* Pairwise all-to-all scoring failed to scale past low thousands of records.
   - *Fix:* Added `CandidateBlockingEngine` (`EMAIL`, `PHONE`, `DOMAIN`, `NAME`, `COMPANY`, `COMPOSITE`, sorted windowing on mega-blocks >50) and single-pass positive adjacency graph with $O(1)$ complete-linkage clique validation.
7. **Audit Store Quadratic $O(M^2)$ JSON Rewrites & Org Scope (`app/database/audit_store.py`, `app/api/audit.py`):**
   - *Cause:* Rewriting full JSON files on every transaction degraded throughput; detail/sync/CSV lacked `org_id` filter; child rows duplicated on upsert.
   - *Fix:* Made SQLite WAL the write-path source of truth, preserved additive legacy JSON import, scoped queries by `org_id`, fixed child upsert replacement, and exposed `/api/audit/export-json`.

---

## 4. Benchmarks & Bottleneck Analysis

### 4.1 Gate 2 — Strict-Timeout Matching & Blocking Benchmarks
Executed with `scratch/benchmark_blocking_single.py` (5% duplicate synthetic `Account` dataset, blocking strategies `EMAIL`, `PHONE`, `DOMAIN`, `NAME`, `COMPANY`, `COMPOSITE`, `max_block_size=50`, `mega_block_window=8`):

| Dataset Size | Timeout Limit | Status | Candidate Gen Time | Similarity Match Time | Full Pipeline Time (`cluster_records`) | Candidate Pairs vs Brute Force | Reduction % | Clusters Formed | Memory Metric |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **1,000** | `15s` | **COMPLETED** | `0.1331 s` (`4,381` blocks, `25` capped) | `0.5852 s` | **`0.6787 s`** | `14,866` / `499,500` | `97.0238%` | `376` | `3.22 MB` (traced peak) |
| **10,000** | `45s` | **COMPLETED** | `1.0644 s` (`42,831` blocks, `81` capped) | `5.9454 s` | **`7.0075 s`** | `132,824` / `49,995,000` | `99.7343%` | `4,187` | `30.05 MB` (traced peak) |
| **50,000** | `120s` | **COMPLETED** | `5.1588 s` (`157,581` blocks, `81` capped) | `37.6797 s` | **`37.3730 s`** | `745,398` / `1,249,975,000` | `99.9404%` | `12,784` | `485.53 MB` (process Peak RSS) |

**Identified Bottlenecks:**
1. **Pairwise Similarity Scoring (~85–90% of CPU time):** At `50,000` records (`745,398` candidate pairs), `RapidIdentityMatcher.evaluate` takes `37.68s` due to repeated per-pair field normalization (`normalizers.py`) inside every pair invocation. Pre-normalizing record fields once per record before pairwise scoring would yield substantial CPU reduction for >50k datasets.
2. **Memory Overhead at 50k (`485.53 MB` Peak Process RSS):** Dominated by holding ~745k candidate tuple pairs and `MatchResult` objects inside Python dicts (`adj[i][j]`) during clustering. Streaming candidate batches or using compact integer score tuples before emitting full `MatchResult` metadata would cut peak RSS.
3. **Complete-Linkage Clique Validation:** Sub-second once `adj` is built thanks to $O(1)$ dict lookups, contributing negligible overhead.

### 4.2 Gate 3 — SQLite Audit Persistence Benchmark (`scratch/benchmark_audit_store.py`)
- **Write Throughput (`1,000` transactions + field changes + operational events):** `10.9267s` (**`91.5 writes/sec`** sustained in WAL mode with no JSON rewrite degradation)
- **Read Paginated Transactions (`50` rows):** `28.62 ms`
- **Read Point Lookups (`100` calls by `txId + orgId`):** `119.70 ms` (**`835.5 lookups/sec`**)
- **Read All Org Operational Events (`501` rows):** `6.99 ms`
- **Export Org CSV (`501` rows, `65,137` bytes):** `11.09 ms`
- **Org Isolation & Legacy Preservation:** Org Alpha = `501` (`1` seeded legacy JSON record preserved + `500` new); Org Beta = `500` (strictly isolated).

---

## 5. Gate 5 & Gate 7 Live Production Verification Highlights

- **Clean-PATH Packaging Isolation (Gate 4):** `dist/SalesforceDataQualityManager/SalesforceDataQualityManager.exe` launched with `PATH="C:\Windows\system32;C:\Windows"`, `JAVA_HOME=""`, `PYTHONHOME=""`, `PYTHONPATH=""` reached `HEALTHY` in ~2s (`PIDs 14744, 24020`), `0` external Python/Java DLLs loaded, `0` Java processes.
- **10-Step Packaged Lifecycle (Gate 5, `verify_gate5_full_lifecycle.py`):**
  - Steps 1–3: Startup (`PID 26256`), `/api/system/health` (`HEALTHY`), `/api/oauth/status` (`00Dak000018GKPAEA4`), live SOQL `Account` retrieval (`5` rows).
  - Step 4: `POST /api/scan` + `GET /api/duplicates/Account` detected controlled cluster `DUP-CLUSTER-017`.
  - Step 5: `GET /api/quality-issues/Account/previews` (`168` items) + live `POST /api/resolution/apply-cleanup` (`OP-CLEANUP-6398bfb9f389`) patched Salesforce `Phone` to `+14155559200`.
  - Step 6: `POST /api/bulk-merge/jobs` (`JOB-BULK-81384f2818bf`) gated at `PENDING_APPROVAL`, blocked unapproved `/resume` (`403`), approved & completed with live Partner SOAP merge and `/queryAll` confirmation.
  - Step 7: Verified audit endpoints (`/transactions`, `/transactions/{id}`, `/logs`, `/export` CSV `2,867` bytes).
  - Step 8: Created snapshot `SNAP-ACCOUNT-1796281577`, mutated Salesforce `BillingCity`/`Phone`, ran `/compare`, `/preview`, `/execute` recovery, verified restoration in Salesforce, deleted snapshot.
  - Step 9: Created persistent `PENDING_APPROVAL` job `JOB-BULK-ae2627a3ea99`, executed `POST /api/system/shutdown`, restarted packaged executable (`PID 26256` → `PID 26520`), confirmed job recovered intact via `/api/bulk-merge/jobs/{jobId}`, and cancelled it.
  - Step 10: Deleted synthetic Salesforce Accounts (`HTTP 204` / `404` for merged victims) and verified clean shutdown (port `8080` closed, process exited).
- **Post-Cutover Verification (Gate 7, `verify_gate7_post_cutover.py` + `salesforce-dqm-ctl.cmd`):**
  - Installed AppData via `SalesforceDataQualityManager-Setup.exe /S /NORUN` (`ExitCode 0`).
  - Preserved `~/.salesforce-dqm/`: `org=00Dak000018GKPAEA4`, `auditTxs=19`, `snapshots=30`.
  - Executed live post-cutover recovery (`SNAP-ACCOUNT-1796282438` restored `BillingCity="Portland"` on temporary Account `001ak00004PM6ONAA1`, cleaned up via `HTTP 204`).
  - Verified CLI lifecycle: `status` (offline exit `1`), `start` (exit `0`, `HEALTHY`), `restart` (exit `0`, `HEALTHY`), `otp` (exit `0`, `PAIR-5180-3849`), `stop` (exit `0`, subsequent `status` offline exit `1`), final `start` (exit `0`, active `PIDs 3280` & `4872` serving `127.0.0.1:8080`).

---

## 6. Modified & Created Files Inventory

- **Python Backend (`salesforce-data-quality-manager/backend-python/`):**
  - `app/api/{audit.py, bulk_merge.py, duplicates.py, proposals.py, recovery.py, system.py}`
  - `app/core/security.py`
  - `app/database/{audit_store.py, bulk_job_store.py, connection.py, models.py}`
  - `app/execution/bulk_merge_orchestrator.py`
  - `app/matching/{blocking.py, clustering.py, survivorship.py}`
  - `app/quality/rules.py`
  - `app/salesforce/{record_service.py, soap_merge.py}`
  - `tests/{test_apply_cleanup.py, test_bulk_merge_orchestrator.py, test_matching_and_quality.py, test_recovery_and_audit.py}`
  - `requirements.txt`, `SalesforceDataQualityManager.spec`
- **Windows Installer & Cutover Scripts (`salesforce-data-quality-manager/installer/`):**
  - `Setup.cs`, `salesforce-dqm-ctl.cmd`, `cutover_appdata_to_python.ps1`, `rollback_appdata_to_java.ps1`
- **Reports & Documentation (`salesforce-data-quality-manager/`):**
  - `POST_MIGRATION_REMEDIATION_REPORT.md`, `FINAL_DEPLOYMENT_VERIFICATION_REPORT.md`
- **Preserved Unmodified:**
  - `salesforce-data-quality-manager/extension/` (all Chrome Extension UI/background scripts preserved without unnecessary changes)
  - `salesforce-data-quality-manager/backend/` (legacy Java source retained untouched as reference)

---

## 7. Remaining Limitations & Risks

1. **Extension UI Bulk Merge Controls:** The Chrome Extension UI (`extension/sidepanel/`) currently invokes standard merge proposals and testing mode execution; dedicated bulk-merge job management UI controls for `/api/bulk-merge/*` are not rendered in the sidepanel yet (orchestrator endpoints remain API-driven).
2. **Audit JSON Legacy Mirror Sync:** `merge-audit-history.json` and `operational-events.json` are synced on explicit `/api/audit/export-json` calls and graceful `/api/system/shutdown`, not continuously during hot writes, so hard `SIGKILL` termination leaves SQLite WAL as the sole up-to-date store.
3. **Mega-Block Windowing Heuristic:** When any blocking key exceeds `max_block_size` (`50`), sorted sliding windows (`mega_block_window=8`) avoid quadratic explosions; records differing beyond 8 neighbors alphabetically on normalized name with missing email/phone/website would require tuning `maxBlockSize` on `/api/scan`.
4. **Installer Cold-Start Unpack Latency:** PyInstaller `--onefile` extracts its temporary `_MEI*` bundle on cold start (~6–8s on first launch), requiring installers/controllers to poll health cleanly rather than assuming instant port availability (`salesforce-dqm-ctl.cmd` polls up to 30s).
5. **PyInstaller Binary Size Tradeoff:** `collect_all('sqlalchemy')` includes `sqlalchemy.testing` helpers (~5–8 MB overhead) to guarantee all SQLite dialect modules remain bundled in the single-file executable.
