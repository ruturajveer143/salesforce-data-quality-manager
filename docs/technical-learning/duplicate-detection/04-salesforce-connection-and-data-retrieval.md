# 04 – Salesforce Connection and Data Retrieval

This document explains how DQM authenticates to Salesforce, discovers standard and custom objects, filters eligible business fields, generates SOQL queries, paginates results, and handles errors.

---

## 1. OAuth Authentication Flow (`[IMPLEMENTED]`)

DQM uses **OAuth 2.0 Authorization Code Flow with PKCE (`S256`)** so no Consumer Secret is embedded in Chrome extension code (`backend-python/app/salesforce/oauth.py` L78–L219; `extension/scripts/background.js` L1124–L1218):

1. **Configuration**: `OAuthConfig` (`oauth.py` L16–L75) reads/writes `~/.salesforce-dqm/oauth-config.properties` (`oauth.clientId`, `oauth.loginEnv`, `oauth.redirectUri`, `oauth.scopes`). Default scopes: `api refresh_token offline_access`. Default redirect URI: `https://ikjppnacdcbkblmpnlaeaaofmnopgbjk.chromiumapp.org/`.
2. **Initiate (`POST /api/oauth/initiate`)**:
   - `SalesforceOAuthService.initiate_authorization()` generates a random `transactionId` (32 hex), CSRF `state` (32 hex), 64-byte URL-safe `codeVerifier` (`PkceUtil.generate_code_verifier()`), and Base64URL SHA-256 `codeChallenge` (`PkceUtil.generate_code_challenge()`).
   - Stores pending details in RAM (`self.pending_transactions[tx_id]`).
   - Builds `https://{login|test}.salesforce.com/services/oauth2/authorize?...&code_challenge_method=S256&prompt=login%20consent`.
3. **Interactive Browser Flow (`background.js` L1161–L1192)**:
   - Calls `chrome.identity.launchWebAuthFlow({ url: initData.authorizationUrl, interactive: true })`.
   - Validates returned URL contains `code` and matching `state`.
4. **Code Exchange (`POST /api/oauth/callback`)**:
   - `SalesforceOAuthService.exchange_authorization_code()` validates `transactionId` and constant-time `hmac.compare_digest(state, pending["state"])`.
   - Posts `grant_type=authorization_code` + `code` + `code_verifier` to `/services/oauth2/token` via `httpx.AsyncClient`.

---

## 2. Token Storage, Org ID Retrieval & Refresh Lifecycle

| Mechanism | How It Works in Code | Reference | Status |
|---|---|---|---|
| **Org ID & User ID Extraction** | Parses trailing path segments of Salesforce's returned `id` URL (`https://login.salesforce.com/id/{orgId}/{userId}`). Fallback default `00Dak000018GKPAEA4` only if `id` URL is absent. | `oauth.py` L187–L198 | `[IMPLEMENTED]` |
| **Access Token Handling** | Stored **strictly in RAM** (`OrgAuthorization._volatile_access_token` with `_access_token_expiry = time.time() + 7200`). Never written to disk. | `token_storage.py` L28–L52 | `[IMPLEMENTED]` |
| **Refresh Token Encryption & Persistence** | Plaintext `refresh_token` is encrypted via **AES-256-GCM** (`AESGCM(master_key)`, random 12-byte IV + ciphertext/tag, Base64-encoded) into `org.{orgId}.refreshToken.encrypted` inside `oauth-tokens.properties`. | `token_storage.py` L122–L147, L210–L242 | `[IMPLEMENTED]` |
| **Silent Token Refresh** | Before any Salesforce API call, `ensure_valid_access_token()` returns RAM token if unexpired; otherwise `refresh_access_token()` decrypts `refreshToken.encrypted` and posts `grant_type=refresh_token` to `/services/oauth2/token`. On HTTP 400/401, clears RAM token and sets `token_status = "EXPIRED"`. On transient network errors, preserves encrypted refresh token. | `oauth.py` L221–L290 | `[IMPLEMENTED]` |
| **Session Token Rotation (Extension ↔ Backend)** | Separate from Salesforce OAuth: Extension-to-backend loopback auth rotates 256-bit `X-Extension-Session-Token` (15m TTL) proactively in `background.js` L286–L287 (`POST /api/security/rotate`, 60s previous-token grace period). | `app/core/security.py` L201–L246; `app/api/security.py` L96–L115 | `[IMPLEMENTED]` |

