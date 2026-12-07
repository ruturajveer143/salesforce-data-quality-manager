# Phase 2N — Multi-Org Architecture & Isolation Engine Report

**Project:** Salesforce Data Quality Manager (Option A)  
**Execution Date:** November 18, 2026  
**Environment Specification:** Single Real Salesforce Org Environment (Developer Edition OrgA) + Mock Org Fixture Architecture  
**Active Real Org:** Developer Edition OrgA (`00Dak000018GKPAEA4`)  
**Instance URL:** `https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com`  
**Backend:** Standalone Java Backend (JDK 17 LTS) on `http://127.0.0.1:8080`  
**Chrome Extension:** Manifest V3 (`ikjppnacdcbkblmpnlaeaaofmnopgbjk`)  
**Safety Protocol:** Strict Read-Only Mode (HTTP 403 on Live CRM Mutations)  

---

## 1. Executive Summary & Architecture Overview

Phase 2N implements a **Multi-Org Architecture & Isolation Engine** designed to support enterprise multi-tenant deployments (Production, Sandbox, and Developer Edition orgs) while adhering strictly to the user's single-org environment constraint:
1. **Preservation of Developer Edition OrgA:** The real connected Developer Edition OrgA (`00Dak000018GKPAEA4`) remains the primary, active, and fully authorized org. Real OAuth credentials and stored encrypted refresh tokens are completely preserved and uninterrupted.
2. **Transparent Mock Org Fixtures:** Multi-org switching, token isolation, and tenant boundary enforcement are verified using clearly marked **Mock Org Fixtures** (`[FIXTURE] Acme Enterprise Full Sandbox CS88` and `[FIXTURE] EMEA Regional Production`). Mock orgs are tagged with `isMock: true` and `isFixture: true` and are never represented as real connected Salesforce orgs.
3. **Friction-Free Single-Org Usability:** When operating with just one connected Salesforce org, the product functions seamlessly in **Single Org Mode** without dropdown hurdles, tenant selection friction, or setup barriers.
4. **End-to-End Tenant Isolation:** Complete isolation is enforced across OAuth token memory, in-memory live records, Describe cache, and the approval-gated proposal lifecycle. A proposal created under one org can never be approved or executed under another.

---

## 2. Multi-Org Architecture & Isolation Implementation

```
                                  +-------------------------------------------------------+
                                  | Chrome Extension Manifest V3 (Sidepanel UI)           |
                                  | - Real OrgA: [LIVE ORG] Badge                         |
                                  | - Test Fixtures: [MOCK FIXTURE] Badge                 |
                                  | - Status Bar: Immediate Org & Environment Context     |
                                  +-------------------------------------------------------+
                                                            |
                                        Origin: chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk
                                        X-Extension-Session-Token: 256-bit Cryptographic Token
                                                            v
+-------------------------------------------------------------------------------------------------------------------------+
| Standalone Java Backend (JDK 17 LTS on 127.0.0.1:8080)                                                                  |
|                                                                                                                         |
|  [Multi-Tenant OAuthTokenStorage]              [Tenant Cache Isolation]             [Approval-Gated Proposal Engine]    |
|  - Real OrgA (00Dak000018GKPAEA4)              - liveRecordService.clearLiveCache()  - ExecutionProposal.orgId stamped   |
|  - Mock Sandbox (00D900000001SBOXAAA) [MOCK]   - In-memory Describe wiped on switch  - validateProposalOrg(prop, target) |
|  - Mock Prod (00D800000002PRODAAA) [MOCK]      - Zero cross-tenant data bleed        - Cross-org execution: HTTP 400     |
+-------------------------------------------------------------------------------------------------------------------------+
                                                            |
                     +--------------------------------------+--------------------------------------+
                     | (Real REST Queries Only)                                                    | (Simulated Execution)
                     v                                                                             v
      +-----------------------------+                                               +-----------------------------+
      | Real Salesforce OrgA        |                                               | Mock Org Fixtures Engine    |
      | Developer Edition Production|                                               | Pure In-Memory Test Harness |
      | (00Dak000018GKPAEA4)        |                                               | (CS88 Sandbox & EMEA Prod)  |
      +-----------------------------+                                               +-----------------------------+
```

