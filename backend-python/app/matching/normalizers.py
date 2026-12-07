from functools import lru_cache
import re
from typing import Optional, Tuple
import phonenumbers


LEGAL_SUFFIX_PATTERN = re.compile(
    r"\b(corp\.?|corporation|inc\.?|incorporated|llc|ltd\.?|limited|gmbh|pvt\.?\s*ltd\.?|s\.?a\.?|co\.?|company)\b",
    re.IGNORECASE
)

LEADING_ARTICLE_PATTERN = re.compile(r"^the\s+", re.IGNORECASE)

PHONE_EXTENSION_PATTERN = re.compile(r"\s*(?:ext|x|extension)\.?\s*\d+$", re.IGNORECASE)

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
    def normalize_e164(phone_str: Optional[str], default_region: str = "US") -> Tuple[Optional[str], bool]:
        """
        Parses and formats phone number as E.164.
        Returns (e164_string, is_valid).
        """
        if not phone_str or not phone_str.strip():
            return None, False

        cleaned = PHONE_EXTENSION_PATTERN.sub("", phone_str.strip())
        region = (default_region or "US").upper()
        return PhoneNormalizer._normalize_e164_cached(cleaned, region)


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