---

## 3. Global Describe API, Object Discovery & Standard vs Custom Identification (`[IMPLEMENTED]`)

- **Backend Route**: `GET /api/salesforce/objects?q={q}&refresh={bool}&includeUnsupported={bool}` (`backend-python/app/api/records.py` L12–L29).
- **Method**: `SalesforceLiveRecordService.list_global_objects()` (`backend-python/app/salesforce/record_service.py` L252–L326).
- **Salesforce Endpoint**: `GET {instance_url}/services/data/v60.0/sobjects/` (`record_service.py` L279).
- **Caching**: Cached per org in `self.global_describe_cache[org_id]` with a **300-second TTL** (`L268`), invalidated on `refresh=true`, `clear_cache()`, or switching to a different org in `detect_org()` (`org_manager.py` L86–L89).
- **Standard vs Custom vs Managed Classification** (`evaluate_object_capabilities()`, `record_service.py` L53–L152):
  - Checks Salesforce flags `custom`, `namespacePrefix` (or parses `ns__Obj__c`), `queryable`, `retrieveable`, `createable`, `updateable`, `deletable`, `mergeable`, and `deprecatedAndHidden`.
  - Labels objects `"Standard"`, `"Custom"`, or `"Managed ({ns})"`.
  - Sets `duplicateDetectionSupported = queryable and retrieveable and not deprecated and not is_aux`, where `is_aux` rejects trailing `*History`, `*Share`, `*Feed`, `*Tag`, `*ChangeEvent`, `__e`, `__b`, `__x`, `__mdt`.
- **Sorting & Cap**: Prioritizes exact/prefix search matches, then core CRM objects (`Account`, `Contact`, `Lead`, `Opportunity`, `Case`, `Campaign`, `Individual`), then queryable custom objects (`__c`), then remaining supported objects, capped at **`300` items** (`L316–L326`).

---

## 4. Object Describe API & Field Eligibility Filtering (`[IMPLEMENTED]`)

- **Backend Routes**:
  - Raw Describe: `GET /api/salesforce/describe/{sObjectType}` (alias `/api/salesforce/objects/{sObjectType}/describe`) (`api/records.py` L32–L39).
  - Eligible Fields Only: `GET /api/salesforce/objects/{sObjectType}/eligible-fields` (`api/records.py` L42–L59).
- **Method**: `SalesforceLiveRecordService.describe_object()` (`record_service.py` L336–L365) -> `GET {instance_url}/services/data/v60.0/sobjects/{canonical}/describe`, cached indefinitely per `{org_id}:{canonical}` until `clear_cache()`.
- **Eligibility Filtering**: `list_eligible_matching_fields()` calls `get_eligible_field_descriptors(desc)` (`app/matching/field_eligibility.py` L121–L182):
  - Excludes `SYSTEM_NON_BUSINESS_FIELDS` (`Id`, `CreatedDate`, `LastModifiedDate`, `SystemModstamp`, `OwnerId`, `RecordTypeId`, `IsDeleted`, `LastActivityDate`, etc. — 44 lowercase field names in `L7–L52`).
  - Excludes `autoNumber`, `calculated` (formula/rollup), and read-only (`createable == False and updateable == False`), except compound `Name` (`FirstName` + `LastName` objects when not `autoNumber`/`calculated`).
  - Excludes non-`__c` fields ending in `date` (except `Birthdate`) or ending in `stamp` (`L305–L308`), while **allowing** custom date fields (`*__c`).
  - Allows `MATCH_CANDIDATE_TYPES` (`L75–L91`): `string`, `email`, `phone`, `url`, `textarea`, `picklist`, `multipicklist`, `combobox`, `int`, `double`, `currency`, `percent`, `date`, `reference`, `boolean`.

---

## 5. SOQL Generation, Custom `__c` Handling, Record Fetching & Pagination

