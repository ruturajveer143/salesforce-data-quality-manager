# 12 – File and Folder Architecture

Important folders and files in `C:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager`, prioritized by role in **Duplicate Detection**.

---

## 1. Active Python Backend (`backend-python/`) — Core Runtime & Matching

| Path | Role & Contents | Who Uses / Calls It | Classification |
|---|---|---|---|
| `backend-python/app/main.py` | FastAPI app factory, `lifespan` hook (`ensure_native_messaging_registered`), `loopback_security_middleware`, router wiring, `--tray` vs `--server-only` entrypoint, Uvicorn server. | `SalesforceDataQualityManager.exe` / Tray / CLI | Runtime |
| `backend-python/app/tray.py` | Pure-Python Win32 system tray icon (`ctypes` `user32`/`shell32`), context menu (`Open DQM`, `Start/Stop/Restart Backend`, `Start at Windows Login`, `Exit DQM`). | `main.py` when launched with `--tray` | Runtime |
| `backend-python/app/native_host.py` | Chrome Native Messaging stdio host (`<I` framing); origin validation, HMAC bootstrap assertion minting, backend start/stop/status lifecycle commands. | Chrome/Edge spawning `SalesforceDataQualityManager-NativeHost.exe` | Runtime |
| `backend-python/app/core/config.py` | Loopback `HOST/PORT`, `ALLOWED_EXTENSION_ID`, `NATIVE_HOST_NAME`, and `%USERPROFILE%\.salesforce-dqm` path properties. | Virtually all backend modules | Configuration |
| `backend-python/app/core/security.py` | `NativeBootstrapAuthManager` (HMAC assertion verify + nonce replay protection), `SessionTokenManager` (256-bit 900s session tokens + rotation). | `middleware.py`, `api/security.py`, `native_host.py` | Runtime (Security) |
| `backend-python/app/core/middleware.py` | Loopback IP restriction (`127.0.0.1`), `Origin` validation, CORS headers, `X-Extension-Session-Token` gate (`PUBLIC_PATHS` allowlist). | Attached globally in `main.py` | Runtime (Security) |
| `backend-python/app/core/native_messaging.py` | Resolves `NativeHost.exe`, writes `com.digicloud.salesforce_dqm.json`, updates Chrome/Edge HKCU NativeMessagingHosts keys. | `main.py` `lifespan()` | Runtime / Config |
| `backend-python/app/core/lifecycle.py` | Named Win32 mutexes, PID file tracking, port ownership probing, verified process termination, HKCU startup toggle, `start_backend`/`stop_backend`. | `main.py`, `tray.py`, `native_host.py`, `api/system.py` | Runtime |
| `backend-python/app/api/system.py` | `/api/system/health` (`/status`), `/shutdown`, `/lifecycle`, `/login-startup`. | `background.js` health poller, `tray.py`, `setup_app.py` | Runtime API |
| `backend-python/app/api/security.py` | `/api/security/handshake`, `/rotate`, and deprecated `/pair` (`410 Gone`). | `background.js` (`performHandshake`, `rotateSessionToken`) | Runtime API |
| `backend-python/app/api/oauth.py` | `/api/oauth/*`, `/api/context/detect-org`, `/active-org`, `/supported-objects`, `/api/fixtures/mock-orgs/*`. | `background.js`, `sidepanel.js` | Runtime API |
| `backend-python/app/api/records.py` | `/api/salesforce/objects`, `/describe`, `/eligible-fields`, `/records/query`, `/record/{type}/{id}`, `/lookups/resolve`, `/records/completeness`. | `sidepanel.js` | Runtime API |
| `backend-python/app/api/duplicates.py` | `/api/scan`, `/api/duplicates/{type}`, `/api/duplicates/explain`, `/api/matching/config`, quality intelligence routes, in-memory `SCAN_*_CACHE`. | `sidepanel.js` | Runtime API |
| `backend-python/app/salesforce/oauth.py` | `OAuthConfig`, `PkceUtil`, `SalesforceOAuthService` (authorize URL, code exchange, transparent refresh). | `api/oauth.py`, `record_service.py`, `org_manager.py` | Runtime (Salesforce) |
| `backend-python/app/salesforce/token_storage.py` | `OrgAuthorization` (RAM access tokens) & `OAuthTokenStorage` (AES-256-GCM encrypted refresh tokens in `oauth-tokens.properties`). | `oauth.py`, `org_manager.py`, `api/oauth.py`, `record_service.py` | Runtime (Storage) |
| `backend-python/app/salesforce/org_manager.py` | `MultiOrgManager.detect_org()` + mock org fixtures (`00D900000001SBOX`, `00D800000002PROD`). | `api/oauth.py` (`/api/context/detect-org`) | Runtime (Salesforce) |
| `backend-python/app/salesforce/domain_util.py` | Classifies `DEVELOPER`/`SANDBOX`/`PRODUCTION`, extracts MyDomain prefix, matches 15/18-char org IDs. | `token_storage.py`, `org_manager.py`, `oauth.py` | Runtime Utility |
| `backend-python/app/salesforce/record_service.py` | Global Describe, capability evaluation, Object Describe, SOQL field selection (`_select_soql_fields_from_describe`), query execution, lookup batch resolution, per-org RAM caching. | `api/records.py`, `api/duplicates.py` | Runtime (Salesforce) |
| `backend-python/app/matching/field_eligibility.py` | Eligible field filtering, `SYSTEM_NON_BUSINESS_FIELDS`, `MATCH_CANDIDATE_TYPES`, `filter_record_by_selected_fields`, `extract_business_fields_detailed`. | `api/records.py`, `api/duplicates.py`, `blocking.py`, `rapid_matcher.py` | Runtime (Engine) |
| `backend-python/app/matching/normalizers.py` | `EmailNormalizer`, `PhoneNormalizer`, `NameStemmer`, `AddressNormalizer`, `FREE_EMAIL_DOMAINS`. | `blocking.py`, `rapid_matcher.py`, `quality/rules.py`, `survivorship.py` | Runtime (Engine) |
| `backend-python/app/matching/blocking.py` | `BlockingConfig` & `CandidateBlockingEngine` (multi-key blocking + mega-bucket windowing). | `clustering.py`, `api/duplicates.py` | Runtime (Engine) |
| `backend-python/app/matching/rapid_matcher.py` | `RapidIdentityMatcher.evaluate_detailed()` (RapidFuzz + Jellyfish + weights + penalties + caps + full explanation payload). | `clustering.py`, `api/duplicates.py` (`/explain`) | Runtime (Engine) |
| `backend-python/app/matching/matching_config.py` | Default weights/penalties JSON persistence in `matching-config.json`. | `rapid_matcher.py`, `api/duplicates.py` | Runtime / Config |
| `backend-python/app/matching/clustering.py` | `DuplicateClusteringEngine.cluster_records()` (complete-linkage cliques + `DUP-*` IDs + group metrics). | `api/duplicates.py` (`_ensure_object_scanned`) | Runtime (Engine) |
| `backend-python/app/matching/survivorship.py` | Business completeness analysis (`analyze_pair_completeness`) and multi-factor master recommendation (`select_suggested_master_detailed`). | `clustering.py`, `api/records.py` | Runtime (Engine) |
| `backend-python/app/quality/rules.py` | `DataQualityEngine.audit_quality_issues()` (connected inside `_ensure_object_scanned`). | `api/duplicates.py` | Runtime (Quality) |
| `backend-python/requirements.txt` & `.spec` files | Python package versions + PyInstaller specs for Backend & Native Host EXEs. | Developer / Build scripts | Build & Deps |
| `backend-python/tests/test_*.py` | `pytest` unit & async FastAPI suites (54 tests across eligibility, matching, clustering, OAuth, security, lifecycle, downstream modules). | Developer / CI (`pytest.ini`) | Tests |

