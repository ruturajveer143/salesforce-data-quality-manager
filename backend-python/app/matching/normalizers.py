from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Dict, Optional, Tuple
import phonenumbers


LEGAL_SUFFIX_PATTERN = re.compile(
    r"\b(corp\.?|corporation|inc\.?|incorporated|llc|ltd\.?|limited|gmbh|pvt\.?\s*ltd\.?|s\.?a\.?|co\.?|company)\b",
    re.IGNORECASE
)

LEADING_ARTICLE_PATTERN = re.compile(r"^the\s+", re.IGNORECASE)

PHONE_EXTENSION_PATTERN = re.compile(r"\s*(?:ext|x|extension)\.?\s*\d+$", re.IGNORECASE)

# --- Safe phone parsing (Wave 1 / Q-1) -------------------------------------
# Raw values containing any of these markers are never auto-rewritten: a single
# Salesforce phone field must not be collapsed into one lossy number.
PHONE_MULTI_NUMBER_RE = re.compile(
    r"[/;,]|(?:\band\b)|(?:\bor\b)|\+.*\+|\(.*\)\s*\(|#\d", re.IGNORECASE
)
# Explicit extension markers (ext, x, extension) with a trailing number.
PHONE_EXTENSION_MARKER_RE = re.compile(
    r"(?:\bext(?:ension)?\b\.?|\bx\b\.?)\s*\d+", re.IGNORECASE
)
# Leading international dialling prefix or a self-describing country code.
PHONE_EXPLICIT_CC_RE = re.compile(r"^\s*\+")
PHONE_IDD_00_RE = re.compile(r"^\s*00\s*(\d[\d\s\-().]{6,})$")
PHONE_ALPHA_RE = re.compile(r"[A-Za-z]")
PHONE_US_NANP_LENGTHS = (10, 11)
# Country names / ISO codes accepted in a record's own country field.
PHONE_COUNTRY_TOKENS: Dict[str, str] = {
    "US": "US", "USA": "US", "UNITED STATES": "US", "UNITED STATES OF AMERICA": "US",
    "AMERICA": "US", "U.S.": "US", "U.S.A.": "US",
    "CA": "CA", "CANADA": "CA",
    "GB": "GB", "UK": "GB", "UNITED KINGDOM": "GB", "GREAT BRITAIN": "GB",
    "ENGLAND": "GB", "SCOTLAND": "GB", "WALES": "GB", "NORTHERN IRELAND": "GB",
    "IN": "IN", "INDIA": "IN",
    "AU": "AU", "AUSTRALIA": "AU",
    "DE": "DE", "GERMANY": "DE", "DEUTSCHLAND": "DE",
    "FR": "FR", "FRANCE": "FR",
    "SG": "SG", "SINGAPORE": "SG",
    "AE": "AE", "UNITED ARAB EMIRATES": "AE", "UAE": "AE",
    "IE": "IE", "IRELAND": "IE",
    "NZ": "NZ", "NEW ZEALAND": "NZ",
    "ZA": "ZA", "SOUTH AFRICA": "ZA",
    "NL": "NL", "NETHERLANDS": "NL",
    "ES": "ES", "SPAIN": "ES",
    "IT": "IT", "ITALY": "IT",
    "BR": "BR", "BRAZIL": "BR",
    "JP": "JP", "JAPAN": "JP",
    "PH": "PH", "PHILIPPINES": "PH",
}

PHONE_COUNTRY_FIELDS = (
    "BillingCountry", "MailingCountry", "ShippingCountry", "OtherCountry", "Country",
)


def resolve_country_region(country_value: Optional[str]) -> Optional[str]:
    """Maps a free-text country field value (e.g. 'India', 'GB') to an ISO-3166 region code."""
    if not country_value:
        return None
    cleaned = re.sub(r"\s+", " ", str(country_value).strip()).upper().rstrip(".")
    if not cleaned:
        return None
    if cleaned in PHONE_COUNTRY_TOKENS:
        return PHONE_COUNTRY_TOKENS[cleaned]
    # Be tolerant of values such as "GB - United Kingdom" or "India (IN)".
    for token, region in PHONE_COUNTRY_TOKENS.items():
        if len(token) > 2 and token in cleaned:
            return region
    head = re.split(r"[\s,/(\-]+", cleaned, maxsplit=1)[0]
    return PHONE_COUNTRY_TOKENS.get(head)


