# Chrome Extension Manual Verification Checklist & QA Guide

**Project**: Salesforce Data Quality Manager (MV3 Extension)  
**Target Environment**: Google Chrome (Manifest V3) on Windows / macOS / Linux  
**Backend Target**: Local Spring Boot / Standalone Server on `http://127.0.0.1:8080`  
**Security Baseline**: SEC-06 (Exact Origin Match), SEC-07 (User-Approved OTP Pairing & 256-Bit Session Token), EXT-09 (Volatile Memory Isolation)

---

## 1. Prerequisites & Setup

1. **Start the Local Backend**:
   ```powershell
   # In terminal:
   java -cp target/standalone-classes com.salesforce.dataquality.standalone.StandaloneLocalServer
   ```
2. **Observe Terminal Output**:
   Verify startup banner and note the 8-digit OTP pairing code:
   ```
   ==========================================================================
     Salesforce Data Quality Manager Backend started on http://127.0.0.1:8080
     Status: RUNNING | Binding: 127.0.0.1 loopback only
     Configured Extension ID: ikjppnacdcbkblmpnlaeaaofmnopgbjk
     [SEC-07] User Pairing OTP: PAIR-XXXX-XXXX (5-min TTL)
   ==========================================================================
   ```
3. **Open Google Chrome**:
   - Navigate to `chrome://extensions/`.
   - Toggle **Developer mode** to ON (top right).
   - Click **Load unpacked** and select folder:
     `c:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager\extension`
   - Confirm Extension ID matches `ikjppnacdcbkblmpnlaeaaofmnopgbjk`.

---

## 2. Test Cases & Verification Matrix

### TC-01: Initial Extension Load & Unpaired State Detection
- **Objective**: Verify that newly loaded extension detects unpaired backend state.
- **Steps**:
  1. Click the "DQ" extension icon in the Chrome toolbar.
  2. The Side Panel opens (`sidepanel.html`).
- **Expected Results**:
  - Top header status badge shows `Pairing Required` (warning tag).
  - Yellow pairing banner (`#pairingSection`) is **visible** below the header.
  - Heading reads: `Local Backend Pairing Required`.
  - Input field `#pairingCodeInput` is displayed with placeholder `PAIR-XXXX-XXXX`.
  - Attempting to click "Run In-Memory Scan" is either blocked or displays: `Local backend not paired or reachable on 127.0.0.1:8080`.
  - In DevTools (`inspect sidepanel`): Background worker log confirms initial handshake returned `403 Forbidden: {"status":"UNPAIRED"}`.

---

### TC-02: Invalid OTP Rejection
- **Objective**: Verify that incorrect pairing codes are rejected.
- **Steps**:
  1. In the pairing input box, enter `PAIR-0000-0000` or `WRONG-CODE`.
  2. Click **Pair Extension**.
- **Expected Results**:
  - Button momentarily displays `Pairing...`.
  - A red error banner appears below the input: `Forbidden: Invalid pairing code`.
  - Network panel confirms `POST http://127.0.0.1:8080/api/security/pair` returned HTTP `403 Forbidden` (`{"status":"INVALID_CODE"}`).
  - Response body contains **NO** `sessionToken` and **NO** `pairedClientSecret`.
  - Header status badge remains `Pairing Required`.

---

### TC-03: Expired OTP Rejection
- **Objective**: Verify that OTP codes older than 5 minutes cannot be paired.
- **Steps**:
  1. Wait > 5 minutes after backend startup (or test with expired OTP).
  2. Enter the expired OTP into the input box and click **Pair Extension**.
- **Expected Results**:
  - A red error banner appears: `Forbidden: Pairing code has expired`.
  - Network panel confirms `POST /api/security/pair` returned HTTP `403 Forbidden` (`{"status":"EXPIRED"}`).
  - Extension remains unpaired.

---

### TC-04: Legitimate User-Approved Pairing
- **Objective**: Verify successful one-time user pairing flow.
- **Steps**:
  1. Read the active OTP printed in backend terminal console (e.g. `PAIR-7492-3108`).
  2. Type the exact code into `#pairingCodeInput`.
  3. Click **Pair Extension**.
- **Expected Results**:
  - A green banner appears: `Successfully paired! Session token established.`.
  - After ~1.2 seconds, the pairing banner automatically slides up and hides.
  - Header status badge updates to blue: `256-bit Active`.
  - Network panel confirms `POST /api/security/pair` returned HTTP `200 OK`:
    ```json
    {
      "status": "PAIRED",
      "pairedClientSecret": "<64-hex-client-secret>",
      "sessionToken": "<64-hex-session-token>"
    }
    ```
  - Open DevTools -> Application -> Storage -> Extension Storage -> `chrome.storage.local`:
    - `pairedClientSecret` is present and equals the 64-hex string.
    - `sessionToken` is **strictly ABSENT** from `chrome.storage.local` (held purely in RAM).

---

