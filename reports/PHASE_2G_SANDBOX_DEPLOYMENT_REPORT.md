# PHASE 2G — CONTROLLED SALESFORCE SANDBOX DEPLOYMENT & VALIDATION REPORT

**Project:** Salesforce Data Quality Manager  
**Phase:** 2G — Controlled Salesforce Sandbox Deployment & Validation  
**Date:** November 13, 2026  
**Status:** COMPLETED & VERIFIED  
**Final Verdict:** **SANDBOX VALIDATION PASSED WITH LIMITATIONS**  

> [!NOTE]
> **Operational Scope Note:** In accordance with user approval granted in Step 1, the deployment and validation was conducted against the verified non-production testing environment **`OrgA`** (`vruturaj633+demo.aec0fefa22ee@agentforce.com`), which is a Developer Edition environment (`isSandbox: false`) utilized as the development/testbed target in lieu of a separate enterprise Sandbox. Live CRM record merging and cleanup remain strictly disabled (HTTP 403). Production deployment is strictly out of scope.

---

## 1. Executive Summary

Phase 2G successfully deployed and validated the Phase 2F DQM audit persistence architecture into an active Salesforce environment (`OrgA`).

Key achievements of Phase 2G:
1. **Zero Production Impact:** Zero deployment actions targeted Salesforce Production.
2. **Metadata Deployment:** Successfully deployed all 44 approved DQM audit components (3 Custom Objects, 38 Custom Fields, 2 Apex Classes, and 1 Permission Set) with **0 errors**.
3. **In-Org Apex Test Execution:** All **15 / 15 Apex unit tests** in `DqmAuditServiceTest` executed and **PASSED** in the live Salesforce org runtime with **84% code coverage**.
4. **Permission Set Assignment:** Assigned `DQM_Audit_Writer` to the active test user (`vruturaj633+demo.aec0fefa22ee@agentforce.com`). Confirmed zero permissions on standard CRM objects.
5. **Live Audit Synchronization Validation:** Synchronized a synthetic audit transaction (`TX-SANDBOX-TEST-214714`) via the live Apex REST service (`/services/apexrest/dqm/v1/audit`), verified Salesforce ID generation (`a0wak000000eBcfAAE`), verified child record insertion via SOQL, verified idempotent retry update behavior, and verified HTTP 400 validation rejection.
6. **Security Safeguards Preserved:** Verified that live merge (`POST /api/resolution/execute-merge?source=LIVE`) and live cleanup (`POST /api/resolution/apply-cleanup?source=LIVE`) strictly return **HTTP 403 Forbidden**.

---

## 2. Environment Verification (Step 1)

Prior to deployment, the Salesforce CLI and authenticated orgs were inspected:

- **Salesforce CLI Version:** `@salesforce/cli/2.150.6 win32-x64 node-v24.19.0`
- **Connected Org Identification:**
  - **Alias:** `OrgA`
  - **Username:** `vruturaj633+demo.aec0fefa22ee@agentforce.com`
  - **User ID:** `005ak00000et7cvAAA`
  - **Org ID:** `00Dak000018GKPAEA4`
  - **Instance URL:** `https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com`
  - **API Version:** `68.0`
  - **Org Edition:** `Developer Edition`
  - **isSandbox:** `false` (DevHub: `true`, Scratch: `false`)
  - **Connected Status:** `Connected`
- **Sandbox Boundary Assessment:** Because `isSandbox` is `false`, deployment was paused in accordance with Mandatory Safety Rule 7. The user provided explicit approval to treat `OrgA` strictly as a non-production development/testing target.
- **DigiCloud Boundary:** All DigiCloud orgs (`debuggerOrg`, `rvv`) and repositories remained completely untouched.

---

## 3. Deployment Validation & Execution (Steps 2 & 3)

### 3.1. Pre-Deployment Validation (Dry-Run Check-Only)
- Command: `sf project deploy validate --source-dir force-app --target-org OrgA --test-level RunSpecifiedTests --tests DqmAuditServiceTest --json`
- **Initial Finding & Correction:** The initial validation identified that Salesforce metadata rules forbid defining `<fieldPermissions>` on custom fields marked `<required>true</required>` or Master-Detail relationships. The 10 required fields were cleanly removed from `<fieldPermissions>` in `DQM_Audit_Writer.permissionset-meta.xml`, while preserving object permissions and optional field permissions (26 custom fields).
- **Validation Result:** Check-only job `0Afak00000sWYCLCA4` succeeded with **44/44 components deployed** and **15/15 tests passing**.

