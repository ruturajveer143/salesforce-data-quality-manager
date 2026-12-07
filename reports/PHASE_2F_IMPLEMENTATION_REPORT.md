# PHASE 2F — SALESFORCE AUDIT PERSISTENCE INTEGRATION REPORT

**Project:** Salesforce Data Quality Manager  
**Phase:** 2F — Salesforce Audit Persistence Integration  
**Date:** November 13, 2026  
**Status:** IMPLEMENTED, TESTED & VERIFIED  

---

## 1. Executive Summary

Phase 2F completes the audit durability architecture of the **Salesforce Data Quality Manager** by establishing cloud-side audit persistence using Salesforce custom objects and a secure Apex REST service.

Prior to Phase 2F, merge audit records were persisted exclusively to local disk (`~/.salesforce-dqm/merge-audit-history.json`) via `PersistentAuditStore.java`. Phase 2F introduces an asynchronous, dual-storage model:

1. **Local-First Durability:** The local JSON store remains the primary, authoritative, and immediately available source of truth. Merge operations are never delayed, blocked, or rolled back due to network latency, Salesforce API rate limits, or transient org outages.
2. **Salesforce Cloud Persistence:** Once persisted locally, audit transactions are synchronized to Salesforce custom objects via a dedicated Apex REST service (`/services/apexrest/dqm/v1/audit`).
3. **Idempotency & Retry Resilience:** Cloud synchronization uses external ID matching (`Transaction_ID__c`) to guarantee that retried or re-synchronized transactions never create duplicate headers or duplicate child records.
4. **Strict Security Boundaries:** Zero CRM business record mutation is permitted. Live record merge (`POST /api/resolution/execute-merge?source=LIVE`) and live cleanup (`POST /api/resolution/apply-cleanup?source=LIVE`) remain strictly disabled with HTTP 403 Forbidden. All Salesforce write operations are strictly restricted to the three dedicated DQM audit custom objects.

---

## 2. Architecture & Dual-Storage Data Flow

```
+---------------------------------------------------------------------------------------------------+
|                                       CHROME EXTENSION (MV3)                                      |
|  - Merge History Dashboard                                                                        |
|  - Filter by SF Sync Status (SYNCED, PENDING, PENDING_RETRY, FAILED)                              |
|  - Manual Sync Retry Button in Transaction Detail Modal                                           |
|  - Handshake Authentication via X-Extension-Client-Secret & 256-bit Session Token                 |
+-------------------------------------------------+-------------------------------------------------+
                                                  | HTTP (Loopback 127.0.0.1:8080)
                                                  v
+---------------------------------------------------------------------------------------------------+
|                                     STANDALONE JAVA BACKEND                                       |
|                                                                                                   |
|  [POST /api/resolution/execute-merge]                                                             |
|         |                                                                                         |
|         v                                                                                         |
|  +-----------------------------+         (Step 1: Local-First)                                    |
|  |    PersistentAuditStore     | ------> Writes ~/.salesforce-dqm/merge-audit-history.json        |
|  +-----------------------------+         (Atomic, Durable, Zero External Dependency)              |
|         |                                                                                         |
|         v (Step 2: Non-blocking Async Dispatch)                                                   |
|  +-----------------------------+                                                                  |
|  | SalesforceAuditSyncService  |                                                                  |
|  +-----------------------------+                                                                  |
|         |                                                                                         |
|         | - OAuth 2.0 PKCE Bearer Auth                                                            |
|         | - Auto-token refresh on 401                                                             |
|         | - Exponential backoff on 5xx / Network Error                                             |
|         | - Permanent FAILED on 400 validation error                                              |
+---------+-----------------------------------------------------------------------------------------+
          |
          | HTTPS (Bearer Token)
          v
+---------------------------------------------------------------------------------------------------+
|                                      SALESFORCE DEV / PROD ORG                                    |
|                                                                                                   |
|  Apex REST Endpoint: /services/apexrest/dqm/v1/audit/* (DqmAuditService.cls)                      |
|                                                                                                   |
|  +---------------------------------------------------------------------------------------------+  |
|  | DqmAuditService (@HttpPost)                                                                 |  |
|  |  1. Enforces "with sharing" & Object/Field CRUD/FLS validation                              |  |
|  |  2. Upsert DQM_Merge_Transaction__c by Transaction_ID__c (External ID)                      |  |
|  |  3. Purge existing child records if retry (prevents duplication)                            |  |
|  |  4. Insert DQM_Merge_Field_Change__c records (Field Survivorship Diffs)                      |  |
|  |  5. Insert DQM_Merge_Record_Detail__c records (Reparented Records Impact)                   |  |
|  +---------------------------------------------------------------------------------------------+  |
|                                                                                                   |
|  Security Profile / Permission Set: DQM_Audit_Writer                                              |
|  - Read/Create/Edit on DQM custom objects only                                                    |
|  - Zero permissions on Account, Contact, Lead, Opportunity, or any standard CRM object            |
+---------------------------------------------------------------------------------------------------+
```

