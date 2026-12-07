# PHASE 2F — SALESFORCE AUDIT METADATA RECONCILIATION & ASSESSMENT

**Project:** Salesforce Data Quality Manager  
**Phase:** 2F — Salesforce Audit Persistence Integration  
**Date:** November 13, 2026  
**Status:** APPROVED & RECONCILED  

---

## 1. Executive Summary & Purpose

Phase 2F extends the enterprise merge architecture established in Phase 2C (Safe Merge Engine), Phase 2D (Transaction Audit Management), and Phase 2E (Merge History Dashboard) by implementing persistent Salesforce org-side audit storage.

While Phase 2D/2E successfully established durable, atomic local JSON audit storage (`~/.salesforce-dqm/merge-audit-history.json`), enterprise governance requires that all merge transactions, field survivorship decisions, and related record impacts be recorded within Salesforce itself for compliance, reporting, and security auditing.

This assessment document inspects all existing Salesforce metadata across the workspace, resolves naming discrepancies between previously referenced schemas (`DQM_Merge_Record_Detail__c` vs. `DQM_Merge_Related_Impact__c`), establishes the canonical Salesforce custom object data model, defines field-level mappings, and prepares the Salesforce DX source structure.

---

## 2. Inventory of Existing Metadata Files

A comprehensive audit of the workspace revealed two primary metadata locations:

### A. `salesforce-data-quality-manager/salesforce/metadata/` (MDAPI Format)
Contains pre-existing Metadata API definitions created during Phase 2C/2D:
- `objects/DQM_Merge_Transaction__c.object-meta.xml`: Monolithic XML defining the transaction header and 10 custom fields.
- `objects/DQM_Merge_Field_Change__c.object-meta.xml`: Monolithic XML defining line-item field changes and 9 custom fields (Master-Detail to Transaction).
- `objects/DQM_Merge_Record_Detail__c.object-meta.xml`: Monolithic XML defining child record reparenting audit entries and 7 custom fields (Master-Detail to Transaction).
- `package.xml`: Manifest referencing version 60.0, listing the three custom objects.
- `README.md`: Deployment instructions for MDAPI deployment via `sf project deploy start --metadata-dir .` or `sfdx force:mdapi:deploy`.

### B. `SalesforceProject/` (SFDX Source Format)
Contains a standard Salesforce DX project configuration:
- `sfdx-project.json`: Configured with `"path": "force-app"`, `"default": true`, and `"sourceApiVersion": "65.0"`.
- `force-app/main/default/objects/`: Currently unpopulated (contains only `.gitkeep`).
- `force-app/main/default/classes/`: Currently unpopulated.
- `force-app/main/default/permissionsets/`: Currently unpopulated.

---

## 3. Reconciliation of Object Naming Conflict

### Discrepancy Identified:
- **Disk Definition:** `salesforce/metadata/objects/DQM_Merge_Record_Detail__c.object-meta.xml` and manifest `package.xml` explicitly specify `DQM_Merge_Record_Detail__c`.
- **Phase 2E Documentation References:** Reports `PHASE_2E_IMPLEMENTATION_REPORT.md` and `PHASE_2E_UI_ACCEPTANCE_REPORT.md` referred to `DQM_Merge_Related_Impact__c`.
- **Java Model:** Backend Java model class is named `RelatedRecordImpact.java` located in package `com.salesforce.dataquality.model.impact`.

### Root Cause Analysis:
During Phase 2C/2D, the database schema was authored under the descriptive label `DQM_Merge_Record_Detail__c` to capture record-level participant details and reparented child records. Concurrently, the backend analysis service was named `RelatedRecordImpactService.java` to reflect the impact analysis algorithm. In subsequent Phase 2E documentation, authors informally referred to the third custom object as `DQM_Merge_Related_Impact__c` by conflating the Java model name with the Salesforce object name.

### Resolution & Decision:
1. **Canonical Object API Name:** **`DQM_Merge_Record_Detail__c`**
2. **Justification:**
   - Pre-existing declarative XML metadata files and `package.xml` already specify `DQM_Merge_Record_Detail__c`.
   - The label `DQM Merge Record Detail` accurately reflects the general audit purpose (capturing both duplicate record retirements and related record reparenting).
   - Retaining `DQM_Merge_Record_Detail__c` avoids introducing breaking metadata changes, prevents redundant object proliferation in subscriber orgs, and aligns with the existing package manifest.
