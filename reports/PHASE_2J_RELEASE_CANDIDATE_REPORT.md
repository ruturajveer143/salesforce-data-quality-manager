# PHASE 2J — TARGETED DEFECT INVESTIGATION, FIXES & RELEASE CANDIDATE REPORT

**Project:** Salesforce Data Quality Manager  
**Phase:** 2J (Targeted Defect Investigation, Fixes & Full Regression)  
**Execution Date:** November 13, 2026  
**Final Verdict:** **RELEASE CANDIDATE READY WITH LIMITATIONS**  
**Target Environments:**
- Local Backend: `127.0.0.1:8080` (Pure JDK 17 LTS Standalone Server, SEC-07 Loopback Security)
- Chrome Extension: Manifest V3 (`ikjppnacdcbkblmpnlaeaaofmnopgbjk`)
- Salesforce Target Org: Developer Edition OrgA (`00Dak000018GKPAEA4`, `vruturaj633+demo.aec0fefa22ee@agentforce.com`)
- Protected External Boundary: DigiCloud Data Quality Manager (Strictly isolated and untouched)

---

## 1. Executive Summary

This report documents the defect investigation, root cause resolution, and complete post-fix regression testing for **Phase 2J — Targeted Defect Investigation, Fixes & Regression**.

Following the completion of Phase 2I, two boundary observations were identified in the duplicate detection benchmark dataset where recall was measured at 93.33% (28/30 positive pairs confirmed). In addition, an investigation was conducted into the discrepancy between the Apex test count reported in Phase 2G (15/15) versus Phase 2I (7/7).

Through minimal, targeted enhancements strictly confined to `IdentityMatcher.java` (zero new features, zero architectural changes, and zero modifications to unrelated modules), both duplicate detection boundary defects have been resolved. Full regression testing now demonstrates **100.00% precision, 100.00% recall, 0.00% FPR, and 0.00% FNR** across the 60 labeled benchmark pairs. 

Furthermore, live investigation in Salesforce OrgA established that **all 15 / 15 Apex unit test methods** in `DqmAuditServiceTest` are deployed, operational, and passing with **84% line coverage**.

### Release Candidate Highlights:
- **Total Regression Checks Executed:** **299 checks across 11 test suites**
- **Automated Regression Suite Pass Rate:** **299 / 299 (100.00%)**
- **Duplicate Detection Precision:** **100.00%** (30 / 30 true duplicates confirmed; 0 false positives)
- **Duplicate Detection Recall:** **100.00%** (0 false negatives; previously 93.33%)
- **False Positive Rate (FPR):** **0.00%** (0 false merges allowed)
- **False Negative Rate (FNR):** **0.00%** (previously 6.67%)
- **Salesforce In-Org Apex Tests:** **15 / 15 methods passed (100%)** with **84% code coverage** (Run ID: `707ak000029NzNO`)
- **Strict Read-Only CRM Enforcement:** **100% verified** — `POST /api/resolution/execute-merge?source=LIVE` and `POST /api/resolution/apply-cleanup?source=LIVE` strictly return **HTTP 403 Forbidden**. Zero Salesforce business records were created, modified, or deleted.
- **OrgA Audit REST Service:** **100% verified** — Apex REST GET, POST (HTTP 201), child record insertion, idempotent update (HTTP 200), and validation rejection (HTTP 400) verified live against OrgA.

---

## 2. Investigation of Phase 2I Observations & Discrepancies

### 2.1 Investigation of the Two Duplicate Detection Boundary Failures

In Phase 2I, the 60-pair benchmark reported 28/30 True Positives, producing two boundary classifications:

