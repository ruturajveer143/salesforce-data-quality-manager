# 09 – API Reference and Request/Response Examples

All endpoints below are served locally on `http://127.0.0.1:8080`.

## Security & Authentication Rules (`app/core/middleware.py`) `[IMPLEMENTED]`
- **Loopback Only**: Client IP must be `127.0.0.1`, `::1`, or `testclient` (else `403`).
- **Strict Origin**: Browser `Origin` header, when present, must equal `chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk` (else `403`).
- **Session Token**: Every `/api/*` route **except** `PUBLIC_PATHS` (`/api/system/health`, `/api/system/status`, `/api/system/shutdown`, `/api/security/pair`, `/api/security/handshake`) requires header `X-Extension-Session-Token` (256-bit hex, 900s TTL; `401` if invalid/missing).

---

## 1. Endpoint Reference Table

| HTTP Method | API Route | Purpose | Key Request Params / Body | Auth Required | Source File |
|---|---|---|---|---|---|
| `GET` | `/api/system/health` (alias `/api/system/status`) | Health, uptime, pairing & active org telemetry | None | Public (loopback) | `app/api/system.py` L16 |
| `POST` | `/api/security/handshake` | Exchange Native Messaging HMAC assertion for 256-bit session token | `Origin` header + `{"bootstrapAssertion": {extensionId, timestamp, nonce, signature}}` | Public + Strict `Origin` | `app/api/security.py` L22 |
| `POST` | `/api/security/rotate` | Issue fresh session token (60s grace window on old token) | `Origin` header + `X-Extension-Session-Token` | Strict `Origin` (+ token in worker) | `app/api/security.py` L96 |
| `GET` / `POST` | `/api/oauth/config` | Read or save Salesforce Connected App `clientId`, `loginEnv`, `redirectUri`, `scopes` | POST: `{clientId, loginEnv, redirectUri, scopes}` | Yes (`X-Extension-Session-Token`) | `app/api/oauth.py` L44, L55 |
| `POST` | `/api/oauth/initiate` | Start PKCE OAuth authorization URL generation | `{environment, clientId, redirectUri}` | Yes | `app/api/oauth.py` L126 |
| `POST` | `/api/oauth/callback` | Exchange OAuth authorization `code` + PKCE verifier for tokens | `{transactionId, state, code, redirectUri}` | Yes | `app/api/oauth.py` L139 |
| `GET` | `/api/oauth/status` | Check active org OAuth connectivity & auto-refresh RAM token | None | Yes | `app/api/oauth.py` L70 |
| `POST` | `/api/oauth/refresh` | Manually trigger refresh_token exchange | None | Yes | `app/api/oauth.py` L153 |
| `GET` | `/api/oauth/orgs` | List all authorized/mock orgs (`to_safe_dict`) | None | Yes | `app/api/oauth.py` L179 |
| `POST` | `/api/oauth/switch-org` | Switch active org ID cleanly | `{orgId}` | Yes | `app/api/oauth.py` L189 |
| `POST` | `/api/context/detect-org` | Match active Salesforce tab host/orgId to saved OAuth org | `{hostname, origin, environment, myDomain, detectedOrgId}` | Yes | `app/api/oauth.py` L204 |
| `GET` | `/api/salesforce/objects` | Global Describe discovery (Standard, Custom `__c`, Managed) | Query: `q`, `refresh`, `includeUnsupported` | Yes | `app/api/records.py` L12 |
| `GET` | `/api/salesforce/describe/{sObjectType}` | Raw cached Salesforce Object Describe metadata | Path `sObjectType` | Yes | `app/api/records.py` L32 |
| `GET` | `/api/salesforce/objects/{sObjectType}/eligible-fields` | Filtered eligible business fields for Field Selector UI | Path `sObjectType` | Yes | `app/api/records.py` L42 |
| `GET` / `POST` | `/api/salesforce/records/query` | Dynamic SOQL fetch & paginated slice | `{sObjectType, action, page, pageSize, limit, selectedFields, forceRefresh}` | Yes | `app/api/records.py` L76 |
| `GET` | `/api/salesforce/record/{sObjectType}/{recordId}` | Fetch single full live record by ID | Path `sObjectType`, `recordId`; query `refresh` | Yes | `app/api/records.py` L184 |
| `POST` | `/api/salesforce/lookups/resolve` | Resolve 15/18-char reference IDs to display names | `{sObjectType, records}` | Yes | `app/api/records.py` L62 |
| `POST` | `/api/salesforce/records/completeness` | Pairwise business-field completeness stats | `{sObjectType, masterRecord, secondaryRecord}` | Yes | `app/api/records.py` L168 |
| `POST` | `/api/scan` | Execute SOQL fetch + blocking + matching + clustering + quality audit | `{sObjectType, defaultRegion, enforceExplicitCountryCode, forceRefresh, selectedFields, blockingStrategies, maxBlockSize}` | Yes | `app/api/duplicates.py` L247 |
| `GET` | `/api/duplicates/{sObjectType}` | Fetch cached or scanned duplicate clusters | Query `defaultRegion`, `selectedFields` | Yes | `app/api/duplicates.py` L301 |
| `POST` | `/api/duplicates/explain` | Field-by-field explainability & formula reconciliation for a pair | `{sObjectType, clusterId, masterRecordId, secondaryRecordId, masterRecord, secondaryRecord, selectedFields}` | Yes | `app/api/duplicates.py` L343 |
| `GET` / `POST` | `/api/matching/config` (+ `/reset`) | Read, update, or reset matching weights/penalties | `{weights: {nameWeight, phoneWeight, ...}}` | Yes | `app/api/duplicates.py` L320–L340 |