def _record_country_region(record: Optional[dict]) -> Optional[str]:
    """Returns the ISO region implied by the record's own country field, if any."""
    if not isinstance(record, dict):
        return None
    for field_name in PHONE_COUNTRY_FIELDS:
        val = record.get(field_name)
        region = resolve_country_region(val)
        if region:
            return region
    return None


PHONE_STATUS_E164 = "E164"
PHONE_STATUS_REVIEW = "REVIEW_ONLY"
PHONE_STATUS_AMBIGUOUS = "AMBIGUOUS_REGION"
PHONE_STATUS_INVALID = "INVALID"


def detect_phone_hazards(raw: Optional[str]) -> Tuple[str, ...]:
    """
    Returns the tuple of reasons a raw phone value must not be auto-rewritten
    (multiple numbers, embedded extension, etc.). Empty tuple means structurally safe.
    """
    if not raw:
        return ()
    text = str(raw).strip()
    hazards = []
    if PHONE_MULTI_NUMBER_RE.search(text):
        hazards.append("MULTIPLE_NUMBERS")
    if PHONE_EXTENSION_MARKER_RE.search(text):
        hazards.append("EXTENSION")
    return tuple(hazards)


@dataclass(frozen=True)
class PhoneAnalysis:
    """
    Honest, non-destructive phone analysis result.

    ``status`` is one of E164 / REVIEW_ONLY / AMBIGUOUS_REGION / INVALID.
    ``suggested`` is only populated for E164 (safe to auto-apply); review-only and
    ambiguous results carry no auto-cleanup candidate.
    """

    raw: str
    status: str
    suggested: Optional[str]
    region_used: Optional[str]
    region_source: str
    hazards: Tuple[str, ...]
    detail: str

    @property
    def is_auto_cleanable(self) -> bool:
        return self.status == PHONE_STATUS_E164 and bool(self.suggested) and self.suggested != self.raw

    @property
    def is_review_only(self) -> bool:
        return self.status != PHONE_STATUS_E164

GEOGRAPHIC_QUALIFIER_PATTERN = re.compile(
    r"(?:,\s*|\s+-\s+|\s*\()\s*(uk|united kingdom|singapore|usa?|united states|london|apac|emea|germany|india|california|new york|dallas|chicago)\s*\)?",
    re.IGNORECASE
)

TEST_KEYWORD_PATTERN = re.compile(
    r"\b(test|sample|demo|dummy|temp|staging|sandbox)\b|\btest\s*\d+\b",
    re.IGNORECASE
)

_NON_WORD_SPACE_RE = re.compile(r"[^\w\s]")
_MULTI_SPACE_RE = re.compile(r"\s+")
_ZIP54_RE = re.compile(r"^\d{5}-\d{4}$")
_NON_DIGIT_RE = re.compile(r"\D")

FREE_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com",
    "yahoo.com", "ymail.com", "rocketmail.com", "yahoo.co.uk", "yahoo.co.in",
    "hotmail.com", "outlook.com", "live.com", "msn.com", "windowslive.com",
    "icloud.com", "me.com", "mac.com",
    "aol.com", "aim.com",
    "mail.com", "email.com", "gmx.com", "gmx.net",
    "protonmail.com", "proton.me", "pm.me", "tutanota.com",
    "zoho.com", "zohomail.com", "yandex.com", "yandex.ru",
    "rediffmail.com", "fastmail.com", "hey.com",
    "mailinator.com", "guerrillamail.com", "tempmail.com",
}


