# 07 – Matching Engine Deep Dive

Every formula, threshold, penalty, and cap below comes **directly** from:
- `backend-python/app/matching/normalizers.py`
- `backend-python/app/matching/blocking.py`
- `backend-python/app/matching/matching_config.py`
- `backend-python/app/matching/field_eligibility.py`
- `backend-python/app/matching/rapid_matcher.py`

All matching logic is **rule-based and deterministic** (`isCalibratedProbability: False`, `rapid_matcher.py` L1105). It does `[NOT IMPLEMENTED]` statistical probability calibration or ML model inference.

---

## A. Normalization (`normalizers.py`) `[IMPLEMENTED]`

| Signal | Class & Method | Transformation Rules |
|---|---|---|
| **Email** | `EmailNormalizer.parse`, `strip_local_separators`, `is_initial_lastname_match`, `is_public_domain` (`L39–L94`) | Lowercases & trims email; splits `(local, domain)` at `@`. `strip_local_separators` strips `+subaddress` and removes `.`, `_`, `-` from local part. `is_initial_lastname_match` recognizes corporate aliases like `dmiller` vs `dave.miller` or `davem` (requiring `len(last) >= 3`). Checks `FREE_EMAIL_DOMAINS` (33 consumer domains: `gmail.com`, `yahoo.com`, `outlook.com`, `hotmail.com`, `icloud.com`, `proton.me`, `zoho.com`, etc.). |
| **Phone** | `PhoneNormalizer.clean_digits`, `normalize_e164` (`L96–L132`) | Strips extensions matching `\s*(?:ext\|x\|extension)\.?\s*\d+$`. `clean_digits` keeps digits only (`\D` removed). `normalize_e164` uses Google `phonenumbers` with `default_region` (`"US"` default). Matcher compares **last 10 digits** (`digits[-10:]`) when `len(digits) >= 7` (`rapid_matcher.py` L522–L528). |
| **Name & Company** | `NameStemmer.strip_legal_and_geo`, `extract_legal_suffix`, `normalize_suffix`, `extract_geographic_token` (`L134–L180`) | Extracts legal suffix (`corp`, `inc`, `llc`, `ltd`, `gmbh`, `pvt ltd`, `sa`, `co`, `company`), normalizing synonyms (`corporation -> corp`, `incorporated -> inc`, `limited -> ltd`, `company -> co`). Extracts regional qualifiers (`uk`, `united kingdom`, `singapore`, `usa`, `united states`, `london`, `apac`, `emea`, `germany`, `india`, `california`, `new york`, `dallas`, `chicago`). `strip_legal_and_geo` removes leading `"the "`, geo qualifier, legal suffix, punctuation, and lowercases. |
| **Address** | `AddressNormalizer.normalize_text`, `normalize_postal`, `build_address_profile` (`L183–L247`) | Strips punctuation, lowercases, normalizes 17 USPS-style abbreviations (`street->st`, `avenue->ave`, `boulevard->blvd`, `drive->dr`, `road->rd`, `suite->ste`, `north->n`, etc.). `normalize_postal` removes spaces and strips US ZIP+4 (`94105-1234 -> 94105`). Concatenates Billing / Mailing / Lead (`""`) / Shipping / Other components into one profile string. |
| **Numeric, Date, Picklist, Boolean, Reference** | `rapid_matcher.py` L935–L945 | Numbers (`int`, `double`, `currency`, `percent`) cast via `float(v1) == float(v2)`. `date`, `boolean`, `picklist`, `multipicklist`, and `reference` compare `v.strip().lower()` for exact equality. General business text runs through `AddressNormalizer.normalize_text()` before token sort ratio. |

---

## B. Candidate Blocking (`blocking.py`) `[IMPLEMENTED]`

Comparing every record against every other record is $O(N^2)$ (e.g., 19,900 comparisons for 200 records). Blocking builds an inverted index `buckets[key] -> [record_indices]` so only records sharing at least one blocking key become candidate pairs:

