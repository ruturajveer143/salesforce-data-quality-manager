# 05 – Dynamic Object and Field Selection

This document explains how DQM dynamically discovers selectable objects and business fields, handles labels vs API names, supports `Select All` and `Clear (Use All)`, and propagates user field selections into SOQL and duplicate detection.

---

## 1. Object Retrieval & Display (`[IMPLEMENTED]`)

1. **Trigger**: Focusing `#liveObjectSearchInput`, typing in it (250ms debounce), or clicking the object `#liveObjectRefreshBtn` calls `searchLiveObjects(query, forceRefresh)` (`extension/sidepanel/sidepanel.js` L2116–L2285).
2. **Backend Call**: `GET /api/salesforce/objects?includeUnsupported=true[&q=...][&refresh=true]`.
3. **Standard vs Custom Display**:
   - Each dropdown row renders `obj.label` (`(obj.name)`), a type badge (`Standard`, `Custom`, or `Managed ({ns})` using `.badge-standard` or `.badge-custom`), and a clean capability badge (`Duplicate Detection Supported`, `Read-Only / Queryable Only`, or `Not Supported`).
   - Clicking an item sets `#liveObjectSelectedValue` and `#liveObjectSearchInput`, cancels in-flight async requests from any previous object, closes any open Side-by-Side Comparison Workspace (`closeAndResetComparisonWorkspace()`), resets KPIs/tabs/clusters, and calls both `loadEligibleFieldsForObject(targetObj)` and `fetchLiveRecords('FIRST')`.

---

## 2. Dynamic Field Metadata Retrieval & Eligibility Rules (`[IMPLEMENTED]`)

When an object is selected, `loadEligibleFieldsForObject(sObjectType)` (`sidepanel.js` L2368–L2388) calls:
`GET /api/salesforce/objects/{sObjectType}/eligible-fields` (`api/records.py` L42–L59) -> `get_eligible_field_descriptors(desc)` (`app/matching/field_eligibility.py` L121–L182).

### Supported vs Excluded Field Types

| Category | Status in Eligible Field Selector | Reason & Exact Source |
|---|---|---|
| **Text & Identity**: `string`, `email`, `phone`, `url`, `textarea`, `combobox` | **Included** | Core business identity & text matching signals (`MATCH_CANDIDATE_TYPES`, `field_eligibility.py` L75–L83). |
| **Structured Choice & Relational**: `picklist`, `multipicklist`, `reference`, `boolean` | **Included** | Selectable on both standard and custom objects (`field_eligibility.py` L81–L90). |
| **Numbers & Custom Dates**: `int`, `double`, `currency`, `percent`, `date` (for `Birthdate` or custom `*__c`) | **Included** | Added specifically so numeric/percentage custom objects (e.g. `Lubrication_Assessment__c`, `Bundle_Product__c`) expose all business fields (`field_eligibility.py` L84–L88, L307). |
| **System & Audit Fields**: `Id`, `CreatedDate`, `LastModifiedDate`, `SystemModstamp`, `OwnerId`, `RecordTypeId`, `IsDeleted`, `LastActivityDate`, etc. | **Excluded** | Technical Salesforce metadata (`SYSTEM_NON_BUSINESS_FIELDS`, `L7–L52`); never valid indicators of real-world entity identity. |
| **Calculated / Formula / Auto-Number / Non-Editable** | **Excluded** | `autoNumber == True`, `calculated == True`, or `createable == False and updateable == False` (`L274–L284`), **except** standard CRM `Name` (`FirstName` + `LastName`) so users can select `"Full Name"` (`L147–L153`). |
| **Technical Non-Matching Types**: `id`, `datetime`, `time`, `base64`, `complexvalue`, `encryptedstring`, `datacategorygroupreference`, `anytype`, `address` (compound), `location` | **Excluded** | `NON_MATCHING_TYPES` (`L62–L73`). Note: Individual address sub-fields (`BillingStreet`, `City`, etc.) ARE `string` and included. |
| **Non-Custom System/Tracking Dates**: `*date` where not `*__c` and not `birthdate`, or `*stamp` | **Excluded** | Prevents `LastViewedDate`, `LastReferencedDate`, `CreatedDate`, `EmailBouncedDate` from creating accidental date matches (`L305–L308`). |

### Sorting & Labels
- `get_eligible_field_descriptors` classifies each field into a UI category (`Identity & Name`, `Contact Details`, `Company & Role`, `Address`, `Business Fields`, `Numbers & Metrics`, `Dates`, `Relationships`).
- For custom/non-person objects (`not has_person_parts`), **custom `__c` fields sort before standard fields** (`L181`), ensuring business fields appear immediately at the top.
- Each checkbox pill (`sidepanel.js` L2321–L2331) displays `field.label` cleanly alongside `badgeText`. When the header `Advanced` toggle is ON, the exact API name (`field.name`) is shown instead of the category badge (`L2328`).
- Filtering via `#liveFieldFilterInput` matches case-insensitively across `f.label`, `f.name`, `f.type`, and `f.category` (`L2302–L2311`).

