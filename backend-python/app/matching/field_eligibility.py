"""Metadata-driven Salesforce field eligibility for duplicate matching and survivorship."""

from __future__ import annotations

import sys
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

SYSTEM_NON_BUSINESS_FIELDS: Set[str] = {
    "id",
    "isdeleted",
    "createddate",
    "createdbyid",
    "lastmodifieddate",
    "lastmodifiedbyid",
    "systemmodstamp",
    "masterrecordid",
    "ownerid",
    "recordtypeid",
    "lastactivitydate",
    "lastvieweddate",
    "lastreferenceddate",
    "connectionreceivedid",
    "connectionsentid",
    "photourl",
    "jigsaw",
    "jigsawcompanyid",
    "jigsawcontactid",
    "cleanstatus",
    "dandbcompanyid",
    "ispartner",
    "iscustomerportal",
    "isemailbounced",
    "emailbouncedreason",
    "emailbounceddate",
    "attributes",
    "ismerged",
    "mergedintoid",
    "mergedat",
    "lastcurequestdate",
    "lastcuupdatedate",
    "islocked",
    "mayedit",
    "convertedaccountid",
    "convertedcontactid",
    "convertedopportunityid",
    "converteddate",
    "isconverted",
    "isunreadbyowner",
    "individualid",
    "activitymetricid",
    "oldvalue",
    "newvalue",
}

NON_EDITABLE_TYPES: Set[str] = {
    "id",
    "base64",
    "complexvalue",
    "encryptedstring",
    "datacategorygroupreference",
}

NON_MATCHING_TYPES: Set[str] = {
    "id",
    "datetime",
    "time",
    "base64",
    "complexvalue",
    "encryptedstring",
    "datacategorygroupreference",
    "anytype",
    "address",
    "location",
}

MATCH_CANDIDATE_TYPES: Set[str] = {
    "string",
    "email",
    "phone",
    "url",
    "textarea",
    "picklist",
    "multipicklist",
    "combobox",
    "int",
    "double",
    "currency",
    "percent",
    "date",
    "reference",
    "boolean",
}

NAME_LIKE_FIELDS: Tuple[str, ...] = ("Name", "Subject")
COMPANY_LIKE_FIELDS: Tuple[str, ...] = ("Company",)
EMAIL_LIKE_FIELDS: Tuple[str, ...] = ("Email", "npe01__HomeEmail__c", "npe01__WorkEmail__c")
PHONE_LIKE_FIELDS: Tuple[str, ...] = ("Phone", "MobilePhone", "HomePhone", "Fax")
URL_LIKE_FIELDS: Tuple[str, ...] = ("Website",)


def categorize_business_field(field_name: str, field_meta: Optional[Dict[str, Any]] = None) -> str:
    """Assigns a user-friendly category label for field selection UI."""
    fl = (field_name or "").lower()
    ftype = str((field_meta or {}).get("type") or "").lower()
    if fl in ("name", "firstname", "lastname", "middlename", "salutation", "suffix", "subject") or fl.endswith("name__c"):
        return "Identity & Name"
    if ftype in ("email", "phone", "url") or any(tok in fl for tok in ("email", "phone", "mobile", "fax", "website")):
        return "Contact Details"
    if fl in ("company", "title", "industry", "department", "sic", "siccode__c", "tickersymbol", "accountsource", "leadsource", "status", "rating", "type"):
        return "Company & Role"
    if any(tok in fl for tok in ("street", "city", "state", "postal", "zip", "country", "address")):
        return "Address"
    if ftype in ("int", "double", "currency", "percent"):
        return "Numbers & Metrics"
    if ftype == "date":
        return "Dates"
    if ftype == "reference":
        return "Relationships"
    return "Business Fields"