- **Email keys (`EMAIL`)**: `email:{full_email}`; if `@` present & stripped local part `>= 3` chars: `edom_l1:{domain}:{local_clean[:2]}` (both public and corporate), plus `edom_last:{domain}:{local_clean[-3:]}` for **non-free domains only**. Notice two completely different `gmail.com` mailboxes like `alice@gmail.com` and `bob@gmail.com` NEVER share a blocking key (`blocking.py` L123–L132).
- **Phone key (`PHONE`)**: `phone:{digits[-10:]}` if `len(digits) >= 7` (`L135–L141`).
- **Domain key (`DOMAIN`)**: `dom:{website_or_corporate_email_domain}` (excludes `FREE_EMAIL_DOMAINS`, `L155–L167`).
- **Name keys (`NAME`)**: `npfx:{compact_alnum[:8]}`, up to 2 non-stop tokens `ntok:{tok}`, and Jellyfish Metaphone `nmeta:{metaphone[:4]}` (`L170–L186`).
- **Company keys (`COMPANY`)**: `cpfx:{compact[:8]}`, up to 2 `ctok:{tok}`, and `cdom:{domain}` (`L189–L200`).
- **Composite keys (`COMPOSITE`)**: `comp_np:{first4}_{phone_last4}`, `comp_nd:{first4}_{domain}`, `comp_nc:{first5}_{city5}` (`L202–L215`).
- **Selected / Custom Business Text/Value key**: When `selected_fields` is provided OR standard `(email, phone, name, company)` are all blank, `btext:{field_lower}:{alnum[:12]}` (`L144–L152`) indexes text, numeric, date, picklist, and `__c` custom fields cleanly.
- **Mega-Bucket Guard**: If any bucket exceeds `max_block_size` (default `50`), records in that bucket are sorted by stemmed Name/Company and paired only within a sliding window `mega_block_window = 8` (`L247–L264`).
- **Missing Values**: Blank fields emit no blocking key, so two records missing an Email never collide on an empty email key.

---

## C & D. Matching Methods, Weights, Penalties, Caps & Thresholds (`rapid_matcher.py`)

### 1. Configured Weights (`matching_config.py` L9–L18, editable & persisted in `matching-config.json`)

| Parameter | Default | Applied When |
|---|---|---|
| `nameWeight` | `50` | `>= 0.95`: `100%` (50); `>= 0.85`: `80%` (40); `>= 0.70`: `50%` (25). `< 0.65` (without suffix/geo conflict): `0` pos, **-35 conflict penalty** (waived to `0` if `exact_email_matched`). Uses `max(fuzz.token_sort_ratio / 100, jellyfish.jaro_winkler_similarity(stem1, stem2))`. (`L292`, `L315–L405`). |
| `secondaryFieldWeight` (Company on Leads) | `25` | `>= 0.90`: `100%` (25); `>= 0.72`: `65%` (16); `< 0.65`: **-25 conflict penalty** (waived to `0` if `exact_email_matched`). (`L443–L485`). |
| `phoneWeight` | `45` | 10-digit tail exact match (`digits[-10:]`): `45`. If both `>= 7` digits & differ: **penalty = `0` if `exact_email_matched`, `5` if `name_sim >= 0.92`, else `20`**. (`L528–L552`). |
| `emailWeight` | `45` | **Tier 1 Exact (`e1 == e2`)**: `45`.<br>**Tier 2a Public Domain Same**: if `strip_local_separators` equal or `local_sim >= 0.85` -> `round(45 * 0.65) = 29`; else **`0` pos and `-25` penalty** (public domain ignored + mailbox mismatch).<br>**Tier 2b Corporate Domain Same**: if `strip_local_separators` equal, `is_initial_lastname_match`, or `local_sim >= 0.72` -> `round(45 * 0.70) = 32`; else **`+10` corporate domain similarity and `-20` mailbox conflict**.<br>**Tier 3 Different Domains**: if `local1 == local2` and domain typo similarity `>= 0.85` -> `round(45 * 0.60) = 27`; else if both domains valid -> **`-25` penalty**. (`L598–L715`). |
| `domainWeight` | `20` | Evaluated only if `website1 or website2` present and both have non-free domain: exact match `+20`, mismatch `0` (`L750–L775`). |
| `addressWeight` | `25` | `AddressNormalizer.build_address_profile` + `fuzz.token_sort_ratio / 100`: `>= 0.85`: `25`; `>= 0.70`: `15`; `< 0.70`: `0` (`L799–L843`). |
| `secondaryFieldWeight` (Supporting & Custom `__c` fields) | `25` (dynamic in multi-select/custom) | Numeric (`float` equality), Date/Boolean/Picklist/Reference (`lower()` exact equality), Text (`fuzz.token_sort_ratio` on normalized text `>= 0.90`). Contribution if match (`sim >= 0.90`): `eff_sec_w` (`round(100 / N)` when `>= 2` `selectedFields`; `max(sec_w, round(100 / min(6, pending)))` on custom objects lacking core fields; `10` if identity conflict already flagged; else `sec_w`, capped at max 2 supporting hits unless selected or custom-only; skipped if default-mode primary score already `>= 60`). (`L879–L973`). |
| `legalSuffixPenalty` | `25` | Deducted when both names have legal suffixes whose normalized forms differ (e.g. `Inc.` vs `LLC`) (`L321–L337`). |
| `geographicPenalty` | `20` | Deducted when regional tokens differ (e.g. `UK` vs `Singapore`) OR only one record carries a regional suffix (`Parent` vs `Subsidiary`) (`L339–L369`). |

