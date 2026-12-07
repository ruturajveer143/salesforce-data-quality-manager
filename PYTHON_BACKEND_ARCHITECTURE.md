# DigiCloud Salesforce Data Quality Manager — Python Backend Architecture Specification

**Document Version:** 1.0.0  
**Date:** 2026-11-27  
**Author:** DigiCloud Platform Architecture Team  
**Runtime:** Python 3.11.9 / FastAPI 0.110.0 / Uvicorn 0.28.0 / PyInstaller Single-Binary (15.9 MB)  
**Host Binding:** Loopback `127.0.0.1:8080` (Strict Host & Origin Gating)

---

## 1. System Overview & Component Topography

The Python backend replaces the legacy Java standalone HTTP daemon while preserving 100% API parity with the Chrome Extension (Manifest V3) frontend. It operates local-first on Windows, ensuring zero transmission of customer CRM records to external cloud endpoints.

```mermaid
flowchart TD
    subgraph Client ["Client Layer (Chrome MV3)"]
        UI["Standalone Desktop Window (sidepanel.html / sidepanel.js)"]
        BG["MV3 Background Script (background.js)"]
        UI <-->|chrome.runtime.sendMessage| BG
    end

    subgraph Security ["Loopback Security Boundary (127.0.0.1:8080)"]
        MW["loopback_security_middleware"]
        SEC06["SEC-06: Strict Origin Check\n(chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk)"]
        SEC07["SEC-07: OTP Pairing & 256-bit Session Rotation"]
        MW --> SEC06
        MW --> SEC07
    end

    subgraph API ["FastAPI Routing Layer (app.api.*)"]
        R_SYS["/api/system/* (health, status, shutdown)"]
        R_SEC["/api/security/* (pair, handshake)"]
        R_AUTH["/api/oauth/* (status, config, switch, detect)"]
        R_REC["/api/salesforce/records/* (query, describe, record)"]
        R_DUP["/api/scan, /api/duplicates/*, /api/quality-issues/*"]
        R_PROP["/api/proposals/*, /api/resolution/*"]
        R_TEST["/api/dev-testing/* (toggle, status, direct merge)"]
        R_REC_CTRL["/api/recovery/* (snapshots, compare, restore)"]
        R_AUDIT["/api/audit/* (transactions, logs, sync)"]
        R_BULK["/api/bulk-merge/* (jobs, policies, pause, resume)"]
    end

    subgraph Core ["Business & Domain Engines"]
        TOKEN["AES-256-GCM Token Storage\n(~/.salesforce-dqm/oauth-tokens.properties)"]
        MATCH["RapidFuzz + Jellyfish Normalizer & Clique Clustering"]
        MERGE["Salesforce Partner SOAP API (v60.0) Native Merge"]
        BULK["Async Bulk Merge Orchestrator + Policy Engine"]
        SNAP["Point-in-Time JSON Snapshots & Delta Engine"]
        STORE["SQLite Relational Audit Store (WAL Mode) + HMAC Hash"]
    end

    BG -->|Loopback HTTP + Headers| MW
    SEC07 --> API
    R_AUTH --> TOKEN
    R_DUP --> MATCH
    R_PROP --> MERGE
    R_TEST --> MERGE
    R_REC_CTRL --> SNAP
    R_AUDIT --> STORE
    R_BULK --> BULK
    BULK --> MERGE
    BULK --> STORE
```

---

## 2. Directory & Module Structure

```
salesforce-data-quality-manager/
├── backend-python/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                  # ASGI entry point, Windows loop policy, lifecycle
│   │   ├── api/                     # Modular API routers
│   │   │   ├── audit.py             # Relational audit query, CSV export, sync
│   │   │   ├── bulk_merge.py        # Asynchronous job creation, pause/resume/cancel
│   │   │   ├── dev_testing.py       # Developer Testing Mode approval-bypass & direct ops
│   │   │   ├── duplicates.py        # /api/scan, duplicate clusters, preview endpoints
│   │   │   ├── oauth.py             # OAuth PKCE initiation, status, multi-org context
│   │   │   ├── proposals.py         # Proposal lifecycle (review -> preflight -> approve)
│   │   │   ├── records.py           # Salesforce SOQL query, describe, caching
│   │   │   ├── recovery.py          # Point-in-time snapshots, diffing, restoration
│   │   │   ├── security.py          # SEC-07 pairing OTP and handshake endpoints
│   │   │   └── system.py            # Health, status, graceful shutdown
│   │   ├── audit/
│   │   │   ├── pseudonymizer.py     # HMAC-SHA256 versioned record ID masking (v1:hex)
│   │   │   └── remote_sync.py       # Salesforce remote audit logging
│   │   ├── core/
│   │   │   ├── config.py            # Platform settings, path resolvers, environment
│   │   │   ├── middleware.py        # SEC-06 origin filter, loopback check, CORS, auth
│   │   │   └── security.py          # LocalPairingSecretManager, SessionTokenManager
│   │   ├── database/
│   │   │   ├── connection.py        # SQLAlchemy SQLite engine with WAL mode
│   │   │   ├── models.py            # ORM models (merge_transactions, field_audits, operational_events)
│   │   │   └── audit_store.py       # Relational audit store & bidirectional JSON file sync
│   │   ├── execution/
│   │   │   ├── bulk_merge_orchestrator.py # Policy engine, chunking, state machine
│   │   │   ├── dev_testing.py       # Dev testing guardrails, multi-org safety disable
│   │   │   └── proposal_engine.py   # Proposal state machine & approval gate
│   │   ├── matching/
│   │   │   ├── clustering.py        # Complete-linkage clique clustering
│   │   │   ├── normalizers.py       # E.164 phone, legal suffix, geo qualifier removal
│   │   │   ├── rapid_matcher.py     # RapidFuzz token sort/WRatio + Jellyfish Jaro-Winkler
│   │   │   └── survivorship.py      # Weighted completeness, user overrides
│   │   ├── quality/
│   │   │   └── rules.py             # E.164 syntax, RFC email, mandatory field auditing
│   │   └── salesforce/
│   │       ├── domain_util.py       # Org classification (DEVELOPER, SANDBOX, PRODUCTION)
│   │       ├── oauth.py             # PKCE code challenge & token refresh
│   │       ├── org_manager.py       # Multi-org switching, mock fixtures
│   │       ├── record_service.py    # SOQL record fetching & describe caching
│   │       ├── soap_merge.py        # Salesforce Partner SOAP API v60.0 client
│   │       └── token_storage.py     # Byte-compatible AES-256-GCM token storage
│   ├── tests/                       # Pytest test suite (22 unit & integration tests)
│   ├── pytest.ini                   # Pytest configuration
│   ├── requirements.txt             # Production & dev dependencies
│   └── SalesforceDataQualityManager.spec # PyInstaller Windows single-file spec
├── dist/SalesforceDataQualityManager/
│   ├── SalesforceDataQualityManager.exe  # 15.9 MB standalone single binary
│   └── salesforce-dqm-ctl.cmd            # CLI daemon controller (status, start, stop, otp)
```