3. **Java & Apex Alignment:**
   - The Apex REST service `DqmAuditService.cls` will map Java `RelatedRecordImpact` DTOs directly to `DQM_Merge_Record_Detail__c` records.
   - All documentation and reports are updated to standardize on `DQM_Merge_Record_Detail__c`.

---

## 4. Canonical Salesforce Data Model & Field Mapping

The resolved schema consists of one header object and two master-detail child objects.

```
       +------------------------------------+
       |     DQM_Merge_Transaction__c       |
       |  (Header / External ID: TX UUID)   |
       +-----------------+------------------+
                         | 1
                         |
         +---------------+---------------+
       * |                             * |
+--------+------------------+   +--------+------------------+
| DQM_Merge_Field_Change__c |   | DQM_Merge_Record_Detail__c |
| (Field Survivorship Diffs)|   | (Reparented Records Audit)|
+---------------------------+   +---------------------------+
```

### 4.1. Header Object: `DQM_Merge_Transaction__c`
Tracks high-level operational execution, master record, duplicate records, duration, status, and synchronization idempotency.

| Field API Name | Data Type | Properties | Description | Java Model Mapping |
|---|---|---|---|---|
| `Transaction_ID__c` | Text(64) | External ID, Unique, Required | UUID generated by DQM backend (`TX-...`) | `transactionId` |
| `Object_API_Name__c` | Text(80) | Required | Target Salesforce Object (e.g., `Account`) | `sObjectType` |
| `Master_Record_ID__c` | Text(18) | Required | 15/18-char Salesforce ID of surviving master | `masterRecordId` |
| `Master_Record_Name__c` | Text(255) | Optional | Human-readable name of master record | `masterRecordName` |
| `Duplicate_Record_IDs__c` | LongTextArea(32768) | Optional | Comma-separated list of merged duplicate IDs | `duplicateRecordIds` (joined) |
| `Duplicate_Record_Count__c` | Number(6,0) | Optional | Count of merged duplicate records | `duplicateRecordIds.size()` |
| `Executed_By__c` | Text(100) | Optional | User identity who triggered the merge | `executedBy` |
| `Started_At__c` | DateTime | Optional | Timestamp when merge execution commenced | `startedAt` |
| `Completed_At__c` | DateTime | Optional | Timestamp when merge execution completed | `completedAt` |
| `Duration_Ms__c` | Number(18,0) | Optional | Total execution duration in milliseconds | `durationMs` |
| `Status__c` | Picklist | Restricted, Required | Values: `SUCCESS`, `FAILED`, `PARTIALLY_COMPLETED`, `CANCELLED` | `status` |
| `Total_Records_Processed__c`| Number(6,0) | Optional | Total records processed (1 + duplicates) | `totalRecordsProcessed` |
| `Successful_Operations__c` | Number(6,0) | Optional | Count of successful child/field operations | `successfulOperations` |
| `Failed_Operations__c` | Number(6,0) | Optional | Count of failed child/field operations | `failedOperations` |
| `Summary__c` | LongTextArea(32768) | Optional | Human-readable summary of merge results | `summary` |
| `Error_Details__c` | LongTextArea(32768) | Optional | Detailed error stack traces or validation logs | `errorDetails` |
| `Is_Mock__c` | Checkbox | Default: False | Flags whether transaction was mock/dry-run | `mock` |
| `Storage_Source__c` | Text(50) | Optional | Source identifier (e.g., `LOCAL_SYNC`, `DIRECT`) | `source` |
| `Idempotency_Key__c` | Text(64) | Optional | Secondary cryptographic verification key | SHA-256 hash or TxID |

### 4.2. Child Object: `DQM_Merge_Field_Change__c`
Stores granular field-level survivorship decisions, old values, new surviving values, and rule attribution.

