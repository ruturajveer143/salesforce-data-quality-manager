# 01 – Project Overview and Architecture

**Document Status Key:** `[IMPLEMENTED]` · `[PARTIALLY IMPLEMENTED]` · `[NOT IMPLEMENTED]` · `[NOT VERIFIED]`

---

## 1. What Salesforce Data Quality Manager (DQM) Does

Salesforce Data Quality Manager (DQM) is a **local-first Windows + Chrome Extension** workbench for analyzing Salesforce CRM records for **duplicates** and **data quality/hygiene issues** without storing customer CRM records in an external cloud server (`extension/manifest.json` L5; `backend-python/app/main.py`).

Inside the **Duplicate Detection** scope, DQM `[IMPLEMENTED]`:

1. Connects to one or more Salesforce organizations using **OAuth 2.0 Authorization Code + PKCE** (`backend-python/app/salesforce/oauth.py` L78–L219).
2. Discovers all queryable standard, custom (`__c`), and managed-package objects dynamically via Salesforce Global Describe (`backend-python/app/salesforce/record_service.py` L252–L326).
3. Inspects object schemas via Salesforce Object Describe to filter out system, audit, auto-number, and formula/calculated fields (`backend-python/app/matching/field_eligibility.py` L265–L330).
4. Lets users either run duplicate detection across **all eligible business fields** (default) or pick specific fields (standard or `__c`) to drive both SOQL fetching and matching (`extension/sidepanel/sidepanel.js` L2300–L2388).
5. Runs multi-key **candidate blocking**, **field normalization**, **exact + fuzzy rule scoring**, **complete-linkage clique clustering**, and **master record recommendation** locally in Python RAM (`backend-python/app/matching/`).
6. Displays KPI cards, paginated records, ranked duplicate groups, match explanations, and a side-by-side multi-record comparison workspace directly in Chrome (`extension/sidepanel/sidepanel.js` L3273–L4070).

> **Scope Connection Note:** Duplicate detection stops cleanly at duplicate group cards, Match Details (`POST /api/duplicates/explain`), and the Side-by-Side Comparison Workspace (`openDuplicateWorkspace`). From that workspace, clicking **Open Merge Wizard** (`#btnLaunchWizardFromWorkspace`) hands off `cluster` and field overrides into downstream **Proposal / Merge** (`backend-python/app/api/proposals.py`), **Snapshot / Recovery** (`backend-python/app/api/recovery.py`), and **Audit** (`backend-python/app/api/audit.py`) workflows, which are outside the detailed scope of this series.

---

## 2. Why Chrome Extension + Local Python Backend Architecture

| Architectural Decision | Why It Exists in This Repository | Verified Implementation |
|---|---|---|
| **Chrome Extension (Manifest V3) UI** | Runs inside the user's browser where Salesforce tabs live; detects the active Salesforce domain/object/record non-invasively from URLs and public DOM without extracting Salesforce `sid` cookies or passwords, and launches OAuth cleanly via `chrome.identity.launchWebAuthFlow`. | `[IMPLEMENTED]` `extension/scripts/content.js` L1–L235, `extension/scripts/background.js` L341–L710, L1124–L1218 |
| **Local Python FastAPI Backend (`127.0.0.1:8080`)** | Chrome extensions alone cannot host fast native fuzzy/phonetic matching libraries (`RapidFuzz`, `Jellyfish`, `phonenumbers`), hold local OS keystores, write SQLite WAL compliance databases, or survive extension service-worker sleep. Binding strictly to IPv4 loopback keeps CRM record processing on the user's machine. | `[IMPLEMENTED]` `backend-python/app/main.py` L35–L104, `backend-python/app/core/config.py` L8–L9 |
| **PyInstaller Standalone Executables** | Eliminates the older Java runtime (`backend/`, `_java_rollback`) and `.NET` host dependencies so end users install and run `SalesforceDataQualityManager.exe` and `SalesforceDataQualityManager-NativeHost.exe` with no Python, Java, or `.NET` pre-installed. | `[IMPLEMENTED]` `backend-python/SalesforceDataQualityManager.spec`, `backend-python/SalesforceDataQualityManager-NativeHost.spec`, `installer/setup_app.py` L239–L245 |