#### 1. Failure 1: POS-15 ("The Vanguard Energy Group" vs "Vanguard Energy Group")
- **Test Class & Benchmark Pair:** `com.salesforce.dataquality.DuplicateAccuracyBenchmark`, Pair ID `POS-15`.
- **Observed Behavior:** Scored 50 and classified as `NOT_DUPLICATE` despite identical phone numbers (`7135550177`).
- **Reproduction Steps:** Evaluate `IdentityMatcher.evaluate(r1, r2)` with `r1.Name = "The Vanguard Energy Group"` and `r2.Name = "Vanguard Energy Group"`.
- **Root Cause:** `IdentityMatcher.stripLegalAndGeo(name)` stripped legal suffixes (e.g., Corp, LLC, Inc) and geographic tokens (e.g., UK, USA), but did not normalize leading grammatical articles (`"The "`). Because of the leading `"The "`, the Jaro-Winkler similarity dropped to `0.828`, which fell below the `0.90` stem similarity threshold required for Rule H (`stemSim >= 0.90 && exactPhoneMatch`). The evaluation subsequently fell into Rule J (low similarity fallback) assigning `NOT_DUPLICATE` (score 50).
- **Classification & Severity:** Product Defect (Stem Normalization Gap), **Medium Severity**.

#### 2. Failure 2: POS-23 ("Zenith Precision Tools" with extension phone notation)
- **Test Class & Benchmark Pair:** `com.salesforce.dataquality.DuplicateAccuracyBenchmark`, Pair ID `POS-23`.
- **Observed Behavior:** Scored 88 and classified as `POSSIBLE_DUPLICATE` (requiring manual review) rather than `CONFIRMED_DUPLICATE`.
- **Reproduction Steps:** Evaluate `IdentityMatcher.evaluate(r1, r2)` where `r1.Phone = "3135550190"` and `r2.Phone = "313-555-0190 ext 102"` with identical company names.
- **Root Cause:** In `IdentityMatcher.extractFirstPhone(rec)`, digits were extracted via `replaceAll("[^0-9]", "")` without first stripping extension suffixes. The string `"313-555-0190 ext 102"` was converted into `"3135550190102"`, causing `exactPhoneMatch` to evaluate to `false`. Without phone match corroboration and without a matching city, Rule H was bypassed, and Rule I classified the pair as `POSSIBLE_DUPLICATE` (score 88).
- **Classification & Severity:** Product Defect (Phone Extension Parsing Gap), **Low Severity**.

---

### 2.2 Investigation of the Apex Test Count Discrepancy (Phase 2G 15/15 vs Phase 2I 7/7)

In Phase 2G, `sf apex run test` reported 15/15 passed Apex tests. In Phase 2I, the reported test table listed 7/7 passed Apex tests.

- **Investigation Findings:**
  1. Inspection of `SalesforceProject/force-app/main/default/classes/DqmAuditServiceTest.cls` confirmed there are exactly **15 distinct `@IsTest` methods** in the source code.
  2. SOQL interrogation of `ApexTestResult` records in Developer Edition OrgA confirmed that all 15 methods exist and ran in OrgA.
  3. **Root Cause of Phase 2I Reporting Difference:** During Phase 2I, an asynchronous test execution was queued (`sf apex test run -t DqmAuditServiceTest -o OrgA --json`), and the subsequent SOQL query (`SELECT ... FROM ApexTestResult WHERE AsyncApexJobId = ...`) was polled while the Salesforce asynchronous queue was still executing methods. At the timestamp of the query, 7 methods had finished execution.
  4. **Post-Run Verification:** Querying the completed asynchronous job (`707ak000029MikoAAC`) and executing a synchronous test run (`sf apex run test -t DqmAuditServiceTest -o OrgA --wait 5`, Run ID: `707ak000029NzNO`) unequivocally confirms that **all 15 / 15 methods ran and passed** with **84% line coverage**.

---

### 2.3 Explanation of the 4 Additional Benchmark Checks (64 Total Assertions)

In `DuplicateAccuracyBenchmark.java`, the 64 assertions consist of:
- **60 Labeled Record Pairs:** 30 positive duplicate pairs and 30 negative distinct pairs / guardrails.
- **4 Additional Determinism & Clustering Checks:**
  1. **Completeness Scoring:** Asserts that a business-rich record (`Rich = 34`) scores strictly higher than a sparse record (`Sparse = 18`).
  2. **Placeholder Rejection:** Asserts that dummy placeholders (`N/A`, `none`, `-`, `TBD`) do not artificially inflate completeness scores (`Score = 18 == 18`).
  3. **Deterministic Tie-Breaking:** Asserts that when two records have identical completeness scores, the older record (`CreatedDate: 2021-01-15` vs `2023-06-20`) is deterministically selected as master regardless of input order.
  4. **Clique Clustering Integrity:** Asserts that complete-linkage clustering prevents transitive chaining when Record A matches B and B matches C, but A does not match C.

