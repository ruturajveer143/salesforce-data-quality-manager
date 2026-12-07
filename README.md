# Salesforce Data Quality Manager — Product Handover & Usability Guide

A high-performance, local-processing Salesforce Data Quality, Duplicate Detection, and Cleanup Workbench with an MV3 Chrome Extension and pure JDK 17 standalone backend.

---

## 1. Quick Start: Launch the Prototype

### Prerequisites
- Windows 11 (or macOS / Linux)
- JDK 17 LTS (installed at `C:\Program Files\Java\jdk-17` or in your `PATH`)
- Google Chrome browser

---

### Step 1: Start the Local Backend Server

Open PowerShell or Command Prompt in `C:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager\backend`:

```powershell
# Navigate to backend directory
cd C:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager\backend

# Run the pre-compiled standalone server on JDK 17
& "C:\Program Files\Java\jdk-17\bin\java.exe" -cp target/standalone-classes com.salesforce.dataquality.standalone.StandaloneLocalServer
```

*(Optional: If your `java` command is already on your system PATH, you can simply run:)*
```powershell
java -cp target/standalone-classes com.salesforce.dataquality.standalone.StandaloneLocalServer
```

#### What You Will See in the Console:
```
==========================================================================
  Salesforce Data Quality Manager Backend started on http://127.0.0.1:8080
  Status: RUNNING | Binding: 127.0.0.1 loopback only
  Configured Extension ID: ikjppnacdcbkblmpnlaeaaofmnopgbjk
  [SEC-07] User Pairing OTP: PAIR-XXXX-XXXX (5-min TTL)
==========================================================================
```
> [!NOTE]
> Keep this terminal open while testing. Note the **8-digit OTP** (e.g. `PAIR-7492-3108`). You will enter this in the Chrome Extension to approve pairing.

*(If Chrome assigns a different extension ID when you load it, simply pass your extension ID as an argument:)*
```powershell
java -cp target/standalone-classes com.salesforce.dataquality.standalone.StandaloneLocalServer <your-chrome-extension-id>
```

---

### Step 2: Load the Extension in Google Chrome

1. Open Google Chrome.
2. In the URL bar, go to `chrome://extensions/`.
3. In the top-right corner, switch the **Developer mode** toggle to **ON**.
4. In the top-left corner, click **Load unpacked**.
5. Browse to and select the folder:
   `C:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager\extension`
6. The card **"Salesforce Data Quality Manager"** will appear in your extensions list.
7. Click the **Puzzle icon** (Extensions menu) in the Chrome toolbar and pin **DQ** to your toolbar.

---

### Step 3: Pair the Extension (SEC-07 User Approval)

1. Click the **DQ** icon in your toolbar.
   - The **Salesforce Data Quality Workbench** opens in the Chrome **Side Panel**.
2. Notice the yellow banner at the top:
   > 🔒 **Local Backend Pairing Required**  
   > *To protect against unauthorized local processes, enter the One-Time Pairing Code (OTP) displayed in the backend console:*
3. Enter the active OTP from your backend terminal (e.g. `PAIR-7492-3108`).
4. Click **Pair Extension**.
5. **Success confirmation**:
   - The banner shows `Successfully paired! Session token established.` and slides closed.
   - The top header tag updates to `256-bit Active` (blue badge).
   - Your paired client secret is now securely saved in `chrome.storage.local`.

---

## 2. Verify the User Workflow (Synthetic Mock Data)

The prototype comes with built-in synthetic Salesforce records (`Account`, `Contact`, `Lead`, `Project_Milestone__c`) to test all data quality features with zero external network connectivity.

### Workflow A: Run In-Memory Scan
1. In the Side Panel:
   - **Salesforce Object**: Select `Account` (or `Contact`, `Lead`, `Project_Milestone__c`).
   - **Default Phone Region**: Select `United States / Canada (+1)`.
   - **Enforce Explicit '+'**: Leave unchecked to format standard 10-digit numbers, or check it to verify that missing country codes are flagged without guessing.
2. Click **Run In-Memory Scan**.
3. Observe the **Metrics Summary**:
   - **Scanned Records**: `5`
   - **Duplicate Clusters**: `2`
   - **Quality Issues**: `4`

---

### Workflow B: Review Duplicate Clusters & Merge Proposals
1. In the **Duplicates** tab:
   - View Cluster `DUP-CLUSTER-001` (95% Match):
     - Compares `Acme Global Solutions Inc` vs `ACME Global Solutions`.
     - Displays match reasons: *Exact cleaned phone match* and *Fuzzy name match (94.2% Jaro-Winkler)*.
     - Identifies recommended Master: `0018W000024fQoGQAU` (based on field completeness).