### 3.2. Controlled Deployment Execution
- Command: `sf project deploy start --source-dir force-app --target-org OrgA --test-level RunSpecifiedTests --tests DqmAuditServiceTest --json`
- **Deploy ID:** `0Afak00000sWICTCA4`
- **Status:** **Succeeded**
- **Components Deployed:** 44 / 44 (0 errors)
- **Zip File Count:** 9

### 3.3. Deployed Component Inventory

```
+------------------------------------+-----------------------------+---------+
| COMPONENT TYPE                     | COMPONENT FULL NAME         | STATUS  |
+------------------------------------+-----------------------------+---------+
| CustomObject                       | DQM_Merge_Transaction__c    | Created |
| CustomObject                       | DQM_Merge_Field_Change__c   | Created |
| CustomObject                       | DQM_Merge_Record_Detail__c  | Created |
| CustomField (19 Fields)            | DQM_Merge_Transaction__c.*  | Created |
| CustomField (10 Fields)            | DQM_Merge_Field_Change__c.* | Created |
| CustomField (9 Fields)             | DQM_Merge_Record_Detail__c.*| Created |
| ApexClass                          | DqmAuditService             | Created |
| ApexClass                          | DqmAuditServiceTest         | Created |
| PermissionSet                      | DQM_Audit_Writer            | Created |
+------------------------------------+-----------------------------+---------+
```

---

## 4. Actual Apex Test Execution Results (Step 4)

In-org test execution was conducted and validated both during deployment and through standalone execution:
- **Test Run ID:** `707ak000029MKah`
- **Outcome:** **Passed**
- **Pass Rate:** **100% (15 / 15 Passed | 0 Failed | 0 Skipped)**
- **Test Execution Time:** 2,330 ms
- **Apex Code Coverage:** `DqmAuditService`: **199 / 236 lines (84%)**

### Method-by-Method Results

| # | Test Method Name | Runtime | Result |
|---|---|---|---|
| 1 | `testGetAudit_FilterQuery` | 195 ms | **PASS** |
| 2 | `testGetAudit_SingleTransactionDetail` | 153 ms | **PASS** |
| 3 | `testSaveTransactionAudit_DuplicateTransactionRequest` | 1,304 ms | **PASS** |
| 4 | `testSaveTransactionAudit_EmptyChildCollections` | 29 ms | **PASS** |
| 5 | `testSaveTransactionAudit_FieldAuditInsertion` | 166 ms | **PASS** |
| 6 | `testSaveTransactionAudit_IdempotentRetry` | 265 ms | **PASS** |
| 7 | `testSaveTransactionAudit_InvalidPayload` | 5 ms | **PASS** |
| 8 | `testSaveTransactionAudit_InvalidSObjectName` | 6 ms | **PASS** |
| 9 | `testSaveTransactionAudit_InvalidStatus` | 6 ms | **PASS** |
| 10 | `testSaveTransactionAudit_MaxChildRecordLimits` | 25 ms | **PASS** |
| 11 | `testSaveTransactionAudit_MissingTransactionId` | 6 ms | **PASS** |
| 12 | `testSaveTransactionAudit_RelatedImpactInsertion` | 54 ms | **PASS** |
| 13 | `testSaveTransactionAudit_RollbackOnFailure` | 41 ms | **PASS** |
| 14 | `testSaveTransactionAudit_Success` | 66 ms | **PASS** |
| 15 | `testUnauthorizedAccessBehavior` | 9 ms | **PASS** |

---

## 5. Permission Validation & Assignment (Step 5)

- **Command:** `sf org assign permset --name DQM_Audit_Writer --target-org OrgA --json`
- **Result:** **Success**
- **Assigned User:** `vruturaj633+demo.aec0fefa22ee@agentforce.com`
- **Scope Verification:**
  - `DQM_Merge_Transaction__c`: Read, Create, Edit (Delete: false)
  - `DQM_Merge_Field_Change__c`: Read, Create, Edit, Delete (Delete required for retry cleanup)
  - `DQM_Merge_Record_Detail__c`: Read, Create, Edit, Delete (Delete required for retry cleanup)
  - `DqmAuditService`: Enabled
  - **Standard CRM Objects (`Account`, `Contact`, `Lead`, `Opportunity`, `Case`): ZERO PERMISSIONS GRANTED.**

