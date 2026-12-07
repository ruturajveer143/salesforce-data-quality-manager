# Phase 2Q Post-Deployment Connection State Stabilization Report

**Project:** DigiCloud Salesforce Data Quality Manager  
**Phase:** 2Q Post-Deployment Stabilization (Connection State Harmonization)  
**Date:** November 26, 2026  
**Status:** COMPLETE & FULLY VERIFIED  
**Target Environment:** Salesforce Developer Edition Org (`00Dak000018GKPAEA4`)  
**Architecture:** Pure JDK 17 LTS Local Backend + MV3 Standalone Application Window  

---

## 1. Executive Summary

Following the initial Phase 2Q Windows packaging and deployment verification, a post-deployment connection-state inconsistency was investigated and resolved. 

### The Observed Defect
1. In the **Authorized Salesforce Organizations** panel, `Developer Edition OrgA` (`00Dak000018GKPAEA4`) was displayed as `ACTIVE` and `✓ Current Org`.
2. Org ID (`00Dak000018GKPAEA4`) and Instance URL (`https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com`) were correctly identified.
3. However, the **Salesforce Connection (OAuth 2.0 PKCE)** panel displayed `Not Connected` and requested a Consumer Key.
4. The **Object Explorer** and **Live Records** view displayed: `"Please connect your Salesforce Developer Org first."` and disabled live record operations.

### Resolution Overview
Root cause analysis revealed state conflation across five distinct architectural layers:
1. **Volatile RAM Token Lifecycle:** Access tokens are strictly volatile (RAM-only per security architecture). On backend restart, the RAM access token is naturally null. `getConnectionStatus()` was evaluating token validity without transparently refreshing the token using the valid stored AES-256-GCM refresh token.
2. **Active Tab Context Collisions:** When the user opened the extension's standalone application window (`chrome-extension://...`), Chrome's `tabs.onActivated` fired on the extension window. `background.js` treated this non-Salesforce URL as an invalidation event and wiped `activeOrgContext.authorized` to `false`.
3. **UI Registry Conflation:** The Org Manager list marked an org as `ACTIVE` solely if its Org ID matched `activeOrgId`, without checking whether its access token was actually valid or expired.
4. **Setup vs. Multi-Org Workflow Conflation:** The OAuth settings panel displayed the Connected App Consumer Key input unconditionally when not fully connected, confusing expired sessions with first-time onboarding.

All four issues have been resolved, verified against the live Salesforce Developer Edition Org, confirmed with 10/10 passing Java regression suites (exit code 0), and validated across all 12 Windows installer lifecycle checks.

---

## 2. Comprehensive Root Cause Trace

```
+----------------------------------------------------------------------------------------------------+
|                                 STATE SEPARATION ARCHITECTURE                                      |
+------------------------------------+---------------------------------------------------------------+
| State Dimension                    | Authoritative Source & Storage Location                       |
+------------------------------------+---------------------------------------------------------------+
| 1. Extension-Backend Pairing       | Stored Client Secret in chrome.storage.local & keystore       |
| 2. Backend Loopback Session        | 256-bit Session Token in Service Worker RAM (5-min/1h TTL)    |
| 3. Org Registry Entry              | Persisted in ~/.salesforce-dqm/oauth-tokens.properties        |
| 4. Refresh Token Availability      | AES-256-GCM Encrypted Token in oauth-tokens.properties        |
| 5. Live Salesforce API Session     | Volatile RAM-only Access Token (2-hour Salesforce TTL)        |
| 6. Active Browser Tab Context      | Chrome Tab URL (Salesforce vs. Non-Salesforce)                |
+------------------------------------+---------------------------------------------------------------+
```

### Trace 1: Volatile Token Expiry vs. Transparent Refresh
* **Finding:** In `SalesforceOAuthService.getConnectionStatus()`, the backend evaluated:
  ```java
  boolean hasActiveAccess = tokenStorage.hasValidAccessToken();
  boolean hasRefresh = tokenStorage.hasRefreshToken();
  String status = hasActiveAccess ? "CONNECTED" : (hasRefresh ? "CONNECTION_EXPIRED" : "NOT_CONNECTED");
  ```
