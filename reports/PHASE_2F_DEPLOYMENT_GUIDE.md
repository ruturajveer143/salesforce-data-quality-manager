# PHASE 2F — SALESFORCE AUDIT PERSISTENCE DEPLOYMENT GUIDE

**Project:** Salesforce Data Quality Manager  
**Phase:** 2F — Salesforce Audit Persistence Integration  
**Date:** November 13, 2026  
**Status:** READY FOR OPERATOR DEPLOYMENT  

> [!IMPORTANT]
> In accordance with non-negotiable project security rules, automated deployment to live Salesforce orgs is **NOT** performed by automated scripts. This guide provides exact, copy-pasteable CLI commands and procedures for an authorized Salesforce Administrator or Operator to deploy the Phase 2F metadata and Apex code.

---

## 1. Prerequisites & Environment Check

Before initiating deployment, verify the following prerequisites on your administrative workstation:

1. **Salesforce CLI Installed:**
   ```bash
   sf --version
   # Expected: @salesforce/cli/2.x or higher
   ```
2. **Authorized Salesforce Target Org:**
   Authenticate to your target Salesforce sandbox, scratch org, or Developer Edition:
   ```bash
   sf org login web --alias dqm-target-org
   # Or verify active connections:
   sf org list
   ```
3. **Required Administrative Permissions:**
   The deploying user must have **System Administrator** or **Customize Application** permissions in the target org to create custom objects, custom fields, Apex classes, and permission sets.

---

## 2. Source Packages Available for Deployment

The workspace contains two equivalent formats ready for deployment:

| Format | Directory Path | Best Suited For |
|---|---|---|
| **Salesforce DX (SFDX)** | `SalesforceProject/force-app` | Modern CI/CD pipelines, VS Code, Scratch Orgs, Source Tracking |
| **Metadata API (MDAPI)** | `salesforce-data-quality-manager/salesforce/metadata` | Traditional deployments, Change Sets, Ant Migration Tool |

Both formats include identical metadata definitions:
- 3 Custom Objects: `DQM_Merge_Transaction__c`, `DQM_Merge_Field_Change__c`, `DQM_Merge_Record_Detail__c`
- 38 Custom Fields across the 3 objects
- 1 Apex REST Service: `DqmAuditService.cls`
- 1 Apex Unit Test Suite: `DqmAuditServiceTest.cls`
- 1 Permission Set: `DQM_Audit_Writer`
- 1 Deployment Manifest: `package.xml`

---

## 3. Step-by-Step Deployment Instructions

### Option A: Deploying via Salesforce DX (Recommended)

1. Open PowerShell or Terminal and navigate to `SalesforceProject/`:
   ```powershell
   cd C:\Users\vrutu\Downloads\Workspace\SalesforceProject
   ```

2. Validate the deployment in check-only / dry-run mode:
   ```powershell
   sf project deploy validate --target-org dqm-target-org
   ```

3. Execute the live deployment:
   ```powershell
   sf project deploy start --target-org dqm-target-org
   ```

4. Verify deployment output confirms successful creation of:
   - `CustomObject: DQM_Merge_Transaction__c`
   - `CustomObject: DQM_Merge_Field_Change__c`
   - `CustomObject: DQM_Merge_Record_Detail__c`
   - `ApexClass: DqmAuditService`
   - `ApexClass: DqmAuditServiceTest`
   - `PermissionSet: DQM_Audit_Writer`

---

### Option B: Deploying via Metadata API (MDAPI)

1. Open PowerShell or Terminal and navigate to `salesforce-data-quality-manager/salesforce/metadata`:
   ```powershell
   cd C:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager\salesforce\metadata
   ```

2. Deploy using the metadata manifest:
   ```powershell
   sf project deploy start --metadata-dir . --target-org dqm-target-org
   ```

---

## 4. Post-Deployment Configuration

### Step 1: Assign the Permission Set

Assign the `DQM_Audit_Writer` permission set to the Salesforce user account whose credentials are used by the Chrome Extension / Java Backend:

```powershell
sf org assign permset --name DQM_Audit_Writer --target-org dqm-target-org
```

To assign the permission set to a specific integration user:
```powershell
sf org assign permset --name DQM_Audit_Writer --on-behalf-of <username_or_user_id> --target-org dqm-target-org
```

---

### Step 2: Execute Apex Unit Tests in Target Org

Execute the unit test suite in the target org to verify org-side execution, sharing rules, and code coverage:

```powershell
sf apex run test --class-names DqmAuditServiceTest --result-format human --code-coverage --target-org dqm-target-org
```

**Expected Outcome:**
- **Pass Rate:** 15 / 15 test methods passing (100%).
- **Code Coverage:** > 90% across `DqmAuditService.cls`.

---

### Step 3: Verify Apex REST Endpoint Accessibility

Verify that the REST resource is mapped and reachable.

1. Query the endpoint using the Salesforce CLI:
   ```powershell
   sf api request rest "/services/apexrest/dqm/v1/audit" --target-org dqm-target-org
   ```
2. **Expected Response:**
   ```json
   {
     "success": true,
     "total": 0,
     "transactions": []
   }
   ```

---

## 5. End-to-End Operational Verification

Once deployed to the Salesforce org:

1. **Start Backend & Chrome Extension:**
   Ensure the local backend is running on `127.0.0.1:8080` and the Chrome Extension is loaded.
2. **Authorize Salesforce Connection:**
   In the extension sidepanel, click **"Connect to Salesforce"** and complete OAuth login for the target org.
3. **Execute a Safe Merge Operation:**
   Perform a merge proposal in the extension interface.
4. **Inspect Local-First Persistence:**
   Verify `~/.salesforce-dqm/merge-audit-history.json` contains the new transaction.
5. **Verify Cloud Synchronization:**
   - The transaction should automatically synchronize to Salesforce.
   - In the **Merge History Dashboard**, the transaction table `SF Sync` column will display `Synced` in green.
   - Click the transaction to open the detail modal. Verify the **Salesforce Audit Cloud Persistence** card displays the 18-character Salesforce record ID (e.g. `a00...`).
6. **Query Salesforce Directly:**
   ```powershell
   sf data query --query "SELECT Id, Transaction_ID__c, Object_API_Name__c, Master_Record_ID__c, Status__c, Started_At__c FROM DQM_Merge_Transaction__c ORDER BY CreatedDate DESC LIMIT 5" --target-org dqm-target-org
   ```

---

## 6. Rollback & Uninstallation Procedures

If you ever need to remove the DQM audit metadata from a target org:

> [!CAUTION]
> Deleting custom objects will permanently purge all recorded audit history stored within Salesforce. Ensure your local `~/.salesforce-dqm/merge-audit-history.json` file is securely backed up before initiating rollback.

1. **Delete Custom Objects and Apex Classes:**
   Create a temporary `destructiveChanges.xml` file:
   ```xml
   <?xml version="1.0" encoding="UTF-8"?>
   <Package xmlns="http://soap.sforce.com/2006/04/metadata">
       <types>
           <members>DQM_Audit_Writer</members>
           <name>PermissionSet</name>
       </types>
       <types>
           <members>DqmAuditService</members>
           <members>DqmAuditServiceTest</members>
           <name>ApexClass</name>
       </types>
       <types>
           <members>DQM_Merge_Record_Detail__c</members>
           <members>DQM_Merge_Field_Change__c</members>
           <members>DQM_Merge_Transaction__c</members>
           <name>CustomObject</name>
       </types>
       <version>65.0</version>
   </Package>
   ```

2. **Execute Destructive Deployment:**
   ```powershell
   sf project deploy start --manifest destructiveChanges.xml --target-org dqm-target-org --post-destructive-changes destructiveChanges.xml
   ```

3. **Confirm Local Durability:**
   Verify that `~/.salesforce-dqm/merge-audit-history.json` remains intact and fully queryable by the local backend and Chrome Extension dashboard.