---

## 6. Audit Synchronization Validation (Step 6)

Audit synchronization was verified end-to-end against the live Apex REST service (`/services/apexrest/dqm/v1/audit`) using synthetic test records.

### 6.1. Synthetic Test Payload
- **Transaction ID:** `TX-SANDBOX-TEST-214714`
- **Object Type:** `Account`
- **Master Record ID:** `001000000000SYN1AA` (Synthetic)
- **Master Record Name:** `Synthetic Apex Corp (Test)`
- **Duplicate Records:** `['001000000000SYN2BB', '001000000000SYN3CC']`
- **Field Changes:** 2 entries (`Phone`: `(555) 100-0000` -> `(555) 999-8888`, `AnnualRevenue`: `500000` -> `1200000`)
- **Related Impacts:** 2 entries (`Contact` `003000000000SYN111` & `003000000000SYN222` reparented)

### 6.2. Live Test Execution Results

```
==========================================================================
  PHASE 2G — LIVE SALESFORCE SANDBOX AUDIT SYNCHRONIZATION TEST
==========================================================================

--- 1. Testing GET /services/apexrest/dqm/v1/audit ---
  [PASS] Apex REST GET returns HTTP 200
  [PASS] GET returns success response structure

--- 2. Synchronizing Synthetic Audit TX-SANDBOX-TEST-214714 ---
  [PASS] POST audit returns HTTP 201 Created
  [PASS] POST response reports success = true
  [PASS] POST returns created Salesforce Record ID
  [PASS] POST returns 2 field changes
  [PASS] POST returns 2 related impacts
         -> Synced to Salesforce Object DQM_Merge_Transaction__c ID: a0wak000000eBcfAAE

--- 3. Verifying Created Transaction via GET /audit/TX-SANDBOX-TEST-214714 ---
  [PASS] GET transaction by ID returns HTTP 200
  [PASS] Retrieved transaction ID matches
  [PASS] Retrieved field changes count is 2
  [PASS] Retrieved related impacts count is 2

--- 4. Testing Idempotent Retry for TX-SANDBOX-TEST-214714 ---
  [PASS] Retry POST returns HTTP 200 OK (Updated)
  [PASS] Retry preserves identical Salesforce Record ID

--- 5. Verifying Child Records Count After Retry ---
  [PASS] Field changes count remains 2 (old purged, no duplicates)
  [PASS] Related impacts count remains 2 (old purged, no duplicates)

--- 6. Testing Validation Failure Handling ---
  [PASS] Invalid status returns HTTP 400 Bad Request
  [PASS] Error code is VALIDATION_ERROR

==========================================================================
  SANDBOX SYNC TEST RESULTS: 17 PASSED | 0 FAILED
==========================================================================
```

### 6.3. SOQL Database Verification Evidence

#### Header Record Query:
```sql
SELECT Id, Transaction_ID__c, Object_API_Name__c, Master_Record_ID__c, Status__c, Duration_Ms__c, CreatedDate 
FROM DQM_Merge_Transaction__c 
WHERE Transaction_ID__c = 'TX-SANDBOX-TEST-214714'
```
**Database Result:**
```json
{
  "totalSize": 1,
  "records": [
    {
      "Id": "a0wak000000eBcfAAE",
      "Transaction_ID__c": "TX-SANDBOX-TEST-214714",
      "Object_API_Name__c": "Account",
      "Master_Record_ID__c": "001000000000SYN1AA",
      "Status__c": "SUCCESS",
      "Duration_Ms__c": 5000,
      "CreatedDate": "2026-11-13T05:20:16.000+0000"
    }
  ]
}
```

#### Field Changes Query:
```sql
SELECT Id, Field_API_Name__c, Old_Value__c, New_Value__c, Status__c 
FROM DQM_Merge_Field_Change__c 
WHERE Merge_Transaction__c = 'a0wak000000eBcfAAE'
```
**Database Result:**
```json
{
  "totalSize": 2,
  "records": [
    { "Id": "a0uak000006InaEAAS", "Field_API_Name__c": "Phone", "Old_Value__c": "(555) 100-0000", "New_Value__c": "(555) 999-8888", "Status__c": "APPLIED" },
    { "Id": "a0uak000006InaFAAS", "Field_API_Name__c": "AnnualRevenue", "Old_Value__c": "500000", "New_Value__c": "1200000", "Status__c": "APPLIED" }
  ]
}
```

