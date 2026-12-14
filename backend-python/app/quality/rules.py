import re
from typing import Any, Dict, List, Optional
from app.matching.normalizers import (
    PHONE_STATUS_E164,
    PhoneAnalysis,
    PhoneNormalizer,
    _record_country_region,
)

# RFC 5322-ish address syntax that accepts multi-label TLDs / subdomains
# (jane@acme.co.uk, ops@mail.acme.com, a.b@cs.stanford.edu, acme.co.in) and
# RFC-valid local characters such as apostrophes (o'brien@acme.com).
EMAIL_REGEX = re.compile(
    r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~\-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~\-]+)*"
    r"@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+"
    r"[A-Za-z]{2,63}$"
)

# Fields that may carry the record's own country, in priority order.
_COUNTRY_FIELD_CANDIDATES = (
    "BillingCountry", "MailingCountry", "ShippingCountry", "OtherCountry", "Country",
)

_PHONE_ISSUE_TYPES = {
    "E164": "PHONE_NORMALIZATION",
    "REVIEW_ONLY": "PHONE_REVIEW_REQUIRED",
    "AMBIGUOUS_REGION": "PHONE_REVIEW_REQUIRED",
    "INVALID": "PHONE_REVIEW_REQUIRED",
}


# Wave 2 / Q-5: per-object completeness requirements are configurable by the operator. Any field
# listed here is checked for emptiness even when it is not one of the default candidates, and the
# union is always intersected with what the object actually exposes via Describe.
_COMPLETENESS_RULES_KEY = "quality_completeness_fields"
DEFAULT_COMPLETENESS_FIELDS = {
    "Account": ("Phone", "BillingCity"),
    "Contact": ("Phone",),
    "Lead": ("Phone",),
}


def get_completeness_rules() -> Dict[str, List[str]]:
    """Reads the operator-configured per-object completeness field map (defaults if unset)."""
    try:
        from app.matching.matching_config import _read_config_file

        raw = (_read_config_file() or {}).get(_COMPLETENESS_RULES_KEY)
        if isinstance(raw, dict):
            return {
                str(k): [str(f) for f in (v or []) if str(f).strip()]
                for k, v in raw.items()
            }
    except Exception:
        pass
    return {}


def set_completeness_rules(rules: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """Persists per-object completeness field overrides. Returns the effective map."""
    import json as _json
    from app.matching.matching_config import _config_path, _read_config_file

    cleaned: Dict[str, List[str]] = {}
    for k, v in (rules or {}).items():
        fields = [str(f).strip() for f in (v or []) if str(f).strip()]
        if fields:
            cleaned[str(k)] = sorted(set(fields))
    data = _read_config_file() or {}
    data[_COMPLETENESS_RULES_KEY] = cleaned
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json.dumps(data, indent=2), encoding="utf-8")
    return cleaned