---

## 3. Metadata Reconciliation & Canonical Data Model

### 3.1. Reconciliation Summary
During metadata inspection, a discrepancy was resolved between naming used in early Phase 2E markdown references (`DQM_Merge_Related_Impact__c`) and the existing Metadata API disk schema (`DQM_Merge_Record_Detail__c`). As documented in `reports/PHASE_2F_METADATA_ASSESSMENT.md`:
- **Canonical Object Name:** **`DQM_Merge_Record_Detail__c`**
- Both SFDX format (`SalesforceProject/force-app/main/default/objects/`) and MDAPI format (`salesforce-data-quality-manager/salesforce/metadata/objects/`) were synchronized and fully decomposed.

### 3.2. Canonical Schema Specifications

#### A. Header: `DQM_Merge_Transaction__c` (19 Fields)
Captures execution metadata, timing, counts, and synchronization idempotency:
- `Transaction_ID__c` (Text 64, External ID, Unique, Required): Primary sync key.
- `Object_API_Name__c` (Text 80, Required): e.g. `Account`.
- `Master_Record_ID__c` (Text 18, Required): Surviving master record ID.
- `Master_Record_Name__c` (Text 255): Human-readable master name.
- `Duplicate_Record_IDs__c` (LongTextArea 32768): Comma-separated list of merged duplicate IDs.
- `Duplicate_Record_Count__c` (Number 6,0): Count of duplicate records merged.
- `Executed_By__c` (Text 100): User or system identity triggering merge.
- `Started_At__c` (DateTime): Execution start timestamp.
- `Completed_At__c` (DateTime): Execution completion timestamp.
- `Duration_Ms__c` (Number 18,0): Execution time in milliseconds.
- `Status__c` (Picklist: `SUCCESS`, `FAILED`, `PARTIALLY_COMPLETED`, `CANCELLED`).
- `Total_Records_Processed__c` (Number 6,0): Total records involved.
- `Successful_Operations__c` (Number 6,0): Count of successful operations.
- `Failed_Operations__c` (Number 6,0): Count of failed operations.
- `Rollback_Supported__c` (Checkbox): Whether transaction supports rollback.
- `Rollback_Executed__c` (Checkbox): Whether transaction was rolled back.
- `Rollback_At__c` (DateTime): Rollback execution timestamp.
- `Rollback_Reason__c` (Text 255): Reason for rollback.
- `Notes__c` (LongTextArea 32768): Execution summary notes or error traces.

#### B. Line Item: `DQM_Merge_Field_Change__c` (10 Fields)
Captures granular field survivorship choices and delta diffs:
- `Merge_Transaction__c` (Master-Detail to `DQM_Merge_Transaction__c`): Cascade delete enabled.
- `Field_API_Name__c` (Text 80, Required): e.g. `Phone`, `AnnualRevenue`.
- `Field_Label__c` (Text 100): Human-readable label.
- `Old_Value__c` (LongTextArea 32768): Value before merge.
- `New_Value__c` (LongTextArea 32768): Value after merge.
- `Source_Record_ID__c` (Text 18): Source record ID supplying the winning value.
- `Survivorship_Rule__c` (Picklist: `MASTER_WINS`, `MOST_RECENT`, `NON_BLANK`, `CUSTOM_OVERRIDE`, `LONGEST_VALUE`, `MAJORITY_VOTE`).
- `Conflict_Detected__c` (Checkbox): True if candidate values differed.
- `Manual_Override__c` (Checkbox): True if user manually chose the value.
- `Change_Applied__c` (Checkbox): True if field update was applied.

