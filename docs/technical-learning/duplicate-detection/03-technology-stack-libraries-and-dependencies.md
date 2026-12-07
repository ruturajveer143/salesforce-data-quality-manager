# 03 – Technology Stack, Libraries and Dependencies

All technologies and versions below were **directly inspected** from project manifests (`backend-python/requirements.txt`, `extension/manifest.json`, `backend-python/*.spec`, `installer/*.py`, `installer/*.ps1`) and verified in the local Python/Node environment (`python -m pip list`, `node --version`).

> **Important Manifest Observations:**
> - **No `pyproject.toml`** exists in the repository (`[NOT IMPLEMENTED]` — dependencies are declared in `backend-python/requirements.txt`).
> - **No `package.json`** exists in the repository (`[NOT IMPLEMENTED]` — the Chrome extension uses zero npm runtime dependencies, and end-to-end UI verification scripts in `reports/*.mjs` use built-in Node.js `fetch` + `WebSocket` against Chrome DevTools Protocol rather than Playwright).
> - **Legacy `backend/` directory** contains archived Java/Spring Boot source and Maven wrapper files, which are **no longer active runtime components** (`installer/cutover_appdata_to_python.ps1`, `setup_app.py`).

---

## 1. Complete Verified Technology & Dependency Table

| Technology / Library | Declared / Manifest | Actual Installed Version | Status | Where Used | Purpose | Why Used |
|---|---|---|---|---|---|---|
| **Python** | CPython 3.11 | `3.11.9` | `[IMPLEMENTED]` | Entire `backend-python/` & `installer/` | Primary application, API, matching, Native Host, and installer language | Eliminated external JVM/.NET dependencies while supporting fast native C-extension string/phone libraries and PyInstaller single-binary packaging. |
| **FastAPI** | `fastapi>=0.110.0` (`requirements.txt` L1) | `0.165.0` (with Starlette `1.10.0`) | `[IMPLEMENTED]` | `backend-python/app/main.py`, `app/api/*.py` | Async REST web framework | Clean router modularization, automatic Pydantic validation, async request concurrency for Salesforce HTTP calls, and lightweight memory footprint. |
| **Uvicorn** | `uvicorn[standard]>=0.28.0` (`requirements.txt` L2) | `0.54.0` (with `h11 0.16.0`, `httptools 0.9.0`, `websockets 17.4`, `watchfiles 1.3.0`) | `[IMPLEMENTED]` | `backend-python/app/main.py` L94–L100 | ASGI HTTP server | Runs FastAPI cleanly embedded inside `SalesforceDataQualityManager.exe` on `127.0.0.1:8080` (`reload=False`). |
| **Pydantic** | `pydantic>=2.6.0` (`requirements.txt` L3) | `2.14.4` (`pydantic_core 2.50.5`) | `[IMPLEMENTED]` | `backend-python/app/api/oauth.py` L12–L42, plus `proposals.py`, `recovery.py`, `bulk_merge.py` | Request body schema parsing & validation | Enforces typed request payloads (`OAuthConfigPayload`, `DetectOrgPayload`, etc.) and clean HTTP 422 errors. |
| **httpx** | `httpx>=0.27.0` (`requirements.txt` L4) | `0.29.0` (`httpcore 1.0.9`, `certifi 2026.11.20`) | `[IMPLEMENTED]` | `app/salesforce/oauth.py`, `app/salesforce/record_service.py` | Async HTTP client | Makes non-blocking TLS requests to Salesforce OAuth token endpoints and Salesforce REST v60.0 APIs (`/sobjects`, `/describe`, `/query`). (`urllib.request` from stdlib is used for synchronous local localhost probing in `lifecycle.py`, `setup_app.py`, `uninstall_app.py`). |
| **Requests (`requests`)** | Not in `requirements.txt` | Not installed | `[NOT IMPLEMENTED]` | — | Synchronous HTTP client | Replaced cleanly by `httpx` (async) for Salesforce calls and stdlib `urllib.request` for local health probes. |
| **RapidFuzz** | `rapidfuzz>=3.6.0` (`requirements.txt` L7) | `3.14.6` | `[IMPLEMENTED]` | `app/matching/rapid_matcher.py` L3 (`fuzz.token_sort_ratio`, `fuzz.ratio`) | High-speed C++ Levenshtein / token-sort fuzzy string similarity | Evaluates company names, person names, addresses, email local parts/domain typos, and supporting business text fields much faster than pure-Python diffing. |
| **Jellyfish** | `jellyfish>=1.0.3` (`requirements.txt` L8) | `1.3.0` | `[IMPLEMENTED]` | `app/matching/rapid_matcher.py` L2 (`jaro_winkler_similarity`), `app/matching/blocking.py` L5 (`metaphone`) | Phonetic encoding & Jaro-Winkler string metric | Provides Metaphone phonetic blocking keys (`nmeta:*`) for typo-tolerant candidate grouping and Jaro-Winkler scoring on stemmed business names. |
| **phonenumbers** | `phonenumbers>=8.13.0` (`requirements.txt` L9) | `9.0.44` | `[IMPLEMENTED]` | `app/matching/normalizers.py` L3 (`PhoneNormalizer.normalize_e164`), `app/matching/survivorship.py`, `app/quality/rules.py` | International phone parsing, validation & E.164 formatting | Accurately validates regional phone formats (default `US`, configurable) without naive regex failures before 10-digit tail matching & quality audits. |
| **cryptography** | `cryptography>=42.0.0` (`requirements.txt` L5) | `50.0.2` (`cffi 2.1.1`) | `[IMPLEMENTED]` | `app/salesforce/token_storage.py` L8 (`AESGCM`) | AES-256-GCM authenticated encryption | Encrypts persisted Salesforce OAuth `refresh_token` entries in `oauth-tokens.properties` using a local 256-bit key (`oauth-keystore.properties`). |
| **Python stdlib (`hmac`, `hashlib`, `secrets`, `struct`, `json`, `re`, `winreg`)** | Built into Python | `3.11.9` | `[IMPLEMENTED]` | `app/core/security.py`, `app/native_host.py`, `app/audit/pseudonymizer.py`, `app/core/native_messaging.py`, `app/core/lifecycle.py` | Cryptography, binary stdio framing, Windows registry | Powers HMAC-SHA256 bootstrap signatures, 256-bit random tokens, Native Messaging `<I` framing, and HKCU registry reads/writes. |
| **SQLAlchemy (with SQLite)** | `sqlalchemy>=2.0.28` (`requirements.txt` L6) | `2.1.9` | `[IMPLEMENTED]` (outside duplicate scan; downstream audit/bulk jobs) | `app/database/connection.py`, `models.py`, `audit_store.py`, `bulk_job_store.py` | ORM + SQLite WAL persistence | Persists merge audit transactions, operational events, and bulk merge jobs (`salesforce_dqm.db`); **not** used to store scanned duplicate records or match clusters (which live in RAM). |
| **Pandas / NumPy** | Installed in local Python (`pandas 3.1.1`, `numpy 2.4.6`), explicitly **excluded** from `.spec` builds | `3.1.1` / `2.4.6` (excluded from EXEs) | `[NOT IMPLEMENTED]` in runtime binary | Listed in `excludes` in `SalesforceDataQualityManager.spec` L51 & `build_installer.ps1` L39–L40 | Excluded data-science stack | Explicitly stripped out of PyInstaller EXEs so packaged binaries remain small (`~41 MB` backend, `~7.5 MB` native host). |
| **PyInstaller** | `pyinstaller>=6.5.0` (`requirements.txt` L10) | `6.22.3` (`pyinstaller-hooks-contrib 2026.10`) | `[IMPLEMENTED]` | `SalesforceDataQualityManager.spec`, `SalesforceDataQualityManager-NativeHost.spec`, `installer/build_installer.ps1` | Freezes Python apps into standalone `.exe` files | Bundles Python 3.11 + dependencies into standalone Windows executables (`SalesforceDataQualityManager.exe`, `SalesforceDataQualityManager-NativeHost.exe`, `uninstall.exe`, `SalesforceDataQualityManager-Setup.exe`). |
| **Windows APIs via `ctypes`** | Built-in `ctypes` + `user32`, `shell32`, `kernel32` DLLs | Windows OS native (`win32`) | `[IMPLEMENTED]` | `app/tray.py`, `app/core/lifecycle.py`, `installer/setup_app.py`, `installer/uninstall_app.py` | Native Win32 GUI/tray/process management | Implements System Tray icon/context menu (`Shell_NotifyIconW`, `CreatePopupMenu`), single-instance named mutexes (`CreateMutexW`), verified process inspection/termination, and Setup/Uninstall message boxes without Tkinter or .NET. |
| **Salesforce OAuth 2.0 PKCE + REST API v60.0 + SOQL** | Salesforce platform REST endpoints (`v60.0`) | REST API `v60.0` (verified in code & live org `00Dak000018GKPAEA4`) | `[IMPLEMENTED]` | `app/salesforce/oauth.py`, `app/salesforce/record_service.py` | Cloud authentication, metadata discovery & SOQL data querying | Retrieves org objects (`/sobjects/`), schemas (`/describe`), records (`/query?q=SELECT...`), single records (`/sobjects/{type}/{id}`), and batched lookup resolution. |
| **Chrome Extension Manifest V3** | `manifest_version: 3` (`extension/manifest.json` L2) | Chrome / Edge MV3 | `[IMPLEMENTED]` | `extension/manifest.json` | Extension platform & permission sandbox | Uses `service_worker`, `sidePanel`, `identity`, `nativeMessaging`, `tabs`, `activeTab`, `storage`, and `alarms`. |
| **HTML5 / CSS3 / Vanilla JavaScript** | ES2022+ (`sidepanel.html`, `sidepanel.css`, `sidepanel.js`, `background.js`, `content.js`, `popup.*`) | Browser runtime (no bundler/framework) | `[IMPLEMENTED]` | `extension/` | Desktop UI window, popups, DOM listeners, SVG charts | Zero external JS build step or npm supply-chain risk; direct DOM control and Chrome APIs. |
| **Chrome Native Messaging Protocol** | JSON messages prefixed by 32-bit little-endian uint (`<I`) over `stdin`/`stdout` | Native Messaging `stdio` | `[IMPLEMENTED]` | `background.js` L95–L145 + `app/native_host.py` L19–L36 | Authenticated IPC between Chrome Extension & Windows EXE | Eliminates manual OTP pairing and allows the extension to check/start/stop the local Python backend securely. |
| **pytest (+ anyio)** | `pytest>=8.1.0` (`requirements.txt` L11) | `pytest 9.2.0`, `anyio 4.16.0` | `[IMPLEMENTED]` | `backend-python/pytest.ini`, `backend-python/tests/test_*.py` | Automated backend unit & async API testing | Verifies 54 unit/FastAPI `AsyncClient` tests (matching logic, custom fields, security handshake, OAuth, cache isolation, lifecycle). |
| **Playwright** | Mentioned as example in prompt | **Not installed / Not used** | `[NOT IMPLEMENTED]` | Look at `reports/verify_*.mjs` (raw CDP instead) | — | Instead of Playwright, browser verification scripts use **Node.js `v24.13.1` native `WebSocket` + `fetch`** driving Chrome/Edge Chrome DevTools Protocol (`--remote-debugging-port`) directly. |