---

## 2. Actual Masked JSON Examples

### `POST /api/security/handshake`
**Request:**
```json
{
  "bootstrapAssertion": {
    "extensionId": "ikjppnacdcbkblmpnlaeaaofmnopgbjk",
    "timestamp": 1764840000,
    "nonce": "9f81c2e4a7b3d102e45f67890123abcd",
    "signature": "<64-char-hmac-sha256-hex>"
  }
}
```
**Response (`200 OK`):**
```json
{
  "sessionToken": "<256-bit-64-char-hex-session-token>",
  "expiresInSeconds": 900,
  "expiresAt": 1764840900,
  "tokenType": "256-bit-hex",
  "status": "CONNECTED",
  "authMode": "NATIVE_MESSAGING_BOOTSTRAP"
}
```
**Error (`403 Forbidden`):** `{"error": "Forbidden: Bootstrap assertion rejected (NONCE_REPLAY).", "status": "BOOTSTRAP_REJECTED", "reason": "NONCE_REPLAY"}`

---

### `GET /api/salesforce/objects/Lubrication_Assessment__c/eligible-fields`
**Response (`200 OK`):**
```json
{
  "sObjectType": "Lubrication_Assessment__c",
  "objectLabel": "Lubrication Assessment",
  "duplicateDetectionSupported": true,
  "unsupportedReason": null,
  "fieldCount": 21,
  "fields": [
    {
      "name": "Dedicated_Lubrication_Personnel__c",
      "label": "Dedicated Lubrication Personnel",
      "type": "percent",
      "custom": true,
      "updateable": true,
      "createable": true,
      "category": "Numbers & Metrics"
    }
  ]
}
```

---