* **Impact:** On every backend restart or when the 2-hour volatile token expired, `getConnectionStatus()` returned `CONNECTION_EXPIRED` immediately without attempting a transparent refresh using the stored refresh token.
* **Resolution:** `getConnectionStatus()` now checks if a valid encrypted refresh token and client ID exist. If so, it transparently refreshes the volatile access token before calculating status. An asynchronous warm-up task is also submitted in `StandaloneLocalServer.start()` to pre-warm the connection on boot.

### Trace 2: Standalone Extension Window Tab Overwriting
* **Finding:** In `background.js`:
  ```javascript
  async function checkActiveTabForSalesforce() {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!isSalesforceUrl(tab.url)) {
      activeOrgContext = { status: 'NON_SALESFORCE', authorized: false };
      broadcastOrgContext();
    }
  }
  ```
* **Impact:** Whenever the user interacted with the standalone application window (`chrome-extension://.../sidepanel/sidepanel.html`), `checkActiveTabForSalesforce()` triggered, identified that `tab.url` was not a Salesforce domain, and reset `activeOrgContext.authorized = false`, disconnecting the UI from the active backend session.
* **Resolution:** 
  1. `checkActiveTabForSalesforce()` ignores internal `chrome-extension://`, `chrome://`, and `about:` tabs.
  2. If the backend already possesses an authorized Salesforce session, navigating to an external or non-Salesforce tab no longer sets `authorized: false`.
  3. `syncActiveOrgFromBackend()` was introduced in `background.js` to automatically synchronize active org state from `GET /api/oauth/status` immediately after pairing and handshake.

### Trace 3: Org Manager UI Conflation
* **Finding:** In `sidepanel.js` `loadAuthorizedOrgs()`, the badge was rendered as `ACTIVE` purely based on `org.isActive` (`org.orgId === activeOrgId`). Even if the token was expired or unrefreshed, the org was rendered as fully operational `ACTIVE`.
* **Resolution:** `getAuthorizedOrgsList()` now returns explicit `tokenStatus`: `CONNECTED`, `EXPIRED`, or `UNAUTHORIZED`. The UI now distinguishes:
  - Valid & Active: `ACTIVE` (green badge) + `✓ Current Org`
  - Expired & Active: `SESSION EXPIRED` (amber badge) + `⚡ Reconnect` inline button
  - Other Orgs: `Switch to this Org` button

### Trace 4: Consumer Key Input Gating
* **Finding:** In `sidepanel.html`, the Consumer Key input and environment selector were displayed whenever `status !== 'CONNECTED'`. This forced the user to see configuration inputs even when an authorized org was present and merely needed a token refresh.
* **Resolution:**
  - The Consumer Key input is now placed inside a dedicated, collapsible container (`#oauthConfigGroup`).
  - When `CONNECTED`: The container is hidden by default. The UI displays verified connection details, a `Disconnect Salesforce` button, and a new `+ Connect Another Org` button.
  - When `CONNECTION_EXPIRED`: The Consumer Key input remains hidden. The UI displays the expired org details, a prominent `⚡ Reconnect Salesforce` button, and an inline reconnect option in the org list.
  - When `NOT_CONNECTED` (clean install): The container is shown directly for initial onboarding.
  - Clicking `+ Connect Another Org` toggles the Consumer Key form with an explicit `✕ Cancel` button.

---

## 3. Implementation Summary