### SOQL Field Construction (`_select_soql_fields_from_describe`, `record_service.py` L389–L445) `[IMPLEMENTED]`
1. **Standard CRM objects (`Account`, `Contact`, `Lead`)**: Starts with `STANDARD_OBJECT_FIELDS[canonical]`, appends any explicitly user-selected fields (`selected_fields`), and then appends custom (`custom: true`) queryable scalar/multipicklist/updateable-reference `__c` fields up to **85 fields total**.
2. **Custom (`__c`), Managed, and Non-CRM Objects** (e.g., `Lubrication_Assessment__c`, `Bundle_Product__c`):
   - Adds `Id` and `Name` (only if present in `describe.fields` — never assumes every custom object has a text `Name` or uses `Name` blindly).
   - Adds any explicit `selected_fields` first so selected custom fields are guaranteed never to be truncated.
   - Runs **two passes** (`pass_custom = True` first, then `False`) selecting eligible `string`, `email`, `phone`, `url`, `picklist`, `multipicklist`, `combobox`, `textarea`, `int`, `double`, `currency`, `date`, `boolean`, `percent`, and updateable/createable non-system `reference` fields up to **85 fields**, plus `CreatedDate`/`LastModifiedDate` if present.

### Query Execution & Pagination (`query_records`, `record_service.py` L447–L541; `api/records.py` L76–L143)
- Builds: `SELECT {fields} FROM {canonical} [ORDER BY CreatedDate ASC | Id ASC] LIMIT {limit}` (`record_service.py` L507–L514).
- Calls: `GET {instance_url}/services/data/v60.0/query?q={quote(soql)}`.
- Strips Salesforce `"attributes"` metadata dict from every returned record (`L529`) and stores in `self.live_record_cache[f"{org_id}:{canonical}"]` with a **300-second TTL** (`L469`).
- **Cache Bypass on Field Selection**: If `selected_fields` contains fields not present in the first 5 cached records (`cache_missing_selected`), `query_records` automatically bypasses the 300s cache and re-queries Salesforce (`L462–L468`).
- **Pagination Limit Behavior (`[PARTIALLY IMPLEMENTED]` for datasets > 2,000 records)**:
  - Duplicate scanning (`_ensure_object_scanned`, `duplicates.py` L88–L93) queries up to **`limit=200` records**.
  - Record browsing (`POST /api/salesforce/records/query`, `records.py` L93–L126) queries `limit=max(200, page * pageSize)` (max `pageSize=2000`) and slices `all_recs[start:end]` in Python (`pageSize=20` in UI).
  - **Note**: DQM does **not** follow Salesforce `nextRecordsUrl` cursor pagination for datasets larger than a single SOQL batch (`[NOT IMPLEMENTED]`).

### Single Record & Lookup Resolution (`[IMPLEMENTED]`)
- `GET /api/salesforce/record/{sObjectType}/{recordId}?refresh=true` (`records.py` L184–L192 -> `get_record()`, `record_service.py` L543–L574) fetches all fields of a specific record directly when opening Side-by-Side Comparison.
- `POST /api/salesforce/lookups/resolve` (`records.py` L62–L73 -> `resolve_lookup_names()`, `record_service.py` L626–L770) resolves 15/18-char reference IDs into display names via nested `__r` objects, `lookup_name_cache`, cached org records, or batched `SELECT Id, {nameField} FROM {targetObj} WHERE Id IN (...)` (50 IDs per chunk).

---

## 6. Error Handling `[IMPLEMENTED]`
- Non-queryable object (`desc.get("queryable") is False`): Raises `PermissionError` -> mapped to `HTTP 403` (`api/records.py` L140–L141).
- Non-200 Global Describe / Describe / SOQL response: Raises `RuntimeError(f"... (HTTP {resp.status_code}): {resp.text}")` -> mapped to `HTTP 500` (`api/records.py` L28–L29, L38–L39, L142–L143).
- Expired or missing Salesforce OAuth token: `query_records` returns empty cached list if disconnected (`L488–L495`), while `refresh_access_token` sets `token_status = "EXPIRED"` so UI prompts reconnection (`background.js` L557–L570).
- Frontend (`sidepanel.js` L2443–L2445): Catches query errors and displays them in `#liveQueryFeedback`.
