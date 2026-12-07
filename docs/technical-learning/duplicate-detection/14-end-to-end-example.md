# 14 – End-to-End Walkthrough Example (Salesforce `Lead`)

This walkthrough follows a concrete **Salesforce `Lead`** dataset from object selection to final duplicate group & side-by-side comparison using the actual code paths (`[IMPLEMENTED]`).

---

## Scenario Data

Suppose Org `00Dak000018GKPAEA4` (`Developer Edition OrgA`) contains these Leads (plus `Id` and `CreatedDate` metadata):

| Record ID (Internal Only) | `FirstName` | `LastName` | `Email` | `Phone` | `Company` | `Title` |
|---|---|---|---|---|---|---|
| `00Q...001` (**Lead A**) | `Amit` | `Patil` | `amit.patil@zenith.io` | `(900) 001-1001` | `Zenith Cloud` | `Director` |
| `00Q...002` (**Lead B**) | `Amit` | `Patil` | `amit.patil@zenith.io` | `+1 900-001-1001` | `Zenith Cloud Inc` | `VP Engineering` |
| `00Q...003` (**Lead C**) | `Amit` | `Patila` | `amit.patil@zenith.io` | `888-555-9999` | `Zenith Cloud` | *(blank)* |
| `00Q...004` (**Lead D**) | `Rose` | `Gonzalez` | `rose@gmail.com` | `512-757-6000` | `Edge Corp` | `Buyer` |
| `00Q...005` (**Lead E**) | `Sean` | `Forbes` | `sean@gmail.com` | `512-757-6000` | `Pacific Co` | `CFO` |

User selects **Object**: `Lead`, and **Selected Fields**: `FirstName`, `LastName`, `Email`, `Phone`, `Company`.

---

## Stage-by-Stage Execution Walkthrough

### Stage 1: Object Selection & Schema Discovery (`sidepanel.js` + `record_service.py` + `field_eligibility.py`)
1. User picks **`Lead`** in `#liveObjectSearchInput` (`sidepanel.js` L2214).
2. `closeAndResetComparisonWorkspace()` resets any previous workspace (`L2229`), sequences bump, and `loadEligibleFieldsForObject('Lead')` calls `GET /api/salesforce/objects/Lead/eligible-fields`.
3. `get_eligible_field_descriptors(desc)` filters out `Id`, `CreatedDate`, `LastModifiedDate`, `SystemModstamp`, `IsConverted`, returning friendly descriptors (`First Name`, `Last Name`, `Email`, `Phone`, `Company`, `Title`, etc.).
4. User checks `FirstName`, `LastName`, `Email`, `Phone`, `Company` -> `liveSelectedFields = ["FirstName", "LastName", "Email", "Phone", "Company"]`, UI shows **`5 of N selected`**.

### Stage 2: Record Query (`fetchLiveRecords` -> `POST /api/salesforce/records/query` + `/api/scan`)
1. Clicking **Detect Duplicates** (`#runDuplicateDetectionBtn`) triggers `fetchLiveAnalysis('Lead', { forceRefresh: true })` (`sidepanel.js` L4158).
2. `background.js` injects `X-Extension-Session-Token` and sends `POST /api/scan` (`{"sObjectType": "Lead", "defaultRegion": "US", "forceRefresh": true, "selectedFields": ["FirstName", "LastName", "Email", "Phone", "Company"]}`).
3. `_ensure_object_scanned()` (`api/duplicates.py` L48) calls `salesforce_record_service.query_records('Lead', limit=200, selected_fields=...)` which queries Salesforce `GET /services/data/v60.0/query?q=SELECT Id, FirstName, ... FROM Lead ORDER BY CreatedDate ASC LIMIT 200`, strips `"attributes"`, and caches clean dicts in RAM.

### Stage 3: Field Filtering & Normalization (`field_eligibility.py` + `normalizers.py`)
1. `filter_record_by_selected_fields()` keeps `Id` + the 5 selected fields (`Title` is dropped cleanly so `"Director"`/`"VP"`/`"CFO"` cannot interfere!).
2. `extract_business_fields_detailed()` maps:
   - `name`: `FirstName + LastName` (`"Amit Patil"` on A/B, `"Amit Patila"` on C, `"Rose Gonzalez"` on D, `"Sean Forbes"` on E)
   - `company`: `Company` (`"Zenith Cloud"`, `"Zenith Cloud Inc"`, `"Edge Corp"`, `"Pacific Co"`)
   - `email`: lowercased (`"amit.patil@zenith.io"`, `"rose@gmail.com"`, `"sean@gmail.com"`)
   - `phone`: `(900) 001-1001` -> digits `9000011001`; `+1 900-001-1001` -> digits `19000011001` -> 10-digit tail `9000011001`.
   - `NameStemmer.strip_legal_and_geo("Zenith Cloud Inc")` -> `"zenith cloud"` (`Inc` stemmed cleanly!).