---

## 3. Select All, Clear (Use All), and Default Behavior (`[IMPLEMENTED]`)

| Action | UI Control & Handler (`sidepanel.js`) | `liveSelectedFields` State | Badge Text (`#liveFieldSelectionStatus`) | Backend Behavior |
|---|---|---|---|---|
| **Default (No checkboxes checked)** | Initial load or manual uncheck all | `[]` (empty array) | `All {N} eligible fields (default)` | `selectedFields: null` -> uses **all eligible business fields** for that object (`field_eligibility.py` L212–L214). |
| **Select All** | `#selectAllMatchFieldsBtn` (`L4174–L4179`) | `[f1, f2, ..., fN]` (every eligible field in `liveEligibleFieldsMeta`) | `{N} of {N} selected` | `selectedFields: [...]` -> restricts SOQL extra-field ensures and matching strictly to those field names. |
| **Clear (Use All)** | `#clearMatchFieldsBtn` (`L4181–L4186`) | `[]` | `All {N} eligible fields (default)` | Same as Default (`selectedFields: null`). |
| **Partial Selection (1+ fields)** | `.live-match-field-cb` change (`L2333–L2346`) | Exact checked API names `['FirstName', ...]` | `{k} of {N} selected` | Blocking & scoring evaluate **only** the selected fields (`filter_record_by_selected_fields`, `L202–L241`). |

---

## 4. Real Trace Examples

### Example 1: Standard Object `Lead` with `['FirstName', 'LastName', 'Email', 'Phone']`

1. **Extension UI (`sidepanel.js`)**: User selects `Lead`, searches/checks `First Name`, `Last Name`, `Email`, `Phone`. `liveSelectedFields = ['FirstName', 'LastName', 'Email', 'Phone']`.
2. **API Request (`sidepanel.js` L2555–L2565)**: `POST /api/scan` carries JSON `"selectedFields": ["FirstName", "LastName", "Email", "Phone"]`.
3. **API Validation (`api/duplicates.py` L261–L262)**: `normalize_selected_fields()` deduplicates into `['FirstName', 'LastName', 'Email', 'Phone']`.
4. **SOQL Retrieval (`record_service.py` L407–L421)**: `Lead` is in `STANDARD_OBJECT_FIELDS`, so all standard Lead columns plus any selected fields are queried. If cached Lead records lack a selected field, cache is bypassed (`L462–L468`).
5. **Candidate Blocking & Pair Matching**:
   - `filter_record_by_selected_fields()` strips each working Lead copy down to **only** `Id`, `FirstName`, `LastName`, `Email`, `Phone` (`Company`, `Title`, `Status`, `BillingCity`, etc. are removed!).
   - `CandidateBlockingEngine.extract_blocking_keys()` blocks only using those values (`email:*`, `edom_l1:*`, `phone:*`, `dom:*` from corporate email, `npfx:*`/`ntok:*`/`nmeta:*` from `FirstName + LastName`, `comp_np:*`).
   - `RapidIdentityMatcher.evaluate_detailed()` scores Name (`FirstName + LastName`), Phone, and Email only. `Company`, `Address`, and unselected custom fields do **not** contribute positive points or penalties and appear under `ignoredFields` as `"Not in user-selected duplicate detection fields"` (`rapid_matcher.py` L1012–L1020).

### Example 2: Custom Object `Bundle_Product__c`

1. **Object Discovery**: `list_global_objects()` returns `Bundle_Product__c` (`custom: true`, `type: "Custom"`, `queryable: true`, `duplicateDetectionSupported: true`, `mergeStrategy: "CUSTOM_CONSOLIDATION"`).
2. **Eligible Fields (`eligible-fields`)**: Salesforce Describe returns 5 eligible business fields prioritized with `__c` first: `Product_Name__c` (`string`), `Price__c` (`currency`), `Quantity__c` (`double`), `Product_Master__c` (`reference`), and standard `CurrencyIsoCode` (`picklist`). System fields (`Id`, `CreatedDate`, `OwnerId`, auto-number `Name` `PC-0001` if auto-numbered) are excluded from `MATCH_CANDIDATE_TYPES` scoring.
3. **All Eligible Fields vs Selected (`['Product_Name__c', 'Quantity__c']`)**:
   - Default (All): `_select_soql_fields_from_describe` puts `Id`, `Name`, custom `__c` fields first (`L431–L442`). Matches use custom text/number comparisons (e.g. in live verification on Org `00Dak000018GKPAEA4`, default produced `8` clusters, whereas selecting `['Product_Name__c', 'Quantity__c']` only recalculated dynamic weights `eff_sec_w = round(100 / 2) = 50` and found `11` clusters across `30` records).