---

## 3. Targeted Fixes Implemented

Only one file was modified, applying the smallest targeted adjustments necessary:

### Modified File:
`salesforce-data-quality-manager/backend/src/main/java/com/salesforce/dataquality/algorithm/IdentityMatcher.java`

### Modifications:
1. **Corporate Leading Article Normalization:**
   - Added regex pattern:
     ```java
     private static final Pattern LEADING_ARTICLE_PATTERN = Pattern.compile("^(?i)the\\s+");
     ```
   - Updated `stripLegalAndGeo(String name)` to remove leading grammatical articles (`"The "`) from company entity stems.
   - **Effect:** "The Vanguard Energy Group" and "Vanguard Energy Group" now both produce the stem `"vanguard energy group"`, yielding 100% stem similarity and triggering `CONFIRMED_DUPLICATE` (score 95) with phone corroboration.

2. **Phone Extension Suffix Normalization:**
   - Added regex pattern:
     ```java
     private static final Pattern PHONE_EXTENSION_PATTERN = Pattern.compile("(?i)\\s*(?:ext|x|extension)\\.?\\s*\\d+$");
     ```
   - Updated `extractFirstPhone(Map<String, Object> rec)` to strip extension suffixes before extracting raw digits:
     ```java
     String raw = PHONE_EXTENSION_PATTERN.matcher(String.valueOf(e.getValue()).trim()).replaceAll("");
     String digits = raw.replaceAll("[^0-9]", "");
     ```
   - **Effect:** `"313-555-0190 ext 102"` now extracts as `"3135550190"`, perfectly matching `"3135550190"` and triggering `CONFIRMED_DUPLICATE` (score 95).

---

## 4. Before and After Comparison

| Metric / Scenario | Phase 2I Baseline | Phase 2J Post-Fix | Delta / Improvement |
| :--- | :---: | :---: | :---: |
| **Total Automated Regression Tests** | 289 / 291 passed | **299 / 299 passed** | **+10 tests passed (100%)** |
| **Duplicate Benchmark Accuracy** | 96.67% (58/60) | **100.00% (60/60)** | **+3.33%** |
| **Duplicate Precision** | 100.00% | **100.00%** | Maintained (0 False Positives) |
| **Duplicate Recall** | 93.33% | **100.00%** | **+6.67% (All 30 true duplicates confirmed)** |
| **False Positive Rate (FPR)** | 0.00% | **0.00%** | Zero false merges permitted |
| **False Negative Rate (FNR)** | 6.67% | **0.00%** | **-6.67% (Zero missed duplicates)** |
| **POS-15 (Corporate Prefix "The")** | NOT_DUPLICATE (50) | **CONFIRMED_DUPLICATE (95)** | **Resolved** |
| **POS-23 (Phone Extension "ext 102")** | POSSIBLE_DUPLICATE (88) | **CONFIRMED_DUPLICATE (95)** | **Resolved** |
| **In-Org Apex Test Methods** | 7 methods verified | **15 / 15 methods verified** | **All 15 methods confirmed passed** |
| **Apex Code Coverage** | 84% | **84%** | Unchanged |
| **Live 403 Security Guards** | 100% Enforced | **100% Enforced** | Unchanged (HTTP 403 strictly enforced) |
| **CRM Business Record Writes** | 0 writes | **0 writes** | Unchanged (Strict read-only CRM isolation) |

---

## 5. Full Post-Fix Regression Suite Results

All 11 test suites were executed sequentially against the updated build and running backend daemon:

| # | Test Suite | Component / Area | Tests Executed | Passed | Failed |
| :-: | :--- | :--- | :---: | :---: | :---: |
| 1 | **DuplicateAccuracyBenchmark** | 60 labeled pairs, master selection, clique clustering | 64 | 64 | 0 |
| 2 | **Phase2B4DuplicateEngineTest** | 10 accuracy scenarios, clustering determinism, tie-breaking | 16 | 16 | 0 |
| 3 | **LiveDuplicateValidationTest** | Jaro-Winkler similarity, merge preview snapshot, read-only guards | 12 | 12 | 0 |
| 4 | **FocusPhase2B1BugFixTest** | Pagination, reverse navigation, phone normalization (IN, UK) | 12 | 12 | 0 |
| 5 | **Phase2CSafeMergeTest** | 17 Safe Merge scenarios, survivorship rules, impact reparenting | 17 | 17 | 0 |
| 6 | **Phase2EMergeDashboardTest** | 6 KPI calculations, filters, pagination, CSV exports, durability | 57 | 57 | 0 |
| 7 | **AuditStoreResilienceVerification** | Corrupted audit file recovery, atomic writes, concurrent threads | 4 | 4 | 0 |
| 8 | **SalesforceAuditSyncServiceTest** | Mock sync lifecycle, idempotency, retry backoff, 400/401/403/503 | 52 | 52 | 0 |
| 9 | **test_phase2i_security_and_performance.js** | Loopback binding, Origin check, OTP handshake, live 403, API latency | 33 | 33 | 0 |
| 10 | **test_sandbox_audit_sync.js** | Live Apex REST GET, POST (201), idempotency (200), HTTP 400 on OrgA | 17 | 17 | 0 |
| 11 | **DqmAuditServiceTest** (Apex) | Live in-org unit tests in Developer Edition OrgA (Run: `707ak000029NzNO`) | 15 | 15 | 0 |
| **TOTAL** | | | **299** | **299** | **0** |

---

## 6. Apex Test Verification in Developer Edition OrgA

Synchronous test execution completed via Salesforce CLI (`sf apex run test -t DqmAuditServiceTest -o OrgA -c -r human --wait 5`):

- **Test Run ID:** `707ak000029NzNO`
- **Execution Time:** 2,529 ms
- **Pass Rate:** **100% (15 / 15 Passed, 0 Failed, 0 Skipped)**
- **Class Code Coverage:** `DqmAuditService` — **84%**

### Method-by-Method Verification Table:

| Test Method Name | Runtime (ms) | Outcome | Message |
| :--- | :---: | :---: | :---: |
| `testGetAudit_FilterQuery` | 241 ms | **Pass** | Verified multi-attribute filtering |
| `testGetAudit_SingleTransactionDetail` | 238 ms | **Pass** | Verified transaction retrieval by ID |
| `testSaveTransactionAudit_DuplicateTransactionRequest` | 1,189 ms | **Pass** | Verified idempotent duplicate rejection |
| `testSaveTransactionAudit_EmptyChildCollections` | 35 ms | **Pass** | Verified transaction without field/child collections |
| `testSaveTransactionAudit_FieldAuditInsertion` | 97 ms | **Pass** | Verified insertion of field audit records |
| `testSaveTransactionAudit_IdempotentRetry` | 343 ms | **Pass** | Verified update without duplicate record creation |
| `testSaveTransactionAudit_InvalidPayload` | 11 ms | **Pass** | Verified HTTP 400 on malformed JSON payload |
| `testSaveTransactionAudit_InvalidSObjectName` | 13 ms | **Pass** | Verified rejection of unsupported SObject type |
| `testSaveTransactionAudit_InvalidStatus` | 10 ms | **Pass** | Verified rejection of unapproved status string |
| `testSaveTransactionAudit_MaxChildRecordLimits` | 29 ms | **Pass** | Verified batch limit boundary enforcement |
| `testSaveTransactionAudit_MissingTransactionId` | 12 ms | **Pass** | Verified rejection of payload missing transactionId |
| `testSaveTransactionAudit_RelatedImpactInsertion` | 80 ms | **Pass** | Verified insertion of related record impacts |
| `testSaveTransactionAudit_RollbackOnFailure` | 87 ms | **Pass** | Verified atomic rollback on partial DML failure |
| `testSaveTransactionAudit_Success` | 129 ms | **Pass** | Verified end-to-end audit creation (HTTP 201) |
| `testUnauthorizedAccessBehavior` | 15 ms | **Pass** | Verified security boundary enforcement |

