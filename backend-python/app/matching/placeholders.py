"""
Placeholder ("junk") value detection and hard-conflict rules for duplicate matching.

Findings D-1 / D-2. Salesforce orgs are routinely full of placeholder data that must never
create a duplicate group or reach the "confirmed" threshold:

  * dummy phones       0000000000 / 1111111111 / 1234567890 / 9999999999 / 555-0100..555-0199
  * dummy emails       test@… / noreply@… / noemail@… / na@… / …@example.com
  * generic websites   facebook.com / linkedin.com / instagram.com / na.com / none.com

It also implements the two hard-conflict rules:

  * person/household conflicts  John Smith vs Mary Smith at the same phone must never auto-merge
  * identifier conflicts        INV-0001 vs INV-0002 on an autoNumber/unique/externalId field

Everything in this module is pure and offline: no Salesforce calls, no I/O.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Placeholder phones
# ---------------------------------------------------------------------------

#: Digit strings that are structurally valid-length but carry no information.
PLACEHOLDER_PHONE_DIGITS = frozenset({
    "0000000000", "00000000000", "000000000000",
    "1111111111", "11111111111",
    "2222222222", "3333333333", "4444444444", "5555555555",
    "6666666666", "7777777777", "8888888888", "9999999999",
    "1234567890", "123456789", "0123456789", "0987654321",
    "1231231234", "1112223333", "5550100", "5550101",
})

#: The 555-0100 .. 555-0199 reserved "fiction" range used by Salesforce/QA data.
_PHONE_FICTION_RES = (
    re.compile(r"^(?:1)?555010\d$"),
    re.compile(r"^(?:1)?555019\d$"),
)

_NON_DIGIT_RE = re.compile(r"[^0-9]")


def phone_digits(value: Any) -> str:
    """Digits-only view used by every placeholder comparison (never used to *build* a value)."""
    if value is None:
        return ""
    return _NON_DIGIT_RE.sub("", str(value))


def is_placeholder_phone(value: Any) -> bool:
    """
    True for phones that are syntactically dialable but carry no matching information.
    A bare ``0000000000``, ``9999999999``, ``1234567890`` or ``555-0100`` style value is
    never evidence that two records describe the same customer.
    """
    digits = phone_digits(value)
    if not digits:
        return False
    if digits in PLACEHOLDER_PHONE_DIGITS:
        return True
    # Collapse repeats: 000000000000 / 111111111111111 already covered, but also catch
    # e.g. "0000 000 0000" with separators stripped to a long run of one digit.
    if len(digits) >= 7 and len(set(digits)) == 1:
        return True
    tail10 = digits[-10:]
    if tail10 in PLACEHOLDER_PHONE_DIGITS:
        return True
    return any(rx.match(tail10) for rx in _PHONE_FICTION_RES)


# ---------------------------------------------------------------------------
# Placeholder emails / domains
# ---------------------------------------------------------------------------

PLACEHOLDER_EMAIL_LOCAL_PARTS = frozenset({
    "test", "tests", "testing", "testuser", "tester",
    "noreply", "no-reply", "donotreply", "do-not-reply", "no_reply",
    "noemail", "no-email", "none", "na", "n/a", "null", "nil", "unknown",
    "notapplicable", "notavailable", "email", "someone", "user", "admin",
    "info", "dummy", "fake", "x", "xx",
})

PLACEHOLDER_EMAIL_DOMAINS = frozenset({
    "example.com", "example.org", "example.net", "example.edu",
    "test.com", "test.org", "test.net",
    "email.com", "domain.com", "yourdomain.com", "company.com",
    "localhost", "invalid", "invalid.com", "mailinator.com",
    "na.com", "none.com", "noreply.com", "noemail.com",
})


def parse_email(value: Any) -> Tuple[str, str]:
    """Returns (local_part, domain) lowercased; ("", "") when unparseable."""
    if value is None:
        return "", ""
    raw = str(value).strip().lower()
    if "@" not in raw:
        return "", ""
    local, _, domain = raw.rpartition("@")
    return local.strip(), domain.strip()


def is_placeholder_email(value: Any) -> bool:
    local, domain = parse_email(value)
    if not domain:
        return False
    if domain in PLACEHOLDER_EMAIL_DOMAINS:
        return True
    base_local = local.split("+", 1)[0]
    if base_local in PLACEHOLDER_EMAIL_LOCAL_PARTS:
        return True
    # test1 / test_2 / noreply3 style
    if re.fullmatch(r"(?:test|dummy|fake|noreply|noemail|no-reply|na)\d*", base_local):
        return True
    return False


#: Social / generic hosts that say nothing about whether two companies are the same entity.
GENERIC_WEBSITE_DOMAINS = frozenset({
    "facebook.com", "fb.com", "m.facebook.com",
    "linkedin.com", "www.linkedin.com", "uk.linkedin.com",
    "instagram.com", "twitter.com", "x.com", "t.co",
    "youtube.com", "tiktok.com", "pinterest.com",
    "google.com", "goo.gl", "bit.ly", "linktr.ee", "wa.me", "whatsapp.com",
    "na.com", "none.com", "n/a", "example.com", "test.com", "localhost",
})


def normalize_domain(value: Any) -> str:
    """Root host of a website URL or email domain, lowercased, ``www.`` stripped."""
    if value is None:
        return ""
    raw = str(value).strip().lower()
    if not raw:
        return ""
    if "@" in raw:
        raw = raw.rpartition("@")[2]
    for prefix in ("https://", "http://", "//"):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
    raw = raw.split("/")[0].split("?")[0].split("#")[0].split(":")[0]
    if raw.startswith("www."):
        raw = raw[4:]
    return raw.strip(".")


def is_generic_website(value: Any) -> bool:
    """True for social/generic hosts and placeholder domains that must never anchor a match."""
    domain = normalize_domain(value)
    if not domain:
        return False
    if domain in GENERIC_WEBSITE_DOMAINS:
        return True
    return domain in PLACEHOLDER_EMAIL_DOMAINS


# ---------------------------------------------------------------------------
# Person / household name conflicts (D-1)
# ---------------------------------------------------------------------------

#: Common nickname -> canonical first name. Deliberately conservative: only unambiguous pairs.
NICKNAME_EQUIVALENTS: Dict[str, str] = {
    "will": "william", "william": "william", "bill": "william", "billy": "william", "liam": "william",
    "robert": "robert", "rob": "robert", "bob": "robert", "bobby": "robert",
    "richard": "richard", "rick": "richard", "rich": "richard", "dick": "richard",
    "james": "james", "jim": "james", "jimmy": "james", "jamie": "james",
    "margaret": "margaret", "maggie": "margaret", "meg": "margaret", "peggy": "margaret",
    "elizabeth": "elizabeth", "liz": "elizabeth", "beth": "elizabeth", "betsy": "elizabeth",
    "katherine": "katherine", "catherine": "katherine", "kate": "katherine", "kathy": "katherine",
    "katie": "katherine", "cathy": "katherine", "kat": "katherine",
    "michael": "michael", "mike": "michael", "mikey": "michael",
    "christopher": "christopher", "chris": "christopher",
    "daniel": "daniel", "dan": "daniel", "danny": "daniel",
    "david": "david", "dave": "david", "davey": "david",
    "joseph": "joseph", "joe": "joseph", "joey": "joseph",
    "anthony": "anthony", "tony": "anthony",
    "edward": "edward", "ed": "edward", "eddie": "edward", "ted": "edward",
    "charles": "charles", "charlie": "charles", "chuck": "charles",
    "thomas": "thomas", "tom": "thomas", "tommy": "thomas",
    "matthew": "matthew", "matt": "matthew",
    "jennifer": "jennifer", "jen": "jennifer", "jenny": "jennifer",
    "patricia": "patricia", "pat": "patricia", "patty": "patricia", "tricia": "patricia",
    "susan": "susan", "sue": "susan", "susie": "susan",
    "deborah": "deborah", "deb": "deborah", "debbie": "deborah",
    "barbara": "barbara", "barb": "barbara",
    "alexander": "alexander", "alex": "alexander", "sasha": "alexander",
    "nicholas": "nicholas", "nick": "nicholas",
    "benjamin": "benjamin", "ben": "benjamin",
    "samuel": "samuel", "sam": "samuel", "sammy": "samuel",
    "andrew": "andrew", "andy": "andrew", "drew": "andrew",
    "jonathan": "jonathan", "jon": "jonathan",
    "john": "john", "johnny": "john", "jack": "john",
    "steven": "steven", "stephen": "steven", "steve": "steven",
    "ronald": "ronald", "ron": "ronald", "ronnie": "ronald",
    "donald": "donald", "don": "donald",
    "douglas": "douglas", "doug": "douglas",
    "gregory": "gregory", "greg": "gregory",
    "kenneth": "kenneth", "ken": "kenneth",
    "lawrence": "lawrence", "larry": "lawrence",
    "raymond": "raymond", "ray": "raymond",
    "vincent": "vincent", "vince": "vincent",
    "gerald": "gerald", "jerry": "gerald",
    "peter": "peter", "pete": "peter",
    "henry": "henry", "harry": "henry", "hank": "henry",
    "abigail": "abigail", "abby": "abigail",
    "alexandra": "alexandra", "alexa": "alexandra",
    "victoria": "victoria", "vicky": "victoria", "tori": "victoria",
    "kimberly": "kimberly", "kim": "kimberly",
    "amanda": "amanda", "mandy": "amanda",
    "samantha": "samantha", "sammy2": "samantha",
    "jessica": "jessica", "jess": "jessica",
    "rebecca": "rebecca", "becky": "rebecca",
    "stephanie": "stephanie", "steph": "stephanie",
    "nicole": "nicole", "nikki": "nicole",
    "melissa": "melissa", "mel": "melissa",
    "danielle": "danielle", "dani": "danielle",
    "gabrielle": "gabrielle", "gabby": "gabrielle",
    "bradley": "bradley", "brad": "bradley",
    "jeffrey": "jeffrey", "jeff": "jeffrey",
    "timothy": "timothy", "tim": "timothy",
    "nathaniel": "nathaniel", "nathan": "nathaniel", "nate": "nathaniel",
    "zachary": "zachary", "zach": "zachary",
    "joshua": "joshua", "josh": "joshua",
}

#: Honorifics / suffixes that must not be compared as first names.
_NAME_NOISE = frozenset({
    "mr", "mrs", "ms", "miss", "dr", "prof", "sir", "madam", "mx",
    "jr", "sr", "ii", "iii", "iv",
})

#: Objects that model a person (first/last name) rather than an organization.
PERSON_CENTRIC_OBJECTS = frozenset({
    "Contact", "Lead", "Individual", "Person", "Member", "Patient__c", "Applicant__c",
    "Student__c", "Candidate__c", "Employee__c", "Customer__c", "Donor__c",
})

_FIRST_NAME_FIELDS = ("FirstName", "firstname")
_LAST_NAME_FIELDS = ("LastName", "lastname")
_COMPANY_FIELDS = ("Company", "company", "AccountName", "Account__c")


def _first_name_similarity(a: str, b: str) -> float:
    """Dependency-free similarity (difflib ratio) so this module stays import-light."""
    from difflib import SequenceMatcher

    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def normalize_first_name(value: Any) -> str:
    if value is None:
        return ""
    raw = re.sub(r"[^a-z]", "", str(value).strip().lower())
    if not raw or raw in _NAME_NOISE:
        return ""
    return NICKNAME_EQUIVALENTS.get(raw, raw)


def is_person_centered(
    record: Dict[str, Any],
    s_object_type: Optional[str] = None,
    describe_meta: Optional[Dict[str, Any]] = None,
) -> bool:
    if s_object_type and str(s_object_type) in PERSON_CENTRIC_OBJECTS:
        return True
    keys = {k.lower() for k in (record or {}).keys()}
    if "firstname" in keys and "lastname" in keys:
        return True
    if describe_meta:
        field_names = {str(f.get("name") or "").lower() for f in (describe_meta.get("fields") or [])}
        if "firstname" in field_names and "lastname" in field_names:
            # Account/Person-Account also carry these; only treat as person-centered when the
            # record actually has a first name populated.
            return any(str((record or {}).get(k) or "").strip() for k in _FIRST_NAME_FIELDS)
    return False


def _first(values: Dict[str, Any], candidates: Iterable[str]) -> str:
    for c in candidates:
        v = values.get(c)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def person_name_conflict(
    record1: Dict[str, Any],
    record2: Dict[str, Any],
    s_object_type: Optional[str] = None,
    describe_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, List[str]]:
    """
    Hard conflict when two person records share a surname but carry clearly different,
    non-nickname first names (John Smith vs Mary Smith). Initials ("J" vs "John") and known
    nicknames ("Bill" vs "William") are explicitly NOT conflicts.

    Returns (is_conflict, conflicting_field_labels).
    """
    if not is_person_centered(record1, s_object_type, describe_meta) and not is_person_centered(
        record2, s_object_type, describe_meta
    ):
        return False, []

    fn1 = _first(record1, _FIRST_NAME_FIELDS)
    fn2 = _first(record2, _FIRST_NAME_FIELDS)
    if not fn1 or not fn2:
        return False, []

    ln1 = _first(record1, _LAST_NAME_FIELDS)
    ln2 = _first(record2, _LAST_NAME_FIELDS)
    if ln1 and ln2 and re.sub(r"[^a-z]", "", ln1.lower()) != re.sub(r"[^a-z]", "", ln2.lower()):
        # Different surnames are handled by normal name similarity scoring, not this rule.
        return False, []

    n1 = normalize_first_name(fn1)
    n2 = normalize_first_name(fn2)
    if not n1 or not n2:
        return False, []
    if n1 == n2:
        return False, []
    # Initial-only values ("J." vs "John") are not evidence of different people.
    if (len(n1) == 1 or len(n2) == 1) and (n1[0] == n2[0]):
        return False, []
    # Initials of multi-token names ("J R" -> "jr")
    if n1 and n2 and n1[0] == n2[0] and min(len(n1), len(n2)) <= 2:
        return False, []
    # Prefix relations are the dominant nickname shape (Dave/David, Dan/Daniel, Alex/Alexander).
    shorter, longer = (n1, n2) if len(n1) <= len(n2) else (n2, n1)
    if len(shorter) >= 3 and longer.startswith(shorter):
        return False, []
    # Cheap typo tolerance: near-identical spellings are the same name, not different people.
    if _first_name_similarity(n1, n2) >= 0.80:
        return False, []
    return True, ["FirstName"]


# ---------------------------------------------------------------------------
# Custom-object identifier conflicts (D-2)
# ---------------------------------------------------------------------------

_IDENTIFIER_PATTERN_RE = re.compile(r"^[A-Za-z]{1,10}[-_/ ]?\d{2,}$")

#: Field types that carry an authoritative one-time identifier.
IDENTIFIER_FIELD_TYPES = frozenset({"id", "autonumber", "string"})


def identifier_fields(describe_meta: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Returns Describe fields that act as an identifier: ``autoNumber``, ``unique``,
    ``externalId``, or a ``Name`` field whose values look like INV-0001 / ORD-101.
    """
    out: List[Dict[str, Any]] = []
    for f in (describe_meta or {}).get("fields") or []:
        name = str(f.get("name") or "")
        if not name:
            continue
        ftype = str(f.get("type") or "").lower()
        is_identifier = bool(
            f.get("autoNumber") or f.get("unique") or f.get("externalId") or ftype == "autonumber"
        )
        if not is_identifier and name.lower() == "name" and not f.get("calculated"):
            is_identifier = True
        if is_identifier:
            out.append({
                "name": name,
                "label": str(f.get("label") or name),
                "type": ftype,
                "autoNumber": bool(f.get("autoNumber")),
                "unique": bool(f.get("unique")),
                "externalId": bool(f.get("externalId")),
            })
    return out


