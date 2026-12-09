import re
from typing import Optional
from urllib.parse import urlparse


SAFE_SOBJECT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
SAFE_FIELD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
SAFE_SF_ID_RE = re.compile(r"^[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?$")
_HOSTNAME_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

# Standard Salesforce Lightning & My Domain root suffixes (matches extension host scope)
SALESFORCE_HOST_SUFFIXES = (
    "salesforce.com",
    "force.com",
    "cloudforce.com",
    "salesforce-setup.com",
)
_GENERIC_LOGIN_HOSTS = frozenset({
    "login.salesforce.com",
    "test.salesforce.com",
})


def is_valid_salesforce_host(hostname: Optional[str]) -> bool:
    """Returns True strictly for well-formed hostnames under an official Salesforce domain suffix."""
    if not hostname or not isinstance(hostname, str):
        return False
    host = hostname.strip().lower().rstrip(".")
    if not host or len(host) > 253 or "@" in host or ".." in host:
        return False
    labels = host.split(".")
    if len(labels) < 2:
        return False
    if not all(_HOSTNAME_LABEL_RE.fullmatch(lbl) for lbl in labels):
        return False
    return any(host == sfx or host.endswith("." + sfx) for sfx in SALESFORCE_HOST_SUFFIXES)


def validate_salesforce_instance_url(
    url: Optional[str],
    *,
    allow_login_host: bool = False,
) -> str:
    """
    Validates that a Salesforce OAuth instance_url uses HTTPS, contains no userinfo,
    query, fragment, unexpected path, or non-443 port, and points to an official Salesforce host.
    Raises ValueError on any invalid or untrusted URL.
    """
    raw = (url or "").strip()
    if not raw or "://" not in raw:
        raise ValueError(f"Invalid Salesforce instance URL (HTTPS required): {url!r}")
    parsed = urlparse(raw)
    if (parsed.scheme or "").lower() != "https":
        raise ValueError(f"Invalid Salesforce instance URL scheme (HTTPS required): {url!r}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Invalid Salesforce instance URL: userinfo is forbidden")
    if parsed.query or parsed.fragment:
        raise ValueError("Invalid Salesforce instance URL: query/fragment components are forbidden")
    if parsed.path not in ("", "/"):
        raise ValueError("Invalid Salesforce instance URL: unexpected path component")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid Salesforce instance URL port: {exc}") from exc
    if port not in (None, 443):
        raise ValueError(f"Invalid Salesforce instance URL port (must be 443): {port}")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not is_valid_salesforce_host(host) or host in SALESFORCE_HOST_SUFFIXES:
        raise ValueError(f"Untrusted non-Salesforce instance URL host: {host!r}")
    if not allow_login_host and host in _GENERIC_LOGIN_HOSTS:
        raise ValueError(f"Generic Salesforce login host is not a valid org instance URL: {host!r}")
    return f"https://{host}"


def validate_sobject_name(name: Optional[str]) -> str:
    """Validates a Salesforce sObject API name before URL/SOQL/SOAP use."""
    clean = (name or "").strip()
    if not clean or not SAFE_SOBJECT_RE.fullmatch(clean):
        raise ValueError(f"Invalid Salesforce sObject API name: {name!r}")
    return clean


def validate_field_name(name: Optional[str]) -> str:
    """Validates a Salesforce field API name before SOQL use."""
    clean = (name or "").strip()
    if not clean or not SAFE_FIELD_RE.fullmatch(clean):
        raise ValueError(f"Invalid Salesforce field API name: {name!r}")
    return clean


def validate_sf_id(record_id: Optional[str], label: str = "recordId") -> str:
    """Validates a strict 15- or 18-character alphanumeric Salesforce record ID."""
    clean = (record_id or "").strip()
    if not clean or not SAFE_SF_ID_RE.fullmatch(clean):
        raise ValueError(f"Invalid Salesforce ID for {label}: {record_id!r}")
    return clean


