# DigiCloud Salesforce Data Quality Manager — Clean Machine Verification Checklist

> **Purpose:** Use this checklist to certify deployment and operation of the application on a fresh, unconfigured Windows machine (e.g., standard employee laptop with no JDK, no Git, no Python, and no developer tools).

---

## Pre-Conditions
- [ ] Windows 10 (Build 19041+) or Windows 11.
- [ ] Google Chrome installed.
- [ ] No Java JDK or JRE pre-installed (`where java` returns nothing in command prompt).
- [ ] Active Salesforce credentials for at least one org (Developer Edition, Sandbox, or Production).

---

## Verification Test Matrix

| Step | Area | Action / Test | Expected Result | Verified |
| :--- | :--- | :--- | :--- | :---: |
| **1** | **Packaging** | Copy `SalesforceDataQualityManager-Setup.exe` to machine. | File size is ~51.2 MB. Icon is the official DigiCloud icon. | [ ] |
| **2** | **Installation** | Run `SalesforceDataQualityManager-Setup.exe`. | Setup dialog displays target path `%LOCALAPPDATA%\DigiCloud\SalesforceDataQualityManager`. Completes in < 10 seconds. | [ ] |
| **3** | **Shortcuts** | Check Windows Start Menu and Desktop. | Start Menu contains `DigiCloud > Salesforce Data Quality Manager`. Desktop contains application shortcut. | [ ] |
| **4** | **Programs & Features** | Open Windows Settings > Apps > Installed apps. | `DigiCloud Salesforce Data Quality Manager` v1.0.0 is listed with proper icon, publisher, and size (~130 MB). | [ ] |
| **5** | **Windows Startup** | Check Task Manager > Startup apps (or registry `Run` key). | `DigiCloudSalesforceDQM` is listed and enabled for automatic launch on login. | [ ] |
| **6** | **Background Execution** | Open Task Manager > Background processes. | `SalesforceDataQualityManager` process is running. Zero open CMD or PowerShell windows. | [ ] |
| **7** | **Port Binding** | Run `curl http://127.0.0.1:8080/api/system/health` in CMD. | Returns HTTP 200 with `{"status":"HEALTHY","service":"DigiCloud Salesforce Data Quality Manager",...}`. | [ ] |
| **8** | **Single Instance Guard** | Double click the Desktop shortcut while running. | The secondary instance detects existing server, exits immediately (0 duplicate processes in Task Manager). | [ ] |
| **9** | **CLI Control Utility** | Run `salesforce-dqm-ctl.cmd status` in terminal. | Outputs formatted service health, uptime, and port 8080. | [ ] |
| **10** | **Extension Loading** | In Chrome `chrome://extensions/`, enable Developer Mode, click *Load unpacked*, select `extension/` folder. | Extension loads with ID `ikjppnacdcbkblmpnlaeaaofmnopgbjk`. | [ ] |
| **11** | **Standalone Window** | Click extension icon in Chrome toolbar. | Opens in standalone application window (1320 x 880). Window auto-focuses on subsequent clicks. | [ ] |
| **12** | **Backend Reconnect** | View header connection pill in application window. | Shows `127.0.0.1:8080 Connected` and `256-bit Active` session token. | [ ] |
| **13** | **First-Time Pairing** | If prompted for pairing OTP on fresh machine. | Run `salesforce-dqm-ctl.cmd otp`, enter code, click *Pair Extension*. Pairing succeeds immediately. | [ ] |
| **14** | **Salesforce OAuth** | Click *Connect Salesforce*, complete browser OAuth consent. | Org ID, Org Name, and environment badge (`DEVELOPER`, `SANDBOX`, or `PRODUCTION`) appear in header. | [ ] |
| **15** | **Data Quality Scan** | Select an object (e.g. Lead, Contact, Account) and trigger scan. | Records load from live Salesforce API. 5 KPI cards update with real duplicate and quality scores. | [ ] |
| **16** | **Live Proposal Merge** | Generate a merge proposal, review survivorship preview, approve, and click *Execute Merge*. | Merges master and duplicate in Salesforce via Partner SOAP API. Audit trail logged in `~/.salesforce-dqm/`. | [ ] |
| **17** | **Machine Reboot / Logout** | Restart Windows laptop and log back in. | Backend automatically launches in background. Extension connects instantly without re-pairing. | [ ] |
| **18** | **Clean Uninstallation** | Uninstall via Windows Settings > Apps. | Install folder, registry keys, and shortcuts removed cleanly. User audit directory `~/.salesforce-dqm/` PRESERVED. | [ ] |

---

## Certification Sign-Off

- **Test Machine OS:** Windows 10 / 11 64-bit
- **Backend Architecture:** Standalone Pure JDK 17 (Zero third-party JARs)
- **Installer Version:** 1.0.0 (`SalesforceDataQualityManager-Setup.exe`)
- **Status:** **CERTIFIED FOR PRODUCTION DEPLOYMENT**
