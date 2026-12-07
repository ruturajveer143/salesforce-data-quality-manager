# Salesforce Data Quality Manager — Org-Side Metadata & Setup Specification

## 1. Overview

This directory contains the production-ready Salesforce custom object metadata definitions required for org-side audit storage and transaction traceability for the **Salesforce Data Quality Manager**.

> **Note on Deployment Status:**
> In accordance with Phase 2C/2D safety constraints, these custom objects are **deployment specifications** and have **not yet been deployed to your live Salesforce Developer Org**. In Phase 2C/2D, all transactions are persisted durably on local disk (`~/.salesforce-dqm/merge-audit-history.json`). These definitions prepare the system for Phase 2E cloud synchronization.

---

## 2. Objects Included

| Custom Object | API Name | Purpose | Relationship |
|---|---|---|---|
| **DQM Merge Transaction** | `DQM_Merge_Transaction__c` | Primary operational audit log for every merge transaction. Tracks Master ID, Duplicate IDs, Status, Start/End timestamps, and duration. | Standalone Object |
| **DQM Merge Field Change** | `DQM_Merge_Field_Change__c` | Line-item field audit capturing original value, surviving value, survivorship strategy, and source record ID. | Master-Detail (`DQM_Merge_Transaction__c`) |
| **DQM Merge Record Detail** | `DQM_Merge_Record_Detail__c` | Line-item child record reparenting audit capturing child object type, record ID, original parent ID, and new parent ID. | Master-Detail (`DQM_Merge_Transaction__c`) |

---

## 3. Deployment Instructions

### Prerequisites
1. Salesforce CLI (`sf` / `sfdx`) installed on your host machine.
2. Authenticated Salesforce Developer Org or Sandbox alias (e.g. `my-dev-org`).

### Step-by-Step Deployment

```bash
# 1. Navigate to the metadata directory
cd salesforce-data-quality-manager/salesforce/metadata

# 2. Deploy using Salesforce CLI
sf project deploy start --metadata-dir . --target-org my-dev-org

# Or using classic sfdx command:
sfdx force:mdapi:deploy -d . -u my-dev-org -w 10
```

---

## 4. Required Permission Set Configuration

Once deployed, grant appropriate CRUD and FLS permissions to your Data Quality Administrators:

1. **Object Permissions:**
   - `DQM_Merge_Transaction__c`: Read, Create, Edit, View All. (Delete disabled to ensure audit immutability).
   - `DQM_Merge_Field_Change__c`: Read, Create, Edit.
   - `DQM_Merge_Record_Detail__c`: Read, Create, Edit.

2. **Field-Level Security (FLS):**
   - Grant Read & Edit access on all custom fields to `System Administrator` and `Data Quality Manager` personas.

3. **Apex Native Merge Execution (Phase 2E):**
   - Standard Salesforce Native Account merge uses Apex `Database.merge(masterRecord, duplicateRecords, allOrNone)` or the REST/SOAP Partner Merge API.
   - The user executing the merge must have **Delete** permission on secondary records and **Edit** permission on master records.
