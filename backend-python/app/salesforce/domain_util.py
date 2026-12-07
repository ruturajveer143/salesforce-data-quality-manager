import re
from typing import Optional
from urllib.parse import urlparse


class SalesforceDomainUtil:
    @staticmethod
    def classify_environment(url_or_hostname: Optional[str]) -> str:
        """
        Classifies Salesforce environment: DEVELOPER, SANDBOX, or PRODUCTION.
        Correctly recognizes Developer Edition instances (e.g. *-dev-ed.*).
        """
        if not url_or_hostname:
            return "PRODUCTION"

        target = url_or_hostname.strip().lower()
        if "://" in target:
            try:
                target = urlparse(target).hostname or target
            except Exception:
                pass

        # Developer Edition check
        if "-dev-ed" in target or ".dev-ed." in target or "developer" in target:
            return "DEVELOPER"

        # Sandbox check
        if (
            "test.salesforce.com" in target
            or "sandbox" in target
            or "--" in target
            or bool(re.search(r"\bcs\d+\b", target))
        ):
            return "SANDBOX"

        return "PRODUCTION"

    @staticmethod
    def extract_my_domain(url_or_hostname: Optional[str]) -> str:
        """Extracts MyDomain prefix from URL or hostname."""
        if not url_or_hostname:
            return ""

        target = url_or_hostname.strip()
        if "://" in target:
            try:
                target = urlparse(target).hostname or target
            except Exception:
                pass

        target = target.lower()
        for suffix in [
            ".develop.my.salesforce-setup.com",
            ".sandbox.my.salesforce-setup.com",
            ".scratch.my.salesforce-setup.com",
            ".develop.my.salesforce.com",
            ".sandbox.my.salesforce.com",
            ".scratch.my.salesforce.com",
            ".develop.lightning.force.com",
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
        """Checks if a given browser hostname belongs to the same org as instance_url."""
        if not hostname or not instance_url:
            return False

        my_domain_1 = SalesforceDomainUtil.extract_my_domain(hostname)
        my_domain_2 = SalesforceDomainUtil.extract_my_domain(instance_url)

        if my_domain_1 and my_domain_2 and my_domain_1 == my_domain_2:
            return True

        return False
