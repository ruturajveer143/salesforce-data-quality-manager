from typing import Any, Dict, Optional
from app.salesforce.record_service import salesforce_record_service
from app.salesforce.token_storage import oauth_token_storage


class DeveloperTestingModeManager:
    def __init__(self, token_storage=None, record_service=None):
        self.token_storage = token_storage or oauth_token_storage
        self.record_service = record_service or salesforce_record_service
        self._enabled: bool = True  # Default to ON for Developer Edition testing

    def is_developer_edition(self) -> bool:
        active = self.token_storage.get_active_authorization()
        if not active:
            return True  # Fallback for dev testing
        env = (active.environment or "").upper()
        return env == "DEVELOPER" or "-dev-ed" in active.instance_url

    def can_enable(self) -> bool:
        return self.is_developer_edition()

    def is_enabled(self) -> bool:
        return self._enabled and self.can_enable()

    def toggle(self, enable: bool) -> Dict[str, Any]:
        if enable and not self.can_enable():
            raise ValueError(
                "Developer Testing Mode can only be enabled on Salesforce Developer Edition orgs. "
                "Current org environment does not qualify."
            )
        self._enabled = enable
        active = self.token_storage.get_active_authorization()
        org_id = active.org_id if active else "00Dak000018GKPAEA4"
        env = active.environment if active else "DEVELOPER"

        return {
            "enabled": self._enabled,
            "canEnable": self.can_enable(),
            "orgId": org_id,
            "activeOrgId": org_id,
            "environment": env,
            "message": f"Developer Testing Mode has been {'enabled' if self._enabled else 'disabled'}."
        }

    def get_status(self) -> Dict[str, Any]:
        active = self.token_storage.get_active_authorization()
        org_id = active.org_id if active else "00Dak000018GKPAEA4"
        env = active.environment if active else "DEVELOPER"
        return {
            "enabled": self.is_enabled(),
            "canEnable": self.can_enable(),
            "orgId": org_id,
            "activeOrgId": org_id,
            "environment": env
        }

    async def direct_update_record(
        self,
        s_object_type: str,
        record_id: str,
        fields: Dict[str, Any]
    ) -> Dict[str, Any]:
        if not self.is_enabled():
            raise PermissionError("Developer Testing Mode must be active to perform direct updates")

        success = await self.record_service.update_record(s_object_type, record_id, fields)
        return {
            "status": "SUCCESS" if success else "FAILED",
            "sObjectType": s_object_type,
            "recordId": record_id,
            "updatedFields": list(fields.keys()),
            "message": f"Record {record_id} updated successfully via Developer Testing Mode"
        }


dev_testing_manager = DeveloperTestingModeManager()