class EmailNormalizer:
    @staticmethod
    def parse(email_str: Optional[str]) -> Tuple[str, str, str]:
        """Returns (normalized_full, local_part, domain)."""
        if not email_str:
            return "", "", ""
        cleaned = str(email_str).strip().lower()
        if "@" not in cleaned:
            return cleaned, cleaned, ""
        local, dom = cleaned.split("@", 1)
        return cleaned, local.strip(), dom.strip()

    @staticmethod
    def is_public_domain(domain: str) -> bool:
        d = (domain or "").strip().lower()
        return bool(d and d in FREE_EMAIL_DOMAINS)

    @staticmethod
    def strip_local_separators(local_part: str) -> str:
        base = local_part.split("+", 1)[0]
        return re.sub(r"[._\-]", "", base)

    @staticmethod
    def is_initial_lastname_match(local1: str, local2: str) -> bool:
        """
        True for common corporate alias patterns like 'dmiller' vs 'dave.miller'
        or 'j.smith' vs 'john.smith' (without allowing single generic char accidents).
        """
        if not local1 or not local2 or local1 == local2:
            return False
        parts1 = [p for p in re.split(r"[._\-]+", local1.split("+", 1)[0]) if p]
        parts2 = [p for p in re.split(r"[._\-]+", local2.split("+", 1)[0]) if p]

        def _check(compact_cand: str, multi_parts: list) -> bool:
            if len(multi_parts) < 2 or len(compact_cand) < 4:
                return False
            first, last = multi_parts[0], multi_parts[-1]
            if len(last) < 3:
                return False
            # e.g. 'dmiller' == 'd' + 'miller', or 'davem' == 'dave' + 'm'
            if compact_cand == f"{first[0]}{last}":
                return True
            if len(first) >= 3 and compact_cand == f"{first}{last[0]}":
                return True
            return False

        if len(parts1) == 1 and len(parts2) >= 2:
            return _check(parts1[0], parts2)
        if len(parts2) == 1 and len(parts1) >= 2:
            return _check(parts2[0], parts1)
        if len(parts1) >= 2 and len(parts2) >= 2 and parts1[-1] == parts2[-1] and len(parts1[-1]) >= 3:
            if parts1[0] and parts2[0] and parts1[0][0] == parts2[0][0]:
                if len(parts1[0]) == 1 or len(parts2[0]) == 1:
                    return True
        return False