### 2. Single-Field Weight Floor & Multi-Field Score Caps (`rapid_matcher.py` L291–L296, L1051–L1083)

1. **Single-Field Mode (`len(selectedFields) == 1`)**: Boosts weight floor so 1 selected field can surface candidates (`eff_name_w >= 65`, `eff_phone_w >= 75`, `eff_email_w >= 75`, `eff_comp_w >= 65`, `eff_addr_w >= 65`, `eff_sec_w >= 65`), **AND caps final score at `79 / 100`** (`"Capped below 80/100 in single-field match mode"`).
2. **Conflict Cap (`conflicting_identity == True`)**: Caps final score at **`69 / 100`** (`L1058–L1060`).
3. **`< 2` Strong Matches Cap**: If `< 2` fields matched with `positiveContribution > 0 and similarity >= 0.70` (without suffix/geo conflict), caps score at **`79 / 100`** (`L1064–L1066`). A single matching field never hits `100/100` (`L1066`).
4. **Final Score & Classification**:
   - `raw_score = positive_total - penalty_total`
   - `final_score = max(0, min(score_cap, raw_score))`
   - If `conflicting_identity or conflicting_suffix or conflicting_geo`: `REVIEW_REQUIRED` (`final_score >= 45`) else `NOT_DUPLICATE`.
   - Else: **`>= 85` -> `CONFIRMED_DUPLICATE`**, **`>= 65` -> `POSSIBLE_DUPLICATE`**, **`>= 45` -> `REVIEW_REQUIRED`**, **`< 45` -> `NOT_DUPLICATE`**.

---

## E. Real Worked Calculation Examples (From Unit Tests & Actual Formulas)

