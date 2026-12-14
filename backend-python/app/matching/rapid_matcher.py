from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
import jellyfish
from rapidfuzz import fuzz
from app.matching.field_eligibility import (
    CF_ADDR_KEYS,
    CF_ADDR_LBL,
    CF_ADDR_STR,
    CF_COMP,
    CF_COMP_F,
    CF_COMP_STEM,
    CF_DOMAIN,
    CF_EMAIL,
    CF_EMAIL_F,
    CF_E_DOM,
    CF_E_FULL,
    CF_E_LOCAL,
    CF_GEO,
    CF_NAME,
    CF_NAME_F,
    CF_NAME_STEM,
    CF_PHONE,
    CF_PHONE_DIGITS,
    CF_PHONE_F,
    CF_SEC_ITEMS,
    CF_SUF_NORM,
    CF_SUF_RAW,
    CF_WEBSITE,
    CF_WEB_F,
    build_field_meta_map,
    extract_business_fields,
    extract_business_fields_detailed,
    filter_record_by_selected_fields,
    is_matching_eligible_field,
    is_system_or_technical_field,
    lookup_field_meta,
    normalize_selected_fields,
)
from app.matching.matching_config import DEFAULT_MATCHING_CONFIG, get_matching_config, sanitize_matching_config
from app.matching.normalizers import (
    AddressNormalizer,
    EmailNormalizer,
    FREE_EMAIL_DOMAINS,
    NameStemmer,
    PhoneNormalizer,
)
from app.matching.placeholders import (
    identifier_conflicts,
    is_generic_website,
    is_placeholder_email,
    is_placeholder_phone,
    person_name_conflict,
)


class MatchClassification:
    CONFIRMED_DUPLICATE = "CONFIRMED_DUPLICATE"
    POSSIBLE_DUPLICATE = "POSSIBLE_DUPLICATE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    NOT_DUPLICATE = "NOT_DUPLICATE"


#: Machine-readable match labels consumed by the bulk-merge policy gate (Finding B-4).
MATCH_LABEL_CONFIRMED = "confirmed"
MATCH_LABEL_REVIEW_REQUIRED = "review_required"
MATCH_LABEL_NOT_DUPLICATE = "not_duplicate"


def _match_label_for(classification: str, hard_conflict_reasons: Optional[List[str]] = None) -> str:
    """Maps a classification to the persisted ``matchLabel`` (hard conflicts always demote)."""
    if hard_conflict_reasons:
        # A hard conflict can never be "confirmed"; keep NOT_DUPLICATE pairs out of the queue too.
        if classification == MatchClassification.NOT_DUPLICATE:
            return MATCH_LABEL_NOT_DUPLICATE
        return MATCH_LABEL_REVIEW_REQUIRED
    if classification == MatchClassification.CONFIRMED_DUPLICATE:
        return MATCH_LABEL_CONFIRMED
    if classification == MatchClassification.NOT_DUPLICATE:
        return MATCH_LABEL_NOT_DUPLICATE
    return MATCH_LABEL_REVIEW_REQUIRED


class MatchResult:
    def __init__(
        self,
        classification: str,
        confidence_score: int,
        name_similarity: float,
        positive_reasons: List[str],
        negative_reasons: List[str],
        matching_signals: List[str],
        conflicting_fields: Optional[List[str]] = None,
        responsible_fields: Optional[List[str]] = None,
        hard_conflict_reasons: Optional[List[str]] = None,
    ):
        self.classification = classification
        self.confidence_score = max(0, min(100, confidence_score))
        self.name_similarity = round(name_similarity, 3)
        self.positive_reasons = positive_reasons or []
        self.negative_reasons = negative_reasons or []
        self.matching_signals = matching_signals or []
        self.conflicting_fields = conflicting_fields or []
        self.responsible_fields = responsible_fields or []
        self.hard_conflict_reasons = hard_conflict_reasons or []
        self.combined_match_reasons = self.positive_reasons + self.negative_reasons

    @property
    def is_duplicate_or_review_candidate(self) -> bool:
        return self.classification != MatchClassification.NOT_DUPLICATE

    @property
    def match_label(self) -> str:
        """'confirmed' only for a clean CONFIRMED_DUPLICATE with zero hard conflicts (B-4)."""
        return _match_label_for(self.classification, self.hard_conflict_reasons)

    @property
    def has_hard_conflict(self) -> bool:
        return bool(self.hard_conflict_reasons)