### `POST /api/scan`
**Request (Lead with 4 selected fields):**
```json
{
  "sObjectType": "Lead",
  "source": "LIVE",
  "defaultRegion": "US",
  "enforceExplicitCountryCode": false,
  "forceRefresh": true,
  "selectedFields": ["FirstName", "LastName", "Email", "Phone"]
}
```
**Response (`200 OK`, shortened cluster payload):**
```json
{
  "sObjectType": "Lead",
  "totalRecords": 143,
  "duplicateCount": 120,
  "duplicateRecordCount": 120,
  "clustersCount": 13,
  "duplicateClusterCount": 13,
  "qualityIssuesCount": 143,
  "qualityIssueCount": 143,
  "selectedFieldsUsed": ["FirstName", "LastName", "Email", "Phone"],
  "blockingStats": {
    "totalRecords": 143,
    "totalBlocks": 18,
    "cappedMegaBlocks": 0,
    "candidatePairsCount": 54,
    "positiveEdgesCount": 42,
    "clustersCount": 13
  },
  "clusters": [
    {
      "clusterId": "DUP-LEAD-002",
      "confidenceScore": 69,
      "matchClassification": "REVIEW_REQUIRED",
      "matchingSignals": ["High Name Similarity", "Exact Email Match"],
      "responsibleFields": ["First Name + Last Name", "Email"],
      "conflictingFields": ["Phone"],
      "selectedFieldsUsed": ["FirstName", "LastName", "Email", "Phone"],
      "recordCount": 10,
      "suggestedMasterId": "00Qak0000000001AAA",
      "masterSelectionReason": "Recommended based on highest field completeness and business quality (9 populated fields, quality score 36)",
      "records": [{"Id": "00Qak0000000001AAA", "FirstName": "Amit", "LastName": "Patil", "Email": "lead1@example.com"}]
    }
  ]
}
```

---

### `POST /api/duplicates/explain`
**Request:**
```json
{
  "sObjectType": "Lead",
  "clusterId": "DUP-LEAD-002",
  "masterRecordId": "00Qak0000000001AAA",
  "secondaryRecordId": "00Qak0000000002AAA"
}
```
**Response (`200 OK`):**
```json
{
  "sObjectType": "Lead",
  "clusterId": "DUP-LEAD-002",
  "clusterConfidenceScore": 69,
  "backendConfidenceScore": 69,
  "classification": "REVIEW_REQUIRED",
  "scoringModel": "Rule-Based Match Score (0-100 pts, uncalibrated)",
  "isCalibratedProbability": false,
  "comparedFields": [
    {
      "fieldName": "FirstName + LastName",
      "fieldLabel": "First Name + Last Name",
      "masterValue": "Amit Patil",
      "duplicateValue": "Amit Patil",
      "fieldWeight": 50,
      "similarity": 1.0,
      "positiveContribution": 50,
      "negativePenalty": 0,
      "netContribution": 50,
      "outcome": "MATCH"
    }
  ],
  "negativeEvidence": [],
  "ignoredFields": [
    {"fieldName": "Id", "fieldLabel": "Record ID", "category": "Excluded Schema Field", "reason": "System / audit / read-only field — never used as a matching signal"}
  ],
  "scoreCalculation": {
    "positiveTotal": 95,
    "penaltyTotal": 0,
    "rawScore": 95,
    "clamped": true,
    "capApplied": 69,
    "capReason": "Capped at 69/100 due to conflicting identity fields (Phone)",
    "finalScore": 69,
    "classification": "REVIEW_REQUIRED",
    "formula": "95 (positive) - 0 (penalties) = 95 -> 69 / 100 (Capped at 69/100 due to conflicting identity fields (Phone))"
  }
}
```

### Standard Error Responses
- `401 Unauthorized`: `{"error": "Unauthorized: Invalid or missing 256-bit session token"}`
- `403 Forbidden` (non-loopback, bad Origin, bad bootstrap signature, non-queryable object): `{"error": "Forbidden: ..."}`
- `404 Not Found` (`/api/salesforce/record/...` miss or `/api/oauth/switch-org` miss)
- `500 Internal Server Error` (Salesforce SOQL/Describe REST error): `{"error": "Salesforce SOQL query failed (HTTP ...): ..."}`