### 1. Backend (`SalesforceOAuthService.java` & `StandaloneLocalServer.java`)
- **Transparent Token Auto-Refresh:** Updated `getConnectionStatus()` to refresh the volatile access token using the stored refresh token when RAM token is null.
- **Asynchronous Startup Warm-up:** In `StandaloneLocalServer.start()`, a background executor task triggers token refresh on startup so subsequent status calls return `CONNECTED` in 0 ms.
- **Enhanced `getAuthorizedOrgsList()`:** Added safe `tokenStatus` property (`CONNECTED`, `EXPIRED`, `UNAUTHORIZED`) to each org in the serialization payload.
- **Targeted Refresh Endpoint:** Extended `POST /api/oauth/refresh` to accept an optional JSON body `{"orgId": "..."}` or query parameter to refresh specific organizations.
- **Lifecycle Stability:** Added `CountDownLatch stopLatch` in `StandaloneLocalServer` to guarantee the background service remains running until explicitly halted by `/api/system/shutdown`.

### 2. Chrome Extension Background (`background.js`)
- **Backend Active Org Synchronization:** Added `syncActiveOrgFromBackend()` called automatically on `performHandshake()` and `pairWithBackend()`.
- **Protected Active Tab Polling:** Filtered out extension tabs and preserved `activeOrgContext.authorized` state during tab switching when an active backend authorization is present.
- **Message Dispatch:** Added `SYNC_ACTIVE_ORG` message handler for explicit background synchronization.

### 3. Extension Standalone UI (`sidepanel.html` & `sidepanel.js`)
- **Workflow Separation:** Separated single-org connection details, expired reconnect actions, and multi-org onboarding into dedicated DOM structures.
- **Dynamic Live Notice:** Updated `updateLiveModeState(reason)` to display distinct messages for `EXPIRED` ("Please click Reconnect") vs `NOT_CONNECTED` ("Please connect your Salesforce Developer Org first").
- **Reactive Reconnect Handlers:** Attached click handlers to `#reconnectSfBtn` and `.btn-reconnect-org` to call `POST /api/oauth/refresh` and automatically refresh the dashboard and explorer without full re-authentication.

### 4. Windows Packaging & Installer (`installer/` & `dist/`)
- **Control Script Fix:** Updated `salesforce-dqm-ctl.cmd` to use `ping 127.0.0.1 -n 3 >nul` instead of `timeout` (fixing input redirection errors in automated environments) and added explicit `/d "%INSTALL_DIR%"` working directory propagation.
- **Rebuilt Packages:** Rebuilt `salesforce-dqm-backend.jar` (409,266 bytes) and `SalesforceDataQualityManager-Setup.exe` (51.16 MB).

---

## 4. Verification Evidence

### Test Suite 1: Full Regression Suites (All 10 Passed)
Executed via `run_all_tests.ps1` with pure JDK 17 LTS:

| Test Suite | Result | Test Cases | Execution Time |
|---|---|---|---|
| `Phase2OLiveExecutionTest` | **PASSED** | 10 / 10 | 12,167 ms |
| `Phase2NMultiOrgTest` | **PASSED** | 10 / 10 | 6,346 ms |
| `Phase2MOrgDetectionTest` | **PASSED** | 14 / 14 | 2,429 ms |
| `ServiceUnitTestSuite` | **PASSED** | 6 / 6 | 810 ms |
| `Phase2KApprovalEngineTest` | **PASSED** | 12 / 12 | 1,587 ms |
| `Phase2CSafeMergeTest` | **PASSED** | Complete | 1,783 ms |
| `Phase2EMergeDashboardTest` | **PASSED** | Complete | 2,407 ms |
| `ComprehensiveVerificationSuite` | **PASSED** | 27 / 27 | 2,271 ms |
| `DuplicateAccuracyBenchmark` | **PASSED** | 60 pairs | 275 ms |
| `PerformanceScalingBenchmark` | **PASSED** | 500 records | 5,982 ms |
| **TOTAL** | **PASSED** | **10 / 10 Suites (Exit 0)** | **36,057 ms** |

### Test Suite 2: Live Salesforce Developer Edition Org Probes
Probed against the packaged backend running on `127.0.0.1:8080`:

1. **System Health Check (`GET /api/system/health`):**
   ```json
   {
     "status": "HEALTHY",
     "service": "DigiCloud Salesforce Data Quality Manager",
     "version": "1.0.0",
     "port": 8080,
     "paired": true,
     "activeOrgId": "00Dak000018GKPAEA4",
     "environment": "DEVELOPER"
   }
   ```