def _describe_phone_email_fields(describe_meta: Optional[Dict[str, Any]]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """
    Wave 2 / Q-5: discovers phone/email fields from Describe (``type == "phone"`` / ``"email"``)
    instead of assuming the standard ``Phone``/``MobilePhone``/``Email`` names.
    """
    if not isinstance(describe_meta, dict) or not isinstance(describe_meta.get("fields"), list):
        return ("Phone", "MobilePhone"), ("Email",)
    phones: List[str] = []
    emails: List[str] = []
    for f in describe_meta["fields"]:
        name = str(f.get("name") or "").strip()
        ftype = str(f.get("type") or "").strip().lower()
        if not name:
            continue
        if ftype == "phone":
            phones.append(name)
        elif ftype == "email":
            emails.append(name)
    return tuple(phones), tuple(emails)


def _resolve_mandatory_fields(
    s_object_type: str,
    describe_meta: Optional[Dict[str, Any]] = None,
) -> tuple[str, ...]:
    """
    Returns mandatory quality-check fields applicable to the given sObject.
    Non-CRM/custom objects that lack a Phone field are NOT falsely flagged for missing Phone.

    Wave 2 / Q-5: operator-configured completeness rules take precedence over the defaults, and
    everything is still intersected with the object's real Describe field list.
    """
    configured = get_completeness_rules()
    effective: Optional[List[str]] = None
    for key, fields in configured.items():
        if str(key).strip().lower() == str(s_object_type).strip().lower():
            effective = list(fields)
            break

    if effective is not None:
        candidates: tuple[str, ...] = tuple(effective)
    else:
        candidates = DEFAULT_COMPLETENESS_FIELDS.get(s_object_type, ())

    if isinstance(describe_meta, dict) and isinstance(describe_meta.get("fields"), list):
        available = {str(f.get("name") or "") for f in describe_meta["fields"] if f.get("name")}
        return tuple(c for c in candidates if c in available)

    return tuple(candidates)


def _is_populated_quality_value(v: Any) -> bool:
    """Treats numeric 0 and boolean False as populated values, not empty."""
    if v is None:
        return False
    if isinstance(v, (bool, int, float)):
        return True
    return str(v).strip().lower() not in ("", "null", "none", "n/a", "-")


def _build_phone_issue(
    analysis: PhoneAnalysis,
    record: Dict[str, Any],
    s_object_type: str,
    field_name: str,
    issue_id: str,
    record_name: str,
) -> Optional[Dict[str, Any]]:
    """
    Builds a phone issue. Only genuinely normalizable E.164 conversions are auto-cleanable;
    ambiguous, multi-number, extension and invalid values are advisory REVIEW_ONLY items that
    carry no proposed value, so they can never be blindly applied to Salesforce.
    """
    raw = analysis.raw
    if analysis.status == PHONE_STATUS_E164:
        suggested = analysis.suggested
        if not suggested or suggested == raw:
            return None
        return {
            "issueId": issue_id,
            "sObjectType": s_object_type,
            "recordId": str(record.get("Id", "")),
            "recordName": record_name,
            "fieldName": field_name,
            "issueType": "PHONE_NORMALIZATION",
            "ruleApplied": "PHONE_E164_NORMALIZATION",
            "originalValue": raw,
            "currentValue": raw,
            "suggestedValue": suggested,
            "proposedValue": suggested,
            "severity": "MEDIUM",
            "approved": False,
            "cleanupEligible": True,
            "reviewOnly": False,
            "phoneStatus": analysis.status,
            "regionUsed": analysis.region_used,
            "regionSource": analysis.region_source,
            "description": (
                f"Standardize {field_name} to international E.164 format ({suggested}) "
                f"using region {analysis.region_used or 'from the value'}"
            ),
        }

    # Advisory-only: no suggested/proposed value is ever produced.
    return {
        "issueId": issue_id,
        "sObjectType": s_object_type,
        "recordId": str(record.get("Id", "")),
        "recordName": record_name,
        "fieldName": field_name,
        "issueType": "PHONE_REVIEW_REQUIRED",
        "ruleApplied": "PHONE_MANUAL_REVIEW",
        "originalValue": raw,
        "currentValue": raw,
        "suggestedValue": None,
        "proposedValue": None,
        "severity": "LOW",
        "approved": False,
        "cleanupEligible": False,
        "reviewOnly": True,
        "phoneStatus": analysis.status,
        "regionUsed": analysis.region_used,
        "regionSource": analysis.region_source,
        "description": (
            f"{field_name} requires manual review ({analysis.status}): {analysis.detail}. "
            "No automatic rewrite is proposed."
        ),
    }


class DataQualityEngine:
    @staticmethod
    def _analyze_phone(
        raw_phone: str,
        record: Dict[str, Any],
        default_region: str,
        enforce_explicit_country_code: bool,
        allow_default_region: bool = True,
    ) -> PhoneAnalysis:
        return PhoneNormalizer.analyze(
            raw_phone,
            default_region=default_region,
            country_region=_record_country_region(record),
            # The record's own country always wins. The operator-configured scan region is only a
            # fallback basis and is reported explicitly (regionSource) on every issue, so a +1
            # rewrite is never silent. Without it, bare local numbers become REVIEW_ONLY.
            allow_default_region=allow_default_region,
            enforce_explicit_country_code=enforce_explicit_country_code,
        )

    @staticmethod
    def audit_quality_issues_counts(
        records: List[Dict[str, Any]],
        s_object_type: str = "Account",
        default_region: str = "US",
        preview_cap: int = 2000,
        describe_meta: Optional[Dict[str, Any]] = None,
        enforce_explicit_country_code: bool = False,
    ) -> tuple:
        """
        Fast single-pass Data Quality audit that returns exact (total_issue_count, previews_up_to_cap)
        without allocating hundreds of thousands of discarded issue dicts on 100K-1M scans.
        """
        previews: List[Dict[str, Any]] = []
        total_count = 0
        mandatory = _resolve_mandatory_fields(s_object_type, describe_meta)
        # Q-5: phone/email fields come from Describe (type == phone/email), not hardcoded names.
        phone_fields, email_fields = _describe_phone_email_fields(describe_meta)
        if not phone_fields:
            phone_fields = ("Phone", "MobilePhone")
        sobj_upper = s_object_type.upper()
        _analyze_phone = DataQualityEngine._analyze_phone
        email_match = EMAIL_REGEX.match
        empty_tokens = ("", "none", "null", "n/a", "-")
        for_preview_cap = max(0, int(preview_cap or 0))

        for r in records:
            r_id = str(r.get("Id", ""))
            collect = len(previews) < for_preview_cap
            rec_name = str(r.get("Name", r_id)) if collect else ""
            # 1. Phone validation (never rewrites ambiguous/multi-number values)
            for phone_field in phone_fields:
                phone_val = r.get(phone_field)
                if not phone_val:
                    continue
                raw_phone = str(phone_val).strip()
                if not raw_phone:
                    continue
                analysis = _analyze_phone(
                    raw_phone,
                    record=r,
                    default_region=default_region,
                    enforce_explicit_country_code=enforce_explicit_country_code,
                )
                if analysis.status == PHONE_STATUS_E164 and analysis.suggested == raw_phone:
                    continue
                total_count += 1
                if collect:
                    issue = _build_phone_issue(
                        analysis,
                        r,
                        s_object_type,
                        phone_field,
                        f"QI-{sobj_upper}-{total_count:04d}",
                        rec_name,
                    )
                    if issue is not None:
                        previews.append(issue)
                        collect = len(previews) < for_preview_cap

            # 2. Email validation (Q-5: every Describe-discovered email field)
            for email_field in (email_fields or ("Email",)):
                email_val = r.get(email_field)
                if not email_val:
                    continue
                raw_email = str(email_val).strip()
                if not raw_email:
                    continue
                clean_email = raw_email.lower()
                if not email_match(clean_email):
                    total_count += 1
                    if collect:
                        previews.append({
                            "issueId": f"QI-{sobj_upper}-{total_count:04d}",
                            "sObjectType": s_object_type,
                            "recordId": r_id,
                            "recordName": rec_name,
                            "fieldName": email_field,
                            "issueType": "INVALID_EMAIL_SYNTAX",
                            "ruleApplied": "EMAIL_RFC_SYNTAX_CHECK",
                            "originalValue": raw_email,
                            "currentValue": raw_email,
                            "suggestedValue": None,
                            "proposedValue": None,
                            "severity": "HIGH",
                            "approved": False,
                            "cleanupEligible": False,
                            "description": "Email address does not match standard RFC syntax",
                        })
                        collect = len(previews) < for_preview_cap
                elif raw_email != clean_email:
                    total_count += 1
                    if collect:
                        previews.append({
                            "issueId": f"QI-{sobj_upper}-{total_count:04d}",
                            "sObjectType": s_object_type,
                            "recordId": r_id,
                            "recordName": rec_name,
                            "fieldName": email_field,
                            "issueType": "EMAIL_STANDARDIZATION",
                            "ruleApplied": "EMAIL_LOWERCASE_TRIM",
                            "originalValue": raw_email,
                            "currentValue": raw_email,
                            "suggestedValue": clean_email,
                            "proposedValue": clean_email,
                            "severity": "LOW",
                            "approved": False,
                            "cleanupEligible": True,
                            "description": "Standardize email to lowercase and trimmed format",
                        })
                        collect = len(previews) < for_preview_cap

            # 3. Missing mandatory fields
            for mf in mandatory:
                v = r.get(mf)
                if not v or str(v).strip().lower() in empty_tokens:
                    total_count += 1
                    if collect:
                        previews.append({
                            "issueId": f"QI-{sobj_upper}-{total_count:04d}",
                            "sObjectType": s_object_type,
                            "recordId": r_id,
                            "recordName": rec_name,
                            "fieldName": mf,
                            "issueType": "MISSING_MANDATORY_FIELD",
                            "ruleApplied": "MANDATORY_FIELD_PRESENCE",
                            "originalValue": str(v or "None"),
                            "currentValue": str(v or "EMPTY"),
                            "suggestedValue": "POPULATE_REQUIRED",
                            "proposedValue": "POPULATE_REQUIRED",
                            "severity": "HIGH",
                            "approved": False,
                            "cleanupEligible": False,
                            "description": f"Mandatory business field '{mf}' is empty or populated with a placeholder",
                        })
                        collect = len(previews) < for_preview_cap

        return total_count, previews

    @staticmethod
    def audit_quality_issues(
        records: List[Dict[str, Any]],
        s_object_type: str = "Account",
        default_region: str = "US",
        describe_meta: Optional[Dict[str, Any]] = None,
        enforce_explicit_country_code: bool = False,
    ) -> List[Dict[str, Any]]:
        issues: List[Dict[str, Any]] = []
        issue_seq = 1
        mandatory = _resolve_mandatory_fields(s_object_type, describe_meta)
        phone_fields, email_fields = _describe_phone_email_fields(describe_meta)
        if not phone_fields:
            phone_fields = ("Phone", "MobilePhone")

        for r in records:
            r_id = str(r.get("Id", ""))

            # 1. Phone validation (never rewrites ambiguous/multi-number values)
            for phone_field in phone_fields:
                phone_val = r.get(phone_field)
                if not phone_val or not str(phone_val).strip():
                    continue
                raw_phone = str(phone_val).strip()
                analysis = DataQualityEngine._analyze_phone(
                    raw_phone,
                    record=r,
                    default_region=default_region,
                    enforce_explicit_country_code=enforce_explicit_country_code,
                )
                if analysis.status == PHONE_STATUS_E164 and analysis.suggested == raw_phone:
                    continue
                issue = _build_phone_issue(
                    analysis,
                    r,
                    s_object_type,
                    phone_field,
                    f"QI-{s_object_type.upper()}-{issue_seq:04d}",
                    str(r.get("Name", r_id)),
                )
                if issue is not None:
                    issues.append(issue)
                    issue_seq += 1

            # 2. Email validation (Q-5: every Describe-discovered email field)
            for email_field in (email_fields or ("Email",)):
                email_val = r.get(email_field)
                if not (email_val and str(email_val).strip()):
                    continue
                raw_email = str(email_val).strip()
                clean_email = raw_email.lower().strip()
                if not EMAIL_REGEX.match(clean_email):
                    issues.append({
                        "issueId": f"QI-{s_object_type.upper()}-{issue_seq:04d}",
                        "sObjectType": s_object_type,
                        "recordId": r_id,
                        "recordName": str(r.get("Name", r_id)),
                        "fieldName": email_field,
                        "issueType": "INVALID_EMAIL_SYNTAX",
                        "ruleApplied": "EMAIL_RFC_SYNTAX_CHECK",
                        "originalValue": raw_email,
                        "currentValue": raw_email,
                        "suggestedValue": clean_email,
                        "proposedValue": clean_email,
                        "severity": "HIGH",
                        "approved": False,
                        "cleanupEligible": False,
                        "description": "Email address does not match standard RFC syntax"
                    })
                    issue_seq += 1
                elif raw_email != clean_email:
                    issues.append({
                        "issueId": f"QI-{s_object_type.upper()}-{issue_seq:04d}",
                        "sObjectType": s_object_type,
                        "recordId": r_id,
                        "recordName": str(r.get("Name", r_id)),
                        "fieldName": email_field,
                        "issueType": "EMAIL_STANDARDIZATION",
                        "ruleApplied": "EMAIL_LOWERCASE_TRIM",
                        "originalValue": raw_email,
                        "currentValue": raw_email,
                        "suggestedValue": clean_email,
                        "proposedValue": clean_email,
                        "severity": "LOW",
                        "approved": False,
                        "cleanupEligible": True,
                        "description": "Standardize email to lowercase and trimmed format"
                    })
                    issue_seq += 1

            # 3. Missing mandatory fields
            for mf in mandatory:
                v = r.get(mf)
                if not _is_populated_quality_value(v):
                    issues.append({
                        "issueId": f"QI-{s_object_type.upper()}-{issue_seq:04d}",
                        "sObjectType": s_object_type,
                        "recordId": r_id,
                        "recordName": str(r.get("Name", r_id)),
                        "fieldName": mf,
                        "issueType": "MISSING_MANDATORY_FIELD",
                        "ruleApplied": "MANDATORY_FIELD_PRESENCE",
                        "originalValue": str(v or "None"),
                        "currentValue": str(v or "EMPTY"),
                        "suggestedValue": "POPULATE_REQUIRED",
                        "proposedValue": "POPULATE_REQUIRED",
                        "severity": "HIGH",
                        "approved": False,
                        "cleanupEligible": False,
                        "description": f"Mandatory business field '{mf}' is empty or populated with a placeholder"
                    })
                    issue_seq += 1

        return issues

    @staticmethod
    def calculate_quality_intelligence(
        records: List[Dict[str, Any]],
        clusters: List[Dict[str, Any]],
        issues: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        total_records = len(records)
        if total_records == 0:
            return {
                "overallScore": 100,
                "completenessScore": 100,
                "uniquenessScore": 100,
                "validityScore": 100,
                "totalRecords": 0,
                "duplicateClusters": 0,
                "qualityIssues": 0
            }

        # Uniqueness score
        duplicate_records_count = sum(len(c.get("records", [])) for c in clusters)
        uniqueness_ratio = max(0.0, 1.0 - (duplicate_records_count / total_records))
        uniqueness_score = int(uniqueness_ratio * 100)

        # Validity score
        validity_ratio = max(0.0, 1.0 - (len(issues) / (total_records * 2)))
        validity_score = int(validity_ratio * 100)

        # Completeness score (business fields only; exclude technical/system metadata)
        from app.matching.field_eligibility import SYSTEM_NON_BUSINESS_FIELDS
        total_fields = 0
        populated_fields = 0
        for r in records:
            for k, v in r.items():
                if k.lower() not in SYSTEM_NON_BUSINESS_FIELDS:
                    total_fields += 1
                    if _is_populated_quality_value(v):
                        populated_fields += 1

        completeness_ratio = (populated_fields / total_fields) if total_fields > 0 else 1.0
        completeness_score = int(completeness_ratio * 100)

        overall = int((completeness_score * 0.35) + (uniqueness_score * 0.40) + (validity_score * 0.25))

        return {
            "overallScore": max(0, min(100, overall)),
            "completenessScore": completeness_score,
            "uniquenessScore": uniqueness_score,
            "validityScore": validity_score,
            "totalRecords": total_records,
            "duplicateClusters": len(clusters),
            "qualityIssues": len(issues)
        }
