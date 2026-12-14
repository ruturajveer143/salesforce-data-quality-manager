from typing import Dict, List, Optional
from app.salesforce.domain_util import SalesforceDomainUtil
from app.salesforce.token_storage import OrgAuthorization, oauth_token_storage


MOCK_ORG_FIXTURES = [
    {
        "orgId": "00D900000001SBOX",
        "orgName": "[FIXTURE] Staging Sandbox",
        "instanceUrl": "https://staging-mock.sandbox.my.salesforce.com",
        "environment": "SANDBOX",
        "isMock": True,
        "isFixture": True
    },
    {
        "orgId": "00D800000002PROD",
        "orgName": "[FIXTURE] EMEA Production",
        "instanceUrl": "https://emea-mock.my.salesforce.com",
        "environment": "PRODUCTION",
        "isMock": True,
        "isFixture": True
    }
]


class MultiOrgManager:
    def __init__(self, token_storage=None):
        self.token_storage = token_storage or oauth_token_storage

    def get_mock_fixtures(self) -> List[Dict]:
        """Wave 2 / X-1: fixtures are invisible unless DQM_DEV_MODE=1."""
        from app.core.config import settings

        return list(MOCK_ORG_FIXTURES) if settings.dev_mode else []

    def load_mock_fixtures(self) -> Dict:
        from app.core.config import settings

        if not settings.dev_mode:
            raise PermissionError(
                "DEV_MODE_DISABLED: mock org fixtures require DQM_DEV_MODE=1. "
                "Fixture orgs are never loaded in a production install."
            )
        for f in MOCK_ORG_FIXTURES:
            auth = OrgAuthorization(f["orgId"], f["instanceUrl"], f["environment"])
            auth.org_name = f["orgName"]
            auth.is_mock = True
            # Mock orgs get synthetic session token so they appear connected in UI
            auth.set_session_tokens("mock_access_token_synthetic", 86400)
            self.token_storage.store_org_authorization(auth)

        # Switch to first fixture
        first_fixture_id = MOCK_ORG_FIXTURES[0]["orgId"]
        self.token_storage.set_active_org_id(first_fixture_id)
        try:
            from app.execution.dev_testing import dev_testing_manager
            dev_testing_manager.reset_for_org_switch()
        except Exception:
            pass

        active = self.token_storage.get_active_authorization()
        return {
            "status": "MOCK_FIXTURES_LOADED",
            "activeOrg": active.to_safe_dict(True) if active else {}
        }

    def unload_mock_fixtures(self) -> Dict:
        for f in MOCK_ORG_FIXTURES:
            self.token_storage.remove_org_authorization(f["orgId"])

        # Restore live org
        live_org = None
        for oid, auth in self.token_storage.authorized_orgs.items():
            if not auth.is_mock:
                live_org = auth
                break

        if live_org:
            self.token_storage.set_active_org_id(live_org.org_id)
        try:
            from app.execution.dev_testing import dev_testing_manager
            dev_testing_manager.reset_for_org_switch()
        except Exception:
            pass

        active = self.token_storage.get_active_authorization()
        return {
            "status": "MOCK_FIXTURES_UNLOADED",
            "activeOrg": active.to_safe_dict(True) if active else {}
        }

    async def detect_org(
        self,
        hostname: Optional[str] = None,
        origin: Optional[str] = None,
        environment: Optional[str] = None,
        my_domain: Optional[str] = None,
        detected_org_id: Optional[str] = None
    ) -> Dict:
        target_host = hostname or (origin.replace("https://", "").replace("http://", "") if origin else "")
        # Require a verified Salesforce hostname; never auto-switch orgs based solely on untrusted DOM org IDs
        verified_host = SalesforceDomainUtil._extract_verified_host(target_host)
        matched = self.token_storage.find_matching_org(verified_host, detected_org_id) if verified_host else None

        if matched:
            prev_org_id = self.token_storage.active_org_id
            self.token_storage.set_active_org_id(matched.org_id)
            if prev_org_id != matched.org_id:
                from app.salesforce.record_service import salesforce_record_service
                salesforce_record_service.global_describe_cache.pop(matched.org_id, None)
                salesforce_record_service.global_describe_timestamp.pop(matched.org_id, None)
                try:
                    from app.execution.dev_testing import dev_testing_manager
                    dev_testing_manager.reset_for_org_switch()
                except Exception:
                    pass
            if not matched.is_mock:
                from app.salesforce.oauth import salesforce_oauth_service
                token = await salesforce_oauth_service.ensure_valid_access_token(matched.org_id)
                if not token and (matched.token_status == "EXPIRED" or not matched.has_refresh_token()):
                    return {
                        "status": "CONNECTION_EXPIRED",
                        "authorized": False,
                        "orgId": matched.org_id,
                        "orgName": matched.org_name or "Salesforce Org",
                        "environment": matched.environment,
                        "instanceUrl": matched.instance_url,
                        "isMock": False,
                        "isFixture": False,
                        "verifiedApiVersion": matched.verified_api_version,
                        "error": matched.last_oauth_error or "Saved Salesforce OAuth connection expired or was revoked. Please click Reconnect Salesforce.",
                    }

            return {
                "status": "CONNECTED",
                "authorized": True,
                "orgId": matched.org_id,
                "orgName": matched.org_name or "Salesforce Org",
                "environment": matched.environment,
                "instanceUrl": matched.instance_url,
                "isMock": matched.is_mock,
                "isFixture": matched.is_mock,
                "verifiedApiVersion": matched.verified_api_version,
            }

        return {
            "status": "AUTHORIZATION_REQUIRED",
            "authorized": False,
            "hostname": target_host,
            "orgId": None,
            "environment": SalesforceDomainUtil.classify_environment(target_host),
            "message": "Salesforce org detected, but OAuth authorization is required in DQM. Please click Connect Org.",
        }


multi_org_manager = MultiOrgManager()
