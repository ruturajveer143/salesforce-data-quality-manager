import re
from typing import Any, Dict, List, Optional
from app.matching.normalizers import PhoneNormalizer

EMAIL_REGEX = re.compile(r"^[\w\.\+\-]+@[\w\-]+\.[a-zA-Z]{2,}$")


def _resolve_mandatory_fields(
    s_object_type: str,
    describe_meta: Optional[Dict[str, Any]] = None,
) -> tuple[str, ...]:
    """
    Returns mandatory quality-check fields applicable to the given sObject.
    Non-CRM/custom objects that lack a Phone field are NOT falsely flagged for missing Phone.
    """
    if s_object_type == "Account":
        candidates: tuple[str, ...] = ("Phone", "BillingCity")
    elif s_object_type in ("Contact", "Lead"):
        candidates = ("Phone",)
    else:
        candidates = ()

    if isinstance(describe_meta, dict) and isinstance(describe_meta.get("fields"), list):
        available = {str(f.get("name") or "") for f in describe_meta["fields"] if f.get("name")}
        return tuple(c for c in candidates if c in available)

    return candidates


def _is_populated_quality_value(v: Any) -> bool:
    """Treats numeric 0 and boolean False as populated values, not empty."""
    if v is None:
        return False
    if isinstance(v, (bool, int, float)):
        return True
    return str(v).strip().lower() not in ("", "null", "none", "n/a", "-")