---

## 3. Why Chrome Native Messaging Is Used

In older builds, DQM required a **manual OTP pairing** flow (`pairing-keystore.properties`, `current-pairing-otp.txt`, `/api/security/pair`). Manual OTP has been **removed** (`POST /api/security/pair` returns `HTTP 410 Gone` in `backend-python/app/api/security.py` L11–L19).

Instead, **Chrome Native Messaging** (`com.digicloud.salesforce_dqm`) provides **Zero-Manual-Pairing Authentication** `[IMPLEMENTED]`:

1. Chrome itself verifies the caller extension ID (`ikjppnacdcbkblmpnlaeaaofmnopgbjk`) against `allowed_origins` in `com.digicloud.salesforce_dqm.json` before spawning `SalesforceDataQualityManager-NativeHost.exe` over OS `stdin`/`stdout` pipes (`backend-python/app/core/native_messaging.py` L56–L81).
2. `SalesforceDataQualityManager-NativeHost.exe` independently validates `sys.argv[1]` equals `chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk/`, reads the local 256-bit `bootstrapSecret` from `%USERPROFILE%\.salesforce-dqm\bootstrap-keystore.properties`, and signs a single-use HMAC-SHA256 assertion (`extensionId:timestamp:nonce`) (`backend-python/app/native_host.py` L42–L96; `backend-python/app/core/security.py` L40–L145).
3. Extension JS **never sees** `bootstrapSecret`. It receives only the 30-second ephemeral assertion and exchanges it at `POST /api/security/handshake` for an in-memory 15-minute `sessionToken`.
4. As a secondary capability, the same Native Messaging host allows the extension to check or start/stop/restart the backend process cleanly if it is offline (`backend-python/app/native_host.py` L63–L92).

---

## 4. Major Application Components & Responsibilities

| Layer | Component / Entrypoint | Responsibilities | Execution Environment |
|---|---|---|---|
| **Windows Installer & Tray** | `installer/setup_app.py`, `installer/uninstall_app.py`, `backend-python/app/tray.py`, `installer/salesforce-dqm-ctl.cmd` | Installs executables to `%LOCALAPPDATA%\DigiCloud\SalesforceDataQualityManager`, creates Start Menu/Desktop shortcuts (`--tray`), writes HKCU Startup & Chrome/Edge Native Messaging registry keys, manages Win32 system tray menu & backend start/stop/restart. | Windows OS (User session, `win32`) |
| **Native Messaging Host** | `backend-python/app/native_host.py` -> `SalesforceDataQualityManager-NativeHost.exe` | Speaks length-prefixed JSON (`<I` + UTF-8) over binary `stdin`/`stdout` with Chrome; enforces caller origin; mints HMAC bootstrap assertions; exposes backend lifecycle actions (`PING`, `BACKEND_STATUS`, `START_BACKEND`, `STOP_BACKEND`, `RESTART_BACKEND`, `SET_LOGIN_STARTUP`). | Spawned on-demand by Chrome/Edge (`stdio` child process) |
| **Local Python Backend** | `backend-python/app/main.py` -> `SalesforceDataQualityManager.exe` | Hosts FastAPI + Uvicorn HTTP API on `127.0.0.1:8080`, enforces loopback/origin/session-token middleware, manages AES-256-GCM OAuth keystore + RAM access tokens, queries Salesforce REST v60.0 APIs, executes blocking/matching/clustering, and holds short-lived scan caches. | Windows local background process (`--server-only` or `--tray`) |
| **Chrome Extension MV3** | `extension/scripts/content.js`, `extension/scripts/background.js`, `extension/popup/popup.js`, `extension/sidepanel/sidepanel.js` | `content.js` reads non-sensitive Salesforce URLs/DOM metadata; `background.js` runs auto-discovery, Native Messaging handshake, token rotation, tab tracking, `chrome.identity.launchWebAuthFlow`, and authenticated loopback API proxying; `sidepanel.js` renders the desktop popup UI (`1320×880`) and interactive comparison workspace. | Chrome / Microsoft Edge browser |
| **Salesforce Connected App & APIs** | External Salesforce Org (`login.salesforce.com` / `test.salesforce.com` + Org `instance_url`) | Authenticates user interactively via OAuth 2.0 PKCE, issues `access_token` + `refresh_token`, and serves `/services/data/v60.0/sobjects/`, `/describe`, `/query`, and `/sobjects/{type}/{id}`. | Salesforce Cloud |