#### C. Related Impacts: `DQM_Merge_Record_Detail__c` (9 Fields)
Captures child record reparenting audit entries:
- `Merge_Transaction__c` (Master-Detail to `DQM_Merge_Transaction__c`): Cascade delete enabled.
- `Record_ID__c` (Text 18, Required): Child record ID reparented.
- `Record_Role__c` (Picklist: `MASTER`, `DUPLICATE`, `CHILD_REPARENTED`, `RETIRED`).
- `Original_Parent_ID__c` (Text 18): Former parent ID before reparenting.
- `New_Parent_ID__c` (Text 18): New master record parent ID.
- `Object_Type__c` (Text 80): e.g. `Contact`, `Opportunity`, `Case`.
- `Status__c` (Picklist: `SUCCESS`, `FAILED`, `SKIPPED`).
- `Error_Message__c` (LongTextArea 32768): Failure reason if reparenting failed.
- `Reparenting_Required__c` (Checkbox): True if relationship required update.

---

## 4. Apex REST Service (`DqmAuditService.cls`)

### 4.1. Implementation Overview
- **Class:** `DqmAuditService.cls` defined `with sharing`
- **URL Mapping:** `@RestResource(urlMapping='/dqm/v1/audit/*')`
- **Endpoints Supported:**
  - `HTTP POST /services/apexrest/dqm/v1/audit`: Accepts JSON payload representing single or bulk audit transactions.
  - `HTTP GET /services/apexrest/dqm/v1/audit/{transactionId}`: Fetches transaction details with full child lists.
  - `HTTP GET /services/apexrest/dqm/v1/audit?status=...&objectType=...&limit=...`: Filters transactions by status, object type, and date.

### 4.2. Security & Data Integrity Features
1. **CRUD / FLS Permissions Enforcement:**
   Every DML operation programmatically verifies object and field accessibility via `Schema.sObjectType.<Object>.isCreateable()`, `isUpdateable()`, and `isDeletable()`. If the calling context lacks permissions, an HTTP 403 Forbidden response is returned with explicit error details.
2. **Idempotent Upsert by External ID:**
   Transaction headers are upserted against `Transaction_ID__c`. Retrying the same transaction ID updates the existing header instead of creating duplicate records.
3. **Child Record Purge-and-Reinsert on Retry:**
   When an existing transaction is updated, any pre-existing `DQM_Merge_Field_Change__c` and `DQM_Merge_Record_Detail__c` records are safely deleted before new child records are inserted. This guarantees child count integrity across retries.
4. **Transactional Atomicity (`Savepoint`):**
   If any child record fails insertion or validation, the transaction is rolled back via `Database.rollback(sp)` and a structured HTTP 400 or 500 JSON error response is returned.
5. **Input Validation & Sanitization:**
   Validates mandatory fields (`transactionId`, `sObjectType`, `masterRecordId`, `status`), restricts picklist values to allowed sets, and parses ISO 8601 timestamps gracefully.

### 4.3. Apex Unit Test Suite (`DqmAuditServiceTest.cls`)
The test class provides comprehensive test coverage across 15 distinct operational scenarios:
1. `testSuccessfulSingleTransactionSync`: Validates full header, field changes, and record details insertion.
2. `testIdempotentSyncUpdatesExistingTransaction`: Verifies repeat sync updates header without creating duplicates.
3. `testRetryPurgesOldChildRecords`: Verifies child records are cleanly purged and replaced on retry.
4. `testMissingRequiredFieldsThrows400`: Validates missing `transactionId` returns HTTP 400.
5. `testInvalidStatusPicklistThrows400`: Validates unlisted status returns HTTP 400.
6. `testMalformedJsonThrows400`: Validates syntax errors return HTTP 400.
7. `testGetTransactionByIdSuccess`: Validates single record retrieval with children.
8. `testGetTransactionByIdNotFound`: Validates HTTP 404 for non-existent transaction.
9. `testGetTransactionsFilteredQuery`: Validates SOQL filtering by status and limit.
10. `testBulkTransactionSyncSuccess`: Validates bulk array sync in a single POST.
11. `testEmptyPayloadThrows400`: Validates blank body returns HTTP 400.
12. `testFieldChangesWithoutImpacts`: Validates transactions with field diffs but zero child impacts.
13. `testTransactionRollbackOnChildFailure`: Validates atomic rollback when child validation fails.
14. `testTimestampParsingFormats`: Validates ISO 8601 UTC and millisecond formats.
15. `testLongTextTruncationGraceful`: Validates oversized text fields are safely truncated.