---

## 3. Core Technical Subsystems

### 3.1 Security Boundary (SEC-06 & SEC-07)
- **Local Loopback Enforcement:** All requests originating from non-loopback interfaces (`127.0.0.1`, `::1`) are immediately rejected with HTTP 403.
- **SEC-06 Exact Origin Matching:** All incoming browser HTTP requests must match `Origin: chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk`. Localhost origins (`http://localhost:3000`) and arbitrary origins are rejected.
- **SEC-07 OTP Handshake:** Before first connection, the backend generates a random `PAIR-XXXX-XXXX` pairing code written to `~/.salesforce-dqm/current-pairing-otp.txt`. The user approves pairing via the extension UI.
- **Rotating Session Tokens:** Protected endpoints require header `X-Extension-Session-Token` containing a volatile 256-bit hexadecimal string rotated every 15 minutes with a 60-second grace window.

### 3.2 Dual-Engine Fuzzy Matching (`RapidFuzz` + `Jellyfish`)
- **Pre-Filtering:** Names are cleaned via `normalizers.py` to strip legal suffixes (`LLC`, `Inc`, `Corp`, `Limited`, `GmbH`) and geographical qualifiers (`US`, `EMEA`, `North America`).
- **Phonetic & Stem Matching:** Combines RapidFuzz `token_sort_ratio` / `WRatio` with Jellyfish Jaro-Winkler distance.
- **Phone Normalization:** Uses Google's `phonenumbers` library to parse and format all phone numbers into international E.164 standard (`+15550192834`).
- **Complete-Linkage Clique Constraint:** Ensures every record in a duplicate cluster matches *all other records* in the clique above the threshold, preventing chain drift.

### 3.3 Live Native Salesforce Merge (Partner SOAP v60.0)
- **Partner SOAP API Integration:** Generates standard SOAP XML envelopes targeting `/services/Soap/u/v60.0`.
- **Pre-Merge REST PATCH:** Applies surviving field values to the master record before calling SOAP merge, ensuring user overrides and survivorship rules take precedence.
- **Chunking Limit:** Salesforce limits merge calls to a master and maximum 2 victims per call. The Python client automatically chunks n-way clusters into successive rounds.
- **Cache Invalidation:** On successful merge, cached live records and duplicate clusters for the object are automatically invalidated.

### 3.4 Asynchronous Bulk Merge Orchestrator
- **State Machine:** `QUEUED -> RUNNING -> COMPLETED / PARTIALLY_COMPLETED / FAILED / CANCELLED`.
- **Policy Engine:**
  - `CONSERVATIVE_HIGH_CONFIDENCE`: Minimum confidence 90%, completeness master strategy.
  - `STANDARD_ENTERPRISE`: Minimum confidence 85%, completeness master strategy.
  - `AGGRESSIVE_CLEANUP`: Minimum confidence 75%, completeness master strategy.
- **Async Execution:** Operates as a non-blocking `asyncio.Task` with yielding sleep intervals to ensure the REST API remains responsive to UI requests while processing thousands of records.

### 3.5 SQLite Relational Audit Store & Point-in-Time Recovery
- **ACID Transactions:** Replaces raw JSON audit files with SQLite in Write-Ahead Logging (WAL) mode for fast concurrent reads and durable writes.
- **Field-Level Diffing:** Records old vs new value for every mutated field in `field_audit_entries`.
- **HMAC Pseudonymization:** Computes `HMAC-SHA256(RecordId, Secret)` with key rotation prefix `v1:hex` to anonymize audit exports while preserving relational joins.
- **Bidirectional Parity:** Automatically syncs database records back to `merge-audit-history.json` and `operational-events.json` for backward compatibility.

### 3.6 Windows Single-Binary Packaging (PyInstaller)
- Single executable `SalesforceDataQualityManager.exe` of size 15.9 MB.
- Embedded Python 3.11 runtime, dependencies, native C++ extensions, and assets.
- Managed by `salesforce-dqm-ctl.cmd` (`status`, `start`, `stop`, `restart`, `otp`).
- Zero prerequisite JDK, JRE, or Python runtime required on host.