---

## 2. Chrome Extension (`extension/`)

| Path | Role & Contents | Calls / Interacts With | Classification |
|---|---|---|---|
| `extension/manifest.json` | MV3 permissions (`nativeMessaging`, `identity`, `sidePanel`, `tabs`, `alarms`, `storage`), host permissions, content script URLs. | Chrome/Edge extension loader | Configuration |
| `extension/scripts/content.js` | Non-invasive URL/DOM listener detecting SF hostnames, login/logout, object/record routes (`MutationObserver`). | Sends `SF_ORG_DETECTED` / `SF_OBJECT_DETECTED` to `background.js` | Runtime (Browser) |
| `extension/scripts/background.js` | Discovery loop, Native Messaging handshake, token rotation, tab tracker, OAuth `launchWebAuthFlow`, desktop popup window launcher, loopback `executeApiRequest`. | Calls `NativeHost.exe` + FastAPI `:8080`; messages `sidepanel.js` & `popup.js` | Runtime (Browser) |
| `extension/popup/popup.html`, `.css`, `.js` | Small toolbar status popup + `Open DQM` window launcher. | Queries `background.js` (`GET_CONNECTION_SNAPSHOT`, `OPEN_APP_WINDOW`) | Runtime (UI) |
| `extension/sidepanel/sidepanel.html`, `.css`, `.js` | Full desktop UI (`1320×880`): unified header, object search, field selector, 4 KPI row, cluster cards, Match Details modal, Side-by-Side multi-record comparison workspace (plus downstream Merge/Audit/Recovery tabs). | Sends `API_REQUEST` & OAuth/Org actions via `background.js` | Runtime (UI) |

---

## 3. Windows Installer, Downstream Modules & Legacy Reference

| Path | Role & Contents | Classification |
|---|---|---|
| `installer/setup_app.py`, `uninstall_app.py`, `build_installer.ps1`, `salesforce-dqm-ctl.cmd` | Packages standalone `SalesforceDataQualityManager-Setup.exe` & `uninstall.exe`, registers Native Host + startup, controls CLI service. | Build & Deployment |
| `backend-python/app/api/{proposals,recovery,audit,bulk_merge,dev_testing}.py` + `database/*`, `execution/*`, `audit/*`, `recovery/*`, `salesforce/soap_merge.py` | Downstream Merge Execution, Bulk Orchestrator, Snapshots/Recovery, and SQLite/Salesforce Audit modules connected after Duplicate Comparison via **Open Merge Wizard** (`#btnLaunchWizardFromWorkspace`). | Runtime (Out-of-Scope Downstream) |
| `salesforce/metadata/*` | Optional Apex/Custom Object (`DQM_Merge_Transaction__c`, etc.) for remote audit sync (not used by Duplicate Detection). | Downstream SF Metadata |
| `backend/` & `reports/verify_*.mjs` | Legacy archived Java Spring Boot backend (`backend/`, superseded) and Node.js CDP verification scripts (`reports/`). | Legacy / Verification |
