import re
from typing import Any, Dict, List, Optional, Tuple
from app.matching.field_eligibility import (
    SYSTEM_NON_BUSINESS_FIELDS,
    build_field_meta_map,
    is_survivorship_eligible_field,
    is_system_or_technical_field,
    lookup_field_meta,
)
from app.matching.normalizers import PhoneNormalizer

SYSTEM_READ_ONLY_FIELDS = SYSTEM_NON_BUSINESS_FIELDS

PLACEHOLDER_VALUES = {
    "", "n/a", "na", "none", "nil", "null", "tbd", "-", "--", "---",
    "undefined", "unknown", "0", "00000000",
}


NON_COMPARABLE_TYPES = {
    "id", "address", "location", "base64", "complexvalue", "encryptedstring", "datacategorygroupreference",
}

MISSING_PLACEHOLDER_STRINGS = {
    "", "n/a", "na", "none", "nil", "null", "tbd", "-", "--", "---", "undefined", "unknown",
}

_SIMPLE_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ID_SUFFIX_RE = re.compile(r"\s+ID$", re.IGNORECASE)
_PRIORITY_MAP = {
    "account": ("Name", "Website", "Industry", "BillingCity", "BillingStreet", "AnnualRevenue", "NumberOfEmployees"),
    "contact": ("FirstName", "LastName", "Title", "Department", "AccountId", "MailingCity"),
    "lead": ("FirstName", "LastName", "Company", "Title", "Status", "Website", "Industry"),
}
_DEFAULT_PRIORITY_FIELDS = ("Name", "Title", "Description")
_SURV_SCHEMA_CACHE: Dict[Tuple[Any, ...], Dict[str, Any]] = {}


def _get_survivorship_schema_plan(describe_meta: Optional[Dict[str, Any]], sobj_lower: str) -> Dict[str, Any]:
    fields_list = (describe_meta.get("fields") or []) if isinstance(describe_meta, dict) else []
    # Content-based fingerprint key avoids stale hits from Python id() reuse after GC
    fields_sig = tuple(
        (
            f.get("name"),
            f.get("type"),
            f.get("label"),
            bool(f.get("updateable", True)),
            bool(f.get("calculated", False)),
            bool(f.get("autoNumber", False)),
        )
        for f in fields_list
        if isinstance(f, dict) and f.get("name")
    )
    obj_name = str(describe_meta.get("name") or "") if isinstance(describe_meta, dict) else ""
    ck = (obj_name, sobj_lower, fields_sig)
    cached = _SURV_SCHEMA_CACHE.get(ck)
    if cached is not None:
        return cached
    meta_map = build_field_meta_map(describe_meta)
    priority_set = {f.lower(): f for f in _PRIORITY_MAP.get(sobj_lower, _DEFAULT_PRIORITY_FIELDS)}
    field_info: Dict[str, Tuple[bool, bool, bool, Optional[str], Optional[str]]] = {}
    for f in fields_list:
        k = f.get("name")
        if not k:
            continue
        is_ro = FieldSurvivorshipEngine.is_system_read_only(k, f)
        if is_ro:
            field_info[k] = (True, False, False, None, None)
            continue
        kl = k.lower()
        ftype = str(f.get("type") or "").lower()
        is_em = ftype == "email" or "email" in kl
        is_ph = ftype == "phone" or "phone" in kl or "mobile" in kl
        ref_lbl: Optional[str] = None
        if ftype == "reference" or kl in ("accountid", "parentid", "reportstoid"):
            lbl = (f.get("label") or k)
            ref_lbl = _ID_SUFFIX_RE.sub("", str(lbl).strip())
        prio_lbl: Optional[str] = None
        if kl in priority_set:
            prio_lbl = str((f.get("label") or priority_set[kl]) or k)
        field_info[k] = (False, is_em, is_ph, ref_lbl, prio_lbl)
    plan = {"meta_map": meta_map, "priority_set": priority_set, "field_info": field_info}
    if len(_SURV_SCHEMA_CACHE) >= 128:
        _SURV_SCHEMA_CACHE.clear()
    _SURV_SCHEMA_CACHE[ck] = plan
    return plan