class PhoneNormalizer:
    @staticmethod
    def clean_digits(phone_str: Optional[str]) -> str:
        if not phone_str:
            return ""
        # Strip extensions first
        cleaned = PHONE_EXTENSION_PATTERN.sub("", phone_str.strip())
        return _NON_DIGIT_RE.sub("", cleaned)

    @staticmethod
    @lru_cache(maxsize=16384)
    def _normalize_e164_cached(cleaned: str, region: str) -> Tuple[Optional[str], bool]:
        try:
            parsed = phonenumbers.parse(cleaned, region)
            if phonenumbers.is_valid_number(parsed):
                formatted = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
                return formatted, True
            if phonenumbers.is_possible_number(parsed):
                formatted = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
                return formatted, False
        except Exception:
            pass
        return None, False

    @staticmethod
    def normalize_e164(
        phone_str: Optional[str],
        default_region: str = "US",
        require_explicit_country: bool = False,
    ) -> Tuple[Optional[str], bool]:
        """
        Parses and formats phone number as E.164.
        Returns (e164_string, is_valid).

        ``require_explicit_country`` (used by Data Quality cleanup rules) refuses to
        apply a bare dialling-plan default to a value that carries no international
        prefix, so a local 10-digit number is never silently rewritten as +1/+44/+91.
        """
        if not phone_str or not phone_str.strip():
            return None, False

        cleaned = PHONE_EXTENSION_PATTERN.sub("", phone_str.strip())
        if require_explicit_country and not PHONE_EXPLICIT_CC_RE.match(cleaned):
            return None, False
        region = (default_region or "US").upper()
        return PhoneNormalizer._normalize_e164_cached(cleaned, region)

    @staticmethod
    def analyze(
        phone_str: Optional[str],
        default_region: str = "US",
        country_region: Optional[str] = None,
        allow_default_region: bool = False,
        enforce_explicit_country_code: bool = False,
    ) -> "PhoneAnalysis":
        """
        Non-destructive phone analysis used by Data Quality + cleanup (Finding Q-1).

        Safety rules:
        * Multiple numbers in one field, or an embedded extension -> REVIEW_ONLY (never rewritten).
        * Explicit international prefix (+ / 00) -> authoritative, formatted to E.164.
        * Bare local number + the record's OWN country field -> that country decides the region.
        * Bare local number with no country context -> AMBIGUOUS_REGION (advisory only), unless the
          caller explicitly opted into the scan's configured default region.
        * ``enforce_explicit_country_code`` (the UI "Enforce Explicit '+'" toggle) rejects any
          value without an international prefix instead of guessing a dialling plan.
        """
        raw = str(phone_str or "").strip()
        if not raw:
            return PhoneAnalysis(raw, PHONE_STATUS_INVALID, None, None, "NONE", (), "Empty phone value")

        safe_region = (default_region or "US").upper()
        safe_country = (country_region or "").upper() or None
        key_allow = bool(allow_default_region)
        key_enforce = bool(enforce_explicit_country_code)
        return PhoneNormalizer._analysis_cached(raw, safe_region, safe_country, key_allow, key_enforce)

    @staticmethod
    @lru_cache(maxsize=32768)
    def _analysis_cached(
        raw: str,
        default_region: str,
        country_region: Optional[str],
        allow_default_region: bool,
        enforce_explicit_country_code: bool,
    ) -> "PhoneAnalysis":
        return PhoneNormalizer._analyze(
            raw,
            default_region,
            country_region,
            allow_default_region=allow_default_region,
            enforce_explicit_country_code=enforce_explicit_country_code,
        )

    @staticmethod
    def _analyze(
        raw: str,
        default_region: str,
        country_region: Optional[str],
        allow_default_region: bool = False,
        enforce_explicit_country_code: bool = False,
    ) -> "PhoneAnalysis":
        hazards = detect_phone_hazards(raw)
        if hazards:
            return PhoneAnalysis(
                raw,
                PHONE_STATUS_REVIEW,
                None,
                None,
                "NONE",
                hazards,
                "Value contains multiple numbers or an extension and must be reviewed manually",
            )

        if PHONE_ALPHA_RE.search(raw):
            # Vanity numbers ("1-800-FLOWERS") cannot be verified automatically: never rewrite,
            # always surface for human review (region-independent).
            return PhoneAnalysis(
                raw, PHONE_STATUS_REVIEW, None, None, "NONE", hazards,
                "Value contains letters and cannot be normalized automatically",
            )

        has_explicit_cc = bool(PHONE_EXPLICIT_CC_RE.match(raw))
        region_used: Optional[str]
        region_source: str
        if has_explicit_cc:
            region_used = None
            region_source = "VALUE"
        elif country_region:
            region_used = country_region
            region_source = "RECORD_COUNTRY"
        elif allow_default_region and not enforce_explicit_country_code:
            region_used = default_region
            region_source = "SCAN_DEFAULT_REGION"
        else:
            region_used = None
            region_source = "NONE"

        text = raw
        if not has_explicit_cc:
            idd_match = PHONE_IDD_00_RE.match(raw)
            if idd_match:
                # "00 44 20 7946 0958" is an international dialling prefix, not a local number.
                text = "+" + idd_match.group(1)
                has_explicit_cc = True
                region_used = None
                region_source = "VALUE"

        if region_used is None and not has_explicit_cc:
            digits_only = _NON_DIGIT_RE.sub("", raw)
            if len(digits_only) < 7:
                return PhoneAnalysis(
                    raw, PHONE_STATUS_INVALID, None, None, region_source, hazards,
                    "Value is too short to be a phone number",
                )
            reason = (
                "Explicit international country code is enforced; value has no international prefix"
                if enforce_explicit_country_code
                else "Local number with no country field or configured default; region cannot be inferred safely"
            )
            return PhoneAnalysis(raw, PHONE_STATUS_AMBIGUOUS, None, None, region_source, hazards, reason)

        e164, is_valid = PhoneNormalizer._normalize_e164_cached(text, region_used or "US")
        if not e164:
            # Vanity numbers ("1-800-FLOWERS") and other alpha values cannot be verified
            # automatically: surface them for human review instead of discarding the signal.
            alpha = bool(PHONE_ALPHA_RE.search(text))
            return PhoneAnalysis(
                raw,
                PHONE_STATUS_REVIEW if alpha else PHONE_STATUS_INVALID,
                None,
                region_used,
                region_source,
                hazards,
                "Value contains letters and cannot be normalized automatically" if alpha
                else "Value is not a parseable phone number",
            )

        # Guard: never let phonenumbers reinterpret a bare national number as a different
        # country than the one that supplied the region (e.g. a 10-digit local value parsed
        # under a foreign scan default would silently become a foreign number).
        if not has_explicit_cc and region_used:
            try:
                parsed = phonenumbers.parse(text, region_used)
                actual_region = phonenumbers.region_code_for_number(parsed)
                national = str(parsed.national_number)
            except Exception:
                return PhoneAnalysis(
                    raw, PHONE_STATUS_INVALID, None, region_used, region_source, hazards,
                    "Value is not a parseable phone number",
                )
            if actual_region and actual_region != region_used:
                return PhoneAnalysis(
                    raw, PHONE_STATUS_AMBIGUOUS, None, region_used, region_source, hazards,
                    f"Number parses as {actual_region}, not the configured {region_used} region",
                )
            digits = _NON_DIGIT_RE.sub("", raw)
            if len(digits) <= 8 and len(national) > len(digits):
                # Short local fragments (e.g. "555-0100") are not authoritative numbers.
                return PhoneAnalysis(
                    raw, PHONE_STATUS_REVIEW, None, region_used, region_source, hazards,
                    "Incomplete local number; a full dialling code is required before cleanup",
                )

        if not is_valid:
            return PhoneAnalysis(
                raw, PHONE_STATUS_REVIEW, None, region_used, region_source, hazards,
                f"Number is not valid for region {region_used or 'the explicit country code'}",
            )

        return PhoneAnalysis(
            raw, PHONE_STATUS_E164, e164, region_used, region_source, hazards, "Valid E.164 number",
        )