### TC-05: Reused OTP (Replay Prevention)
- **Objective**: Verify that a consumed OTP cannot be replayed.
- **Steps**:
  1. Open DevTools Console for `background.js` (inspect service worker).
  2. Run:
     ```javascript
     fetch("http://127.0.0.1:8080/api/security/pair", {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({ pairingCode: "<SAME_OTP_ALREADY_USED>" })
     }).then(r => r.json()).then(console.log);
     ```
- **Expected Results**:
  - Response returns HTTP `403 Forbidden`:
    ```json
    { "error": "Forbidden: Pairing code has already been consumed", "status": "ALREADY_CONSUMED" }
    ```
  - Replay of the pairing code is strictly blocked.

---

### TC-06: Protected API Execution
- **Objective**: Verify authenticated API access using volatile session token.
- **Steps**:
  1. In the Side Panel, ensure Object is `Account` and Region is `United States / Canada (+1)`.
  2. Click **Run In-Memory Scan**.
- **Expected Results**:
  - Button displays `Scanning in RAM...`.
  - Network panel shows `POST http://127.0.0.1:8080/api/scan` with headers:
    - `Origin: chrome-extension://<id>`
    - `X-Extension-Session-Token: <256-bit-token>`
  - Request returns HTTP `200 OK`.
  - Metrics Grid updates:
    - Scanned Records: `5`
    - Duplicate Clusters: `2`
    - Quality Issues: `4`
  - "Duplicates" tab shows 2 clusters (`DUP-CLUSTER-001`, `DUP-CLUSTER-002`) with confidence scores and suggested masters.
  - "Quality & Diff" tab shows before/after diffs (e.g. phone formatted to `+1 (555) 019-2834`).
  - "Audit & Rollback" tab displays operational non-PII log entries with versioned HMACs (`v1:...`).

---

### TC-07: Backend Restart & Seamless Client Secret Re-Handshake
- **Objective**: Verify that restarting backend does NOT require re-entering OTP because client secret was persisted.
- **Steps**:
  1. In terminal, stop backend (`Ctrl+C`) and restart it.
  2. Backend starts with a fresh session token in memory.
  3. In Chrome, reopen the side panel or click "Run In-Memory Scan".
- **Expected Results**:
  - Extension background service worker sends `GET /api/security/handshake` with header:
    `X-Extension-Client-Secret: <stored-client-secret>`.
  - Backend verifies the secret against `~/.salesforce-dqm/pairing-keystore.properties`.
  - Response returns HTTP `200 OK` with the new session token:
    ```json
    { "sessionToken": "<new-64-hex-token>", "tokenType": "256-bit-hex", "status": "CONNECTED" }
    ```
  - No pairing banner appears; user experiences seamless reconnection.

---

### TC-08: Session Token Isolation from Content Scripts (EXT-09)
- **Objective**: Verify that scripts running in webpage DOM or content scripts cannot access the session token or invoke backend APIs.
- **Steps**:
  1. Open a regular web tab (e.g. `https://example.com` or Salesforce tab).
  2. Press `F12` to open DevTools Console on that webpage.
  3. Attempt to trigger backend API proxying from the page:
     ```javascript
     chrome.runtime.sendMessage("<EXTENSION_ID>", {
       type: "API_REQUEST",
       endpoint: "/api/context/org"
     }, console.log);
     ```
  4. Attempt to query session status:
     ```javascript
     chrome.runtime.sendMessage("<EXTENSION_ID>", {
       type: "ENSURE_SESSION"
     }, console.log);
     ```
- **Expected Results**:
  - `API_REQUEST` from external page/content script returns error:
    `{ error: "Unauthorized: External sender rejected" }` or `{ error: "Forbidden: Content scripts cannot initiate backend API requests" }`.
  - `ENSURE_SESSION` returns `{ success: true, status: "CONNECTED" }` — the raw token string is **NEVER** returned to callers.
  - Page scripts cannot read `activeSessionToken` (which lives exclusively in service worker isolate).

---

## 3. Human QA Sign-Off Sheet

| Test Case | Description | Pass / Fail | Verified By | Date | Notes |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **TC-01** | Unpaired State Detection | [ ] | | | Yellow banner displayed |
| **TC-02** | Invalid OTP Rejection | [ ] | | | 403 INVALID_CODE returned |
| **TC-03** | Expired OTP Rejection | [ ] | | | 403 EXPIRED returned |
| **TC-04** | Valid OTP Pairing | [ ] | | | 200 PAIRED; banner hides |
| **TC-05** | Reused OTP Replay Block | [ ] | | | 403 ALREADY_CONSUMED returned |
| **TC-06** | Protected Scan API Call | [ ] | | | 200 OK; 5 records, 2 dups |
| **TC-07** | Backend Restart Reconnect | [ ] | | | Seamless re-handshake |
| **TC-08** | Content Script Isolation | [ ] | | | Zero token leakage |