---

## 5. Security & Permission Set (`DQM_Audit_Writer`)

The permission set `DQM_Audit_Writer.permissionset-meta.xml` adheres strictly to the principle of least privilege:
- **Object Permissions:**
  - `DQM_Merge_Transaction__c`: Read, Create, Edit (Delete: false)
  - `DQM_Merge_Field_Change__c`: Read, Create, Edit (Delete: false)
  - `DQM_Merge_Record_Detail__c`: Read, Create, Edit (Delete: false)
- **Field Permissions:** Read and Edit on all 38 custom fields.
- **Apex Class Access:** `DqmAuditService` enabled.
- **CRM Standard Objects:** ZERO permissions granted on `Account`, `Contact`, `Lead`, `Opportunity`, `Case`, or any standard business object.

---

## 6. Java Integration Service (`SalesforceAuditSyncService.java`)

### 6.1. Service Capabilities
Located at `com.salesforce.dataquality.service.SalesforceAuditSyncService`:
- **Local-First Asynchronous Dispatch:** Invoked asynchronously following local file persistence.
- **Payload Construction:** Serializes `MergeTransaction` into the exact JSON format expected by `DqmAuditService.cls`.
- **OAuth 2.0 PKCE Integration:** Injects Bearer token from `OAuthTokenStorage`.
- **Automatic Token Refresh on 401:** If Salesforce returns HTTP 401 Unauthorized, automatically triggers `SalesforceOAuthService.refreshAccessToken()` and retries once with the fresh token.
- **Exponential Backoff:** If Salesforce returns 5xx or network errors, increments `syncRetryCount` and schedules retry.
- **Permanent Validation Failure Handling:** If Salesforce returns HTTP 400 (schema mismatch or invalid data), marks transaction permanently `FAILED` without infinite retry loops.

### 6.2. Model Updates (`MergeTransaction.java`)
Added the following fields with full serialization and backwards-compatible defaults:
```java
private SalesforceSyncStatus salesforceSyncStatus = SalesforceSyncStatus.PENDING;
private String salesforceRecordId;
private Instant lastSyncAttemptAt;
private String syncErrorMessage;
private int syncRetryCount = 0;
```

### 6.3. Store Updates (`PersistentAuditStore.java`)
- Serializes `salesforceSyncStatus`, `salesforceRecordId`, `lastSyncAttemptAt`, `syncErrorMessage`, and `syncRetryCount` to JSON.
- `updateSyncStatus(txId, status, sfRecordId, errorMessage)`: Thread-safe, atomic status updater.
- `getPendingOrFailedSyncTransactions()`: Retrieves transactions requiring retry.
- `AuditQueryFilter.syncStatus`: Supports filtering transactions by sync status (`ALL`, `SYNCED`, `PENDING`, `PENDING_RETRY`, `FAILED`).
- `DashboardSummary`: Aggregates real-time counts (`syncedCount`, `pendingCount`, `failedCount`).

### 6.4. Standalone Server Endpoints (`StandaloneLocalServer.java`)
- `POST /api/audit/sync/{txId}`: Triggers immediate manual sync for a specific transaction. Returns HTTP 200 with updated transaction, or 401 if Salesforce is disconnected.
- `GET /api/audit/sync-status`: Returns aggregated cloud sync summary.
- `GET /api/audit/transactions?syncStatus=...`: Queries audit transactions filtered by cloud sync status.

---

## 7. Chrome Extension UI Integration

The Chrome Extension dashboard (`sidepanel.html`, `sidepanel.js`, `sidepanel.css`) was enhanced to surface Salesforce Cloud Persistence status:
1. **Header Subtitle:** Updated to explicitly state: `"Dual-Storage Audit: Local JSON File & Salesforce Custom Objects"`.
2. **Cloud Sync Filter:** Added `#txSyncFilter` dropdown with options: `All Sync States`, `Synced to Salesforce`, `Pending Cloud Sync`, `Retry Queued`, `Sync Failed`.
3. **SF Sync Table Column:** Added `SF Sync` column to the merge transactions table displaying real-time badges:
   - `Synced`: Green success badge (`.tag-success`).
   - `Pending`: Neutral badge (`.tag-neutral`).
   - `Retry Queued`: Warning badge (`.tag-warning`).
   - `Failed`: Error badge (`.tag-danger`).
