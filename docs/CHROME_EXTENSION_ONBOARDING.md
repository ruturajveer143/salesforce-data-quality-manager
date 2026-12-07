# DigiCloud Salesforce Data Quality Manager — Chrome Extension Onboarding

> **Overview:** Step-by-step onboarding guide for installing, pairing, and operating the Chrome Extension on a new workstation.

---

## 1. Extension Loading in Chrome Developer Mode

The Chrome Extension is built on Manifest V3 and runs locally without cloud dependencies.

### Step-by-step Installation:
1. Open Google Chrome.
2. In the Chrome address bar, navigate to:
   ```
   chrome://extensions/
   ```
3. Enable **Developer mode** using the toggle switch in the top-right corner.
4. Click the **Load unpacked** button in the top-left toolbar.
5. In the file picker dialog, navigate to the extension directory:
   ```
   <WORKSPACE_OR_INSTALL_DIR>\salesforce-data-quality-manager\extension
   ```
   *(Select the folder containing `manifest.json`).*
6. Click **Select Folder**.
7. The extension card will appear:
   - **Name:** *Salesforce Data Quality Manager*
   - **Version:** *2.10*
   - **ID:** `ikjppnacdcbkblmpnlaeaaofmnopgbjk`
8. *(Recommended)* Click the Chrome **Extensions puzzle icon** in the browser toolbar, then click the **Pin** icon next to *Salesforce Data Quality Manager* for quick one-click access.

---

## 2. Extension Connection States & UI Indicators

When you launch the extension (by clicking its toolbar icon), it opens in a modern standalone popup window (1320 x 880). The extension communicates with the local backend on `127.0.0.1:8080`.

The application communicates its state via clear visual indicators in the top header and status pills:

### State 1: Backend Offline (`127.0.0.1:8080 Offline`)
- **Visual Indicator:** Amber/Red pill in the header displaying `127.0.0.1:8080 Offline` and `Disconnected`.
- **Cause:** The backend service has not been started, or was stopped.
- **Remedy:** Launch the backend using the Desktop shortcut, Start Menu shortcut, or run:
  ```cmd
  %LOCALAPPDATA%\DigiCloud\SalesforceDataQualityManager\salesforce-dqm-ctl.cmd start
  ```
  The extension will detect the backend and reconnect automatically within 2 seconds.

### State 2: Backend Running, First-Time Pairing Required (`Pairing Required`)
- **Visual Indicator:** Blue pill displaying `Pairing Required`. The pairing section appears at the top of the window.
- **Cause:** This is a fresh laptop installation where the extension has not yet exchanged secrets with the local backend.
- **How to Pair:**
  1. Retrieve the active One-Time Pairing Code (OTP) by running:
     ```cmd
     %LOCALAPPDATA%\DigiCloud\SalesforceDataQualityManager\salesforce-dqm-ctl.cmd otp
     ```
     *(Or check `%USERPROFILE%\.salesforce-dqm\current-pairing-otp.txt`)*
  2. Enter the code (e.g., `PAIR-6686-2949`) into the **Pairing Code** field in the extension window.
  3. Click **Pair Extension**.
  4. The backend verifies the code, consumes it immediately to prevent replay, generates an AES-256 paired client secret, and establishes a 256-bit volatile session token.
  5. The pairing panel disappears and will never prompt again on this machine.

### State 3: Backend Connected & Ready (`256-bit Active`)
- **Visual Indicator:** Emerald green badge `256-bit Active` and `127.0.0.1:8080 Connected`.
- **Cause:** Secure loopback communication is established with 0 local process spoofing risk.

### State 4: Salesforce Org Connected (`Connected Org: Developer Edition OrgA`)
- **Visual Indicator:** The header displays the active org name and environment badge (e.g., `DEVELOPER` in emerald or `SANDBOX` in cyan).
- **Cause:** The backend has automatically reconnected to the existing authorized Salesforce org using stored encrypted refresh tokens.

---

## 3. First-Time Salesforce OAuth Connection

If connecting to Salesforce for the first time:
1. Log into your Salesforce Org (Production, Sandbox, or Developer Edition) in another Chrome tab.
2. In the Salesforce Data Quality Manager application window, click the **Connect Salesforce** button (or navigate to **Settings / Orgs**).
3. The application initiates an OAuth 2.0 PKCE (Proof Key for Code Exchange) authorization flow.
4. Authorize access in the Salesforce consent screen.
5. Upon successful authorization:
   - The refresh token is encrypted with **AES-256-GCM** using a local OS machine key and stored in `~/.salesforce-dqm/oauth-tokens.enc`.
   - Access tokens remain volatile in RAM and are auto-refreshed as needed.
   - The dashboard immediately populates with live Salesforce records, duplicate detection metrics, and Data Quality Intelligence scores.

---

## 4. Multi-Org Support & Automatic Switching

- The backend supports multiple connected Salesforce orgs simultaneously (Production, Sandbox, Developer Edition).
- When you switch active Salesforce tabs in Chrome, the extension automatically detects the active org hostname and switches contexts cleanly.
- **Token Isolation Guarantee:** Tokens, cached records, and execution proposals are strictly segregated by verified 18-character Salesforce Org ID. A token from Org A is never transmitted to Org B under any circumstance.

---

## 5. Security & Isolation Architecture

1. **Loopback Isolation:** The backend binds strictly to `127.0.0.1:8080`. External machines cannot connect.
2. **Local Process Origin Spoofing Protection (SEC-07):** Even if an unprivileged local process forges an `Origin: chrome-extension://...` header, it cannot execute API operations without the persistent paired client secret.
3. **Approval-Gated Live Execution (Phase 2O):** All Salesforce merge operations and data cleanups require explicit user proposal generation and approval before execution. Direct unapproved modifications return HTTP 403 Forbidden.
4. **Permanent Audit Trail:** Every field survivorship decision, child reparenting action, and Salesforce merge response is immutably logged in `~/.salesforce-dqm/merge-audit-history.json`.