class FieldSurvivorshipEngine:
    @staticmethod
    def is_system_read_only(
        field_name: Optional[str], field_meta: Optional[Dict[str, Any]] = None
    ) -> bool:
        if not field_name:
            return True
        if str(field_name).endswith("__r"):
            return True
        if is_system_or_technical_field(field_name, field_meta):
            return True
        if field_meta and str(field_meta.get("type") or "").lower() in NON_COMPARABLE_TYPES:
            return True
        return not is_survivorship_eligible_field(field_name, field_meta)

    @staticmethod
    def is_field_populated(val: Any) -> bool:
        if val is None:
            return False
        if isinstance(val, bool):
            return True
        if isinstance(val, (int, float)):
            return True
        if isinstance(val, dict):
            return bool(val)
        return str(val).strip().lower() not in MISSING_PLACEHOLDER_STRINGS

    @staticmethod
    def get_eligible_business_fields(
        records: List[Dict[str, Any]],
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """Dynamically derives eligible business fields from Describe metadata and records without hardcoded lists."""
        meta_map = build_field_meta_map(describe_meta)
        rel_names = {
            f.get("relationshipName")
            for f in (describe_meta.get("fields", []) if isinstance(describe_meta, dict) else [])
            if f.get("relationshipName")
        }
        eligible: List[str] = []
        seen_lower = set()

        def try_add(fname: str) -> None:
            if not fname:
                return
            fl = fname.lower()
            if fl in seen_lower or fname in rel_names:
                return
            fmeta = lookup_field_meta(fname, meta_map)
            canonical = fmeta.get("name", fname) if fmeta else fname
            if FieldSurvivorshipEngine.is_system_read_only(canonical, fmeta):
                return
            seen_lower.add(canonical.lower())
            eligible.append(canonical)

        if isinstance(describe_meta, dict) and describe_meta.get("fields"):
            for f in describe_meta["fields"]:
                if f.get("name"):
                    try_add(f["name"])

        for rec in records or []:
            if not isinstance(rec, dict):
                continue
            for k in rec.keys():
                val = rec.get(k)
                if isinstance(val, dict):
                    continue
                try_add(k)

        return eligible

    @staticmethod
    def analyze_pair_completeness(
        master_record: Dict[str, Any],
        secondary_record: Dict[str, Any],
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        eligible_fields = FieldSurvivorshipEngine.get_eligible_business_fields(
            [master_record, secondary_record], describe_meta=describe_meta
        )
        total = len(eligible_fields)
        master_populated = 0
        dup_populated = 0
        only_in_master = 0
        only_in_dup = 0
        empty_in_both = 0
        matching = 0
        conflicting = 0

        for fname in eligible_fields:
            m_raw = master_record.get(fname)
            s_raw = secondary_record.get(fname)
            m_pop = FieldSurvivorshipEngine.is_field_populated(m_raw)
            s_pop = FieldSurvivorshipEngine.is_field_populated(s_raw)
            if m_pop:
                master_populated += 1
            if s_pop:
                dup_populated += 1
            if m_pop and not s_pop:
                only_in_master += 1
            elif not m_pop and s_pop:
                only_in_dup += 1
            elif not m_pop and not s_pop:
                empty_in_both += 1
            else:
                if str(m_raw).strip() == str(s_raw).strip():
                    matching += 1
                else:
                    conflicting += 1

        master_missing = total - master_populated
        dup_missing = total - dup_populated
        only_one = only_in_master + only_in_dup
        return {
            "totalEligibleFields": total,
            "eligibleFields": eligible_fields,
            "master": {
                "populatedFields": master_populated,
                "missingFields": master_missing,
                "completenessPct": round((master_populated / total) * 100) if total > 0 else 0,
            },
            "duplicate": {
                "populatedFields": dup_populated,
                "missingFields": dup_missing,
                "completenessPct": round((dup_populated / total) * 100) if total > 0 else 0,
            },
            "onlyInMaster": only_in_master,
            "onlyInDuplicate": only_in_dup,
            "populatedInOnlyOne": only_one,
            "emptyInBoth": empty_in_both,
            "matching": matching,
            "conflicting": conflicting,
            "differencesCount": conflicting + only_one,
            "missingDataCount": only_one + empty_in_both,
        }

    @staticmethod
    def is_valid_populated_value(val: Any) -> bool:
        if val is None:
            return False
        s = str(val).strip().lower()
        return s not in PLACEHOLDER_VALUES

    @staticmethod
    def calculate_completeness_score(
        record: Dict[str, Any], describe_meta: Optional[Dict[str, Any]] = None
    ) -> int:
        meta_map = build_field_meta_map(describe_meta)
        score = 0
        for k, v in record.items():
            fmeta = lookup_field_meta(k, meta_map)
            if not FieldSurvivorshipEngine.is_system_read_only(k, fmeta):
                if FieldSurvivorshipEngine.is_valid_populated_value(v):
                    score += 1
        return score

    @staticmethod
    def evaluate_master_candidate(
        record: Dict[str, Any],
        s_object_type: Optional[str] = None,
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Scores a duplicate candidate record strictly on business data quality signals
        (completeness, verified email/phone, valid relationships, and object-specific priority fields).
        Never uses Salesforce IDs or audit timestamps as master selection signals.
        """
        sobj = (s_object_type or (describe_meta.get("name") if isinstance(describe_meta, dict) else "") or "").strip()
        sobj_lower = sobj.lower()
        splan = _get_survivorship_schema_plan(describe_meta, sobj_lower)
        meta_map = splan["meta_map"]
        priority_set = splan["priority_set"]
        field_info = splan["field_info"]

        populated_fields = 0
        verified_email = False
        verified_phone = False
        valid_relationships: List[str] = []
        priority_hits: List[str] = []

        is_pop = FieldSurvivorshipEngine.is_field_populated
        norm_e164 = PhoneNormalizer.normalize_e164
        clean_digits = PhoneNormalizer.clean_digits

        for k, v in (record or {}).items():
            info = field_info.get(k)
            if info is not None:
                is_ro, is_em, is_ph, ref_lbl, prio_lbl = info
                if is_ro:
                    continue
                if not is_pop(v):
                    continue
            else:
                fmeta = lookup_field_meta(k, meta_map)
                if FieldSurvivorshipEngine.is_system_read_only(k, fmeta):
                    field_info[k] = (True, False, False, None, None)
                    continue
                kl = k.lower()
                ftype = str(fmeta.get("type") or "").lower() if fmeta else ""
                is_em = ftype == "email" or "email" in kl
                is_ph = ftype == "phone" or "phone" in kl or "mobile" in kl
                ref_lbl = None
                if ftype == "reference" or kl in ("accountid", "parentid", "reportstoid"):
                    lbl = (fmeta.get("label") if fmeta else k) or k
                    ref_lbl = _ID_SUFFIX_RE.sub("", str(lbl).strip())
                prio_lbl = None
                if kl in priority_set:
                    prio_lbl = str((fmeta.get("label") if fmeta else priority_set[kl]) or k)
                field_info[k] = (False, is_em, is_ph, ref_lbl, prio_lbl)
                if not is_pop(v):
                    continue

            populated_fields += 1

            if is_em and _SIMPLE_EMAIL_RE.match(str(v).strip()):
                verified_email = True
            if is_ph:
                sv = str(v).strip()
                _, is_valid_ph = norm_e164(sv, "US")
                digits_len = len(clean_digits(sv))
                if is_valid_ph or digits_len >= 10:
                    verified_phone = True
            if ref_lbl is not None and ref_lbl not in valid_relationships:
                valid_relationships.append(ref_lbl)
            if prio_lbl is not None and prio_lbl not in priority_hits:
                priority_hits.append(prio_lbl)

        score = populated_fields * 2
        reasons: List[str] = [f"Business field completeness: {populated_fields} populated eligible field(s)"]

        if verified_email:
            score += 8
            reasons.append("Contains a valid email address")
        if verified_phone:
            score += 8
            reasons.append("Contains a verified / complete phone number")
        if valid_relationships:
            score += min(18, len(valid_relationships) * 6)
            reasons.append(f"Has active business relationship(s): {', '.join(valid_relationships[:3])}")
        if priority_hits:
            score += min(16, len(priority_hits) * 3)
            reasons.append(f"Populated key {sobj or 'object'} business fields: {', '.join(priority_hits[:4])}")

        return {
            "recordId": str((record or {}).get("Id") or (record or {}).get("id") or ""),
            "score": score,
            "populatedFields": populated_fields,
            "verifiedEmail": verified_email,
            "verifiedPhone": verified_phone,
            "validRelationships": valid_relationships,
            "priorityFields": priority_hits,
            "reasons": reasons,
        }

    @staticmethod
    def select_suggested_master_detailed(
        records: List[Dict[str, Any]],
        strategy: str = "COMPLETENESS",
        describe_meta: Optional[Dict[str, Any]] = None,
        s_object_type: Optional[str] = None,
    ) -> Tuple[str, str, List[str], Dict[str, Dict[str, Any]]]:
        """
        Recommends the best master record using business completeness, verified email/phone,
        valid business relationships, and object-specific priority fields (never IDs or timestamps).
        """
        if not records:
            return "", "No records provided", [], {}

        evaluations: Dict[str, Dict[str, Any]] = {}
        best_eval = None
        for idx, rec in enumerate(records):
            ev = FieldSurvivorshipEngine.evaluate_master_candidate(
                rec, s_object_type=s_object_type, describe_meta=describe_meta
            )
            rid = ev["recordId"] or f"rec_{idx}"
            evaluations[rid] = ev
            if best_eval is None:
                best_eval = ev
                continue
            if ev["score"] > best_eval["score"]:
                best_eval = ev
            elif ev["score"] == best_eval["score"] and ev["populatedFields"] > best_eval["populatedFields"]:
                best_eval = ev
            elif (
                ev["score"] == best_eval["score"]
                and ev["populatedFields"] == best_eval["populatedFields"]
                and (int(ev["verifiedEmail"]) + int(ev["verifiedPhone"])) > (int(best_eval["verifiedEmail"]) + int(best_eval["verifiedPhone"]))
            ):
                best_eval = ev

        master_id = best_eval["recordId"] if best_eval else ""
        pop_count = best_eval["populatedFields"] if best_eval else 0
        summary_reason = (
            f"Recommended based on highest field completeness and business quality "
            f"({pop_count} populated fields, quality score {best_eval['score']})"
        )
        return master_id, summary_reason, (best_eval["reasons"] if best_eval else []), evaluations

    @staticmethod
    def select_suggested_master(
        records: List[Dict[str, Any]],
        strategy: str = "COMPLETENESS",
        describe_meta: Optional[Dict[str, Any]] = None,
        s_object_type: Optional[str] = None,
    ) -> Tuple[str, str]:
        """
        Selects suggested master record and returns (master_id, reason).
        Strictly relies on business data quality signals (no Salesforce IDs or timestamps).
        """
        master_id, reason, _, _ = FieldSurvivorshipEngine.select_suggested_master_detailed(
            records, strategy=strategy, describe_meta=describe_meta, s_object_type=s_object_type
        )
        return master_id, reason

    @staticmethod
    def build_survivorship_plan(
        records: List[Dict[str, Any]],
        master_id: str,
        user_overrides: Optional[Dict[str, Any]] = None,
        conflict_strategy: str = "FILL_EMPTY",
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Builds field survivorship preview:
        Identifies master record, surviving eligible business field values, and field changes.
        Strictly excludes system, read-only, calculated, and auto-number fields.
        """
        meta_map = build_field_meta_map(describe_meta)
        master_record = next((r for r in records if r.get("Id") == master_id), records[0])
        surviving_fields: Dict[str, Any] = {}
        field_changes: List[Dict[str, Any]] = []

        all_fields = set()
        for r in records:
            all_fields.update(r.keys())

        for f in sorted(all_fields):
            fmeta = lookup_field_meta(f, meta_map)
            if FieldSurvivorshipEngine.is_system_read_only(f, fmeta):
                continue

            master_val = master_record.get(f)

            # Check user override first (only on eligible non-system updateable fields)
            if user_overrides and f in user_overrides:
                override_val = user_overrides[f]
                surviving_fields[f] = override_val
                if override_val != master_val:
                    field_changes.append({
                        "fieldName": f,
                        "oldValue": master_val,
                        "newValue": override_val,
                        "sourceRecordId": "USER_OVERRIDE",
                        "isOverride": True,
                    })
                continue

            # If master has a valid value, master keeps it
            if FieldSurvivorshipEngine.is_valid_populated_value(master_val):
                surviving_fields[f] = master_val
            elif (conflict_strategy or "FILL_EMPTY").upper() == "MASTER_PRIORITY":
                surviving_fields[f] = master_val
            else:
                chosen_val = None
                chosen_source_id = None
                for sec in records:
                    if sec.get("Id") == master_id:
                        continue
                    sec_val = sec.get(f)
                    if FieldSurvivorshipEngine.is_valid_populated_value(sec_val):
                        chosen_val = sec_val
                        chosen_source_id = sec.get("Id")
                        break

                if chosen_val is not None:
                    surviving_fields[f] = chosen_val
                    field_changes.append({
                        "fieldName": f,
                        "oldValue": master_val,
                        "newValue": chosen_val,
                        "sourceRecordId": chosen_source_id,
                        "isOverride": False,
                    })
                else:
                    surviving_fields[f] = master_val

        return {
            "masterRecordId": master_id,
            "survivingFields": surviving_fields,
            "fieldChanges": field_changes,
        }