---

## 5. How Salesforce OAuth Works Here

DQM implements **OAuth 2.0 Authorization Code Flow with PKCE (`S256`) as a public client** `[IMPLEMENTED]` (`backend-python/app/salesforce/oauth.py` L16–L292; `extension/scripts/background.js` L1124–L1218):

1. User supplies their Connected App Consumer Key (`clientId`) once in Settings (saved in `oauth-config.properties`).
2. `background.js` sends `POST /api/oauth/initiate` with `redirectUri = https://ikjppnacdcbkblmpnlaeaaofmnopgbjk.chromiumapp.org/`.
3. Python `SalesforceOAuthService.initiate_authorization` generates a random 64-byte `codeVerifier`, SHA-256 `codeChallenge`, and CSRF `state`, returning the Salesforce `/services/oauth2/authorize` URL.
4. `background.js` launches Chrome's isolated auth popup via `chrome.identity.launchWebAuthFlow`, extracts `code` & verifies `state`, and sends `POST /api/oauth/callback`.
5. Python exchanges `code` + `codeVerifier` at `/services/oauth2/token` (using `httpx`), extracts `orgId` and `userId` from Salesforce's `id` URL, **keeps `access_token` purely in RAM** inside `OrgAuthorization._volatile_access_token` (7200s default TTL), and **encrypts `refresh_token` with AES-256-GCM** using `oauth.masterKey` before writing `oauth-tokens.properties`.
6. On future restarts, `ensure_valid_access_token()` automatically refreshes expired RAM access tokens silently using the encrypted `refresh_token` `[IMPLEMENTED]` (`oauth.py` L221–L290).

---

## 6. High-Level Duplicate Detection Architecture Diagram

```mermaid
flowchart LR
    WIN["Windows Application & System Tray<br/>(tray.py / setup_app.py / lifecycle.py)"] -->|"Launches & monitors<br/>127.0.0.1:8080 (--server-only)"| PY["Python FastAPI Backend<br/>(app/main.py · Uvicorn)"]
    NM["Python Native Messaging Host<br/>(native_host.py · stdio)"] <-->|"4-byte len + JSON<br/>HMAC bootstrap & lifecycle"| EXT_BG["Chrome Extension Service Worker<br/>(extension/scripts/background.js)"]
    PY ---|"Reads shared bootstrapSecret<br/>bootstrap-keystore.properties"| NM
    EXT_CS["Salesforce Tab Content Script<br/>(extension/scripts/content.js)"] -->|"SF_ORG_DETECTED /<br/>SF_OBJECT_DETECTED"| EXT_BG
    EXT_UI["Chrome Extension Desktop UI<br/>(sidepanel/sidepanel.html + .js)"] <-->|"chrome.runtime.sendMessage<br/>(API_REQUEST)"| EXT_BG
    EXT_BG -->|"POST /api/security/handshake<br/>X-Extension-Session-Token + Origin"| PY
    PY <-->|"OAuth 2.0 PKCE + REST v60.0<br/>(/sobjects, /describe, /query)"| SF["Salesforce APIs & Connected App<br/>(*.salesforce.com / *.force.com)"]
    PY -->|"Global/Object Describe + SOQL"| ENG["Duplicate Detection Engine<br/>(field_eligibility · normalizers ·<br/>blocking · rapid_matcher · clustering)"]
    ENG -->|"Clusters + Master Score +<br/>Match Explanation JSON"| EXT_UI
```