### Key Technical Mechanisms

1. **`MockOrgFixtures.java`:**
   - Provides immutable fixture definitions for `FIXTURE_SANDBOX_ORG_ID` (`00D900000001SBOXAAA`) and `FIXTURE_PROD_ORG_ID` (`00D800000002PRODAAA`).
   - Identifies fixture IDs via `isMockOrg(orgId)` to guarantee that no real network REST calls or OAuth token exchanges are ever attempted against mock orgs.

2. **`OAuthTokenStorage.java` Multi-Tenant Store:**
   - Multi-org storage in RAM keyed by 18-character Salesforce Org ID.
   - Dynamic `loadMockFixtures()` and `unloadMockFixtures()` methods.
   - Safe serialization via `toSafeMap()` exporting `isMock`, `isFixture`, `environment`, and `instanceUrl` with zero access tokens or client secrets exposed.

3. **Cache & Describe Isolation (`SalesforceLiveRecordService.clearLiveCache()`):**
   - Whenever an org switch occurs via `POST /api/oauth/switch-org`, the backend invokes `liveRecordService.clearLiveCache()`.
   - This purges all cached query batches, describe metadata, and pagination session tokens, completely preventing cross-org record bleed.

4. **Proposal Multi-Tenant Enforcement (`ApprovalGatedExecutionEngine.java`):**
   - Every `ExecutionProposal` is stamped with the `orgId` active at proposal creation time.
   - When preview, preflight, approval, or execution is invoked, `validateProposalOrg(proposal, targetOrgId)` checks that the target active org matches the proposal's origin org.
   - Any cross-org execution attempt fails immediately with `HTTP 400 ORG_MISMATCH`.

5. **Strict Production Read-Only Safety Across All Orgs:**
   - Endpoints `POST /api/resolution/execute-merge?source=LIVE` and `POST /api/resolution/apply-cleanup?source=LIVE` continue to strictly return `HTTP 403 Forbidden` across all org contexts (both real and simulated).

---

## 3. Real Chrome End-to-End Automated Verification Results