def _identifier_strength(field: Dict[str, Any]) -> bool:
    """True when Describe marks the field as unambiguously one-time (autoNumber/unique/externalId)."""
    return bool(field.get("autoNumber") or field.get("unique") or field.get("externalId"))


def identifier_conflicts(
    record1: Dict[str, Any],
    record2: Dict[str, Any],
    describe_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, List[str]]:
    """
    Hard conflict when two records carry *different non-empty* values on an identifier field.
    ``INV-0001`` vs ``INV-0002`` can never be the same invoice, so they must never auto-merge.

    Plain ``Name`` is only treated as an identifier when it is not the primary person/company
    name for the object (i.e. the values match a code-like identifier pattern).
    """
    conflicts: List[str] = []
    for field in identifier_fields(describe_meta):
        name = field["name"]
        v1 = record1.get(name) if isinstance(record1, dict) else None
        v2 = record2.get(name) if isinstance(record2, dict) else None
        s1 = str(v1).strip() if v1 is not None else ""
        s2 = str(v2).strip() if v2 is not None else ""
        if not s1 or not s2 or s1.lower() == s2.lower():
            continue
        if _identifier_strength(field):
            conflicts.append(field["label"])
            continue
        # Name field: only a conflict when BOTH values look like generated identifiers.
        if _IDENTIFIER_PATTERN_RE.match(s1) and _IDENTIFIER_PATTERN_RE.match(s2):
            conflicts.append(field["label"])
    return bool(conflicts), conflicts


def placeholder_reason(field_name: str, value: Any) -> Optional[str]:
    """Single entry point used by the matcher/blocker: returns a reason string or None."""
    fl = (field_name or "").lower()
    if "phone" in fl or "mobile" in fl or "fax" in fl:
        return "Placeholder phone value ignored" if is_placeholder_phone(value) else None
    if "email" in fl:
        return "Placeholder email value ignored" if is_placeholder_email(value) else None
    if "website" in fl or "url" in fl or "domain" in fl:
        return "Generic/social website ignored" if is_generic_website(value) else None
    return None


def generic_domain_placeholder_reason(value: Any) -> Optional[str]:
    """Reason string when a website/domain must not anchor a match (social/generic host)."""
    return "Generic/social website ignored" if is_generic_website(value) else None