### Stage 4: Candidate Blocking (`blocking.py`)
`CandidateBlockingEngine.extract_blocking_keys()` emits keys per Lead:
- **Leads A, B, C** share `email:amit.patil@zenith.io`, `dom:zenith.io`, `npfx:amitpati`, `ntok:amit`, `ctok:zenith`, `comp_nd:amit_zenith.io` -> pairs **(A,B), (A,C), (B,C)** become candidates!
- **Leads D & E** do **not** match on Email (`gmail.com` is in `FREE_EMAIL_DOMAINS`, and `"ro"` != `"se"` in `edom_l1`), **but** share `phone:5127576000` -> **(D,E)** is generated as a candidate pair for verification!

### Stage 5: Rule-Based Pairwise Scoring (`rapid_matcher.py`)
1. **Pair (Lead A, Lead B)**:
   - Name (`Amit Patil` vs `Amit Patil`): `sim = 1.0 >= 0.95` -> **`+50`**
   - Company (`Zenith Cloud` vs `Zenith Cloud Inc`): stemmed `1.0 >= 0.90`, `"Inc"` without conflicting suffix on A -> **`+25`**
   - Phone (`9000011001` == `9000011001`): **`+45`**
   - Email (`amit.patil@zenith.io` exact): **`+45`**
   - `raw = 165`, `0` conflicts, `4` strong matches -> clamped to **`100 / 100` (`CONFIRMED_DUPLICATE`)**.
2. **Pair (Lead A, Lead C)** & **(Lead B, Lead C)**:
   - Name (`Amit Patil` vs `Amit Patila`): fuzzy similarity `>= 0.95` -> **`+50`**
   - Company (`Zenith Cloud`): **`+25`**
   - Email (`amit.patil@zenith.io` exact): **`+45`** (`exact_email_matched = True`)
   - Phone (`9000011001` vs `8885559999`): **Phone conflict!** `conflicting_identity = True`, `conflicting_fields = ["Phone"]`, penalty waived to `0` (`exact_email_matched == True`), **Score Cap triggers at `69`**!
   - `raw = 120` -> capped at **`69 / 100` (`REVIEW_REQUIRED`)**.
3. **Pair (Lead D, Lead E)** (`Rose Gonzalez` vs `Sean Forbes` sharing phone `5127576000`):
   - Name (`< 0.65`): `-35` penalty
   - Company (`Edge Corp` vs `Pacific Co` `< 0.65`): `-25` penalty
   - Email (`rose@gmail.com` vs `sean@gmail.com`, public domain ignored & mailbox mismatch): `-25` penalty
   - Phone (`5127576000` exact): `+45`
   - `raw = 45 - 85 = -40` -> clamped to **`0 / 100` (`NOT_DUPLICATE`)**! Rejected!

### Stage 6: Complete-Linkage Clustering & Master Recommendation (`clustering.py` + `survivorship.py`)
1. Positive graph `adj` contains edges `(A,B)=100`, `(A,C)=69`, `(B,C)=69` (D and E have no edges!).
2. Anchor `A` starts clique `[A]`. `B` joins (`[A, B]`). `C` checks direct links to **all** members `{A, B}` — both exist -> clique **`[A, B, C]`** (`DUP-LEAD-001`, 3 records).
3. Group score = `min(100, 69, 69) = 69`; group classification = worst edge (`REVIEW_REQUIRED`); `conflictingFields = ["Phone"]`.
4. `select_suggested_master_detailed()` scores business completeness + valid email/phone + Lead priority fields (`FirstName`, `LastName`, `Company`, `Title`, `Status`...) -> recommends **Lead A** or **Lead B** (e.g. whichever has more populated business fields, never comparing `Id` or `CreatedDate`).

### Stage 7: UI Display & Side-by-Side Workspace (`sidepanel.js`)
1. KPI Row displays `Total: 5`, `Fetched: 5`, `Duplicate Groups: 1`, `Quality Issues: ...`.
2. `Duplicates (1)` tab shows card `DUP-LEAD-001`: `Match Score: 69/100 · Possible Rule Match`, **`3 duplicate records`**, Master recommendation, matching reasons, and `Conflicting Identity Fields: Phone`.
3. User clicks **Review & Compare** (`openDuplicateWorkspace`):
   - Side-by-Side Comparison Workspace loads with **Group Overview** showing all 3 records, pins Master fixed, shows `Comparing 1 of 2 duplicate records`, lets user click **Next Record** (`2 of 2`) while preserving field selections, and lets user inspect **Match Breakdown & Business Data Completeness** (`scoreCalculation.formula` showing exact `69 / 100` reconciliation).
