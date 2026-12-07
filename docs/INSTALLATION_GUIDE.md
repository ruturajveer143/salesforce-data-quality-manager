# DigiCloud Salesforce Data Quality Manager — Windows Installation Guide

> **Target Audience:** System Administrators, Salesforce Engineers, and End Users deploying the application on standard Windows 10/11 laptops.  
> **Prerequisites:** **Zero (0).** No JDK, JRE, Maven, Git, or administrative/elevated privileges are required.

---

## 1. Overview & Architecture

The **DigiCloud Salesforce Data Quality Manager** utilizes a secure local-first architecture:
```
+---------------------------------------+
|   Google Chrome Extension (UI)        |
|   (Popup Window / Side Panel)         |
+---------------------------------------+
                   |
     Loopback HTTP (127.0.0.1:8080)
     256-Bit Ephemeral Session Token
     SEC-07 Paired Client Secret
                   v
+---------------------------------------+
|   Local Standalone Java Backend       |
|   Bundled Stripped JDK 17 Runtime     |
|   (Runs Windowless in Background)     |
+---------------------------------------+
                   |
     HTTPS / OAuth 2.0 PKCE / SOAP
                   v
+---------------------------------------+
|   Salesforce Platform                 |
|   (Production / Sandbox / Dev Edition)|
+---------------------------------------+
```

The application is distributed as a single, self-contained Windows Installer:
- **Installer Executable:** `SalesforceDataQualityManager-Setup.exe` (~51.2 MB)
- **Bundled Runtime:** Custom stripped JDK 17 LTS JRE embedded directly in the package.
- **Default Installation Path:** `%LOCALAPPDATA%\DigiCloud\SalesforceDataQualityManager`
- **Security Envelope:** Binds strictly to `127.0.0.1:8080`. Never opens public network ports.

---

## 2. Standard Interactive Installation

1. Download or copy `SalesforceDataQualityManager-Setup.exe` to the target laptop.
2. Double-click `SalesforceDataQualityManager-Setup.exe`.
3. In the setup welcome dialog, review the target installation path:
   ```
   C:\Users\<YourUsername>\AppData\Local\DigiCloud\SalesforceDataQualityManager
   ```
4. Click **OK** to begin installation.
5. The installer will automatically:
   - Gracefully shut down any previous version running on port 8080.
   - Extract the application launcher, bundled Java runtime, backend JAR, and configuration.
   - Create a **Start Menu shortcut** under `DigiCloud > Salesforce Data Quality Manager`.
   - Create a **Desktop shortcut** named `Salesforce Data Quality Manager`.
   - Register automatic background startup in Windows Registry (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`).
   - Register the application in Windows **Programs & Features** (Add/Remove Programs).
   - Launch the backend invisibly in the background.
6. A confirmation dialog will appear:
   > *"DigiCloud Salesforce Data Quality Manager has been successfully installed! The backend is running invisibly in the background on 127.0.0.1:8080."*
7. Click **OK**. The backend is active and ready for the Chrome Extension.

---

## 3. Silent & Enterprise Unattended Installation

For automated enterprise deployments (e.g., Microsoft Intune, SCCM, PowerShell automation scripts):

### Silent Install
Run from PowerShell or Command Prompt:
```powershell
.\SalesforceDataQualityManager-Setup.exe /S
```

### Custom Installation Directory
To specify an alternate target directory:
```powershell
.\SalesforceDataQualityManager-Setup.exe /S /D="C:\CustomApps\SalesforceDQM"
```

### Optional Deployment Flags
- `/S` or `/quiet` — Run completely silently without GUI dialogs or user prompts.
- `/NOSTARTUP` — Skip creating the Windows Login auto-launch registry entry.
- `/NORUN` — Install files and shortcuts without automatically launching the background backend process immediately.

---

## 4. Background Service & Process Management

The backend runs invisibly with zero console window. It includes a built-in Command-Line Control Utility located in the installation folder:
```
%LOCALAPPDATA%\DigiCloud\SalesforceDataQualityManager\salesforce-dqm-ctl.cmd
```

### Checking Status
```cmd
salesforce-dqm-ctl.cmd status
```
*Output Example:*
```
Checking Salesforce Data Quality Manager status on 127.0.0.1:8080...
Status:         HEALTHY
Service:        DigiCloud Salesforce Data Quality Manager
Version:        1.0.0
Port:           8080
Uptime:         342 seconds
Paired:         True
Active Org:     00Dak000018GKPAEA4
Environment:    DEVELOPER
```

### Stopping Backend
```cmd
salesforce-dqm-ctl.cmd stop
```
*Sends graceful HTTP POST to `/api/system/shutdown`, cleanly flushing audit buffers and closing ports.*

### Starting Backend
```cmd
salesforce-dqm-ctl.cmd start
```
*Checks if an instance is already running to prevent duplicates, then launches windowless in the background.*

### Restarting Backend
```cmd
salesforce-dqm-ctl.cmd restart
```

### Retrieving First-Time Pairing Code
If setting up a brand-new laptop without existing credentials:
```cmd
salesforce-dqm-ctl.cmd otp
```
*Displays the active 5-minute One-Time Pairing Code (OTP) to enter into the Chrome Extension.*

---

## 5. Clean Uninstallation & Data Protection Guarantee

The application supports clean uninstallation via Windows standard mechanisms:

### Interactive Uninstall
1. Open Windows **Settings** > **Apps** > **Installed apps** (or **Control Panel** > **Programs and Features**).
2. Locate **DigiCloud Salesforce Data Quality Manager**.
3. Click **Uninstall**.
4. Confirm the prompt.

### Silent Uninstall
```powershell
& "$env:LOCALAPPDATA\DigiCloud\SalesforceDataQualityManager\uninstall.exe" /S
```

### What Gets Removed:
- All program binaries, bundled Java runtime, JAR files, and launcher configurations in `%LOCALAPPDATA%\DigiCloud\SalesforceDataQualityManager`.
- Start Menu shortcuts and folder.
- Desktop shortcut.
- Windows Startup registry entries (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`).
- Add/Remove Programs registry keys.

### Compliance & Data Safety Guarantee (Zero Data Loss):
To ensure strict regulatory compliance and prevent accidental audit loss, the uninstaller **strictly preserves** the user data directory:
```
%USERPROFILE%\.salesforce-dqm\
```
Containing:
- `merge-audit-history.json` — Immutable compliance audit logs of all past merges and field survivorship selections.
- `pairing-keystore.properties` — Established client secrets.
- `oauth-tokens.enc` — AES-256-GCM encrypted Salesforce OAuth refresh tokens.

If you reinstall the application in the future, your audit history and authorized Salesforce org connections will automatically resume without requiring re-pairing or re-authentication.