2. Click **Preview Merge Safety**:
   - Opens the Merge Safety Modal.
   - For standard objects (`Account`), displays: *Salesforce Native Merge (Irreversible via automated rollback; child records re-parented)*.
   - Switch object to `Project_Milestone__c` (Custom Object) and scan to verify:
     - Displays: *Attribute Consolidation (Reversible; secondary records preserved without deletion)*.
     - Confirms **Condition 3**: When archive field is null, archival update is strictly skipped without assuming `Status__c` exists.

---

### Workflow C: Review Before/After Diffs & Apply Cleanups
1. Switch to the **Quality & Diff** tab:
   - See proposed cleanups generated by the Data Quality engine:
     - Phone formatted to `+1 (555) 019-2834` (Rule: `INVALID_PHONE_FORMAT`).
     - Excess whitespace stripped from `"   cloudworks enterprise   "` to `"Cloudworks Enterprise"` (Rule: `EXCESSIVE_WHITESPACE`).
     - ALL CAPS name normalized to Title Case (Rule: `INCONSISTENT_CASING`).
2. **Selective Approval**:
   - Each row has an independent checkbox. The **"Apply Cleanups"** button is disabled until at least one change is checked.
   - Use **"Select All Cleanups"** or select individual rows.
3. Click **Apply Approved Cleanups (In-Memory)**:
   - Updates the records in JVM RAM cache.
   - Emits an operational non-PII audit log.
   - Automatically refreshes the scan metrics.

---

### Workflow D: Inspect Audit Logs & Test Compensating Reversal Preflight
1. Switch to the **Audit & Rollback** tab:
   - Notice the audit table:
     - **Storage Mode**: `HASHED` (Condition 1).
     - **Record IDs**: Formatted with version prefix (e.g. `v1:4a3b8c9d0e1f2a3b`).
     - **Customer PII**: Zero customer names, emails, or phone numbers in storage.
2. Click **Revert (Preflight)** on any cleanup row:
   - Opens the safety modal checking whether the record was modified by another user.
   - Displays critical side-effect warnings: *Salesforce updates may trigger Flows, Apex Triggers, and external webhooks*.
   - If preflight passes, allows confirming the compensating reversal.

---

## 3. Extension & Prototype Architecture

```
salesforce-data-quality-manager/
├── backend/
│   ├── src/main/java/com/salesforce/dataquality/
│   │   ├── algorithm/          # Jaro-Winkler, Levenshtein, Phone Normalizer, Email Advisor
│   │   ├── service/            # LocalPairingSecretManager (OTP), AuditSecretManager (v1: HMAC)
│   │   ├── standalone/         # StandaloneLocalServer (127.0.0.1:8080 HTTP Engine)
│   │   └── config/, controller/# Spring Boot classes (architectural reference)
│   └── target/standalone-classes/ # Pre-compiled, ready-to-run bytecode
├── extension/
│   ├── manifest.json           # Manifest V3 configuration
│   ├── scripts/background.js   # Service worker: volatile token RAM & client secret storage
│   ├── scripts/content.js      # URL pattern context detection
│   ├── popup/                  # Extension toolbar popup
│   ├── sidepanel/              # Quality Workbench UI (HTML, CSS, JS)
│   └── icons/                  # 16px, 48px, 128px assets
├── CHROME_EXTENSION_TESTING_CHECKLIST.md  # Step-by-step human QA test plan
├── PHASE1_SECURITY_REMEDIATION.md         # Threat model & adversarial test findings
└── README.md                              # This user guide
```

---

## 4. Documented Pending Limitations

1. **Spring Boot Maven Build (BLOCKED)**:
   - Full Spring Boot compilation via `.\mvnw.cmd` is blocked by missing offline starter JARs in `C:\Users\vrutu\.m2\repository` and lack of internet access to `repo.maven.apache.org`.
   - The standalone server (`StandaloneLocalServer.java`) is compiled directly on JDK 17 standard libraries and serves the exact same REST API and security contracts.
2. **Headless Sandbox Testing (NOT VERIFIED)**:
   - Automated CLI agents cannot launch interactive graphical Chrome desktop windows. Manual testing must be performed following the steps in Section 1.
3. **Live Salesforce Org Connectivity (GATED)**:
   - Intentionally gated for Phase 2. No OAuth tokens, Connected Apps, or live Salesforce org calls are present. All data is synthetic.