| Scenario | Test / Code Reference | Step-by-Step Formula | Final Score & Class |
|---|---|---|---|
| **1. Exact Duplicate (`Sarah Connor` vs `Sara Connor`)** | `test_simplified_matching_and_selection.py` / `api/duplicates.py` L152–L171 | Name `Sarah Connor` vs `Sara Connor`: high similarity -> `+50`. Email `sconnor@cyberdyne.com` exact -> `+45`. Phone `5550189922` vs `555-018-9922` normalized match -> `+45`. `raw = 140`, `matched_strong_fields = 3`, clamped to `100`. | **`100 / 100` · `CONFIRMED_DUPLICATE`** |
| **2. Partial Fuzzy Match (`David Miller` + `dmiller@` vs `Dave Miller` + `dave.miller@`)** | `test_simplified_matching_and_selection.py` L128–L135 | Name fuzzy match (`>= 0.85`) -> `40` or `45`; Corporate initial+lastname email `dmiller@zenithcloud.io` vs `dave.miller@zenithcloud.io` -> `round(45 * 0.70) = 32`; Phone `555-012-3456` exact -> `+45`. Total `>= 117`, clamped to `100`. | **`100 / 100` · `CONFIRMED_DUPLICATE`** |
| **3. Different Email (`@acme.com` vs `@other.com` on same name)** | `rapid_matcher.py` L695–L710, L1058–L1074 | Exact Name (`+50`), Conflicting Email (`0` pos, `-25` pen, sets `conflicting_identity = True`). `raw = 25 < 45`. (If Phone `+45` also matches, `raw = 70` -> capped at **`69` `REVIEW_REQUIRED`**). | **`25` (`NOT_DUPLICATE`)** or **`69` (`REVIEW_REQUIRED` with phone)** |
| **4. Same Name, Different Phone (`Amit Patil` Lead cluster)** | `rapid_matcher.py` L540, L1058–L1074 (seen in live Lead cluster `DUP-LEAD-002`) | Exact/high Name `+50`, Company/Email match `+45` -> `95+`, Phone differs -> `conflicting_identity = True`, `phone_pen = 0` if exact email else `5` (since `name_sim >= 0.92`). Score capped at **`69`**. | **`69 / 100` · `REVIEW_REQUIRED` (UI: `Possible Rule Match`, Conflicting: `Phone`)** |
| **5. Different First & Last Name Sharing Office Phone (`Rose Gonzalez` vs `Sean Forbes`, `(512) 757-6000`)** | `test_simplified_matching_and_selection.py` L93–L117 | Name `Rose Gonzalez` vs `Sean Forbes`: `< 0.65` -> `-35` penalty; Email `rose@edge.com` vs `sean@edge.com`: shared corporate domain `+10` minus mailbox conflict `-20`; Phone `(512) 757-6000`: `+45`. `raw = (10 + 45) - (35 + 20) = 0`. | **`0 / 100` · `NOT_DUPLICATE`** |
| **6. Same Public `gmail.com` Domain (`alice.smith@gmail.com` vs `bob.jones@gmail.com`)** | `test_simplified_matching_and_selection.py` L119–L126 | Blocked early in Candidate Blocking (`0` candidate pairs). Even if evaluated directly: `is_public == True` & `local_sim < 0.85` -> `0` pos, `-25` penalty, clamped to `0`. | **`0 / 100` · `NOT_DUPLICATE`** |
| **7. Legal Suffix Conflict (`Acme Corp Inc.` vs `Acme Corp LLC`)** | `test_matching_and_quality.py` / `rapid_matcher.py` L321–L337 | Name stem `acme` matches (`+50`), differing legal suffix `inc` vs `llc` -> `conflicting_suffix = True`, `-25` suffix penalty. `raw = 25` (or if capped at `< 85` even with phone, forced to `REVIEW_REQUIRED`). | **`25 / 100` `NOT_DUPLICATE`** (or `REVIEW_REQUIRED` if phone/addr raise `score >= 45`) |
| **8. Custom Object Numeric + Percent (`Lubrication_Assessment__c` / `Bundle_Product__c`)** | `test_simplified_matching_and_selection.py` `test_custom_object_numeric_picklist_date_and_percent_discovery_and_matching` | `Bundle_Product__c` with `selectedFields = ["Product_Name__c", "Quantity__c"]`: `eff_sec_w = round(100 / 2) = 50`. Name (`+50`) + exact numeric `1.0 == 1.0` (`+50`) = `100 / 100` (`CONFIRMED_DUPLICATE`). Note: matching on `Quantity__c` alone caps at **`65` / `79` max** (`single_field_mode` + `< 2` fields). | **`100 / 100` (`2` fields)** / **`<= 79` (`1` field)** |