class NameStemmer:
    @staticmethod
    def extract_legal_suffix(name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        match = LEGAL_SUFFIX_PATTERN.search(name)
        return match.group(0) if match else None

    @staticmethod
    def normalize_suffix(suffix: Optional[str]) -> str:
        if not suffix:
            return ""
        s = suffix.lower().replace(".", "").strip()
        if s in ("corp", "corporation"):
            return "corp"
        if s in ("inc", "incorporated"):
            return "inc"
        if s in ("ltd", "limited"):
            return "ltd"
        if s in ("co", "company"):
            return "co"
        return s

    @staticmethod
    def extract_geographic_token(name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        match = GEOGRAPHIC_QUALIFIER_PATTERN.search(name)
        if match:
            return match.group(1).lower()
        return None

    @staticmethod
    @lru_cache(maxsize=16384)
    def _strip_legal_and_geo_cached(raw: str) -> str:
        cleaned = LEADING_ARTICLE_PATTERN.sub("", raw)
        cleaned = GEOGRAPHIC_QUALIFIER_PATTERN.sub("", cleaned)
        cleaned = LEGAL_SUFFIX_PATTERN.sub("", cleaned)
        cleaned = _NON_WORD_SPACE_RE.sub(" ", cleaned)
        return _MULTI_SPACE_RE.sub(" ", cleaned).strip().lower()

    @staticmethod
    def strip_legal_and_geo(name: Optional[str]) -> str:
        if not name:
            return ""
        s = name.strip()
        if not s:
            return ""
        return NameStemmer._strip_legal_and_geo_cached(s)

    @staticmethod
    def is_test_artifact(name: Optional[str]) -> bool:
        if not name or len(name.strip()) <= 2:
            return True
        return bool(TEST_KEYWORD_PATTERN.search(name))


class AddressNormalizer:
    STREET_ABBREVS = {
        "street": "st",
        "avenue": "ave",
        "boulevard": "blvd",
        "drive": "dr",
        "road": "rd",
        "lane": "ln",
        "court": "ct",
        "place": "pl",
        "parkway": "pkwy",
        "square": "sq",
        "suite": "ste",
        "apartment": "apt",
        "floor": "fl",
        "north": "n",
        "south": "s",
        "east": "e",
        "west": "w",
    }

    @staticmethod
    def normalize_text(value: Optional[str]) -> str:
        if not value:
            return ""
        cleaned = _NON_WORD_SPACE_RE.sub(" ", str(value).lower())
        tokens = []
        for tok in cleaned.split():
            tokens.append(AddressNormalizer.STREET_ABBREVS.get(tok, tok))
        return " ".join(tokens).strip()

    @staticmethod
    def normalize_postal(value: Optional[str]) -> str:
        if not value:
            return ""
        s = _MULTI_SPACE_RE.sub("", str(value).strip().lower())
        if _ZIP54_RE.match(s):
            return s[:5]
        return s

    @staticmethod
    def build_address_profile(record: dict) -> Tuple[str, str]:
        """Extracts normalized address string and source label from Billing/Mailing/Shipping/Street fields."""
        if not isinstance(record, dict):
            return "", ""
        lower_map = {str(k).lower(): k for k in record.keys()}
        for prefix, label in (
            ("billing", "Billing Address"),
            ("mailing", "Mailing Address"),
            ("", "Address"),
            ("shipping", "Shipping Address"),
            ("other", "Other Address"),
        ):
            parts = []
            for suffix, is_zip in (("street", False), ("city", False), ("state", False), ("postalcode", True), ("country", False)):
                k = lower_map.get(f"{prefix}{suffix}")
                if not k:
                    continue
                raw = str(record.get(k) or "").strip()
                if not raw:
                    continue
                parts.append(AddressNormalizer.normalize_postal(raw) if is_zip else AddressNormalizer.normalize_text(raw))
            if parts:
                return " ".join(p for p in parts if p).strip(), label
        return "", ""