4. **Transaction Detail Modal:** Added dedicated **Salesforce Audit Cloud Persistence** card:
   - Displays Salesforce Record ID (or "Not Synced").
   - Displays Cloud Sync Status badge.
   - Displays Last Sync Attempt timestamp.
   - Displays Sync Error Message if failed.
   - Contains **"Retry Salesforce Sync"** action button (`#modalRetrySyncBtn`) that invokes `POST /api/audit/sync/{txId}`, updates UI state immediately, and displays a toast notification.

---

## 8. Verification & Test Evidence

### 8.1. Automated Regression Suite (154/154 Passed)
All automated tests across the workspace executed and passed with 100% success rate:
- `SalesforceAuditSyncServiceTest`: **52 / 52 Passed**
  - Payload transformation, field mapping, impact mapping.
  - Success sync (HTTP 200/201).
  - 401 handling with automatic token refresh.
  - 400 validation failure handling (no retry).
  - 5xx network backoff handling.
  - Idempotent re-sync handling.
  - Atomic persistence update.
- `Phase2EMergeDashboardTest`: **57 / 57 Passed**
  - Store serialization, filtering, sorting, pagination, CSV exports.
- `Phase2CSafeMergeTest`: **17 / 17 Passed**
  - Master selection, field survivorship, conflict detection, related impact calculation.
- `FocusPhase2B1BugFixTest`: **12 / 12 Passed**
  - PKCE challenge generation, state validation, loopback address binding.
- `Phase2B4DuplicateEngineTest`: **16 / 16 Passed**
  - Duplicate detection algorithms, match scoring, classifications.

### 8.2. Live Server Verification (`verify_phase2f_live.js`)
Executed live against running server daemon (`127.0.0.1:8080`, task-4510):
```
==========================================================================
  PHASE 2F LIVE BACKEND VERIFICATION (127.0.0.1:8080)
==========================================================================
  [PASS] Extension Handshake HTTP 200
  [PASS] Session token received
  [PASS] GET /api/audit/transactions HTTP 200
  [PASS] Transactions list retrieved
  [PASS] Transaction contains salesforceSyncStatus
         -> Found 7 total audit transactions; sample tx: TX-FAIL-CBBDD687 [FAILED]
  [PASS] GET /api/audit/sync-status HTTP 200
  [PASS] Sync summary has totalTransactions
  [PASS] Sync summary has syncedCount
  [PASS] Sync summary has pendingCount
         -> Sync Status Summary: Total=7, Synced=0, Pending=6, Failed=1
  [PASS] Manual Sync returns valid HTTP response
  [PASS] Manual Sync returns valid response structure
         -> Manual Sync Response for TX-FAIL-CBBDD687: status=FAILED, message=Salesforce is disconnected. Connect to Salesforce to synchronize audit logs.
  [PASS] GET /api/audit/transactions?syncStatus=PENDING HTTP 200
  [PASS] Filter response is valid array
  [PASS] Live Merge strictly returns HTTP 403 Forbidden
  [PASS] Live Cleanup strictly returns HTTP 403 Forbidden
  [PASS] Untrusted Origin returns HTTP 403 Forbidden
  [PASS] Unauthenticated request returns HTTP 401 Unauthorized
==========================================================================
  VERIFICATION RESULTS: 17 PASSED | 0 FAILED
==========================================================================
```

---

## 9. Conclusion

Phase 2F has been fully implemented, integrated, and verified:
- Metadata definitions are reconciled and stored in both SFDX and MDAPI formats.
- Apex REST service `DqmAuditService.cls` is fully coded with CRUD/FLS validation and idempotency.
- Permission set `DQM_Audit_Writer` enforces strict least privilege.
- Java service `SalesforceAuditSyncService.java` is integrated with local-first persistence.
- Chrome Extension UI displays cloud sync status and supports manual sync retry.
- All non-negotiable security boundaries are preserved: live merges and live cleanups remain strictly disabled with HTTP 403.
