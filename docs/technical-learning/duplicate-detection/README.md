# Salesforce Data Quality Manager (DQM) – Duplicate Detection Technical Learning Index

Welcome to the developer technical architecture & learning documentation for **Salesforce Data Quality Manager (DQM) v1.0.0** — scoped specifically to **Application Startup, Chrome Extension ↔ Python Native Messaging, Salesforce Data Discovery, Dynamic Field Selection, and Duplicate Detection** up to the comparison/preview stage.

> **Verification Guarantee:** Every file path, line reference, class/method name, package version, storage path, encryption detail, API contract, and scoring formula in these 15 documents was directly inspected against `C:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager`. No application source code was modified. Every capability is labeled `[IMPLEMENTED]`, `[PARTIALLY IMPLEMENTED]`, `[NOT IMPLEMENTED]`, or `[NOT VERIFIED]`.

---

## Documentation Index

| # | Document | Topics Covered |
|---|---|---|
| **01** | [01 – Project Overview and Architecture](01-project-overview-and-architecture.md) | System purpose, why Chrome Extension MV3 + local Python FastAPI + Native Messaging, Salesforce OAuth overview, and full Mermaid component diagram. |
| **02** | [02 – Complete Application Startup Flow](02-complete-application-startup-flow.md) | Step-by-step boot from Windows `--tray` & `--server-only` through Native Messaging HMAC bootstrap, health polling, OAuth sync, and tab org detection; exact distinction of connection states. |
| **03** | [03 – Technology Stack, Libraries and Dependencies](03-technology-stack-libraries-and-dependencies.md) | Verified versions from `requirements.txt`, `pip list`, `manifest.json`, PyInstaller `.spec` files, Win32 `ctypes`, `pytest`, and Node CDP verification (noting absence of `pyproject.toml`, `package.json`, and Playwright). |
| **04** | [04 – Salesforce Connection and Data Retrieval](04-salesforce-connection-and-data-retrieval.md) | OAuth 2.0 PKCE, RAM access tokens, AES-256-GCM refresh tokens, Global Describe (`/sobjects/`), Object Describe, `__c` custom object/field handling, SOQL generation, 200-record scan limit & pagination boundaries. |
| **05** | [05 – Dynamic Object and Field Selection](05-dynamic-object-and-field-selection.md) | Standard vs custom object badges, supported vs excluded field types, `Select All` / `Clear (Use All)`, and real traces for `Lead` (`FirstName, LastName, Email, Phone`) and `Bundle_Product__c`. |
| **06** | [06 – Complete Duplicate Detection Execution Flow](06-complete-duplicate-detection-execution-flow.md) | Full 20-step trace from `#runDuplicateDetectionBtn` click through FastAPI middleware, blocking, scoring, clustering, and stale-safe UI rendering with sequence diagram. |
| **07** | [07 – Matching Engine Deep Dive](07-matching-engine-deep-dive.md) | Normalizers, multi-key candidate blocking, mega-bucket guard, RapidFuzz + Jellyfish + phonenumbers algorithms, exact weights, conflict penalties, score caps, thresholds, and 8 worked numeric examples. |
| **08** | [08 – Duplicate Clustering and Grouping](08-duplicate-clustering-and-grouping.md) | Duplicate pairs vs clusters, complete-linkage clique clustering (anti-transitive guard), `DUP-*` IDs, business master recommendation, 10-record group mechanics, and RAM scan caching. |
| **09** | [09 – API Reference and Request/Response Examples](09-api-reference-and-examples.md) | Full API endpoint table for startup, security, OAuth, object/record discovery, `/api/scan`, and `/api/duplicates/explain` with masked JSON examples and error codes. |
| **10** | [10 – Data Storage and Caching Architecture](10-data-storage-and-caching-architecture.md) | Verified storage inventory across RAM caches, Chrome extension storage, `%USERPROFILE%\.salesforce-dqm\`, `%LOCALAPPDATA%`, AES-256-GCM vs unencrypted configs, and CRM data residency guarantees. |
| **11** | [11 – Security and Privacy](11-security-and-privacy.md) | Loopback binding, strict Extension Origin & ID allowlist, HMAC bootstrap + nonce replay protection, 15m token rotation, `content.js` non-invasive guarantees, per-org isolation, and DPAPI non-implementation note. |
| **12** | [12 – File and Folder Architecture](12-file-and-folder-architecture.md) | Annotated repository map of `backend-python/`, `extension/`, `installer/`, tests, downstream modules, and legacy `backend/`. |
| **13** | [13 – Debugging and Troubleshooting Guide](13-debugging-and-troubleshooting-guide.md) | Symptom-to-root-cause guide covering startup, Native Host, OAuth, missing `__c` fields, 0 groups, `69/100` score caps, group vs record counts, and cache/UI staleness. |
| **14** | [14 – End-to-End Example](14-end-to-end-example.md) | Concrete walkthrough tracking 5 `Lead` records through object selection, field filtering, blocking keys, pairwise scoring/caps, complete-linkage clustering, and workspace comparison. |
| **15** | [15 – Glossary for Learning](15-glossary-for-learning.md) | Plain-English definitions of 20 core engineering & deduplication concepts anchored directly to DQM's implementation. |