class RapidIdentityMatcher:
    @staticmethod
    def extract_display_name(
        record: Dict[str, Any], describe_meta: Optional[Dict[str, Any]] = None
    ) -> str:
        name_val, _, _, _, _ = extract_business_fields(record, describe_meta)
        return name_val

    @staticmethod
    def extract_first_phone(
        record: Dict[str, Any], describe_meta: Optional[Dict[str, Any]] = None
    ) -> str:
        _, phone_val, _, _, _ = extract_business_fields(record, describe_meta)
        return phone_val

    @staticmethod
    def extract_first_email(
        record: Dict[str, Any], describe_meta: Optional[Dict[str, Any]] = None
    ) -> str:
        _, _, email_val, _, _ = extract_business_fields(record, describe_meta)
        return email_val

    @staticmethod
    def extract_domain(
        record: Dict[str, Any], describe_meta: Optional[Dict[str, Any]] = None
    ) -> str:
        _, _, email, website, _ = extract_business_fields(record, describe_meta)
        if website:
            w = (
                website.lower()
                .replace("https://", "")
                .replace("http://", "")
                .replace("www.", "")
            )
            domain = w.split("/")[0].split(":")[0]
            if domain:
                return domain

        if email and "@" in email:
            d = email.split("@")[1].strip()
            if d and d not in FREE_EMAIL_DOMAINS:
                return d
        return ""

    @staticmethod
    def _friendly_label(field_name: str, meta_map: Dict[str, Dict[str, Any]]) -> str:
        if "+" in (field_name or ""):
            return " + ".join(
                RapidIdentityMatcher._friendly_label(part.strip(), meta_map)
                for part in field_name.split("+")
            )
        meta = lookup_field_meta(field_name, meta_map)
        if meta and meta.get("label"):
            return str(meta["label"]).strip()
        return field_name

    @staticmethod
    def evaluate(
        r1: Dict[str, Any],
        r2: Dict[str, Any],
        describe_meta: Optional[Dict[str, Any]] = None,
        weights: Optional[Dict[str, int]] = None,
        selected_fields: Optional[Iterable[str]] = None,
        _meta_map: Optional[Dict[str, Dict[str, Any]]] = None,
        _preextracted: Optional[Tuple[Any, Any]] = None,
        _score_only: bool = False,
    ) -> MatchResult:
        result, _ = RapidIdentityMatcher.evaluate_detailed(
            r1,
            r2,
            describe_meta=describe_meta,
            weights=weights,
            selected_fields=selected_fields,
            _build_explanation=False,
            _meta_map=_meta_map,
            _preextracted=_preextracted,
            _score_only=_score_only,
        )
        return result

    @staticmethod
    def evaluate_detailed(
        r1: Dict[str, Any],
        r2: Dict[str, Any],
        describe_meta: Optional[Dict[str, Any]] = None,
        weights: Optional[Dict[str, int]] = None,
        selected_fields: Optional[Iterable[str]] = None,
        _build_explanation: bool = True,
        _meta_map: Optional[Dict[str, Dict[str, Any]]] = None,
        _preextracted: Optional[Tuple[Any, Any]] = None,
        _score_only: bool = False,
    ) -> Tuple[MatchResult, Dict[str, Any]]:
        if isinstance(weights, dict) and weights.keys() >= DEFAULT_MATCHING_CONFIG.keys():
            cfg = weights if _score_only else sanitize_matching_config(weights)
        else:
            cfg = get_matching_config()
            if isinstance(weights, dict):
                for k, v in weights.items():
                    if k in cfg and v is not None:
                        try:
                            cfg[k] = max(0, min(100, int(v)))
                        except Exception:
                            pass

        name_w = cfg["nameWeight"]
        phone_w = cfg["phoneWeight"]
        email_w = cfg["emailWeight"]
        domain_w = cfg["domainWeight"]
        addr_w = cfg["addressWeight"]
        sec_w = cfg["secondaryFieldWeight"]
        suffix_pen_w = cfg["legalSuffixPenalty"]
        geo_pen_w = cfg["geographicPenalty"]

        selected_norm = normalize_selected_fields(selected_fields) if selected_fields else None
        single_field_mode = bool(selected_norm and len(selected_norm) == 1)

        if _preextracted is None and (not r1 or not r2):
            res = MatchResult(
                MatchClassification.NOT_DUPLICATE,
                0,
                0.0,
                [],
                ["Invalid record reference"],
                [],
            )
            return res, {
                "scoringModel": "Rule-Based Match Score (0-100 pts, uncalibrated)",
                "isCalibratedProbability": False,
                "appliedWeights": cfg,
                "selectedFieldsUsed": selected_norm or [],
                "conflictingFields": [],
                "comparedFields": [],
                "negativeEvidence": [{"fieldName": "Record", "fieldLabel": "Record", "reason": "Invalid record reference", "penaltyPoints": 0, "isHardConflict": False}],
                "ignoredFields": [],
                "excludedSystemFieldsCount": 0,
                "scoreCalculation": {
                    "positiveTotal": 0,
                    "penaltyTotal": 0,
                    "rawScore": 0,
                    "clamped": False,
                    "finalScore": 0,
                    "classification": res.classification,
                    "formula": "0 (positive) - 0 (penalties) = 0 -> 0 / 100",
                },
            }

        meta_map = _meta_map if _meta_map is not None else build_field_meta_map(describe_meta)
        t1 = t2 = None
        pre1 = pre2 = None
        if _preextracted is not None:
            work_r1 = r1
            work_r2 = r2
            ext1, ext2 = _preextracted
            if isinstance(ext1, tuple):
                t1 = ext1
                name1, name_f1 = t1[CF_NAME], t1[CF_NAME_F]
                comp1, comp_f1 = t1[CF_COMP], t1[CF_COMP_F]
                phone1, phone_f1 = t1[CF_PHONE], t1[CF_PHONE_F]
                email1, email_f1 = t1[CF_EMAIL], t1[CF_EMAIL_F]
                website1, web_f1 = t1[CF_WEBSITE], t1[CF_WEB_F]
                sec_items1 = t1[CF_SEC_ITEMS]
                texts1 = None
            else:
                pre1 = ext1.get("_pre")
                name1, name_f1 = ext1["name"]
                comp1, comp_f1 = ext1.get("company", ("", None))
                phone1, phone_f1 = ext1["phone"]
                email1, email_f1 = ext1["email"]
                website1, web_f1 = ext1["website"]
                texts1 = ext1["secondary_texts"]
                sec_items1 = None
            if isinstance(ext2, tuple):
                t2 = ext2
                name2, name_f2 = t2[CF_NAME], t2[CF_NAME_F]
                comp2, comp_f2 = t2[CF_COMP], t2[CF_COMP_F]
                phone2, phone_f2 = t2[CF_PHONE], t2[CF_PHONE_F]
                email2, email_f2 = t2[CF_EMAIL], t2[CF_EMAIL_F]
                website2, web_f2 = t2[CF_WEBSITE], t2[CF_WEB_F]
                sec_items2 = t2[CF_SEC_ITEMS]
                texts2 = None
            else:
                pre2 = ext2.get("_pre")
                name2, name_f2 = ext2["name"]
                comp2, comp_f2 = ext2.get("company", ("", None))
                phone2, phone_f2 = ext2["phone"]
                email2, email_f2 = ext2["email"]
                website2, web_f2 = ext2["website"]
                texts2 = ext2["secondary_texts"]
                sec_items2 = None
        else:
            work_r1 = filter_record_by_selected_fields(r1, selected_norm, describe_meta=describe_meta) if selected_norm else r1
            work_r2 = filter_record_by_selected_fields(r2, selected_norm, describe_meta=describe_meta) if selected_norm else r2
            ext1 = extract_business_fields_detailed(work_r1, describe_meta, selected_fields=selected_norm)
            ext2 = extract_business_fields_detailed(work_r2, describe_meta, selected_fields=selected_norm)
            name1, name_f1 = ext1["name"]
            name2, name_f2 = ext2["name"]
            comp1, comp_f1 = ext1.get("company", ("", None))
            comp2, comp_f2 = ext2.get("company", ("", None))
            phone1, phone_f1 = ext1["phone"]
            phone2, phone_f2 = ext2["phone"]
            email1, email_f1 = ext1["email"]
            email2, email_f2 = ext2["email"]
            website1, web_f1 = ext1["website"]
            website2, web_f2 = ext2["website"]
            texts1 = ext1["secondary_texts"]
            texts2 = ext2["secondary_texts"]
            sec_items1 = sec_items2 = None

        if not any((name1, comp1, phone1, email1, website1, texts1 if texts1 is not None else sec_items1)) or not any(
            (name2, comp2, phone2, email2, website2, texts2 if texts2 is not None else sec_items2)
        ):
            res = MatchResult(
                MatchClassification.NOT_DUPLICATE,
                0,
                0.0,
                [],
                ["No eligible business matching fields populated (system fields excluded)"],
                [],
            )
            return res, {
                "scoringModel": "Rule-Based Match Score (0-100 pts, uncalibrated)",
                "isCalibratedProbability": False,
                "appliedWeights": cfg,
                "selectedFieldsUsed": selected_norm or [],
                "conflictingFields": [],
                "comparedFields": [],
                "negativeEvidence": [
                    {
                        "fieldName": "Business Profile",
                        "fieldLabel": "Business Profile",
                        "reason": "No eligible business matching fields populated (system fields excluded)",
                        "penaltyPoints": 0,
                        "isHardConflict": False,
                    }
                ],
                "ignoredFields": [],
                "excludedSystemFieldsCount": 0,
                "scoreCalculation": {
                    "positiveTotal": 0,
                    "penaltyTotal": 0,
                    "rawScore": 0,
                    "clamped": False,
                    "finalScore": 0,
                    "classification": res.classification,
                    "formula": "0 (positive) - 0 (penalties) = 0 -> 0 / 100",
                },
            }

        def _dom(website: str, email: str) -> str:
            if website:
                w = (
                    website.lower()
                    .replace("https://", "")
                    .replace("http://", "")
                    .replace("www.", "")
                )
                d = w.split("/")[0].split(":")[0]
                if d:
                    return d
            if email and "@" in email:
                d = email.split("@", 1)[1].strip()
                if d and d not in FREE_EMAIL_DOMAINS:
                    return d
            return ""

        if t1 is not None:
            domain1 = t1[CF_DOMAIN]
        elif pre1 is not None:
            domain1 = pre1[9]
        else:
            domain1 = _dom(website1, email1)
        if t2 is not None:
            domain2 = t2[CF_DOMAIN]
        elif pre2 is not None:
            domain2 = pre2[9]
        else:
            domain2 = _dom(website2, email2)

        # ---- Findings D-1 / D-2: strip placeholder signals BEFORE any scoring ----------
        # Placeholder / junk values carry no identity evidence. They are dropped here (not merely
        # penalised) so a shared "0000000000" phone or "noreply@acme.com" mailbox can never build
        # a duplicate group, and so a junk value can never masquerade as a *conflict* either.
        placeholder_notes: List[str] = []
        if phone1 and is_placeholder_phone(phone1):
            placeholder_notes.append(f"Placeholder phone ignored: '{phone1}'")
            phone1 = ""
        if phone2 and is_placeholder_phone(phone2):
            placeholder_notes.append(f"Placeholder phone ignored: '{phone2}'")
            phone2 = ""
        if email1 and is_placeholder_email(email1):
            placeholder_notes.append(f"Placeholder email ignored: '{email1}'")
            email1 = ""
        if email2 and is_placeholder_email(email2):
            placeholder_notes.append(f"Placeholder email ignored: '{email2}'")
            email2 = ""
        if website1 and is_generic_website(website1):
            placeholder_notes.append(f"Generic website ignored: '{website1}'")
            website1 = ""
        if website2 and is_generic_website(website2):
            placeholder_notes.append(f"Generic website ignored: '{website2}'")
            website2 = ""
        exact_email_matched = bool(email1 and email2 and email1 == email2)
        if not email1 or not email2:
            # Recompute the domain views so a stripped placeholder email cannot keep anchoring a
            # corporate-domain match through the pre-extracted feature tuple.
            domain1 = _dom(website1, email1)
            domain2 = _dom(website2, email2)
        if is_generic_website(domain1):
            domain1 = ""
        if is_generic_website(domain2):
            domain2 = ""

        pos_reasons: List[str] = []
        neg_reasons: List[str] = [] + placeholder_notes
        signals: List[str] = []
        compared_fields: List[Dict[str, Any]] = []
        negative_evidence: List[Dict[str, Any]] = []
        ignored_fields: List[Dict[str, Any]] = []
        evaluated_api_fields = set()

        positive_total = 0
        penalty_total = 0
        matched_strong_fields = 0
        want_notes = bool(_build_explanation or not _score_only)
        name_sim = 0.0
        conflicting_suffix = False
        conflicting_geo = False
        conflicting_identity = False
        conflicting_fields_list: List[str] = []
        responsible_fields_list: List[str] = []

        def _mark_conflict_field(label: str) -> None:
            if label and label not in conflicting_fields_list:
                conflicting_fields_list.append(label)

        def _mark_responsible_field(label: str) -> None:
            if label and label not in responsible_fields_list:
                responsible_fields_list.append(label)

        # Effective weights adjust cleanly when user explicitly selects exactly 1 field
        eff_name_w = max(name_w, 65) if single_field_mode else name_w
        eff_phone_w = max(phone_w, 75) if single_field_mode else phone_w
        eff_email_w = max(email_w, 75) if single_field_mode else email_w
        eff_comp_w = max(sec_w, 65) if single_field_mode else sec_w
        eff_addr_w = max(addr_w, 65) if single_field_mode else addr_w

        # 1. Name Analysis via RapidFuzz & Jellyfish (business names only; never Id/auto-number)
        name_field_name = name_f1 or name_f2 or "Name"
        if name_f1:
            for part in name_f1.split("+"):
                evaluated_api_fields.add(part.strip().lower())
        if name_f2:
            for part in name_f2.split("+"):
                evaluated_api_fields.add(part.strip().lower())
        name_label = RapidIdentityMatcher._friendly_label(name_field_name, meta_map) if want_notes else name_field_name

        name_pos = 0
        name_pen = 0
        name_notes: List[str] = []
        if name1 and name2:
            stem1 = t1[CF_NAME_STEM] if t1 is not None else (pre1[0] if pre1 is not None else NameStemmer.strip_legal_and_geo(name1))
            stem2 = t2[CF_NAME_STEM] if t2 is not None else (pre2[0] if pre2 is not None else NameStemmer.strip_legal_and_geo(name2))

            token_sort = fuzz.token_sort_ratio(name1, name2) / 100.0
            jaro_sim = jellyfish.jaro_winkler_similarity(stem1 or name1, stem2 or name2)
            name_sim = max(token_sort, jaro_sim)

            if t1 is not None:
                suffix1, norm1 = t1[CF_SUF_RAW], t1[CF_SUF_NORM]
            elif pre1 is not None:
                suffix1, norm1 = pre1[1], pre1[2]
            else:
                suffix1 = NameStemmer.extract_legal_suffix(name1)
                norm1 = NameStemmer.normalize_suffix(suffix1) if suffix1 else ""

            if t2 is not None:
                suffix2, norm2 = t2[CF_SUF_RAW], t2[CF_SUF_NORM]
            elif pre2 is not None:
                suffix2, norm2 = pre2[1], pre2[2]
            else:
                suffix2 = NameStemmer.extract_legal_suffix(name2)
                norm2 = NameStemmer.normalize_suffix(suffix2) if suffix2 else ""

            if suffix1 and suffix2:
                if norm1 != norm2:
                    conflicting_suffix = True
                    name_pen += suffix_pen_w
                    if want_notes:
                        _mark_conflict_field(name_label)
                        msg = f"Conflicting legal entity suffix: '{suffix1}' vs '{suffix2}' (Separate corporate entities)"
                        neg_reasons.append(msg)
                        name_notes.append(msg)
                        if _build_explanation:
                            negative_evidence.append({
                                "fieldName": name_field_name,
                                "fieldLabel": name_label,
                                "reason": msg,
                                "penaltyPoints": suffix_pen_w,
                                "isHardConflict": True,
                            })

            geo1 = t1[CF_GEO] if t1 is not None else (pre1[3] if pre1 is not None else NameStemmer.extract_geographic_token(name1))
            geo2 = t2[CF_GEO] if t2 is not None else (pre2[3] if pre2 is not None else NameStemmer.extract_geographic_token(name2))
            if geo1 and geo2 and geo1 != geo2:
                conflicting_geo = True
                name_pen += geo_pen_w
                if want_notes:
                    _mark_conflict_field(name_label)
                    msg = f"Distinct regional designations in name: '{geo1}' vs '{geo2}' (Regional subsidiaries)"
                    neg_reasons.append(msg)
                    name_notes.append(msg)
                    if _build_explanation:
                        negative_evidence.append({
                            "fieldName": name_field_name,
                            "fieldLabel": name_label,
                            "reason": msg,
                            "penaltyPoints": geo_pen_w,
                            "isHardConflict": True,
                        })
            elif (geo1 and not geo2) or (not geo1 and geo2):
                conflicting_geo = True
                name_pen += geo_pen_w
                if want_notes:
                    present_geo = geo1 or geo2
                    _mark_conflict_field(name_label)
                    msg = f"Regional designation on one entity ('{present_geo}') vs parent entity (Parent/Subsidiary)"
                    neg_reasons.append(msg)
                    name_notes.append(msg)
                    if _build_explanation:
                        negative_evidence.append({
                            "fieldName": name_field_name,
                            "fieldLabel": name_label,
                            "reason": msg,
                            "penaltyPoints": geo_pen_w,
                            "isHardConflict": True,
                        })

            if name_sim >= 0.95:
                name_pos = eff_name_w
                if want_notes:
                    msg = f"Exact/high name match ({round(name_sim * 100, 1)}%): '{name1}' vs '{name2}'"
                    pos_reasons.append(msg)
                    name_notes.append(msg)
                    signals.append("High Name Similarity")
                    _mark_responsible_field(name_label)
            elif name_sim >= 0.85:
                name_pos = round(eff_name_w * 0.8)
                if want_notes:
                    msg = f"Fuzzy name match ({round(name_sim * 100, 1)}%): '{name1}' vs '{name2}'"
                    pos_reasons.append(msg)
                    name_notes.append(msg)
                    signals.append("Fuzzy Name Match")
                    _mark_responsible_field(name_label)
            elif name_sim >= 0.70:
                name_pos = round(eff_name_w * 0.5)
                if want_notes:
                    msg = f"Moderate name match ({round(name_sim * 100, 1)}%): '{name1}' vs '{name2}'"
                    pos_reasons.append(msg)
                    name_notes.append(msg)
                    _mark_responsible_field(name_label)
            elif name_sim < 0.65 and not conflicting_suffix and not conflicting_geo:
                conflicting_identity = True
                _mark_conflict_field(name_label)
                conflict_pen = 0 if exact_email_matched else 35
                name_pen += conflict_pen
                if want_notes:
                    msg = f"Conflicting identity name ({round(name_sim * 100, 1)}% similarity): '{name1}' vs '{name2}'"
                    neg_reasons.append(msg)
                    name_notes.append(msg)
                    if _build_explanation:
                        negative_evidence.append({
                            "fieldName": name_field_name,
                            "fieldLabel": name_label,
                            "reason": msg,
                            "penaltyPoints": conflict_pen,
                            "isHardConflict": True,
                        })

            positive_total += name_pos
            penalty_total += name_pen
            if name_pos > 0 and round(name_sim, 3) >= 0.70:
                matched_strong_fields += 1
            if _build_explanation:
                name_outcome = "CONFLICT" if (name_pen > 0 or (name_sim < 0.65 and not conflicting_suffix and not conflicting_geo)) else ("MATCH" if name_pos >= eff_name_w else ("PARTIAL_MATCH" if name_pos > 0 else "MISMATCH"))
                compared_fields.append({
                    "fieldName": name_field_name,
                    "fieldLabel": name_label,
                    "category": "Name / Entity",
                    "masterValue": name1,
                    "duplicateValue": name2,
                    "matchingMethod": "Fuzzy Name + Token Company Stemming + Suffix/Geo Check",
                    "fieldWeight": eff_name_w,
                    "similarity": round(name_sim, 3),
                    "positiveContribution": name_pos,
                    "negativePenalty": name_pen,
                    "netContribution": name_pos - name_pen,
                    "outcome": name_outcome,
                    "evidenceNotes": name_notes,
                })
        elif (name1 or name2) and _build_explanation:
            ignored_fields.append({
                "fieldName": name_field_name,
                "fieldLabel": name_label,
                "category": "Name / Entity",
                "reason": "Populated in only one record; cannot score name similarity",
            })

        # 1B. Company Matching (for Lead/Person objects where Company is separate from Name)
        comp_field_name = comp_f1 or comp_f2 or "Company"
        if comp_f1:
            evaluated_api_fields.add(comp_f1.lower())
        if comp_f2:
            evaluated_api_fields.add(comp_f2.lower())
        if comp1 and comp2 and comp_field_name.lower() != name_field_name.lower():
            comp_label = RapidIdentityMatcher._friendly_label(comp_field_name, meta_map) if want_notes else comp_field_name
            c_stem1 = t1[CF_COMP_STEM] if t1 is not None else (pre1[4] if pre1 is not None else NameStemmer.strip_legal_and_geo(comp1))
            c_stem2 = t2[CF_COMP_STEM] if t2 is not None else (pre2[4] if pre2 is not None else NameStemmer.strip_legal_and_geo(comp2))
            comp_sim = max(
                fuzz.token_sort_ratio(comp1, comp2) / 100.0,
                jellyfish.jaro_winkler_similarity(c_stem1 or comp1, c_stem2 or comp2),
            )
            comp_pos = 0
            comp_pen = 0
            comp_notes: List[str] = []
            comp_outcome = "MISMATCH"
            if comp_sim >= 0.90:
                comp_pos = eff_comp_w
                if want_notes:
                    msg = f"Matching company ({round(comp_sim * 100)}%): '{comp1}' vs '{comp2}'"
                    pos_reasons.append(msg)
                    comp_notes.append(msg)
                    signals.append("Matching Company")
                    _mark_responsible_field(comp_label)
                    comp_outcome = "MATCH"
            elif comp_sim >= 0.72:
                comp_pos = round(eff_comp_w * 0.65)
                if want_notes:
                    msg = f"Similar company ({round(comp_sim * 100)}%): '{comp1}' vs '{comp2}'"
                    pos_reasons.append(msg)
                    comp_notes.append(msg)
                    signals.append("Similar Company")
                    _mark_responsible_field(comp_label)
                    comp_outcome = "PARTIAL_MATCH"
            elif comp_sim < 0.65:
                conflicting_identity = True
                comp_pen = 0 if exact_email_matched else 25
                if want_notes:
                    _mark_conflict_field(comp_label)
                    msg = f"Conflicting company values ({round(comp_sim * 100)}% similarity): '{comp1}' vs '{comp2}'"
                    neg_reasons.append(msg)
                    comp_notes.append(msg)
                    if _build_explanation:
                        negative_evidence.append({
                            "fieldName": comp_field_name,
                            "fieldLabel": comp_label,
                            "reason": msg,
                            "penaltyPoints": comp_pen,
                            "isHardConflict": True,
                        })
                    comp_outcome = "CONFLICT"
            elif want_notes:
                msg = f"Different companies ({round(comp_sim * 100)}% similarity): '{comp1}' vs '{comp2}'"
                comp_notes.append(msg)
                comp_outcome = "MISMATCH"

            positive_total += comp_pos
            penalty_total += comp_pen
            if comp_pos > 0 and round(comp_sim, 3) >= 0.70:
                matched_strong_fields += 1
            if _build_explanation:
                compared_fields.append({
                    "fieldName": comp_field_name,
                    "fieldLabel": comp_label,
                    "category": "Company / Organization",
                    "masterValue": comp1,
                    "duplicateValue": comp2,
                    "matchingMethod": "Company Name Stemming & Token Similarity",
                    "fieldWeight": eff_comp_w,
                    "similarity": round(comp_sim, 3),
                    "positiveContribution": comp_pos,
                    "negativePenalty": comp_pen,
                    "netContribution": comp_pos - comp_pen,
                    "outcome": comp_outcome,
                    "evidenceNotes": comp_notes,
                })
        elif (comp1 or comp2) and comp_field_name.lower() != name_field_name.lower() and _build_explanation:
            ignored_fields.append({
                "fieldName": comp_field_name,
                "fieldLabel": RapidIdentityMatcher._friendly_label(comp_field_name, meta_map),
                "category": "Company / Organization",
                "reason": "Company populated in only one record",
            })

        # 2. Phone Matching via Digits & E.164
        # Placeholder phones were blanked above; the pre-extracted feature tuple would otherwise
        # still hand back the junk digits and let "0000000000" score as an exact phone match.
        digits1 = (
            ""
            if not phone1
            else (t1[CF_PHONE_DIGITS] if t1 is not None else (pre1[5] if pre1 is not None else PhoneNormalizer.clean_digits(phone1)))
        )
        digits2 = (
            ""
            if not phone2
            else (t2[CF_PHONE_DIGITS] if t2 is not None else (pre2[5] if pre2 is not None else PhoneNormalizer.clean_digits(phone2)))
        )
        phone_field_name = phone_f1 or phone_f2 or "Phone"
        if phone_f1:
            evaluated_api_fields.add(phone_f1.lower())
        if phone_f2:
            evaluated_api_fields.add(phone_f2.lower())
        phone_label = RapidIdentityMatcher._friendly_label(phone_field_name, meta_map) if want_notes else phone_field_name

        if digits1 and digits2:
            d1_tail = digits1[-10:] if len(digits1) >= 10 else digits1
            d2_tail = digits2[-10:] if len(digits2) >= 10 else digits2

            phone_pos = 0
            phone_pen = 0
            phone_notes: List[str] = []
            phone_outcome = "MISMATCH"
            if d1_tail == d2_tail:
                phone_pos = eff_phone_w
                if want_notes:
                    msg = f"Normalized phone match: {digits1}"
                    pos_reasons.append(msg)
                    phone_notes.append(msg)
                    signals.append("Exact Phone Match")
                    _mark_responsible_field(phone_label)
                    phone_outcome = "MATCH"
            else:
                if len(digits1) >= 7 and len(digits2) >= 7:
                    conflicting_identity = True
                    phone_pen = 0 if exact_email_matched else (5 if name_sim >= 0.92 else 20)
                    if want_notes:
                        _mark_conflict_field(phone_label)
                        msg = f"Conflicting phone numbers: '{phone1}' vs '{phone2}'"
                        neg_reasons.append(msg)
                        phone_notes.append(msg)
                        if _build_explanation:
                            negative_evidence.append({
                                "fieldName": phone_field_name,
                                "fieldLabel": phone_label,
                                "reason": msg,
                                "penaltyPoints": phone_pen,
                                "isHardConflict": True,
                            })
                        phone_outcome = "CONFLICT"
                elif want_notes:
                    msg = f"Unparseable/incomplete phone value ('{phone1}' vs '{phone2}') — ignored as conflict evidence"
                    phone_notes.append(msg)
                    phone_outcome = "MISMATCH"
            positive_total += phone_pos
            penalty_total += phone_pen
            if phone_pos > 0:
                matched_strong_fields += 1
            if _build_explanation:
                compared_fields.append({
                    "fieldName": phone_field_name,
                    "fieldLabel": phone_label,
                    "category": "Contact",
                    "masterValue": phone1,
                    "duplicateValue": phone2,
                    "matchingMethod": "Phone Normalization & 10-Digit E.164 Tail Exact Match",
                    "fieldWeight": eff_phone_w,
                    "similarity": 1.0 if phone_pos > 0 else 0.0,
                    "positiveContribution": phone_pos,
                    "negativePenalty": phone_pen,
                    "netContribution": phone_pos - phone_pen,
                    "outcome": phone_outcome,
                    "evidenceNotes": phone_notes,
                })
        elif (phone1 or phone2) and _build_explanation:
            ignored_fields.append({
                "fieldName": phone_field_name,
                "fieldLabel": phone_label,
                "category": "Contact",
                "reason": "Phone number populated in only one record",
            })

        # 3. Email Matching (Exact vs Fuzzy Local-Part vs Corporate Domain vs Public Domain)
        email_field_name = email_f1 or email_f2 or "Email"
        if email_f1:
            evaluated_api_fields.add(email_f1.lower())
        if email_f2:
            evaluated_api_fields.add(email_f2.lower())
        email_label = RapidIdentityMatcher._friendly_label(email_field_name, meta_map) if want_notes else email_field_name

        if email1 and email2:
            email_pos = 0
            email_pen = 0
            email_sim = 0.0
            email_notes: List[str] = []
            email_method = ""
            email_outcome = "MISMATCH"
            if t1 is not None:
                e1_full, local1, dom1 = t1[CF_E_FULL], t1[CF_E_LOCAL], t1[CF_E_DOM]
            elif pre1 is not None:
                e1_full, local1, dom1 = pre1[6], pre1[7], pre1[8]
            else:
                e1_full, local1, dom1 = EmailNormalizer.parse(email1)
            if t2 is not None:
                e2_full, local2, dom2 = t2[CF_E_FULL], t2[CF_E_LOCAL], t2[CF_E_DOM]
            elif pre2 is not None:
                e2_full, local2, dom2 = pre2[6], pre2[7], pre2[8]
            else:
                e2_full, local2, dom2 = EmailNormalizer.parse(email2)

            if e1_full == e2_full:
                email_pos = eff_email_w
                email_sim = 1.0
                if want_notes:
                    msg = f"Exact email match: {e1_full}"
                    pos_reasons.append(msg)
                    email_notes.append(msg)
                    signals.append("Exact Email Match")
                    _mark_responsible_field(email_label)
                    email_method = "Exact Email Match"
                    email_outcome = "MATCH"
            elif dom1 and dom2 and dom1 == dom2:
                local_sim = max(
                    fuzz.token_sort_ratio(local1, local2),
                    fuzz.ratio(local1, local2),
                ) / 100.0
                stripped_eq = (
                    EmailNormalizer.strip_local_separators(local1)
                    == EmailNormalizer.strip_local_separators(local2)
                )
                alias_match = EmailNormalizer.is_initial_lastname_match(local1, local2)
                is_public = EmailNormalizer.is_public_domain(dom1)

                if is_public:
                    if stripped_eq or local_sim >= 0.85:
                        email_pos = min(eff_email_w, round(eff_email_w * 0.65))
                        email_sim = round(max(local_sim, 0.9 if stripped_eq else local_sim), 3)
                        if want_notes:
                            msg = f"Fuzzy email local-part similarity on public domain ({dom1}): '{e1_full}' vs '{e2_full}'"
                            pos_reasons.append(msg)
                            email_notes.append(msg)
                            signals.append("Fuzzy Email Match")
                            _mark_responsible_field(email_label)
                            email_method = "Fuzzy Email Local-Part Match"
                            email_outcome = "PARTIAL_MATCH"
                    else:
                        conflicting_identity = True
                        email_pen = 25
                        email_sim = round(local_sim * 0.3, 3)
                        if want_notes:
                            _mark_conflict_field(email_label)
                            msg = f"Public email domain '{dom1}' ignored (never indicates duplicate); different email mailboxes '{local1}' vs '{local2}'"
                            neg_reasons.append(msg)
                            email_notes.append(msg)
                            if _build_explanation:
                                negative_evidence.append({
                                    "fieldName": email_field_name,
                                    "fieldLabel": email_label,
                                    "reason": msg,
                                    "penaltyPoints": email_pen,
                                    "isHardConflict": True,
                                })
                            email_method = "Public Domain Ignored & Mailbox Mismatch"
                            email_outcome = "CONFLICT"
                else:
                    if stripped_eq or alias_match or local_sim >= 0.72:
                        email_pos = min(eff_email_w, round(eff_email_w * 0.70))
                        email_sim = round(max(local_sim, 0.85 if (stripped_eq or alias_match) else local_sim), 3)
                        if want_notes:
                            msg = f"Fuzzy email match on corporate domain {dom1}: '{e1_full}' vs '{e2_full}'"
                            pos_reasons.append(msg)
                            email_notes.append(msg)
                            signals.append("Fuzzy Email Match")
                            _mark_responsible_field(email_label)
                            email_method = "Fuzzy Corporate Email Match"
                            email_outcome = "PARTIAL_MATCH"
                    else:
                        # Same corporate domain only (+10), conflicting person mailboxes (-20)
                        email_pos = min(eff_email_w, max(0, round(eff_email_w * (10.0 / 45.0))))
                        email_pen = 20
                        email_sim = round(local_sim * 0.5, 3)
                        conflicting_identity = True
                        if want_notes:
                            _mark_conflict_field(email_label)
                            msg = f"Shared corporate domain ({dom1}) but conflicting personal mailboxes: '{e1_full}' vs '{e2_full}'"
                            neg_reasons.append(msg)
                            email_notes.append(msg)
                            signals.append("Matching Domain")
                            if _build_explanation:
                                negative_evidence.append({
                                    "fieldName": email_field_name,
                                    "fieldLabel": email_label,
                                    "reason": msg,
                                    "penaltyPoints": email_pen,
                                    "isHardConflict": True,
                                })
                            email_method = "Corporate Domain Similarity (Mailbox Conflict)"
                            email_outcome = "CONFLICT"
            else:
                # Different domains: allow exact local-part + 1-char typo in domain
                dom_typo_sim = fuzz.ratio(dom1, dom2) / 100.0 if (dom1 and dom2) else 0.0
                if local1 and local1 == local2 and dom_typo_sim >= 0.85:
                    email_pos = min(eff_email_w, round(eff_email_w * 0.60))
                    email_sim = round(dom_typo_sim, 3)
                    if want_notes:
                        msg = f"Fuzzy email domain match (same mailbox '{local1}'): '{e1_full}' vs '{e2_full}'"
                        pos_reasons.append(msg)
                        email_notes.append(msg)
                        signals.append("Fuzzy Email Match")
                        _mark_responsible_field(email_label)
                        email_method = "Fuzzy Email Domain Typo Match"
                        email_outcome = "PARTIAL_MATCH"
                else:
                    valid_e1 = bool(dom1 and "." in dom1)
                    valid_e2 = bool(dom2 and "." in dom2)
                    if valid_e1 and valid_e2:
                        conflicting_identity = True
                        email_pen = 25
                        if want_notes:
                            _mark_conflict_field(email_label)
                            msg = f"Conflicting email addresses: '{e1_full}' vs '{e2_full}'"
                            neg_reasons.append(msg)
                            email_notes.append(msg)
                            if _build_explanation:
                                negative_evidence.append({
                                    "fieldName": email_field_name,
                                    "fieldLabel": email_label,
                                    "reason": msg,
                                    "penaltyPoints": email_pen,
                                    "isHardConflict": True,
                                })
                            email_method = "Email Mismatch / Conflict"
                            email_outcome = "CONFLICT"
                    elif want_notes:
                        msg = f"Invalid email format ('{e1_full}' vs '{e2_full}') — ignored as conflict evidence"
                        email_notes.append(msg)
                        email_method = "Malformed Email Ignored"
                        email_outcome = "MISMATCH"

            positive_total += email_pos
            penalty_total += email_pen
            if email_pos > 0 and email_sim >= 0.70:
                matched_strong_fields += 1
            if _build_explanation:
                compared_fields.append({
                    "fieldName": email_field_name,
                    "fieldLabel": email_label,
                    "category": "Contact",
                    "masterValue": email1,
                    "duplicateValue": email2,
                    "matchingMethod": email_method,
                    "fieldWeight": eff_email_w,
                    "similarity": email_sim,
                    "positiveContribution": email_pos,
                    "negativePenalty": email_pen,
                    "netContribution": email_pos - email_pen,
                    "outcome": email_outcome,
                    "evidenceNotes": email_notes,
                })
        elif (email1 or email2) and _build_explanation:
            ignored_fields.append({
                "fieldName": email_field_name,
                "fieldLabel": email_label,
                "category": "Contact",
                "reason": "Email populated in only one record",
            })

        # 4. Website / Domain Matching (only when at least one record provides a Website/URL field)
        web_field_name = web_f1 or web_f2 or "Website"
        if web_f1:
            evaluated_api_fields.add(web_f1.lower())
        if web_f2:
            evaluated_api_fields.add(web_f2.lower())
        web_label = RapidIdentityMatcher._friendly_label(web_field_name, meta_map) if want_notes else web_field_name

        if (website1 or website2) and domain1 and domain2:
            dom_pos = 0
            dom_notes: List[str] = []
            eff_domain_w = max(domain_w, 65) if single_field_mode else domain_w
            dom_outcome = "MISMATCH"
            if domain1 == domain2:
                dom_pos = eff_domain_w
                if want_notes:
                    msg = f"Company domain match: {domain1}"
                    pos_reasons.append(msg)
                    dom_notes.append(msg)
                    if "Matching Domain" not in signals:
                        signals.append("Matching Domain")
                    _mark_responsible_field(web_label)
                    dom_outcome = "MATCH"
            elif want_notes:
                msg = f"Different company domains: '{domain1}' vs '{domain2}'"
                dom_notes.append(msg)
                if _build_explanation:
                    negative_evidence.append({
                        "fieldName": web_field_name,
                        "fieldLabel": web_label,
                        "reason": msg,
                        "penaltyPoints": 0,
                        "isHardConflict": False,
                    })
                dom_outcome = "MISMATCH"
            positive_total += dom_pos
            if dom_pos > 0:
                matched_strong_fields += 1
            if _build_explanation:
                compared_fields.append({
                    "fieldName": web_field_name,
                    "fieldLabel": web_label,
                    "category": "Company / Web Domain",
                    "masterValue": website1 or domain1,
                    "duplicateValue": website2 or domain2,
                    "matchingMethod": "Normalized Root Host Domain Exact Match",
                    "fieldWeight": eff_domain_w,
                    "similarity": 1.0 if dom_pos > 0 else 0.0,
                    "positiveContribution": dom_pos,
                    "negativePenalty": 0,
                    "netContribution": dom_pos,
                    "outcome": dom_outcome,
                    "evidenceNotes": dom_notes,
                })
        elif (website1 or website2) and _build_explanation:
            ignored_fields.append({
                "fieldName": web_field_name,
                "fieldLabel": web_label,
                "category": "Company / Web Domain",
                "reason": "Website / corporate domain populated in only one record",
            })

        # 4B. Address Normalization & Similarity (using selected-field-filtered records or pre-extracted features)
        if t1 is not None:
            addr1, addr_label1 = t1[CF_ADDR_STR], t1[CF_ADDR_LBL]
        else:
            addr1, addr_label1 = (
                ext1["address_profile"]
                if "address_profile" in ext1
                else AddressNormalizer.build_address_profile(work_r1)
            )
        if t2 is not None:
            addr2, addr_label2 = t2[CF_ADDR_STR], t2[CF_ADDR_LBL]
        else:
            addr2, addr_label2 = (
                ext2["address_profile"]
                if "address_profile" in ext2
                else AddressNormalizer.build_address_profile(work_r2)
            )
        addr_label = addr_label1 or addr_label2 or "Address"
        addr_component_keys = {
            "billingstreet", "billingcity", "billingstate", "billingpostalcode", "billingcountry",
            "mailingstreet", "mailingcity", "mailingstate", "mailingpostalcode", "mailingcountry",
            "shippingstreet", "shippingcity", "shippingstate", "shippingpostalcode", "shippingcountry",
            "otherstreet", "othercity", "otherstate", "otherpostalcode", "othercountry",
            "street", "city", "state", "postalcode", "country",
        }
        if addr1 and addr2:
            if t1 is not None or t2 is not None or "address_lower_keys" in ext1 or "address_lower_keys" in ext2:
                ak1 = t1[CF_ADDR_KEYS] if t1 is not None else (ext1.get("address_lower_keys") or frozenset())
                ak2 = t2[CF_ADDR_KEYS] if t2 is not None else (ext2.get("address_lower_keys") or frozenset())
                all_addr_present = ak1 | ak2
            else:
                all_addr_present = {k.lower() for k in work_r1.keys()} | {k.lower() for k in work_r2.keys()}
            for ak in addr_component_keys:
                if ak in all_addr_present:
                    evaluated_api_fields.add(ak)
            addr_sim = fuzz.token_sort_ratio(addr1, addr2) / 100.0
            addr_pos = 0
            addr_notes: List[str] = []
            addr_outcome = "MISMATCH"
            if addr_sim >= 0.85:
                addr_pos = eff_addr_w
                if want_notes:
                    msg = f"Normalized address similarity match ({round(addr_sim * 100)}%): '{addr1}'"
                    pos_reasons.append(msg)
                    addr_notes.append(msg)
                    signals.append("Address Similarity Match")
                    _mark_responsible_field(addr_label)
                    addr_outcome = "MATCH"
            elif addr_sim >= 0.70:
                addr_pos = round(eff_addr_w * 0.6)
                if want_notes:
                    msg = f"Partial address similarity ({round(addr_sim * 100)}%): '{addr1}' vs '{addr2}'"
                    pos_reasons.append(msg)
                    addr_notes.append(msg)
                    signals.append("Partial Address Match")
                    _mark_responsible_field(addr_label)
                    addr_outcome = "PARTIAL_MATCH"
            elif want_notes:
                msg = f"Different addresses ({round(addr_sim * 100)}% similarity): '{addr1}' vs '{addr2}'"
                addr_notes.append(msg)
                if _build_explanation:
                    negative_evidence.append({
                        "fieldName": "Address",
                        "fieldLabel": addr_label,
                        "reason": msg,
                        "penaltyPoints": 0,
                        "isHardConflict": False,
                    })
                addr_outcome = "MISMATCH"
            positive_total += addr_pos
            if addr_pos > 0 and round(addr_sim, 3) >= 0.70:
                matched_strong_fields += 1
            if _build_explanation:
                compared_fields.append({
                    "fieldName": "Address",
                    "fieldLabel": addr_label,
                    "category": "Address",
                    "masterValue": addr1,
                    "duplicateValue": addr2,
                    "matchingMethod": "Address Standardization & Token Similarity",
                    "fieldWeight": eff_addr_w,
                    "similarity": round(addr_sim, 3),
                    "positiveContribution": addr_pos,
                    "negativePenalty": 0,
                    "netContribution": addr_pos,
                    "outcome": addr_outcome,
                    "evidenceNotes": addr_notes,
                })
        elif (addr1 or addr2) and _build_explanation:
            ignored_fields.append({
                "fieldName": "Address",
                "fieldLabel": addr_label,
                "category": "Address",
                "reason": "Address populated in only one record",
            })

        # 5. Eligible Custom / Business Secondary Fields (text, numeric, date, picklist, lookup, boolean when selected or custom object)
        core_pre_custom = positive_total
        standard_handled = {"name", "company", "phone", "email", "website", "status"}
        if not selected_norm:
            standard_handled.add("title")
        if texts1 is None and sec_items1:
            texts1 = {
                k: v for k, v in sec_items1
                if k.lower() not in standard_handled and k.lower() not in evaluated_api_fields
            }
        if texts2 is None and sec_items2:
            texts2 = {
                k: v for k, v in sec_items2
                if k.lower() not in standard_handled and k.lower() not in evaluated_api_fields
            }
        common_fields = sorted(set(texts1.keys()) & set(texts2.keys())) if (texts1 and texts2) else []
        custom_matches = 0

        pending_custom_common = [
            f for f in common_fields
            if f.lower() not in standard_handled and f.lower() not in evaluated_api_fields
        ]
        selected_sec_count = len(selected_norm) if selected_norm else 0
        if selected_norm and selected_sec_count >= 2:
            eff_sec_w = max(10, round(100.0 / selected_sec_count))
        elif single_field_mode:
            eff_sec_w = max(sec_w, 65)
        elif not any((name1, comp1, phone1, email1, website1, addr1)) and pending_custom_common:
            eff_sec_w = max(sec_w, round(100.0 / min(6, len(pending_custom_common))))
        else:
            eff_sec_w = 10 if conflicting_identity else sec_w

        is_custom_only_default = not any((name1, comp1, phone1, email1, website1))

        for fname in common_fields:
            fl = fname.lower()
            if fl in standard_handled or fl in evaluated_api_fields:
                continue
            meta = lookup_field_meta(fname, meta_map)
            ftype = str(meta.get("type") or "").lower() if meta else ""
            flabel = RapidIdentityMatcher._friendly_label(fname, meta_map) if _build_explanation or want_notes else fname
            if not selected_norm and ftype in ("picklist", "multipicklist", "boolean", "reference") and not (is_custom_only_default and fl.endswith("__c")):
                if _build_explanation:
                    ignored_fields.append({
                        "fieldName": fname,
                        "fieldLabel": flabel,
                        "category": "Supporting Field",
                        "reason": f"{ftype.title()} field excluded unless selected",
                    })
                continue
            v1 = texts1[fname]
            v2 = texts2[fname]
            is_typed_exact = ftype in ("int", "double", "currency", "percent", "date", "boolean", "picklist", "multipicklist", "reference")
            if not selected_norm and not is_typed_exact and (len(v1) < 3 or len(v2) < 3):
                if _build_explanation:
                    ignored_fields.append({
                        "fieldName": fname,
                        "fieldLabel": flabel,
                        "category": "Supporting Field",
                        "reason": "Value shorter than 3 characters (excluded to prevent noisy false positives)",
                    })
                continue
            if not selected_norm and core_pre_custom >= 60:
                if _build_explanation:
                    ignored_fields.append({
                        "fieldName": fname,
                        "fieldLabel": flabel,
                        "category": "Supporting Field",
                        "reason": "Skipped supporting field check because primary score already reached 60+ threshold",
                    })
                continue
            if not selected_norm and not is_custom_only_default and custom_matches >= 2:
                if _build_explanation:
                    ignored_fields.append({
                        "fieldName": fname,
                        "fieldLabel": flabel,
                        "category": "Supporting Field",
                        "reason": f"Skipped after reaching maximum 2 supporting field contributions (+{eff_sec_w * 2} pts cap)",
                    })
                continue

            evaluated_api_fields.add(fl)
            if ftype in ("int", "double", "currency", "percent"):
                try:
                    n1, n2 = float(v1), float(v2)
                    sim = 1.0 if n1 == n2 else 0.0
                except Exception:
                    sim = 1.0 if v1.strip().lower() == v2.strip().lower() else 0.0
                method_desc = "Exact Numeric Comparison" if _build_explanation else ""
            elif ftype in ("date", "boolean", "picklist", "multipicklist", "reference"):
                sim = 1.0 if v1.strip().lower() == v2.strip().lower() else 0.0
                method_desc = f"Exact {ftype.title()} Comparison" if _build_explanation else ""
            else:
                norm_v1 = AddressNormalizer.normalize_text(v1)
                norm_v2 = AddressNormalizer.normalize_text(v2)
                sim = fuzz.token_sort_ratio(norm_v1 or v1.lower(), norm_v2 or v2.lower()) / 100.0
                method_desc = "Case/Whitespace/Punctuation Normalized Token Similarity (>= 90%)" if _build_explanation else ""

            if sim >= 0.90:
                custom_matches += 1
                positive_total += eff_sec_w
                if eff_sec_w > 0 and round(sim, 3) >= 0.70:
                    matched_strong_fields += 1
                if want_notes:
                    msg = f"Matching business field '{flabel}' ({round(sim * 100)}%): '{v1}'"
                    pos_reasons.append(msg)
                    if f"Field Match: {fname}" not in signals:
                        signals.append(f"Field Match: {fname}")
                    _mark_responsible_field(flabel)
                if _build_explanation:
                    compared_fields.append({
                        "fieldName": fname,
                        "fieldLabel": flabel,
                        "category": "Supporting Business Field",
                        "masterValue": v1,
                        "duplicateValue": v2,
                        "matchingMethod": method_desc,
                        "fieldWeight": eff_sec_w,
                        "similarity": round(sim, 3),
                        "positiveContribution": eff_sec_w,
                        "negativePenalty": 0,
                        "netContribution": eff_sec_w,
                        "outcome": "MATCH",
                        "evidenceNotes": [msg],
                    })
            elif _build_explanation:
                compared_fields.append({
                    "fieldName": fname,
                    "fieldLabel": flabel,
                    "category": "Supporting Business Field",
                    "masterValue": v1,
                    "duplicateValue": v2,
                    "matchingMethod": method_desc,
                    "fieldWeight": eff_sec_w,
                    "similarity": round(sim, 3),
                    "positiveContribution": 0,
                    "negativePenalty": 0,
                    "netContribution": 0,
                    "outcome": "MISMATCH",
                    "evidenceNotes": [f"Values differ ('{v1}' vs '{v2}')"],
                })

        # Track remaining fields present on records/Describe cleanly under Ignored Fields (skip when called from fast evaluate())
        excluded_system_count = 0
        if _build_explanation:
            seen_ignored = {item["fieldName"].lower() for item in ignored_fields}
            all_keys = sorted(set(r1.keys()) | set(r2.keys()))
            selected_lower_set: Optional[Set[str]] = {s.lower() for s in selected_norm} if selected_norm else None
            for k in all_keys:
                kl = k.lower()
                if kl in evaluated_api_fields or kl in seen_ignored:
                    continue
                meta = lookup_field_meta(k, meta_map)
                flabel = RapidIdentityMatcher._friendly_label(k, meta_map)
                if is_system_or_technical_field(k, meta) and not (kl == "name" and ("firstname" in meta_map or "lastname" in meta_map or "FirstName" in r1 or "FirstName" in r2)):
                    excluded_system_count += 1
                    ignored_fields.append({
                        "fieldName": k,
                        "fieldLabel": flabel,
                        "category": "Excluded Schema Field",
                        "reason": "System / audit / read-only field — never used as a matching signal",
                    })
                    seen_ignored.add(kl)
                    continue
                if selected_lower_set is not None and kl not in selected_lower_set:
                    ignored_fields.append({
                        "fieldName": k,
                        "fieldLabel": flabel,
                        "category": "Unselected Field",
                        "reason": "Not in user-selected duplicate detection fields",
                    })
                    seen_ignored.add(kl)
                    continue
                if not is_matching_eligible_field(k, meta) and not (kl == "name" and ("firstname" in meta_map or "lastname" in meta_map)):
                    ftype = str(meta.get("type") or "").lower() if meta else "technical"
                    reason = "Formula / calculated or auto-number field — excluded from matching" if (meta and (meta.get("calculated") or meta.get("autoNumber"))) else f"Non-text field type ({ftype}) — excluded from similarity scoring"
                    ignored_fields.append({
                        "fieldName": k,
                        "fieldLabel": flabel,
                        "category": "Non-Matching Field Type",
                        "reason": reason,
                    })
                    seen_ignored.add(kl)
                    continue
                # Otherwise eligible business field that was blank on one or both records
                v1_raw = str(work_r1.get(k) or "").strip()
                v2_raw = str(work_r2.get(k) or "").strip()
                if not v1_raw and not v2_raw:
                    ignored_fields.append({
                        "fieldName": k,
                        "fieldLabel": flabel,
                        "category": "Unpopulated",
                        "reason": "Empty in both records",
                    })
                elif not v1_raw or not v2_raw:
                    ignored_fields.append({
                        "fieldName": k,
                        "fieldLabel": flabel,
                        "category": "Unpopulated",
                        "reason": "Missing in one record",
                    })
                seen_ignored.add(kl)

        # ---- Findings D-1 / D-2: identity-based hard conflicts ---------------------------------
        # These are checked explicitly (rather than inferred from fuzzy name similarity) because a
        # shared phone/address is exactly the case that would otherwise carry a wrong-person pair
        # over the "confirmed" line.
        hard_conflict_reasons: List[str] = []
        person_conflict, person_fields = person_name_conflict(
            work_r1, work_r2, s_object_type=None, describe_meta=describe_meta
        )
        if person_conflict:
            conflicting_identity = True
            hard_conflict_reasons.append(
                f"Different first names on the same household/surname ('{work_r1.get('FirstName')}' vs "
                f"'{work_r2.get('FirstName')}') — never auto-merged"
            )
            _mark_conflict_field("FirstName")
            if want_notes:
                neg_reasons.append(hard_conflict_reasons[-1])
                if _build_explanation:
                    negative_evidence.append({
                        "fieldName": "FirstName",
                        "fieldLabel": "First Name",
                        "reason": hard_conflict_reasons[-1],
                        "penaltyPoints": 0,
                        "isHardConflict": True,
                    })

        ident_conflict, ident_fields = identifier_conflicts(work_r1, work_r2, describe_meta=describe_meta)
        if ident_conflict:
            conflicting_identity = True
            hard_conflict_reasons.append(
                f"Conflicting unique business identifier(s): {', '.join(ident_fields)} — distinct records by definition"
            )
            for _f in ident_fields:
                _mark_conflict_field(_f)
            if want_notes:
                neg_reasons.append(hard_conflict_reasons[-1])
                if _build_explanation:
                    negative_evidence.append({
                        "fieldName": ident_fields[0] if ident_fields else "Identifier",
                        "fieldLabel": ", ".join(ident_fields),
                        "reason": hard_conflict_reasons[-1],
                        "penaltyPoints": 0,
                        "isHardConflict": True,
                    })

        # A shared email/website DOMAIN alone is weak corporate evidence, never a person/company
        # identity proof: it may raise confidence but can never reach "confirmed" on its own.
        domain_only_evidence = bool(
            (domain1 and domain1 == domain2)
            and not exact_email_matched
            and not (phone1 and phone2 and digits1 and digits2 and digits1[-10:] == digits2[-10:])
            and (name_sim < 0.85)
            and not (addr1 and addr2 and fuzz.token_sort_ratio(addr1, addr2) / 100.0 >= 0.85)
        )
        if domain_only_evidence:
            hard_conflict_reasons.append(
                "Shared email/website domain alone is not identity proof (no strong name, phone or address agreement)"
            )

        raw_score = positive_total - penalty_total
        if _build_explanation:
            matched_strong_fields = sum(
                1 for cf in compared_fields
                if (cf.get("positiveContribution") or 0) > 0 and (cf.get("similarity") or 0) >= 0.70
            )
        score_cap = 100
        cap_reason = None
        if person_conflict or ident_conflict:
            # Hard conflict: must never auto-merge, regardless of how many other fields agree.
            score_cap = 49
            if _build_explanation:
                cap_reason = (
                    f"Capped at 49/100 by a hard identity conflict ({', '.join(hard_conflict_reasons)})"
                )
        elif conflicting_identity:
            score_cap = 69
            if _build_explanation:
                cap_reason = f"Capped at 69/100 due to conflicting identity fields ({', '.join(conflicting_fields_list)})"
        elif domain_only_evidence:
            score_cap = 79
            if _build_explanation:
                cap_reason = "Capped below 80/100: a shared email/website domain alone never confirms a duplicate"
        elif single_field_mode:
            score_cap = 79
            if _build_explanation:
                cap_reason = "Capped below 80/100 in single-field match mode"
        elif matched_strong_fields < 2 and not conflicting_suffix and not conflicting_geo:
            score_cap = 79
            if _build_explanation:
                cap_reason = "Fewer than 2 strongly matching fields cannot produce 100/100"

        final_score = max(0, min(score_cap, raw_score))

        if person_conflict or ident_conflict:
            # Never CONFIRMED, and not even a review candidate when the fields contradict each other.
            classification = MatchClassification.NOT_DUPLICATE
        elif conflicting_identity or conflicting_suffix or conflicting_geo:
            if final_score >= 45:
                classification = MatchClassification.REVIEW_REQUIRED
            else:
                classification = MatchClassification.NOT_DUPLICATE
        elif final_score >= 85:
            classification = MatchClassification.CONFIRMED_DUPLICATE
        elif final_score >= 65:
            classification = MatchClassification.POSSIBLE_DUPLICATE
        elif final_score >= 45:
            classification = MatchClassification.REVIEW_REQUIRED
        else:
            classification = MatchClassification.NOT_DUPLICATE

        result = MatchResult(
            classification=classification,
            confidence_score=final_score,
            name_similarity=name_sim,
            positive_reasons=pos_reasons,
            negative_reasons=neg_reasons,
            matching_signals=signals,
            conflicting_fields=conflicting_fields_list,
            responsible_fields=responsible_fields_list,
            hard_conflict_reasons=hard_conflict_reasons,
        )

        if not _build_explanation:
            return result, {}

        formula_str = f"{positive_total} (positive) - {penalty_total} (penalties) = {raw_score}"
        if cap_reason and raw_score > score_cap:
            formula_str += f" -> {final_score} / 100 ({cap_reason})"
        elif raw_score != final_score:
            formula_str += f" -> clamped to {final_score} / 100"
        else:
            formula_str += f" -> {final_score} / 100"

        explanation = {
            "scoringModel": "Rule-Based Match Score (0-100 pts, uncalibrated)",
            "isCalibratedProbability": False,
            "appliedWeights": cfg,
            "selectedFieldsUsed": selected_norm or [],
            "responsibleFields": responsible_fields_list,
            "conflictingFields": conflicting_fields_list,
            "hardConflictReasons": hard_conflict_reasons,
            "placeholderSignalsIgnored": placeholder_notes,
            "matchLabel": _match_label_for(classification),
            "comparedFields": compared_fields,
            "negativeEvidence": negative_evidence,
            "ignoredFields": ignored_fields,
            "excludedSystemFieldsCount": excluded_system_count,
            "scoreCalculation": {
                "positiveTotal": positive_total,
                "penaltyTotal": penalty_total,
                "rawScore": raw_score,
                "clamped": raw_score != final_score,
                "capApplied": score_cap if raw_score > score_cap else None,
                "capReason": cap_reason if raw_score > score_cap else None,
                "finalScore": final_score,
                "classification": classification,
                "formula": formula_str,
            },
        }
        return result, explanation