class DataQualityEngine:
    @staticmethod
    def audit_quality_issues_counts(
        records: List[Dict[str, Any]],
        s_object_type: str = "Account",
        default_region: str = "US",
        preview_cap: int = 2000,
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> tuple:
        """
        Fast single-pass Data Quality audit that returns exact (total_issue_count, previews_up_to_cap)
        without allocating hundreds of thousands of discarded issue dicts on 100K-1M scans.
        """
        previews: List[Dict[str, Any]] = []
        total_count = 0
        mandatory = _resolve_mandatory_fields(s_object_type, describe_meta)
        sobj_upper = s_object_type.upper()
        norm_e164 = PhoneNormalizer.normalize_e164
        clean_digits = PhoneNormalizer.clean_digits
        email_match = EMAIL_REGEX.match
        empty_tokens = ("", "none", "null", "n/a", "-")

        upper_region = (default_region or "US").upper()

        for r in records:
            r_id = str(r.get("Id", ""))
            collect = len(previews) < preview_cap
            rec_name = str(r.get("Name", r_id)) if collect else ""

            # 1. Phone validation
            for phone_field in ("Phone", "MobilePhone"):
                phone_val = r.get(phone_field)
                if phone_val:
                    raw_phone = str(phone_val).strip()
                    if raw_phone:
                        # Exact count-only fast path once preview cap is satisfied (verified bit-identical to normalize_e164)
                        if not collect and raw_phone[0] != "+":
                            if upper_region in ("US", "CA") and len(raw_phone) in (7, 10) and raw_phone.isascii() and raw_phone.isdigit():
                                total_count += 1
                                continue
                            if not raw_phone.isdigit() and any(ch.isdigit() for ch in raw_phone):
                                total_count += 1
                                continue
                        e164, is_valid = norm_e164(raw_phone, default_region)
                        if not is_valid or raw_phone != e164:
                            suggested = e164 or clean_digits(raw_phone)
                            if suggested and suggested != raw_phone:
                                total_count += 1
                                if collect:
                                    previews.append({
                                        "issueId": f"QI-{sobj_upper}-{total_count:04d}",
                                        "sObjectType": s_object_type,
                                        "recordId": r_id,
                                        "recordName": rec_name,
                                        "fieldName": phone_field,
                                        "issueType": "PHONE_NORMALIZATION",
                                        "ruleApplied": "PHONE_E164_NORMALIZATION",
                                        "originalValue": raw_phone,
                                        "currentValue": raw_phone,
                                        "suggestedValue": suggested,
                                        "proposedValue": suggested,
                                        "severity": "MEDIUM",
                                        "approved": False,
                                        "cleanupEligible": True,
                                        "description": f"Standardize {phone_field} to international E.164 format ({suggested})",
                                    })
                                    collect = len(previews) < preview_cap

            # 2. Email validation
            email_val = r.get("Email")
            if email_val:
                raw_email = str(email_val).strip()
                if raw_email:
                    clean_email = raw_email.lower()
                    if not email_match(clean_email):
                        total_count += 1
                        if collect:
                            previews.append({
                                "issueId": f"QI-{sobj_upper}-{total_count:04d}",
                                "sObjectType": s_object_type,
                                "recordId": r_id,
                                "recordName": rec_name,
                                "fieldName": "Email",
                                "issueType": "INVALID_EMAIL_SYNTAX",
                                "ruleApplied": "EMAIL_RFC_SYNTAX_CHECK",
                                "originalValue": raw_email,
                                "currentValue": raw_email,
                                "suggestedValue": clean_email,
                                "proposedValue": clean_email,
                                "severity": "HIGH",
                                "approved": False,
                                "cleanupEligible": False,
                                "description": "Email address does not match standard RFC syntax",
                            })
                            collect = len(previews) < preview_cap
                    elif raw_email != clean_email:
                        total_count += 1
                        if collect:
                            previews.append({
                                "issueId": f"QI-{sobj_upper}-{total_count:04d}",
                                "sObjectType": s_object_type,
                                "recordId": r_id,
                                "recordName": rec_name,
                                "fieldName": "Email",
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
                            collect = len(previews) < preview_cap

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
                        collect = len(previews) < preview_cap

        return total_count, previews

    @staticmethod
    def audit_quality_issues(
        records: List[Dict[str, Any]],
        s_object_type: str = "Account",
        default_region: str = "US",
        describe_meta: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        issues: List[Dict[str, Any]] = []
        issue_seq = 1
        mandatory = _resolve_mandatory_fields(s_object_type, describe_meta)

        for r in records:
            r_id = str(r.get("Id", ""))

            # 1. Phone validation
            for phone_field in ["Phone", "MobilePhone"]:
                phone_val = r.get(phone_field)
                if phone_val and str(phone_val).strip():
                    raw_phone = str(phone_val).strip()
                    e164, is_valid = PhoneNormalizer.normalize_e164(raw_phone, default_region)
                    if not is_valid or raw_phone != e164:
                        suggested = e164 or PhoneNormalizer.clean_digits(raw_phone)
                        if suggested and suggested != raw_phone:
                            issues.append({
                                "issueId": f"QI-{s_object_type.upper()}-{issue_seq:04d}",
                                "sObjectType": s_object_type,
                                "recordId": r_id,
                                "recordName": str(r.get("Name", r_id)),
                                "fieldName": phone_field,
                                "issueType": "PHONE_NORMALIZATION",
                                "ruleApplied": "PHONE_E164_NORMALIZATION",
                                "originalValue": raw_phone,
                                "currentValue": raw_phone,
                                "suggestedValue": suggested,
                                "proposedValue": suggested,
                                "severity": "MEDIUM",
                                "approved": False,
                                "cleanupEligible": True,
                                "description": f"Standardize {phone_field} to international E.164 format ({suggested})"
                            })
                            issue_seq += 1

            # 2. Email validation
            email_val = r.get("Email")
            if email_val and str(email_val).strip():
                raw_email = str(email_val).strip()
                clean_email = raw_email.lower().strip()
                if not EMAIL_REGEX.match(clean_email):
                    issues.append({
                        "issueId": f"QI-{s_object_type.upper()}-{issue_seq:04d}",
                        "sObjectType": s_object_type,
                        "recordId": r_id,
                        "recordName": str(r.get("Name", r_id)),
                        "fieldName": "Email",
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
                        "fieldName": "Email",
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