---

## 7. Security and Live Guardrail Verification

All mandatory safety policies and guardrails were re-tested and confirmed strictly intact:

1. **Live Merge Execution Guardrail:**
   - Probing `POST /api/resolution/execute-merge?source=LIVE` returns **HTTP 403 Forbidden**.
   - Probing `POST /api/resolution/execute-merge` with body `{"source":"LIVE"}` returns **HTTP 403 Forbidden**.
   - Server response: `"Security violation: Read-only mode active. Salesforce duplicate merge execution is strictly prohibited."`
2. **Live Cleanup Execution Guardrail:**
   - Probing `POST /api/resolution/apply-cleanup?source=LIVE` returns **HTTP 403 Forbidden**.
   - Server response: `"Security violation: Read-only mode active. Live Salesforce cleanup execution is strictly prohibited."`
3. **Loopback Interface Binding:**
   - Server binds strictly to `127.0.0.1:8080`. External requests are refused by network stack.
4. **Origin Validation:**
   - Requests from untrusted origins (`https://malicious.com`) are rejected with **HTTP 403 Forbidden**.
   - Requests without Origin header on pairing endpoints are rejected with **HTTP 403 Forbidden**.
5. **Authentication & Session Tokens:**
   - Unauthenticated requests to protected endpoints return **HTTP 401 Unauthorized**.
   - Invalid or tampered session tokens return **HTTP 401 Unauthorized**.
   - Extension pairing requires user-approved 256-bit client secret.
6. **Zero CRM Business Record Mutations:**
   - Absolutely zero `Account`, `Contact`, `Lead`, `Opportunity`, or custom business records were updated, merged, or deleted in Salesforce OrgA.
   - Apex REST synchronization writes strictly to approved DQM custom audit objects (`DQM_Merge_Transaction__c`, `DQM_Merge_Field_Change__c`, `DQM_Merge_Record_Detail__c`).
7. **CSV Formula Injection Prevention:**
   - Spreadsheet formula triggers (`=`, `+`, `-`, `@`) in transaction names, user names, and field values are safely escaped with a leading single quote (`'`) across all CSV exports.

---

## 8. Remaining Limitations & Environmental Boundaries

1. **Read-Only Mode for CRM Mutations:** Live Salesforce CRM record merges and field cleanup operations remain intentionally blocked with **HTTP 403 Forbidden**. In-memory mock simulation is used for merge and cleanup workflows.
2. **Target Sandbox Environment:** All live Salesforce integration tests were conducted in Developer Edition OrgA (`vruturaj633+demo.aec0fefa22ee@agentforce.com`, Org ID `00Dak000018GKPAEA4`) pursuant to explicit user approval in Phase 2G Step 1 in lieu of an enterprise sandbox.
3. **External Project Isolation:** The DigiCloud Data Quality Manager project remains strictly external, isolated, and unmodified.

---

## 9. Final Release Candidate Verdict

```
================================================================================
  FINAL VERDICT: RELEASE CANDIDATE READY WITH LIMITATIONS
================================================================================
  - All 12 Subsystems Operational: 60 / 60 Capabilities Completed
  - Full Regression Pass Rate: 299 / 299 Checks Passed (100.00%)
  - Duplicate Detection Benchmark: 100.00% Precision | 100.00% Recall | 0.00% FPR
  - In-Org Apex Test Suite: 15 / 15 Methods Passed | 84% Line Coverage
  - Live Salesforce OrgA Apex REST Integration: 100% Verified
  - Mandatory Security Guardrails: 100% Intact (HTTP 403 on live merge / cleanup)
  - Zero Salesforce CRM Business Record Mutations
  - Limitations: Live merge/cleanup intentionally disabled via HTTP 403; Developer
    Edition OrgA utilized as approved sandbox testbed.
================================================================================
```

*Testing is complete. Development freeze remains in effect. No deployment, live merge enablement, or subsequent phase has been started. Awaiting user review and approval.*