class SalesforceDomainUtil:
    @staticmethod
    def _extract_verified_host(url_or_hostname: Optional[str]) -> Optional[str]:
        """Extracts and validates a lowercase Salesforce hostname; returns None if untrusted or non-HTTPS."""
        if not url_or_hostname or not isinstance(url_or_hostname, str):
            return None
        raw = url_or_hostname.strip()
        if not raw:
            return None
        if "://" in raw:
            try:
                parsed = urlparse(raw)
            except Exception:
                return None
            if (parsed.scheme or "").lower() != "https":
                return None
            if parsed.username is not None or parsed.password is not None:
                return None
            target = (parsed.hostname or "").strip().lower().rstrip(".")
        else:
            if "@" in raw:
                return None
            target = raw.split("/", 1)[0].split(":", 1)[0].strip().lower().rstrip(".")
        if not is_valid_salesforce_host(target):
            return None
        return target

    @staticmethod
    def classify_environment(url_or_hostname: Optional[str]) -> str:
        """
        Classifies a verified Salesforce host: SANDBOX, DEVELOPER, or PRODUCTION.
        Fails closed to PRODUCTION for invalid, non-HTTPS, non-Salesforce, or uncertain hosts.

        Precedence:
        1. Reject non-HTTPS / userinfo / non-Salesforce hosts -> PRODUCTION.
        2. Evaluate SANDBOX & SCRATCH indicators BEFORE Developer Edition so a sandbox
           named e.g. 'acme--dev-ed.sandbox.my.salesforce.com' is never treated as DEVELOPER.
        3. Classify as DEVELOPER strictly on authoritative Enhanced Domain host segments
           ('.develop.' or '.trailblaze.'), NEVER on bare '-dev-ed' or 'developer' substrings.
        """
        target = SalesforceDomainUtil._extract_verified_host(url_or_hostname)
        if not target:
            return "PRODUCTION"

        # 1. Sandbox & Scratch org indicators ALWAYS take precedence over Developer indicators
        if (
            target == "test.salesforce.com"
            or target.endswith(".test.salesforce.com")
            or ".sandbox." in target
            or ".scratch." in target
            or "--" in target
            or bool(re.search(r"(?:^|\.)cs\d+\.", target))
        ):
            return "SANDBOX"

        # 2. Authoritative Enhanced Domain Developer Edition / Trailhead Playground segments
        if ".develop." in target or ".trailblaze." in target:
            return "DEVELOPER"

        return "PRODUCTION"

    @staticmethod
    def resolve_authoritative_environment(
        url_or_hostname: Optional[str],
        organization_type: Optional[str] = None,
        is_sandbox: Optional[bool] = None,
    ) -> str:
        """
        Combines strict Salesforce host validation with authoritative Salesforce Organization
        metadata (OrganizationType / IsSandbox) when available. Fails closed to PRODUCTION.
        """
        target = SalesforceDomainUtil._extract_verified_host(url_or_hostname)
        if not target:
            return "PRODUCTION"

        if is_sandbox is True:
            return "SANDBOX"

        url_env = SalesforceDomainUtil.classify_environment(target)
        if url_env == "SANDBOX":
            return "SANDBOX"

        org_type_clean = (organization_type or "").strip().lower()
        if org_type_clean:
            if org_type_clean == "developer edition" and is_sandbox is not True:
                return "DEVELOPER"
            return "PRODUCTION"

        return url_env

    @staticmethod
    def extract_my_domain(url_or_hostname: Optional[str]) -> str:
        """Extracts MyDomain prefix from a verified Salesforce URL or hostname."""
        if not url_or_hostname:
            return ""

        target = url_or_hostname.strip()
        if "://" in target:
            try:
                target = urlparse(target).hostname or target
            except Exception:
                pass

        target = target.split("/", 1)[0].split(":", 1)[0].strip().lower().rstrip(".")
        for suffix in [
            ".develop.my.salesforce-setup.com",
            ".trailblaze.my.salesforce-setup.com",
            ".sandbox.my.salesforce-setup.com",
            ".scratch.my.salesforce-setup.com",
            ".develop.my.salesforce.com",
            ".trailblaze.my.salesforce.com",
            ".sandbox.my.salesforce.com",
            ".scratch.my.salesforce.com",
            ".develop.lightning.force.com",
            ".trailblaze.lightning.force.com",
            ".sandbox.lightning.force.com",
            ".scratch.lightning.force.com",
            ".my.salesforce-setup.com",
            ".my.salesforce.com",
            ".lightning.force.com",
            ".salesforce.com",
            ".force.com",
            ".salesforce-setup.com",
            ".cloudforce.com",
        ]:
            if target.endswith(suffix):
                return target[: -len(suffix)]

        return target

    @staticmethod
    def is_same_org(org_id_1: Optional[str], org_id_2: Optional[str]) -> bool:
        """Compares 15 or 18 character Salesforce Org IDs."""
        if not org_id_1 or not org_id_2:
            return False
        clean1 = org_id_1.strip()
        clean2 = org_id_2.strip()
        min_len = min(len(clean1), len(clean2))
        if min_len < 15:
            return clean1.lower() == clean2.lower()
        return clean1[:15].lower() == clean2[:15].lower()

    @staticmethod
    def matches_org(hostname: Optional[str], instance_url: Optional[str]) -> bool:
        """Checks if a verified Salesforce browser hostname belongs to the same org as instance_url."""
        host_1 = SalesforceDomainUtil._extract_verified_host(hostname)
        host_2 = SalesforceDomainUtil._extract_verified_host(instance_url)
        if not host_1 or not host_2:
            return False
        if host_1 in _GENERIC_LOGIN_HOSTS or host_2 in _GENERIC_LOGIN_HOSTS:
            return False

        my_domain_1 = SalesforceDomainUtil.extract_my_domain(host_1)
        my_domain_2 = SalesforceDomainUtil.extract_my_domain(host_2)

        if my_domain_1 and my_domain_2 and my_domain_1 == my_domain_2:
            # Never confuse e.g. acme.my.salesforce.com (PRODUCTION) with acme.develop.my.salesforce.com (DEVELOPER)
            return SalesforceDomainUtil.classify_environment(host_1) == SalesforceDomainUtil.classify_environment(host_2)

        return False