---

## 2. Where Each Technology Runs

```mermaid
flowchart TB
    subgraph Windows["Windows Host OS (Local User Profile & AppData)"]
      W1["PyInstaller Setup / Uninstall (.exe)<br/>ctypes MessageBox · winreg HKCU"]
      W2["System Tray (--tray)<br/>ctypes user32/shell32/kernel32 · Mutexes"]
      W3["Native Messaging Host (.exe)<br/>Python 3.11 + hmac/struct stdio"]
    end

    subgraph Backend["Python Backend Process (127.0.0.1:8080)"]
      B1["FastAPI + Uvicorn + Pydantic<br/>Loopback Middleware · Routers"]
      B2["httpx Async Client + AES-256-GCM (cryptography)"]
      B3["Matching Engine: RapidFuzz + Jellyfish + phonenumbers"]
      B4["SQLAlchemy + SQLite WAL (Audit/Merge Jobs only)"]
    end

    subgraph Browser["Chrome / Edge Browser (Manifest V3)"]
      C1["background.js (Service Worker)<br/>chrome.identity · nativeMessaging · alarms"]
      C2["content.js (Salesforce Tabs)<br/>Public URL & DOM Detection only"]
      C3["sidepanel/sidepanel.html + .css + .js<br/>Vanilla JS UI + SVG Charts"]
    end

    subgraph Cloud["Salesforce Cloud Platform"]
      S1["/services/oauth2/authorize & /token (PKCE)"]
      S2["/services/data/v60.0/sobjects, /describe, /query (SOQL)"]
    end

    W2 --> B1
    W3 <-->|stdio pipes| C1
    C3 <-->|chrome.runtime| C1
    C2 -->|URL context| C1
    C1 -->|HTTP 127.0.0.1:8080| B1
    B2 -->|HTTPS TLS| S1
    B2 -->|HTTPS TLS| S2
```