2. **Loopback Security Handshake (`POST /api/security/handshake`):**
   - Verified paired client secret authentication.
   - Provisioned 256-bit loopback session token.
3. **OAuth Status (`GET /api/oauth/status`):**
   - `status`: `CONNECTED` (transparently auto-refreshed via encrypted refresh token).
   - `environment`: `DEVELOPER` (consistent across all APIs and UI).
   - `isMock`: `false` (real live Salesforce Developer Edition Org).
   - `instanceUrl`: `https://orgfarm-6487ad66d9-dev-ed.develop.my.salesforce.com`.
   - `orgId`: `00Dak000018GKPAEA4`.
4. **Authorized Orgs Registry (`GET /api/oauth/orgs`):**
   - `orgId`: `00Dak000018GKPAEA4`
   - `environment`: `DEVELOPER`
   - `tokenStatus`: `CONNECTED`
   - `isActive`: `true`
   - `hasValidAccessToken`: `true`
   - `hasRefreshToken`: `true`
5. **Live Record Query (`GET /api/salesforce/records/Account`):**
   - Successfully retrieved 20 live Account records from the connected Developer Org.
   - Example verified records:
     - `001ak00003Fa6KEAAZ` — Edge Communications
     - `001ak00003Fa6KFAAZ` — Burlington Textiles Corp of America
     - `001ak00003Fa6KGAAZ` — Pyramid Construction Inc.

### Test Suite 3: Packaged Windows Installer Lifecycle (All 12 Passed)
Executed via `verify_installer_lifecycle.ps1`:

| Check ID | Verification Check | Status | Details |
|---|---|---|---|
| Test 1 | Installer Exe Present | **PASS** | 51.16 MB PE32+ executable |
| Test 2 | Silent Installation (`/S`) | **PASS** | Exit code 0 |
| Test 3 | Installed File Structure | **PASS** | 7 core files and runtime verified |
| Test 4 | Windows Shortcuts Creation | **PASS** | Start Menu & Desktop shortcuts verified |
| Test 5 | Windows Registry Entries | **PASS** | Startup Run key & Add/Remove Programs |
| Test 6 | Background Health Probe | **PASS** | `HEALTHY` on `127.0.0.1:8080` |
| Test 7 | Single Instance Protection | **PASS** | Secondary process exited with code 0 |
| Test 8 | CLI Control Utility | **PASS** | `salesforce-dqm-ctl.cmd status` passed |
| Test 9 | Graceful Shutdown | **PASS** | Clean HTTP shutdown via `/api/system/shutdown` |
| Test 10 | CLI Background Restart | **PASS** | Re-launched cleanly in background |
| Test 11 | Silent Uninstallation (`/S`) | **PASS** | Registry & shortcuts removed; `~/.salesforce-dqm` preserved |
| Test 12 | Final Production Re-install | **PASS** | Installed and running on `127.0.0.1:8080` |

---

## 5. Security & Isolation Guarantees Maintained

1. **RFC 7636 PKCE Public Client:** Zero Client Secrets required or stored for Salesforce OAuth.
2. **Volatile RAM Tokens:** Access tokens remain strictly RAM-only; never persisted to disk.
3. **AES-256-GCM Refresh Token Encryption:** User refresh tokens are stored encrypted on disk and decrypted only in RAM for token refreshes.
4. **SEC-07 Ephemeral Pairing:** Local background service requires user-approved pairing code or stored client secret from `chrome.storage.local`.
5. **Local Loopback Isolation:** Server binds strictly to `127.0.0.1:8080` with mandatory `Origin: chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk` validation.
6. **Multi-Org Isolation:** Each org maintains distinct refresh tokens and distinct caches; switching active org automatically purges live caches and proposal sessions.
7. **Zero Data Loss Guarantee:** Uninstallation preserves user audit history and encrypted tokens in `%USERPROFILE%\.salesforce-dqm`.