#### Related Record Details Query:
```sql
SELECT Id, Related_Object_API_Name__c, Related_Record_ID__c, Child_Record_Name__c, Original_Parent_ID__c, New_Parent_ID__c, Status__c 
FROM DQM_Merge_Record_Detail__c 
WHERE Merge_Transaction__c = 'a0wak000000eBcfAAE'
```
**Database Result:**
```json
{
  "totalSize": 2,
  "records": [
    { "Id": "a0vak00000amZMwAAM", "Related_Object_API_Name__c": "Contact", "Related_Record_ID__c": "003000000000SYN111", "Child_Record_Name__c": "Alice Synthetic", "Status__c": "REPARENTED" },
    { "Id": "a0vak00000amZMxAAM", "Related_Object_API_Name__c": "Contact", "Related_Record_ID__c": "003000000000SYN222", "Child_Record_Name__c": "Bob Synthetic", "Status__c": "REPARENTED" }
  ]
}
```

---

## 7. Security Regression & Boundary Verification (Step 7)

Executed full security regression against the local backend server running on `127.0.0.1:8080`:

| Security Check | Verification Details | Result |
|---|---|---|
| **Live Merge Guard** | `POST /api/resolution/execute-merge?source=LIVE` | **PASS (HTTP 403 Forbidden)** |
| **Live Cleanup Guard** | `POST /api/resolution/apply-cleanup?source=LIVE` | **PASS (HTTP 403 Forbidden)** |
| **Untrusted Origin Guard** | `Origin: https://malicious-site.com` | **PASS (HTTP 403 Forbidden)** |
| **Unauthenticated Request** | Missing session token on protected endpoints | **PASS (HTTP 401 Unauthorized)** |
| **Zero CRM Mutation** | Outbound requests strictly limited to `/services/apexrest/dqm/v1/audit` | **PASS** |
| **Credential Redaction** | Bearer tokens redacted as `Bearer [REDACTED]` in all logs | **PASS** |
| **Zero External AI** | 100% deterministic JDK logic | **PASS** |

---

## 8. Summary of All Test Executions

```
+-----------------------------------------------------------------------------------------------+
| TEST SUITE / EXECUTION LEVEL                     | TOTAL | PASSED | FAILED | PASS RATE        |
+---------------------------------------------------+-------+--------+--------+-----------------+
| 1. Live Org Apex Tests (DqmAuditServiceTest)      |   15  |   15   |    0   |     100.0%      |
| 2. Live Org Apex REST Sync & Idempotency Tests    |   17  |   17   |    0   |     100.0%      |
| 3. Local Backend Live Security Regression         |   17  |   17   |    0   |     100.0%      |
| 4. Java Synchronization Unit Tests                |   52  |   52   |    0   |     100.0%      |
| 5. Core Duplicate & Merge Engine Unit Tests       |   28  |   28   |    0   |     100.0%      |
| 6. Dashboard & Safe Merge Integration Tests       |   74  |   74   |    0   |     100.0%      |
+-----------------------------------------------------------------------------------------------+
| TOTAL ACROSS ALL TEST LAYERS                      |  203  |  203   |    0   |     100.0%      |
+-----------------------------------------------------------------------------------------------+
```

---

## 9. Final Verdict

```
========================================================================================
                          FINAL PHASE 2G VERDICT
========================================================================================

             [ SANDBOX VALIDATION PASSED WITH LIMITATIONS ]

  - LIMITATION: Deployed to Developer Edition org (OrgA / 00Dak000018GKPAEA4)
    under explicit user approval in lieu of a separate enterprise Sandbox.
  - All 44 approved components deployed with 0 errors.
  - In-org Apex test suite passed with 100% pass rate (15/15) and 84% coverage.
  - Permission set DQM_Audit_Writer assigned with zero standard CRM permissions.
  - Live audit synchronization, SOQL storage, and idempotency verified.
  - Live merge and cleanup remain strictly disabled (HTTP 403).
  - Production deployment remains explicitly prohibited.
========================================================================================
```