def get_eligible_field_descriptors(
    describe_meta: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Returns clean, user-friendly field metadata dictionaries eligible for
    duplicate detection, excluding system, audit, auto-number, and calculated fields.
    """
    if not describe_meta:
        return []

    raw_fields = describe_meta.get("fields", []) or []
    field_names_lower = {str(f.get("name") or "").lower(): f for f in raw_fields if f.get("name")}
    has_person_parts = ("firstname" in field_names_lower) or ("lastname" in field_names_lower)

    descriptors: List[Dict[str, Any]] = []
    seen_lower: Set[str] = set()

    for f in raw_fields:
        name = f.get("name")
        if not name:
            continue
        nl = name.lower()
        if nl in seen_lower:
            continue

        # Allow compound Name on Lead/Contact alongside FirstName/LastName as long as it isn't auto-number/calculated
        is_compound_person_name = (
            nl == "name"
            and has_person_parts
            and not f.get("autoNumber")
            and not f.get("calculated")
            and str(f.get("type") or "").lower() == "string"
        )
        if not is_compound_person_name and not is_matching_eligible_field(name, f):
            continue

        seen_lower.add(nl)
        label = str(f.get("label") or name).strip()
        if nl == "name" and has_person_parts and label.lower() == "full name":
            label = "Full Name"
        descriptors.append({
            "name": name,
            "label": label,
            "type": str(f.get("type") or "string").lower(),
            "custom": bool(f.get("custom", False)),
            "updateable": bool(f.get("updateable", True)),
            "createable": bool(f.get("createable", True)),
            "category": categorize_business_field(name, f),
        })

    priority = {
        "Identity & Name": 0,
        "Contact Details": 1,
        "Company & Role": 2,
        "Address": 3,
        "Business Fields": 4,
        "Numbers & Metrics": 5,
        "Dates": 6,
        "Relationships": 7,
    }
    descriptors.sort(key=lambda d: (0 if d["custom"] else 1, priority.get(d["category"], 9), d["label"].lower()) if not has_person_parts else (priority.get(d["category"], 9), d["label"].lower()))
    return descriptors


def normalize_selected_fields(selected_fields: Optional[Iterable[str]]) -> Optional[List[str]]:
    """Returns deduplicated non-empty field names, or None if no explicit filter was requested."""
    if not selected_fields:
        return None
    cleaned: List[str] = []
    seen: Set[str] = set()
    for f in selected_fields:
        s = str(f or "").strip()
        if not s:
            continue
        sl = s.lower()
        if sl not in seen:
            seen.add(sl)
            cleaned.append(s)
    return cleaned or None


def filter_record_by_selected_fields(
    record: Dict[str, Any],
    selected_fields: Optional[Iterable[str]],
    describe_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Restricts a record dict to Id plus only the user-selected fields (preserving
    compound Name -> FirstName/LastName semantics when 'Name' is explicitly selected).
    When selected_fields is empty/None, returns a copy of record unfiltered.
    """
    normalized = normalize_selected_fields(selected_fields)
    if not normalized:
        return dict(record)

    allowed_lower: Set[str] = {f.lower() for f in normalized}
    filtered: Dict[str, Any] = {}
    if "Id" in record:
        filtered["Id"] = record["Id"]
    elif "id" in record:
        filtered["Id"] = record["id"]

    rec_lower = {k.lower(): (k, v) for k, v in record.items()}
    meta_map = build_field_meta_map(describe_meta)

    for k, v in record.items():
        kl = k.lower()
        if kl in allowed_lower:
            filtered[k] = v

    # If user explicitly chose compound "Name" on Lead/Contact and Name isn't populated directly, synthesize from parts
    if "name" in allowed_lower and not str(filtered.get("Name") or "").strip():
        fn = str((rec_lower.get("firstname") or ("", ""))[1] or "").strip()
        ln = str((rec_lower.get("lastname") or ("", ""))[1] or "").strip()
        if fn or ln:
            filtered["Name"] = f"{fn} {ln}".strip()
        # Preserve part field metadata awareness without leaking extra unselected fields
        elif meta_map and "name" in rec_lower and not (meta_map.get("name") or {}).get("autoNumber"):
            filtered[rec_lower["name"][0]] = rec_lower["name"][1]

    return filtered


def build_field_meta_map(describe_meta: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Builds a lookup map keyed by exact field name and lowercase field name."""
    meta_map: Dict[str, Dict[str, Any]] = {}
    if not describe_meta:
        return meta_map
    for f in describe_meta.get("fields", []) or []:
        name = f.get("name")
        if name:
            meta_map[name] = f
            meta_map[name.lower()] = f
    return meta_map


def lookup_field_meta(
    field_name: str, field_meta_map: Optional[Dict[str, Dict[str, Any]]]
) -> Optional[Dict[str, Any]]:
    if not field_meta_map or not field_name:
        return None
    return field_meta_map.get(field_name) or field_meta_map.get(field_name.lower())


def is_system_or_technical_field(
    field_name: Optional[str], field_meta: Optional[Dict[str, Any]] = None
) -> bool:
    """True when field is a Salesforce system, audit, auto-number, or calculated field."""
    if not field_name:
        return True
    fl = field_name.strip().lower()
    if fl in SYSTEM_NON_BUSINESS_FIELDS:
        return True
    if field_meta:
        ftype = str(field_meta.get("type") or "").lower()
        if ftype in NON_EDITABLE_TYPES:
            return True
        if field_meta.get("autoNumber") is True:
            return True
        if field_meta.get("calculated") is True:
            return True
        if field_meta.get("createable") is False and field_meta.get("updateable") is False:
            return True
    return False


def is_survivorship_eligible_field(
    field_name: Optional[str], field_meta: Optional[Dict[str, Any]] = None
) -> bool:
    """True only when field can legally receive user-selected/surviving merge values."""
    if is_system_or_technical_field(field_name, field_meta):
        return False
    if field_meta and field_meta.get("updateable") is False:
        return False
    return True


def is_matching_eligible_field(
    field_name: Optional[str], field_meta: Optional[Dict[str, Any]] = None
) -> bool:
    """True when field holds user/business data appropriate for duplicate scoring."""
    if is_system_or_technical_field(field_name, field_meta):
        return False
    fl = (field_name or "").strip().lower()
    if fl.endswith("stamp"):
        return False
    if not fl.endswith("__c") and fl.endswith("date") and fl != "birthdate":
        return False
    if field_meta:
        ftype = str(field_meta.get("type") or "").lower()
        if ftype in NON_MATCHING_TYPES:
            return False
        if ftype and ftype not in MATCH_CANDIDATE_TYPES:
            return False
    return True


def get_eligible_matching_fields_from_describe(
    describe_meta: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Returns describe field descriptors eligible for duplicate detection."""
    if not describe_meta:
        return []
    eligible: List[Dict[str, Any]] = []
    for f in describe_meta.get("fields", []) or []:
        name = f.get("name")
        if name and is_matching_eligible_field(name, f):
            eligible.append(f)
    return eligible


def _iter_record_keys(record: Dict[str, Any]) -> Iterable[str]:
    return record.keys()


class CompiledFieldExtractionPlan:
    """
    Pre-compiled per-object schema plan built once from Describe metadata and selected_fields.
    Eliminates per-record schema eligibility checks across 100K-1M record scans while
    producing bit-for-bit identical extraction results to extract_business_fields_detailed.
    """

    def __init__(
        self,
        describe_meta: Optional[Dict[str, Any]],
        selected_norm: Optional[List[str]],
    ):
        self.describe_meta = describe_meta
        self.selected_norm = selected_norm
        self.meta_map = build_field_meta_map(describe_meta)
        self.selected_set: Optional[Set[str]] = (
            {s.lower() for s in selected_norm} if selected_norm else None
        )
        self.has_schema_fields = bool(describe_meta and describe_meta.get("fields"))
        self.has_person_schema = any(
            k in self.meta_map for k in ("firstname", "lastname")
        )
        # If selected_fields contains 'Name' explicitly when person parts exist
        self.expand_person_parts = bool(
            self.selected_set
            and "name" in self.selected_set
            and any(k in self.meta_map for k in ("firstname", "lastname", "middlename", "salutation"))
        )
        self.effective_selected_set: Optional[Set[str]] = (
            (self.selected_set | {"firstname", "lastname"})
            if (self.selected_set and self.expand_person_parts)
            else self.selected_set
        )

        self.known_keys: Set[str] = set()
        self.sorted_allowed_keys: List[str] = []
        self.sorted_allowed_non_company_keys: List[str] = []
        self.dynamic_name_keys: List[str] = []
        self.dynamic_phone_keys: List[str] = []
        self.dynamic_email_keys: List[str] = []
        self.dynamic_url_keys: List[str] = []

        # Priority exact keys mapped by lower priority order
        self.fn_key: Optional[str] = None
        self.ln_key: Optional[str] = None
        self.name_like_keys: List[str] = []
        self.company_keys: List[str] = []
        self.phone_like_keys: List[str] = []
        self.email_like_keys: List[str] = []
        self.url_like_keys: List[str] = []

        # Track whether Name compound field is allowed
        if self.has_schema_fields:
            raw_fields = describe_meta.get("fields", []) or []
            seen_exact: Dict[str, Dict[str, Any]] = {}
            for f in raw_fields:
                fname = f.get("name")
                if not fname:
                    continue
                self.known_keys.add(fname)
                fl = fname.lower()
                seen_exact[fl] = f

            # Also recognize 'attributes' so SOQL stripped dicts don't trigger fallback
            self.known_keys.add("Id")

            def _allowed_schema(fname: str, fmeta: Optional[Dict[str, Any]]) -> bool:
                fl = fname.lower()
                if self.effective_selected_set is not None and fl not in self.effective_selected_set:
                    return False
                if fl == "name" and self.has_person_schema:
                    if fmeta:
                        return (
                            not fmeta.get("autoNumber")
                            and not fmeta.get("calculated")
                            and str(fmeta.get("type") or "").lower() == "string"
                        )
                    return True
                return is_matching_eligible_field(fname, fmeta)

            allowed_names: List[str] = []
            for f in raw_fields:
                fname = f.get("name")
                if fname and _allowed_schema(fname, f):
                    allowed_names.append(fname)

            allowed_by_lower = {k.lower(): k for k in allowed_names}
            self.fn_key = allowed_by_lower.get("firstname")
            self.ln_key = allowed_by_lower.get("lastname")
            self.name_like_keys = [allowed_by_lower[k.lower()] for k in NAME_LIKE_FIELDS if k.lower() in allowed_by_lower]
            self.company_keys = [allowed_by_lower[k.lower()] for k in COMPANY_LIKE_FIELDS if k.lower() in allowed_by_lower]
            self.phone_like_keys = [allowed_by_lower[k.lower()] for k in PHONE_LIKE_FIELDS if k.lower() in allowed_by_lower]
            self.email_like_keys = [allowed_by_lower[k.lower()] for k in EMAIL_LIKE_FIELDS if k.lower() in allowed_by_lower]
            self.url_like_keys = [allowed_by_lower[k.lower()] for k in URL_LIKE_FIELDS if k.lower() in allowed_by_lower]

            self.sorted_allowed_keys = sorted(allowed_names)
            for k in self.sorted_allowed_keys:
                kl = k.lower()
                fmeta = seen_exact.get(kl)
                ftype = str(fmeta.get("type") or "").lower() if fmeta else ""
                if kl != "company" and ftype not in ("email", "phone", "url") and any(
                    tok in kl for tok in ("name", "title", "subject", "label", "milestone")
                ):
                    self.dynamic_name_keys.append(k)
                if ftype == "phone" or "phone" in kl or "mobile" in kl:
                    self.dynamic_phone_keys.append(k)
                if ftype == "email" or "email" in kl:
                    self.dynamic_email_keys.append(k)
                if ftype == "url" or "website" in kl:
                    self.dynamic_url_keys.append(k)

            # Address fast-path field mapping over allowed keys
            addr_lookup = {k.lower(): k for k in self.sorted_allowed_keys}
            self.addr_groups: List[Tuple[str, List[Tuple[str, bool]]]] = []
            self.addr_keys_all: List[Tuple[str, str]] = []
            for prefix, label in (
                ("billing", "Billing Address"),
                ("mailing", "Mailing Address"),
                ("", "Address"),
                ("shipping", "Shipping Address"),
                ("other", "Other Address"),
            ):
                grp_fields: List[Tuple[str, bool]] = []
                for suffix, is_zip in (
                    ("street", False),
                    ("city", False),
                    ("state", False),
                    ("postalcode", True),
                    ("country", False),
                ):
                    lk = f"{prefix}{suffix}"
                    ak = addr_lookup.get(lk)
                    if ak:
                        grp_fields.append((ak, is_zip))
                        self.addr_keys_all.append((lk, ak))
                if grp_fields:
                    self.addr_groups.append((label, grp_fields))

    def can_fast_extract(self, record: Dict[str, Any]) -> bool:
        return self.has_schema_fields and record.keys() <= self.known_keys

    def extract_fast(self, record: Dict[str, Any], include_address: bool = False) -> Dict[str, Any]:
        fn_val = ""
        fn_field = None
        if self.fn_key:
            v = record.get(self.fn_key)
            if v is not None:
                s = str(v).strip()
                if s:
                    fn_val = s
                    fn_field = self.fn_key

        ln_val = ""
        ln_field = None
        if self.ln_key:
            v = record.get(self.ln_key)
            if v is not None:
                s = str(v).strip()
                if s:
                    ln_val = s
                    ln_field = self.ln_key

        name_val = ""
        name_field = None
        if fn_val or ln_val:
            name_val = f"{fn_val} {ln_val}".strip()
            name_field = f"{fn_field} + {ln_field}" if (fn_field and ln_field) else (fn_field or ln_field)

        if not name_val:
            for k in self.name_like_keys:
                v = record.get(k)
                if v is not None:
                    s = str(v).strip()
                    if s:
                        name_val = s
                        name_field = k
                        break

        if not name_val and not self.has_person_schema:
            for k in self.dynamic_name_keys:
                v = record.get(k)
                if v is not None:
                    s = str(v).strip()
                    if s:
                        name_val = s
                        name_field = k
                        break

        company_val = ""
        company_field = None
        for k in self.company_keys:
            v = record.get(k)
            if v is not None:
                s = str(v).strip()
                if s:
                    company_val = s
                    company_field = k
                    break

        phone_val = ""
        phone_field = None
        for k in self.phone_like_keys:
            v = record.get(k)
            if v is not None:
                s = str(v).strip()
                if s:
                    phone_val = s
                    phone_field = k
                    break
        if not phone_val:
            for k in self.dynamic_phone_keys:
                v = record.get(k)
                if v is not None:
                    s = str(v).strip()
                    if s:
                        phone_val = s
                        phone_field = k
                        break

        email_val = ""
        email_field = None
        for k in self.email_like_keys:
            v = record.get(k)
            if v is not None:
                s = str(v).strip()
                if s:
                    email_val = s.lower()
                    email_field = k
                    break
        if not email_val:
            for k in self.dynamic_email_keys:
                v = record.get(k)
                if v is not None:
                    s = str(v).strip()
                    if s:
                        email_val = s.lower()
                        email_field = k
                        break

        website_val = ""
        website_field = None
        for k in self.url_like_keys:
            v = record.get(k)
            if v is not None:
                s = str(v).strip()
                if s:
                    website_val = s
                    website_field = k
                    break
        if not website_val:
            for k in self.dynamic_url_keys:
                v = record.get(k)
                if v is not None:
                    s = str(v).strip()
                    if s:
                        website_val = s
                        website_field = k
                        break

        secondary_texts: Dict[str, str] = {}
        for k in self.sorted_allowed_keys:
            v = record.get(k)
            if v is None:
                continue
            s = str(v).strip()
            if s:
                secondary_texts[k] = s

        res: Dict[str, Any] = {
            "name": (name_val, name_field),
            "company": (company_val, company_field),
            "phone": (phone_val, phone_field),
            "email": (email_val, email_field),
            "website": (website_val, website_field),
            "secondary_texts": secondary_texts,
        }
        if include_address:
            from app.matching.normalizers import AddressNormalizer, EmailNormalizer, FREE_EMAIL_DOMAINS, NameStemmer, PhoneNormalizer
            addr_str = ""
            addr_lbl = ""
            for label, grp_fields in self.addr_groups:
                parts: List[str] = []
                for ak, is_zip in grp_fields:
                    raw = record.get(ak)
                    if raw is None:
                        continue
                    sraw = str(raw).strip()
                    if not sraw:
                        continue
                    parts.append(
                        AddressNormalizer.normalize_postal(sraw)
                        if is_zip
                        else AddressNormalizer.normalize_text(sraw)
                    )
                if parts:
                    addr_str = " ".join(parts).strip()
                    addr_lbl = label
                    break
            res["address_profile"] = (addr_str, addr_lbl)
            res["address_lower_keys"] = frozenset(lk for lk, ak in self.addr_keys_all if ak in record)

            # Single-pass precomputed normalizations reused by both blocking & matching
            name_stem = NameStemmer.strip_legal_and_geo(name_val) if name_val else ""
            suf_raw = NameStemmer.extract_legal_suffix(name_val) if name_val else None
            suf_norm = NameStemmer.normalize_suffix(suf_raw) if suf_raw else ""
            geo_tok = NameStemmer.extract_geographic_token(name_val) if name_val else None
            comp_stem = NameStemmer.strip_legal_and_geo(company_val) if company_val else ""
            ph_digits = PhoneNormalizer.clean_digits(phone_val) if phone_val else ""
            e_full, e_local, e_dom = EmailNormalizer.parse(email_val) if email_val else ("", "", "")
            dom = ""
            if website_val:
                w = website_val.lower().replace("https://", "").replace("http://", "").replace("www.", "")
                d = w.split("/")[0].split(":")[0]
                if d:
                    dom = d
            if not dom and email_val and "@" in email_val:
                d = email_val.split("@", 1)[1].strip()
                if d and d not in FREE_EMAIL_DOMAINS:
                    dom = d
            res["_pre"] = (name_stem, suf_raw, suf_norm, geo_tok, comp_stem, ph_digits, e_full, e_local, e_dom, dom)
        return res


# Compact feature tuple layout stored inside encrypted features/fchunk_*.enc:
# Eliminates 12-key dict + nested secondary_texts dict heap overhead per record (~3.5x smaller RAM).
CF_NAME = 0
CF_NAME_F = 1
CF_NAME_STEM = 2
CF_SUF_RAW = 3
CF_SUF_NORM = 4
CF_GEO = 5
CF_COMP = 6
CF_COMP_F = 7
CF_COMP_STEM = 8
CF_PHONE = 9
CF_PHONE_F = 10
CF_PHONE_DIGITS = 11
CF_EMAIL = 12
CF_EMAIL_F = 13
CF_E_FULL = 14
CF_E_LOCAL = 15
CF_E_DOM = 16
CF_WEBSITE = 17
CF_WEB_F = 18
CF_DOMAIN = 19
CF_ADDR_STR = 20
CF_ADDR_LBL = 21
CF_ADDR_KEYS = 22
CF_SEC_ITEMS = 23


def pack_compact_feature_record(ext: Dict[str, Any]) -> Tuple[Any, ...]:
    """Converts a pre-extracted scan feature dict into a compact 24-element positional tuple."""
    from app.matching.normalizers import EmailNormalizer, FREE_EMAIL_DOMAINS, NameStemmer, PhoneNormalizer

    name_val, name_f = ext["name"]
    comp_val, comp_f = ext.get("company", ("", None))
    phone_val, phone_f = ext["phone"]
    email_val, email_f = ext["email"]
    website_val, web_f = ext["website"]
    addr_str, addr_lbl = ext.get("address_profile", ("", ""))
    addr_keys = ext.get("address_lower_keys") or frozenset()
    sec_texts = ext.get("secondary_texts") or {}
    pre = ext.get("_pre")
    if pre is None:
        name_stem = NameStemmer.strip_legal_and_geo(name_val) if name_val else ""
        suf_raw = NameStemmer.extract_legal_suffix(name_val) if name_val else None
        suf_norm = NameStemmer.normalize_suffix(suf_raw) if suf_raw else ""
        geo_tok = NameStemmer.extract_geographic_token(name_val) if name_val else None
        comp_stem = NameStemmer.strip_legal_and_geo(comp_val) if comp_val else ""
        ph_digits = PhoneNormalizer.clean_digits(phone_val) if phone_val else ""
        e_full, e_local, e_dom = EmailNormalizer.parse(email_val) if email_val else ("", "", "")
        dom = ""
        if website_val:
            w = website_val.lower().replace("https://", "").replace("http://", "").replace("www.", "")
            d = w.split("/")[0].split(":")[0]
            if d:
                dom = d
        if not dom and email_val and "@" in email_val:
            d = email_val.split("@", 1)[1].strip()
            if d and d not in FREE_EMAIL_DOMAINS:
                dom = d
    else:
        name_stem, suf_raw, suf_norm, geo_tok, comp_stem, ph_digits, e_full, e_local, e_dom, dom = pre

    sec_items = tuple((sys.intern(str(k)), v) for k, v in sec_texts.items())
    return (
        name_val,
        sys.intern(name_f) if name_f else None,
        name_stem,
        suf_raw,
        suf_norm,
        geo_tok,
        comp_val,
        sys.intern(comp_f) if comp_f else None,
        comp_stem,
        phone_val,
        sys.intern(phone_f) if phone_f else None,
        ph_digits,
        email_val,
        sys.intern(email_f) if email_f else None,
        e_full,
        e_local,
        e_dom,
        website_val,
        sys.intern(web_f) if web_f else None,
        dom,
        addr_str,
        sys.intern(addr_lbl) if addr_lbl else "",
        addr_keys,
        sec_items,
    )


def extract_matching_features_for_scan(
    record: Dict[str, Any],
    describe_meta: Optional[Dict[str, Any]] = None,
    selected_fields: Optional[Iterable[str]] = None,
    _plan: Optional[CompiledFieldExtractionPlan] = None,
) -> Dict[str, Any]:
    """Extracts complete pre-normalized feature dictionary once per scan record."""
    if _plan is not None and _plan.can_fast_extract(record):
        return _plan.extract_fast(record, include_address=True)
    selected_norm = normalize_selected_fields(selected_fields)
    work_r = filter_record_by_selected_fields(record, selected_norm, describe_meta=describe_meta) if selected_norm else record
    ext = extract_business_fields_detailed(work_r, describe_meta=describe_meta, selected_fields=selected_norm, _plan=_plan, _include_address=True)
    if "address_profile" not in ext:
        from app.matching.normalizers import AddressNormalizer
        ext["address_profile"] = AddressNormalizer.build_address_profile(work_r)
        ext["address_lower_keys"] = frozenset(k.lower() for k in work_r.keys())
    return ext


_PLAN_CACHE: Dict[Tuple[Any, ...], CompiledFieldExtractionPlan] = {}


def get_compiled_extraction_plan(
    describe_meta: Optional[Dict[str, Any]] = None,
    selected_fields: Optional[Iterable[str]] = None,
) -> CompiledFieldExtractionPlan:
    selected_norm = normalize_selected_fields(selected_fields)
    fields_list = (describe_meta.get("fields") or []) if isinstance(describe_meta, dict) else []
    cache_key = (
        id(describe_meta) if describe_meta is not None else 0,
        describe_meta.get("name") if isinstance(describe_meta, dict) else None,
        len(fields_list),
        tuple(selected_norm or ()),
    )
    cached = _PLAN_CACHE.get(cache_key)
    if cached is not None:
        return cached
    plan = CompiledFieldExtractionPlan(describe_meta=describe_meta, selected_norm=selected_norm)
    if len(_PLAN_CACHE) >= 128:
        _PLAN_CACHE.clear()
    _PLAN_CACHE[cache_key] = plan
    return plan


def extract_business_fields_detailed(
    record: Dict[str, Any],
    describe_meta: Optional[Dict[str, Any]] = None,
    selected_fields: Optional[Iterable[str]] = None,
    _plan: Optional[CompiledFieldExtractionPlan] = None,
    _include_address: bool = False,
) -> Dict[str, Any]:
    """
    Extracts eligible business matching values along with the exact source field names
    that contributed each signal, strictly excluding system/audit/auto-number/calculated fields.
    When selected_fields is non-empty, strictly restricts extraction to those fields.
    """
    plan = _plan or (
        get_compiled_extraction_plan(describe_meta, selected_fields)
        if describe_meta is not None
        else None
    )
    if plan is not None and plan.can_fast_extract(record):
        return plan.extract_fast(record, include_address=_include_address)
    meta_map = build_field_meta_map(describe_meta)
    working_record = filter_record_by_selected_fields(
        record, selected_fields, describe_meta=describe_meta
    )
    selected_norm = normalize_selected_fields(selected_fields)
    selected_set: Optional[Set[str]] = {s.lower() for s in selected_norm} if selected_norm else None
    rec_lower = {k.lower(): (k, v) for k, v in working_record.items()}

    def _is_compound_person_name_key(actual_key: str, meta: Optional[Dict[str, Any]]) -> bool:
        if actual_key.lower() != "name":
            return False
        has_parts = (
            "firstname" in meta_map
            or "lastname" in meta_map
            or "firstname" in record
            or "FirstName" in record
            or "lastname" in record
            or "LastName" in record
        )
        if meta:
            return (
                has_parts
                and not meta.get("autoNumber")
                and not meta.get("calculated")
                and str(meta.get("type") or "").lower() == "string"
            )
        return has_parts

    def _field_allowed(actual_key: str, meta: Optional[Dict[str, Any]]) -> bool:
        if selected_set is not None and actual_key.lower() not in selected_set:
            return False
        if _is_compound_person_name_key(actual_key, meta):
            return True
        return is_matching_eligible_field(actual_key, meta)

    def first_eligible(candidates: Iterable[str]) -> Tuple[str, Optional[str]]:
        for key in candidates:
            pair = rec_lower.get(key.lower())
            if not pair:
                continue
            actual_key, val = pair
            meta = lookup_field_meta(actual_key, meta_map)
            if not _field_allowed(actual_key, meta):
                continue
            if val is not None and str(val).strip():
                return str(val).strip(), actual_key
        return "", None

    has_person_schema = any(
        k in meta_map or k in {rk.lower() for rk in record.keys()}
        for k in ("firstname", "lastname")
    )

    # 1. Person/Account Name (prefer FirstName+LastName or non-autoNumber Name BEFORE any Title!)
    name_val, name_field = ("", None)
    fn, fn_field = first_eligible(("FirstName",))
    ln, ln_field = first_eligible(("LastName",))
    if fn or ln:
        name_val = f"{fn} {ln}".strip()
        name_field = f"{fn_field} + {ln_field}" if (fn and ln) else (fn_field or ln_field)

    if not name_val:
        name_val, name_field = first_eligible(NAME_LIKE_FIELDS)

    # Dynamic custom business name/title/label field ONLY when object does not use person names
    if not name_val and not has_person_schema:
        for k in sorted(_iter_record_keys(working_record)):
            kl = k.lower()
            if kl == "company":
                continue
            meta = lookup_field_meta(k, meta_map)
            if not _field_allowed(k, meta):
                continue
            if meta and str(meta.get("type") or "").lower() in ("email", "phone", "url"):
                continue
            if any(tok in kl for tok in ("name", "title", "subject", "label", "milestone")):
                val = working_record.get(k)
                if val is not None and str(val).strip():
                    name_val = str(val).strip()
                    name_field = k
                    break

    # 1b. Company field (kept distinct from Person Name on Leads)
    company_val, company_field = first_eligible(COMPANY_LIKE_FIELDS)

    # 2. Phone (standard + custom phone-type fields from metadata or naming)
    phone_val, phone_field = first_eligible(PHONE_LIKE_FIELDS)
    if not phone_val:
        for k in sorted(_iter_record_keys(working_record)):
            meta = lookup_field_meta(k, meta_map)
            if not _field_allowed(k, meta):
                continue
            is_phone_meta = bool(meta and str(meta.get("type") or "").lower() == "phone")
            if is_phone_meta or "phone" in k.lower() or "mobile" in k.lower():
                val = working_record.get(k)
                if val is not None and str(val).strip():
                    phone_val = str(val).strip()
                    phone_field = k
                    break

    # 3. Email (standard + custom email-type fields from metadata or naming)
    email_val, email_field = first_eligible(EMAIL_LIKE_FIELDS)
    email_val = email_val.lower()
    if not email_val:
        for k in sorted(_iter_record_keys(working_record)):
            meta = lookup_field_meta(k, meta_map)
            if not _field_allowed(k, meta):
                continue
            is_email_meta = bool(meta and str(meta.get("type") or "").lower() == "email")
            if is_email_meta or "email" in k.lower():
                val = working_record.get(k)
                if val is not None and str(val).strip():
                    email_val = str(val).strip().lower()
                    email_field = k
                    break

    # 4. Website / Domain
    website_val, website_field = first_eligible(URL_LIKE_FIELDS)
    if not website_val:
        for k in sorted(_iter_record_keys(working_record)):
            meta = lookup_field_meta(k, meta_map)
            if not _field_allowed(k, meta):
                continue
            is_url_meta = bool(meta and str(meta.get("type") or "").lower() == "url")
            if is_url_meta or "website" in k.lower():
                val = working_record.get(k)
                if val is not None and str(val).strip():
                    website_val = str(val).strip()
                    website_field = k
                    break

    # 5. Supporting business text fields (address, city, title, custom business text fields)
    secondary_texts: Dict[str, str] = {}
    for k in sorted(_iter_record_keys(working_record)):
        meta = lookup_field_meta(k, meta_map)
        if not _field_allowed(k, meta):
            continue
        val = working_record.get(k)
        if val is None:
            continue
        sval = str(val).strip()
        if not sval:
            continue
        secondary_texts[k] = sval

    return {
        "name": (name_val, name_field),
        "company": (company_val, company_field),
        "phone": (phone_val, phone_field),
        "email": (email_val, email_field),
        "website": (website_val, website_field),
        "secondary_texts": secondary_texts,
    }


def extract_business_fields(
    record: Dict[str, Any],
    describe_meta: Optional[Dict[str, Any]] = None,
    selected_fields: Optional[Iterable[str]] = None,
) -> Tuple[str, str, str, str, Dict[str, str]]:
    """
    Extracts eligible business matching values (name, phone, email, domain, secondary_texts)
    while strictly excluding system, technical, auto-number, and calculated fields.
    Never falls back to Id or system timestamps.
    """
    detailed = extract_business_fields_detailed(
        record, describe_meta=describe_meta, selected_fields=selected_fields
    )
    return (
        detailed["name"][0],
        detailed["phone"][0],
        detailed["email"][0],
        detailed["website"][0],
        detailed["secondary_texts"],
    )