| Field API Name | Data Type | Properties | Description | Java Model Mapping |
|---|---|---|---|---|
| `Merge_Transaction__c` | MasterDetail | Required, Order 0 | Parent `DQM_Merge_Transaction__c` | Parent link |
| `Record_ID__c` | Text(18) | Required | Salesforce ID of record updated | `recordId` |
| `Field_API_Name__c` | Text(80) | Required | API name of field (e.g., `BillingCity`) | `fieldApiName` |
| `Field_Label__c` | Text(100) | Optional | Human-readable label of field | `fieldLabel` |
| `Old_Value__c` | LongTextArea(32768) | Optional | Field value prior to merge | `oldValue` |
| `New_Value__c` | LongTextArea(32768) | Optional | Surviving field value applied to master | `newValue` |
| `Source_Record_ID__c` | Text(18) | Optional | Record ID supplying surviving value | `sourceRecordId` |
| `Survivorship_Strategy__c` | Text(50) | Optional | Strategy evaluated (e.g. `MOST_RECENT`) | `survivorshipStrategy` |
| `Status__c` | Text(30) | Required | Status (`APPLIED`, `SKIPPED`, `FAILED`) | `status` |
| `Error_Message__c` | LongTextArea(32768) | Optional | Error details if field assignment failed | `errorMessage` |

### 4.3. Child Object: `DQM_Merge_Record_Detail__c`
Stores related child record reparenting audit details (Contacts, Opportunities, Cases, Tasks).

| Field API Name | Data Type | Properties | Description | Java Model Mapping |
|---|---|---|---|---|
| `Merge_Transaction__c` | MasterDetail | Required, Order 0 | Parent `DQM_Merge_Transaction__c` | Parent link |
| `Related_Object_API_Name__c` | Text(80) | Required | Child object name (e.g., `Contact`) | `relatedObjectApiName` |
| `Related_Record_ID__c` | Text(18) | Required | Salesforce ID of impacted child record | `childRecordId` |
| `Child_Record_Name__c` | Text(255) | Optional | Human-readable name of child record | `childRecordName` |
| `Original_Parent_ID__c` | Text(18) | Optional | Prior parent record ID | `originalParentId` |
| `New_Parent_ID__c` | Text(18) | Optional | Surviving master record ID | `newParentId` |
| `Status__c` | Text(30) | Required | Status (`REPARENTED`, `PRESERVED`, `FAILED`)| `status` |
| `Execution_Mode__c` | Text(30) | Default: `SIMULATED` | Indicates simulation vs native reparenting | `"SIMULATED"` |
| `Error_Details__c` | LongTextArea(32768) | Optional | Error message if child reparenting failed | `errorDetails` |

---

## 5. Security & Relationship Model

1. **Master-Detail Cascade:**
   - Both `DQM_Merge_Field_Change__c` and `DQM_Merge_Record_Detail__c` are defined as Master-Detail children with `relationshipOrder = 0`.
   - In accordance with Salesforce Metadata API standards, both child objects specify `<sharingModel>ControlledByParent</sharingModel>`.
   - Deletion of an audit transaction automatically cascades to all associated field changes and record details, ensuring database referential integrity.
2. **Audit Immutability:**
   - Dedicated permission set `DQM_Audit_Writer` will grant **Create, Read, Edit** on `DQM_Merge_Transaction__c` and children, but **Delete** permission is strictly excluded.
   - Field-Level Security restricts write access to the integration user only.
3. **Idempotency Strategy:**
   - `Transaction_ID__c` is marked as `externalId="true"` and `unique="true"` on `DQM_Merge_Transaction__c`.
   - The Apex REST service `DqmAuditService` performs atomic upsert matching on `Transaction_ID__c`, guaranteeing that repeated network deliveries or retries never create duplicate headers.

---

## 6. Implementation Architecture

To support both modern Salesforce DX (`sf project deploy start`) and classic MDAPI deployment (`sf project deploy start --metadata-dir`), the metadata will be maintained in both:
1. `SalesforceProject/force-app/main/default/objects/`: Decomposed SFDX source format.
2. `salesforce-data-quality-manager/salesforce/metadata/objects/`: Monolithic MDAPI format.

Furthermore:
- Apex REST Service: `SalesforceProject/force-app/main/default/classes/DqmAuditService.cls`
- Apex Unit Tests: `SalesforceProject/force-app/main/default/classes/DqmAuditServiceTest.cls`
- Permission Set: `SalesforceProject/force-app/main/default/permissionsets/DQM_Audit_Writer.permissionset-meta.xml`

---

## 7. Conclusion & Next Steps

Metadata reconciliation is complete. The canonical schema is officially confirmed as `DQM_Merge_Transaction__c`, `DQM_Merge_Field_Change__c`, and `DQM_Merge_Record_Detail__c`.

We proceed immediately to Step 2: Implementation of the Apex REST Service, Unit Test Suite, and Permission Set.