The automated Chrome E2E verification script ([verify_phase_2n_multi_org.mjs](file:///c:/Users/vrutu/Downloads/Workspace/salesforce-data-quality-manager/reports/verify_phase_2n_multi_org.mjs)) orchestrated a headless Google Chrome browser session with Chrome DevTools Protocol (CDP), testing the side panel UI and backend isolation:

| Scenario # | Test Scenario | Status | Active Org | Org Count | Environment / Mode | Concrete Evidence |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **Scenario 1** | Single-Org Mode & Dev OrgA Preservation | **PASS** | `00Dak000018GKPAEA4` | 1 | Single Org Mode | Mode badge: `"Single Org Mode: 1 Connected"`, exactly 1 live org listed (`[LIVE ORG]`), Load Fixtures button visible. |
| **Scenario 2** | Loading Mock Org Fixtures | **PASS** | `00Dak000018GKPAEA4` | 3 | Multi-Org Testing Mode | Mode badge: `"Multi-Org Mode (3 Orgs • Fixtures Active)"`, 3 org cards rendered, Sandbox CS88 & EMEA Prod fixtures rendered with `[MOCK FIXTURE]` badges. |
| **Scenario 3** | Switching to Mock Sandbox Org & Cache Isolation | **PASS** | `00D900000001SBOXAAA` | 3 | Mock Sandbox Active | Top status bar updated to `"Salesforce [MOCK FIXTURE]:"`, Org ID `00D900000001SBOXAAA`, Env badge `"SANDBOX [FIXTURE]"`, Conn badge `"Mock Active"`. Live cache purged. |
| **Scenario 4** | Proposal Multi-Tenant Isolation (Anti-Bleed) | **PASS** | `00Dak000018GKPAEA4` | 3 | Tenant Isolation Verification | Proposal `PROP-MERGE-F8F5252D` created under Sandbox was rejected during approval under real OrgA with `HTTP 400 ORG_MISMATCH: Proposal was generated for Org 00D900000001SBOXAAA but active context is Org 00Dak000018GKPAEA4`. |
| **Scenario 5** | Switched Back to Developer Edition OrgA | **PASS** | `00Dak000018GKPAEA4` | 3 | Real OrgA Active | Top status bar restored to `"Salesforce Connected:"`, Org ID `00Dak000018GKPAEA4`, Env badge `"PRODUCTION"`, Conn badge `"Connected"`. |
| **Scenario 6** | Unload Mock Fixtures & Restore Clean Single-Org State | **PASS** | `00Dak000018GKPAEA4` | 1 | Single Org Mode Restored | Fixtures cleanly unloaded via `POST /api/fixtures/mock-orgs/unload`. UI restored to `"Single Org Mode: 1 Connected"`, 0 mock badges, Load Fixtures button restored. |
| **Scenario 7** | Strict Live CRM Mutation Guardrails Across All Orgs | **PASS** | `00Dak000018GKPAEA4` | 1 | Strict Read-Only Mode | `POST /api/resolution/execute-merge?source=LIVE` -> `HTTP 403 Forbidden`; `POST /api/resolution/apply-cleanup?source=LIVE` -> `HTTP 403 Forbidden`. |

**Overall E2E Verdict:** **PASSED 7/7 SCENARIOS (100%)**

---

## 4. Acceptance & Regression Test Suite Verification

### Phase 2N Acceptance Test Suite (`Phase2NMultiOrgTest.java`)

```
==========================================================================
  SALESFORCE DATA QUALITY MANAGER - PHASE 2N TEST SUITE
  Multi-Org Architecture & Isolation with Mock Org Fixtures
  Environment: Pure JDK 17 LTS | Mode: STRICT PRODUCTION READ-ONLY
==========================================================================
  [PASS] 1. Real Developer Edition OrgA Preservation & Non-Mock Identification
  [PASS] 2. Mock Org Fixtures Loading, Tagging & Metadata Validation
  [PASS] 3. Multi-Org Registry Safe Serialization (Zero Secrets Exposed)
  [PASS] 4. Multi-Org Token & Secret Isolation (RAM-only per Org ID)
  [PASS] 5. Multi-Org Context Switching & Active Org Resolution
  [PASS] 6. Live Record Cache Isolation on Org Switch (Anti-Bleed)
  [PASS] 7. Proposal Multi-Tenant Isolation & Cross-Org Execution Prevention (ORG_MISMATCH)
  [PASS] 8. Mock Org Fixture Unloading & Clean Single-Org Graceful Usability
  [PASS] 9. HTTP REST Endpoints for Multi-Org Management & Fixtures
  [PASS] 10. Strict Production Read-Only Safety Across All Orgs (HTTP 403)
==========================================================================
  TEST RESULTS: Total: 10 | Passed: 10 | Failed: 0 | Time: 7717 ms
==========================================================================
```

### Full Regression Suite Verification Matrix

All existing test suites and benchmarks were executed and passed at 100%:

| Test Suite / Benchmark | Category | Scenarios / Tests | Passed | Failed | Status |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Phase2NMultiOrgTest** | Multi-Org Architecture & Isolation | 10 | 10 | 0 | **PASS (100%)** |
| **Phase2MOrgDetectionTest** | Auto Org Detection & Reconnect | 14 | 14 | 0 | **PASS (100%)** |
| **Phase2KApprovalEngineTest** | Approval-Gated Execution Engine | 12 | 12 | 0 | **PASS (100%)** |
| **Phase2CSafeMergeTest** | Safe Merge & Impact Analysis | 17 | 17 | 0 | **PASS (100%)** |
| **Phase2EMergeDashboardTest** | Merge History & Audit Store | 57 | 57 | 0 | **PASS (100%)** |
| **DuplicateAccuracyBenchmark** | Duplicate Detection Model | 60 Pairs | 60 | 0 | **PASS (100.00% Prec/Rec)** |
| **PerformanceScalingBenchmark** | Scaling & Heap Utilization | 500 Records | 500 | 0 | **PASS (Under SLA)** |

---

## 5. Visual Evidence & Screenshot Documentation

All verification screenshots were captured directly from the rendered Chrome sidepanel DOM during automated E2E execution:

| Screenshot Asset | Description | Verified Elements |
| :--- | :--- | :--- |
| [phase_2n_test_1_single_org_initial.png](file:///c:/Users/vrutu/Downloads/Workspace/salesforce-data-quality-manager/reports/screenshots/phase_2n_test_1_single_org_initial.png) | Single Org Mode Initial State | Mode badge: `Single Org Mode: 1 Connected`; Developer Edition OrgA card with `[LIVE ORG]` badge; Load Test Fixtures button visible. |
| [phase_2n_test_2_fixtures_loaded.png](file:///c:/Users/vrutu/Downloads/Workspace/salesforce-data-quality-manager/reports/screenshots/phase_2n_test_2_fixtures_loaded.png) | Mock Org Fixtures Loaded | Mode badge: `Multi-Org Mode (3 Orgs • Fixtures Active)`; 3 cards displayed; Acme Sandbox CS88 & EMEA Prod clearly marked with `[MOCK FIXTURE]` badges. |
| [phase_2n_test_3_mock_sandbox_active.png](file:///c:/Users/vrutu/Downloads/Workspace/salesforce-data-quality-manager/reports/screenshots/phase_2n_test_3_mock_sandbox_active.png) | Mock Sandbox Org Switched Active | Top status bar displays `Salesforce [MOCK FIXTURE]:`, Org ID `00D900000001SBOXAAA`, `SANDBOX [FIXTURE]`, and `Mock Active`. Live mode disabled. |
| [phase_2n_test_4_switched_back_real_org.png](file:///c:/Users/vrutu/Downloads/Workspace/salesforce-data-quality-manager/reports/screenshots/phase_2n_test_4_switched_back_real_org.png) | Switched Back to Real OrgA | Top status bar restored to green `Salesforce Connected:`, Org ID `00Dak000018GKPAEA4`, `PRODUCTION`, and `Connected`. |
| [phase_2n_test_5_single_org_restored.png](file:///c:/Users/vrutu/Downloads/Workspace/salesforce-data-quality-manager/reports/screenshots/phase_2n_test_5_single_org_restored.png) | Clean Single-Org State Restored | Fixtures unloaded; exactly 1 org card remains; zero mock badges in memory or UI; clean single-org state restored. |

---

## 6. Distinction Between Live Verification and Simulated Testing

In accordance with strict environment honesty:

1. **Actual Live Salesforce Connection:**
   - **Target:** Developer Edition OrgA (`00Dak000018GKPAEA4`).
   - **Authentication:** Real OAuth 2.0 PKCE with client credentials and AES-256-GCM encrypted refresh token on local disk.
   - **Operations:** Live tab detection, identity verification, read-only REST querying, and automatic reconnection.
   - **Integrity:** The authorization for Developer Edition OrgA was preserved completely and never interrupted.

2. **Simulated Multi-Org Fixtures:**
   - **Fixtures:** `00D900000001SBOXAAA` (Full Sandbox CS88) and `00D800000002PRODAAA` (EMEA Production).
   - **Isolation:** Stored in volatile RAM; tagged with `isMock: true` and `[FIXTURE]` prefix; excluded from live network calls.
   - **Purpose:** Used strictly for verifying multi-tenant UI switching, token isolation, cache purging, and proposal cross-org prevention without requiring the user to acquire additional Salesforce licenses.

---

## 7. Deliverable Summary & Readiness

Phase 2N has been completed in full compliance with all project instructions and environment constraints. The Salesforce Data Quality Manager architecture is fully multi-org ready for future enterprise deployments while operating seamlessly and with zero friction in single-org Developer Edition mode.
